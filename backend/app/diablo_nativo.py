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

"""El DIABLO nativo con la API que los plots del DIABLO esperan.

El ``DIABLOWrapper`` (rpy2, deprecado) imitaba la API de sklearn: ``names_``,
``loadings_``, ``X_dict_`` y ``transform()``. El plot ``plot_biomarkers`` sigue
leyendo esa API, y el ``BlockResult`` nativo **no** la tiene.

Este adaptador se la da **delegando todo lo demás** al resultado nativo, así
que los plots nuevos (el CIM y el círculo, que exigen un modelo de bloque) lo
reconocen sin cambios.

La librería no se toca: esto vive en la app.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd


class AdaptadorDiabloNativo:
    """La API del wrapper sobre el resultado nativo del DIABLO.

    Solo expone lo que los plots necesitan y no existe en el nativo:

    * ``names_``: los nombres de las variables de cada bloque.
    * ``loadings_``: los pesos, como array (p × ncomp).
    * ``X_dict_``: los bloques de entrada.
    * ``get_biomarkers(bloque, componente)``: las variables seleccionadas.
    * ``transform()``: los variates del modelo ajustado.

    Todo lo otro (``ncomp``, ``X``, ``names``, ``loadings``, ``variates``,
    ``prop_expl_var``, ``select_var``, ``classes``…) llega por delegación ✓.
    """

    def __init__(self, resultado: Any) -> None:
        self._resultado = resultado

    def __getattr__(self, nombre: str) -> Any:
        # Lo que no está en este adaptador es del resultado nativo.
        return getattr(self._resultado, nombre)

    @property
    def names(self) -> dict[str, Any]:
        """Los nombres de las variables y de las muestras (API de bloque).

        El ``BlockResult`` nativo no tiene campo ``names``: se arma con lo que
        sí tiene (el índice de los loadings y el de los variates).
        """
        nombres = getattr(self._resultado, "names", None)
        if isinstance(nombres, dict) and nombres:
            return nombres
        variates = getattr(self._resultado, "variates", {}) or {}
        muestras: list[str] = []
        for valores in variates.values():
            muestras = [str(valor) for valor in getattr(valores, "index", [])]
            if muestras:
                break
        return {
            "colnames": {
                bloque: [str(valor) for valor in getattr(datos, "index", [])]
                for bloque, datos in self._loadings_de_variables().items()
            },
            "sample": muestras,
        }

    @property
    def names_(self) -> dict[str, list[str]]:
        """Los nombres de las variables de cada bloque de variables.

        El resultado nativo también trae los loadings del bloque de la
        respuesta ("Y"), que no es un bloque de variables: no va acá (la
        red de Relevance lo recorre y no encontraría sus datos).
        """
        return {
            bloque: [str(valor) for valor in getattr(datos, "index", [])]
            for bloque, datos in self._loadings_de_variables().items()
        }

    @property
    def loadings_(self) -> dict[str, np.ndarray]:
        """Los pesos de cada bloque de variables, como array (p × ncomp)."""
        return {
            bloque: np.asarray(datos.to_numpy(), dtype=float)
            for bloque, datos in self._loadings_de_variables().items()
        }

    def _loadings_de_variables(self) -> dict[str, Any]:
        """Los loadings de los bloques de **variables** (sin la respuesta)."""
        bloques = set(self._resultado.X)
        return {
            bloque: datos
            for bloque, datos in self._resultado.loadings.items()
            if bloque in bloques
        }

    @property
    def Y_(self) -> np.ndarray:
        """La respuesta: el vector de clases del modelo."""
        clases = getattr(self._resultado, "classes", None)
        if clases is None:
            return np.array([], dtype=object)
        return np.asarray(clases, dtype=object)

    @property
    def X_dict_(self) -> dict[str, pd.DataFrame]:
        """Los bloques de variables con los que se ajustó el modelo."""
        return dict(self._resultado.X)

    def get_biomarkers(self, block: str, comp: int = 1) -> pd.DataFrame:
        """Las variables que el modelo seleccionó en un componente.

        La forma es la del wrapper: un DataFrame con el índice = los nombres
        de las variables y una columna ``value`` con el peso, ordenado por
        valor absoluto (de mayor a menor).
        """
        seleccion = self._resultado.select_var(comp=comp, block=block)
        datos = seleccion[block]
        marco = pd.DataFrame(
            {"value": list(datos["value"])},
            index=list(datos["name"]),
        )
        marco.index.name = "Variable"
        return marco

    def transform(self, X_dict: dict[str, pd.DataFrame]) -> dict[str, np.ndarray]:
        """Los variates del modelo ajustado, por bloque.

        La red de relevancia siempre proyecta los datos **con los que se
        ajustó** el modelo, así que acá no hace falta una proyección nueva:
        los variates del ajuste son esos.
        """
        variates = getattr(self._resultado, "variates", {}) or {}
        return {
            bloque: np.asarray(valores, dtype=float)
            for bloque, valores in variates.items()
        }
