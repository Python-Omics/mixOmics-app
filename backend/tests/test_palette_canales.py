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

"""Pruebas de los canales de color que faltaban (T12: S12, S13).

La paleta de la receta controla, además de los colores por bloque y por
clase, el **mapa de temperatura** del heatmap (CIM) y los **colores de las
correlaciones** positiva y negativa del círculo de correlaciones y de la red
de relevancia.

Las reglas que se comprueban acá:

* ``cmap`` es el **nombre** de un mapa de la lista permitida (S12.2,
  S12.4). Uno que no está en la lista se rechaza con 422 y con un código
  **propio** (``E_INVALID_COLORMAP``): no es lo mismo que un color inválido
  (``E_INVALID_COLOR``), y el renderer traduce por código.
* ``link_colors`` son **exactamente dos** colores, en el orden
  ``[positivo, negativo]`` (S13.2). La lista vacía usa los defaults de la
  biblioteca.
* Sin ``cmap`` en la receta, el CIM se dibuja **exactamente** como hoy, con
  ``Spectral_r`` (S12.3, S8.1). Sin ``link_colors``, la biblioteca ni
  siquiera recibe el argumento (S13.3): sus defaults
  (``('#CE671C', '#343434')``) son los de siempre y son aptos para
  daltonismo (S13.4).
* La provenance deja constancia de lo que se usó de verdad (S7.3).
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

#: Firma binaria de un archivo PNG.
FIRMA_PNG = b"\x89PNG\r\n\x1a\n"

#: Mapa de temperatura que se usa en las pruebas.
CMAP_DE_PRUEBA = "coolwarm"

#: Los dos colores de correlación, en el orden [positivo, negativo].
LINK_COLORS_DE_PRUEBA = ["#e6194b", "#4363d8"]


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


def _ajuste_para_dibujar(palette: PaletteSpec | None = None) -> Any:
    """Un ``_FittedDiablo`` con datos de verdad, para dibujar el CIM.

    A diferencia de :func:`_ajuste_de_prueba`, este tiene suficientes
    muestras y variables para que el heatmap tenga contenido (y dos colores
    de correlación que la biblioteca pueda pintar).
    """
    from app import worker

    # El CIM necesita **dos** bloques: con uno solo la biblioteca dice que
    # la función es para modelos de varios bloques.
    loadings = {
        "gene.csv": np.array([[0.9, 0.1], [0.4, 0.2], [-0.3, 0.5]]),
        "prot.csv": np.array([[0.7, 0.2], [0.3, 0.4], [-0.2, 0.6]]),
    }
    nombres = {"gene.csv": ["g1", "g2", "g3"], "prot.csv": ["p1", "p2", "p3"]}
    marcos = {
        "gene.csv": pd.DataFrame(
            [
                [1.0, 2.0, 3.0],
                [2.0, 1.0, 5.0],
                [3.0, 4.0, 2.0],
                [5.0, 3.0, 1.0],
            ],
            columns=["g1", "g2", "g3"],
            index=["S1", "S2", "S3", "S4"],
        ),
        "prot.csv": pd.DataFrame(
            [
                [2.0, 1.0, 3.0],
                [1.0, 3.0, 2.0],
                [4.0, 2.0, 1.0],
                [3.0, 2.0, 5.0],
            ],
            columns=["p1", "p2", "p3"],
            index=["S1", "S2", "S3", "S4"],
        ),
    }

    return worker._FittedDiablo(
        model=_ModeloFalso(
            loadings, nombres, marcos, np.array(["A", "B", "A", "B"])
        ),
        blocks=["gene.csv", "prot.csv"],
        variables={"gene.csv": ["g1", "g2", "g3"]},
        classes=["A", "B"],
        seed=42,
        n_components=2,
        design=[[0.0]],
        keepX=None,
        palette=palette,
    )


# ---------------------------------------------------------------------------
# La API: los colores de correlación
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "colores",
    [
        ["#ff0000"],
        ["#ff0000", "#00ff00", "#0000ff"],
    ],
)
def test_los_colores_de_correlacion_exigen_exactamente_dos(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
    colores: list[str],
) -> None:
    """Una lista de uno o de tres colores se rechaza con 422 (S13.2).

    Los colores de correlación son **exactamente dos**: el de la
    correlación positiva y el de la negativa. La lista vacía sí se acepta
    (ahí mandan los defaults de la biblioteca).
    """
    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])

    respuesta = client.post(
        f"/v1/datasets/{dataset_id}/palette/",
        json={"link_colors": colores},
    )

    assert respuesta.status_code == 422, respuesta.text
    assert respuesta.json()["error"]["code"] == "E_INVALID_COLOR"

    # La receta no se toca.
    assert client.get(f"/v1/datasets/{dataset_id}/").json()["palette"] is None


def test_un_color_de_correlacion_invalido_da_422(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
) -> None:
    """Un color de correlación inválido se rechaza en el borde (S7.1).

    Es el mismo validador que el de los colores por bloque y por clase: un
    hexadecimal o un nombre de color de matplotlib.
    """
    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])

    respuesta = client.post(
        f"/v1/datasets/{dataset_id}/palette/",
        json={"link_colors": ["#ff0000", "no-es-un-color"]},
    )

    assert respuesta.status_code == 422, respuesta.text
    assert respuesta.json()["error"]["code"] == "E_INVALID_COLOR"
    assert client.get(f"/v1/datasets/{dataset_id}/").json()["palette"] is None


def test_los_dos_colores_de_correlacion_se_guardan_y_vuelven(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
    data_dir: Path,
) -> None:
    """Dos colores válidos se guardan y sobreviven al round-trip de disco.

    Se acepta un hexadecimal y un nombre de matplotlib, como en los otros
    ejes de la paleta (S1.3).
    """
    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])

    respuesta = client.post(
        f"/v1/datasets/{dataset_id}/palette/",
        json={"link_colors": ["#ff0000", "tab:blue"]},
    )

    assert respuesta.status_code == 200, respuesta.text
    paleta = respuesta.json()["palette"]
    assert paleta["link_colors"] == ["#ff0000", "tab:blue"]

    en_disco = json.loads(
        (data_dir / "datasets" / f"{dataset_id}.json").read_text(
            encoding="utf-8"
        )
    )
    assert en_disco["palette"]["link_colors"] == ["#ff0000", "tab:blue"]

    assert (
        client.get(f"/v1/datasets/{dataset_id}/").json()["palette"][
            "link_colors"
        ]
        == ["#ff0000", "tab:blue"]
    )


def test_una_lista_de_correlacion_vacia_se_acepta(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
) -> None:
    """La lista vacía se acepta: mandan los defaults de la biblioteca."""
    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])

    respuesta = client.post(
        f"/v1/datasets/{dataset_id}/palette/",
        json={"link_colors": []},
    )

    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["palette"]["link_colors"] == []


# ---------------------------------------------------------------------------
# La API: el mapa de temperatura
# ---------------------------------------------------------------------------


def test_un_mapa_fuera_de_la_lista_da_422(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
) -> None:
    """Un mapa que no está en la lista permitida se rechaza (S12.2, S12.4).

    El código de error es **propio**: ``E_INVALID_COLORMAP``. No es lo mismo
    que un color inválido (``E_INVALID_COLOR``), y el renderer traduce por
    código.
    """
    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])

    respuesta = client.post(
        f"/v1/datasets/{dataset_id}/palette/",
        json={"cmap": "RdYlGn_r"},
    )

    assert respuesta.status_code == 422, respuesta.text
    sobre = respuesta.json()
    assert sobre["error"]["code"] == "E_INVALID_COLORMAP"
    assert sobre["error"]["message_key"] == "errors.invalidColormap"

    # La receta no se toca.
    assert client.get(f"/v1/datasets/{dataset_id}/").json()["palette"] is None


def test_el_nombre_del_mapa_distingue_mayusculas(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
) -> None:
    """Los nombres van exactos: ``seismic`` existe, ``Seismic`` no.

    La lista es de matplotlib, no del backend: un nombre que no existe en
    la librería instalada haría fallar el dibujo del heatmap.
    """
    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])

    con_mayuscula = client.post(
        f"/v1/datasets/{dataset_id}/palette/",
        json={"cmap": "Seismic"},
    )
    assert con_mayuscula.status_code == 422, con_mayuscula.text
    assert con_mayuscula.json()["error"]["code"] == "E_INVALID_COLORMAP"

    con_minuscula = client.post(
        f"/v1/datasets/{dataset_id}/palette/",
        json={"cmap": "seismic"},
    )
    assert con_minuscula.status_code == 200, con_minuscula.text
    assert con_minuscula.json()["palette"]["cmap"] == "seismic"


def test_un_mapa_valido_se_guarda_en_la_receta(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
    data_dir: Path,
) -> None:
    """Un mapa de la lista permitida se guarda y vuelve en el round-trip."""
    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])

    respuesta = client.post(
        f"/v1/datasets/{dataset_id}/palette/",
        json={"cmap": CMAP_DE_PRUEBA},
    )

    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["palette"]["cmap"] == CMAP_DE_PRUEBA

    en_disco = json.loads(
        (data_dir / "datasets" / f"{dataset_id}.json").read_text(
            encoding="utf-8"
        )
    )
    assert en_disco["palette"]["cmap"] == CMAP_DE_PRUEBA


def test_una_receta_vieja_sin_los_campos_nuevos_se_lee_bien(
    client: Any,
    data_dir: Path,
) -> None:
    """Una receta guardada antes de estos campos se lee con los defaults.

    ``Dataset`` ignora las claves desconocidas y los campos nuevos son
    opcionales: una receta vieja no se rompe ni se pierde.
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
                "palette": {
                    "block_colors": {"gene.csv": "#ff0000"},
                    "group_colors": {"A": "#00ff00"},
                },
            }
        ),
        encoding="utf-8",
    )

    respuesta = client.get("/v1/datasets/ds_0123456789ab/")

    assert respuesta.status_code == 200, respuesta.text
    paleta = respuesta.json()["palette"]
    assert paleta["block_colors"] == {"gene.csv": "#ff0000"}
    assert paleta["group_colors"] == {"A": "#00ff00"}
    # Los campos nuevos vienen con su default.
    assert paleta["link_colors"] == []
    assert paleta["cmap"] is None


