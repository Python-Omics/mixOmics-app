// Py-Omics Studio — port a Python de la librería mixOmics (R/Bioconductor).
//
// Copyright (C) 2026 Javier Campos
//
// SPDX-License-Identifier: AGPL-3.0-only
//
// This program is free software: you can redistribute it and/or modify
// it under the terms of the GNU Affero General Public License as published by
// the Free Software Foundation, version 3.
//
// This program is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU Affero General Public License for more details.
//
// You should have received a copy of the GNU Affero General Public License
// along with this program.  If not, see <https://www.gnu.org/licenses/>.

'use strict';

/**
 * Electron main process — Pythomics desktop.
 *
 * Responsabilidades:
 *   - Crear BrowserWindow con sandbox/contextIsolation seguros.
 *   - Antes de mostrar la UI, levantar el backend FastAPI local.
 *   - Exponer IPC handlers (api:request, api:upload, api:file,
 *     backend:status, backend:restart) y forward de logs del subproceso al
 *     renderer.
 *   - Cleanup: matar el subproceso al cerrar la ventana.
 *
 * Frontera de seguridad: el renderer NUNCA habla con el puerto del backend.
 * Todo pasa por el puente IPC, y el token compartido vive acá (en el
 * proceso main), nunca en el renderer.
 *
 * Backend externo (opt-in): con `PYTHOMICS_BACKEND_URL` la app NO spawnea
 * su propio backend y usa el que ya está levantado (por ejemplo, el del
 * contenedor de desarrollo). Con `PYTHOMICS_API_TOKEN` el token viene del
 * entorno en vez de generarse: tiene que ser el mismo que usa ese backend.
 * Sin ninguna de las dos, el comportamiento es el de siempre: backend
 * propio en 127.0.0.1:8501, con su log y su propio token.
 */

const { app, BrowserWindow, ipcMain, shell, dialog, protocol, net } = require('electron');
const path = require('node:path');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const { pathToFileURL } = require('node:url');
const { openAsBlob } = require('node:fs');
const { BackendManager } = require('./backend.cjs');
const { LlmKeyStore, pideClaveLlm, esLoopback } = require('./llmKey.cjs');

const isDev = process.env.PYTHOMICS_DEV === '1';
const BACKEND_PORT = 8501;

// Backend externo: si está definido, la app NO spawnea su propio backend y
// usa este en su lugar. Es lo que permite desarrollar contra el backend que
// corre en el contenedor (docker compose up).
const BACKEND_URL_EXTERNO = process.env.PYTHOMICS_BACKEND_URL || null;
// La barra final se normaliza: la URL se concatena con rutas que ya
// empiezan con `/` (`${BACKEND_URL}/v1/health`).
const BACKEND_URL = (
  BACKEND_URL_EXTERNO || `http://127.0.0.1:${BACKEND_PORT}`
).replace(/\/+$/, '');
const MODO_EXTERNO = BACKEND_URL_EXTERNO !== null;

/**
 * Puerto efectivo del backend: el del externo si lo hay, si no el local.
 *
 * @param {string} url
 * @returns {number}
 */
function puertoDe(url) {
  try {
    const u = new URL(url);
    if (u.port) return Number(u.port);
    return u.protocol === 'https:' ? 443 : 80;
  } catch {
    return BACKEND_PORT;
  }
}

const BACKEND_PUERTO = MODO_EXTERNO ? puertoDe(BACKEND_URL) : BACKEND_PORT;

/**
 * Token compartido con el backend local.
 *
 * El backend escucha en 127.0.0.1, y eso NO lo vuelve privado: cualquier
 * pagina web abierta por el usuario puede hacer un POST a
 * http://127.0.0.1:8501/v1/archivos/ — sin CORS el navegador no le impide
 * ENVIAR la peticion, solo LEER la respuesta. Con este token, una pagina
 * ajena no puede enviar esa cabecera (habria que pasar por un preflight que
 * el backend no responde con headers CORS), asi que no puede escribir.
 *
 * El token se pasa al backend por entorno: nunca viaja por la red.
 *
 * `PYTHOMICS_API_TOKEN` existe para el modo externo: el backend de
 * afuera (el del contenedor) ya tiene su token y el Electron del host
 * tiene que usar EL MISMO valor. Sin esa variable —el caso por defecto—
 * se genera uno propio, como siempre.
 */
const API_TOKEN =
  process.env.PYTHOMICS_API_TOKEN || crypto.randomBytes(32).toString('hex');

/**
 * Valida un identificador de job antes de construir una URL con él.
 *
 * Los identificadores que genera el backend son `job_` + hexadecimal, así
 * que el patrón es cerrado a propósito: un identificador con separadores o
 * con `..` no llega nunca a la red.
 *
 * @param {unknown} valor
 * @returns {boolean}
 */
function identificadorSeguro(valor) {
  return (
    typeof valor === 'string' &&
    valor.length > 0 &&
    valor.length <= 128 &&
    /^[A-Za-z0-9_-]+$/.test(valor)
  );
}

/**
 * Valida el nombre de una figura antes de construir una URL con él.
 *
 * El nombre va al path de la URL (`/v1/files/{job_id}/{name}.png`), así que
 * no puede traer separadores ni `..`: el traversal se corta acá, antes de
 * tocar la red. El backend también valida, pero la defensa va en la
 * frontera que arma la URL.
 *
 * @param {unknown} valor
 * @returns {boolean}
 */
function nombreFiguraSeguro(valor) {
  if (typeof valor !== 'string') return false;
  if (valor.length === 0 || valor.length > 255) return false;
  if (valor.includes('..')) return false;
  return /^[A-Za-z0-9._-]+$/.test(valor);
}

/**
 * Extensión de archivo según el `content-type` de la respuesta.
 *
 * La extensión NO se hardcodea: sale del mime que sirve el backend. Hoy
 * el backend solo genera PNG, así que el resultado es `.png`, pero si
 * mañana sirve SVG o PDF el botón no cambia de forma (S4.2).
 */
const EXTENSION_POR_MIME = {
  'image/png': 'png',
  'image/jpeg': 'jpg',
  'image/svg+xml': 'svg',
  'application/pdf': 'pdf',
};

/** Filtros del diálogo nativo, por extensión. */
const FILTRO_POR_EXTENSION = {
  png: { name: 'PNG', extensions: ['png'] },
  jpg: { name: 'JPEG', extensions: ['jpg', 'jpeg'] },
  svg: { name: 'SVG', extensions: ['svg'] },
  pdf: { name: 'PDF', extensions: ['pdf'] },
};

/**
 * Extensión que corresponde a un mime.
 *
 * @param {string} mime
 * @returns {string}
 */
function extensionDesdeMime(mime) {
  const base = String(mime || '').split(';')[0].trim().toLowerCase();
  return EXTENSION_POR_MIME[base] || 'png';
}

/**
 * Filtro del diálogo de guardado para una extensión.
 *
 * @param {string} extension
 * @returns {{name: string, extensions: string[]}}
 */
function filtroDesdeExtension(extension) {
  return FILTRO_POR_EXTENSION[extension] || FILTRO_POR_EXTENSION.png;
}

/**
 * Directorio de exportación de las pruebas (`PYTHOMICS_EXPORT_DIR`).
 *
 * Es la costura que hace falta para probar el camino crítico (S6.1):
 * con la variable setiada NO se abre ningún diálogo nativo y la figura
 * se escribe en ese directorio. Sin ella (producción) el destino lo
 * elige el usuario en el diálogo.
 *
 * En el contenedor del smoke no hay xdg-desktop-portal: abrir el diálogo
 * ahí cuelga. Por eso la costura existe.
 *
 * @returns {string|null}
 */
function directorioExportacion() {
  const dir = process.env.PYTHOMICS_EXPORT_DIR;
  if (typeof dir !== 'string') return null;
  const limpio = dir.trim();
  return limpio ? path.resolve(limpio) : null;
}

/**
 * Devuelve una ruta que NO pisa un archivo existente.
 *
 * Si el destino ya existe, se agrega el sufijo `-2`, `-3`… (S2.3): la
 * exportación nunca sobrescribe en silencio, así que la corrida de hoy no
 * borra la de la semana pasada.
 *
 * @param {string} ruta
 * @returns {{ruta: string, renombrada: boolean}|null} - null si no hay
 *   ningún nombre libre.
 */
