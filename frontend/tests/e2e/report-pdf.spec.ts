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

import { test, expect, type Page } from '@playwright/test';
import { createIntl } from 'react-intl';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import type {
  ApiCallRecord,
  ApiResponse,
  FigureWarning,
  FileCallRecord,
} from '../../src/lib/types';
import {
  installApiMock,
  MOCK_JOB_ID,
  MOCK_REPORT_JOB_ID,
  type InstallApiMockOptions,
} from '../../playwright.config';
import es from '../../src/i18n/es.json' with { type: 'json' };
import en from '../../src/i18n/en.json' with { type: 'json' };

/**
 * Reporte PDF desde la pantalla de Resultados (S16, S17).
 *
 * El backend ya encola el reporte como un job (`POST /v1/reporte/` → 202)
 * y sirve el PDF por `/v1/artefactos/{job}/reporte.pdf`. Estos tests
 * cubren el lado del renderer:
 *
 *   - el botón existe solo con un análisis terminado;
 *   - el clic encola el reporte con el cuerpo canónico del contrato;
 *   - el progreso del job de reporte sale en la misma barra, con las
 *     etapas del análisis (`load`, `figures`);
 *   - al terminar se ofrece "Guardar como…", que es el canal `file:save`
 *     con `kind: 'reporte'`;
 *   - el renderer NUNCA manda rutas por IPC;
 *   - la casilla "con interpretación" enciende la narrativa del LLM;
 *   - el aviso del job (`job.warnings`) sale en el MISMO banner que el
 *     aviso del análisis (`result.warnings`), con su mensaje propio.
 */

/** Formatea un mensaje del catálogo (para los labels con interpolación). */
function msg(
  key: string,
  values?: Record<string, string | number>,
  locale: 'es' | 'en' = 'es',
): string {
  const intl = createIntl({
    locale,
    messages: locale === 'en' ? en : es,
  });
  return intl.formatMessage({ id: key }, values);
}

/**
 * Instala el mock del preload y abre la app.
 *
 * El mock se inyecta con `addInitScript`: corre antes de cualquier script
 * de la página, así que `window.pyxAPI` ya existe cuando React monta.
 */
async function abrirApp(
  page: Page,
  opciones: InstallApiMockOptions = {},
  locale: 'es' | 'en' = 'es',
): Promise<void> {
  // La preferencia de idioma va PRIMERO: el catálogo activo decide los
  // nombres de los botones que usa el flujo.
  await page.addInitScript((valor) => {
    try {
      window.localStorage.setItem('pythomics.locale', valor);
    } catch {
      // localStorage bloqueado (modo privado): el test falla después.
    }
  }, locale);
  await page.addInitScript(installApiMock, {
    targetValues: ['wt', 'ppar'],
    // Un solo estado de polling: el job termina enseguida y los tests
    // no esperan los 700 ms del ciclo completo.
    jobStages: ['queued'],
    ...opciones,
  } satisfies InstallApiMockOptions);
  await page.goto('/');
}

/** Catálogo con el que se lee el texto de la pantalla. */
type Catalog = Record<string, string>;

/** La app arranca en Inicio: el CTA del hero entra al pipeline. */
async function gotoPipeline(page: Page, c: Catalog = es) {
  await page.getByRole('button', { name: c['home.cta'] }).click();
  await expect(page.getByText(c['topbar.step.load'])).toBeVisible();
}

/** Sube un CSV de prueba por el dropzone. */
async function uploadCsv(page: Page) {
  await page.locator('#file-input').setInputFiles({
    name: 'demo.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from('s1,s2,s3\n1.0,2.0,3.0\n4.0,5.0,6.0\n'),
  });
}

/** Sube un bloque y llega a la pantalla de configuración. */
async function gotoConfigure(page: Page, c: Catalog = es) {
  await gotoPipeline(page, c);
  await uploadCsv(page);
  await page.getByRole('button', { name: c['load.next'] }).click();
  await expect(page.getByText(c['topbar.step.configure'])).toBeVisible();
}

/** Confirma la alineación de los bloques. */
async function confirmAlignment(page: Page, c: Catalog = es) {
  await page
    .getByRole('button', { name: c['configure.alignmentConfirm'] })
    .click();
  await expect
    .poll(async () => {
      const llamadas = await readApiCalls(page);
      const alineaciones = llamadas.filter((llamada) =>
        llamada.path.includes('/align/'),
      );
      return alineaciones[alineaciones.length - 1]?.body;
    })
    .toEqual({ blocks: ['demo.csv'], confirmed: true });
}

