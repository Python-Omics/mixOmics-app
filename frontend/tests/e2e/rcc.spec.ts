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

import { test as base, expect, type Page } from '@playwright/test';
import { createIntl } from 'react-intl';
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import type {
  ApiCallRecord,
  ProgressStage,
  UploadResponse,
} from '../../src/lib/types';
import { installApiMock } from '../../playwright.config';
import es from '../../src/i18n/es.json' with { type: 'json' };

/**
 * Tests E2E del RCC en la pantalla de configuración.
 *
 * El RCC es NO supervisado (no pide variable de clase) y relaciona DOS
 * bloques de variables: el body lleva `x_block` y `y_block` (y no lleva
 * `target`). El flow comprueba las dos cosas y, al final, que el request
 * lleva el cuerpo canónico que declara el contrato compartido con el
 * backend real.
 */

/** Formatea un mensaje del catálogo (los que interpolan valores). */
function msg(key: string, values?: Record<string, string | number>): string {
  const intl = createIntl({ locale: 'es', messages: es });
  return intl.formatMessage({ id: key }, values);
}


type MockWindow = {
  __apiCalls?: ApiCallRecord[];
};

type TestFixtures = {
  /**
   * Overrides del resumen del bloque que devuelve la subida del mock.
   *
   * El dataset del contrato tiene 20 variables por bloque: el `keepX` del
   * contrato (10) tiene que entrar en el control.
   */
  block: Partial<UploadResponse['block']> | undefined;
  /** Etapas por las que pasa el job en cada consulta de polling. */
  jobStages: ProgressStage[] | undefined;
};

const test = base.extend<TestFixtures>({
  block: async ({}, use) => {
    await use(undefined);
  },
  jobStages: async ({}, use) => {
    await use(undefined);
  },
});

// ─────────────────────────────────────────────────────────────────────────────
// El contrato compartido con el backend real
// ─────────────────────────────────────────────────────────────────────────────

/** Ruta del contrato compartido con el backend real. */
function rutaContrato(): string {
  const aqui = path.dirname(fileURLToPath(import.meta.url));
  return path.resolve(
    aqui,
    '..',
    '..',
    '..',
    'backend',
    'tests',
    'contract.json',
  );
}

type Contract = {
  placeholders: Record<string, { tipo: string; descripcion: string }>;
  requests: Array<{
    name: string;
    method: string;
    path: string;
    status: number;
    body: Record<string, unknown>;
  }>;
};

let contratoCache: Contract | null = null;

/** Lee (una sola vez) el contrato compartido con el backend. */
function leerContrato(): Contract {
  if (!contratoCache) {
    const ruta = rutaContrato();
    if (!existsSync(ruta)) {
      throw new Error(`No se encuentra el contrato compartido en ${ruta}.`);
    }
    contratoCache = JSON.parse(readFileSync(ruta, 'utf8')) as Contract;
  }
  return contratoCache;
}

/** El cuerpo canónico de una petición del contrato. */
function cuerpoCanonico(
  contrato: Contract,
  nombre: string,
): Record<string, unknown> {
  const encontrada = contrato.requests.find((r) => r.name === nombre);
  if (!encontrada) {
    throw new Error(`El contrato no define la petición '${nombre}'.`);
  }
  return encontrada.body;
}

/**
 * Los placeholders de un cuerpo canónico: campo -> nombre del placeholder.
 *
 * Un placeholder es un string que empieza con `$` (por ejemplo
 * `$dataset_id`): lo que el backend real pone en ese campo depende de la
 * corrida, así que se compara la forma, no el valor.
 */
function placeholdersDelBody(
  canonico: Record<string, unknown>,
  contrato: Contract,
): Record<string, string> {
  const mapa: Record<string, string> = {};
  for (const [campo, valor] of Object.entries(canonico)) {
    if (typeof valor === 'string' && valor in contrato.placeholders) {
      mapa[campo] = valor;
    }
  }
  return mapa;
}

