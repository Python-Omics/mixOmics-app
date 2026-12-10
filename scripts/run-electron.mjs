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
 * Lanzador del Electron en modo desarrollo.
 *
 *   npm run dev:electron
 *
 * Qué hace, y por qué existe:
 *
 *   - Lee el `.env` de la raíz del repo (el mismo que usa el Compose) y
 *     pone `PYTHOMICS_API_TOKEN` y `PYTHOMICS_BACKEND_URL` en el entorno
 *     del proceso Electron, para que la app pueda hablar con el backend
 *     que corre en el contenedor (`npm run up`).
 *   - Spawnea `npm --prefix frontend run dev` (Vite + Electron) heredando
 *     ese entorno, y propaga el código de salida.
 *
 * Es un modo OPT-IN: si el `.env` no trae esas variables —o el entorno ya
 * las tiene— el Electron arranca como siempre, con su propio backend en
 * 127.0.0.1:8501. El launcher no decide el modo: solo pasa lo que hay.
 *
 * `shell: true` a propósito: en Windows el ejecutable de npm es
 * `npm.cmd`, y sin el shell no se encuentra en el PATH.
 */

import { spawn } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const RAIZ = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const ARCHIVO_ENV = path.join(RAIZ, '.env');

/**
 * Variables que el modo externo necesita.
 *
 * El token y la URL tienen que viajar juntos: el backend de afuera exige
 * el token en cada petición (`X-Pythomics-Token`), así que con una URL
 * nueva y un token viejo no hay handshake posible.
 */
const VARIABLES = ['PYTHOMICS_API_TOKEN', 'PYTHOMICS_BACKEND_URL'];

/**
 * Lee el `.env` de la raíz: líneas `CLAVE=valor`.
 *
 * Parser simple a propósito: comentarios (`#`), líneas vacías y líneas sin
 * `=` se ignoran. No se desarman comillas ni se interpolan variables: el
 * `.env` de este repo tiene una clave por línea con un valor plano.
 *
 * @param {string} archivo
 * @returns {Record<string, string>}
 */
function leerEnv(archivo) {
  const valores = {};
  if (!existsSync(archivo)) return valores;

  const texto = readFileSync(archivo, 'utf8');
  for (const linea of texto.split(/\r?\n/)) {
    const limpia = linea.trim();
    if (!limpia || limpia.startsWith('#')) continue;

    const igual = limpia.indexOf('=');
    if (igual <= 0) continue;

    const clave = limpia.slice(0, igual).trim();
    if (!clave) continue;
    valores[clave] = limpia.slice(igual + 1).trim();
  }
  return valores;
}

const entorno = { ...process.env };
const delEnv = leerEnv(ARCHIVO_ENV);

for (const clave of VARIABLES) {
  // Lo que ya venga en el entorno gana: el launcher no pisa una decisión
  // explícita de la shell.
  //
  // "Definida" incluye vacía: `PYTHOMICS_BACKEND_URL= npm run dev:electron`
  // tiene que apagar el modo externo (y no cair en el valor del archivo).
  if (Object.prototype.hasOwnProperty.call(entorno, clave)) continue;
  const valor = delEnv[clave];
  if (valor) entorno[clave] = valor;
}

// Una sola perilla para el caso normal: el puerto.
//
// Si el .env trae `PYTHOMICS_BACKEND_PORT` (que es lo que publica el
// Compose) y no trae una URL explícita, la URL se deriva del puerto. Así no
// hay que cambiar DOS variables juntas cuando el 8501 está ocupado.
//
// Con la URL explícita en el entorno (aunque sea vacía) no se deriva nada:
// vacía significa "que la app levante su backend local".
if (
  !Object.prototype.hasOwnProperty.call(entorno, 'PYTHOMICS_BACKEND_URL') &&
  entorno.PYTHOMICS_BACKEND_PORT
) {
  entorno.PYTHOMICS_BACKEND_URL = `http://127.0.0.1:${entorno.PYTHOMICS_BACKEND_PORT}`;
  console.log(
    `[dev:electron] backend externo: ${entorno.PYTHOMICS_BACKEND_URL} (derivado del puerto ${entorno.PYTHOMICS_BACKEND_PORT})`,
  );
}

const COMANDO = 'npm --prefix frontend run dev';

// En POSIX el hijo queda en su propio grupo de procesos: así, cuando el
// launcher recibe una señal, se le puede avisar al grupo ENTERO (Vite +
// Electron) y no solo al wrapper `sh -c`. En Windows no hace falta (ni se
// puede): el SO reparte el Ctrl+C a toda la consola.
const detached = process.platform !== 'win32';

const hijo = spawn(COMANDO, {
  cwd: RAIZ,
  env: entorno,
  stdio: 'inherit',
  shell: true,
  detached,
});

/**
 * Le manda una señal a todo el stack de desarrollo.
 *
 * @param {string} senal
 */
function senalAlStack(senal) {
  try {
    if (detached) {
      process.kill(-hijo.pid, senal);
    } else {
      hijo.kill(senal);
    }
  } catch {
    try {
      hijo.kill(senal);
    } catch {
      /* noop */
    }
  }
}

// Ctrl+C (y el SIGTERM de un `timeout`) tienen que bajar el stack entero.
// Chromium —el Electron— ignora SIGTERM, así que después de un rato se
// manda SIGKILL.
for (const senal of ['SIGINT', 'SIGTERM', 'SIGHUP']) {
  process.on(senal, () => {
    senalAlStack(senal);
    setTimeout(() => {
      try {
        if (detached) process.kill(-hijo.pid, 'SIGKILL');
        else hijo.kill('SIGKILL');
      } catch {
        /* noop */
      }
    }, 3000).unref();
  });
}

/**
 * Espera a que el grupo de procesos desaparezca de verdad.
 *
 * Al reiniciar justo después de un Ctrl+C, el Vite anterior puede tardar un
 * instante en soltar el puerto 5173: el launcher salía antes y el nuevo
 * Vite se encontraba con "Port 5173 is already in use". Esto espera a que
 * el grupo se muera (con un tope) antes de salir.
 *
 * @param {number} pid
 * @param {number} [timeoutMs=3000]
 * @returns {Promise<void>}
 */
function esperarGrupo(pid, timeoutMs = 3000) {
  if (!detached) return Promise.resolve();
  const limite = Date.now() + timeoutMs;
  return new Promise((resolve) => {
    const revisar = () => {
      let vivo = true;
      try {
        // La señal 0 no hace nada: solo pregunta si el proceso existe.
        process.kill(-pid, 0);
      } catch {
        vivo = false;
      }
      if (!vivo || Date.now() > limite) {
        resolve();
        return;
      }
      setTimeout(revisar, 50);
    };
    revisar();
  });
}

hijo.on('error', (err) => {
  console.error(`[dev:electron] no se pudo lanzar \`${COMANDO}\`:`, err.message);
  process.exit(1);
});

hijo.on('exit', async (code, signal) => {
  await esperarGrupo(hijo.pid);
  if (signal) {
    // El hijo terminó por señal: se propaga tal cual.
    process.kill(process.pid, signal);
    return;
  }
  process.exit(code ?? 0);
});
