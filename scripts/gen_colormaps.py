# Py-Omics Studio — port a Python de la librería mixOmics (R/Bioconductor).
#
# Copyright (C) 2026 Javier Campos
#
# SPDX-License-Identifier: AGPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, version 3.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https:#www.gnu.org/licenses/>.
"""Regenera frontend/src/lib/colormaps.ts desde el matplotlib DE LA IMAGEN.

Correrlo adentro del contenedor, no con el venv del host: las paradas tienen
que salir de la misma version de matplotlib con la que despues se dibujan las
figuras, o el preview del gradiente mentiria.

  docker exec -i pythomics-backend-1 python3 - < scripts/gen_colormaps.py \
      > /tmp/stops.ts   y pegar el resultado en frontend/src/lib/colormaps.ts

LA_LISTA tiene que coincidir con MAPAS_COLORMAP_PERMITIDOS de backend/app/schemas.py.
"""
from matplotlib import colormaps
from matplotlib.colors import to_hex

LA_LISTA = ['Spectral_r', 'coolwarm', 'bwr', 'seismic', 'RdYlBu_r', 'PuOr_r',
         'BrBG', 'cividis', 'viridis', 'plasma', 'turbo']

print('export type ColormapId =')
for n in LA_LISTA:
    print("  | '" + n + "'")
print('\nexport const COLORMAP_STOPS: Record<ColormapId, readonly string[]> = {')
for n in LA_LISTA:
    cm = colormaps[n]
    stops = [to_hex(cm(i / 9.0)) for i in range(10)]
    print("  '" + n + "': [")
    print('    ' + ', '.join("'" + s + "'" for s in stops) + ',')
    print('  ],')
print('};')
print('\n// divergentes vs secuenciales (para rotular la eleccion)')
print("export const COLORMAP_DIVERGENTES: readonly ColormapId[] = [")
print("  'Spectral_r', 'coolwarm', 'bwr', 'seismic', 'RdYlBu_r', 'PuOr_r', 'BrBG',")
print('];')
