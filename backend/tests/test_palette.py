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

"""Pruebas de la paleta de colores de las figuras (T1, T2, T3).

La paleta vive **en la receta** del dataset (S5) y la aplica el worker a las
cinco figuras de ``pythomics.visualizations`` (S6). El color se valida en el
**borde de la API**: un color inválido se rechaza con 422 y nunca llega al
worker, que corre en un subproceso y moriría con un error opaco (S7.1,
S7.2).

Sin paleta, las figuras tienen que quedar **idénticas** a las de hoy (S8.1):
los defaults del backend (``COLORES_BLOQUES``, ``COLORES_CLASES``) y el
``Set1`` de seaborn del sample plot del PCA no se tocan.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd
import pytest

from app.schemas import PaletteSpec

#: Bloque de variables de ejemplo: tres muestras, dos variables numéricas.
CONTENIDO_GENE = "sample,g1,g2\nS1,1.5,2.5\nS2,3.5,4.5\nS3,5.5,6.5\n"

#: Bloque de metadatos de ejemplo: la variable de clase.
CONTENIDO_META = "sample,grupo\nS1,A\nS2,B\nS3,A\n"

#: Metadatos con las clases en un orden que no es el alfabético.
CONTENIDO_META_ORDEN = "sample,grupo\nS1,B\nS2,A\nS3,C\nS4,B\n"

#: Paleta válida de ejemplo: un hexadecimal y un nombre de matplotlib.
PALETA_VALIDA = {
    "block_colors": {"gene.csv": "#e6194b"},
    "group_colors": {"A": "tab:blue", "B": "#3cb44b"},
}

#: La misma paleta, tal como queda guardada: los dos canales de S12/S13
#: (``link_colors`` y ``cmap``) viajan con su default cuando la receta no
#: los define.
PALETA_VALIDA_GUARDADA = {
    **PALETA_VALIDA,
    "link_colors": [],
    "cmap": None,
}

#: Firma binaria de un archivo PNG.
FIRMA_PNG = b"\x89PNG\r\n\x1a\n"


# ---------------------------------------------------------------------------
# Ayudas
# ---------------------------------------------------------------------------


def _correr_pca(
    client: Any,
    esperar_job: Callable[..., dict[str, Any]],
    dataset_id: str,
) -> dict[str, Any]:
    """Encola un PCA de dos componentes y devuelve el job ya terminado."""
    aceptado = client.post(
        "/v1/model/",
        json={
            "dataset_id": dataset_id,
            "model_type": "PCA",
            "n_components": 2,
        },
    )
    assert aceptado.status_code == 202, aceptado.text
    return esperar_job(aceptado.json()["job_id"])


class _ModeloFalso:
    """Modelo mínimo con la forma que usan las figuras del DIABLO.

    Expone las dos APIs: la del wrapper (``loadings_``, ``names_``,
    ``X_dict_``) y la de **modelo de bloque** (``ncomp``, ``X``, ``loadings``,
    ``names``), que es la que exigen el CIM y el círculo de la biblioteca.
    """

    def __init__(
        self,
        loadings: dict[str, Any],
        names: dict[str, list[str]],
        x_dict: dict[str, Any] | None = None,
        y: Any = None,
    ) -> None:
        self.loadings_ = loadings
        self.names_ = names
        self.X_dict_ = x_dict if x_dict is not None else {}
        self.Y_ = y if y is not None else np.array(["A", "B"])
        # Las clases por muestra (la biblioteca las usa para los
        # perfiles de expresión del círculo).
        self.classes = self.Y_

        self.ncomp = {
            bloque: np.asarray(matriz).shape[1]
            for bloque, matriz in loadings.items()
        }
        self.X = self.X_dict_
        self.loadings = {
            bloque: pd.DataFrame(
                np.asarray(matriz, dtype=float),
                index=list(names.get(bloque, [])),
            )
            for bloque, matriz in loadings.items()
        }
        muestras: list[str] = []
        for marco in self.X_dict_.values():
            muestras = [str(valor) for valor in marco.index]
            if muestras:
                break
        self.names = {
            "colnames": {
                bloque: list(nombres) for bloque, nombres in names.items()
            },
            "sample": muestras,
        }
        self.variates = {
            bloque: pd.DataFrame(
                np.zeros((len(muestras), self.ncomp[bloque])),
                index=muestras,
            )
            for bloque in loadings
        }


class _Espia:
    """Guarda los argumentos con los que se llamó a una figura."""

    def __init__(self, retorno: Any) -> None:
        self.retorno = retorno
        self.llamadas: list[dict[str, Any]] = []

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.llamadas.append({"args": args, "kwargs": kwargs})
        return self.retorno


class _RejillaFalsa:
    """Imita el objeto que devuelve ``plot_cim``: una grilla con su figura."""

    def __init__(self, figura: Any) -> None:
        self.fig = figura


def _figura_de_matplotlib() -> tuple[Any, Any]:
    """Una figura y un eje reales de matplotlib, para interceptar las llamadas.

    Se usan figuras de verdad: la biblioteca las guarda en disco.
    """
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    return plt.subplots()


def _ajuste_de_prueba(palette: PaletteSpec | None = None) -> Any:
    """Un ``_FittedDiablo`` mínimo, con la paleta que se le quiera dar."""
    from app import worker

    loadings = {"gene.csv": np.array([[0.9, 0.1], [0.4, 0.2]])}
    nombres = {"gene.csv": ["g1", "g2"]}
    marcos = {"gene.csv": pd.DataFrame([[1.0, 2.0]], columns=["g1", "g2"])}

    return worker._FittedDiablo(
        model=_ModeloFalso(loadings, nombres, marcos),
        blocks=["gene.csv"],
        variables={"gene.csv": ["g1", "g2"]},
        classes=["A", "B"],
        seed=42,
        n_components=2,
        design=[[0.0]],
        keepX=None,
        palette=palette,
    )


# ---------------------------------------------------------------------------
# La API: la paleta en la receta
# ---------------------------------------------------------------------------


def test_un_color_invalido_da_422_y_no_toca_la_receta(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
) -> None:
    """Un color que no existe se rechaza en el borde de la API (S7.1).

    Y la receta queda como estaba: un color inválido no llega al worker
    (S7.2), porque nunca llega a guardarse.
    """
    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])

    respuesta = client.post(
        f"/v1/datasets/{dataset_id}/palette/",
        json={"block_colors": {"gene.csv": "no-es-un-color"}},
    )

    assert respuesta.status_code == 422, respuesta.text
    sobre = respuesta.json()
    assert sobre["error"]["code"] == "E_INVALID_COLOR"
    assert sobre["error"]["message_key"] == "errors.invalidColor"

    # La receta no se toco.
    assert client.get(f"/v1/datasets/{dataset_id}/").json()["palette"] is None


def test_un_color_invalido_tambien_se_rechaza_en_las_clases(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
) -> None:
    """La validación no distingue el eje: bloques y clases se validan."""
    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])

    respuesta = client.post(
        f"/v1/datasets/{dataset_id}/palette/",
        json={"group_colors": {"A": "#12345"}},
    )

    assert respuesta.status_code == 422, respuesta.text
    assert respuesta.json()["error"]["code"] == "E_INVALID_COLOR"


def test_una_paleta_valida_se_guarda_en_la_receta(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
) -> None:
    """Un hexadecimal y un nombre de matplotlib se aceptan y se guardan.

    Es el formato que acepta la paleta (S1.3).
    """
    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])

    respuesta = client.post(
        f"/v1/datasets/{dataset_id}/palette/",
        json=PALETA_VALIDA,
    )

    assert respuesta.status_code == 200, respuesta.text
    receta = respuesta.json()
    assert receta["palette"] == PALETA_VALIDA_GUARDADA

    # Y la receta guardada la trae.
    assert client.get(f"/v1/datasets/{dataset_id}/").json()["palette"] == (
        PALETA_VALIDA_GUARDADA
    )


def test_la_paleta_sobrevive_al_round_trip_de_disco(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
    data_dir: Path,
) -> None:
    """La paleta queda en el archivo de la receta y se relee igual (S5.1)."""
    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])

    respuesta = client.post(
        f"/v1/datasets/{dataset_id}/palette/",
        json=PALETA_VALIDA,
    )
    assert respuesta.status_code == 200, respuesta.text

    en_disco = json.loads(
        (data_dir / "datasets" / f"{dataset_id}.json").read_text(
            encoding="utf-8"
        )
    )
    assert en_disco["palette"] == PALETA_VALIDA_GUARDADA

    # Y el store la devuelve igual.
    assert client.get(f"/v1/datasets/{dataset_id}/").json()["palette"] == (
        PALETA_VALIDA_GUARDADA
    )


def test_una_receta_vieja_sin_paleta_se_lee_bien(
    client: Any,
    data_dir: Path,
) -> None:
    """Una receta guardada antes de la paleta se lee sin romperse.

    ``Dataset`` ignora las claves desconocidas: la receta vieja no tiene
    ``palette`` y el default (``None``) la deja como estaba.
    """
    recetas = data_dir / "datasets"
    recetas.mkdir(parents=True, exist_ok=True)
    (recetas / "ds_0123456789ab.json").write_text(
        json.dumps(
            {
                "id": "ds_0123456789ab",
                "blocks": [],
                "alignment": None,
                "preprocessing": [],
                "target": None,
            }
        ),
        encoding="utf-8",
    )

    respuesta = client.get("/v1/datasets/ds_0123456789ab/")

    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["palette"] is None


def test_una_receta_con_claves_desconocidas_se_lee_bien(
    client: Any,
    data_dir: Path,
) -> None:
    """Las claves desconocidas no rompen la lectura de la receta."""
    recetas = data_dir / "datasets"
    recetas.mkdir(parents=True, exist_ok=True)
    (recetas / "ds_0123456789ab.json").write_text(
        json.dumps(
            {
                "id": "ds_0123456789ab",
                "blocks": [],
                "campo_del_futuro": {"lo que sea": 1},
            }
        ),
        encoding="utf-8",
    )

    respuesta = client.get("/v1/datasets/ds_0123456789ab/")

    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["palette"] is None


def test_la_paleta_de_un_dataset_inexistente_da_404(client: Any) -> None:
    respuesta = client.post(
        "/v1/datasets/ds_0123456789ab/palette/",
        json=PALETA_VALIDA,
    )

    assert respuesta.status_code == 404, respuesta.text
    assert respuesta.json()["error"]["code"] == "E_UNKNOWN_DATASET"


def test_la_paleta_rechaza_campos_desconocidos(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
) -> None:
    """El contrato de la paleta es estricto: no entran campos de mas."""
    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])

    respuesta = client.post(
        f"/v1/datasets/{dataset_id}/palette/",
        json={"block_colors": {}, "colores": {}},
    )

    assert respuesta.status_code == 422, respuesta.text


def test_una_paleta_vacia_se_guarda_como_paleta_vacia(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
) -> None:
    """Guardar una paleta sin colores deja la receta con una paleta vacia.

    El worker la trata como "no hay paleta": las figuras se dibujan con los
    defaults de siempre (S8.1).
    """
    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])

    primero = client.post(
        f"/v1/datasets/{dataset_id}/palette/", json=PALETA_VALIDA
    )
    assert primero.status_code == 200, primero.text

    segundo = client.post(
        f"/v1/datasets/{dataset_id}/palette/",
        json={"block_colors": {}, "group_colors": {}},
    )

    assert segundo.status_code == 200, segundo.text
    assert segundo.json()["palette"] == {
        "block_colors": {},
        "group_colors": {},
        "link_colors": [],
        "cmap": None,
    }


def test_una_paleta_vacia_es_como_no_tener_paleta() -> None:
    """Una paleta sin colores no cambia las figuras: es como no tenerla."""
    from app import worker

    assert worker._paleta_del_proyecto(None) is None
    assert worker._paleta_del_proyecto(PaletteSpec()) is None
    assert (
        worker._paleta_del_proyecto(
            PaletteSpec(block_colors={"gene.csv": "#ff0000"})
        )
        is not None
    )


def test_un_color_invalido_de_la_receta_no_tumba_el_job() -> None:
    """Una receta editada a mano con un color invalido no rompe el analisis.

    La API valida los colores (S7.1), pero la receta es un archivo de
    disco: si alguien lo edita a mano, el worker descarta el color
    invalido en vez de morir con un error opaco (S7.2).
    """
    from app import worker

    paleta = PaletteSpec(
        block_colors={"gene.csv": "#ff0000", "otro.csv": "no-es-un-color"},
        group_colors={"A": "tab:blue", "B": "tampoco-es-un-color"},
    )

    limpia = worker._paleta_sin_colores_invalidos(paleta)

    assert limpia is not None
    assert limpia.block_colors == {"gene.csv": "#ff0000"}
    assert limpia.group_colors == {"A": "tab:blue"}


# ---------------------------------------------------------------------------
# La validacion del color
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "color",
    ["#abc", "#AABBCC", "#aabbccdd", "tab:blue", "steelblue", "C0", "red"],
)
def test_los_colores_validos_se_aceptan(color: str) -> None:
    """Un hexadecimal o un nombre de matplotlib es un color valido (S1.3)."""
    from app.schemas import es_color_valido

    assert es_color_valido(color) is True


@pytest.mark.parametrize(
    "color",
    ["", "#", "#ab", "#abcde", "#gg0000", "no-es-un-color", "rgb(1,2,3)"],
)
def test_los_colores_invalidos_se_rechazan(color: str) -> None:
    """Todo lo demas es un color invalido."""
    from app.schemas import es_color_valido

    assert es_color_valido(color) is False


def test_los_nombres_de_color_del_backend_coinciden_con_matplotlib() -> None:
    """La lista estatica de nombres no se desvia de la de matplotlib.

    El proceso de la API no importa matplotlib (S30), asi que los nombres
    de color viven en una lista fija: esta prueba la compara con la de la
    libreria instalada para que no se queden viejos.
    """
    matplotlib_colors = pytest.importorskip("matplotlib.colors")

    from app.schemas import NOMBRES_COLOR_MATPLOTLIB

    de_matplotlib = (
        set(matplotlib_colors.CSS4_COLORS)
        | set(matplotlib_colors.BASE_COLORS)
        | set(matplotlib_colors.TABLEAU_COLORS)
        | {f"C{indice}" for indice in range(10)}
    )

    assert NOMBRES_COLOR_MATPLOTLIB == de_matplotlib


# ---------------------------------------------------------------------------
# La API: los valores de la variable de clase
# ---------------------------------------------------------------------------


def test_los_valores_del_target_son_los_distintos_en_orden_de_aparicion(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
) -> None:
    """Las clases se listan como las calcula el worker: por orden."""
    write_block("meta.csv", CONTENIDO_META_ORDEN)
    dataset_id = crear_dataset(
        [{"name": "meta.csv", "role": "metadata"}],
        target={"block": "meta.csv", "column": "grupo"},
    )

    respuesta = client.get(f"/v1/datasets/{dataset_id}/target/values/")

    assert respuesta.status_code == 200, respuesta.text
    cuerpo = respuesta.json()
    assert cuerpo["block"] == "meta.csv"
    assert cuerpo["column"] == "grupo"
    assert cuerpo["values"] == ["B", "A", "C"]


def test_los_valores_del_target_estan_topados(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
) -> None:
    """Una columna con muchas clases no devuelve una lista interminable."""
    from app.ingest import MAX_TARGET_VALUES

    filas = "".join(
        f"S{indice},C{indice}\n" for indice in range(MAX_TARGET_VALUES + 6)
    )
    write_block("meta.csv", f"sample,grupo\n{filas}")
    dataset_id = crear_dataset(
        [{"name": "meta.csv", "role": "metadata"}],
        target={"block": "meta.csv", "column": "grupo"},
    )

    respuesta = client.get(f"/v1/datasets/{dataset_id}/target/values/")

    assert respuesta.status_code == 200, respuesta.text
    valores = respuesta.json()["values"]
    assert len(valores) == MAX_TARGET_VALUES
    # Los que se devuelven son los primeros en orden de aparicion.
    assert valores[0] == "C0"
    assert valores[-1] == f"C{MAX_TARGET_VALUES - 1}"


def test_los_valores_del_target_sin_variable_de_clase_da_404(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
) -> None:
    """Una receta sin variable de clase no tiene clases que listar."""
    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])

    respuesta = client.get(f"/v1/datasets/{dataset_id}/target/values/")

    assert respuesta.status_code == 404, respuesta.text
    assert respuesta.json()["error"]["code"] == "E_TARGET_NOT_SET"


def test_los_valores_del_target_con_columna_inexistente_da_422(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
) -> None:
    """Una columna que no se puede leer es un error del request, no un 500."""
    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset(
        [{"name": "gene.csv", "role": "block"}],
        target={"block": "gene.csv", "column": "columna-que-no-existe"},
    )

    respuesta = client.get(f"/v1/datasets/{dataset_id}/target/values/")

    assert respuesta.status_code == 422, respuesta.text
    assert respuesta.json()["error"]["code"] == "E_TARGET_COLUMN_MISSING"


def test_los_valores_del_target_de_un_dataset_inexistente_da_404(
    client: Any,
) -> None:
    respuesta = client.get("/v1/datasets/ds_0123456789ab/target/values/")

    assert respuesta.status_code == 404, respuesta.text
    assert respuesta.json()["error"]["code"] == "E_UNKNOWN_DATASET"


# ---------------------------------------------------------------------------
# El worker: la resolucion de los colores
# ---------------------------------------------------------------------------


def test_sin_paleta_los_colores_son_los_defaults_de_hoy() -> None:
    """Sin paleta, la resolucion devuelve EXACTAMENTE los defaults (S8.1)."""
    from app import worker

    bloques = ["gene.csv", "lipid.csv"]
    clases = ["wt", "ppar"]

    colores_bloque = worker._resolver_colores_bloque(bloques, None)
    colores_clase = worker._resolver_colores_clase(clases, None)

    assert colores_bloque == {
        "gene.csv": worker.COLORES_BLOQUES[0],
        "lipid.csv": worker.COLORES_BLOQUES[1],
    }
    assert colores_clase == {
        "wt": worker.COLORES_CLASES[0],
        "ppar": worker.COLORES_CLASES[1],
    }


def test_la_paleta_del_usuario_pisa_los_defaults() -> None:
    """El color del usuario gana; los que no nombra, siguen con el default."""
    from app import worker

    paleta = PaletteSpec(
        block_colors={"lipid.csv": "#ff0000"},
        group_colors={"ppar": "#00ff00"},
    )

    colores_bloque = worker._resolver_colores_bloque(
        ["gene.csv", "lipid.csv"], paleta
    )
    colores_clase = worker._resolver_colores_clase(["wt", "ppar"], paleta)

    assert colores_bloque == {
        "gene.csv": worker.COLORES_BLOQUES[0],
        "lipid.csv": "#ff0000",
    }
    assert colores_clase == {
        "wt": worker.COLORES_CLASES[0],
        "ppar": "#00ff00",
    }


def test_la_paleta_efectiva_deja_constancia_del_origen() -> None:
    """La provenance sabe si los colores vinieron de la receta o del default.

    Es el rastro de la paleta efectivamente usada (S7.3).
    """
    from app import worker

    paleta = PaletteSpec(block_colors={"gene.csv": "#ff0000"})

    sin_paleta = worker._paleta_efectiva(["gene.csv"], ["A"], None)
    con_paleta = worker._paleta_efectiva(["gene.csv"], ["A"], paleta)

    assert sin_paleta["source"] == "defaults"
    assert sin_paleta["block_colors"] == {
        "gene.csv": worker.COLORES_BLOQUES[0]
    }
    assert con_paleta["source"] == "recipe"
    assert con_paleta["block_colors"] == {"gene.csv": "#ff0000"}


# ---------------------------------------------------------------------------
# El worker: la paleta llega a las figuras
# ---------------------------------------------------------------------------


def test_la_paleta_llega_al_sample_plot_del_pca(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El sample plot del PCA se colorea por clase con la paleta del usuario.

    La paleta va como diccionario ``{clase: color}`` (S6.5).
    """
    import pythomics.visualizations as visualizaciones

    from app import worker

    figura, eje = _figura_de_matplotlib()
    espia = _Espia((figura, eje))
    monkeypatch.setattr(visualizaciones, "plot_pca", espia)

    modelo = worker._FittedModel(
        block_name="gene.csv",
        estimator=object(),
        variables=["g1"],
        matrix=pd.DataFrame({"g1": [1.0]}),
    )
    metadata = pd.DataFrame(
        {"grupo": ["A", "B", "A"]}, index=["S1", "S2", "S3"]
    )

    worker._generar_sample_plot(
        modelo,
        metadata,
        "grupo",
        tmp_path / "scores_gene.png",
        colores_clase={"A": "#ff0000", "B": "#00ff00"},
        dpi=worker.DPI_FIGURA_POR_DEFECTO,
    )

    assert len(espia.llamadas) == 1
    assert espia.llamadas[0]["kwargs"]["palette"] == {
        "A": "#ff0000",
        "B": "#00ff00",
    }


