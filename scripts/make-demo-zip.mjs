#!/usr/bin/env node
/**
 * Arma el paquete de demostración: los dos repositorios, uno al lado del otro,
 * listos para que alguien descomprima y ejecute `npm run dev`.
 *
 *   node scripts/make-demo-zip.mjs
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
 *          └── omics/            ← el hermano, un nivel arriba
 *
 *   3. Imprime la ruta y el tamaño, para subirlo a donde haga falta.
 *
 * NO incluye: la imagen de Docker (3 GB: se compila en la máquina de quien
 * prueba, ~13 min) ni las dependencias del frontend (se instalan con
 * `npm run setup`, y son distintas en cada sistema operativo).
 */

import { execFileSync } from 'node:child_process';
import { existsSync, mkdtempSync, readdirSync, statSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const RAIZ = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const HERMANO = path.resolve(RAIZ, '..', 'omics');
const LIBRERIA = 'https://github.com/Python-Omics/omics.git';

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

if (!existsSync(HERMANO)) {
  console.error(`[demo] falta el repo hermano: ${HERMANO}`);
  console.error(`[demo] cloná la librería con: git clone ${LIBRERIA}`);
  process.exit(1);
}

const shaApp = git(['rev-parse', '--short', 'HEAD'], RAIZ);
const shaLib = git(['rev-parse', '--short', 'HEAD'], HERMANO);
// Nombre estable: el link del README no se rompe al regenerarlo. Los sha
// quedan en la salida (y en el README) para saber qué se probó.
const nombre = 'pythomics-demo.zip';

const temporal = mkdtempSync(path.join(os.tmpdir(), 'pythomics-demo-'));
const destino = path.join(RAIZ, nombre);

try {
  // 1. El estado commiteado de cada repo, en su carpeta.
  for (const [repo, carpeta] of [[RAIZ, 'mixOmics-app'], [HERMANO, 'omics']]) {
    const destinoCarpeta = path.join(temporal, carpeta);
    execFileSync('mkdir', ['-p', destinoCarpeta]);
    execFileSync('sh', ['-c', `git archive --format=tar HEAD | tar -x -C "${destinoCarpeta}"`], {
      cwd: repo,
      stdio: 'inherit',
    });
  }

  // 1b. El propio paquete de demostración está versionado (es lo que se
  // descarga), así que el archive lo trae: hay que sacarlo o el zip se
  // contiene a sí mismo y duplica de tamaño.
  for (const carpeta of ['mixOmics-app', 'omics']) {
    execFileSync('sh', ['-c', `rm -f "${temporal}/${carpeta}"/*.zip`], { stdio: 'inherit' });
  }

  // 2. El zip, con las dos carpetas en la raíz.
  execFileSync('rm', ['-f', destino]);
  execFileSync(
    'sh',
    ['-c', `cd "${temporal}" && zip -qr "${destino}" mixOmics-app omics`],
    { stdio: 'inherit' },
  );

  // 3. El resumen.
  const mb = (statSync(destino).size / (1024 * 1024)).toFixed(1);
  console.log(`[demo] app ${shaApp} · librería ${shaLib}`);
  console.log(`[demo] ${destino} (${mb} MB)`);
  console.log('[demo] contenido:');
  for (const carpeta of readdirSync(temporal)) {
    console.log(`[demo]   ${carpeta}/`);
  }
} finally {
  execFileSync('rm', ['-rf', temporal]);
}
