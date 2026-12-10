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
 * Arma el paquete de demostración: los dos repositorios, uno al lado del otro,
 * listos para que alguien descomprima y ejecute `npm run dev`.
 *
 *   node scripts/make-demo-zip.mjs                 # solo el código (~6 MB)
 *   node scripts/make-demo-zip.mjs --full          # + node_modules (~140 MB)
 *   node scripts/make-demo-zip.mjs --full --plataformas   # + los binarios de
 *                                                             #   las otras
 *                                                             #   plataformas
 *
 * Qué hace:
 *
 *   1. Toma el estado COMMITEADO de los dos repos (git archive HEAD): ni
 *      `.git`, ni `node_modules`, ni el `.venv` de 560 MB, ni datos locales.
 *      El snapshot queda con el sha en el nombre, así se sabe qué se probó.
 *   2. Los arma con la estructura que espera el compose:
 *
 *          pythomics-demo.zip
 *          ├── mixOmics-app/
 *          ├── omics/            ← el hermano, un nivel arriba
 *          └── plataformas/       ← con --plataformas: los binarios de cada
 *                                    plataforma (electron, esbuild, rollup)
 *
 *   3. Imprime la ruta y el tamaño, para subirlo a donde haga falta.
 *
 * POR QUÉ `--plataformas`: las dependencias de Node son casi todas JavaScript
 * puro (portables), pero TRES paquetes llevan un binario específico de la
 * plataforma: `electron`, `@esbuild/*` y `@rollup/*`. Con npm >= 11.19 los
 * postinstall quedan bloqueados y el binario de Electron hay que bajarlo
 * aparte; si la red no llega, la app no arranca. El paquete los lleva ya
 * puestos, y `scripts/setup.mjs` elige los de la plataforma donde se abre.
 *
 * NO incluye: la imagen de Docker (3 GB: se compila en la máquina de quien
 * prueba, ~13 min).
 */

