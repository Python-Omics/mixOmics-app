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
 * Paleta de las figuras: paletas predefinidas, defaults del backend y
 * validación de colores.
 *
 * Los hex de los presets son EXACTOS (verificados contra matplotlib 3.11.2)
 * y vienen del contrato de `odd/tasks/plot-color-palette.md`. El frontend
 * los trae fijos en el código: no hacen falta matplotlib ni un endpoint
 * extra.
 *
 * Los defaults son los del backend (`COLORES_BLOQUES` y `COLORES_CLASES` de
 * `backend/app/worker.py`): las dos paletas son la misma, Tab10. Con eso el
 * control muestra exactamente los colores que se usan hoy cuando la receta
 * no tiene paleta (S5.4) y el botón de "restaurar default" (S3.4) devuelve
 * el color que se usaría sin paleta.
 */

/** Identificador de una paleta predefinida. */
export type PalettePresetId =
  | 'tab10'
  | 'set1'
  | 'dark2'
  | 'paired'
  | 'viridis8'
  | 'viridis10'
  | 'tol-muted'
  | 'okabe-ito'
  | 'tol-bright'
  | 'tol-vibrant'
  | 'tol-high-contrast';

/**
 * Cuán separables son estas paletas para un daltónico: medido, pero NO se
 * muestra en la interfaz (decisión del equipo: en los plots sólo se ven los
 * colores y el nombre; el indicador de "apto para daltonismo" vive únicamente
 * en la selección de tema de la app).
 *
 * La tabla completa, con el método (CIEDE2000 vía `coloraide` sobre la
 * simulación dicromática de Machado 2009, severidad 1.0), está en el anexo CVD
 * de `odd/tasks/plot-color-palette.md`. Resumen del peor par bajo la peor de
 * las cuatro visiones, usando los primeros N colores (las paletas se usan por
 * prefijo: 3 bloques toman 3 colores, no 9):
 *
 *   aptas:        Tol high-contrast 21.4 · Tol muted 12.3 (hasta 6)
 *   aceptables:   Tol bright 8.7 · Tol vibrant 8.6
 *   débiles:      Okabe-Ito 6.4 (cae a 11.5 en 4-5)
 *   no aptas:     Tab10 1.4 · Paired 1.3 · Dark2 2.3 · Set1 3.2 · Viridis-10 3.9
 *
 * El orden de la lista no es arbitrario: las aptas van primero.
 */

/**
 * Paleta predefinida.
 *
 * El `name` es la nomenclatura publicada (no se traduce: RNF-U-3, la
 * nomenclatura científica va en inglés), igual que los nombres de los
 * modelos (`PCA`, `DIABLO`).
 */
export type PalettePreset = {
  id: PalettePresetId;
  name: string;
  /** Colores del preset, en orden. */
  colors: string[];
};

/**
 * Paletas predefinidas (S3.1) y las aptas para daltonismo (S10).
 *
 * - `Viridis` es un colormap SECUENCIAL: está muestreado en N posiciones
 *   equiespaciadas (`viridis(np.linspace(0, 1, N))`). Con los hex crudos de
 *   la paleta completa los bloques saldrían casi iguales.
 * - Las cinco primeras (`tol-*`, `okabe-ito`) son paletas publicadas y
 *   rediseñadas para visión humana no estándar: Tol (SRON/EPS/TN/09-002) y
 *   Okabe-Ito (popularizada por Wong, Nature Methods 2011). Vienen en un
 *   orden tal que **los primeros N colores ya son separables**, que es como
 *   se usan: un DIABLO de 3 bloques toma 3, no 9.
 */
