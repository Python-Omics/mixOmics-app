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
 * Simula la primera vez: borra lo que una máquina nueva no tendría.
 *
 *   node scripts/simular-primera-vez.mjs              # lista lo que se borraría
 *   node scripts/simular-primera-vez.mjs --todo --si   # lo borra de verdad
 *
 * Se borran solo cosas que se regeneran solas:
 *
 *   --frontend   frontend/node_modules   (se rehace con npm install)
 *   --docker     las imágenes pythomics-*  (se reconstruyen con npm run up)
 *   --env        .env                    (se regenera con el token)
 *   --cache      ~/.cache/pythomics-demo  (los binarios descargados)
 *
 * Después: `npm run dev` recorre el camino completo de una máquina nueva.
 *
 * Lo que NO se toca: el repositorio de la librería (`../omics`), las
 * imágenes que no son de pythomics y los volúmenes de datos.
 */

import { spawnSync } from 'node:child_process';
import { existsSync, rmSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const RAIZ = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const args = process.argv.slice(2);
const ejecutar = args.includes('--si');
const todo = args.includes('--todo');

const objetivos = {
  frontend: {
    titulo: 'las dependencias del frontend',
    que: [path.join(RAIZ, 'frontend', 'node_modules')],
    como: 'npm install las rehace',
  },
  docker: {
    titulo: 'las imágenes de pythomics',
    que: [],
    como: 'npm run up las reconstruye (tarda ~13 min)',
  },
  env: {
    titulo: 'el .env con el token',
    que: [path.join(RAIZ, '.env')],
    como: 'el setup lo regenera',
  },
  cache: {
    titulo: 'el caché de binarios descargados',
    que: [path.join(os.homedir(), '.cache', 'pythomics-demo')],
    como: 'se vuelven a descargar (o se copian de plataformas/)',
  },
};

const pedidos = todo
  ? Object.keys(objetivos)
  : Object.keys(objetivos).filter((k) => args.includes(`--${k}`));

if (pedidos.length === 0) {
  console.log('\nQué se puede borrar:\n');
  for (const [clave, obj] of Object.entries(objetivos)) {
    console.log(`  --${clave.padEnd(10)} ${obj.titulo}  (${obj.como})`);
  }
  console.log('\n  --todo       todo lo de arriba\n');
  console.log('Ejemplo: node scripts/simular-primera-vez.mjs --todo --si\n');
  process.exit(0);
}

const IMAGENES = ['pythomics-backend:full', 'pythomics-backend:base', 'pythomics-backend:build', 'pythomics-smoke:dev'];

console.log(`\n${ejecutar ? 'BORRANDO' : 'SE BORRARÍA'} (${pedidos.join(', ')}):\n`);
for (const clave of pedidos) {
  const obj = objetivos[clave];
  if (clave === 'docker') {
    for (const imagen of IMAGENES) {
      const r = spawnSync('docker', ['image', 'inspect', imagen], { encoding: 'utf8' });
      if (r.status === 0) {
        console.log(`  ${ejecutar ? 'borrada' : 'se borraría'}  la imagen ${imagen}`);
        if (ejecutar) spawnSync('docker', ['rmi', '-f', imagen], { encoding: 'utf8' });
      }
    }
    continue;
  }
  for (const ruta of obj.que) {
    if (!existsSync(ruta)) continue;
    console.log(`  ${ejecutar ? 'borrado' : 'se borraría'}   ${ruta}`);
    if (ejecutar) rmSync(ruta, { recursive: true, force: true });
  }
}

console.log('\nAhora: npm run dev\n');