/** Encola el modelo y espera a llegar a la pantalla de resultados. */
async function runModel(page: Page, c: Catalog = es) {
  const ejecutar = page.getByRole('button', { name: c['configure.run'] });
  await expect(ejecutar).toBeEnabled();
  await ejecutar.click();
  await expect(page.getByText(c['topbar.step.results'])).toBeVisible();
}

/** Lee el registro de llamadas al backend que arma el mock. */
async function readApiCalls(page: Page): Promise<ApiCallRecord[]> {
  return page.evaluate(() => window.__apiCalls ?? []);
}

/**
 * Lee el registro de llamadas a los canales de exportación.
 *
 * El payload es el CRUDO que recibió el canal: por eso el test puede
 * afirmar que no lleva ninguna ruta.
 */
async function readFileCalls(page: Page): Promise<FileCallRecord[]> {
  return page.evaluate(() => window.__fileCalls ?? []);
}

/** Ruta del contrato compartido con el backend real. */
function rutaContrato(): string {
  const aqui = path.dirname(fileURLToPath(import.meta.url));
  return path.resolve(aqui, '..', '..', '..', 'backend', 'tests', 'contract.json');
}

/** El cuerpo canónico de una petición del contrato compartido. */
function cuerpoCanonico(nombre: string): Record<string, unknown> {
  const contrato = JSON.parse(readFileSync(rutaContrato(), 'utf8')) as {
    requests: { name: string; body: Record<string, unknown> }[];
  };
  const encontrada = contrato.requests.find((peticion) => peticion.name === nombre);
  if (!encontrada) {
    throw new Error(`El contrato no define la petición '${nombre}'.`);
  }
  return encontrada.body;
}

/** El aviso del análisis: no alcanzó el disco al dibujar el heatmap. */
const AVISO_SIN_ESPACIO: FigureWarning = {
  code: 'W_FIGURE_NO_SPACE',
  message_key: 'result.warnings.figureNoSpace',
  detail: { figure: 'heatmap' },
};

/**
 * El aviso del JOB del reporte: el análisis declaró la figura y ya no
 * está en disco (`W_REPORT_FIGURE_MISSING`).
 *
 * Es una familia propia (`job.warnings.*`): el renderer la resuelve con
 * su propia whitelist.
 */
const AVISO_FIGURA_FALTANTE = {
  code: 'W_REPORT_FIGURE_MISSING',
  message_key: 'job.warnings.reportFigureMissing',
  detail: { figure: 'heatmap' },
};

/** Botón de generar el reporte. */
function botonReporte(page: Page) {
  return page.getByRole('button', { name: es['results.reportButton'] });
}

/**
 * Deja el resultado del job SIN figuras.
 *
 * Es el caso en que todas las figuras fallaron al dibujarse: no hay
 * "Exportar todas" en la cabecera, pero el reporte se puede generar igual.
 */
async function sinFiguras(page: Page) {
  await page.evaluate(() => {
    const api = window.pyxAPI.api as unknown as {
      get: (path: string) => Promise<ApiResponse<unknown>>;
    };
    const originalGet = api.get.bind(api);

    api.get = async (path: string) => {
      const res = await originalGet(path);
      const data = res.data as
        | { result?: Record<string, unknown> }
        | undefined;
      if (res.ok && data?.result) {
        return {
          ...res,
          data: {
            ...data,
            result: { ...data.result, figures: [] },
          },
        };
      }
      return res;
    };
  });
}

