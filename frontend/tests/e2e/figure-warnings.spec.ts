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
import type {
  ApiResponse,
  Figure,
  FigureWarning,
  UploadResponse,
} from '../../src/lib/types';
import {
  installApiMock,
  type InstallApiMockOptions,
} from '../../playwright.config';
import es from '../../src/i18n/es.json' with { type: 'json' };
import en from '../../src/i18n/en.json' with { type: 'json' };

/**
 * Avisos de figuras que no se pudieron generar (S4, S5, S6.3, S6.4).
 *
 * El backend (T1) ya entrega `result.warnings`: una lista de avisos con
 * `code` + `message_key` + `detail`, donde el `detail` nombra la figura
 * que faltó. Estos tests cubren el lado del renderer:
 *
 *   - con `warnings: []` no hay banner;
 *   - con un aviso hay banner, con icono y con la figura nombrada con su
 *     ETIQUETA humana ("Heatmap clusterizado (CIM)"), no con el nombre
 *     interno ("heatmap");
 *   - los dos códigos tienen mensajes DISTINTOS, porque la acción del
 *     usuario es distinta (reintentar vs. liberar disco);
 *   - una clave desconocida cae en un texto genérico sin romper la vista;
 *   - la tarjeta de avisos de INGESTA no traduce avisos de figura (son
 *     dos familias y no se mezclan);
 *   - un resultado de una versión anterior (sin el campo `warnings`) no
 *     rompe la pantalla de Resultados.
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
async function uploadCsv(page: Page, name: string) {
  await page.locator('#file-input').setInputFiles({
    name,
    mimeType: 'text/csv',
    buffer: Buffer.from('s1,s2,s3\n1.0,2.0,3.0\n4.0,5.0,6.0\n'),
  });
}

/** Sube un bloque y llega a la pantalla de configuración. */
async function gotoConfigure(page: Page, c: Catalog = es) {
  await gotoPipeline(page, c);
  await uploadCsv(page, 'demo.csv');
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
      const respuestas = await readApiCalls(page);
      const alineaciones = respuestas.filter((llamada) =>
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
async function readApiCalls(page: Page) {
  return page.evaluate(() => window.__apiCalls ?? []);
}

/**
 * Deja el resultado del job con las figuras que se le pidan.
 *
 * El mock canónico devuelve una sola figura (el sample plot del PCA): para
 * el caso del incidente (una figura que falta entre varias) hace falta un
 * resultado con las cuatro figuras del DIABLO.
 */
async function mockFigurasResultado(page: Page, figuras: Figure[]) {
  await page.evaluate((figurasNuevas) => {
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
            result: { ...data.result, figures: figurasNuevas },
          },
        };
      }
      return res;
    };
  }, figuras);
}

/**
 * Borra el campo `warnings` del resultado.
 *
 * Simula un paquete de una versión anterior: el `ModelResult` no trae el
 * campo y el renderer tiene que tratarlo como una lista vacía.
 */
async function sinWarnings(page: Page) {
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
        const resultado = { ...data.result };
        delete resultado.warnings;
        return { ...res, data: { ...data, result: resultado } };
      }
      return res;
    };
  });
}

/** El aviso real del incidente: no alcanzó el disco al dibujar el heatmap. */
const AVISO_SIN_ESPACIO: FigureWarning = {
  code: 'W_FIGURE_NO_SPACE',
  message_key: 'result.warnings.figureNoSpace',
  detail: { figure: 'heatmap' },
};

/** Un fallo genérico al dibujar. */
const AVISO_FALLO_GENERICO: FigureWarning = {
  code: 'W_FIGURE_RENDER_FAILED',
  message_key: 'result.warnings.figureRenderFailed',
  detail: { figure: 'heatmap' },
};

/** Una clave que el renderer todavía no conoce (backend más nuevo). */
const AVISO_CLAVE_DESCONOCIDA: FigureWarning = {
  code: 'W_FIGURE_RENDER_FAILED',
  message_key: 'result.warnings.unaClaveDelFuturo',
  detail: { figure: 'heatmap' },
};

/** Las cuatro figuras del DIABLO, con las dimensiones reales del backend. */
const FIGURAS_DIABLO: Figure[] = [
  {
    kind: 'biomarkers',
    path: 'biomarkers.png',
    name: 'biomarkers',
    mime: 'image/png',
    width: 1570,
    height: 697,
  },
  {
    kind: 'heatmap',
    path: 'heatmap.png',
    name: 'heatmap',
    mime: 'image/png',
    width: 1584,
    height: 1065,
  },
  {
    kind: 'network',
    path: 'network.png',
    name: 'network',
    mime: 'image/png',
    width: 1185,
    height: 818,
  },
  {
    kind: 'circos',
    path: 'circos.png',
    name: 'circos',
    mime: 'image/png',
    width: 954,
    height: 1007,
  },
];

