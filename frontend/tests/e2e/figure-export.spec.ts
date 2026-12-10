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
  ApiCallRecord,
  ApiResponse,
  Figure,
  FigurePayload,
  FileCallRecord,
} from '../../src/lib/types';
import { installApiMock, MOCK_JOB_ID } from '../../playwright.config';
import es from '../../src/i18n/es.json' with { type: 'json' };
import en from '../../src/i18n/en.json' with { type: 'json' };

/**
 * Exportación de figuras al disco (S1, S2, S3, S4, S5, S6.3).
 *
 * Estos tests corren contra el RENDERER con `window.pyxAPI` mockeado: lo
 * que se verifica acá es el contrato del lado de la UI (el payload del
 * canal, el menú de formatos, el "Exportar todas" y que cancelar no
 * muestre un error).
 *
 * Lo que NO se puede probar acá es que los bytes lleguen al disco: en
 * Playwright no corre el proceso main de Electron. Eso vive en el smoke
 * (la app real), en `frontend/electron/main.cjs`.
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

/** La app arranca en Inicio: el CTA del hero entra al pipeline. */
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

/** Sube un bloque y llega a la pantalla de configuración. */
async function gotoConfigure(page: Page) {
  await gotoPipeline(page);
  await uploadCsv(page, 'demo.csv');
  await page.getByRole('button', { name: es['load.next'] }).click();
  await expect(page.getByText(es['topbar.step.configure'])).toBeVisible();
}

/** Espera a que la receta esté creada. */
async function waitForDataset(page: Page): Promise<ApiCallRecord[]> {
  await expect
    .poll(
      async () =>
        (await readApiCalls(page)).filter((c) => c.path === '/v1/datasets/')
          .length,
    )
    .toBe(1);
  return readApiCalls(page);
}

/** Confirma la alineación y espera el POST de confirmación. */
async function confirmAlignment(page: Page, bloques = ['demo.csv']) {
  await page
    .getByRole('button', { name: es['configure.alignmentConfirm'] })
    .click();
  await expect
    .poll(async () => {
      const aligns = (await readApiCalls(page)).filter((c) =>
        c.path.includes('/align/'),
      );
      return aligns[aligns.length - 1]?.body;
    })
    .toEqual({ blocks: bloques, confirmed: true });
}