# ---------------------------------------------------------------------------
# La lista de mapas: no se desvía de matplotlib
# ---------------------------------------------------------------------------


def test_la_lista_de_mapas_no_se_desvia_de_matplotlib() -> None:
    """Todos los mapas de la lista estática existen en la librería instalada.

    El proceso de la API no importa matplotlib (S30), así que la lista es
    fija: esta prueba la compara con la de la librería instalada para que
    no se queden viejos en silencio.
    """
    matplotlib = pytest.importorskip("matplotlib")

    registro = getattr(matplotlib, "colormaps", None)
    if registro is None:
        pytest.skip(
            "La versión de matplotlib instalada no tiene el registro "
            "'colormaps'."
        )

    from app.schemas import MAPAS_COLOR_MATPLOTLIB

    faltan = [
        nombre
        for nombre in MAPAS_COLOR_MATPLOTLIB
        if nombre not in registro
    ]
    assert not faltan, f"Mapas que ya no existen en matplotlib: {faltan}"


def test_el_default_de_correlacion_es_el_de_la_biblioteca() -> None:
    """Los defaults de correlación del backend son los de la biblioteca.

    La lista de la biblioteca es ``('#CE671C', '#343434')``: el backend no
    puede inventarse otro (S13.3, S13.4).
    """
    import inspect

    from pythomics.visualizations import plot_circos

    from app import worker

    esperado = ("#CE671C", "#343434")
    default = inspect.signature(plot_circos).parameters["color_cor"].default
    assert tuple(default) == esperado

    assert worker.LINK_COLORS_POR_DEFECTO == esperado