function rutaLibre(ruta) {
  if (!fs.existsSync(ruta)) return { ruta, renombrada: false };
  const dir = path.dirname(ruta);
  const extension = path.extname(ruta);
  const base = path.basename(ruta, extension);
  for (let intento = 2; intento < 1000; intento += 1) {
    const candidata = path.join(dir, `${base}-${intento}${extension}`);
    if (!fs.existsSync(candidata)) {
      return { ruta: candidata, renombrada: true };
    }
  }
  return null;
}

/**
 * Baja los bytes de un artefacto del backend, con el token compartido.
 *
 * Los bytes los baja el proceso main: no se reenvía base64 del renderer
 * al main y al revés (un circos son ~2 MB, y son dos viajes por IPC).
 *
 * `kind` decide la RUTA: las figuras van a `/v1/files/{job}/{name}.png` y
 * el reporte a `/v1/artefactos/{job}/{name}.pdf`. La extensión del
 * archivo GUARDADO no sale de acá: sale del `content-type` de la respuesta.
 *
 * @param {string} jobId
 * @param {string} name
 * @param {'figura'|'reporte'} [kind]
 * @returns {Promise<{buffer: Buffer, contentType: string}>}
 */
async function bajarArtefacto(jobId, name, kind = 'figura') {
  const esReporte = kind === 'reporte';
  const url =
    `${BACKEND_URL}${esReporte ? '/v1/artefactos/' : '/v1/files/'}` +
    `${encodeURIComponent(jobId)}/${encodeURIComponent(name)}.` +
    `${esReporte ? 'pdf' : 'png'}`;
  const res = await fetch(url, {
    headers: { 'X-Pythomics-Token': API_TOKEN },
  });
  if (!res.ok) {
    const detalle = await res.text().catch(() => '');
    throw new Error(
      `el backend respondió ${res.status}` +
        (detalle ? `: ${detalle.slice(0, 200)}` : ''),
    );
  }
  const contentType = res.headers.get('content-type') || 'image/png';
  const buffer = Buffer.from(await res.arrayBuffer());
  return { buffer, contentType };
}

/**
 * Muestra el archivo en el gestor de archivos del sistema (S3.6).
 *
 * En la costura de prueba no hay gestor de archivos (el contenedor del
 * smoke no tiene xdg-desktop-portal): la acción se omite.
 *
 * @param {string} ruta
 */
/**
 * Registro de los últimos destinos exportados.
 *
 * Existe para que "mostrar en carpeta" sea una acción del usuario sin que el
 * renderer tenga que mandar una ruta (S3.2): el camino lo conoce solo el main
 * process. Sin este registro, revelar exigiría que el renderer aporte una
 * ruta — y eso sería un primitivo para mostrar cualquier archivo del disco.
 *
 * Acotado: sin límite, cualquier cantidad de jobs acumularía entradas de por
 * vida.
 */
const ultimosDestinos = new Map();
const DESTINOS_MAXIMOS = 32;

function claveDestino(jobId, name) {
  return `${jobId}/${name}`;
}

/**
 * Guarda el último destino de una exportación.
 *
 * @param {string} clave
 * @param {string} ruta
 */
function registrarDestino(clave, ruta) {
  if (ultimosDestinos.size >= DESTINOS_MAXIMOS && !ultimosDestinos.has(clave)) {
    // Map conserva el orden de inserción: la primera es la más vieja.
    ultimosDestinos.delete(ultimosDestinos.keys().next().value);
  }
  ultimosDestinos.set(clave, ruta);
}

function mostrarEnCarpeta(ruta) {
  if (directorioExportacion()) return;
  try {
    shell.showItemInFolder(ruta);
  } catch (err) {
    console.error('[main] no se pudo mostrar la carpeta:', err.message);
  }
}

// Esquema propio para servir el bundle de producción.
//
// Por qué no file:// — con loadFile() el documento tiene origen opaco ('null'),
// y la CSP con 'self' no matchea: el bundle JS/CSS entero queda bloqueado y
// la app no arranca (#root vacío). Con un esquema registrado como 'standard',
// el origen es app://pythomics, la CSP puede usar 'self' sin relajarse y el
// guard de path traversal lo hace explícito.
const APP_SCHEME = 'app';
const APP_HOST = 'pythomics';
const DIST_DIR = path.join(__dirname, '..', 'dist');

// registerSchemesAsPrivileged debe ejecutarse ANTES de que Electron esté ready.
protocol.registerSchemesAsPrivileged([
  {
    scheme: APP_SCHEME,
    privileges: {
      standard: true,
      secure: true,
      supportFetchAPI: true,
      corsEnabled: true,
    },
  },
]);

/**
 * Detecta si el entorno es Linux con un compositor Wayland estricto
 * (Hyprland, Sway, River, Wayfire, Cage) que requiere los flags
 * de compatibilidad para evitar crashes del GPU/sandbox process.
 *
 * Fuente: WAYLAND_DISPLAY + XDG_CURRENT_DESKTOP (variables estándar
 * de freedesktop y wlroots).
 * (Oliver) este es un fix específico para Hyprland, que tiene problemas al mostrar la ventana
 * de Electron.
 */

function isStrictWayland() {
  if (process.platform !== 'linux') return false;
  if (!process.env.WAYLAND_DISPLAY) return false;
  const desktop = (process.env.XDG_CURRENT_DESKTOP || '').toLowerCase();
  return /hyprland|sway|river|wayfire|cage/.test(desktop);
}

const wantsStrictSandbox = process.env.PYTHOMICS_STRICT_SANDBOX === '1';
const useCompatibilityFlags = !wantsStrictSandbox && isStrictWayland();

if (useCompatibilityFlags) {
  app.commandLine.appendSwitch('no-sandbox');
  app.commandLine.appendSwitch('disable-gpu');
  app.commandLine.appendSwitch('disable-software-rasterizer');
  app.commandLine.appendSwitch('in-process-gpu');
  app.commandLine.appendSwitch(
    'disable-features',
    'AudioServiceOutOfProcess,UseChromeOSDirectVideoDecoder',
  );
  app.disableHardwareAcceleration();
}

// En dev: frontend/electron/main.cjs → ../../backend
// En prod (empaquetado): se ajustará cuando sumemos electron-builder.
const projectRoot = path.resolve(__dirname, '..', '..');
const backendDir = path.join(projectRoot, 'backend');

/** @type {BrowserWindow | null} */
/**
 * Verifica la rotación del archivo de log sobre un directorio temporal.
 *
 * No toca el log real del usuario: el smoke crea su propio directorio,
 * escribe un log más grande que el tope y comprueba que queda rotado, y
 * que un log chico no se rota.
 *
 * @returns {boolean} - true si la rotación se comportó como se espera.
 */
function checkLogRotation() {
  const temporal = fs.mkdtempSync(path.join(os.tmpdir(), 'pythomics-log-'));
  try {
    const manager = new BackendManager({
      backendDir: '',
      userDataDir: temporal,
      inheritStdio: true,
    });
    fs.writeFileSync(manager.logPath, 'x'.repeat(6 * 1024 * 1024));

    const rotado = manager.rotateLogIfNeeded(5 * 1024 * 1024);
    const anterior = `${manager.logPath}.1`;
    const conservado = fs.existsSync(anterior);
    const nuevoVacio = !fs.existsSync(manager.logPath);

    // Un log que no llega al tope no se toca.
    const chico = new BackendManager({
      backendDir: '',
      userDataDir: temporal,
      inheritStdio: true,
    });
    fs.writeFileSync(chico.logPath, 'poco');
    const rotadoDeMas = chico.rotateLogIfNeeded(5 * 1024 * 1024);

    return rotado && conservado && nuevoVacio && !rotadoDeMas;
  } catch (err) {
    console.error('[smoke] no se pudo probar la rotación del log:', err.message);
    return false;
  } finally {
    fs.rmSync(temporal, { recursive: true, force: true });
  }
}

/**
 * Verifica el canal de figuras (`api:file`).
 *
 * El renderer nunca habla con el puerto del backend: pide la figura por el
 * puente IPC y el proceso main la baja con el token compartido. El nombre
 * de la figura va a una URL, así que se valida ANTES de construirla: nada
 * de traversal ni de separadores de ruta.
 *
 * La comprobación no necesita el backend: un nombre inválido se rechaza en
 * el proceso main, sin tocar la red.
 *
 * @returns {Promise<boolean>} - true si el canal existe y valida el nombre.
 */
async function checkFigureChannel() {
  try {
    const res = await mainWindow.webContents.executeJavaScript(
      "window.pyxAPI.api.getFigure('job_prueba', '../../etc/passwd')",
    );
    // Rechazo local: status 0 (no hubo petición) y un mensaje de error.
    return Boolean(res && res.ok === false && res.status === 0 && res.error);
  } catch (err) {
    console.error('[smoke] el canal de figuras no respondió:', err.message);
    return false;
  }
}

