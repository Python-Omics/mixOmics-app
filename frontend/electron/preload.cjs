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
 * Preload script — puente seguro entre UI (renderer) y Electron (main).
 *
 * Convenciones:
 *   - contextIsolation + sandbox activos (ver electron/main.cjs).
 *   - Se expone una única API `window.pyxAPI` vía contextBridge.
 *   - El renderer NO tiene acceso a Node, fs, ni ipcRenderer directamente.
 *   - Todo el tráfico HTTP al backend va por los handlers `api:request`
 *     (JSON) y `api:upload` (multipart/form-data), que hacen el fetch a
 *     127.0.0.1:8501. El renderer nunca toca el puerto.
 *   - Los streams (logs del backend) llegan por eventos IPC y se devuelven
 *     al callback; cada `onXxx()` retorna un `unsubscribe()` para limpieza.
 */

const { contextBridge, ipcRenderer, webUtils } = require('electron');

/**
 * Rutas que el usuario realmente eligio o arrastro.
 *
 * El renderer puede nombrar cualquier path y el proceso main lo leeria del
 * disco: sin esta lista, un renderer comprometido podria subir (y dejar en
 * el directorio de datos) un archivo arbitrario del sistema, por ejemplo una
 * clave SSH.
 *
 * La lista se llena **solo** con paths que pasaron por `getPathForFile`, que
 * solo devuelve una ruta real para un `File` genuino del usuario: un `File`
 * sintetizado en JavaScript devuelve cadena vacia.
 */
const resolvedPaths = new Set();

contextBridge.exposeInMainWorld('pyxAPI', {
  // --- Estado del backend ---
  getBackendStatus: () => ipcRenderer.invoke('backend:status'),
  restartBackend: () => ipcRenderer.invoke('backend:restart'),

  /**
   * Obtiene la ruta de un archivo que el usuario eligió o arrastró.
   *
   * `webUtils.getPathForFile` es la forma soportada de obtener esa ruta en
   * Electron 33: la propiedad `File.path` se eliminó en Electron 32. El
   * `File` nunca tiene que leerse entero en el renderer; el proceso main
   * abre la ruta y arma el cuerpo multipart desde el disco.
   */
  getPathForFile: (file) => {
    const path = webUtils.getPathForFile(file);
    // Queda autorizada para una sola subida.
    if (path) resolvedPaths.add(path);
    return path;
  },

  // --- Proxy HTTP al backend ---
  api: {
    request: (method, path, body) =>
      ipcRenderer.invoke('api:request', { method, path, body }),
    get: (path) =>
      ipcRenderer.invoke('api:request', { method: 'GET', path }),
    post: (path, body) =>
      ipcRenderer.invoke('api:request', { method: 'POST', path, body }),
    delete: (path) =>
      ipcRenderer.invoke('api:request', { method: 'DELETE', path }),
    // Subida de archivos: viaja como multipart/form-data (campo `file`).
    // `path` es una ruta local; `content` queda como fallback para assets
    // estáticos que no tienen una ruta que Electron pueda abrir.
    upload: (path, filename, content) => {
      if (path) {
        if (!resolvedPaths.has(path)) {
          return Promise.resolve({
            ok: false,
            status: 0,
            error: 'ruta no autorizada por el usuario',
          });
        }
        // De un solo uso: una ruta no sirve para subir el mismo archivo dos
        // veces.
        resolvedPaths.delete(path);
      }
      return ipcRenderer.invoke('api:upload', { path, filename, content });
    },
    // Figuras: el renderer pide el PNG de un job y arma un `blob:` URL con
    // el base64 que vuelve. El token compartido NO llega al renderer: lo
    // usa el proceso main, que es el único que conoce el puerto.
    getFigure: (jobId, name) =>
      ipcRenderer.invoke('api:file', { jobId, name }),
  },

  // --- Custodia de la clave del LLM ---
  //
  // El renderer puede guardar y borrar la clave, y preguntar por su estado,
  // pero nunca la recibe: el texto plano no sale del proceso main.
  llmKey: {
    status: () => ipcRenderer.invoke('llm:key-status'),
    set: (clave) => ipcRenderer.invoke('llm:key-set', { clave }),
    clear: () => ipcRenderer.invoke('llm:key-clear'),
  },

  // --- Exportación de figuras al disco ---
  //
  // El renderer NO manda rutas: solo el identificador del job y el nombre
  // de la figura. El destino lo elige el usuario en el diálogo nativo del
  // proceso main, y los bytes los baja y escribe ese mismo proceso (S3.2).
  file: {
    /**
     * Exporta una figura. `name` es el nombre SIN extensión: la extensión
     * sale del `content-type` de la respuesta del backend (S4.2).
     *
     * `kind` dice qué artefacto es: `figura` (lo de siempre) o `reporte`.
     * El proceso main arma la URL según el tipo; el renderer nunca manda
     * rutas en ninguno de los dos casos.
     *
     * @param {string} jobId
     * @param {string} name
     * @param {'figura'|'reporte'} [kind]
     * @returns {Promise<{ok: boolean, canceled: boolean, path: string|null, written: number, renamed: boolean, bytes: number, error?: string}>}
     */
    save: (jobId, name, kind) =>
      ipcRenderer.invoke('file:save', {
        jobId,
        name,
        kind: kind || 'figura',
      }),

    /**
     * Exporta todas las figuras de la corrida a una carpeta.
     *
     * @param {string} jobId
     * @param {string[]} names - Nombres de las figuras (sin extensión).
     * @returns {Promise<{ok: boolean, canceled: boolean, directory: string|null, written: number, renamed: boolean, files: string[], failed: string[], error?: string}>}
     */
    saveAll: (jobId, names) =>
      ipcRenderer.invoke('file:save-all', { jobId, names }),

    /**
     * Muestra en el explorador lo último exportado de esa figura.
     *
     * `name` con '*' revela la carpeta de la exportación masiva.
     * El renderer no manda ninguna ruta: el proceso main resuelve el destino
     * desde su propio registro (S3.2). Es accion del usuario: exportar no abre
     * el explorador por si solo (S3.6).
     *
     * @param {string} jobId
     * @param {string} name
     * @returns {Promise<{ok: boolean, path?: string, skipped?: boolean, error?: string}>}
     */
    reveal: (jobId, name) =>
      ipcRenderer.invoke('file:reveal', { jobId, name }),
  },

  // --- Streams del subproceso ---
  onBackendLog: (callback) => {
    const listener = (_event, entry) => callback(entry);
    ipcRenderer.on('backend:log', listener);
    return () => ipcRenderer.removeListener('backend:log', listener);
  },
  onBackendExit: (callback) => {
    const listener = (_event, info) => callback(info);
    ipcRenderer.on('backend:exit', listener);
    return () => ipcRenderer.removeListener('backend:exit', listener);
  },
  onBackendError: (callback) => {
    const listener = (_event, err) => callback(err);
    ipcRenderer.on('backend:error', listener);
    return () => ipcRenderer.removeListener('backend:error', listener);
  },
});