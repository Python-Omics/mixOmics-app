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
import type { ApiCallRecord } from '../../src/lib/types';
import {
  installApiMock,
  MOCK_JOB_ID,
  type ApiResponseRecord,
  type InstallApiMockOptions,
} from '../../playwright.config';
import es from '../../src/i18n/es.json' with { type: 'json' };

/**
 * Chat con la base de conocimiento desde la pantalla de Resultados (T12).
 *
 * La sección es OPCIONAL: el análisis no la necesita. Estos tests cubren el
 * lado del renderer:
 *
 *   - la sección aparece con el estado vacío (el título y la invitación);
 *   - preguntar muestra la respuesta con el markdown CONVERTIDO (la negrita
 *     es un `<strong>`, el encabezado `###` un heading) y las fuentes en un
 *     detalle desplegable;
 *   - el aviso de borrador (RB-12) está siempre;
 *   - la pregunta viaja al backend con el job del análisis, para que la
 *     respuesta use el resultado como contexto.
 *
 * Todo el copy sale del catálogo: el test no escribe ni una palabra visible.
 * El texto del MODELO (la respuesta y sus fuentes) sale del mock: el test lo
 * lee de ahí en vez de repetirlo, así el fixture y la expectativa no pueden
 * separarse.
 */

/** La pregunta que se escribe: es dato de entrada, no copy de la interfaz. */
const PREGUNTA = '¿Qué variables separan los grupos?';

/** Formatea un mensaje del catálogo (los que interpolan valores). */
function msg(key: string, values?: Record<string, string | number>): string {
  return createIntl({ locale: 'es', messages: es }).formatMessage(
    { id: key },
    values,
  );
}

/** El mock registra también las respuestas que sirvió. */
type MockWindow = {
  __apiCalls?: ApiCallRecord[];
  __apiResponses?: ApiResponseRecord[];
};

/** Lo que el mock sirvió en la respuesta del chat. */
type RespuestaChat = {
  answer: string;
  sources: { source: string; excerpt: string }[];
};

/**
 * Instala el mock del preload y abre la app.
 *
 * El mock se inyecta con `addInitScript`: corre antes de cualquier script
 * de la página, así que `window.pyxAPI` ya existe cuando React monta.
 */
async function abrirApp(
  page: Page,
  opciones: InstallApiMockOptions = {},
): Promise<void> {
  await page.addInitScript(installApiMock, {
    // Un solo estado de polling: el job termina enseguida y el test no
    // espera el ciclo completo del pipeline.
    jobStages: ['queued'],
    ...opciones,
  } satisfies InstallApiMockOptions);
  await page.goto('/');
}

/** Recorre el pipeline hasta la pantalla de Resultados. */
async function gotoResults(page: Page): Promise<void> {
  await page.getByRole('button', { name: es['home.cta'] }).click();
  await expect(page.getByText(es['topbar.step.load'])).toBeVisible();

  await page.locator('#file-input').setInputFiles({
    name: 'demo.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from('s1,s2,s3\n1.0,2.0,3.0\n4.0,5.0,6.0\n'),
  });
  await page.getByRole('button', { name: es['load.next'] }).click();
  await expect(page.getByText(es['topbar.step.configure'])).toBeVisible();

  await page
    .getByRole('button', { name: es['configure.alignmentConfirm'] })
    .click();
  const ejecutar = page.getByRole('button', { name: es['configure.run'] });
  await expect(ejecutar).toBeEnabled();
  await ejecutar.click();
  await expect(page.getByText(es['topbar.step.results'])).toBeVisible();
}

/**
 * La sección del chat.
 *
 * Es la región que lleva el título (el `section` lo nombra con
 * `aria-labelledby`), así que las aserciones quedan dentro de ella.
 */
function seccionChat(page: Page) {
  return page.getByRole('region', { name: es['results.chatTitle'] });
}

/** El campo de la pregunta. */
function campoPregunta(page: Page) {
  return seccionChat(page).getByRole('textbox', {
    name: es['results.chatPlaceholder'],
  });
}

/** El botón que manda la pregunta. */
function botonPreguntar(page: Page) {
  return seccionChat(page).getByRole('button', { name: es['results.chatAsk'] });
}

/** Lee el registro de llamadas al backend que arma el mock. */
async function readApiCalls(page: Page): Promise<ApiCallRecord[]> {
  return page.evaluate(
    () => (window as unknown as MockWindow).__apiCalls ?? [],
  );
}

/**
 * Lee la respuesta del chat que sirvió el mock.
 *
 * El fixture del mock es la fuente: el test deriva de él la negrita y el
 * encabezado que espera ver convertidos, en vez de escribirlos otra vez.
 */
