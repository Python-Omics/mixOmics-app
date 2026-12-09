/**
 * Custodia de la clave del proveedor de LLM (P4).
 *
 * La clave nunca sale de este módulo hacia el renderer: el renderer solo
 * recibe un estado ("hay clave", "termina en ...abcd") y nunca el texto.
 * El texto plano vive en la memoria del proceso main y sale únicamente
 * pegado a una cabecera HTTP hacia el backend local.
 *
 * El almacén es el keyring del sistema operativo (RNF-S-1):
 * `safeStorage` de Electron cifra con el secreto del SO (libsecret en Linux,
 * Keychain en macOS, DPAPI en Windows). El resultado cifrado se guarda en un
 * archivo del `userData`; sin cifrado disponible, no se guarda nada.
 */

const { app, safeStorage } = require('electron');
const fs = require('node:fs');
const path = require('node:path');

const NOMBRE_ARCHIVO = 'llm-key.bin';

class LlmKeyStore {
  /**
   * @param {string} [directorio] Dónde vive el archivo cifrado. Por defecto,
   *   el `userData` de Electron. Se resuelve en el momento de usarlo para que
   *   el módulo se pueda cargar fuera de Electron (los tests de la política).
   */
  constructor(directorio) {
    this._directorio = directorio || null;
  }

  /** El directorio donde vive el archivo cifrado. */
  get directorio() {
    return this._directorio || app.getPath('userData');
  }

  /** La ruta del archivo cifrado. */
  get archivo() {
    return path.join(this.directorio, NOMBRE_ARCHIVO);
  }

  /** Si el sistema operativo tiene un almacén de secretos usable. */
  get disponible() {
    try {
      return safeStorage.isEncryptionAvailable();
    } catch (err) {
      return false;
    }
  }

  /**
   * Guarda la clave cifrada.
   *
   * @param {string} clave Texto plano de la clave del proveedor.
   * @returns {{ok: boolean, error?: string}}
   */
  set(clave) {
    if (typeof clave !== 'string' || clave.trim() === '') {
      return { ok: false, error: 'clave vacía' };
    }
    if (!this.disponible) {
      return {
        ok: false,
        error: 'el sistema operativo no tiene un almacén de secretos disponible',
      };
    }
    try {
      const cifrado = safeStorage.encryptString(clave.trim());
      fs.mkdirSync(this.directorio, { recursive: true });
      // 0600: solo el usuario que corre la app puede leerlo.
      fs.writeFileSync(this.archivo, cifrado, { mode: 0o600 });
      return { ok: true };
    } catch (err) {
      return { ok: false, error: err.message };
    }
  }

  /**
   * Devuelve la clave en texto plano. Solo la usa el proceso main para
   * pegarla a la cabecera de la petición.
   *
   * @returns {string|null}
   */
  get() {
    if (!this.disponible) return null;
    try {
      if (!fs.existsSync(this.archivo)) return null;
      const cifrado = fs.readFileSync(this.archivo);
      if (!cifrado || cifrado.length === 0) return null;
      return safeStorage.decryptString(cifrado);
    } catch (err) {
      return null;
    }
  }

  /** Borra la clave guardada. */
  clear() {
    try {
      if (fs.existsSync(this.archivo)) fs.unlinkSync(this.archivo);
      return { ok: true };
    } catch (err) {
      return { ok: false, error: err.message };
    }
  }

  /**
   * Estado para el renderer: nunca la clave, solo si hay y cómo termina.
   *
   * @returns {{disponible: boolean, configurada: boolean, final: string|null}}
   */
  estado() {
    const clave = this.get();
    return {
      disponible: this.disponible,
      configurada: Boolean(clave),
      final: clave ? enmascarar(clave) : null,
    };
  }
}

/**
 * Enmascara una clave para poder mostrarla sin exponerla.
 *
 * @param {string} clave
 * @returns {string} Los últimos cuatro caracteres, con puntos delante.
 */
function enmascarar(clave) {
  const limpio = String(clave).trim();
  if (limpio.length <= 4) return '••••';
  return `••••${limpio.slice(-4)}`;
}

/**
 * Rutas del backend que llevan la clave del proveedor de LLM.
 *
 * Son las que **consumen** la clave: listar modelos de un proveedor remoto,
 * chatear con el RAG y generar un reporte con narrativa. Ninguna otra la
 * necesita, y mandarla de más sería exponerla.
 */
const RUTAS_CON_CLAVE_LLM = [
  '/v1/llm/modelos',
  '/v1/rag/chat',
  '/v1/model_llm/',
  '/v1/reporte/',
];

/**
 * Si una ruta del backend tiene que llevar la clave del LLM.
 *
 * El camino se normaliza antes de comparar: si no, una ruta con `..`
 * podría pasar el prefijo y llevar la clave a otro endpoint.
 *
 * @param {string} apiPath
 * @returns {boolean}
 */
function pideClaveLlm(apiPath) {
  let ruta;
  try {
    ruta = new URL(apiPath, 'http://localhost').pathname;
  } catch (err) {
    return false;
  }
  return RUTAS_CON_CLAVE_LLM.some((prefijo) => ruta.startsWith(prefijo));
}

/**
 * Si una URL apunta al propio equipo.
 *
 * La clave del proveedor no puede viajar a un host remoto: si alguien
 * configura un backend externo que no sea local, la clave se deja de
 * mandar en lugar de exponerla.
 *
 * @param {string} url
 * @returns {boolean}
 */
function esLoopback(url) {
  try {
    // El hostname de un IPv6 literal viene con corchetes: `[::1]`.
    const host = new URL(url).hostname;
    return (
      host === '127.0.0.1' ||
      host === 'localhost' ||
      host === '::1' ||
      host === '[::1]'
    );
  } catch (err) {
    return false;
  }
}

module.exports = { LlmKeyStore, enmascarar, pideClaveLlm, esLoopback };
