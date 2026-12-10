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
 * Asegura que el backend en contenedor esté corriendo el código actual.
 *
 * Por qué existe: `docker compose up -d` **no recrea** un contenedor que ya
 * está corriendo, y el `CMD` de uvicorn no lleva `--reload`
 * (`docker/backend.Dockerfile`). El código de `backend/` está montado desde el
 * host, así que el archivo nuevo está dentro del contenedor... pero el proceso
 * de Python cargó el módulo cuando arrancó y no lo vuelve a leer.
 *
 * El efecto, silencioso y caro: se agrega un endpoint, la app lo llama y
 * responde **404**, porque el servidor en memoria no lo conoce. Peor todavía:
 * si el archivo ya existía y se cambió, corre con la versión vieja sin avisar.
 *
 * Este script es el dueño de `npm run up`: levanta el servicio y, si el código
 * montado es más nuevo que el proceso, lo reinicia. Es idempotente: si ya está
 * al día, no toca nada (reiniciar cuesta ~12 s y cortaría un análisis en curso).
 *
 * Uso:
 *   node scripts/ensure-backend.mjs           # levanta y actualiza si hace falta
 *   node scripts/ensure-backend.mjs --forzar  # reinicia siempre
 *   node scripts/ensure-backend.mjs --solo-chequeo  # informa, no muta
 */