async function leerRespuesta(page: Page): Promise<RespuestaChat> {
  const respuestas = await page.evaluate(
    () => (window as unknown as MockWindow).__apiResponses ?? [],
  );
  const chat = respuestas
    .filter((r) => r.method === 'POST' && r.path === '/v1/rag/chat')
    .pop();
  if (!chat) {
    throw new Error('El mock no sirvió ninguna respuesta del chat.');
  }
  return chat.data as RespuestaChat;
}

/** Espera a que el mock registre la llamada del chat. */
async function esperarLlamadaChat(page: Page): Promise<ApiCallRecord> {
  await expect
    .poll(async () =>
      (await readApiCalls(page)).filter(
        (llamada) =>
          llamada.method === 'POST' && llamada.path === '/v1/rag/chat',
      ).length,
    )
    .toBeGreaterThan(0);

  const llamada = (await readApiCalls(page))
    .filter((peticion) => peticion.path === '/v1/rag/chat')
    .pop();
  if (!llamada) {
    throw new Error('La llamada del chat no está en el registro.');
  }
  return llamada;
}

test.describe('Chat con la base de conocimiento (Resultados)', () => {
  test.beforeEach(async ({ page }) => {
    await abrirApp(page);
  });

  test('la sección aparece con el estado vacío', async ({ page }) => {
    await gotoResults(page);
    const chat = seccionChat(page);

    // La sección existe y lleva su título.
    await expect(chat).toBeVisible();
    await expect(
      chat.getByRole('heading', { name: es['results.chatTitle'] }),
    ).toBeVisible();

    // Y, sin preguntas todavía, invita a hacer una.
    await expect(chat.getByText(es['results.chatEmpty'])).toBeVisible();
  });

  test('preguntar muestra la respuesta convertida y las fuentes', async ({
    page,
  }) => {
    await gotoResults(page);
    const chat = seccionChat(page);

    await campoPregunta(page).fill(PREGUNTA);
    await botonPreguntar(page).click();

    // La pregunta queda a la vista.
    await expect(chat.getByText(PREGUNTA)).toBeVisible();

    // La respuesta del mock: de ella salen la negrita y el encabezado que
    // tienen que verse CONVERTIDOS.
    const respuesta = await leerRespuesta(page);
    const negrita = respuesta.answer.match(/\*\*(.+?)\*\*/)?.[1];
    const encabezado = respuesta.answer.match(/^#{1,6}\s+(.+)$/m)?.[1];
    expect(negrita, 'la respuesta del mock no tiene negrita').toBeTruthy();
    expect(encabezado, 'la respuesta del mock no tiene encabezado').toBeTruthy();

    // El markdown crudo se muestra como markdown: la negrita es un
    // `<strong>` y el encabezado un heading (h3/h4), no el texto de la marca.
    // El rol `strong` no admite nombre accesible (el texto va aparte).
    const marca = chat.getByRole('strong');
    await expect(marca).toHaveCount(1);
    await expect(marca).toHaveText(negrita as string);
    await expect(
      chat.getByRole('heading', { name: encabezado as string }),
    ).toBeVisible();
    await expect(chat.getByText('**')).toHaveCount(0);
    await expect(chat.getByText('###')).toHaveCount(0);

    // Y las fuentes vienen en un detalle desplegable.
    const detalle = chat.getByRole('group');
    const etiquetaFuentes = msg('results.chatSources', {
      count: respuesta.sources.length,
    });
    await expect(detalle).toBeVisible();
    await expect(detalle.getByText(etiquetaFuentes)).toBeVisible();

    await detalle.getByText(etiquetaFuentes).click();
    for (const fuente of respuesta.sources) {
      await expect(detalle.getByText(fuente.source)).toBeVisible();
      await expect(detalle.getByText(fuente.excerpt)).toBeVisible();
    }
  });

  test('el aviso de borrador está', async ({ page }) => {
    await gotoResults(page);

    await expect(
      seccionChat(page).getByText(es['results.chatDraftNotice']),
    ).toBeVisible();
  });

  test('la pregunta viaja con el job del análisis', async ({ page }) => {
    await gotoResults(page);

    await campoPregunta(page).fill(PREGUNTA);
    await botonPreguntar(page).click();

    const llamada = await esperarLlamadaChat(page);
    expect(llamada.body).toMatchObject({
      question: PREGUNTA,
      // El job del análisis es el contexto de la respuesta.
      job_id: MOCK_JOB_ID,
    });
  });
});