/**
 * Verifica la sección "Servicios externos" del modal de configuración (P6).
 *
 * Esta es la comprobación que junta toda la cadena: el renderer pide los
 * proveedores y el estado por el puente IPC, el proceso main los pide al
 * backend real con el token compartido, y el panel los pinta. Si el puente
 * o el backend noodgieran, la sección queda vacía y esto falla.
 *
 * @returns {Promise<'ok'|'fail'>}
 */
async function checkExternalServices() {
  // El copy vive en el catálogo: el smoke no escribe texto de la interfaz.
  const es = require('../src/i18n/es.json');

  const abrir = await mainWindow.webContents.executeJavaScript(`(() => {
    const boton = [...document.querySelectorAll('button')]
      .find((b) => b.getAttribute('aria-label') === ${JSON.stringify(es['nav.openSettings'])});
    if (!boton) return 'sin-boton';
    boton.click();
    return 'ok';
  })()`);
  if (abrir !== 'ok') return 'fail';

  const seccion = await mainWindow.webContents.executeJavaScript(`(() => {
    const boton = [...document.querySelectorAll('[role="dialog"] nav button')]
      .find((b) => b.textContent.trim() === ${JSON.stringify(es['settings.ext.section'])});
    if (!boton) return 'sin-seccion';
    boton.click();
    return 'ok';
  })()`);
  if (seccion !== 'ok') return 'fail';

  // Las filas de estado aparecen cuando llegan los datos del backend.
  const filas = await mainWindow.webContents.executeJavaScript(`(async () => {
    const esperar = async (texto) => {
      for (let i = 0; i < 60; i++) {
        const hay = [...document.querySelectorAll('[role="dialog"] li')]
          .some((li) => li.textContent.includes(texto));
        if (hay) return true;
        await new Promise((r) => setTimeout(r, 250));
      }
      return false;
    };
    const clave = await esperar(${JSON.stringify(es['settings.ext.keyringLabel'])});
    const indice = await esperar(${JSON.stringify(es['settings.ext.embeddingsLabel'])});
    return clave && indice;
  })()`);

  return filas ? 'ok' : 'fail';
}

/**
 * Verifica la custodia de la clave del LLM (P4).
 *
 * Si el sistema operativo tiene un almacén de secretos, se hace el camino
 * completo: guardar, leer, comprobar que el archivo NO tiene la clave en
 * claro y borrar. Si no hay almacén (un contenedor sin keyring), la
 * comprobación se omite: no es un fallo de la app, es que el sistema no
 * ofrece dónde guardar el secreto.
 *
 * @returns {Promise<'ok'|'fail'|'skip'>}
 */
async function checkLlmKeyStore() {
  const store = new LlmKeyStore();
  const inicial = store.estado();
  if (!inicial || inicial.disponible !== true) return 'skip';

  const clave = 'sk-prueba-smoke-0000';
  const guardado = store.set(clave);
  if (!guardado || guardado.ok !== true) return 'fail';

  const leida = store.get();
  const estado = store.estado();
  const enClaro = require('node:fs')
    .readFileSync(store.archivo)
    .toString('utf8')
    .includes(clave);

  store.clear();
  const borrada = store.get() === null;

  const ok =
    leida === clave &&
    estado.configurada === true &&
    estado.final === '\u2022\u2022\u2022\u20220000' &&
    enClaro === false &&
    borrada === true;
  return ok ? 'ok' : 'fail';
}

/**
 * Verifica el camino feliz del canal de figuras: una figura real la baja el
 * proceso main con el token compartido y vuelve al renderer como base64.
 *
 * La cadena completa es la del contrato (S27): subida del bloque, receta,
 * alineación confirmada, job, polling, figura por `api:file` y `blob:` URL
 * en el renderer.
 *
 * OJO: la CSP de `index.html` tiene `img-src 'self' data:`, y eso bloquea
 * los `blob:` URL (Chromium: "Refused to load the image 'blob:...'"). Por eso
 * esta comprobación NO carga la imagen en un `<img>`: verificaría la CSP, no
 * el canal. La CSP tiene que admitir `blob:` para que la pantalla de
 * resultados pueda mostrar las figuras.
 *
 * @returns {Promise<'ok'|'skip'|'fail'>} - `skip` si el backend no está.
 */
async function checkFigureRoundTrip() {
  const listo = await esperarBackend(60);
  if (!listo) {
    if (MODO_EXTERNO) {
      // En modo externo el backend tiene que estar: está en otra parte por
      // decisión explícita, así que que no responda (o que el token no
      // coincida) NO es una comprobación que se pueda omitir: el round-trip
      // de la figura no se puede completar.
      console.error(
        '[smoke] el backend externo no respondió: el round-trip de la figura no se puede completar',
      );
      return 'fail';
    }
    console.error('[smoke] el backend no respondió: no se prueba la figura');
    return 'skip';
  }

  const headers = { 'X-Pythomics-Token': API_TOKEN };
  const base = BACKEND_URL;

  // 1) Un bloque mínimo, subido desde un directorio temporal.
  const temporal = fs.mkdtempSync(path.join(os.tmpdir(), 'pythomics-figura-'));
  const csv = path.join(temporal, 'bloque.csv');
  fs.writeFileSync(
    csv,
    ['sample,v1,v2,v3,v4']
      .concat(
        Array.from({ length: 8 }, (_, fila) =>
          [fila + 1, fila * 1.5, fila * -0.5, fila * 0.25, fila % 3].join(','),
        ),
      )
      .join('\n'),
  );

  let idReceta = null;
  let jobId = null;

  try {
    const form = new FormData();
    const blob = await openAsBlob(csv, { type: 'text/csv' });
    form.append('file', blob, 'bloque.csv');
    const subida = await fetch(`${base}/v1/archivos/`, {
      method: 'POST',
      body: form,
      headers,
    });
    if (!subida.ok) {
      console.error(
        '[smoke] no se pudo subir el bloque:',
        subida.status,
        await subida.text(),
      );
      return 'fail';
    }

    // 2) La receta.
    const receta = await fetch(`${base}/v1/datasets/`, {
      method: 'POST',
      headers: { ...headers, 'Content-Type': 'application/json' },
      body: JSON.stringify({ blocks: [{ name: 'bloque.csv', role: 'block' }] }),
    });
    if (!receta.ok) {
      console.error('[smoke] no se pudo crear la receta:', receta.status);
      return 'fail';
    }
    idReceta = (await receta.json()).id;

    // 2b) La alineación, confirmada explícitamente por el usuario (RF-2).
    const alineacion = await fetch(`${base}/v1/datasets/${idReceta}/align/`, {
      method: 'POST',
      headers: { ...headers, 'Content-Type': 'application/json' },
      body: JSON.stringify({ blocks: ['bloque.csv'], confirmed: true }),
    });
    if (!alineacion.ok) {
      console.error('[smoke] no se pudo alinear:', alineacion.status);
      return 'fail';
    }

    // 3) El job.
    const modelo = await fetch(`${base}/v1/model/`, {
      method: 'POST',
      headers: { ...headers, 'Content-Type': 'application/json' },
      body: JSON.stringify({
        dataset_id: idReceta,
        model_type: 'PCA',
        n_components: 2,
        seed: 7,
      }),
    });
    if (!modelo.ok) {
      console.error('[smoke] no se pudo encolar el job:', modelo.status);
      return 'fail';
    }
    jobId = (await modelo.json()).job_id;

    // 4) El polling, hasta que el job termine.
    let job = null;
    for (let intento = 0; intento < 120; intento += 1) {
      const consulta = await fetch(`${base}/v1/jobs/${jobId}/`, { headers });
      job = await consulta.json();
      if (['completed', 'failed', 'cancelled'].includes(job.status)) break;
      await new Promise((r) => setTimeout(r, 500));
    }
    if (!job || job.status !== 'completed') {
      console.error(
        '[smoke] el job no terminó:',
        job && job.status,
        JSON.stringify(job && job.error),
      );
      return 'fail';
    }
    const figura = job.result.figures[0];
    if (!figura) {
      console.error('[smoke] el job no produjo figuras');
      return 'fail';
    }

    // 5) La figura por el canal `api:file` y el blob: URL en el renderer.
    const porCanal = await mainWindow.webContents.executeJavaScript(
      `window.pyxAPI.api.getFigure(${JSON.stringify(jobId)}, ${JSON.stringify(figura.name)})`,
    );
    if (!porCanal || !porCanal.ok || !porCanal.data) {
      console.error('[smoke] el canal de figuras no devolvió la figura');
      return 'fail';
    }
    const base64 = porCanal.data.dataBase64;
    if (!base64 || !base64.startsWith('iVBOR')) {
      console.error('[smoke] la figura no es un PNG válido');
      return 'fail';
    }
    const blobUrl = await mainWindow.webContents.executeJavaScript(
      `(() => { const bin = atob(${JSON.stringify(base64)}); ` +
        `const bytes = new Uint8Array(bin.length); ` +
        `for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i); ` +
        `return URL.createObjectURL(new Blob([bytes], { type: 'image/png' })); })()`,
    );
    if (!blobUrl || !blobUrl.startsWith('blob:')) {
      console.error('[smoke] el renderer no pudo armar el blob: URL');
      return 'fail';
    }

    // 5b) La imagen se carga de verdad en el renderer. Esto es lo que
    // atrapa una CSP que no permita los blob: URL: el `img.onerror` salta
    // y la figura nunca se ve, aunque el canal funcione.
    const imagenCarga = await mainWindow.webContents.executeJavaScript(
      `new Promise((resolve) => {
         const img = new Image();
         img.onload = () => resolve(img.naturalWidth > 0);
         img.onerror = () => resolve(false);
         img.src = ${JSON.stringify(blobUrl)};
       })`,
    );
    if (!imagenCarga) {
      console.error('[smoke] el renderer no pudo cargar la imagen blob:');
      return 'fail';
    }

    console.log(
      `[smoke] figura del job ${jobId}: ${figura.name} ` +
        `(${base64.length} bytes base64)`,
    );
    return 'ok';
  } finally {
    // El smoke no deja basura: borra el archivo, la receta y el job.
    await limpiarPrueba(base, headers, idReceta, jobId);
    fs.rmSync(temporal, { recursive: true, force: true });
  }
}