export const PALETTE_PRESETS: readonly PalettePreset[] = [
  {
    id: 'tol-muted',
    name: 'Tol muted',
    colors: [
      '#332288',
      '#88CCEE',
      '#44AA99',
      '#117733',
      '#999933',
      '#DDCC77',
      '#CC6677',
      '#882255',
      '#AA4499',
    ],
  },
  {
    id: 'okabe-ito',
    name: 'Okabe-Ito',
    colors: [
      '#E69F00',
      '#56B4E9',
      '#009E73',
      '#F0E442',
      '#0072B2',
      '#D55E00',
      '#CC79A7',
      '#999999',
    ],
  },
  {
    id: 'tol-bright',
    name: 'Tol bright',
    colors: [
      '#4477AA',
      '#EE6677',
      '#228833',
      '#CCBB44',
      '#66CCEE',
      '#AA3377',
      '#BBBBBB',
    ],
  },
  {
    id: 'tol-vibrant',
    name: 'Tol vibrant',
    colors: [
      '#EE7733',
      '#0077BB',
      '#33BBEE',
      '#EE3377',
      '#CC3311',
      '#009988',
      '#BBBBBB',
    ],
  },
  {
    id: 'tol-high-contrast',
    name: 'Tol high-contrast',
    colors: ['#004488', '#DDAA33', '#BB5566'],
  },
  {
    id: 'tab10',
    name: 'Tab10',
    colors: [
      '#1f77b4',
      '#ff7f0e',
      '#2ca02c',
      '#d62728',
      '#9467bd',
      '#8c564b',
      '#e377c2',
      '#7f7f7f',
      '#bcbd22',
      '#17becf',
    ],
  },
  {
    id: 'set1',
    name: 'Set1',
    colors: [
      '#e41a1c',
      '#377eb8',
      '#4daf4a',
      '#984ea3',
      '#ff7f00',
      '#ffff33',
      '#a65628',
      '#f781bf',
      '#999999',
    ],
  },
  {
    id: 'dark2',
    name: 'Dark2',
    colors: [
      '#1b9e77',
      '#d95f02',
      '#7570b3',
      '#e7298a',
      '#66a61e',
      '#e6ab02',
      '#a6761d',
      '#666666',
    ],
  },
  {
    id: 'paired',
    name: 'Paired',
    colors: [
      '#a6cee3',
      '#1f78b4',
      '#b2df8a',
      '#33a02c',
      '#fb9a99',
      '#e31a1c',
      '#fdbf6f',
      '#ff7f00',
      '#cab2d6',
      '#6a3d9a',
      '#ffff99',
      '#b15928',
    ],
  },
  {
    id: 'viridis8',
    name: 'Viridis-8',
    colors: [
      '#440154',
      '#46327e',
      '#365c8d',
      '#277f8e',
      '#1fa187',
      '#4ac16d',
      '#a0da39',
      '#fde725',
    ],
  },
  {
    id: 'viridis10',
    name: 'Viridis-10',
    colors: [
      '#440154',
      '#482878',
      '#3e4989',
      '#31688e',
      '#26828e',
      '#1f9e89',
      '#35b779',
      '#6ece58',
      '#b5de2b',
      '#fde725',
    ],
  },
];

/**
 * Defaults del backend: `COLORES_BLOQUES` y `COLORES_CLASES`.
 *
 * Las dos constantes del worker son la misma paleta (Tab10), usada por
 * orden de bloque y por orden de clase.
 */
export const DEFAULT_PALETTE_COLORS: readonly string[] = [
  '#1f77b4',
  '#ff7f0e',
  '#2ca02c',
  '#d62728',
  '#9467bd',
  '#8c564b',
  '#e377c2',
  '#7f7f7f',
  '#bcbd22',
  '#17becf',
];

/** El color por defecto del índice `index` (el ciclo se repite). */
export function defaultColorAt(index: number): string {
  return DEFAULT_PALETTE_COLORS[index % DEFAULT_PALETTE_COLORS.length];
}

/**
 * Los N primeros colores de un preset, repitiendo el ciclo si el preset
 * tiene menos colores que los que hay que colorear.
 */
export function colorsForPreset(preset: PalettePreset, count: number): string[] {
  return Array.from(
    { length: Math.max(0, count) },
    (_, index) => preset.colors[index % preset.colors.length],
  );
}

/** Hexadecimal de 3, 6 u 8 dígitos (`#RGB`, `#RRGGBB`, `#RRGGBBAA`). */
const HEX_RE = /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$/;

