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
 * Mapas de color secuenciales/divergentes disponibles para el heatmap (CIM).
 *
 * La lista es la del contrato de `odd/tasks/plot-color-palette.md` (S12):
 * `backend/app/schemas.py` valida `cmap` contra la misma lista, así que lo que
 * acá se ofrece es exactamente lo que la API acepta. Los nombres van **exactos**
 * y distinguen mayúsculas: en matplotlib existe `seismic`, no `Seismic`.
 *
 * Las paradas no son decorativas: son 10 muestras del colormap real, tomadas
 * con `matplotlib.colormaps[nombre](i/9)` dentro de la imagen del backend
 * (matplotlib 3.11.2). El preview del gradiente de la UI se dibuja con CSS, así
 * que si matplotlib cambia su curva, este archivo hay que regenerarlo con
 * `scripts/gen_colormaps.py` dentro del contenedor.
 *
 * `RdYlGn_r` está excluído a propósito: medido con CIEDE2000 sobre la
 * simulación dicromática de Machado 2009, sus extremos quedan a ΔE00 8.0 y un
 * par interno a 4.1, o sea que un deuteranope no distingue frío de caliente.
 */
export type ColormapId =
  | 'Spectral_r'
  | 'coolwarm'
  | 'bwr'
  | 'seismic'
  | 'RdYlBu_r'
  | 'PuOr_r'
  | 'BrBG'
  | 'cividis'
  | 'viridis'
  | 'plasma'
  | 'turbo'

export const COLORMAP_STOPS: Record<ColormapId, readonly string[]> = {
  'Spectral_r': [
    '#5e4fa2', '#378ebb', '#74c7a5', '#bfe5a0', '#f1f9a9', '#feeda1', '#fdbf6f', '#f67a49', '#d8434e', '#9e0142',
  ],
  'coolwarm': [
    '#3b4cc0', '#5d7ce6', '#82a6fb', '#aac7fd', '#cdd9ec', '#ead4c8', '#f7b89c', '#f18d6f', '#d95847', '#b40426',
  ],
  'bwr': [
    '#0000ff', '#3838ff', '#7070ff', '#aaaaff', '#e2e2ff', '#ffe2e2', '#ffaaaa', '#ff7070', '#ff3838', '#ff0000',
  ],
  'seismic': [
    '#00004c', '#00009b', '#0000e9', '#5555ff', '#c5c5ff', '#ffc5c5', '#ff5555', '#f00000', '#b80000', '#800000',
  ],
  'RdYlBu_r': [
    '#313695', '#4a7ab7', '#7fb6d6', '#bde2ee', '#edf8df', '#feeda4', '#fdbf71', '#f67a49', '#da362a', '#a50026',
  ],
  'PuOr_r': [
    '#2d004b', '#582e8c', '#8a7eb3', '#bfbbda', '#e5e7f0', '#fbead2', '#fdc57f', '#e68d23', '#b75c07', '#7f3b08',
  ],
  'BrBG': [
    '#543005', '#91560d', '#c58e3d', '#e7cf94', '#f6eed9', '#dbefec', '#98d7cd', '#44a299', '#066b63', '#003c30',
  ],
  'cividis': [
    '#00224e', '#123570', '#3b496c', '#575d6d', '#707173', '#8a8678', '#a59c74', '#c3b369', '#e1cc55', '#fee838',
  ],
  'viridis': [
    '#440154', '#482878', '#3e4989', '#31688e', '#26828e', '#1f9e89', '#35b779', '#6ece58', '#b5de2b', '#fde725',
  ],
  'plasma': [
    '#0d0887', '#46039f', '#7201a8', '#9c179e', '#bd3786', '#d8576b', '#ed7953', '#fb9f3a', '#fdca26', '#f0f921',
  ],
  'turbo': [
    '#30123b', '#4661d6', '#37a8fa', '#1ae4b6', '#71fe5f', '#c8ef34', '#faba39', '#f56918', '#ca2a04', '#7a0403',
  ],
};

// divergentes vs secuenciales (para rotular la eleccion)
export const COLORMAP_DIVERGENTES: readonly ColormapId[] = [
  'Spectral_r', 'coolwarm', 'bwr', 'seismic', 'RdYlBu_r', 'PuOr_r', 'BrBG',
];
/** El mapa que usa el backend cuando la receta no define ninguno (S12.3). */
export const DEFAULT_COLORMAP = 'Spectral_r' as ColormapId;

/** Los dos colores de enlace que usa la librería por defecto (S13.3). */
export const DEFAULT_LINK_COLORS = ['#CE671C', '#343434'] as const;

/** Un mapa es divergente si tiene un centro claro (z-score = 0). */
export function esDivergente(id: ColormapId): boolean {
  return COLORMAP_DIVERGENTES.includes(id);
}

/** CSS `linear-gradient(...)` para previsualizar el mapa. */
export function gradienteCss(id: ColormapId): string {
  const stops = COLORMAP_STOPS[id];
  const paso = 100 / (stops.length - 1);
  return `linear-gradient(to right, ${stops
    .map((c, i) => `${c} ${(paso * i).toFixed(1)}%`)
    .join(', ')})`;
}