/**
 * Borra lo que el smoke creó en el backend: el archivo, la receta y el
 * directorio del job.
 *
 * @param {string} base
 * @param {Record<string, string>} headers
 * @param {string | null} idReceta
 * @param {string | null} jobId
 * @param {string[]} [archivos] - Nombres de los archivos subidos.
 * @returns {Promise<void>}
 */
async function limpiarPrueba(base, headers, idReceta, jobId, archivos) {
  const nombres = archivos && archivos.length > 0 ? archivos : ['bloque.csv'];
  try {
    for (const nombre of nombres) {
      await fetch(
        `${base}/v1/archivos/?nombre_archivo=${encodeURIComponent(nombre)}`,
        {
          method: 'DELETE',
          headers,
        },
      );
    }
    if (idReceta) {
      await fetch(`${base}/v1/datasets/${idReceta}/`, {
        method: 'DELETE',
        headers,
      });
    }
    if (jobId && backendDataDir) {
      fs.rmSync(path.join(backendDataDir, 'jobs', jobId), {
        recursive: true,
        force: true,
      });
    }
  } catch (err) {
    console.error('[smoke] no se pudo limpiar la prueba:', err.message);
  }
}

/**
 * Sube un bloque CSV al backend (multipart/form-data).
 *
 * @param {string} base
 * @param {Record<string, string>} headers
 * @param {string} ruta
 * @param {string} nombre
 * @returns {Promise<boolean>}
 */
async function subirBloque(base, headers, ruta, nombre) {
  const form = new FormData();
  const blob = await openAsBlob(ruta, { type: 'text/csv' });
  form.append('file', blob, nombre);
  const res = await fetch(`${base}/v1/archivos/`, {
    method: 'POST',
    body: form,
    headers,
  });
  if (!res.ok) {
    console.error(
      '[smoke] no se pudo subir el bloque',
      nombre,
      res.status,
      await res.text(),
    );
    return false;
  }
  return true;
}

/**
 * Encola un job y espera a que termine.
 *
 * @param {string} base
 * @param {Record<string, string>} headers
 * @param {string} idReceta
 * @param {string} modelo - 'PCA' o 'DIABLO'.
 * @param {{block: string, column: string} | null} target
 * @param {number} nComponentes
 * @returns {Promise<{jobId: string, job: any} | null>}
 */
