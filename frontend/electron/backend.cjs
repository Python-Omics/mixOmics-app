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

'use strict';

/**
 * BackendManager — spawn del backend FastAPI local (uvicorn en :8501).
 *
 * Responsabilidades:
 *   - Detectar Python (python3 / python, o venv en backend/.venv/).
 *   - Lanzar `python main.py` como subproceso con cwd en backend/.
 *   - Esperar a que /v1/health responda 200 (polling, timeout 30s).
 *   - Capturar stdout/stderr, escribirlos a un archivo de log
 *     y emitirlos vía EventEmitter para que la UI los muestre.
 *   - Cleanup en stop() con SIGTERM y fallback SIGKILL.
 *
 * Modo externo (opt-in): con `external: true` el manager NO spawnea nada.
 * El backend ya está levantado en otra parte (por ejemplo, el contenedor
 * de desarrollo) y la app solo lo espera y le habla. En ese modo no hay
 * subproceso, no hay log propio, y `stop()` es un no-op: el backend no es
 * de la app y no lo puede apagar.
 */

const { spawn } = require('node:child_process');
const { EventEmitter } = require('node:events');
const http = require('node:http');
const path = require('node:path');
const fs = require('node:fs');

/**
 * Tope de tamaño del archivo de log antes de rotarlo (5 MB).
 */
const MAX_LOG_BYTES = 5 * 1024 * 1024;

class BackendManager extends EventEmitter {
  /**
   * @param {object} opts
   * @param {string} opts.backendDir - directorio donde vive main.py
   * @param {number} [opts.port=8501]
   * @param {string} opts.userDataDir - directorio para el log file
   * @param {string} [opts.dataDir] - directorio de datos del backend.
   *   En desarrollo apunta al repo (backend/data, gitignorado); en producción
   *   al perfil del usuario, que siempre es escribible.
   * @param {string} [opts.apiToken] - token compartido con la API. Se pasa
   *   por entorno: es la credencial que impide que una página web cualquiera
   *   escriba en el backend local.
   * @param {boolean} [opts.inheritStdio] - si el backend escribe su stdout
   *   y su stderr directamente en la terminal del proceso Electron. En
   *   desarrollo eso deja los logs de uvicorn a la vista, mezclados con los
   *   de Vite. En producción no hay terminal, así que la salida se captura
   *   por un pipe: se escribe en el archivo de log y se emite por IPC.
   * @param {boolean} [opts.external=false] - si es true, el backend es
   *   externo: no se spawnea, no se rota el log y `stop()` no hace nada.
   *   Solo espera a que `/v1/health` del URL externo responda.
   * @param {string|null} [opts.externalUrl=null] - URL base del backend
   *   externo (por ejemplo `http://backend:8501`). Solo se usa con
   *   `external: true`.
   */
  /**
   * Rota el archivo de log si supera el tope de tamaño.
   *
   * La rotación ocurre al arrancar, con ningún stream abierto: rotar en
   * caliente exigiría cerrar y reabrir el stream, y en Windows el rename
   * falla si otro proceso tiene el archivo abierto. Se conserva una copia
   * anterior, así que el disco queda acotado a dos archivos.
   *
   * Si la rotación falla, la app tiene que arrancar igual: es preferible
   * un log que crece a una app que no abre.
   *
   * @param {number} [maxBytes] - tope de tamaño del log.
   * @returns {boolean} - true si el log se rotó.
   */
  rotateLogIfNeeded(maxBytes = MAX_LOG_BYTES) {
    try {
      if (!fs.existsSync(this.logPath)) return false;
      if (fs.statSync(this.logPath).size <= maxBytes) return false;

      const anterior = `${this.logPath}.1`;
      if (fs.existsSync(anterior)) fs.unlinkSync(anterior);
      fs.renameSync(this.logPath, anterior);
      return true;
    } catch (err) {
      this.emit('log', {
        stream: 'system',
        text: `[manager] No se pudo rotar el log: ${err.message}\n`,
        timestamp: Date.now(),
      });
      return false;
    }
  }

  constructor({
    backendDir,
    port = 8501,
    userDataDir,
    dataDir,
    apiToken,
    inheritStdio = false,
    external = false,
    externalUrl = null,
  }) {
    super();
    this.backendDir = backendDir;
    this.port = port;
    this.userDataDir = userDataDir;
    this.dataDir = dataDir ?? path.join(userDataDir, 'data');
    this.apiToken = apiToken;
    this.inheritStdio = inheritStdio;
    this.external = external;
    this.externalUrl = externalUrl;
    this.logPath = path.join(userDataDir, 'backend.log');
    /** @type {import('node:child_process').ChildProcess | null} */
    this.process = null;
    /**
     * Estado del backend externo: true cuando `/v1/health` del URL externo
     * respondió 200. En modo local siempre es false (el estado real está
     * en `this.process`).
     */
    this.externalReady = false;
    this.startError = null;
  }

