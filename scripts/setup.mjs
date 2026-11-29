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
function correr(comando, args) {
  const resultado = spawnSync(comando, args, {
    cwd: RAIZ,
    stdio: 'inherit',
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
if (!existsSync(BINARIO_ELECTRON)) {
  console.log(
    '[setup] bajando el binario de Electron (npm >= 11.19 bloquea su postinstall)...',
  );
  const instalador = path.join(NODE_MODULES, 'electron', 'install.js');
  if (!existsSync(instalador) || !correr('node', [instalador])) {
    console.error(
      '[setup] no se pudo bajar el binario de Electron. Probá:\n' +
        '  rm -rf frontend/node_modules/electron && npm --prefix frontend install',
    );
    process.exit(1);
  }
} else {
  console.log('[setup] el binario de Electron ya está.');
}

console.log('[setup] listo. Ahora: npm run dev');
