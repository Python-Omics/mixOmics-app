#!/usr/bin/env node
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
import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const RAIZ = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const FRONTEND = path.join(RAIZ, 'frontend');
const NODE_MODULES = path.join(FRONTEND, 'node_modules');
const BINARIO_ELECTRON = path.join(
  NODE_MODULES,
  'electron',
  'dist',
  'electron',
);
const SCRIPT_TOKEN = path.join(RAIZ, 'scripts', 'docker-token.mjs');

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
  const resultado = spawnSync(comando, args, {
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
  const binario = path.join(NODE_MODULES, '.bin', 'esbuild');
  if (!existsSync(binario)) {
    return false;
  }
  const resultado = spawnSync(binario, ['--version'], {
    cwd: RAIZ,
    stdio: 'ignore',
    shell: true,
  });
  return resultado.status === 0;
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
const hayBinario = () => existsSync(BINARIO_ELECTRON);

if (hayBinario()) {
  console.log('[setup] el binario de Electron ya está.');
} else {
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
    // Se limpia ELECTRON_SKIP_BINARY_DOWNLOAD: con esa variable puesta, el
    // instalador de Electron sale con codigo 0 SIN descargar nada y sin decir
    // nada (un fallo que no se ve en ninguna parte).
    correr('node', [instalador], { ELECTRON_SKIP_BINARY_DOWNLOAD: '' });
  }
  if (!hayBinario() && process.env.ELECTRON_MIRROR) {
    // Red que no llega a github.com: el mirror sirve el mismo binario y el
    // checksum se sigue verificando contra el checksums.json del paquete
    // electron (mismo control de integridad que npm).
    console.log('[setup] reintentando con ELECTRON_MIRROR...');
    correr('node', [instalador], {
      ELECTRON_SKIP_BINARY_DOWNLOAD: '',
      ELECTRON_MIRROR: process.env.ELECTRON_MIRROR,
    });
  }
  if (!hayBinario()) {
    // Ultimo recurso: el motor de npm, que con el campo `allowScripts` del
    // package.json tiene permiso para correr el postinstall.
    console.log('[setup] probando con npm rebuild...');
    correr('npm', ['--prefix', 'frontend', 'rebuild', 'electron']);
  }
  if (!hayBinario()) {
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