  /**
   * Decide qué binario de Python invocar.
   * Prioriza un venv local (backend/.venv) si existe; si no, usa el del sistema.
   */
  resolvePythonCommand() {
    const isWindows = process.platform === 'win32';
    const venvPython = isWindows
      ? path.join(this.backendDir, '.venv', 'Scripts', 'python.exe')
      : path.join(this.backendDir, '.venv', 'bin', 'python');

    if (fs.existsSync(venvPython)) {
      return { command: venvPython, args: ['main.py'], source: 'venv' };
    }

    const systemPython = isWindows ? 'python' : 'python3';
    return { command: systemPython, args: ['main.py'], source: 'system' };
  }

  /**
   * Inicia el subproceso y espera a que /v1/health responda 200.
   * @param {object} [opts]
   * @param {number} [opts.timeoutMs=30000]
   */
  async start({ timeoutMs = 30000 } = {}) {
    // Modo externo: no hay subproceso que spawnear. Solo se espera a que
    // el backend de afuera esté listo.
    if (this.external) {
      return this._startExternal({ timeoutMs });
    }

    if (this.process) {
      throw new Error('El backend ya está en ejecución');
    }

    fs.mkdirSync(this.userDataDir, { recursive: true });

    // En desarrollo el stdout/stderr del backend va directo a la terminal
    // (stdio: 'inherit'): el hijo escribe en el mismo descriptor de archivo
    // que Electron, así que los logs de uvicorn se ven sin tener que abrir
    // un tail del archivo. En producción no hay terminal, y además el log
    // tiene que quedar en disco y disponible por IPC, así que se captura
    // por un pipe.
    const inheritStdio = this.inheritStdio;
    if (!inheritStdio) {
      // El log de la sesión anterior se rota antes de abrir el nuevo, para
      // que no crezca sin límite.
      this.rotateLogIfNeeded();
    }
    const logStream = inheritStdio
      ? null
      : fs.createWriteStream(this.logPath, { flags: 'a' });

    if (logStream) {
      const header = `\n===== Pythomics backend start @ ${new Date().toISOString()} =====\n`;
      logStream.write(header);
    }

    const { command, args, source } = this.resolvePythonCommand();
    this.emit('log', {
      stream: 'system',
      text: `[manager] Python: ${command} (source=${source})\n`,
      timestamp: Date.now(),
    });

    let proc;
    try {
      proc = spawn(command, args, {
        cwd: this.backendDir,
        stdio: inheritStdio ? 'inherit' : 'pipe',
        env: {
          ...process.env,
          PYTHONUNBUFFERED: '1', // fuerza flush para ver logs en tiempo real
          // El backend resuelve su directorio de datos a partir de esta
          // variable. Sin ella usaría backend/data (repo), que en
          // producción puede no ser escribible.
          PYTHOMICS_DATA_DIR: this.dataDir,
          // Credencial del backend. Viaja por el canal del spawn, no por la
          // red; el backend la exige en cada petición.
          PYTHOMICS_API_TOKEN: this.apiToken,
        },
      });
    } catch (err) {
      this.startError = err.message;
      this.emit('error', { message: err.message });
      throw err;
    }

    this.process = proc;

    // Con stdio: 'inherit' no hay tubería que leer: la salida ya fue a la
    // terminal. En el modo pipe, cada línea va al archivo de log y se
    // emite por IPC para que la UI pueda mostrarla.
    if (logStream) {
      proc.stdout.on('data', (chunk) => this._handleStream('stdout', chunk, logStream));
      proc.stderr.on('data', (chunk) => this._handleStream('stderr', chunk, logStream));
    }

    proc.on('exit', (code, signal) => {
      this.emit('exit', { code, signal });
      this.process = null;
    });

    proc.on('error', (err) => {
      // Por ejemplo: ENOENT si no hay Python
      this.startError = err.message;
      this.emit('error', { message: err.message });
    });

    // Esperar readiness con manejo de timeout
    try {
      await this.waitForReady({ timeoutMs });
    } catch (err) {
      // Dejar que el caller decida qué hacer, pero no matar el subproceso
      // (puede que arranque más tarde y se conecte solo).
      this.emit('log', {
        stream: 'system',
        text: `[manager] Advertencia: ${err.message}\n`,
        timestamp: Date.now(),
      });
      throw err;
    }
  }