async function correrJob(base, headers, idReceta, modelo, target, nComponentes) {
  const cuerpo = {
    dataset_id: idReceta,
    model_type: modelo,
    n_components: nComponentes,
    seed: 7,
  };
  if (target) cuerpo.target = target;

  const res = await fetch(`${base}/v1/model/`, {
    method: 'POST',
    headers: { ...headers, 'Content-Type': 'application/json' },
    body: JSON.stringify(cuerpo),
  });
  if (!res.ok) {
    console.error('[smoke] no se pudo encolar el job:', modelo, res.status);
    return null;
  }
  const jobId = (await res.json()).job_id;

  for (let intento = 0; intento < 240; intento += 1) {
    const consulta = await fetch(`${base}/v1/jobs/${jobId}/`, { headers });
    const job = await consulta.json();
    if (['completed', 'failed', 'cancelled'].includes(job.status)) {
      return { jobId, job };
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  console.error('[smoke] el job no terminó:', modelo);
  return { jobId, job: null };
}

/**
 * SHA-256 de los bytes que sirve el backend para una figura.
 *
 * @param {string} base
 * @param {Record<string, string>} headers
 * @param {string} jobId
 * @param {string} name
 * @returns {Promise<string|null>}
 */
async function sha256DeFigura(base, headers, jobId, name) {
  const res = await fetch(
    `${base}/v1/files/${encodeURIComponent(jobId)}/${encodeURIComponent(name)}.png`,
    { headers },
  );
  if (!res.ok) return null;
  const buffer = Buffer.from(await res.arrayBuffer());
  return crypto.createHash('sha256').update(buffer).digest('hex');
}

/**
 * SHA-256 de un archivo del disco.
 *
 * @param {string} ruta
 * @returns {string|null}
 */
function sha256DeArchivo(ruta) {
  try {
    return crypto
      .createHash('sha256')
      .update(fs.readFileSync(ruta))
      .digest('hex');
  } catch {
    return null;
  }
}

/**
 * Verifica la exportación de figuras al disco (S6.1, S6.2).
 *
 * Esta es la prueba del hecho que importa: los BYTES del PNG llegan al
 * disco con el nombre esperado. En Playwright no se puede (ahí no corre
 * el proceso main de Electron), así que vive acá, contra la app real.
 *
 * La costura `PYTHOMICS_EXPORT_DIR` salta el diálogo nativo: en el
 * contenedor del smoke no hay xdg-desktop-portal y el diálogo colgaría.
 * El smoke la activa él mismo, con un directorio temporal.
 *
 * Lo que se comprueba:
 *   1) `file:save` escribe un PNG cuyo SHA-256 coincide con el que
 *      sirve el backend.
 *   2) `file:save-all` escribe TODAS las figuras de la corrida, cada una
 *      con sus bytes, sin pisarse entre sí.
 *   3) una segunda exportación NO pisa lo anterior: los nombres que ya
 *      existen se renombran con `-2` (S2.3).
 *
 * @returns {Promise<'ok'|'skip'|'fail'>}
 */
async function checkExportFigures() {
  const listo = await esperarBackend(60);
  if (!listo) {
    if (MODO_EXTERNO) {
      console.error(
        '[smoke] el backend externo no respondió: la exportación no se puede comprobar',
      );
      return 'fail';
    }
    console.error('[smoke] el backend no respondió: no se prueba la exportación');
    return 'skip';
  }

  const headers = { 'X-Pythomics-Token': API_TOKEN };
  const base = BACKEND_URL;

  const temporal = fs.mkdtempSync(path.join(os.tmpdir(), 'pythomics-export-'));
  const exportDir = path.join(temporal, 'export');
  fs.mkdirSync(exportDir, { recursive: true });

  const archivos = ['bloque.csv', 'bloque2.csv', 'meta.csv'];
  const jobs = [];
  let idReceta = null;
  let jobId = null;

  try {
    // 1) Dos bloques numéricos y una tabla de metadata con la clase.
    fs.writeFileSync(
      path.join(temporal, 'bloque.csv'),
      ['sample,v1,v2,v3,v4']
        .concat(
          Array.from({ length: 12 }, (_, i) =>
            [i + 1, i * 1.5, i * -0.5, i * 0.25, (i % 3) + 0.5].join(','),
          ),
        )
        .join('\n'),
    );
    fs.writeFileSync(
      path.join(temporal, 'bloque2.csv'),
      ['sample,w1,w2,w3,w4']
        .concat(
          Array.from({ length: 12 }, (_, i) =>
            [i + 1, i * -0.25, i * 0.75, i * 0.5, (i % 4) + 0.25].join(','),
          ),
        )
        .join('\n'),
    );
    fs.writeFileSync(
      path.join(temporal, 'meta.csv'),
      ['sample,clase']
        .concat(
          Array.from({ length: 12 }, (_, i) =>
            [i + 1, i % 2 === 0 ? 'a' : 'b'].join(','),
          ),
        )
        .join('\n'),
    );

    for (const nombre of archivos) {
      const ok = await subirBloque(
        base,
        headers,
        path.join(temporal, nombre),
        nombre,
      );
      if (!ok) return 'fail';
    }

    // 2) La receta: dos bloques de variables y la tabla de metadata.
    const receta = await fetch(`${base}/v1/datasets/`, {
      method: 'POST',
      headers: { ...headers, 'Content-Type': 'application/json' },
      body: JSON.stringify({
        blocks: [
          { name: 'bloque.csv', role: 'block' },
          { name: 'bloque2.csv', role: 'block' },
          { name: 'meta.csv', role: 'metadata' },
        ],
      }),
    });
    if (!receta.ok) {
      console.error('[smoke] no se pudo crear la receta:', receta.status);
      return 'fail';
    }
    idReceta = (await receta.json()).id;

    // 3) La alineación, confirmada explícitamente (RF-2).
    const alineacion = await fetch(`${base}/v1/datasets/${idReceta}/align/`, {
      method: 'POST',
      headers: { ...headers, 'Content-Type': 'application/json' },
      body: JSON.stringify({ blocks: archivos, confirmed: true }),
    });
    if (!alineacion.ok) {
      console.error('[smoke] no se pudo alinear:', alineacion.status);
      return 'fail';
    }

    // 4) El job. Se intenta el DIABLO (4 figuras): si el backend no tiene
    //    R (la imagen `base` del smoke no lo tiene), se cae al PCA, que
    //    genera un sample plot por bloque.
    let job = null;
    const diablo = await correrJob(
      base,
      headers,
      idReceta,
      'DIABLO',
      { block: 'meta.csv', column: 'clase' },
      2,
    );
    if (diablo) {
      jobs.push(diablo.jobId);
      job = diablo.job;
    }
    if (!job || job.status !== 'completed') {
      console.log(
        '[smoke] el DIABLO no corrió (R no disponible): la exportación se prueba con el PCA',
      );
      const pca = await correrJob(base, headers, idReceta, 'PCA', null, 2);
      if (!pca) return 'fail';
      jobs.push(pca.jobId);
      jobId = pca.jobId;
      job = pca.job;
    } else {
      jobId = diablo.jobId;
    }
    if (!job || job.status !== 'completed') {
      console.error('[smoke] el job no terminó:', job && job.status);
      return 'fail';
    }

    const figuras = (job.result && job.result.figures) || [];
    if (figuras.length === 0) {
      console.error('[smoke] el job no produjo figuras');
      return 'fail';
    }
    const nombres = figuras.map((figura) => figura.name);
    console.log(
      `[smoke] job ${jobId}: ${nombres.length} figuras (${nombres.join(', ')})`,
    );

    // 5) Los bytes que sirve el backend: son los que tienen que llegar
    //    al disco.
    const esperados = {};
    for (const nombre of nombres) {
      const hash = await sha256DeFigura(base, headers, jobId, nombre);
      if (!hash) {
        console.error('[smoke] el backend no sirvió la figura', nombre);
        return 'fail';
      }
      esperados[nombre] = hash;
    }

    // 6) La costura de prueba: sin diálogo, directo al directorio.
    process.env.PYTHOMICS_EXPORT_DIR = exportDir;

    // 7) `file:save`: un PNG con el SHA-256 del backend.
    const una = await mainWindow.webContents.executeJavaScript(
      `window.pyxAPI.file.save(${JSON.stringify(jobId)}, ${JSON.stringify(nombres[0])})`,
    );
    if (!una || !una.ok || una.canceled || !una.path) {
      console.error('[smoke] file:save no exportó:', JSON.stringify(una));
      return 'fail';
    }
    if (!fs.existsSync(una.path)) {
      console.error('[smoke] el archivo exportado no existe:', una.path);
      return 'fail';
    }
    if (sha256DeArchivo(una.path) !== esperados[nombres[0]]) {
      console.error('[smoke] el archivo exportado no coincide con el del backend');
      return 'fail';
    }
    if (una.renamed) {
      console.error('[smoke] la primera exportación no debería renombrarse');
      return 'fail';
    }

    // 8) `file:save-all`: todas las figuras de la corrida.
    const todas = await mainWindow.webContents.executeJavaScript(
      `window.pyxAPI.file.saveAll(${JSON.stringify(jobId)}, ${JSON.stringify(nombres)})`,
    );
    if (!todas || !todas.ok || todas.canceled) {
      console.error('[smoke] file:save-all no exportó:', JSON.stringify(todas));
      return 'fail';
    }
    if (todas.written !== nombres.length || todas.files.length !== nombres.length) {
      console.error(
        '[smoke] file:save-all no escribió todas las figuras:',
        todas.written,
        'de',
        nombres.length,
      );
      return 'fail';
    }
    for (const nombre of nombres) {
      const ruta = path.join(exportDir, `${nombre}.png`);
      if (!fs.existsSync(ruta)) {
        console.error('[smoke] falta la figura exportada:', ruta);
        return 'fail';
      }
      if (sha256DeArchivo(ruta) !== esperados[nombre]) {
        console.error('[smoke] la figura exportada no coincide:', nombre);
        return 'fail';
      }
    }
    // Los nombres de la corrida no se pisan entre sí (S2.2).
    const escritos = new Set(todas.files.map((ruta) => path.basename(ruta)));
    if (escritos.size !== nombres.length) {
      console.error('[smoke] las figuras exportadas se pisaron entre sí');
      return 'fail';
    }

    // 9) Una segunda exportación NO pisa lo anterior (S2.3).
    const segunda = await mainWindow.webContents.executeJavaScript(
      `window.pyxAPI.file.saveAll(${JSON.stringify(jobId)}, ${JSON.stringify(nombres)})`,
    );
    if (!segunda || !segunda.ok) {
      console.error('[smoke] la segunda exportación falló');
      return 'fail';
    }
    if (!segunda.renamed) {
      console.error('[smoke] la segunda exportación debería haber renombrado');
      return 'fail';
    }
    for (const nombre of nombres) {
      const original = path.join(exportDir, `${nombre}.png`);
      const renombrado = path.join(exportDir, `${nombre}-2.png`);
      if (!fs.existsSync(renombrado)) {
        console.error('[smoke] no se creó el archivo con sufijo:', renombrado);
        return 'fail';
      }
      if (sha256DeArchivo(original) !== esperados[nombre]) {
        console.error('[smoke] la segunda exportación pisó el archivo original');
        return 'fail';
      }
    }

    console.log(
      `[smoke] exportación verificada en ${exportDir}: ` +
        `${nombres.length} figuras, la segunda corrida con sufijo -2`,
    );
    return 'ok';
  } catch (err) {
    console.error('[smoke] la exportación falló:', err.message);
    return 'fail';
  } finally {
    delete process.env.PYTHOMICS_EXPORT_DIR;
    for (const id of jobs) {
      if (backendDataDir) {
        fs.rmSync(path.join(backendDataDir, 'jobs', id), {
          recursive: true,
          force: true,
        });
      }
    }
    await limpiarPrueba(base, headers, idReceta, jobId, archivos);
    fs.rmSync(temporal, { recursive: true, force: true });
  }
}

/**
 * Espera a que el backend responda el healthcheck.
 *
 * @param {number} intentos
 * @returns {Promise<boolean>}
 */
async function esperarBackend(intentos) {
  for (let i = 0; i < intentos; i += 1) {
    try {
      const res = await fetch(`${BACKEND_URL}/v1/health`, {
        headers: { 'X-Pythomics-Token': API_TOKEN },
      });
      if (res.ok) return true;
    } catch {
      // todavia no esta levantado
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  return false;
}

/**
 * Smoke de producción.
 *
 * Con PYTHOMICS_SMOKE=1 la app arranca contra el build compilado, verifica
 * que el renderer montó y que la CSP no bloqueó nada, y sale con código 0/1.
 *
 * Existe porque la build de producción estuvo rota (origen file:// opaco →
 * la CSP bloqueaba el bundle entero) y nadie lo notó: toda la sesión se
 * desarrolló con `npm run dev`, donde el build roto no se manifiesta.
 *
 * Uso:  npm run smoke
 */
function setupSmokeCheck() {
  if (process.env.PYTHOMICS_SMOKE !== '1') return;

  const violations = [];
  mainWindow.webContents.on('console-message', (_event, level, message) => {
    if (/Content Security Policy|Refused to/i.test(message)) {
      violations.push(String(message).slice(0, 300));
    }
  });

  mainWindow.webContents.on('did-finish-load', async () => {
    // Dar tiempo a que React monte.
    await new Promise((resolve) => setTimeout(resolve, 1500));

    let info = null;
    try {
      info = await mainWindow.webContents.executeJavaScript(`({
        url: location.href,
        origin: location.origin,
        theme: document.documentElement.getAttribute('data-theme'),
        rootLen: (document.getElementById('root') || {}).innerHTML?.length ?? -1,
        h1: (document.querySelector('h1') || {}).textContent ?? null,
      })`);
    } catch (err) {
      console.error('[smoke] no se pudo evaluar el renderer:', err.message);
    }

    const checks = [
      ['el renderer montó', Boolean(info && info.rootLen > 0)],
      ['hay un <h1> en la página', Boolean(info && info.h1)],
      ['el tema se aplicó', Boolean(info && info.theme)],
      ['sin violaciones de CSP', violations.length === 0],
      ['el log se rota al superar el tope', checkLogRotation()],
      ['el canal de figuras valida el nombre', await checkFigureChannel()],
    ];

    checks.push([
      'la sección de Servicios externos carga el estado real',
      (await checkExternalServices()) === 'ok',
    ]);

    const custodia = await checkLlmKeyStore();
    if (custodia === 'skip') {
      console.log(
        '[smoke] OMITIDA  la custodia de la clave del LLM (el sistema no tiene almacén de secretos)',
      );
    } else {
      checks.push(['la custodia de la clave del LLM', custodia === 'ok']);
    }

    // El camino feliz de las figuras necesita el backend: si no está, la
    // comprobación se omite (y se dice) en vez de dar un falso negativo.
    const figura = await checkFigureRoundTrip();
    if (figura === 'skip') {
      console.log(
        '[smoke] OMITIDA  el canal de figuras entrega la figura (el backend no respondió)',
      );
    } else {
      checks.push(['el canal de figuras entrega la figura', figura === 'ok']);
    }

    // La exportación al disco es la única comprobación que prueba que los
    // BYTES de la figura llegan al disco (S6.2).
    const exportacion = await checkExportFigures();
    if (exportacion === 'skip') {
      console.log(
        '[smoke] OMITIDA  la exportación escribe las figuras al disco (el backend no respondió)',
      );
    } else {
      checks.push([
        'la exportación escribe las figuras al disco',
        exportacion === 'ok',
      ]);
    }

    if (!isDev) {
      checks.push([
        'origen real app:// (no file:// opaco)',
        Boolean(info && info.origin === 'app://pythomics'),
      ]);
    }

    console.log(`[smoke] ${JSON.stringify(info)}`);
    let ok = true;
    for (const [name, passed] of checks) {
      console.log(`[smoke] ${passed ? 'OK   ' : 'FALLA'} ${name}`);
      if (!passed) ok = false;
    }
    for (const v of violations) {
      console.error('[smoke] violacion CSP:', v);
    }

    // El backend se detiene antes de salir: si queda vivo, ocupa el puerto
    // 8501 y la próxima corrida del smoke no puede arrancar el suyo.
    if (backend) await backend.stop();

    app.exit(ok ? 0 : 1);
  });
}

let mainWindow = null;
/** @type {BackendManager | null} */
let backend = null;
/**
 * Directorio de datos del backend.
 *
 * Lo usa el smoke para borrar el directorio del job de prueba: es el
 * directorio del propio backend (`<data>/jobs/<job_id>`), no un dato del
 * usuario.
 */
let backendDataDir = null;

/**
 * Sirve dist/ bajo app://pythomics/.
 *
 * El guard de path traversal es explícito: aunque el esquema sea privileges,
 * una ruta con '..' no debe poder salirse de dist/.
 */
function registerAppProtocol() {
  protocol.handle(APP_SCHEME, async (request) => {
    let pathname;
    try {
      pathname = decodeURIComponent(new URL(request.url).pathname);
    } catch {
      return new Response('Bad Request', { status: 400 });
    }

    const relative = pathname.replace(/^\/+/, '') || 'index.html';
    const resolved = path.resolve(path.join(DIST_DIR, relative));

    if (resolved !== DIST_DIR && !resolved.startsWith(DIST_DIR + path.sep)) {
      console.error('[main] path traversal bloqueado:', request.url);
      return new Response('Forbidden', { status: 403 });
    }

    return net.fetch(pathToFileURL(resolved).toString());
  });
}

function createWindow() {
  mainWindow = new BrowserWindow({
    // Sin `title`: la ventana sigue el <title> del documento, que app-init.js
    // ajusta al idioma antes del primer paint.
    width: 1280,
    height: 800,
    minWidth: 1024,
    minHeight: 700,
    backgroundColor: '#f8fafc',
    show: false, // se muestra manualmente cuando el backend está listo
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      // El sandbox del renderer se desactiva en Wayland estricto para
      // evitar crashes del preload. contextIsolation=true sigue
      // protegiendo al renderer del main process. Opt-in al sandbox
      // estricto con PYTHOMICS_STRICT_SANDBOX=1.
      sandbox: wantsStrictSandbox,
      webSecurity: true,
    },
  });

  if (isDev) {
    mainWindow.loadURL('http://127.0.0.1:5173');
    mainWindow.webContents.openDevTools({ mode: 'detach' });
  } else {
    // Origen real (app://pythomics) en vez de file://, para que la CSP
    // pueda usar 'self' sin relajar la política.
    mainWindow.loadURL(`${APP_SCHEME}://${APP_HOST}/index.html`);
  }

  // Diagnóstico: log de eventos del renderer para detectar crashes temprano
  mainWindow.webContents.on('render-process-gone', (_event, details) => {
    console.error('[main] render-process-gone:', details);
  });
  mainWindow.webContents.on('did-fail-load', (_event, errorCode, errorDescription, validatedURL) => {
    console.error('[main] did-fail-load:', errorCode, errorDescription, validatedURL);
  });
  mainWindow.webContents.on('preload-error', (_event, preloadPath, error) => {
    console.error('[main] preload-error:', preloadPath, error);
  });
  mainWindow.webContents.on('console-message', (_event, level, message, line, source) => {
    const tag = level >= 2 ? 'error' : 'log';
    console[tag](`[renderer] ${source}:${line} ${message}`);
  });

  mainWindow.on('closed', () => {
    mainWindow = null;
  });

  // Abrir links externos en el navegador del sistema
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: 'deny' };
  });
}