/** Reemplaza por su placeholder los campos que el contrato declara variables. */
function normalizar(cuerpo: unknown, mapa: Record<string, string>): unknown {
  if (Array.isArray(cuerpo)) {
    return cuerpo.map((item) => normalizar(item, mapa));
  }
  if (cuerpo && typeof cuerpo === 'object') {
    const salida: Record<string, unknown> = {};
    for (const [clave, valor] of Object.entries(
      cuerpo as Record<string, unknown>,
    )) {
      salida[clave] = mapa[clave] ? mapa[clave] : normalizar(valor, mapa);
    }
    return salida;
  }
  return cuerpo;
}

/** ¿El valor cumple el tipo que el contrato declara para el placeholder? */
function cumpleTipoDeclarado(valor: unknown, tipo: string): boolean {
  switch (tipo) {
    case 'string':
      return typeof valor === 'string' && valor.length > 0;
    case 'integer':
      return typeof valor === 'number' && Number.isInteger(valor);
    case 'number':
      return typeof valor === 'number';
    default:
      return true;
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Utilidades del flow
// ─────────────────────────────────────────────────────────────────────────────

/** Lee el registro de llamadas al backend que arma el mock de Playwright. */
async function readApiCalls(page: Page): Promise<ApiCallRecord[]> {
  return page.evaluate(() => (window as unknown as MockWindow).__apiCalls ?? []);
}

/** Espera a que aparezca una llamada que cumpla el filtro. */
async function esperarLlamada(
  page: Page,
  filtro: (c: ApiCallRecord) => boolean,
) {
  await expect
    .poll(async () => (await readApiCalls(page)).filter(filtro).length)
    .toBeGreaterThan(0);
}

/** La app arranca en la pantalla de Inicio. */
async function gotoPipeline(page: Page) {
  await page.getByRole('button', { name: es['home.cta'] }).click();
  await expect(page.getByText(es['topbar.step.load'])).toBeVisible();
}

/** Sube un CSV de prueba por el dropzone. */
async function uploadCsv(page: Page, name: string) {
  await page.locator('#file-input').setInputFiles({
    name,
    mimeType: 'text/csv',
    buffer: Buffer.from('s1,s2,s3\n1.0,2.0,3.0\n4.0,5.0,6.0\n'),
  });
}

/**
 * Mockea los 3 assets del dataset nutrimouse: los 2 bloques numéricos y la
 * tabla de metadata (fenotipo).
 */
async function mockNutrimouseAssets(page: Page) {
  await page.route('**/datasets/nutrimouse_gene.csv', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'text/csv',
      body: 'g1,g2,g3\n1.0,2.0,3.0\n4.0,5.0,6.0\n',
    });
  });
  await page.route('**/datasets/nutrimouse_lipid.csv', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'text/csv',
      body: 'l1,l2\n0.1,0.2\n0.3,0.4\n',
    });
  });
  await page.route('**/datasets/nutrimouse_meta.csv', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'text/csv',
      body: 'sample,genotype,diet\n1,wt,lin\n2,wt,sun\n',
    });
  });
}

// ─────────────────────────────────────────────────────────────────────────────
// El RCC en la pantalla de configuración
// ─────────────────────────────────────────────────────────────────────────────

