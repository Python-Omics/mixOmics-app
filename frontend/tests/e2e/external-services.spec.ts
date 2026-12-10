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

import { test, expect, type Locator, type Page } from '@playwright/test';
import { createIntl } from 'react-intl';
import { installApiMock } from '../../playwright.config';
import es from '../../src/i18n/es.json' with { type: 'json' };

/**
 * Tests E2E de la sección "Servicios externos" del panel de configuración.
 *
 * La sección muestra el estado de cada pieza por separado (el almacén de
 * claves del SO, el índice de embeddings, el proveedor local y el remoto) y
 * deja configurar proveedor, clave y modelo (P6 de la feature de LLM
 * externo).
 *
 * Todo el copy sale del catálogo: el test no escribe ni una palabra visible.
 */

/**
 * Formatea un mensaje del catálogo con interpolación.
 *
 * Los que llevan valores (el estado de la clave guardada) no son literales.
 */
function msg(key: string, values?: Record<string, string | number>): string {
  return createIntl({ locale: 'es', messages: es }).formatMessage(
    { id: key },
    values,
  );
}

/** El "final" enmascarado que devuelve el almacén de claves del mock. */
const FINAL_CLAVE = '••••1234';

/**
 * Abre Configuración y la sección "Servicios externos".
 *
 * Devuelve el diálogo: las aserciones van dentro de él.
 */
async function abrirServiciosExternos(page: Page): Promise<Locator> {
  await page.getByRole('button', { name: es['home.cta'] }).click();
  await page.getByRole('button', { name: es['nav.openSettings'] }).click();
  const dialog = page.getByRole('dialog', { name: es['settings.title'] });
  await dialog
    .getByRole('navigation', { name: es['settings.sectionsLabel'] })
    .getByRole('button', { name: es['settings.ext.section'] })
    .click();
  return dialog;
}

/**
 * El radio de un proveedor (el nombre lo declara el backend, no el
 * catálogo: es el dato del proveedor, no texto de la interfaz).
 */
function proveedor(dialog: Locator, nombre: string): Locator {
  return dialog.getByRole('radio', { name: new RegExp(nombre) });
}

/** El campo de la clave: `input[type=password]` no tiene rol accesible. */
function campoClave(dialog: Locator): Locator {
  return dialog.getByPlaceholder(es['settings.ext.keyPlaceholder']);
}

/** El mensaje de resultado de una acción (guardar, probar, borrar). */
function mensaje(dialog: Locator, texto: string): Locator {
  return dialog.getByRole('status').filter({ hasText: texto });
}