/**
 * Registra los handlers IPC y conecta los eventos del backend al renderer.
 */
function setupIpc() {
  if (!backend) return;

  // Forward de logs del subproceso al renderer
  backend.on('log', (entry) => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send('backend:log', entry);
    }
  });

  backend.on('exit', (info) => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send('backend:exit', info);
    }
  });

  backend.on('error', (err) => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send('backend:error', err);
    }
  });

  ipcMain.handle('backend:status', () => ({
    // En modo externo no hay subproceso: el estado real está en
    // `externalReady` (el health del backend de afuera respondió 200).
    running: backend ? backend.process !== null || backend.externalReady : false,
    port: BACKEND_PUERTO,
    logPath: backend ? backend.logPath : null,
    startError: backend ? backend.startError : null,
  }));

  ipcMain.handle('backend:restart', async () => {
    if (!backend) return { ok: false, error: 'Backend no inicializado' };
    // En modo externo el backend no es de la app: no lo spawnea la app, y
    // la app no debería invocar Docker. Lo levanta y lo apaga quien lo
    // levantó.
    if (MODO_EXTERNO) {
      return {
        ok: false,
        error:
          'El backend externo no se puede reiniciar desde la app: no es un ' +
          'proceso de Py-Omics Studio. Reiniciá el contenedor del backend ' +
          '(docker compose restart backend).',
      };
    }
    await backend.stop();
    try {
      await backend.start();
      return { ok: true };
    } catch (err) {
      return { ok: false, error: err.message };
    }
  });

  // --- Custodia de la clave del LLM ---
  //
  // El renderer NUNCA recibe la clave: solo el estado (si hay, y cómo
  // termina). La clave se pega a la cabecera de la petición en este proceso.
  const llmKeys = new LlmKeyStore();

  ipcMain.handle('llm:key-status', async () => llmKeys.estado());

  ipcMain.handle('llm:key-set', async (_event, payload) => {
    const clave = payload && typeof payload.clave === 'string' ? payload.clave : '';
    return llmKeys.set(clave);
  });

  ipcMain.handle('llm:key-clear', async () => llmKeys.clear());

  // Proxy HTTP al backend local — evita exponer el puerto al renderer
  ipcMain.handle('api:request', async (_event, payload) => {
    const method = (payload && payload.method) || 'GET';
    const apiPath = (payload && payload.path) || '/';
    const body = payload ? payload.body : undefined;

    const url = `${BACKEND_URL}${apiPath}`;
    const init = {
      method,
      headers: {
        'Content-Type': 'application/json',
        'X-Pythomics-Token': API_TOKEN,
      },
    };
    // La clave del proveedor solo viaja a las rutas que la necesitan, y solo
    // si el backend es local: mandarla a un host remoto la expondría.
    if (pideClaveLlm(apiPath) && esLoopback(BACKEND_URL)) {
      const clave = llmKeys.get();
      if (clave) init.headers['X-Pythomics-LLM-Key'] = clave;
    }
    if (body !== undefined && body !== null) {
      init.body = typeof body === 'string' ? body : JSON.stringify(body);
    }

    try {
      const res = await fetch(url, init);
      const contentType = res.headers.get('content-type') || '';
      const data = contentType.includes('application/json')
        ? await res.json().catch(() => null)
        : await res.text();
      return { ok: res.ok, status: res.status, data };
    } catch (err) {
      return { ok: false, status: 0, error: err.message };
    }
  });

  // Subida de archivos: el backend espera multipart/form-data, no JSON.
  // Va aparte de `api:request` porque esa ruta siempre manda
  // Content-Type: application/json.
  ipcMain.handle('api:upload', async (_event, payload) => {
    const filePath = (payload && payload.path) || '';
    const filename = (payload && payload.filename) || '';
    const content =
      payload && typeof payload.content === 'string' ? payload.content : '';

    // El canal de subida tiene un único destino: la ingesta de archivos.
    const apiPath = '/v1/archivos/';
    const url = `${BACKEND_URL}${apiPath}`;
    try {
      const form = new FormData();
      // El MIME se deriva de la extensión: el dropzone acepta .csv y .tsv
      // (RB-14), y mandarlos todos como text/csv sería incorrecto para
      // los tab-separados.
      const mime = filename.toLowerCase().endsWith('.tsv')
        ? 'text/tab-separated-values'
        : 'text/csv';

      // `openAsBlob` devuelve un Blob backed por el archivo: fetch arma el
      // cuerpo multipart leyéndolo del disco, sin copiarlo entero al heap.
      // Si no hay ruta (assets estáticos), se conserva el fallback de
      // contenido que enviaba el renderer.
      const blob = filePath
        ? await openAsBlob(filePath, { type: mime })
        : new Blob([content], { type: mime });
      form.append('file', blob, filename);
      // OJO: NO setear Content-Type a mano. fetch lo arma con el boundary
      // correcto; si se define a mano, el boundary queda mal y FastAPI
      // rechaza el archivo.
      const res = await fetch(url, {
        method: 'POST',
        body: form,
        headers: { 'X-Pythomics-Token': API_TOKEN },
      });
      const contentType = res.headers.get('content-type') || '';
      const data = contentType.includes('application/json')
        ? await res.json().catch(() => null)
        : await res.text();
      return { ok: res.ok, status: res.status, data };
    } catch (err) {
      return { ok: false, status: 0, error: err.message };
    }
  });

  // Canal de las figuras (S27).
  //
  // `api:request` devuelve JSON o texto: una figura es binaria, así que
  // viaja por su propio canal. El proceso main es el único que conoce el
  // puerto y el token compartido; el renderer solo recibe el PNG en base64
  // y arma un `blob:` URL con él.
  ipcMain.handle('api:file', async (_event, payload) => {
    const jobId = (payload && payload.jobId) || '';
    const name = (payload && payload.name) || '';

    // El nombre va a una URL: se valida antes de construirla.
    if (!identificadorSeguro(jobId) || !nombreFiguraSeguro(name)) {
      return {
        ok: false,
        status: 0,
        error: 'identificador de job o nombre de figura inválido',
      };
    }

    const url =
      `${BACKEND_URL}/v1/files/` +
      `${encodeURIComponent(jobId)}/${encodeURIComponent(name)}.png`;

    try {
      const res = await fetch(url, {
        headers: { 'X-Pythomics-Token': API_TOKEN },
      });
      const contentType = res.headers.get('content-type') || '';

      if (!res.ok) {
        // El backend responde el sobre de error en JSON: se reenvía tal
        // cual para que el renderer lo traduzca por `message_key`.
        const data = contentType.includes('application/json')
          ? await res.json().catch(() => null)
          : await res.text();
        return { ok: false, status: res.status, data };
      }

      const buffer = Buffer.from(await res.arrayBuffer());
      return {
        ok: true,
        status: res.status,
        data: {
          mime: contentType || 'image/png',
          dataBase64: buffer.toString('base64'),
        },
      };
    } catch (err) {
      return { ok: false, status: 0, error: err.message };
    }
  });

  // ─── Exportación de figuras al disco ─────────────────────────────────────
  //
  // El renderer NO manda rutas: el payload es solo `{jobId, name}` (o la
  // lista de nombres para la exportación masiva). El destino lo decide el
  // usuario en el diálogo nativo, y el proceso main baja los bytes con el
  // token compartido y los escribe con `fs` (S3.2, S3.3).
  //
  // Sin esta frontera, el renderer tendría un primitivo de escritura
  // arbitraria — y el sandbox del renderer está desactivado en Wayland
  // estricto (`main.cjs`, `sandbox: wantsStrictSandbox`).

  /**
   * Exporta UNA figura.
   *
   * Payload: `{jobId, name, kind}` — el nombre va SIN extensión (la
   * extensión sale del `content-type` de la respuesta) y `kind` dice qué
   * artefacto es (`figura`, lo de siempre, o `reporte`).
   *
   * Respuesta:
   *   - `canceled: true` → el usuario cerró el diálogo (NO es un error).
   *   - `ok: true` → `path` con la ruta escrita, `written: 1` y
   *     `renamed` si hubo que agregar el sufijo `-2`, `-3`…
   *   - `ok: false` → `error` con el detalle (red o escritura).
   */
  ipcMain.handle('file:save', async (_event, payload) => {
    const jobId = (payload && payload.jobId) || '';
    const name = (payload && payload.name) || '';
    // El tipo de artefacto: `figura` (lo de siempre) o `reporte`. Lo
    // decide el renderer; la URL la arma ESTE proceso, y el renderer
    // nunca manda rutas.
    const kind = payload && payload.kind === 'reporte' ? 'reporte' : 'figura';
    const esReporte = kind === 'reporte';

    const cancelado = {
      ok: false,
      canceled: true,
      path: null,
      written: 0,
      renamed: false,
      bytes: 0,
    };
    const fallo = (error) => ({
      ok: false,
      canceled: false,
      path: null,
      written: 0,
      renamed: false,
      bytes: 0,
      error,
    });

    if (!identificadorSeguro(jobId) || !nombreFiguraSeguro(name)) {
      return fallo('identificador de job o nombre de figura inválido');
    }

    let artefacto;
    try {
      artefacto = await bajarArtefacto(jobId, name, kind);
    } catch (err) {
      return fallo(err.message);
    }

    const extension = extensionDesdeMime(artefacto.contentType);
    const nombreArchivo = `${name}.${extension}`;

    // Costura de prueba: no hay usuario frente al diálogo, así que acá sí rige
    // "nunca pisar" (S2.3). En producción manda lo que el usuario confirmó.
    const dirPrueba = directorioExportacion();
    let destino;
    let renombrada = false;
    if (dirPrueba) {
      const libre = rutaLibre(path.join(dirPrueba, nombreArchivo));
      if (!libre) {
        return fallo('no hay ningún nombre libre para el archivo');
      }
      destino = libre.ruta;
      renombrada = libre.renombrada;
    } else {
      const eleccion = await dialog.showSaveDialog(mainWindow, {
        title: esReporte ? 'Guardar el reporte PDF' : 'Exportar la figura',
        defaultPath: nombreArchivo,
        filters: [filtroDesdeExtension(extension)],
      });
      if (eleccion.canceled || !eleccion.filePath) {
        return cancelado;
      }
      destino = eleccion.filePath;
      // Si el usuario escribió el nombre sin extensión, se agrega la del
      // mime de la respuesta.
      if (path.extname(destino) === '') {
        destino = `${destino}.${extension}`;
      }
      // El diálogo del sistema YA preguntó "existe, ¿reemplazar?". Si el
      // usuario confirmó, se escribe en esa ruta: reemplazarla por
      // `nombre-2.png` sería desobedecer una intención explícita. El sufijo
      // sin preguntar queda para la exportación masiva, que no abre un
      // diálogo por archivo.
    }

    try {
      fs.mkdirSync(path.dirname(destino), { recursive: true });
      fs.writeFileSync(destino, artefacto.buffer);
    } catch (err) {
      return fallo(err.message);
    }

    registrarDestino(claveDestino(jobId, name), destino);

    return {
      ok: true,
      canceled: false,
      path: destino,
      written: 1,
      renamed: renombrada,
      bytes: artefacto.buffer.length,
    };
  });

  /**
   * Exporta TODAS las figuras de la corrida a una carpeta.
   *
   * Payload: `{jobId, names}` — los NOMBRES de las figuras (sin
   * extensión). El renderer no manda ninguna ruta.
   *
   * La exportación masiva no abre un diálogo por archivo: por eso nunca
   * pisa lo que ya está en la carpeta (el nombre se renombra con `-2`,
   * `-3`… si existe) y el resultado dice cuántos archivos se escribieron
   * y si alguno se renombró (S2.3).
   */
  ipcMain.handle('file:save-all', async (_event, payload) => {
    const jobId = (payload && payload.jobId) || '';
    const nombres =
      payload && Array.isArray(payload.names) ? payload.names : [];

    const cancelado = {
      ok: false,
      canceled: true,
      directory: null,
      written: 0,
      renamed: false,
      files: [],
      failed: [],
    };
    const fallo = (error) => ({
      ok: false,
      canceled: false,
      directory: null,
      written: 0,
      renamed: false,
      files: [],
      failed: [],
      error,
    });

    if (!identificadorSeguro(jobId) || nombres.length === 0) {
      return fallo('identificador de job inválido o lista de figuras vacía');
    }
    if (!nombres.every((nombre) => nombreFiguraSeguro(nombre))) {
      return fallo('nombre de figura inválido');
    }

    let destino;
    const dirPrueba = directorioExportacion();
    if (dirPrueba) {
      destino = dirPrueba;
    } else {
      const eleccion = await dialog.showOpenDialog(mainWindow, {
        title: 'Exportar todas las figuras',
        properties: ['openDirectory'],
      });
      if (
        eleccion.canceled ||
        !eleccion.filePaths ||
        eleccion.filePaths.length === 0
      ) {
        return cancelado;
      }
      destino = eleccion.filePaths[0];
    }

    const archivos = [];
    const fallidas = [];
    let renombrada = false;

    for (const nombre of nombres) {
      try {
        const figura = await bajarArtefacto(jobId, nombre);
        const extension = extensionDesdeMime(figura.contentType);
        const libre = rutaLibre(
          path.join(destino, `${nombre}.${extension}`),
        );
        if (!libre) {
          fallidas.push(nombre);
          continue;
        }
        fs.mkdirSync(path.dirname(libre.ruta), { recursive: true });
        fs.writeFileSync(libre.ruta, figura.buffer);
        if (libre.renombrada) renombrada = true;
        archivos.push(libre.ruta);
      } catch (err) {
        console.error('[main] no se pudo exportar la figura', nombre, err.message);
        fallidas.push(nombre);
      }
    }

    // Sin revelar nada: "mostrar en carpeta" es una acción del usuario, no una
    // reacción del programa. Abrir el explorador en cada exportación roba el
    // foco en mitad de la lectura de resultados.
    registrarDestino(claveDestino(jobId, '*'), destino);

    return {
      ok: fallidas.length === 0,
      canceled: false,
      directory: destino,
      written: archivos.length,
      renamed: renombrada,
      files: archivos,
      failed: fallidas,
      error:
        fallidas.length > 0
          ? `no se pudieron exportar: ${fallidas.join(', ')}`
          : undefined,
    };
  });

  /**
   * Muestra el último destino exportado en el explorador del sistema.
   *
   * El renderer manda SOLO `{ jobId, name }` (S3.2) y el main resuelve la ruta
   * desde su registro: si aceptáramos una ruta, cualquier código del renderer
   * podría revelar archivos ajenos — y el sandbox del renderer está desactivado
   * en Wayland estricto (`webPreferences.sandbox`).
   */
  ipcMain.handle('file:reveal', (_event, payload) => {
    const jobId = (payload && payload.jobId) || '';
    const name = payload && payload.name ? payload.name : '*';

    if (
      !identificadorSeguro(jobId) ||
      (name !== '*' && !nombreFiguraSeguro(name))
    ) {
      return {
        ok: false,
        error: 'identificador de job o nombre de figura inválido',
      };
    }

    if (directorioExportacion()) {
      // Costura de prueba: en el contenedor no hay explorador que abrir.
      return { ok: true, skipped: true };
    }

    const ruta = ultimosDestinos.get(claveDestino(jobId, name));
    if (!ruta) {
      return { ok: false, error: 'esa exportación ya no está registrada' };
    }

    mostrarEnCarpeta(ruta);
    return { ok: true, path: ruta };
  });
}