# ---------------------------------------------------------------------------
# El worker: el mapa y los colores de correlación llegan a las figuras
# ---------------------------------------------------------------------------


def test_sin_mapa_el_cim_se_dibuja_como_hoy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sin ``cmap`` en la receta, el CIM recibe ``cmap="Spectral_r"`` (S12.3).

    Es la llamada de hoy, sin cambios: los mismos argumentos, con los
    mismos valores (S8.1). El test fija la llamada completa, así que un
    cambio accidental en cualquier otro argumento se ve.
    """
    import pythomics.visualizations as visualizaciones

    from app import worker

    figura, eje = _figura_de_matplotlib()
    espia = _Espia(_RejillaFalsa(figura))
    monkeypatch.setattr(visualizaciones, "plot_cim", espia)

    worker._figura_heatmap(
        _ajuste_de_prueba(None),
        tmp_path / "heatmap.png",
        dpi=worker.DPI_FIGURA_POR_DEFECTO,
    )

    assert len(espia.llamadas) == 1
    assert espia.llamadas[0]["kwargs"] == {
        "comp": (1, 2),
        "color_blocks": {"gene.csv": worker.COLORES_BLOQUES[0]},
        "color_classes": {
            "A": worker.COLORES_CLASES[0],
            "B": worker.COLORES_CLASES[1],
        },
        "show_var_names": True,
        "show_sample_names": True,
        "title": "CIM - clustered heatmap",
        "figsize": (14, 10),
        "cmap": "Spectral_r",
    }


def test_el_mapa_de_la_receta_llega_al_cim(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Con ``cmap`` en la receta, el CIM recibe el mapa del usuario (S12.1).

    El colormap es el mismo del "Color Key" del CIM: la escala de
    temperatura la controla la receta.
    """
    import pythomics.visualizations as visualizaciones

    from app import worker

    figura, eje = _figura_de_matplotlib()
    espia = _Espia(_RejillaFalsa(figura))
    monkeypatch.setattr(visualizaciones, "plot_cim", espia)

    paleta = PaletteSpec(cmap=CMAP_DE_PRUEBA)
    worker._figura_heatmap(
        _ajuste_de_prueba(paleta),
        tmp_path / "heatmap.png",
        dpi=worker.DPI_FIGURA_POR_DEFECTO,
    )

    assert len(espia.llamadas) == 1
    assert espia.llamadas[0]["kwargs"]["cmap"] == CMAP_DE_PRUEBA