test.describe('Configuración — Servicios externos', () => {
  test.beforeEach(async ({ page }) => {
    await page.addInitScript(installApiMock, {
      // Proveedor remoto por defecto: las filas del proveedor local y del
      // remoto solo se ven a la vez si el elegido NO es el local.
      llmProveedor: 'openrouter',
      llmModels: ['qwen2.5:1.5b', 'llama3.1:8b'],
      llmModelo: 'llama3.1:8b',
    });
    await page.goto('/');
  });

  test('muestra el estado de cada pieza', async ({ page }) => {
    const dialog = await abrirServiciosExternos(page);

    await expect(
      dialog.getByText(es['settings.ext.keyringLabel'], { exact: true }),
    ).toBeVisible();
    await expect(
      dialog.getByText(es['settings.ext.embeddingsLabel'], { exact: true }),
    ).toBeVisible();
    await expect(
      dialog.getByText(es['settings.ext.localLabel'], { exact: true }),
    ).toBeVisible();
  });

  test('el campo de la clave solo aparece si el proveedor la exige', async ({
    page,
  }) => {
    const dialog = await abrirServiciosExternos(page);

    // El proveedor local no pide clave.
    await proveedor(dialog, 'Ollama').click();
    await expect(campoClave(dialog)).toHaveCount(0);

    // El remoto sí: el mock lo declara con `requiere_clave: true`.
    await proveedor(dialog, 'OpenRouter').click();
    await expect(campoClave(dialog)).toBeVisible();
  });

  test('guarda la clave en el almacén del sistema', async ({ page }) => {
    const dialog = await abrirServiciosExternos(page);

    await campoClave(dialog).fill('sk-test-1234');
    await dialog.getByRole('button', { name: es['settings.ext.keySave'] }).click();

    await expect(mensaje(dialog, es['settings.ext.keySaved'])).toHaveText(
      es['settings.ext.keySaved'],
    );
    // El panel vuelve a preguntar el almacén: ahora hay clave, y solo
    // sale su final enmascarado (RNF-S-1).
    await expect(
      dialog.getByText(
        msg('settings.ext.keyringConfigured', { final: FINAL_CLAVE }),
        { exact: true },
      ),
    ).toBeVisible();
    // Con almacén, el hint de "se guarda cifrada" es cierto y se muestra.
    await expect(
      dialog.getByText(es['settings.ext.keyHint'], { exact: true }),
    ).toBeVisible();
  });

  test('prueba la conexión y guarda el modelo', async ({ page }) => {
    const dialog = await abrirServiciosExternos(page);

    await dialog
      .getByRole('button', { name: es['settings.ext.testButton'] })
      .click();
    await expect(mensaje(dialog, es['settings.ext.testOk'])).toHaveText(
      es['settings.ext.testOk'],
    );

    const modelos = dialog.getByRole('combobox', {
      name: es['settings.ext.modelHeading'],
    });
    await modelos.selectOption('qwen2.5:1.5b');
    await dialog.getByRole('button', { name: es['settings.ext.modelSave'] }).click();
    await expect(mensaje(dialog, es['settings.ext.modelSaved'])).toHaveText(
      es['settings.ext.modelSaved'],
    );
  });
});

/**
 * La máquina sin almacén de secretos del sistema operativo.
 *
 * Sin keyring la clave no se puede cifrar ni guardar, pero el proveedor la
 * necesita igual: la clave queda solo en la memoria de la sesión y se
 * pierde al cerrar la app. La fila del keyring avisa (no es un error) y el
 * aviso lleva icono, no solo color (WCAG 1.4.1).
 */
test.describe('Configuración — Servicios externos sin almacén del sistema', () => {
  test.beforeEach(async ({ page }) => {
    await page.addInitScript(installApiMock, {
      llmProveedor: 'openrouter',
      llmModels: ['qwen2.5:1.5b', 'llama3.1:8b'],
      llmModelo: 'llama3.1:8b',
      llmKeyDisponible: false,
    });
    await page.goto('/');
  });

  test('avisa que la clave es de esta sesión y la guarda igual', async ({
    page,
  }) => {
    const dialog = await abrirServiciosExternos(page);

    const fila = dialog
      .locator('li')
      .filter({ hasText: es['settings.ext.keyringLabel'] });
    await expect(fila.locator('svg.text-sem-warning')).toHaveCount(1);
    await expect(fila.locator('svg.text-sem-error')).toHaveCount(0);
    await expect(
      fila.getByText(es['settings.ext.keyringUnavailable'], { exact: true }),
    ).toBeVisible();
    // El hint de "se guarda cifrada" sería falso acá: no se oculta solo el
    // texto, también el aviso de que la clave persiste.
    await expect(
      dialog.getByText(es['settings.ext.keyHint'], { exact: true }),
    ).toHaveCount(0);

    // La clave se guarda igual: sin almacén, vive solo en esta sesión.
    await campoClave(dialog).fill('sk-test-1234');
    await dialog.getByRole('button', { name: es['settings.ext.keySave'] }).click();

    await expect(
      dialog
        .locator('li')
        .getByText(msg('settings.ext.keyringSessionKey', { final: FINAL_CLAVE }), {
          exact: true,
        }),
    ).toBeVisible();
    await expect(
      mensaje(dialog, msg('settings.ext.keyringSessionKey', { final: FINAL_CLAVE })),
    ).toBeVisible();
  });
});