app.whenReady().then(() => {
  // El esquema app:// solo puede handler-arse con la app ya lista.
  if (!isDev) {
    registerAppProtocol();
  }

  const userDataDir = app.getPath('userData');
  // El directorio de datos del backend:
  //   - en desarrollo, dentro del repo (backend/data, gitignorado), para
  //     poder inspeccionar los archivos subidos;
  //   - en producción, en el perfil del usuario, que siempre es escribible
  //     (junto al ejecutable puede no serlo).
  const dataDir = isDev
    ? path.join(backendDir, 'data')
    : path.join(userDataDir, 'data');
  backendDataDir = dataDir;

  backend = new BackendManager({
    backendDir,
    port: BACKEND_PUERTO,
    userDataDir,
    dataDir,
    apiToken: API_TOKEN,
    // En desarrollo el backend escribe sus logs (uvicorn) directamente en
    // esta terminal, mezclados con los de Vite. En producción no hay
    // terminal: la salida se captura y queda en el archivo de log.
    inheritStdio: isDev,
    // Modo externo (opt-in por entorno): la app NO spawnea su propio
    // backend, usa el que ya está levantado (por ejemplo, el contenedor
    // de desarrollo). Sin estas variables, el comportamiento es el de
    // siempre: backend propio en 127.0.0.1:8501.
    external: MODO_EXTERNO,
    externalUrl: MODO_EXTERNO ? BACKEND_URL : null,
  });

  setupIpc();
  createWindow();
  setupSmokeCheck();
  // Mostrar la UI de inmediato (no bloqueamos esperando al backend).
  // El badge de estado refleja "Conectando…" hasta que /v1/health
  // responda, y se actualiza en vivo vía el stream backend:log.
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.show();
  }

  // Arrancar el backend en background. Si falla, mostrar un diálogo
  // informativo pero sin bloquear la UI.
  backend.start({ timeoutMs: 30000 }).catch((err) => {
    // En smoke no mostramos el diálogo: es modal y bloquearía la verificación.
    if (process.env.PYTHOMICS_SMOKE === '1') {
      console.error('[smoke] el backend no pudo iniciarse:', err.message);
      return;
    }
    if (mainWindow && !mainWindow.isDestroyed()) {
      dialog.showMessageBox(mainWindow, {
        type: 'warning',
        title: 'El backend no pudo iniciarse',
        message: 'Py-Omics Studio no pudo levantar el motor de análisis local.',
        detail: `${err.message}\n\nLa aplicación queda en línea, pero los análisis no funcionarán hasta que el backend esté disponible.`,
        buttons: ['OK'],
      });
    }
  });
});

app.on('window-all-closed', async () => {
  if (backend) await backend.stop();
  if (process.platform !== 'darwin') app.quit();
});

app.on('activate', () => {
  if (BrowserWindow.getAllWindows().length === 0 && backend) {
    createWindow();
    mainWindow.show();
  }
});

app.on('before-quit', async (event) => {
  if (backend && backend.process) {
    event.preventDefault();
    await backend.stop();
    app.quit();
  }
});
