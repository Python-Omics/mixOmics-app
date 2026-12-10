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
 * Tipos de los mensajes de la aplicación.
 *
 * `es.json` es la fuente de verdad de las claves: si una clave existe ahí,
 * tiene que existir en `en.json` (ver `parity.ts`) y se puede usar en
 * `useTranslate()`.
 */

import es from './es.json';

export type Messages = typeof es;

/**
 * Clave de mensaje válida.
 *
 * El type safety no depende de la tipificación interna de react-intl (que
 * cambia entre versiones mayores): sale del tipo de `es.json`. Un typo como
 * `t('home.cTA')` es un error de TypeScript, y como `npm run build` corre
 * `tsc` antes de Vite, eso es un build roto y no un string undefined en
 * producción.
 */
export type MessageKey = keyof Messages & string;

/**
 * Todas las claves del catálogo, en runtime.
 *
 * Sirve para validar las claves que llegan del backend (`message_key`):
 * solo se resuelve una clave que exista de verdad en el catálogo. Vive
 * acá, y no duplicado en cada componente, para que el conjunto sea el
 * mismo en todos lados.
 */
export const CATALOG_KEYS: ReadonlySet<string> = new Set(Object.keys(es));