import { spawnSync } from 'node:child_process';
import { existsSync, readdirSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const RAIZ = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const SERVICIO = 'backend';
// Margen tolerado: el reloj del bind mount y el de `StartedAt` no caen exactos.
const MARGEN_MS = 2000;

/**
 * Ejecuta docker sin shell.
 *
 * `shell: false` a propósito: los argumentos se pasan como lista, así que una
 * ruta con espacios o paréntesis (el sufijo "(1)" del navegador al descargar
 * dos veces) no rompe el comando, y no hay nada que citar.
 *
 * @param {string[]} args
 * @param {{inherit?: boolean}} opciones
 * @returns {{ok: boolean, salida: string}}
 */
function docker(args, opciones = {}) {
  const resultado = spawnSync('docker', args, {
    cwd: RAIZ,
    encoding: 'utf8',
    stdio: opciones.inherit ? 'inherit' : 'pipe',
  });
  if (resultado.error) {
    return { ok: false, salida: String(resultado.error.message) };
  }
  return {
    ok: resultado.status === 0,
    salida: (resultado.stdout ?? '').trim(),
  };
}

/** El id del contenedor del servicio, o `null` si no está corriendo. */
function contenedorDelServicio() {
  const r = docker(['compose', 'ps', '-q', SERVICIO]);
  if (!r.ok || !r.salida) return null;
  return r.salida.split('\n')[0].trim() || null;
}

/**
 * Cuándo arrancó el proceso del contenedor.
 *
 * @returns {number | null} epoch en ms, o `null` si no se pudo leer
 */
function momentoDeArranque(id) {
  const r = docker(['inspect', '-f', '{{.State.StartedAt}}', id]);
  if (!r.ok) return null;
  const t = Date.parse(r.salida);
  return Number.isNaN(t) ? null : t;
}

/**
 * El `mtime` más nuevo entre el código que ve el proceso del backend.
 *
 * Se miran los dos monts reales del compose (`./backend` y `../omics`): si
 * cambia cualquiera de los dos, el proceso en memoria quedó viejo. Se recorre
 * solo el árbol de fuentes, no los directorios de datos ni de caches, para no
 * reiniciar por escribir un CSV.
 *
 * @returns {{nuevo: number, archivo: string | null}}
 */
function codigoMasNuevo() {
  const raices = [
    { base: path.join(RAIZ, 'backend'), dentro: ['app', '.'], patrones: ['.py'] },
    { base: path.join(RAIZ, '..', 'omics'), dentro: ['pythomics'], patrones: ['.py'] },
  ];
  let nuevo = 0;
  let archivo = null;

  /** @param {string} dir @param {number} profundidad */
  const caminar = (dir, profundidad) => {
    if (profundidad > 6) return;
    let entradas;
    try {
      entradas = readdirSync(dir, { withFileTypes: true });
    } catch {
      return; // sin permisos o no existe: se ignora, no es un error
    }
    for (const e of entradas) {
      const completo = path.join(dir, e.name);
      if (e.isDirectory()) {
        if (['__pycache__', '.venv', 'node_modules', '.pytest_cache', 'data']
          .includes(e.name)) continue;
        caminar(completo, profundidad + 1);
        continue;
      }
      if (!e.isFile()) continue; // ni symlinks ni sockets
      if (!raices.some((r) => r.patrones.some((p) => e.name.endsWith(p)))) continue;
      let stat;
      try {
        stat = statSync(completo);
      } catch {
        continue;
      }
      if (stat.mtimeMs > nuevo) {
        nuevo = stat.mtimeMs;
        archivo = path.relative(RAIZ, completo);
      }
    }
  };

  for (const r of raices) {
    if (!existsSync(r.base)) continue;
    for (const sub of r.dentro) {
      const dir = sub === '.' ? r.base : path.join(r.base, sub);
      if (existsSync(dir)) caminar(dir, 0);
    }
  }
  return { nuevo, archivo };
}

/**
 * Espera sincronica.
 *
 * `Atomics.wait` esta permitido en el hilo principal de Node (a diferencia del
 * navegador), asi que no hace falta spawnear un proceso ni depender de `sleep`,
 * que en Windows no existe.
 *
 * @param {number} ms
 */
function dormir(ms) {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

/** Espera a que el healthcheck del contenedor diga `healthy`. */
function esperarHealthy(id, timeoutMs = 120_000) {
  const limite = Date.now() + timeoutMs;
  let ultimo = '';
  while (Date.now() < limite) {
    const r = docker(['inspect', '-f', '{{if .State.Health}}{{.State.Health.Status}}{{else}}sin-healthcheck{{end}}', id]);
    ultimo = r.ok ? r.salida : 'desconocido';
    if (ultimo === 'healthy' || ultimo === 'sin-healthcheck') return true;
    if (ultimo === 'unhealthy') return false;
    dormir(1500);
  }
  return false;
}

function main() {
  const argv = process.argv.slice(2);
  const forzar = argv.includes('--forzar');
  const soloChequeo = argv.includes('--solo-chequeo');

  // 1. Levantar el servicio es responsabilidad de este script: `npm run up`
  //    y `npm run dev` pasan por acá.
  if (!soloChequeo) {
    console.log('[backend] docker compose up -d --wait backend');
    const r = docker(['compose', 'up', '-d', '--wait', SERVICIO], { inherit: true });
    if (!r.ok) {
      console.error('[backend] no se pudo levantar el contenedor.');
      process.exit(1);
    }
  }

  const id = contenedorDelServicio();
  if (!id) {
    console.log('[backend] el servicio no está corriendo: nada que actualizar.');
    return;
  }

  const arranque = momentoDeArranque(id);
  if (arranque === null) {
    console.warn('[backend] no se pudo leer el arranque del contenedor: se omite el chequeo.');
    return;
  }

  const { nuevo, archivo } = codigoMasNuevo();
  if (!archivo) {
    console.warn('[backend] no se encontró el código montado: se omite el chequeo.');
    return;
  }

  const desfasado = nuevo > arranque + MARGEN_MS;
  const desde = new Date(arranque).toISOString().replace('T', ' ').slice(0, 19);
  const cuando = new Date(nuevo).toISOString().replace('T', ' ').slice(0, 19);

  if (!desfasado && !forzar) {
    console.log(`[backend] al día: el proceso (arrancado ${desde} UTC) es más nuevo que el código (${cuando} UTC).`);
    return;
  }

  const motivo = forzar ? 'se pidió --forzar' : `el archivo más nuevo (${cuando} UTC) es posterior al arranque (${desde} UTC)`;
  if (soloChequeo) {
    console.log(`[backend] DESFASADO (${motivo}): correr "npm run up" para reiniciar. El más nuevo: ${archivo}`);
    process.exit(1);
  }

  console.log(`[backend] código más nuevo que el proceso (${motivo}).`);
  console.log(`[backend] el archivo que lo detecta: ${archivo}`);
  console.log('[backend] reiniciando para que uvicorn vuelva a importar el código...');
  const r = docker(['compose', 'restart', SERVICIO], { inherit: true });
  if (!r.ok) {
    console.error('[backend] falló el reinicio.');
    process.exit(1);
  }
  const idNuevo = contenedorDelServicio() ?? id;
  if (!esperarHealthy(idNuevo)) {
    console.error('[backend] el contenedor no quedó healthy después de reiniciar. Ver: npm run logs');
    process.exit(1);
  }
  console.log('[backend] reiniciado y healthy: el servidor corre el código actual.');
}

main();