test.describe('RCC en la pantalla de configuración', () => {
  test.use({
    block: { columns: ['genotype', 'diet'], n_variables: 20 },
    jobStages: ['queued'],
  });

  test.beforeEach(async ({ page, block, jobStages }) => {
    await page.addInitScript(installApiMock, {
      uploadResponse: undefined,
      block,
      jobStages,
      jobError: undefined,
      targetValues: ['wt', 'ppar'],
    });
    await page.goto('/');
  });

  /** Sube los CSV indicados y llega a la pantalla de configuración. */
  async function gotoConfigure(page: Page, archivos: string[] = ['demo.csv']) {
    await gotoPipeline(page);
    for (const archivo of archivos) {
      await uploadCsv(page, archivo);
    }
    await page.getByRole('button', { name: es['load.next'] }).click();
    await expect(page.getByText(es['topbar.step.configure'])).toBeVisible();
    await esperarLlamada(page, (c) => c.method === 'POST' && c.path === '/v1/datasets/');
  }

  /** El banner de AVISO del formulario de modelo (faltan datos). */
  function bannerAviso(page: Page) {
    return page.getByRole('alert').filter({ hasText: es['model.invalidMissing'] });
  }

  /** El selector del bloque X del RCC. */
  function selectorX(page: Page) {
    return page.getByLabel(es['model.rccXBlockLabel']);
  }

  /** El selector del bloque Y del RCC. */
  function selectorY(page: Page) {
    return page.getByLabel(es['model.rccYBlockLabel']);
  }

  /** El body del POST /v1/model/ (la última llamada). */
  async function cuerpoModelo(page: Page): Promise<Record<string, unknown>> {
    const llamadas = await readApiCalls(page);
    const modelo = llamadas
      .filter((c) => c.method === 'POST' && c.path === '/v1/model/')
      .pop();
    return (modelo?.body ?? {}) as Record<string, unknown>;
  }

  test('el selector ofrece el RCC con su descripción', async ({ page }) => {
    await gotoConfigure(page);

    const opciones = page
      .getByRole('radiogroup', { name: es['model.typeLabel'] })
      .getByRole('radio');
    await expect(opciones.nth(6)).toHaveAttribute('value', 'RCC');

    await page.getByRole('radio', { name: 'RCC' }).check();
    await expect(page.getByText(es['model.descRcc'])).toBeVisible();
  });

  test('el RCC no pide variable de clase', async ({ page }) => {
    // Dos bloques de variables: el RCC se configura con ellos.
    await gotoConfigure(page, ['demo.csv', 'demo2.csv']);

    await page.getByRole('radio', { name: 'RCC' }).check();

    // Sin variable de clase el análisis puede correr: el RCC no es
    // supervisado (a diferencia del DIABLO y el sPLS-DA, que avisan).
    await expect(bannerAviso(page)).toHaveCount(0);

    // El contraste: el sPLS-DA sí la exige y avisa.
    await page.getByRole('radio', { name: 'sPLS-DA' }).check();
    await expect(bannerAviso(page)).toContainText(es['model.invalidNoTarget']);
    await page.getByRole('radio', { name: 'RCC' }).check();
    await expect(bannerAviso(page)).toHaveCount(0);

    // Con la alineación confirmada, el análisis se puede ejecutar sin
    // haber elegido variable de clase.
    await page
      .getByRole('button', { name: es['configure.alignmentConfirm'] })
      .click();
    await esperarLlamada(
      page,
      (c) =>
        c.method === 'POST' &&
        /\/align\/$/.test(c.path) &&
        (c.body as { confirmed?: boolean } | undefined)?.confirmed === true,
    );

    const ejecutar = page.getByRole('button', { name: es['configure.run'] });
    await expect(ejecutar).toBeEnabled();
    await ejecutar.click();
    await expect(page.getByText(es['topbar.step.results'])).toBeVisible();

    // Y el request no lleva variable de clase: el RCC no la usa.
    const cuerpo = await cuerpoModelo(page);
    expect(cuerpo).not.toHaveProperty('target');
    expect(cuerpo.model_type).toBe('RCC');
  });

  test('el RCC ofrece los dos selectores de bloque', async ({ page }) => {
    await gotoConfigure(page, ['demo.csv', 'demo2.csv']);

    await page.getByRole('radio', { name: 'RCC' }).check();

    // Un selector por bloque de variables: el de X y el de Y.
    await expect(selectorX(page)).toBeVisible();
    await expect(selectorY(page)).toBeVisible();

    // Solo los bloques de variables (nunca el de metadatos).
    const opcionesX = await selectorX(page).locator('option').allTextContents();
    expect(opcionesX).toEqual(['demo.csv', 'demo2.csv']);

    // Los dos tienen que ser distintos: con el mismo bloque no se puede
    // configurar el modelo.
    await selectorX(page).selectOption('demo.csv');
    await selectorY(page).selectOption('demo.csv');
    await expect(bannerAviso(page)).toContainText(es['model.invalidRccBlocks']);

    await selectorY(page).selectOption('demo2.csv');
    await expect(bannerAviso(page)).toHaveCount(0);
  });

  test('el RCC con un solo bloque no se puede configurar', async ({ page }) => {
    await gotoConfigure(page);

    await page.getByRole('radio', { name: 'RCC' }).check();

    // La receta tiene un solo bloque de variables: el RCC necesita dos.
    await expect(
      page.getByText(es['model.rccNeedsTwoBlocks']),
    ).toBeVisible();
    await expect(bannerAviso(page)).toContainText(es['model.invalidRccBlocks']);

    const ejecutar = page.getByRole('button', { name: es['configure.run'] });
    await expect(ejecutar).toBeDisabled();
  });

  /**
   * El flow completo con el dataset del contrato: el RCC viaja con el
   * cuerpo canónico que declara `backend/tests/contract.json`.
   */
  async function flujoNutrimouse(page: Page) {
    await gotoPipeline(page);
    await mockNutrimouseAssets(page);
    await page.getByRole('button', { name: es['topbar.datasetsLabel'] }).click();
    await page
      .getByRole('button', {
        name: msg('datasets.loadLabel', { name: 'nutrimouse' }),
      })
      .click();
    await expect(
      page.getByRole('dialog', { name: es['datasets.title'] }),
    ).not.toBeVisible();

    await page.getByRole('button', { name: es['load.next'] }).click();
    await expect(page.getByText(es['topbar.step.configure'])).toBeVisible();
    await esperarLlamada(
      page,
      (c) => c.method === 'POST' && c.path === '/v1/datasets/',
    );

    // El modelo nuevo.
    await page
      .getByRole('radiogroup', { name: es['model.typeLabel'] })
      .getByRole('radio', { name: 'RCC' })
      .check();

    // La alineación.
    await page
      .getByRole('button', { name: es['configure.alignmentConfirm'] })
      .click();
    await esperarLlamada(
      page,
      (c) =>
        c.method === 'POST' &&
        /\/align\/$/.test(c.path) &&
        (c.body as { confirmed?: boolean } | undefined)?.confirmed === true,
    );

    // Y el modelo.
    const ejecutar = page.getByRole('button', { name: es['configure.run'] });
    await expect(ejecutar).toBeEnabled();
    await ejecutar.click();
    await expect(page.getByText(es['topbar.step.results'])).toBeVisible();
  }

  test('el RCC viaja con el cuerpo canónico del contrato', async ({
    page,
  }) => {
    const contrato = leerContrato();
    await flujoNutrimouse(page);

    const cuerpo = await cuerpoModelo(page);
    const canonico = cuerpoCanonico(contrato, 'runModelRcc');
    const mapa = placeholdersDelBody(canonico, contrato);

    for (const [campo, placeholder] of Object.entries(mapa)) {
      expect(
        cumpleTipoDeclarado(
          cuerpo[campo],
          contrato.placeholders[placeholder].tipo,
        ),
        `el campo '${campo}' no cumple el tipo de '${placeholder}'`,
      ).toBe(true);
    }
    expect(normalizar(cuerpo, mapa)).toEqual(canonico);
  });

  test('el resultado identifica al RCC', async ({ page }) => {
    await flujoNutrimouse(page);

    // El job termina y la pantalla de resultados nombra al modelo.
    await expect
      .poll(async () =>
        (await readApiCalls(page)).filter((c) =>
          /^\/v1\/jobs\/.+\/$/.test(c.path),
        ).length,
      )
      .toBeGreaterThan(0);
    await expect(page.getByText('RCC').first()).toBeVisible();
  });
});