test.describe('Reporte PDF desde Resultados', () => {
  test('el botón existe solo con un análisis terminado', async ({ page }) => {
    await abrirApp(page, {
      // El análisis tarda: mientras corre, no hay resultados que reportear.
      jobStages: [
        'queued',
        'load',
        'align',
        'preprocess',
        'fit',
        'transform',
        'figures',
      ],
    });
    await gotoConfigure(page);
    await confirmAlignment(page);
    await runModel(page);

    // Mientras el análisis corre, el control del reporte no existe.
    await expect(botonReporte(page)).toHaveCount(0);

    // Y cuando el análisis termina, aparece y está habilitado.
    await expect(botonReporte(page)).toBeVisible();
    await expect(botonReporte(page)).toBeEnabled();
  });

  test('el botón existe aunque el análisis no haya producido figuras', async ({
    page,
  }) => {
    await abrirApp(page);
    await gotoConfigure(page);
    await confirmAlignment(page);
    await sinFiguras(page);
    await runModel(page);

    // Sin figuras no hay "Exportar todas" en la cabecera...
    await expect(
      page.getByRole('button', { name: es['results.exportAllLabel'] }),
    ).toHaveCount(0);

    // ...pero el control del reporte existe igual.
    await expect(botonReporte(page)).toBeVisible();
    await expect(botonReporte(page)).toBeEnabled();
  });

  test('el clic encola el reporte con el cuerpo canónico del contrato', async ({
    page,
  }) => {
    await abrirApp(page);
    await gotoConfigure(page);
    await confirmAlignment(page);
    await runModel(page);

    await botonReporte(page).click();

    await expect
      .poll(
        async () =>
          (await readApiCalls(page)).filter(
            (llamada) => llamada.path === '/v1/reporte/',
          ).length,
      )
      .toBeGreaterThan(0);

    const [llamada] = (await readApiCalls(page)).filter(
      (peticion) => peticion.path === '/v1/reporte/',
    );
    expect(llamada.method).toBe('POST');

    // El cuerpo es el canónico del contrato, con el job del análisis y la
    // narrativa apagada por defecto.
    const canonico = cuerpoCanonico('runReport');
    expect(llamada.body).toEqual({
      ...canonico,
      job_id: MOCK_JOB_ID,
    });
    expect(
      (llamada.body as { include_llm_narrative?: boolean })
        .include_llm_narrative,
    ).toBe(false);
  });

  test('el idioma de la app viaja como el idioma del reporte', async ({
    page,
  }) => {
    await abrirApp(page, {}, 'en');
    await gotoConfigure(page, en);
    await confirmAlignment(page, en);
    await runModel(page, en);

    await page.getByRole('button', { name: en['results.reportButton'] }).click();

    await expect
      .poll(
        async () =>
          (await readApiCalls(page)).filter(
            (llamada) => llamada.path === '/v1/reporte/',
          ).length,
      )
      .toBeGreaterThan(0);

    const [llamada] = (await readApiCalls(page)).filter(
      (peticion) => peticion.path === '/v1/reporte/',
    );
    expect((llamada.body as { language?: string }).language).toBe('en');
  });

  test('el progreso del reporte sale en la barra, con las etapas del análisis', async ({
    page,
  }) => {
    await abrirApp(page);
    await gotoConfigure(page);
    await confirmAlignment(page);
    await runModel(page);

    await botonReporte(page).click();

    // La barra del reporte: la misma que la del análisis, con la etapa
    // del job (el backend reusa `load` y `figures`).
    const barra = page.getByRole('progressbar', {
      name: es['results.reportProgressLabel'],
    });
    await expect(barra).toBeVisible();
    await expect(page.getByText(msg('job.stage.load'))).toBeVisible();

    // Y lo que se consulta es el job del REPORTE, no el del análisis.
    const llamadas = await readApiCalls(page);
    expect(
      llamadas.some(
        (llamada) => llamada.path === `/v1/jobs/${MOCK_REPORT_JOB_ID}/`,
      ),
    ).toBe(true);
  });

  test('al terminar se ofrece "Guardar como…" y se llama a file:save con kind reporte', async ({
    page,
  }) => {
    await abrirApp(page);
    await gotoConfigure(page);
    await confirmAlignment(page);
    await runModel(page);

    await botonReporte(page).click();

    const guardar = page.getByRole('button', { name: es['results.reportSaveAs'] });
    await expect(guardar).toBeVisible();
    await guardar.click();

    await expect.poll(async () => (await readFileCalls(page)).length).toBe(1);
    const [llamada] = await readFileCalls(page);

    expect(llamada.channel).toBe('file:save');
    expect(llamada.payload).toEqual({
      jobId: MOCK_JOB_ID,
      name: 'reporte',
      kind: 'reporte',
    });

    // Ningún valor parece una ruta: el destino lo elige el usuario en el
    // diálogo nativo del proceso main.
    for (const valor of Object.values(llamada.payload)) {
      expect(String(valor)).not.toMatch(/[\\/]/);
    }
  });

  test('el PDF se pide por la ruta de artefactos, sin rutas del renderer', async ({
    page,
  }) => {
    await abrirApp(page);
    await gotoConfigure(page);
    await confirmAlignment(page);
    await runModel(page);

    await botonReporte(page).click();
    await page
      .getByRole('button', { name: es['results.reportSaveAs'] })
      .click();

    await expect.poll(async () => (await readFileCalls(page)).length).toBe(1);

    // El proceso main baja el PDF de la ruta de artefactos: el renderer
    // solo aporta el job y el nombre.
    const llamadas = await readApiCalls(page);
    const artefacto = llamadas.find((llamada) =>
      llamada.path.startsWith('/v1/artefactos/'),
    );
    expect(artefacto?.method).toBe('GET');
    expect(artefacto?.path).toBe(`/v1/artefactos/${MOCK_JOB_ID}/reporte.pdf`);

    // Y ninguna llamada del renderer lleva una ruta del disco.
    for (const llamada of llamadas) {
      expect(String(llamada.path)).not.toMatch(/^\/(home|usr|tmp)\//);
    }
  });

  test('la casilla "con_interpretación" enciende la narrativa del LLM', async ({
    page,
  }) => {
    await abrirApp(page);
    await gotoConfigure(page);
    await confirmAlignment(page);
    await runModel(page);

    // Apagada por defecto.
    const casilla = page.getByRole('checkbox', {
      name: es['results.reportNarrative'],
    });
    await expect(casilla).not.toBeChecked();

    await casilla.check();
    await botonReporte(page).click();

    await expect
      .poll(
        async () =>
          (await readApiCalls(page)).filter(
            (llamada) => llamada.path === '/v1/reporte/',
          ).length,
      )
      .toBeGreaterThan(0);

    const [llamada] = (await readApiCalls(page)).filter(
      (peticion) => peticion.path === '/v1/reporte/',
    );
    expect(
      (llamada.body as { include_llm_narrative?: boolean })
        .include_llm_narrative,
    ).toBe(true);
  });

  test('el aviso del job sale con su mensaje, junto al aviso del análisis', async ({
    page,
  }) => {
    await abrirApp(page, {
      jobWarnings: [AVISO_SIN_ESPACIO],
      reportWarnings: [AVISO_FIGURA_FALTANTE],
    });
    await gotoConfigure(page);
    await confirmAlignment(page);
    await runModel(page);

    await botonReporte(page).click();

    // El banner es UNO: el aviso del análisis y el del job conviven.
    const banner = page.getByRole('status');
    await expect(banner).toBeVisible();
    await expect(banner.locator('li')).toHaveCount(2);

    const etiqueta = es['results.figureKind.heatmap'];
    await expect(
      banner.getByText(
        msg('job.warnings.reportFigureMissing', {
          count: 1,
          figures: etiqueta,
        }),
      ),
    ).toBeVisible();

    // El aviso del análisis conserva su mensaje.
    await expect(
      banner.getByText(
        msg('result.warnings.figureNoSpace', {
          count: 1,
          figures: etiqueta,
        }),
      ),
    ).toBeVisible();

    // Y ninguna clave cruda se muestra.
    await expect(page.getByText('job.warnings.reportFigureMissing')).toHaveCount(0);
  });

  test('exportar una figura sin kind sigue mandando solo el job y el nombre', async ({
    page,
  }) => {
    await abrirApp(page);
    await gotoConfigure(page);
    await confirmAlignment(page);
    await runModel(page);

    // El control de exportar de la figura (el sample plot del PCA).
    await page
      .getByRole('button', {
        name: msg('results.figureExportLabel', {
          kind: es['results.figureKind.pca'],
        }),
      })
      .click();
    await page
      .getByRole('menuitem', { name: es['results.exportFormatPng'] })
      .click();

    await expect.poll(async () => (await readFileCalls(page)).length).toBe(1);
    const [llamada] = await readFileCalls(page);

    // El payload es el de siempre: sin `kind`, porque `figura` es el
    // default y el comportamiento no cambia.
    expect(Object.keys(llamada.payload).sort()).toEqual(['jobId', 'name']);
    expect(llamada.payload.jobId).toBe(MOCK_JOB_ID);
    expect(llamada.payload.name).toBe('scores_demo');
  });
});