def test_sin_paleta_el_sample_plot_no_cambia(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sin paleta de clases, el sample plot conserva el ``Set1`` de seaborn.

    Pasarle ``palette=None`` a la biblioteca cambiaría los colores de hoy:
    el default de la figura tiene que seguir intacto (S8.1).
    """
    import pythomics.visualizations as visualizaciones

    from app import worker

    figura, eje = _figura_de_matplotlib()
    espia = _Espia((figura, eje))
    monkeypatch.setattr(visualizaciones, "plot_pca", espia)

    modelo = worker._FittedModel(
        block_name="gene.csv",
        estimator=object(),
        variables=["g1"],
        matrix=pd.DataFrame({"g1": [1.0]}),
    )
    metadata = pd.DataFrame(
        {"grupo": ["A", "B", "A"]}, index=["S1", "S2", "S3"]
    )

    worker._generar_sample_plot(
        modelo,
        metadata,
        "grupo",
        tmp_path / "scores_gene.png",
        dpi=worker.DPI_FIGURA_POR_DEFECTO,
    )

    assert len(espia.llamadas) == 1
    assert "palette" not in espia.llamadas[0]["kwargs"]


def test_la_paleta_llega_a_las_figuras_del_diablo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Las cuatro figuras del DIABLO reciben los colores de la paleta (S6)."""
    import pythomics.visualizations as visualizaciones

    from app import worker

    paleta = PaletteSpec(
        block_colors={"gene.csv": "#ff0000"},
        group_colors={"A": "#00ff00"},
    )
    ajustado = _ajuste_de_prueba(paleta)

    figura, eje = _figura_de_matplotlib()
    espias: dict[str, _Espia] = {
        "plot_biomarkers": _Espia((figura, eje)),
        "plot_circos": _Espia((figura, eje)),
        "plot_cim": _Espia(_RejillaFalsa(figura)),
        "network": _Espia((figura, eje)),
    }
    for nombre, espia in espias.items():
        monkeypatch.setattr(visualizaciones, nombre, espia)

    worker._figura_biomarkers(
        ajustado, tmp_path / "biomarkers.png", dpi=worker.DPI_FIGURA_POR_DEFECTO
    )
    worker._figura_circos(
        ajustado, tmp_path / "circos.png", dpi=worker.DPI_FIGURA_POR_DEFECTO
    )
    worker._figura_heatmap(
        ajustado, tmp_path / "heatmap.png", dpi=worker.DPI_FIGURA_POR_DEFECTO
    )
    worker._figura_network(
        ajustado, tmp_path / "network.png", dpi=worker.DPI_FIGURA_POR_DEFECTO
    )

    # El loading plot colorea por bloque (S6.1).
    biomarkers = espias["plot_biomarkers"].llamadas[0]["kwargs"]
    assert biomarkers["block_colors"] == {"gene.csv": "#ff0000"}

    # El circulo colorea los sectores por bloque (S6.2) y el anillo de
    # expresión por clase (S2).
    circos = espias["plot_circos"].llamadas[0]["kwargs"]
    # El círculo indexa los colores por posición del bloque.
    assert circos["color_blocks"] == ["#ff0000"]
    # El anillo de expresión: un color por nivel de clase (S2).
    assert circos["line"] is True
    assert circos["color_y"] == ["#00ff00", worker.COLORES_CLASES[1]]

    # El CIM colorea las columnas por bloque y las filas por clase (S6.3).
    cim = espias["plot_cim"].llamadas[0]["kwargs"]
    assert cim["color_blocks"] == {"gene.csv": "#ff0000"}
    assert cim["color_classes"] == {
        "A": "#00ff00",
        "B": worker.COLORES_CLASES[1],
    }

    # La red colorea los nodos por bloque (S6.4).
    red = espias["network"].llamadas[0]["kwargs"]
    assert red["node_colors"] == ["#ff0000"]


def test_el_circulo_colorea_el_anillo_de_expresion_en_el_orden_de_la_biblioteca(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El anillo de expresión se pinta en el orden de niveles de la biblioteca (S2).

    La biblioteca indexa ``color_y`` por nivel: si el backend mandara los
    colores en otro orden, cada clase se pintaría con el color de otra.
    """
    import pythomics.visualizations as visualizaciones

    from app import worker

    figura, eje = _figura_de_matplotlib()
    espia = _Espia((figura, eje))
    monkeypatch.setattr(visualizaciones, "plot_circos", espia)

    # Las clases del ajuste aparecen primero en "B"; la biblioteca las
    # ordena alfabéticamente ("A" primero).
    ajustado = _ajuste_de_prueba(None)
    ajustado.classes = ["B", "A"]
    ajustado.model.classes = np.array(["B", "A"])

    worker._figura_circos(
        ajustado, tmp_path / "circos.png", dpi=worker.DPI_FIGURA_POR_DEFECTO
    )

    # "A" es el primer nivel de la biblioteca: lleva el color de "A".
    assert espia.llamadas[0]["kwargs"]["color_y"] == [
        worker.COLORES_CLASES[1],
        worker.COLORES_CLASES[0],
    ]


def test_la_red_no_recibe_colores_de_clase(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """La red colorea los nodos por bloque: no por clase (S6.6)."""
    import pythomics.visualizations as visualizaciones

    from app import worker

    paleta = PaletteSpec(
        block_colors={"gene.csv": "#ff0000"},
        group_colors={"A": "#00ff00"},
    )
    ajustado = _ajuste_de_prueba(paleta)

    figura, eje = _figura_de_matplotlib()
    espia = _Espia((figura, eje))
    monkeypatch.setattr(visualizaciones, "network", espia)

    worker._figura_network(
        ajustado, tmp_path / "network.png", dpi=worker.DPI_FIGURA_POR_DEFECTO
    )

    argumentos = espia.llamadas[0]["kwargs"]
    assert len(espia.llamadas) == 1
    assert "group_colors" not in argumentos
    assert argumentos["node_colors"] == ["#ff0000"]


def test_sin_paleta_el_loading_plot_no_cambia(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sin paleta, el loading plot se dibuja como siempre (S8.1).

    La biblioteca usa su propio color por bloque cuando no se le pasan
    colores: pasarlos cambiaría la figura de hoy.
    """
    import pythomics.visualizations as visualizaciones

    from app import worker

    ajustado = _ajuste_de_prueba(None)

    figura, eje = _figura_de_matplotlib()
    espia = _Espia((figura, eje))
    monkeypatch.setattr(visualizaciones, "plot_biomarkers", espia)

    worker._figura_biomarkers(
        ajustado, tmp_path / "biomarkers.png", dpi=worker.DPI_FIGURA_POR_DEFECTO
    )

    assert len(espia.llamadas) == 1
    assert espia.llamadas[0]["kwargs"]["block_colors"] is None


# ---------------------------------------------------------------------------
# El worker: la paleta de la receta llega a las figuras del job
# ---------------------------------------------------------------------------


def test_la_paleta_de_la_receta_llega_a_la_provenance_del_job(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
    esperar_job: Callable[..., dict[str, Any]],
) -> None:
    """La paleta de la receta se aplica al análisis y queda registrada.

    Es el recorrido completo: la receta guarda la paleta, el worker la lee
    del disco (la travels con el ``dataset_id`` del job) y la deja en la
    provenance (S5.2, S7.3).
    """
    write_block("gene.csv", CONTENIDO_GENE)
    write_block("meta.csv", CONTENIDO_META)
    dataset_id = crear_dataset(
        [
            {"name": "gene.csv", "role": "block"},
            {"name": "meta.csv", "role": "metadata"},
        ],
        target={"block": "meta.csv", "column": "grupo"},
    )

    paleta = client.post(
        f"/v1/datasets/{dataset_id}/palette/",
        json={
            "block_colors": {"gene.csv": "#ff0000"},
            "group_colors": {"A": "#00ff00"},
        },
    )
    assert paleta.status_code == 200, paleta.text

    job = _correr_pca(client, esperar_job, dataset_id)

    assert job["status"] == "completed", job
    registrada = job["result"]["provenance"]["palette"]
    assert registrada["source"] == "recipe"
    assert registrada["block_colors"] == {"gene.csv": "#ff0000"}
    assert registrada["group_colors"]["A"] == "#00ff00"


def test_sin_paleta_la_provenance_registra_los_defaults(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
    esperar_job: Callable[..., dict[str, Any]],
) -> None:
    """Una receta sin paleta deja constancia de los colores por defecto."""
    from app import worker

    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])

    job = _correr_pca(client, esperar_job, dataset_id)

    assert job["status"] == "completed", job
    registrada = job["result"]["provenance"]["palette"]
    assert registrada["source"] == "defaults"
    assert registrada["block_colors"] == {
        "gene.csv": worker.COLORES_BLOQUES[0]
    }


