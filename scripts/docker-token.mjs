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
 * Genera (o rota) el token compartido del entorno de contenedores.
 *
 *   node scripts/docker-token.mjs            → crea el token si falta
 *   node scripts/docker-token.mjs --rotate   → genera uno nuevo siempre
 *
 * Lo escribe en `.env` (que ya está en el .gitignore) y lo imprime: el MISMO
 * valor lo necesita el Electron del host para hablar con el backend del
 * contenedor, así que no hace falta copiarlo a mano.
 *
 * El token es obligatorio: toda ruta de la API exige la cabecera
 * `X-Pythomics-Token` (`backend/app/api.py:83`). Sin él, el Compose no
 * arranca — es a propósito, porque sin esa barrera cualquier página web
 * abierta por el usuario podría escribirle al backend local (RNF-S-3, RB-9).
 */

import { randomBytes } from 'node:crypto';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const RAIZ = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const ARCHIVO_ENV = path.join(RAIZ, '.env');
const PLANTILLA = path.join(RAIZ, 'docker', 'env.example');
const CLAVE = 'PYTHOMICS_API_TOKEN';
const rotar = process.argv.includes('--rotate');

// 1. Si no hay .env, se crea desde la plantilla.
if (!existsSync(ARCHIVO_ENV)) {
  if (!existsSync(PLANTILLA)) {
    console.error(`No se encontró la plantilla ${PLANTILLA}`);
    process.exit(1);
  }
  writeFileSync(ARCHIVO_ENV, readFileSync(PLANTILLA, 'utf8'));
  console.log('Se creó .env a partir de docker/env.example');
}

// 2. Se lee el token actual.
const original = readFileSync(ARCHIVO_ENV, 'utf8');
const lineas = original.split(/\r?\n/);
const indice = lineas.findIndex((linea) => linea.trim().startsWith(`${CLAVE}=`));
const actual =
  indice >= 0 ? lineas[indice].slice(lineas[indice].indexOf('=') + 1).trim() : '';

// 2.b. Se sincronizan las claves que falten con la plantilla.
//
// El `.env` de una máquina puede haber quedado viejo (la plantilla creció:
// se agregó una variable nueva). Este script lo deja al día: toda clave de la
// plantilla que no esté en el `.env` se agrega con su valor por defecto.
if (existsSync(PLANTILLA)) {
  const plantilla = readFileSync(PLANTILLA, 'utf8').split(/\r?\n/);
  for (const linea of plantilla) {
    const limpia = linea.trim();
    if (!limpia || limpia.startsWith('#')) continue;
    const igual = limpia.indexOf('=');
    if (igual <= 0) continue;
    const clave = limpia.slice(0, igual).trim();
    if (!clave) continue;
    if (lineas.some((existente) => existente.trim().startsWith(`${clave}=`))) continue;
    lineas.push(`${clave}=${limpia.slice(igual + 1).trim()}`);
    console.log(`Se agregó ${clave} al .env (estaba en la plantilla y faltaba).`);
  }
}

// 3. Si falta (o se pidió rotar), se genera uno nuevo: 32 bytes aleatorios.
const token = !actual || rotar ? randomBytes(32).toString('hex') : actual;

if (indice >= 0) {
  lineas[indice] = `${CLAVE}=${token}`;
} else {
  lineas.push(`${CLAVE}=${token}`);
}

const terminaEnNewline = original.endsWith('\n');
writeFileSync(ARCHIVO_ENV, lineas.join('\n') + (terminaEnNewline ? '\n' : ''));

// 4. Se informa.
if (actual && !rotar) {
  console.log(`El token ya estaba en .env (no se cambió).`);
  console.log('Para rotarlo:  npm run token -- --rotate');
} else {
  console.log('Token nuevo, escrito en .env:');
  console.log(`  ${token}`);
}

console.log('');
console.log('Para el Electron del host (habla con el backend del contenedor):');
console.log(`  PYTHOMICS_API_TOKEN=${token} npm run dev:electron`);
