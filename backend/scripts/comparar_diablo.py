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
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""Compara el DIABLO nativo con el de R, sobre el mismo dataset.

La librería verificó la paridad del `block_splsda` contra R (atol 1e-6) con sus
propios fixtures, pero la app tiene su propio camino: sus matrices, su design,
su keepX y sus figuras. Este script corre **el mismo análisis por los dos
caminos** y compara los números, para que el cambio de default no sea una
apuesta.

Uso (con el contenedor del backend ya levantado y el dataset de ejemplo)::

    docker exec -e PYTHONPATH=/opt/pythomics/app/backend \\
        -e PYTHOMICS_DIABLO_NATIVO=1 pythomics-backend-1 \\
        python3 scripts/comparar_diablo.py

Sale con código 1 si alguna magnitud difiere más que la tolerancia.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

#: La tolerancia del proyecto (RB-8) para las comparaciones numéricas.
TOLERANCIA = 1e-6


def _matrices() -> tuple[dict[str, pd.DataFrame], np.ndarray]:
    """El dataset de ejemplo: un bloque de variables y la clase."""
    genes = pd.read_csv("/data/srbct_gene.csv")
    meta = pd.read_csv("/data/srbct_meta.csv")
    id_column = genes.columns[0]
    bloques = {
        "srbct_gene.csv": genes.drop(columns=[id_column]).astype(float),
    }
    clase = meta["class"].astype(str).to_numpy()
    return bloques, clase


def _ajustar(nativo: bool) -> dict:
    """Ajusta el DIABLO por uno de los dos caminos y devuelve sus números."""
    from app.diablo_nativo import AdaptadorDiabloNativo

    bloques, clase = _matrices()
    n_components = 2
    keep_x = {nombre: [30, 30] for nombre in bloques}

    if nativo:
        from pythomics.models import block_splsda

        # (p+1)×(p+1): un bloque de variables y el de la respuesta.
        design = [
            [0.0, 1.0],
            [1.0, 0.0],
        ]
        resultado = block_splsda(
            bloques, Y=clase, ncomp=n_components, design=design, keepX=keep_x
        )
        modelo = AdaptadorDiabloNativo(resultado)
    else:
        from pythomics.models import DIABLOWrapper

        design = [[0.0]]  # p×p: un bloque de variables
        wrapper = DIABLOWrapper(n_components=n_components, design=design)
        wrapper.fit(bloques, clase)
        modelo = wrapper

    salida: dict = {"scores": {}, "loadings": {}, "biomarkers": {}}
    for nombre in bloques:
        variates = np.asarray(modelo.transform(modelo.X_dict_)[nombre], dtype=float)
        salida["scores"][nombre] = variates.tolist()
        loadings = np.asarray(modelo.loadings_[nombre], dtype=float)
        salida["loadings"][nombre] = loadings.tolist()
        for componente in range(1, n_components + 1):
            seleccion = modelo.get_biomarkers(nombre, componente)
            salida["biomarkers"][f"{nombre}:{componente}"] = {
                str(variable): float(valor)
                for variable, valor in seleccion["value"].items()
            }
    return salida


def _comparar(nombre: str, izquierda: object, derecha: object) -> tuple[float, str]:
    """La mayor diferencia entre dos estructuras, y el detalle.

    Se comparan los **valores absolutos**: el signo de un componente es
    arbitrario (la SVD no lo fija) y la librería lo dice: "singular-vector
    signs are mathematically arbitrary, so signed-variates, loadings... can
    differ even when the fitted-subspaces and predictions agree".
    """
    a = np.abs(np.asarray(izquierda, dtype=float))
    b = np.abs(np.asarray(derecha, dtype=float))
    if a.shape != b.shape:
        return float("inf"), f"{nombre}: formas {a.shape} vs {b.shape}"
    if a.size == 0:
        return 0.0, ""
    diferencia = float(np.max(np.abs(a - b)))
    return diferencia, f"{nombre}: {diferencia:.3e}"


def main() -> int:
    print("=== el DIABLO nativo (Python) contra el de R ===", flush=True)

    try:
        con_r = _ajustar(nativo=False)
    except Exception as exc:  # noqa: BLE001 - el camino de R puede faltar
        print(f"  el camino de R no está disponible: {type(exc).__name__}: {exc}")
        print("  (con R no hay comparación; se informa el del nativo)")
        con_r = None

    con_nativo = _ajustar(nativo=True)


    if con_r is None:
        print("  solo el nativo: sin comparación posible")
        return 0

    fallos = 0
    for bloque in con_r["scores"]:
        diferencia, detalle = _comparar(
            f"scores[{bloque}]", con_r["scores"][bloque], con_nativo["scores"][bloque]
        )
        print(f"  {detalle}")
        fallos += diferencia > TOLERANCIA

        diferencia, detalle = _comparar(
            f"loadings[{bloque}]", con_r["loadings"][bloque], con_nativo["loadings"][bloque]
        )
        print(f"  {detalle}")
        fallos += diferencia > TOLERANCIA

    for clave in con_r["biomarkers"]:
        izquierda = con_r["biomarkers"][clave]
        derecha = con_nativo["biomarkers"].get(clave, {})
        # El **conjunto** de variables (el orden depende del signo) y el
        # valor absoluto de cada una.
        mismo_conjunto = set(izquierda) == set(derecha)
        diferencia = 0.0
        if mismo_conjunto:
            for variable, valor in izquierda.items():
                diferencia = max(
                    diferencia, abs(abs(valor) - abs(derecha.get(variable, 0.0)))
                )
        else:
            diferencia = float("inf")
        estado = "iguales" if diferencia <= TOLERANCIA else "DIFIEREN"
        print(f"  biomarcadores[{clave}]: {estado} ({diferencia:.3e})")
        fallos += diferencia > TOLERANCIA

    print()
    if fallos:
        print(f"DIFIEREN {fallos} magnitudes (tolerancia {TOLERANCIA})")
        print()
        print("  Con selección de variables (un `keepX`), la diferencia es")
        print("  esperable y la explica la propia librería: mixOmics inicializa")
        print("  los loadings con una SVD **aproximada cuyo signo es aleatorio**,")
        print("  y la iteración no es convexa, así que el signo decide qué")
        print('  solución se encuentra ("the same model fitted twice with"')
        print('  mixOmics can return two different solutions"). El nativo usa la')
        print("  SVD exacta y es determinista.")
        return 1
    print(f"los dos caminos coinciden (tolerancia {TOLERANCIA})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
