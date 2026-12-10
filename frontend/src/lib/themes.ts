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
 * Paletas de color disponibles.
 *
 * Cada tema expone 10 shades (50→900). Los 5 colores base de la paleta
 * médica se mapean directo a 50/100/200/400/700; los intermedios (300, 500,
 * 600, 800, 900) se derivan por interpolación para completar la escala de
 * Tailwind sin introducir colores fuera de la paleta.
 *
 * El shade 500 usa factor de oscurecimiento 0.72 sobre el 400. Esto NO es
 * arbitrario: garantiza que `text-white` sobre `bg-pharma-500` (botón
 * primary) cumpla WCAG AA (≥4.5:1). Con 0.88 fallaba en 2 de 4 paletas.
 *
 * Ver `verify-theme-contrast.js` para los ratios exactos de cada tema.
 *
 * ─── Temas aptos para daltonismo (S11) ─────────────────────────────────────
 *
 * `clinical-teal` y `ward-emerald` además de la rampa de marca redefinen
 * la SEMÁNTICA (error/advertencia): con la advertencia en el eje azul
 * (#1d4ed8) los dos roles se separan 60.9 ΔE00 (deutan), 52.6 (protan),
 * 58.8 (tritan) y 44.1 (normal), y ambos cumplen AA sobre su fondo.
 *
 * La restricción es dura: con la advertencia en azul, el acento de marca
 * NO puede ser violeta, índigo, azul, fucsia ni rosa (colisiona con la
 * advertencia: ΔE00 0.7 a 6.0). Por eso los únicos dos acentos libres son
 * el teal y el esmeralda.
 *
 * Los acentos de los 5 temas "de siempre" YA PASAN la medición (mínimo
 * ΔE00 del acento contra error y advertencia: 13.8 a 33.9): lo que estaba
 * roto era la semántica compartida, no el acento.
 *
 * La marca `cvdSafe` la muestra el selector de temas COMO TEXTO (no como
 * un punto de color): el sello tiene que poder leerse sin depender del
 * canal que está en duda.
 */

export type ThemeId =
  | 'pharmacy-fresh'
  | 'sterile-aqua'
  | 'minted-hygiene'
  | 'soft-bandage'
  | 'immunity-citrus'
  | 'clinical-teal'
  | 'ward-emerald';

export type Theme = {
  id: ThemeId;
  /** Nombre propio del tema: en inglés, como la nomenclatura científica. */
  name: string;
  /** Colores base de la paleta médica para el swatch preview */
  swatch: string[];
  /**
   * El tema es apto para daltonismo.
   *
   * No es solo el acento: la semántica (error/advertencia) también se
   * separa bajo las tres dicromacias. La marca se muestra como texto.
   */
  cvdSafe?: boolean;
};

export const THEMES: Theme[] = [
  {
    id: 'pharmacy-fresh',
    name: 'Pharmacy Fresh',
    swatch: ['#F9FFFB', '#DFF7E8', '#9BE7B1', '#2CB67D', '#1F3D2C'] as string[],
  },
  {
    id: 'sterile-aqua',
    name: 'Sterile Aqua',
    swatch: ['#EAF7FB', '#BFEAF2', '#63C9D6', '#1E7F8C', '#20343A'] as string[],
  },
  {
    id: 'minted-hygiene',
    name: 'Minted Hygiene',
    swatch: ['#F2FFFF', '#CFF7EA', '#7FE3C6', '#2AAE8A', '#124D41'] as string[],
  },
  {
    id: 'soft-bandage',
    name: 'Soft Bandage',
    swatch: ['#FFF8F2', '#F6E3D6', '#D9B7A7', '#9C6B5D', '#3D2A25'] as string[],
  },
  {
    id: 'immunity-citrus',
    name: 'Immunity Citrus',
    swatch: ['#F7FFF4', '#DFF7C9', '#A6E65A', '#FFB703', '#2B3A1F'] as string[],
  },
  {
    id: 'clinical-teal',
    name: 'Clinical Teal',
    swatch: ['#F0FDFA', '#CCFBF1', '#5EEAD4', '#0D9488', '#042F2E'] as string[],
    cvdSafe: true,
  },
  {
    id: 'ward-emerald',
    name: 'Ward Emerald',
    swatch: ['#F0FDF4', '#DCFCE7', '#86EFAC', '#059669', '#052E16'] as string[],
    cvdSafe: true,
  },
];

export const DEFAULT_THEME_ID: ThemeId = 'pharmacy-fresh';

export const THEME_BY_ID: Record<ThemeId, Theme> = Object.fromEntries(
  THEMES.map((t) => [t.id, t]),
) as Record<ThemeId, Theme>;

/*
 * Nota: el tema oscuro "Telehealth Night" NO se anuncia en la UI (por
 * ahora). Requiere un dark mode real (separar los roles de `pharma-700`
 * entre "fondo de sidebar" y "texto principal"), lo que implica
 * refactorizar Sidebar y varios componentes. Ver DECISIONS.md.
 */