  /**
   * Modo externo: espera a que el backend externo esté listo.
   *
   * No se spawnea nada, no se crea el archivo de log y no se rota: el
   * backend de afuera no es de la app, y su salida no es nuestra.
   *
   * @param {object} opts
   * @param {number} opts.timeoutMs
   * @returns {Promise<void>}
   */
  async _startExternal({ timeoutMs }) {
    if (!this.externalUrl) {
      const err = new Error(
        'Modo externo: falta la URL del backend externo (PYTHOMICS_BACKEND_URL)',
      );
      this.startError = err.message;
      this.emit('error', { message: err.message });
      throw err;
    }

    this.emit('log', {
      stream: 'system',
      text: `[manager] Backend externo: ${this.externalUrl}\n`,
      timestamp: Date.now(),
    });

    try {
      await this.waitForReady({ timeoutMs });
    } catch (err) {
      this.startError = err.message;
      this.emit('error', { message: err.message });
      throw err;
    }

    this.externalReady = true;
    this.emit('log', {
      stream: 'system',
      text: `[manager] Backend externo listo: ${this.externalUrl}\n`,
      timestamp: Date.now(),
    });
  }

  _handleStream(stream, chunk, logStream) {
    const text = chunk.toString();
    logStream.write(text);
    this.emit('log', { stream, text, timestamp: Date.now() });
  }

  /**
   * Polling a /v1/health hasta 200 o timeout.
   *
   * En modo externo el polling va contra la URL externa (por ejemplo
   * `http://backend:8501`); en modo local, contra el backend propio en
   * 127.0.0.1.
   */
  waitForReady({ timeoutMs = 30000, intervalMs = 250 } = {}) {
    const start = Date.now();
    const base = this.external
      ? String(this.externalUrl)
      : `http://127.0.0.1:${this.port}`;
    const url = `${base.replace(/\/+$/, '')}/v1/health`;

    // La URL se valida antes de arrancar el polling: un `http.get` con una
    // URL inválida tira de forma sincrónica, y dentro del `setTimeout` eso
    // sería una excepción sin capturar.
    let destino;
    try {
      destino = new URL(url);
    } catch {
      return Promise.reject(new Error(`URL de backend inválida: ${url}`));
    }

    return new Promise((resolve, reject) => {
      const tryOnce = () => {
        // El subproceso propio puede morir antes de estar listo: en ese
        // caso no hay sentido seguir esperando. En modo externo no hay
        // subproceso, así que el chequeo no aplica.
        if (!this.external && this.process === null && !this.startError) {
          return reject(new Error('El subproceso del backend terminó antes de estar listo'));
        }

        if (Date.now() - start > timeoutMs) {
          return reject(new Error(
            `Backend no respondió en ${timeoutMs}ms (${url}). ` +
            (this.external
              ? 'Revisá que el backend externo esté levantado y que el token coincida.'
              : (this.inheritStdio
                ? 'Sus logs están en esta terminal.'
                : `Revisá el log en: ${this.logPath}`)),
          ));
        }

        const req = http.get(
          destino,
          {
            timeout: 1000,
            headers: { 'X-Pythomics-Token': this.apiToken },
          },
          (res) => {
            res.resume();
            if (res.statusCode === 200) return resolve();
            setTimeout(tryOnce, intervalMs);
          },
        );
        req.on('error', () => setTimeout(tryOnce, intervalMs));
        req.on('timeout', () => req.destroy());
      };
      tryOnce();
    });
  }

  /**
   * Mata el subproceso. SIGTERM primero, SIGKILL si no responde.
   *
   * En modo externo no hay nada que matar: el backend no es de la app (lo
   * para quien lo levantó, por ejemplo `docker compose down`). Es un
   * no-op a propósito.
   */
  async stop({ timeoutMs = 5000 } = {}) {
    if (this.external) return;

    if (!this.process) return;

    const proc = this.process;
    this.process = null;

    return new Promise((resolve) => {
      const killTimer = setTimeout(() => {
        try { proc.kill('SIGKILL'); } catch { /* noop */ }
        resolve();
      }, timeoutMs);

      proc.once('exit', () => {
        clearTimeout(killTimer);
        resolve();
      });

      try { proc.kill('SIGTERM'); } catch { /* noop */ }
    });
  }
}

module.exports = { BackendManager };