import { execFileSync } from 'node:child_process';
import {
  cpSync,
  existsSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  rmSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const RAIZ = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const FRONTEND = path.join(RAIZ, 'frontend');
const HERMANO = path.resolve(RAIZ, '..', 'omics');
const LIBRERIA = 'https://github.com/Python-Omics/omics.git';

// Plataformas cuyo binario se suma al paquete (la del host ya viene en sus
// propias node_modules).
const PLATAFORMAS = ['win32-x64', 'darwin-arm64'];

// El nombre del ejecutable de Electron, por plataforma: lo lee el propio
// paquete electron de su `path.txt`.
const RUTA_ELECTRON = {
  'linux-x64': 'electron',
  'win32-x64': 'electron.exe',
  'darwin-x64': 'Electron.app/Contents/MacOS/Electron',
  'darwin-arm64': 'Electron.app/Contents/MacOS/Electron',
};

// Los paquetes de npm con binario propio, por plataforma.
const PAQUETES = {
  'linux-x64': {
    esbuild: '@esbuild/linux-x64',
    rollup: '@rollup/rollup-linux-x64-gnu',
  },
  'win32-x64': {
    esbuild: '@esbuild/win32-x64',
    rollup: '@rollup/rollup-win32-x64-msvc',
  },
  'darwin-arm64': {
    esbuild: '@esbuild/darwin-arm64',
    rollup: '@rollup/rollup-darwin-arm64',
  },
};

const CACHE = path.join(os.homedir(), '.cache', 'pythomics-demo');

// El temporal va al disco y no a /tmp: en muchas máquinas /tmp es un tmpfs
// (vive en la RAM) y armar el paquete necesita cerca de 1 GB entre el
// árbol de trabajo y el zip.
const TEMPORAL_BASE = existsSync('/var/tmp') ? '/var/tmp' : os.tmpdir();

/**
 * Corre un comando de git y devuelve su stdout.
 *
 * @param {string[]} args
 * @param {string} cwd
 * @returns {string}
 */
function git(args, cwd) {
  return execFileSync('git', args, { cwd, encoding: 'utf8', maxBuffer: 1 << 24 }).trim();
}

/**
 * Corre un comando de shell y deja que falle si falla.
 *
 * @param {string} comando
 * @returns {string}
 */
function sh(comando) {
  return execFileSync('sh', ['-c', comando], { stdio: 'inherit' });
}

/**
 * Las versiones de los tres paquetes con binario, segun el lockfile.
 *
 * @returns {{electron: string, esbuild: string, rollup: string}}
 */
function versiones() {
  const lock = JSON.parse(readFileSync(path.join(FRONTEND, 'package-lock.json'), 'utf8'));
  const buscar = (prefijo) => {
    for (const [ruta, datos] of Object.entries(lock.packages || {})) {
      const nombre = ruta.split('node_modules/').pop();
      if (nombre === prefijo) return datos.version;
    }
    return null;
  };
  return {
    electron: buscar('electron'),
    esbuild: buscar('@esbuild/linux-x64'),
    rollup: buscar('@rollup/rollup-linux-x64-gnu'),
  };
}

/**
 * Baja un archivo a la cache (si no esta ya) y devuelve su ruta.
 *
 * @param {string} nombre
 * @param {string} url
 * @param {string} [comando] como obtenerlo si no esta en la cache
 * @returns {string}
 */
function bajar(nombre, url, comando) {
  mkdirSync(CACHE, { recursive: true });
  const destino = path.join(CACHE, nombre);
  if (existsSync(destino) && statSync(destino).size > 0) {
    return destino;
  }
  if (comando) {
    sh(comando.replaceAll('@ARCHIVO@', destino).replaceAll('@CACHE@', CACHE));
  } else {
    sh(`curl -sL --max-time 1800 -o "@ARCHIVO@" "${url}"`.replaceAll('@ARCHIVO@', destino));
  }
  if (!existsSync(destino) || statSync(destino).size === 0) {
    throw new Error(`no se pudo bajar ${nombre}`);
  }
  return destino;
}

/**
 * Arma el directorio de una plataforma: electron, esbuild y rollup.
 *
 * @param {string} plataforma
 * @param {string} destino
 * @param {{electron: string, esbuild: string, rollup: string}} ver
 */
function prepararPlataforma(plataforma, destino, ver) {
  const dir = path.join(destino, plataforma);
  mkdirSync(path.join(dir, 'electron'), { recursive: true });
  mkdirSync(path.join(dir, 'esbuild'), { recursive: true });
  mkdirSync(path.join(dir, 'rollup'), { recursive: true });

  // electron: el zip trae una carpeta con el nombre de la versión adentro.
  const zip = bajar(
    `electron-v${ver.electron}-${plataforma}.zip`,
    `https://github.com/electron/electron/releases/download/v${ver.electron}/electron-v${ver.electron}-${plataforma}.zip`,
  );
  const tmp = mkdtempSync(path.join(TEMPORAL_BASE, 'pythomics-plat-'));
  try {
    sh(`unzip -q "${zip}" -d "${tmp}"`);
    // El zip de Electron NO trae carpeta interna: sus archivos están en la
    // raíz (en linux hay `locales/`, en macOS `Electron.app/`, en windows
    // los ejecutables sueltos). Si alguna vez viniera con una carpeta, se
    // usa esa; si no, la raíz entera es el contenido.
    const entradas = readdirSync(tmp);
    const conCarpeta =
      entradas.length === 1 && statSync(path.join(tmp, entradas[0])).isDirectory();
    const origen = conCarpeta ? path.join(tmp, entradas[0]) : tmp;
    const destinoDist = path.join(dir, 'electron', 'dist');
    rmSync(destinoDist, { recursive: true, force: true });
    cpSync(origen, destinoDist, { recursive: true });
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
  writeFileSync(path.join(dir, 'electron', 'path.txt'), RUTA_ELECTRON[plataforma]);

  // esbuild y rollup: paquetes de npm (el .tgz trae `package/` adentro).
  for (const [carpeta, paquete, version] of [
    ['esbuild', PAQUETES[plataforma].esbuild, ver.esbuild],
    ['rollup', PAQUETES[plataforma].rollup, ver.rollup],
  ]) {
    const nombre = path.basename(paquete);
    // npm llama al .tgz con el scope adelante: @rollup/rollup-win32-x64-msvc
    // → rollup-rollup-win32-x64-msvc-<version>.tgz
    const nombreTgz = `${paquete.replace('@', '').replace('/', '-')}-${version}.tgz`;
    const tgz = bajar(
      `${carpeta}-${plataforma}-${version}.tgz`,
      '',
      // `npm pack` deja el .tgz con ese nombre; se empaqueta en un
      // subdirectorio aparte porque el destino del cache tiene otro nombre.
      `mkdir -p "@CACHE@/pack" && cd "@CACHE@/pack"` +
        ` && npm pack "${paquete}@${version}" > /dev/null` +
        ` && mv "${nombreTgz}" "@ARCHIVO@"`,
    );
    const tmp2 = mkdtempSync(path.join(TEMPORAL_BASE, 'pythomics-pkg-'));
    try {
      sh(`tar -xzf "${tgz}" -C "${tmp2}"`);
      cpSync(path.join(tmp2, 'package'), path.join(dir, carpeta, nombre), {
        recursive: true,
      });
    } finally {
      rmSync(tmp2, { recursive: true, force: true });
    }
  }
}

if (!existsSync(HERMANO)) {
  console.error(`[demo] falta el repo hermano: ${HERMANO}`);
  console.error(`[demo] cloná la librería con: git clone ${LIBRERIA}`);
  process.exit(1);
}

const shaApp = git(['rev-parse', '--short', 'HEAD'], RAIZ);
const shaLib = git(['rev-parse', '--short', 'HEAD'], HERMANO);
// Nombre estable: el link del README no se rompe al regenerarlo. Los sha
// quedan en la salida (y en el README) para saber qué se probó.
const COMPLETO = process.argv.includes('--full');
const MULTI = process.argv.includes('--plataformas');
const nombre = COMPLETO ? 'pythomics-demo-full.zip' : 'pythomics-demo.zip';

const temporal = mkdtempSync(path.join(TEMPORAL_BASE, 'pythomics-demo-'));
const destino = path.join(RAIZ, nombre);

try {
  // 1. El estado commiteado de cada repo, en su carpeta.
  for (const [repo, carpeta] of [[RAIZ, 'mixOmics-app'], [HERMANO, 'omics']]) {
    const destinoCarpeta = path.join(temporal, carpeta);
    mkdirSync(destinoCarpeta, { recursive: true });
    sh(`git archive --format=tar HEAD | tar -x -C "${destinoCarpeta}"`);
  }

  // 1b. El propio paquete de demostración está versionado (es lo que se
  // descarga), así que el archive lo trae: hay que sacarlo o el zip se
  // contiene a sí mismo y duplica de tamaño.
  for (const carpeta of ['mixOmics-app', 'omics']) {
    sh(`rm -f "${temporal}/${carpeta}"/*.zip`);
  }

  // 1c. Con --full, el frontend viaja con sus dependencias YA instaladas
  // (binario de Electron y de esbuild incluidos): en la máquina de destino
  // no hace falta ni npm install ni descargar nada.
  if (COMPLETO) {
    sh(`cp -r "${FRONTEND}/node_modules" "${temporal}/mixOmics-app/frontend/node_modules"`);
  }

  // 1d. Con --plataformas, los binarios de las otras plataformas, para que
  // el paquete sirva en Windows y macOS también.
  if (MULTI) {
    const ver = versiones();
    console.log(`[demo] binarios: electron ${ver.electron}, esbuild ${ver.esbuild}, rollup ${ver.rollup}`);
    for (const plataforma of PLATAFORMAS) {
      console.log(`[demo] preparando ${plataforma}...`);
      prepararPlataforma(plataforma, path.join(temporal, 'plataformas'), ver);
    }
  }

  // 2. El zip, con las carpetas en la raíz.
  // `-y` guarda los enlaces simbólicos como enlaces: `node_modules/.bin/` son
  // symlinks y, si el zip los convierte en archivos, los lanzadores quedan
  // copiados y sus `require` relativos se rompen ("Cannot find module
  // '../src/assert'").
  rmSync(destino, { force: true });
  const incluir = COMPLETO ? 'mixOmics-app omics' : 'mixOmics-app omics';
  const extra = MULTI ? ' plataformas' : '';
  sh(`cd "${temporal}" && zip -qry "${destino}"${extra} ${incluir}`);

  // 3. El resumen.
  const mb = (statSync(destino).size / (1024 * 1024)).toFixed(1);
  console.log(`[demo] app ${shaApp} · librería ${shaLib}`);
  console.log(`[demo] ${destino} (${mb} MB)`);
  console.log('[demo] contenido:');
  for (const carpeta of readdirSync(temporal)) {
    console.log(`[demo]   ${carpeta}/`);
  }
} finally {
  rmSync(temporal, { recursive: true, force: true });
}