/**
 * Una subida con un aviso de la familia de FIGURAS en el canal de ingesta.
 *
 * Es el caso que separa las dos familias: la tarjeta de avisos de carga no
 * puede traducir una clave de resultado.
 */
const FIGURE_WARNING_EN_INGESTA: ApiResponse<UploadResponse> = {
  ok: true,
  status: 201,
  data: {
    block: {
      name: 'demo',
      filename: 'demo.csv',
      n_samples: 2,
      n_variables: 1,
      n_numeric_variables: 1,
      columns: ['feature_1'],
      sample_id_column: 'sample_id',
    },
    warnings: [
      {
        code: 'W_FIGURE_NO_SPACE',
        message_key: 'result.warnings.figureNoSpace',
        detail: { figure: 'heatmap' },
      },
    ],
    preview: { columns: ['sample_id'], rows: [['S1']] },
  },
};

test.describe('Avisos de figuras que no se pudieron generar', () => {
  test('sin avisos no hay banner', async ({ page }) => {
    await abrirApp(page);
    await gotoConfigure(page);
    await confirmAlignment(page);
    await runModel(page);

    // El job sano trae `warnings: []` y la pantalla no avisa nada.
    await expect(page.getByRole('status')).toHaveCount(0);
    // Y las figuras están: el banner no reemplaza al contenido.
    await expect(
      page.getByText(es['results.figureKind.pca'], { exact: true }),
    ).toBeVisible();
  });

  test('un aviso de disco se muestra con la etiqueta de la figura', async ({
    page,
  }) => {
    await abrirApp(page, { jobWarnings: [AVISO_SIN_ESPACIO] });
    await gotoConfigure(page);
    await confirmAlignment(page);
    await runModel(page);

    const banner = page.getByRole('status');
    await expect(banner).toBeVisible();

    // El aviso lleva icono (la severidad no depende solo del color).
    await expect(banner.locator('svg')).toHaveCount(1);
    await expect(banner.locator('svg')).toHaveAttribute(
      'aria-hidden',
      'true',
    );

    // La figura se nombra con su ETIQUETA humana, no con el nombre interno.
    const etiqueta = es['results.figureKind.heatmap'];
    await expect(banner).toContainText(etiqueta);
    await expect(banner).not.toContainText('heatmap');

    // Y el mensaje es el de disco: dice qué hacer (liberar lugar).
    await expect(
      banner.getByText(
        msg('result.warnings.figureNoSpace', {
          count: 1,
          figures: etiqueta,
        }),
      ),
    ).toBeVisible();
  });

  test('un fallo genérico tiene un mensaje distinto del de disco', async ({
    page,
  }) => {
    await abrirApp(page, { jobWarnings: [AVISO_FALLO_GENERICO] });
    await gotoConfigure(page);
    await confirmAlignment(page);
    await runModel(page);

    const banner = page.getByRole('status');
    await expect(banner).toBeVisible();

    const etiqueta = es['results.figureKind.heatmap'];
    await expect(
      banner.getByText(
        msg('result.warnings.figureRenderFailed', {
          count: 1,
          figures: etiqueta,
        }),
      ),
    ).toBeVisible();

    // Los dos mensajes se distinguen: el de disco habla de espacio en disco.
    await expect(
      banner.getByText(
        msg('result.warnings.figureNoSpace', {
          count: 1,
          figures: etiqueta,
        }),
      ),
    ).toHaveCount(0);
  });

  test('dos figuras del mismo aviso van en una línea con los dos nombres', async ({
    page,
  }) => {
    await abrirApp(page, {
      jobWarnings: [
        { ...AVISO_SIN_ESPACIO, detail: { figure: 'heatmap' } },
        { ...AVISO_SIN_ESPACIO, detail: { figure: 'network' } },
      ],
    });
    await gotoConfigure(page);
    await confirmAlignment(page);
    await runModel(page);

    const banner = page.getByRole('status');
    await expect(banner).toBeVisible();

    // Una línea por código: los dos avisos del mismo código se juntan.
    await expect(banner.locator('li')).toHaveCount(1);

    const heatmap = es['results.figureKind.heatmap'];
    const network = es['results.figureKind.network'];
    await expect(banner).toContainText(heatmap);
    await expect(banner).toContainText(network);
    // Y el mensaje va en plural.
    await expect(
      banner.getByText(
        msg('result.warnings.figureNoSpace', {
          count: 2,
          figures: `${heatmap}, ${network}`,
        }),
      ),
    ).toBeVisible();
  });

  test('los dos códigos en el mismo job dan dos líneas', async ({ page }) => {
    await abrirApp(page, {
      jobWarnings: [AVISO_SIN_ESPACIO, AVISO_FALLO_GENERICO],
    });
    await gotoConfigure(page);
    await confirmAlignment(page);
    await runModel(page);

    const banner = page.getByRole('status');
    await expect(banner).toBeVisible();
    await expect(banner.locator('li')).toHaveCount(2);
  });

  test('una clave desconocida muestra un texto genérico sin romper la vista', async ({
    page,
  }) => {
    await abrirApp(page, { jobWarnings: [AVISO_CLAVE_DESCONOCIDA] });
    await gotoConfigure(page);
    await confirmAlignment(page);
    await mockFigurasResultado(page, FIGURAS_DIABLO);
    await runModel(page);

    const banner = page.getByRole('status');
    await expect(banner).toBeVisible();

    // Texto genérico: nunca la clave cruda.
    await expect(banner).toContainText(
      msg('results.warningGeneric', {
        figures: es['results.figureKind.heatmap'],
      }),
    );
    await expect(
      page.getByText('result.warnings.unaClaveDelFuturo'),
    ).toHaveCount(0);

    // Y las demás figuras siguen en pantalla: el aviso no rompe la vista.
    await expect(
      page.getByText(es['results.figureKind.biomarkers'], { exact: true }),
    ).toBeVisible();
    await expect(
      page.getByText(es['results.figureKind.circos'], { exact: true }),
    ).toBeVisible();
  });

  test('una figura que no está en el mapa de etiquetas muestra el nombre crudo', async ({
    page,
  }) => {
    await abrirApp(page, {
      jobWarnings: [
        {
          code: 'W_FIGURE_RENDER_FAILED',
          message_key: 'result.warnings.figureRenderFailed',
          // El sample plot del PCA se llama `scores_<bloque>`: no es un
          // `kind`, así que no hay etiqueta para él.
          detail: { figure: 'scores_demo' },
        },
      ],
    });
    await gotoConfigure(page);
    await confirmAlignment(page);
    await runModel(page);

    const banner = page.getByRole('status');
    await expect(banner).toBeVisible();
    // El nombre crudo, sin crashear: mejor un nombre técnico que nada.
    await expect(banner).toContainText('scores_demo');
  });

  test('el banner se muestra también en inglés', async ({ page }) => {
    await abrirApp(page, { jobWarnings: [AVISO_SIN_ESPACIO] }, 'en');
    await gotoConfigure(page, en);
    await confirmAlignment(page, en);
    await runModel(page, en);

    const banner = page.getByRole('status');
    await expect(banner).toBeVisible();
    await expect(
      banner.getByText(
        msg(
          'result.warnings.figureNoSpace',
          { count: 1, figures: en['results.figureKind.heatmap'] },
          'en',
        ),
      ),
    ).toBeVisible();
  });
});

