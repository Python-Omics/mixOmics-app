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
 * La política de la clave del LLM (P4/P5).
 *
 * Son las reglas que deciden **si** y **a dónde** viaja la clave del
 * proveedor. Se prueban como funciones puras: el cifrado en sí depende del
 * keyring del SO y se exercised en la app real.
 */

const test = require('node:test');
const assert = require('node:assert');

const { enmascarar, pideClaveLlm, esLoopback } = require('../llmKey.cjs');

test('la clave se enmascara dejando solo los últimos cuatro caracteres', () => {
  assert.equal(enmascarar('sk-proj-abcdef123456'), '••••3456');
  assert.equal(enmascarar('abcd'), '••••');
  assert.equal(enmascarar('ab'), '••••');
  assert.equal(enmascarar(''), '••••');
});

test('solo las rutas que consumen la clave la llevan', () => {
  assert.equal(pideClaveLlm('/v1/llm/modelos'), true);
  assert.equal(pideClaveLlm('/v1/llm/modelos?proveedor=openrouter'), true);
  assert.equal(pideClaveLlm('/v1/rag/chat'), true);
  assert.equal(pideClaveLlm('/v1/model_llm/'), true);
  assert.equal(pideClaveLlm('/v1/reporte/'), true);
});

test('las rutas que no la necesitan no la llevan', () => {
  assert.equal(pideClaveLlm('/v1/llm/proveedores'), false);
  assert.equal(pideClaveLlm('/v1/llm/config'), false);
  assert.equal(pideClaveLlm('/v1/llm/configuracion'), false);
  assert.equal(pideClaveLlm('/v1/health'), false);
  assert.equal(pideClaveLlm('/v1/model/'), false);
  assert.equal(pideClaveLlm('/v1/archivos/'), false);
});

test('una ruta con .. no puede colar la clave en otro endpoint', () => {
  // La ruta se normaliza igual que la normaliza el servidor: lo que se
  // compara es el camino que el backend va a ver de verdad.
  assert.equal(pideClaveLlm('/v1/llm/modelos/../rag/chat'), false);
  assert.equal(pideClaveLlm('/v1/llm/modelos/../../v1/archivos/'), false);
  assert.equal(pideClaveLlm('/v1/rag/chat/../../v1/archivos/'), false);
});

test('una ruta inválida no revienta', () => {
  assert.equal(pideClaveLlm(''), false);
  assert.equal(pideClaveLlm('http://[malformada'), false);
});

test('la clave solo viaja a un backend local', () => {
  assert.equal(esLoopback('http://127.0.0.1:8501'), true);
  assert.equal(esLoopback('http://localhost:8501'), true);
  assert.equal(esLoopback('http://[::1]:8501'), true);
});

test('un backend remoto no recibe la clave', () => {
  assert.equal(esLoopback('https://openrouter.ai/api/v1'), false);
  assert.equal(esLoopback('http://192.168.1.10:8501'), false);
  assert.equal(esLoopback(''), false);
  assert.equal(esLoopback('no-es-una-url'), false);
});