/**
 * Nombres de color de matplotlib (los de CSS4).
 *
 * El backend acepta un color como hexadecimal o como nombre de matplotlib
 * (S1.3); el control del renderer acepta los dos, para no marcar como
 * inválido un color que el backend va a aceptar.
 */
const COLOR_NAMES = new Set(
  (
    'aliceblue antiquewhite aqua aquamarine azure beige bisque black ' +
    'blanchedalmond blue blueviolet brown burlywood cadetblue chartreuse ' +
    'chocolate coral cornflowerblue cornsilk crimson cyan darkblue ' +
    'darkcyan darkgoldenrod darkgray darkgreen darkgrey darkkhaki ' +
    'darkmagenta darkolivegreen darkorange darkorchid darkred darksalmon ' +
    'darkseagreen darkslateblue darkslategray darkslategrey darkturquoise ' +
    'darkviolet deeppink deepskyblue dimgray dimgrey dodgerblue firebrick ' +
    'floralwhite forestgreen fuchsia gainsboro ghostwhite gold goldenrod ' +
    'gray green greenyellow grey honeydew hotpink indianred indigo ivory ' +
    'khaki lavender lavenderblush lawngreen lemonchiffon lightblue ' +
    'lightcoral lightcyan lightgoldenrodyellow lightgray lightgreen ' +
    'lightgrey lightpink lightsalmon lightseagreen lightskyblue ' +
    'lightslategray lightslategrey lightsteelblue lightyellow lime ' +
    'limegreen linen magenta maroon mediumaquamarine mediumblue ' +
    'mediumorchid mediumpurple mediumseagreen mediumslateblue ' +
    'mediumspringgreen mediumturquoise mediumvioletred midnightblue ' +
    'mintcream mistyrose moccasin navajowhite navy oldlace olive ' +
    'olivedrab orange orangered orchid palegoldenrod palegreen ' +
    'paleturquoise palevioletred papayawhip peachpuff peru pink plum ' +
    'powderblue purple rebeccapurple red rosybrown royalblue ' +
    'saddlebrown salmon sandybrown seagreen seashell sienna silver ' +
    'skyblue slateblue slategray slategrey snow springgreen steelblue tan ' +
    'teal thistle tomato transparent turquoise violet wheat white ' +
    'whitesmoke yellow yellowgreen'
  ).split(' '),
);

/** ¿El valor es un hexadecimal válido (`#RGB`, `#RRGGBB`, `#RRGGBBAA`)? */
export function isValidHex(value: string): boolean {
  return HEX_RE.test(value.trim());
}

/** ¿El valor es un nombre de color de matplotlib? */
export function isValidColorName(value: string): boolean {
  return COLOR_NAMES.has(value.trim().toLowerCase());
}

/**
 * ¿El valor es un color que el backend acepta?
 *
 * Un hexadecimal válido o un nombre de color de matplotlib (S1.3).
 */
export function isValidColor(value: string): boolean {
  const trimmed = value.trim();
  return isValidHex(trimmed) || isValidColorName(trimmed);
}

/**
 * Convierte un color a `#rrggbb`, que es lo único que el selector nativo
 * (`<input type="color">`) puede mostrar.
 *
 * - `#RGB` se expande.
 * - `#RRGGBBAA` se muestra sin el canal alfa: el selector nativo no lo
 *   maneja, pero el campo hexadecimal conserva el valor completo.
 * - Un nombre de color no se puede representar: se devuelve el `fallback`
 *   (el default del bloque), que es lo que se ve en la muestra.
 */
export function toHex6(value: string, fallback: string): string {
  const trimmed = value.trim().toLowerCase();
  if (/^#[0-9a-f]{6}$/.test(trimmed)) return trimmed;
  if (/^#[0-9a-f]{3}$/.test(trimmed)) {
    const [r, g, b] = trimmed.slice(1).split('');
    return `#${r}${r}${g}${g}${b}${b}`;
  }
  if (/^#[0-9a-f]{8}$/.test(trimmed)) return trimmed.slice(0, 7);
  return fallback;
}