def test_el_sample_plot_del_job_sale_con_la_paleta_del_proyecto(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
    esperar_job: Callable[..., dict[str, Any]],
    data_dir: Path,
) -> None:
    """La paleta de la receta cambia de verdad el sample plot del job.

    Es la prueba de que toda la cadena funciona: la receta guarda la
    paleta, el worker la lee del disco y la pasa a la figura.
    """
    write_block("gene.csv", CONTENIDO_GENE)
    write_block("meta.csv", CONTENIDO_META)
    dataset_id = crear_dataset(
        [
            {"name": "gene.csv", "role": "block"},
            {"name": "meta.csv", "role": "metadata"},
        ],
        target={"block": "meta.csv", "column": "grupo"},
    )

    sin_paleta = _correr_pca(client, esperar_job, dataset_id)

    paleta = client.post(
        f"/v1/datasets/{dataset_id}/palette/",
        json={"group_colors": {"A": "#ff0000", "B": "#00ff00"}},
    )
    assert paleta.status_code == 200, paleta.text

    con_paleta = _correr_pca(client, esperar_job, dataset_id)

    assert sin_paleta["status"] == "completed", sin_paleta
    assert con_paleta["status"] == "completed", con_paleta

    png_sin_paleta = (
        data_dir / "jobs" / sin_paleta["job_id"] / "scores_gene.png"
    ).read_bytes()
    png_con_paleta = (
        data_dir / "jobs" / con_paleta["job_id"] / "scores_gene.png"
    ).read_bytes()

    assert png_sin_paleta.startswith(FIRMA_PNG)
    assert png_con_paleta.startswith(FIRMA_PNG)
    assert png_sin_paleta != png_con_paleta
