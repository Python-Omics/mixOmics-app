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
 * Diagnóstico de la máquina: qué ve el setup, qué falta y qué sobra.
 *
 *   npm run diagnostico
 *
 * No cambia nada: solo lee y escribe un informe en la salida estándar.
 * Pensado para el caso "a un compañero no le funciona": se corre en su
 * máquina, se pega la salida acá y con eso se sabe qué está roto.
 */

import { spawnSync } from 'node:child_process';
import { existsSync, lstatSync, readFileSync, realpathSync, statfsSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const RAIZ = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const FRONTEND = path.join(RAIZ, 'frontend');
const NODE_MODULES = path.join(FRONTEND, 'node_modules');
const PLATAFORMA = `${process.platform}-${process.arch}`;

let problemas = 0;

/**
 * Imprime una línea de estado.
 *
 * @param {boolean} ok
 * @param {string} etiqueta
 * @param {string} detalle
 */
function linea(ok, etiqueta, detalle) {
  if (!ok) problemas += 1;
  console.log(`  ${ok ? '✓' : '✗'} ${etiqueta.padEnd(30)} ${detalle}`);
}

/**
 * Imprime algo que no es un problema: solo contexto.
 *
 * @param {string} etiqueta
 * @param {string} detalle
 */
function nota(etiqueta, detalle) {
  console.log(`  · ${etiqueta.padEnd(30)} ${detalle}`);
}

/**
 * Corre un comando y se queda con su salida (o con un error si no corrió).
 *
 * @param {string} comando
 * @param {string[]} args
 * @returns {{ok: boolean, salida: string}}
 */
function correr(comando, args) {
  const lineaCmd = [comando, ...args.map((a) => `"${a}"`)].join(' ');
  const r = spawnSync(lineaCmd, { encoding: 'utf8', shell: true });
  if (r.error) {
    return { ok: false, salida: r.error.message };
  }
  return {
    ok: r.status === 0,
    salida: `${r.stdout || ''}${r.stderr || ''}`.trim(),
  };
}

console.log('\n=== Pythomics: diagnóstico de la máquina ===\n');

console.log('SISTEMA');
linea(true, 'plataforma', PLATAFORMA);
linea(true, 'node', process.version);
const npm = correr('npm', ['--version']);
linea(npm.ok, 'npm', npm.ok ? npm.salida : 'no encontrado');
linea(true, 'memoria libre', `${Math.round(os.freemem() / 1024 ** 3)} GB`);

console.log('\nDISCO');
// Un /tmp que es tmpfs (RAM) es una trampa: armar o descomprimir el paquete
// de demostración ahí adentro falla con "disk full" aunque el disco esté vacío.
const esTmpfs = (dir) => {
  try {
    // /tmp suele ser un symlink a /run/user/... y el montaje tmpfs de verdad
    // está en /run: se busca el punto de montaje que sea prefijo del camino.
    const real = realpathSync(dir);
    const montajes = readFileSync('/proc/self/mounts', 'utf8').split('\n');
    return montajes.some((l) => {
      const campos = l.trim().split(/\s+/);
      // En /proc/mounts el primer campo es el punto de montaje y el segundo
      // el tipo de sistema de archivos.
      return campos.length > 2 && campos[1] === 'tmpfs' && real.startsWith(campos[0]);
    });
  } catch {
    return false;
  }
};
for (const dir of ['/tmp', RAIZ]) {
  try {
    const libre = statfsSync(dir);
    const gb = libre.bavail * libre.bsize / 1024 ** 3;
    const memoria = esTmpfs(dir);
    linea(gb > 1.5, `libre en ${dir}`, `${gb.toFixed(1)} GB${memoria ? '  ⚠ es RAM (tmpfs)' : ''}`);
  } catch {
    nota(`libre en ${dir}`, 'no se pudo medir');
  }
}

console.log('\nREPOSITORIOS');
linea(existsSync(path.join(RAIZ, '..', 'omics')), 'librería ../omics', 'el repo hermano');
if (existsSync(path.join(RAIZ, '..', 'plataformas'))) {
  linea(true, 'carpeta plataformas/', 'binarios multi-plataforma');
} else {
  nota('carpeta plataformas/', 'no está (normal fuera del zip de demo)');
}
linea(existsSync(path.join(RAIZ, '.env')), '.env', 'token compartido');

console.log('\nFRONTEND');
linea(existsSync(NODE_MODULES), 'node_modules', existsSync(NODE_MODULES) ? 'instalado' : 'FALTA (npm install)');

const pathTxt = path.join(NODE_MODULES, 'electron', 'path.txt');
const rutaEsperada = PLATAFORMA.startsWith('win32')
  ? 'electron.exe'
  : PLATAFORMA.startsWith('darwin')
    ? 'Electron.app/Contents/MacOS/Electron'
    : 'electron';
const binario = path.join(NODE_MODULES, 'electron', 'dist', ...rutaEsperada.split('/'));
linea(existsSync(binario), 'binario de Electron', existsSync(binario) ? rutaEsperada : 'FALTA');
if (existsSync(pathTxt)) {
  const declarado = readFileSync(pathTxt, 'utf8').trim();
  linea(declarado === rutaEsperada, 'path.txt de electron', declarado);
} else {
  linea(false, 'path.txt de electron', 'FALTA');
}

const esbuild = path.join(NODE_MODULES, '.bin', process.platform === 'win32' ? 'esbuild.cmd' : 'esbuild');
linea(existsSync(esbuild), 'esbuild', existsSync(esbuild) ? 'instalado' : 'FALTA');

// Los lanzadores: en POSIX son symlinks, en Windows archivos .cmd.
const shim = path.join(NODE_MODULES, '.bin', process.platform === 'win32' ? 'esbuild.cmd' : 'esbuild');
if (existsSync(shim)) {
  const esEnlace = process.platform !== 'win32' && lstatSync(shim).isSymbolicLink();
  linea(esEnlace || process.platform === 'win32', 'lanzadores de .bin', esEnlace ? 'symlinks' : '.cmd');
} else {
  linea(false, 'lanzadores de .bin', 'FALTA (npm rebuild)');
}

console.log('\nDOCKER');
const docker = correr('docker', ['--version']);
linea(docker.ok, 'docker', docker.ok ? docker.salida : 'no encontrado');
if (docker.ok) {
  const daemon = correr('docker', ['info', '--format', '{{.ServerVersion}}']);
  linea(daemon.ok, 'daemon', daemon.ok ? `versión ${daemon.salida}` : 'NO RESPONDE');
  // El modo del daemon: en modo Windows no se puede bajar ninguna imagen de
  // Linux (ni el buildkit), así que TODO falla con "no matching manifest for
  // windows/amd64". Es la causa más común de "a mí no me funciona".
  const osType = correr('docker', ['info', '--format', '{{.OSType}}']);
  const arch = correr('docker', ['info', '--format', '{{.Architecture}}']);
  const linux = osType.ok && osType.salida.trim() === 'linux';
  linea(
    linux,
    'modo del daemon',
    linux
      ? `linux/${arch.ok ? arch.salida.trim() : '?'}`
      : `⚠ ${osType.salida.trim()} — cambiá Docker a modo LINUX (Docker Desktop → Settings → General → Switch to Linux containers)`,
  );
  const imagenes = correr('docker', ['images', '--format', '{{.Repository}}:{{.Tag}}']);
  const tiene = imagenes.salida.split('\n').filter((l) => l.startsWith('pythomics-'));
  linea(
    tiene.length > 0,
    'imágenes pythomics',
    tiene.length > 0 ? tiene.join(', ') : 'ninguna (se construye al primer `npm run up`)',
  );
}

console.log('\nBACKEND');
// /v1/health pide el token compartido, así que un 401 también quiere decir
// "el servidor está ahí". Lo que no sirve es 000 (nadie responde).
// El destino de curl es el nulo del sistema: en Windows es NUL.
const nulo = process.platform === 'win32' ? 'NUL' : '/dev/null';
const salud = correr('curl', ['-s', '-o', nulo, '-w', '%{http_code}', 'http://127.0.0.1:8501/v1/health']);
if (salud.ok && salud.salida !== '000' && salud.salida !== '') {
  linea(true, 'salud del backend', `responde (HTTP ${salud.salida})`);
} else {
  nota('salud del backend', `no está corriendo (${salud.salida || 'sin respuesta'})`);
}

console.log(`\n=== ${problemas === 0 ? 'Todo en orden' : `${problemas} cosa(s) para mirar`} ===\n`);
