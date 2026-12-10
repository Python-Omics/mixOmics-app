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
 * Resolución de las claves de i18n de los avisos del backend.
 *
 * El backend NO traduce: manda `code` + `message_key` y el renderer
 * resuelve la clave contra el catálogo. Un backend más nuevo puede mandar
 * una clave que este renderer todavía no conoce, así que la resolución
 * tiene que poder FALLAR sin romper la vista (S4.4).
 *
 * Hay tres familias de avisos y cada una tiene su whitelist:
 *
 *   - `ingest.warnings.*`: los avisos de la carga de archivos (los muestra
 *     la tarjeta de `FileDetails`);
 *   - `result.warnings.*`: los avisos del análisis (las figuras que no se
 *     pudieron generar; los muestra la pantalla de Resultados);
 *   - `job.warnings.*`: los avisos del JOB (los del reporte: una figura que
 *     el análisis declaró y que ya no está en disco).
 *
 * Las whitelists están SEPARADAS a propósito: si compartieran claves, la
 * tarjeta de avisos de la carga aceptaría avisos del análisis (y el
 * análisis aceptaría avisos de la carga).
 */

import { CATALOG_KEYS, type MessageKey } from '../i18n/messages';

/**
 * Claves de aviso del JOB que la UI conoce.
 *
 * La familia es propia: el aviso vive en el job (el del reporte), no en el
 * resultado del análisis, así que su clave es `job.warnings.*` y no
 * `result.warnings.*`. Hoy la única es `W_REPORT_FIGURE_MISSING`: la
 * figura que el análisis declaró y que ya no está en disco.
 */
export const SUPPORTED_JOB_WARNING_KEYS: ReadonlySet<string> = new Set([
  'job.warnings.reportFigureMissing',
  'job.warnings.reportNarrativeUnavailable',
  'job.warnings.reportNarrativeTruncated',
]);

/**
 * Los motivos por los que puede fallar la narrativa del LLM.
 *
 * El backend manda un código corto (`motivo`); el renderer lo traduce. La
 * diferencia importa: "el modelo no existe" se arregla cambiando la
 * configuración y "no responde" se arregla levantando Ollama.
 */
export const MOTIVOS_NARRATIVA: Readonly<Record<string, string>> = {
  modelo_inexistente: 'job.warnings.narrativeReasonModelMissing',
  clave_invalida: 'job.warnings.narrativeReasonBadKey',
  proveedor_inalcanzable: 'job.warnings.narrativeReasonUnreachable',
  tiempo_agotado: 'job.warnings.narrativeReasonTimeout',
  error_desconocido: 'job.warnings.narrativeReasonUnknown',
};

/**
 * Resuelve la `message_key` de un aviso contra el catálogo.
 *
 * Devuelve `null` si la clave no existe en el catálogo o si el renderer
 * todavía no conoce ese tipo de aviso; en ambos casos la UI muestra un
 * texto genérico en vez de la clave cruda.
 *
 * @param messageKey Clave que mandó el backend.
 * @param soportadas Whitelist de la familia del aviso (ingesta o resultado).
 */
export function resolveWarningMessageKey(
  messageKey: string,
  soportadas: ReadonlySet<string>,
): MessageKey | null {
  if (!CATALOG_KEYS.has(messageKey) || !soportadas.has(messageKey)) {
    return null;
  }
  return messageKey as MessageKey;
}