test.describe('Separación de familias de avisos', () => {
  test('la tarjeta de ingesta no traduce una clave de aviso de figura', async ({
    page,
  }) => {
    await abrirApp(page, { uploadResponse: FIGURE_WARNING_EN_INGESTA });
    await gotoPipeline(page);
    await uploadCsv(page, 'demo.csv');

    // La tarjeta de avisos de carga no conoce la familia `result.warnings.*`:
    // cae en el texto genérico de ingesta.
    await expect(page.getByText(msg('ingest.warningGeneric'))).toBeVisible();
    await expect(
      page.getByText('result.warnings.figureNoSpace'),
    ).toHaveCount(0);
    await expect(
      page.getByText(
        msg('result.warnings.figureNoSpace', {
          count: 1,
          figures: es['results.figureKind.heatmap'],
        }),
      ),
    ).toHaveCount(0);
  });

  test('los avisos de figura no aparecen en la tarjeta de ingesta', async ({
    page,
  }) => {
    await abrirApp(page, { jobWarnings: [AVISO_SIN_ESPACIO] });
    await gotoConfigure(page);
    await confirmAlignment(page);
    await runModel(page);

    // La pantalla de Resultados no muestra la tarjeta de avisos de carga:
    // el aviso del análisis vive en su propio banner.
    await expect(page.getByText(es['ingest.warningsTitle'])).toHaveCount(0);
    await expect(page.getByText(msg('ingest.warningGeneric'))).toHaveCount(0);
    await expect(page.getByRole('status')).toHaveCount(1);
  });
});

test.describe('Resultados sin el campo `warnings`', () => {
  test('un resultado de una versión anterior no rompe la pantalla', async ({
    page,
  }) => {
    await abrirApp(page);
    await gotoConfigure(page);
    await confirmAlignment(page);
    await sinWarnings(page);
    await runModel(page);

    // Sin el campo no hay banner...
    await expect(page.getByRole('status')).toHaveCount(0);
    // ...y las figuras están igual.
    await expect(
      page.getByText(es['results.figureKind.pca'], { exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole('heading', { name: es['results.figuresTitle'] }),
    ).toBeVisible();
  });
});