/** Encola el modelo y espera a llegar a la pantalla de resultados. */
async function runModel(page: Page) {
  const ejecutar = page.getByRole('button', { name: es['configure.run'] });
  await expect(ejecutar).toBeEnabled();
  await ejecutar.click();
  await expect(page.getByText(es['topbar.step.results'])).toBeVisible();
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

/**
 * Las cuatro figuras del DIABLO, con las dimensiones reales que manda el
 * backend.
 */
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
 * Pone las figuras del DIABLO en el resultado del job.
 *
 * El mock canónico devuelve una sola figura (el sample plot del PCA):
 * para probar la exportación masiva hace falta un resultado con varias.
 *
 * `pendientes` son los nombres cuya figura NUNCA termina de cargar, y
 * `fallos` los que fallan: sirven para comprobar que el control de
 * exportar solo existe para la figura que se ve.
 */
async function mockFiguras(
  page: Page,
  figuras: Figure[],
  opts: { pendientes?: string[]; fallos?: string[] } = {},
) {
  await page.evaluate(
    ({ figurasNuevas, pendientes, fallos }) => {
      const porNombre = new Map(
        figurasNuevas.map((figura) => [figura.name, figura]),
      );
      const api = window.pyxAPI.api as unknown as {
        get: (path: string) => Promise<ApiResponse<unknown>>;
        getFigure: (
          jobId: string,
          name: string,
        ) => Promise<ApiResponse<FigurePayload>>;
      };
      const originalGet = api.get.bind(api);

      api.get = async (path: string) => {
        const res = await originalGet(path);
        const data = res.data as
          | { result?: { figures?: unknown[] } }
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

      api.getFigure = async (jobId: string, name: string) => {
        if (pendientes.includes(name)) {
          // Nunca resuelve: la figura queda cargando.
          return new Promise<never>(() => {});
        }
        if (fallos.includes(name)) {
          return {
            ok: false,
            status: 500,
            error: 'no se pudo bajar la figura',
          };
        }
        const figura = porNombre.get(name);
        const ancho = figura?.width ?? 800;
        const alto = figura?.height ?? 500;
        const lienzo = document.createElement('canvas');
        lienzo.width = ancho;
        lienzo.height = alto;
        const contexto = lienzo.getContext('2d');
        if (contexto) {
          contexto.fillStyle = '#e2e8f0';
          contexto.fillRect(0, 0, ancho, alto);
        }
        const dataBase64 = lienzo.toDataURL('image/png').split(',')[1] ?? '';
        return {
          ok: true,
          status: 200,
          data: { mime: 'image/png', dataBase64 },
        };
      };
    },
    {
      figurasNuevas: figuras,
      pendientes: opts.pendientes ?? [],
      fallos: opts.fallos ?? [],
    },
  );
}

/**
 * Dos figuras: una que carga y otra que no.
 *
 * El par hace que el test sea discriminante: el control de exportar
 * tiene que existir para la que se ve y NO para la otra.
 */
const FIGURAS_MIXTAS: Figure[] = [
  {
    kind: 'pca',
    path: 'scores_demo.png',
    name: 'scores_demo',
    mime: 'image/png',
    width: 1069,
    height: 870,
  },
  {
    kind: 'heatmap',
    path: 'cargando.png',
    name: 'cargando',
    mime: 'image/png',
    width: 1584,
    height: 1065,
  },
];

/** Botón de exportar de la figura del mock canónico (el sample plot). */
function botonExportar(page: Page) {
  return page.getByRole('button', {
    name: msg('results.figureExportLabel', {
      kind: es['results.figureKind.pca'],
    }),
  });
}

test.describe('Exportación de figuras', () => {
  test.beforeEach(async ({ page }) => {
    await page.addInitScript(installApiMock, {
      targetValues: ['wt', 'ppar'],
    });
    await page.goto('/');
  });

  test('el control de exportar está en el pie de foto, fuera de la imagen', async ({
    page,
  }) => {
    await gotoConfigure(page);
    await waitForDataset(page);
    await confirmAlignment(page);
    await runModel(page);

    const boton = botonExportar(page);
    await expect(boton).toBeVisible();

    // El control NO es hijo del botón que abre la vista ampliada: el
    // `<img>` ya está dentro de ese botón y anidar otro sería HTML
    // inválido (S1.3). `closest` incluye el elemento mismo, así que el
    // ancestro se busca desde el padre.
    const dentroDeUnBoton = await boton.evaluate((el) =>
      Boolean(el.parentElement?.closest('button')),
    );
    expect(dentroDeUnBoton).toBe(false);

    // Y el botón de la imagen no tiene otro botón adentro.
    const anidado = await page.getByRole('img').first().evaluate((el) => {
      const contenedor = el.closest('button');
      return Boolean(contenedor && contenedor.querySelector('button'));
    });
    expect(anidado).toBe(false);

    // Vive en el pie de foto de la figura.
    const enElPie = await boton.evaluate((el) =>
      Boolean(el.closest('figcaption')),
    );
    expect(enElPie).toBe(true);
  });

  test('el menú se abre con el teclado y Escape devuelve el foco', async ({
    page,
  }) => {
    await gotoConfigure(page);
    await waitForDataset(page);
    await confirmAlignment(page);
    await runModel(page);

    const boton = botonExportar(page);
    await boton.focus();
    await page.keyboard.press('Enter');

    const menu = page.getByRole('menu');
    await expect(menu).toBeVisible();

    // El foco entra al menú (patrón de menú de la ARIA).
    await expect(
      menu.getByRole('menuitem', { name: es['results.exportFormatPng'] }),
    ).toBeFocused();

    // Escape cierra el menú y devuelve el foco al disparador.
    await page.keyboard.press('Escape');
    await expect(menu).not.toBeVisible();
    await expect(boton).toBeFocused();
  });

  test('exportar una figura manda el job y el nombre, sin rutas', async ({
    page,
  }) => {
    await gotoConfigure(page);
    await waitForDataset(page);
    await confirmAlignment(page);
    await runModel(page);

    await botonExportar(page).click();
    await page
      .getByRole('menuitem', { name: es['results.exportFormatPng'] })
      .click();

    await expect.poll(async () => (await readFileCalls(page)).length).toBe(1);
    const [llamada] = await readFileCalls(page);

    expect(llamada.channel).toBe('file:save');
    // El payload tiene SOLO el job y el nombre: ninguna ruta.
    expect(Object.keys(llamada.payload).sort()).toEqual(['jobId', 'name']);
    expect(llamada.payload.jobId).toBe(MOCK_JOB_ID);
    expect(llamada.payload.name).toBe('scores_demo');

    // Ningún valor parece una ruta.
    for (const valor of Object.values(llamada.payload)) {
      expect(String(valor)).not.toMatch(/[\\/]/);
    }
  });

  test('exportar NO abre el explorador por sí solo; revelar es del usuario', async ({
    page,
  }) => {
    await gotoConfigure(page);
    await waitForDataset(page);
    await confirmAlignment(page);
    await runModel(page);

    await botonExportar(page).click();
    await page
      .getByRole('menuitem', { name: es['results.exportFormatPng'] })
      .click();

    // El aviso de exito aparece con el control de revelar. El nombre
    // accesible es el del aria-label (etiqueta traducida de la figura), no el
    // texto visible: con varios botones "Mostrar en carpeta", un lector de
    // pantalla necesita saber de qué figura es cada uno.
    const revelar = page.getByRole('button', {
      name: msg('results.revealFigureLabel', {
        kind: es['results.figureKind.pca'],
      }),
    });
    await expect(revelar).toBeVisible();

    // Y todavia NO se revelo nada: abrir Finder/Explorer despues de cada
    // escritura roba el foco en mitad de la lectura de resultados (S3.6).
    let llamadas = await readFileCalls(page);
    expect(llamadas.map((c) => c.channel)).toEqual(['file:save']);

    // El usuario pide revelar: el payload vuelve a ser job + figura, sin
    // rutas. La ruta la tiene el proceso main en su registro.
    await revelar.click();
    await expect
      .poll(async () => (await readFileCalls(page)).length)
      .toBe(2);
    llamadas = await readFileCalls(page);
    const segunda = llamadas[1];
    expect(segunda.channel).toBe('file:reveal');
    expect(Object.keys(segunda.payload).sort()).toEqual(['jobId', 'name']);
    expect(segunda.payload.name).toBe('scores_demo');
    for (const valor of Object.values(segunda.payload)) {
      expect(String(valor)).not.toMatch(/[\\/]/);
    }
  });

  test('al exportar todas, revelar apunta a la carpeta, no a un archivo', async ({
    page,
  }) => {
    await gotoConfigure(page);
    await waitForDataset(page);
    await confirmAlignment(page);
    await runModel(page);

    await page
      .getByRole('button', { name: es['results.exportAllLabel'] })
      .click();

    await expect
      .poll(async () => (await readFileCalls(page)).length)
      .toBe(1);

    await page
      .getByRole('button', { name: es['results.revealFolderLabel'] })
      .click();

    await expect
      .poll(async () => (await readFileCalls(page)).length)
      .toBe(2);
    const [, segunda] = await readFileCalls(page);
    expect(segunda.channel).toBe('file:reveal');
    // '*' es la clave del main para "la carpeta de la ultima exportacion
    // masiva": el renderer tampoco aca manda un camino.
    expect(segunda.payload.name).toBe('*');
    expect(Object.keys(segunda.payload).sort()).toEqual(['jobId', 'name']);
  });

  test('el menú deja PNG activo y PDF y SVG deshabilitados', async ({
    page,
  }) => {
    await gotoConfigure(page);
    await waitForDataset(page);
    await confirmAlignment(page);
    await runModel(page);

    await botonExportar(page).click();
    const menu = page.getByRole('menu');
    await expect(menu).toBeVisible();

    const png = menu.getByRole('menuitem', {
      name: es['results.exportFormatPng'],
    });
    await expect(png).toBeEnabled();

    // PDF y SVG están deshabilitados y con la aclaración: "PDF" a secas
    // se confunde con el reporte diferido (S4.3).
    const pdf = menu.getByRole('menuitem', {
      name: es['results.exportFormatPdf'],
    });
    const svg = menu.getByRole('menuitem', {
      name: es['results.exportFormatSvg'],
    });
    await expect(pdf).toBeDisabled();
    await expect(svg).toBeDisabled();
    await expect(menu).toContainText('próximamente');
  });

  test('exportar todas manda la lista de figuras de la corrida', async ({
    page,
  }) => {
    await gotoConfigure(page);
    await waitForDataset(page);
    await confirmAlignment(page);
    await mockFiguras(page, FIGURAS_DIABLO);
    await runModel(page);

    const exportarTodas = page.getByRole('button', {
      name: es['results.exportAllLabel'],
    });
    await expect(exportarTodas).toBeVisible();
    await exportarTodas.click();

    await expect.poll(async () => (await readFileCalls(page)).length).toBe(1);
    const [llamada] = await readFileCalls(page);

    expect(llamada.channel).toBe('file:save-all');
    expect(llamada.payload.jobId).toBe(MOCK_JOB_ID);
    expect(llamada.payload.names).toEqual([
      'biomarkers',
      'heatmap',
      'network',
      'circos',
    ]);
    // Ni el job ni la lista llevan rutas.
    expect(String(llamada.payload.jobId)).not.toMatch(/[\\/]/);
    for (const nombre of (llamada.payload.names as string[])) {
      expect(nombre).not.toMatch(/[\\/]/);
    }
  });

  test('cancelar la exportación no muestra un banner de error', async ({
    page,
  }) => {
    await page.addInitScript(installApiMock, {
      targetValues: ['wt', 'ppar'],
      saveFigureResponse: {
        ok: false,
        canceled: true,
        path: null,
        written: 0,
        renamed: false,
        bytes: 0,
      },
    });
    await page.reload();

    await gotoConfigure(page);
    await waitForDataset(page);
    await confirmAlignment(page);
    await runModel(page);

    await botonExportar(page).click();
    await page
      .getByRole('menuitem', { name: es['results.exportFormatPng'] })
      .click();

    await expect.poll(async () => (await readFileCalls(page)).length).toBe(1);

    // Cancelar NO es un error: no hay banner ni aviso de error (S3.4).
    await expect(page.getByRole('alert')).toHaveCount(0);
    await expect(page.getByRole('status')).toHaveCount(0);
    await expect(page.getByText(es['results.exportError'])).toHaveCount(0);
  });

  test('sin figura cargada no hay control de exportar', async ({ page }) => {
    await gotoConfigure(page);
    await waitForDataset(page);
    await confirmAlignment(page);
    await mockFiguras(page, FIGURAS_MIXTAS, { pendientes: ['cargando'] });
    await runModel(page);

    // La figura que cargó tiene su control de exportar…
    await expect(botonExportar(page)).toBeVisible();

    // …la que nunca cargó, no: no se exporta lo que no se ve (S1.4).
    await expect(page.getByText(es['results.figureLoading'])).toBeVisible();
    await expect(
      page.getByRole('button', {
        name: msg('results.figureExportLabel', {
          kind: es['results.figureKind.heatmap'],
        }),
      }),
    ).toHaveCount(0);
  });

  test('una figura que falla no tiene control de exportar', async ({
    page,
  }) => {
    await gotoConfigure(page);
    await waitForDataset(page);
    await confirmAlignment(page);
    await mockFiguras(page, FIGURAS_MIXTAS, { fallos: ['cargando'] });
    await runModel(page);

    // La figura que cargó tiene su control de exportar…
    await expect(botonExportar(page)).toBeVisible();

    // …la que falló, no (S1.4).
    await expect(page.getByText(es['results.figureError'])).toBeVisible();
    await expect(
      page.getByRole('button', {
        name: msg('results.figureExportLabel', {
          kind: es['results.figureKind.heatmap'],
        }),
      }),
    ).toHaveCount(0);
  });
});
