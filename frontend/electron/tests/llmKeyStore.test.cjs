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
 * La custodia de la clave, con un cifrador falso (P4).
 *
 * El cifrado real es de Electron (el keyring del SO), pero **la lógica del
 * almacén es nuestra**: qué se escribe, con qué permisos, qué se devuelve al
 * renderer y qué se borra. Eso se prueba acá con un `safeStorage` simulado,
 * inyectando el módulo `electron` en la caché de Node.
 *
 * El almacén tiene **dos modos**: con keyring del SO la clave se cifra y se
 * persiste en disco; sin keyring la clave vive solo en la memoria del
 * proceso (no se escribe nada) y se pierde al cerrar la app.
 *
 * Lo que NO se prueba acá (y sí el smoke, en la máquina del usuario) es que
 * el keyring del sistema operativo esté disponible.
 */

const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const Module = require('node:module');

/**
 * Carga el almacén con un `safeStorage` simulado.
 *
 * @param {{disponible?: boolean}} opciones
 * @returns {{LlmKeyStore: any, cifrados: string[], directorio: string}}
 */
function cargarConCifradorFalso(opciones = {}) {
  const disponible = opciones.disponible !== false;
  const cifrados = [];
  const directorio = fs.mkdtempSync(path.join(os.tmpdir(), 'llmkey-'));

  // Se inyecta `electron` en la caché: `require` lo devuelve tal cual.
  const electronStub = {
    app: { getPath: () => directorio },
    safeStorage: {
      isEncryptionAvailable: () => disponible,
      encryptString: (texto) => {
        cifrados.push(texto);
        // Un "cifrado" trivial: invierte los bytes. Es reversible y, a
        // propósito, NO contiene el texto plano (si lo contuviera, el test
        // de "el archivo no guarda la clave en claro" no probaría nada).
        return Buffer.from([...Buffer.from(texto, 'utf8')].reverse());
      },
      decryptString: (buffer) =>
        Buffer.from([...buffer].reverse()).toString('utf8'),
    },
  };

  const rutaElectron = require.resolve('electron');
  const original = require.cache[rutaElectron];
  require.cache[rutaElectron] = {
    id: rutaElectron,
    filename: rutaElectron,
    loaded: true,
    exports: electronStub,
  };

  // Se recarga el módulo para que capture el stub.
  delete require.cache[require.resolve('../llmKey.cjs')];
  const { LlmKeyStore } = require('../llmKey.cjs');

  return {
    LlmKeyStore,
    cifrados,
    directorio,
    restaurar() {
      if (original) require.cache[rutaElectron] = original;
      else delete require.cache[rutaElectron];
      delete require.cache[require.resolve('../llmKey.cjs')];
    },
  };
}

test('la clave guardada no queda en claro en el archivo', () => {
  const { LlmKeyStore, cifrados, directorio, restaurar } = cargarConCifradorFalso();
  try {
    const store = new LlmKeyStore(directorio);
    const resultado = store.set('sk-secreta-1234');

    assert.equal(resultado.ok, true);
    assert.equal(cifrados.length, 1);

    const contenido = fs.readFileSync(store.archivo, 'utf8');
    assert.equal(contenido.includes('sk-secreta-1234'), false);
  } finally {
    restaurar();
  }
});

test('el archivo cifrado se guarda con permisos 0600', () => {
  const { LlmKeyStore, directorio, restaurar } = cargarConCifradorFalso();
  try {
    const store = new LlmKeyStore(directorio);
    store.set('sk-secreta-1234');

    const modo = fs.statSync(store.archivo).mode & 0o777;
    assert.equal(modo, 0o600);
  } finally {
    restaurar();
  }
});

test('la clave vuelve intacta al leerla', () => {
  const { LlmKeyStore, directorio, restaurar } = cargarConCifradorFalso();
  try {
    const store = new LlmKeyStore(directorio);
    store.set('sk-secreta-1234');

    assert.equal(store.get(), 'sk-secreta-1234');
  } finally {
    restaurar();
  }
});

test('el estado no devuelve la clave, solo si hay y cómo termina', () => {
  const { LlmKeyStore, directorio, restaurar } = cargarConCifradorFalso();
  try {
    const store = new LlmKeyStore(directorio);

    const vacio = store.estado();
    assert.deepEqual(vacio, {
      disponible: true,
      configurada: false,
      final: null,
      persistida: false,
    });

    store.set('sk-secreta-1234');
    const lleno = store.estado();
    assert.equal(lleno.configurada, true);
    assert.equal(lleno.final, '••••1234');
    assert.equal(lleno.persistida, true);
    assert.equal(JSON.stringify(lleno).includes('secreta'), false);
  } finally {
    restaurar();
  }
});

test('borrar deja el almacén vacío', () => {
  const { LlmKeyStore, directorio, restaurar } = cargarConCifradorFalso();
  try {
    const store = new LlmKeyStore(directorio);
    store.set('sk-secreta-1234');
    assert.equal(store.get(), 'sk-secreta-1234');

    const borrado = store.clear();
    assert.equal(borrado.ok, true);
    assert.equal(store.get(), null);
    assert.equal(fs.existsSync(store.archivo), false);
  } finally {
    restaurar();
  }
});

test('con almacén del sistema la clave se persiste cifrada', () => {
  const { LlmKeyStore, directorio, restaurar } = cargarConCifradorFalso();
  try {
    const store = new LlmKeyStore(directorio);

    const resultado = store.set('sk-secreta-1234');
    assert.equal(resultado.ok, true);
    assert.equal(resultado.persistida, true);
    assert.equal(store.estado().persistida, true);
    assert.equal(fs.existsSync(store.archivo), true);
  } finally {
    restaurar();
  }
});

test('sin almacén del sistema la clave queda solo en memoria', () => {
  const { LlmKeyStore, cifrados, directorio, restaurar } = cargarConCifradorFalso({
    disponible: false,
  });
  try {
    const store = new LlmKeyStore(directorio);

    // La clave se acepta: sin keyring no se puede cifrar ni guardar, pero
    // el proveedor la necesita igual (S1).
    const resultado = store.set('sk-secreta-1234');
    assert.equal(resultado.ok, true);
    assert.equal(resultado.persistida, false);

    // Y no se escribe nada en disco (S2).
    assert.equal(cifrados.length, 0);
    assert.equal(fs.existsSync(store.archivo), false);

    // Pero la clave está: el proceso main la puede pegar en la cabecera.
    assert.equal(store.get(), 'sk-secreta-1234');

    const estado = store.estado();
    assert.equal(estado.disponible, false);
    assert.equal(estado.configurada, true);
    assert.equal(estado.final, '••••1234');
    assert.equal(estado.persistida, false);

    // Y se puede borrar.
    assert.equal(store.clear().ok, true);
    assert.equal(store.get(), null);
    assert.equal(store.estado().configurada, false);
    assert.equal(fs.existsSync(store.archivo), false);
  } finally {
    restaurar();
  }
});

test('una clave vacía se rechaza', () => {
  const { LlmKeyStore, cifrados, directorio, restaurar } = cargarConCifradorFalso();
  try {
    const store = new LlmKeyStore(directorio);

    assert.equal(store.set('').ok, false);
    assert.equal(store.set('   ').ok, false);
    assert.equal(store.set(null).ok, false);
    assert.equal(cifrados.length, 0);
  } finally {
    restaurar();
  }
});