def test_sin_colores_de_correlacion_las_figuras_no_los_reciben(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sin ``link_colors``, la biblioteca no recibe el argumento (S13.3).

    Ni el círculo de correlaciones ni la red de relevancia: mandan sus
    defaults, que son los de siempre. El test fija la llamada completa de
    las dos figuras, así que se ve que no cambió ningún otro argumento.
    """
    import pythomics.visualizations as visualizaciones

    from app import worker

    figura, eje = _figura_de_matplotlib()
    espias = {
        "plot_circos": _Espia((figura, eje)),
        "network": _Espia((figura, eje)),
    }
    for nombre, espia in espias.items():
        monkeypatch.setattr(visualizaciones, nombre, espia)

    ajustado = _ajuste_de_prueba(None)
    worker._figura_circos(
        ajustado, tmp_path / "circos.png", dpi=worker.DPI_FIGURA_POR_DEFECTO
    )
    worker._figura_network(
        ajustado, tmp_path / "network.png", dpi=worker.DPI_FIGURA_POR_DEFECTO
    )

    for nombre, espia in espias.items():
        assert len(espia.llamadas) == 1, nombre

    # Ni el círculo ni la red reciben los colores de correlación.
    assert "color_cor" not in espias["plot_circos"].llamadas[0]["kwargs"]
    assert "colors" not in espias["network"].llamadas[0]["kwargs"]

    # La llamada es exactamente la de hoy.
    assert espias["plot_circos"].llamadas[0]["kwargs"] == {
        "cutoff": 0.5,
        "comp": (1, 2),
        # El círculo indexa los colores por posición del bloque.
        "color_blocks": [worker.COLORES_BLOQUES[0]],
        # El anillo de expresión: un color por nivel de clase (S2).
        "color_y": [worker.COLORES_CLASES[0], worker.COLORES_CLASES[1]],
        "line": True,
        "title": "Circos plot",
    }
    assert espias["network"].llamadas[0]["kwargs"] == {
        "cutoff": 0.5,
        "comp": (1, 2),
        "node_colors": [worker.COLORES_BLOQUES[0]],
        "title": "Relevance network (|r| >= 0.5)",
        "figsize": (14, 9),
    }


def test_los_colores_de_correlacion_llegan_en_orden(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Los dos colores llegan como tupla, en el orden [positivo, negativo].

    Es el círculo de correlaciones y la red de relevancia (S13.1).
    """
    import pythomics.visualizations as visualizaciones

    from app import worker

    figura, eje = _figura_de_matplotlib()
    espias = {
        "plot_circos": _Espia((figura, eje)),
        "network": _Espia((figura, eje)),
    }
    for nombre, espia in espias.items():
        monkeypatch.setattr(visualizaciones, nombre, espia)

    paleta = PaletteSpec(link_colors=LINK_COLORS_DE_PRUEBA)
    ajustado = _ajuste_de_prueba(paleta)
    worker._figura_circos(
        ajustado, tmp_path / "circos.png", dpi=worker.DPI_FIGURA_POR_DEFECTO
    )
    worker._figura_network(
        ajustado, tmp_path / "network.png", dpi=worker.DPI_FIGURA_POR_DEFECTO
    )

    # El círculo llama al argumento `color_cor`; la red, al `colors`, que es
    # una paleta: el primer color es el de las correlaciones negativas.
    argumentos = {"plot_circos": "color_cor", "network": "colors"}
    for nombre, espia in espias.items():
        assert len(espia.llamadas) == 1, nombre
        clave = argumentos[nombre]
        colores = tuple(espia.llamadas[0]["kwargs"][clave])
        if nombre == "network":
            # La red ordena la paleta por el signo del enlace: el negativo
            # va primero.
            colores = (colores[1], colores[0])
        assert colores == tuple(LINK_COLORS_DE_PRUEBA), nombre


def test_la_red_sigue_sin_recibir_colores_de_clase(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """La red colorea los nodos por bloque: no por clase (S6.6)."""
    import pythomics.visualizations as visualizaciones

    from app import worker

    figura, eje = _figura_de_matplotlib()
    espia = _Espia((figura, eje))
    monkeypatch.setattr(visualizaciones, "network", espia)

    paleta = PaletteSpec(
        block_colors={"gene.csv": "#ff0000"},
        group_colors={"A": "#00ff00"},
        link_colors=LINK_COLORS_DE_PRUEBA,
    )
    worker._figura_network(
        _ajuste_de_prueba(paleta),
        tmp_path / "network.png",
        dpi=worker.DPI_FIGURA_POR_DEFECTO,
    )

    assert len(espia.llamadas) == 1
    assert "group_colors" not in espia.llamadas[0]["kwargs"]


# ---------------------------------------------------------------------------
# El worker: la provenance deja constancia
# ---------------------------------------------------------------------------


def test_la_provenance_registra_el_mapa_y_los_colores_de_correlacion() -> None:
    """Sin paleta, la provenance registra los defaults reales (S7.3).

    Los defaults son los de la biblioteca: ``Spectral_r`` para el mapa y
    ``('#CE671C', '#343434')`` para las correlaciones.
    """
    from app import worker

    sin_paleta = worker._paleta_efectiva(["gene.csv"], ["A"], None)

    assert sin_paleta["source"] == "defaults"
    assert sin_paleta["cmap"] == "Spectral_r"
    assert sin_paleta["link_colors"] == ["#CE671C", "#343434"]


def test_la_provenance_registra_lo_que_manda_la_receta() -> None:
    """Con paleta, la provenance registra el mapa y los colores del usuario."""
    from app import worker

    paleta = PaletteSpec(
        cmap=CMAP_DE_PRUEBA,
        link_colors=LINK_COLORS_DE_PRUEBA,
    )

    con_paleta = worker._paleta_efectiva(["gene.csv"], ["A"], paleta)

    assert con_paleta["source"] == "recipe"
    assert con_paleta["cmap"] == CMAP_DE_PRUEBA
    assert con_paleta["link_colors"] == LINK_COLORS_DE_PRUEBA


def test_la_paleta_de_la_receta_llega_a_la_provenance_del_job(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
    esperar_job: Callable[..., dict[str, Any]],
) -> None:
    """El mapa y los colores de correlación se aplican y quedan registrados.

    Es el recorrido completo: la receta los guarda, el worker los lee del
    disco y los deja en la provenance.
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
            "cmap": CMAP_DE_PRUEBA,
            "link_colors": LINK_COLORS_DE_PRUEBA,
        },
    )
    assert paleta.status_code == 200, paleta.text

    job = _correr_pca(client, esperar_job, dataset_id)

    assert job["status"] == "completed", job
    registrada = job["result"]["provenance"]["palette"]
    assert registrada["source"] == "recipe"
    assert registrada["cmap"] == CMAP_DE_PRUEBA
    assert registrada["link_colors"] == LINK_COLORS_DE_PRUEBA


def test_sin_paleta_la_provenance_registra_el_mapa_por_defecto(
    client: Any,
    write_block: Callable[[str, str], Path],
    crear_dataset: Callable[..., str],
    esperar_job: Callable[..., dict[str, Any]],
) -> None:
    """Una receta sin paleta deja constancia del mapa y los colores de hoy."""
    from app import worker

    write_block("gene.csv", CONTENIDO_GENE)
    dataset_id = crear_dataset([{"name": "gene.csv", "role": "block"}])

    job = _correr_pca(client, esperar_job, dataset_id)

    assert job["status"] == "completed", job
    registrada = job["result"]["provenance"]["palette"]
    assert registrada["source"] == "defaults"
    assert registrada["cmap"] == worker.CMAP_POR_DEFECTO_CIM
    assert registrada["link_colors"] == list(worker.LINK_COLORS_POR_DEFECTO)


# ---------------------------------------------------------------------------
# El worker: el mapa cambia de verdad el dibujo
# ---------------------------------------------------------------------------


def test_un_mapa_distinto_dibuja_un_png_distinto(tmp_path: Path) -> None:
    """El mapa de la receta llega al dibujo, no solo al schema (S12.1).

    Mismos datos, misma figura: lo único que cambia es el mapa de
    temperatura. El PNG sale distinto, y con el mismo mapa sale el mismo
    PNG (el dibujo es determinista).
    """
    from app import worker

    primero = tmp_path / "spectral.png"
    segundo = tmp_path / "coolwarm.png"
    repetido = tmp_path / "spectral_repetido.png"

    worker._figura_heatmap(
        _ajuste_para_dibujar(PaletteSpec(cmap="Spectral_r")),
        primero,
        dpi=worker.DPI_FIGURA_POR_DEFECTO,
    )
    worker._figura_heatmap(
        _ajuste_para_dibujar(PaletteSpec(cmap=CMAP_DE_PRUEBA)),
        segundo,
        dpi=worker.DPI_FIGURA_POR_DEFECTO,
    )
    worker._figura_heatmap(
        _ajuste_para_dibujar(PaletteSpec(cmap="Spectral_r")),
        repetido,
        dpi=worker.DPI_FIGURA_POR_DEFECTO,
    )

    assert primero.read_bytes().startswith(FIRMA_PNG)
    assert segundo.read_bytes().startswith(FIRMA_PNG)

    # El mapa cambia el dibujo.
    assert primero.read_bytes() != segundo.read_bytes()
    # Y el dibujo es determinista: el mismo mapa da el mismo PNG.
    assert primero.read_bytes() == repetido.read_bytes()
