#!/usr/bin/env node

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

/**
 * Preparación de la máquina (una vez por máquina, o cuando cambian las deps).
 *
 *   npm run setup
 *
 * Qué hace, en orden:
 *
 *   1. El `.env` con el token compartido: lo crea si no existe, lo sincroniza
 *      con la plantilla y rota el token si se lo pide.
 *   2. Las dependencias del frontend (`npm install`), si faltan.
 *   3. El binario de Electron, si falta: npm >= 11.19 bloquea los scripts de
 *      instalación, así que el `postinstall` del paquete `electron` no corre y
 *      el binario no queda descargado. Es el mismo paso defensivo que hace el
 *      CI.
 *
 * Es idempotente: si ya está todo, no hace nada.
 */

import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { cpSync, createWriteStream, existsSync, lstatSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const RAIZ = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const FRONTEND = path.join(RAIZ, 'frontend');
const NODE_MODULES = path.join(FRONTEND, 'node_modules');
const SCRIPT_TOKEN = path.join(RAIZ, 'scripts', 'docker-token.mjs');

// La plataforma de esta máquina: 'linux-x64', 'win32-x64', 'darwin-arm64'...
const PLATAFORMA = `${process.platform}-${process.arch}`;

// El paquete de demostración puede traer los binarios de varias plataformas
// (carpeta `plataformas/`, al lado del repo). Si los de esta faltan o son de
// otra, se copian: es lo que permite que el mismo paquete sirva en Windows y
// en macOS.
const PLATAFORMAS = path.join(RAIZ, '..', 'plataformas');

/**
 * El ejecutable de Electron que espera cada plataforma: lo lee el propio
 * paquete electron de su `path.txt`.
 *
 * @param {string} plataforma
 * @returns {string}
 */
function rutaElectron(plataforma) {
  if (plataforma.startsWith('win32')) return 'electron.exe';
  if (plataforma.startsWith('darwin')) return 'Electron.app/Contents/MacOS/Electron';
  return 'electron';
}

// El binario de ESTA máquina: en Windows es `electron.exe` y en macOS está
// dentro de la app. Con la ruta de POSIX hardcodeada, `hayBinario()` daba
// false siempre en Windows y el setup re-descargaba Electron en cada
// arranque.
const BINARIO_ELECTRON = path.join(
  NODE_MODULES,
  'electron',
  'dist',
  ...rutaElectron(PLATAFORMA).split('/'),
);

/**
 * Corre un comando y devuelve si terminó bien.
 *
 * `shell: true` a propósito: en Windows el ejecutable de npm es `npm.cmd` y
 * sin shell no se encuentra en el PATH.
 *
 * @param {string} comando
 * @param {string[]} args
 * @returns {boolean}
 */
function correr(comando, args, entorno) {
  // Los argumentos van entre comillas: con `shell: true` el shell los
  // interpretaría, y una ruta con espacios o paréntesis (el sufijo "(1)"
  // que pone el navegador al descargar dos veces) rompería el comando.
  const linea = [comando, ...args.map((argumento) => `"${argumento}"`)].join(' ');
  const resultado = spawnSync(linea, {
    cwd: RAIZ,
    stdio: 'inherit',
    shell: true,
    env: entorno ? { ...process.env, ...entorno } : process.env,
  });
  return resultado.status === 0;
}

/**
 * Verifica que el binario de esbuild esté listo, ejecutándolo.
 *
 * Se comprueba de verdad (no mirando el archivo) porque sin el postinstall de
 * esbuild el archivo puede estar y no funcionar: Vite arranca y falla después
 * con "Failed to scan for dependencies from entries".
 *
 * @returns {boolean}
 */
function esbuildListo() {
  // En Windows el lanzador es `esbuild.cmd`; en POSIX, `esbuild`.
  const binario = path.join(
    NODE_MODULES,
    '.bin',
    process.platform === 'win32' ? 'esbuild.cmd' : 'esbuild',
  );
  if (!existsSync(binario)) {
    return false;
  }
  const resultado = spawnSync(`"${binario}" --version`, {
    cwd: RAIZ,
    stdio: 'ignore',
    shell: true,
  });
  return resultado.status === 0;
}

/**
 * Repara los lanzadores de `node_modules/.bin/`.
 *
 * Son enlaces simbólicos a los scripts de cada paquete. Un zip (y un `cp`)
 * los convierten en archivos, y entonces el lanzador copiado resuelve sus
 * `require` relativos desde el lugar equivocado y revienta con
 * "Cannot find module '../src/assert'". `npm rebuild` los vuelve a crear.
 *
 * @returns {boolean} si tuvo que reparar algo
 */
function repararLanzadores() {
  if (!lanzadoresRotos()) {
    return false;
  }
  console.log('[setup] reparando los lanzadores de node_modules/.bin...');
  // ELECTRON_SKIP_BINARY_DOWNLOAD: el postinstall de electron sale con
  // codigo 0 sin descargar nada (el binario se instala despues, desde el
  // paquete o desde la plataforma que corresponda).
  correr('npm', ['--prefix', 'frontend', 'rebuild'], {
    ELECTRON_SKIP_BINARY_DOWNLOAD: '1',
  });
  return true;
}

/**
 * Si los lanzadores de `node_modules/.bin/` dejaron de estar como deben.
 *
 * En POSIX son enlaces simbólicos a los scripts de cada paquete; en Windows
 * npm genera lanzadores `.cmd`. Un zip armado en Linux trae los enlaces
 * (o, si no los preserva, archivos sueltos) y en Windows no hay `.cmd`:
 * `npm run` no encuentra el ejecutable.
 *
 * @returns {boolean}
 */
function lanzadoresRotos() {
  const shim = path.join(
    NODE_MODULES,
    '.bin',
    process.platform === 'win32' ? 'esbuild.cmd' : 'esbuild',
  );
  if (!existsSync(shim)) {
    return true;
  }
  if (process.platform === 'win32') {
    // El .cmd esta: los lanzadores de Windows estan.
    return false;
  }
  return !lstatSync(shim).isSymbolicLink();
}

/**
 * Copia los binarios de esta plataforma si el paquete los trae.
 *
 * @returns {boolean} si encontró y copió algo
 */
function copiarBinariosDePlataforma() {
  const origen = path.join(PLATAFORMAS, PLATAFORMA);
  if (!existsSync(origen)) {
    return false;
  }
  console.log(`[setup] usando los binarios de ${PLATAFORMA} que trae el paquete...`);
  for (const [de, a] of [
    ['electron', path.join(NODE_MODULES, 'electron')],
    ['esbuild', path.join(NODE_MODULES, '@esbuild')],
    ['rollup', path.join(NODE_MODULES, '@rollup')],
  ]) {
    const fuente = path.join(origen, de);
    if (!existsSync(fuente)) continue;
    mkdirSync(a, { recursive: true });
    // Se copia el CONTENIDO de la carpeta, no la carpeta: con `cpSync(src,
    // dest)` el source quedaría dentro del destino (electron/electron/...).
    // Y el destino se borra antes: si existe, `cp` mete el origen adentro.
    for (const entrada of readdirSync(fuente)) {
      const destino = path.join(a, entrada);
      rmSync(destino, { recursive: true, force: true });
      cpSync(path.join(fuente, entrada), destino, { recursive: true });
    }
  }
  return true;
}

// 1. El token y el .env.
if (!correr('node', [SCRIPT_TOKEN])) {
  console.error('[setup] no se pudo preparar el .env');
  process.exit(1);
}

// 2. Las dependencias del frontend.
if (!existsSync(NODE_MODULES)) {
  console.log('[setup] instalando las dependencias del frontend...');
  if (!correr('npm', ['--prefix', 'frontend', 'install', '--no-audit', '--no-fund'])) {
    console.error('[setup] falló la instalación de las dependencias del frontend');
    process.exit(1);
  }
} else {
  console.log('[setup] las dependencias del frontend ya están.');
}

// 3. El binario de Electron.
//
// Se comprueba ANTES y DESPUÉS de instalar, y se reintenta una vez. La razón:
// npm >= 11.19 no corre el postinstall del paquete `electron` (por eso este
// paso existe), pero una extracción interrumpida puede dejar `dist/` a medias
// -con una sola locale, por ejemplo- y devolver exit 0 igual. Con la
// comprobación de antes nomás, eso pasaba desapercibido: el error lo veía
// Electron recién al arrancar, con un mensaje que no decía de dónde venia.
// Antes de mirar nada, se reparan los lanzadores de node_modules/.bin/ (si el
// paquete los trae rotos, p.ej. por un zip que no preserva los symlinks).
const hayBinario = () => {
  if (!existsSync(BINARIO_ELECTRON)) {
    return false;
  }
  // El paquete electron dice en `path.txt` para qué plataforma es su binario:
  // si no coincide con esta, el binario es de otra plataforma.
  const pathTxt = path.join(NODE_MODULES, 'electron', 'path.txt');
  if (!existsSync(pathTxt)) {
    return false;
  }
  return readFileSync(pathTxt, 'utf8').trim() === rutaElectron(PLATAFORMA);
};

// Primero se reparan los lanzadores de node_modules/.bin/ (si vinieron rotos
// del zip, que no preserva los symlinks).
repararLanzadores();

/**
 * Extrae un zip con `yauzl`, sin depender de `unzip` ni de `tar`.
 *
 * `extract-zip` (lo que usa el instalador de electron) se CUELGA en silencio
 * con node 26: se queda esperando y el proceso sale con codigo 0 sin extraer
 * nada. `yauzl` — su dependencia — se cuelga igual, asi que este camino es
 * el ultimo recurso: trae un tiempo limite para no dejar el setup colgado.
 *
 * @param {string} zip ruta del zip.
 * @param {string} destino directorio donde se extrae.
 * @param {number} ms tiempo limite.
 * @returns {Promise<boolean>} si se extrajo.
 */
function extraerZipConYauzl(zip, destino, ms) {
  return new Promise((resolve) => {
    let resultado = false;
    const terminar = (ok) => {
      resultado = ok || resultado;
      resolve(resultado);
    };
    const reloj = setTimeout(() => terminar(false), ms);
    reloj.unref?.();
    // `yauzl` es una dependencia de `extract-zip`, asi que ya esta instalado
    // DENTRO del paquete electron: se busca a mano porque este archivo es ESM
    // y esta en otro directorio que el paquete.
    const rutas = [
      path.join(NODE_MODULES, 'yauzl'),
      path.join(NODE_MODULES, 'electron', 'node_modules', 'yauzl'),
    ];
    const donde = rutas.find((ruta) => existsSync(path.join(ruta, 'package.json')));
    if (!donde) {
      clearTimeout(reloj);
      terminar(false);
      return;
    }
    const yauzl = createRequire(import.meta.url)(donde);
    mkdirSync(destino, { recursive: true });
    yauzl.open(zip, { lazyEntries: true }, (error, archivo) => {
      if (error) {
        clearTimeout(reloj);
        terminar(false);
        return;
      }
      archivo.on('error', () => {
        clearTimeout(reloj);
        terminar(false);
      });
      archivo.on('end', () => {
        clearTimeout(reloj);
        terminar(true);
      });
      archivo.on('entry', (entrada) => {
        // Las carpetas del zip terminan en "/" y se crean con mkdir.
        if (entrada.fileName.endsWith('/')) {
          mkdirSync(path.join(destino, entrada.fileName), { recursive: true });
          archivo.readEntry();
          return;
        }
        const destinoArchivo = path.join(destino, entrada.fileName);
        mkdirSync(path.dirname(destinoArchivo), { recursive: true });
        archivo.openReadStream(entrada, (errorFlujo, flujo) => {
          if (errorFlujo) {
            archivo.readEntry();
            return;
          }
          const salida = createWriteStream(destinoArchivo);
          flujo.pipe(salida);
          salida.on('close', () => archivo.readEntry());
          salida.on('error', () => archivo.readEntry());
        });
      });
      archivo.readEntry();
    });
  });
}

/**
 * Extrae un zip con la herramienta del sistema.
 *
 * Es el camino principal: `unzip` esta en Linux y macOS, y en Windows se usa
 * `Expand-Archive` (viene con el sistema) o `tar`, que tambien lee zips.
 * No dependen de la version de node, que es justo lo que falla con
 * `extract-zip` en node 26.
 *
 * @param {string} zip ruta del zip.
 * @param {string} destino directorio donde se extrae.
 * @returns {boolean} si se extrajo.
 */
function extraerZipConSistema(zip, destino) {
  mkdirSync(destino, { recursive: true });
  if (process.platform === 'win32') {
    // `Expand-Archive` es de PowerShell y viene con Windows.
    const powershell = spawnSync(
      'powershell',
      [
        '-NoProfile',
        '-Command',
        `Expand-Archive -LiteralPath '${zip}' -DestinationPath '${destino}' -Force`,
      ],
      { encoding: 'utf8' },
    );
    if (powershell.status === 0) {
      return true;
    }
    // `tar` (bsdtar) tambien lee zips.
    const tar = spawnSync('tar', ['-xf', zip, '-C', destino], { encoding: 'utf8' });
    return tar.status === 0;
  }
  const unzip = spawnSync('unzip', ['-q', zip, '-d', destino], { encoding: 'utf8' });
  return unzip.status === 0;
}

/**
 * Descarga y extrae el binario de Electron sin pasar por `install.js`.
 *
 * El instalador del paquete electron depende de `extract-zip`, que se CUELGA
 * en silencio con node 26 (se queda esperando y el proceso sale con codigo 0
 * sin extraer nada). Como `npm run dev` puede correr con cualquier node, el
 * setup no puede depender de ese camino: descarga el zip, verifica el
 * checksum contra el `checksums.json` del propio paquete y lo extrae con
 * `yauzl`. No hace falta ninguna herramienta del sistema.
 *
 * @param {string} destino directorio donde queda `dist/`.
 * @returns {Promise<boolean>} si el binario quedó instalado.
 */
async function instalarElectronSinExtractZip(destino) {
  const paquete = path.join(NODE_MODULES, 'electron');
  const archivoChecksums = path.join(paquete, 'checksums.json');
  if (!existsSync(archivoChecksums)) {
    console.error('[setup] falta el checksums.json del paquete electron.');
    return false;
  }
  const { version } = JSON.parse(readFileSync(path.join(paquete, 'package.json'), 'utf8'));
  const nombreZip = `electron-v${version}-${PLATAFORMA}.zip`;
  const checksums = JSON.parse(readFileSync(archivoChecksums, 'utf8'));
  const checksum = checksums[nombreZip];
  if (!checksum) {
    console.error(`[setup] el paquete electron no trae el checksum de ${PLATAFORMA}.`);
    return false;
  }
  // La URL de la release: la misma que usa @electron/get.
  const base = process.env.ELECTRON_MIRROR
    ? `${process.env.ELECTRON_MIRROR.replace(/\/$/, '')}/v${version}`
    : `https://github.com/electron/electron/releases/download/v${version}`;
  const url = `${base}/${nombreZip}`;
  const temporal = path.join(os.tmpdir(), nombreZip);

  console.log(`[setup] bajando Electron v${version} (${PLATAFORMA})...`);
  let respuesta;
  try {
    respuesta = await fetch(url, { redirect: 'follow' });
  } catch (error) {
    console.error(
      `[setup] no se pudo bajar ${url}: ${error.message}\n` +
        '  Si la red no llega a GitHub, usá un mirror (el checksum se verifica igual):\n' +
        '    ELECTRON_MIRROR=<url del mirror> npm run dev',
    );
    return false;
  }
  if (!respuesta.ok) {
    console.error(`[setup] no se pudo bajar ${url} (HTTP ${respuesta.status}).`);
    return false;
  }
  const archivo = createWriteStream(temporal);
  const cerrado = new Promise((resolve) => archivo.on('close', resolve));
  for await (const trozo of respuesta.body) {
    archivo.write(trozo);
  }
  archivo.end();
  await cerrado;

  // El checksum se verifica contra el del paquete electron: si no coincide,
  // el zip no es el de esta versión y no se usa. Ojo: el `checksums.json`
  // de electron guarda SHA256 en hex (es el mismo valor del SHASUMS256.txt
  // de la release), no SHA512.
  const sha = createHash('sha256');
  sha.update(readFileSync(temporal));
  if (sha.digest('hex') !== checksum) {
    console.error('[setup] el checksum del zip no coincide: se descarta.');
    rmSync(temporal, { force: true });
    return false;
  }

  rmSync(destino, { recursive: true, force: true });
  let extraido = extraerZipConSistema(temporal, destino);
  if (!extraido) {
    // Sin `unzip` (ni `tar`): se usa `yauzl`, con tiempo limite para no
    // dejar el setup colgado.
    console.log('[setup] no hay herramienta de descompresión; se usa yauzl...');
    extraido = await extraerZipConYauzl(temporal, destino, 120000);
  }
  rmSync(temporal, { force: true });
  if (!extraido) {
    console.error('[setup] no se pudo descomprimir el zip de Electron.');
    return false;
  }
  // El `path.txt` lo usa el paquete electron para saber dónde está el
  // ejecutable de esta plataforma.
  writeFileSync(path.join(paquete, 'path.txt'), rutaElectron(PLATAFORMA));
  return true;
}

if (hayBinario()) {
  console.log('[setup] el binario de Electron ya está.');
} else {
  // Primero: si el paquete trae los binarios de esta plataforma, se usan (no
  // hace falta ni red ni npm install).
  copiarBinariosDePlataforma();
  const instalador = path.join(NODE_MODULES, 'electron', 'install.js');
  if (!existsSync(instalador)) {
    console.error(
      '[setup] falta el instalador de Electron. Probá:\n' +
        '  rm -rf frontend/node_modules/electron && npm --prefix frontend install',
    );
    process.exit(1);
  }
  for (let intento = 1; intento <= 2 && !hayBinario(); intento += 1) {
    console.log(
      `[setup] bajando el binario de Electron (npm >= 11.19 bloquea su postinstall)${
        intento > 1 ? ' — segundo intento' : ''
      }...`,
    );
    // El instalador de Electron sale MUDO en varios casos: con
    // ELECTRON_SKIP_BINARY_DOWNLOAD sale con codigo 0 sin descargar nada, y con
    // ELECTRON_OVERRIDE_DIST_PATH extrae en otro lado del disco. Por eso se
    // limpian las dos y se captura la salida: si falla, el error tiene que
    // quedar escrito en el log.
    const salida = spawnSync(`node "${instalador}"`, {
      cwd: RAIZ,
      encoding: 'utf8',
      shell: true,
      env: {
        ...process.env,
        ELECTRON_SKIP_BINARY_DOWNLOAD: '',
        ELECTRON_OVERRIDE_DIST_PATH: '',
      },
    });
    if (salida.stdout && salida.stdout.trim()) {
      console.log(salida.stdout.trim());
    }
    if (salida.stderr && salida.stderr.trim()) {
      console.error(salida.stderr.trim());
    }
    if (salida.signal) {
      console.error(
        `[setup] el instalador terminó con la señal ${salida.signal}` +
          (salida.signal === 'SIGKILL'
            ? ' (el sistema lo mató: casi siempre falta memoria)'
            : ''),
      );
    }
  }
  if (!hayBinario()) {
    // `install.js` depende de `extract-zip`, que se cuelga en silencio con
    // node 26. Por eso hay un camino propio que no usa ese modulo: descarga
    // el zip, verifica el checksum y lo extrae con `yauzl`.
    console.log('[setup] el instalador no sirvió; se baja el binario a mano...');
    await instalarElectronSinExtractZip(path.join(NODE_MODULES, 'electron', 'dist'));
  }
  if (!hayBinario()) {
    // Ultimo recurso: el motor de npm, que con el campo `allowScripts` del
    // package.json tiene permiso para correr el postinstall.
    console.log('[setup] probando con npm rebuild...');
    correr('npm', ['--prefix', 'frontend', 'rebuild', 'electron']);
  }
  if (!hayBinario()) {
    const interferentes = Object.entries(process.env).filter(([clave]) =>
      clave.startsWith('ELECTRON_'),
    );
    console.error(
      '[setup] variables ELECTRON_* del entorno que pueden interferir:\n' +
        (interferentes.length
          ? interferentes.map(([clave, valor]) => `    ${clave}=${valor}`).join('\n')
          : '    (ninguna)'),
    );
    console.error(
      '[setup] no se pudo bajar el binario de Electron.\n' +
        '  El binario se descarga de github.com/electron/electron/releases\n' +
        '  (el que corresponde a esta plataforma).\n' +
        '  Probalo con:\n' +
        '    curl -sI https://github.com/electron/electron/releases/download/\n' +
        '  Si la red no llega a GitHub, usá un mirror (el checksum se verifica\n' +
        '  igual, asi que el binario sigue siendo el original):\n' +
        '    ELECTRON_MIRROR=<url del mirror> npm run dev\n' +
        '  O reinstallandolo a mano:\n' +
        '    rm -rf frontend/node_modules/electron && npm --prefix frontend install\n' +
        '    node frontend/node_modules/electron/install.js',
    );
    process.exit(1);
  }
  console.log('[setup] binario de Electron listo.');
}

// 4. esbuild.
//
// Sin su postinstall, el binario puede quedar a medias y Vite no arranca
// ("Failed to scan for dependencies from entries"). Se verifica ejecutándolo,
// y se reinstala si hace falta.
if (esbuildListo()) {
  console.log('[setup] el binario de esbuild está listo.');
} else {
  const instalador = path.join(NODE_MODULES, 'esbuild', 'install.js');
  if (existsSync(instalador)) {
    console.log('[setup] reparando el binario de esbuild...');
    correr('node', [instalador]);
  }
  if (!esbuildListo()) {
    console.error(
      '[setup] esbuild no funciona. Probá:\n' +
        '  rm -rf frontend/node_modules/esbuild && npm --prefix frontend install',
    );
    process.exit(1);
  }
  console.log('[setup] binario de esbuild listo.');
}

console.log('[setup] listo. Ahora: npm run dev');
