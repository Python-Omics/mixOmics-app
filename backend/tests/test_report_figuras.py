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

"""Pruebas de la regla de figuras clave del reporte (T2, S7, S8).

La regla vive en ``app.report.figuras`` y no en ``app.rag``: el camino sin
RAG (T3) tiene que elegir exactamente las mismas figuras que el camino con
RAG, así que la decisión vive del lado determinista del motor.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from app.report import generar_reporte
from app.report import figuras as reglas
from app.report.labels import etiqueta
from test_report_pdf import _medidas_de_las_figuras as _medidas_de_las_figuras
from test_report_pdf import _png as _png_minimo
from test_report_pdf import _resultado as _resultado_de_prueba
from test_report_pdf import _texto as _texto_del_pdf

#: Medidas de las figuras reales del job DIABLO (ancho, alto en píxeles).
MEDIDAS_REALES = {
    "circos": (1434, 1510),
    "network": (1777, 1227),
    "heatmap": (2368, 1595),
    "biomarkers": (2357, 1045),
    "pca": (1069, 870),
    "variables": (1069, 870),
}


def _png_real(clave: str, directorio: Path) -> Path:
    """Un PNG con las medidas de la figura real de ese tipo."""
    ancho, alto = MEDIDAS_REALES[clave]
    ruta = directorio / f"{clave}.png"
    ruta.write_bytes(_png_minimo(ancho, alto))
    return ruta


def test_las_figuras_clave_de_cada_tipo_de_modelo_estan_en_un_solo_lugar() -> None:
    """S7: la regla es una tabla, y dice dónde va cada figura."""
    assert [f.clave for f in reglas.figuras_clave("DIABLO")] == [
        "circos",
        "network",
        "heatmap",
        "biomarkers",
    ]
    # La PCA dibuja el trío (sample plot, loading plot y círculo), como el sPCA.
    assert [f.clave for f in reglas.figuras_clave("PCA")] == [
        "pca",
        "biomarkers",
        "variables",
    ]

    secciones = {f.clave: f.seccion for f in reglas.figuras_clave("DIABLO")}
    assert secciones["circos"] == reglas.SECCION_RESUMEN
    assert secciones["network"] == reglas.SECCION_RESUMEN
    assert secciones["heatmap"] == reglas.SECCION_BIOMARCADORES
    assert secciones["biomarkers"] == reglas.SECCION_BIOMARCADORES


def test_el_reporte_de_diablo_embebe_el_panel_de_pesos_de_los_biomarcadores(
    tmp_path: Path,
) -> None:
    """S22: el loading plot acompaña a la tabla de biomarcadores."""
    figuras = {clave: _png_real(clave, tmp_path) for clave in MEDIDAS_REALES}

    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(
        resultado=_resultado_de_prueba(),
        destino=destino,
        figuras=figuras,
    )

    assert salida["figuras_incluidas"] == 4
    texto = _texto_del_pdf(destino)
    assert etiqueta("figura_circos", "es") in texto
    assert etiqueta("figura_network", "es") in texto
    assert etiqueta("figura_heatmap", "es") in texto
    assert etiqueta("figura_biomarkers", "es") in texto
    assert "biomarkers.png" in texto


def test_el_reporte_de_pca_embebe_el_sample_plot_y_el_circulo(
    tmp_path: Path,
) -> None:
    """S7: en un PCA entran el sample plot y el círculo de variables."""
    figuras = {
        "pca": _png_real("pca", tmp_path),
        "variables": _png_real("variables", tmp_path),
    }

    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(
        resultado=_resultado_de_prueba(model_type="PCA"),
        destino=destino,
        figuras=figuras,
    )

    assert salida["figuras_incluidas"] == 2
    assert salida["figuras_ausentes"] == []
    texto = _texto_del_pdf(destino)
    assert etiqueta("figura_pca", "es") in texto
    assert etiqueta("figura_variables", "es") in texto


def test_el_reporte_de_pca_no_anuncia_el_loading_plot(tmp_path: Path) -> None:
    """La sección de biomarcadores es de los modelos supervisados.

    El loading plot de un PCA no se renderiza (la PCA no es supervisada) y
    tampoco se anuncia como falta: no es una ausencia del documento.
    """
    figuras = {
        "pca": _png_real("pca", tmp_path),
        "variables": _png_real("variables", tmp_path),
    }

    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(
        resultado=_resultado_de_prueba(model_type="PCA"),
        destino=destino,
        figuras=figuras,
    )

    assert salida["figuras_incluidas"] == 2
    assert salida["figuras_ausentes"] == []
    texto = _texto_del_pdf(destino)
    assert "no disponible" not in texto
    assert etiqueta("figura_biomarkers", "es") not in texto


def test_el_reporte_de_pca_conserva_el_recuadro_si_no_hay_sample_plot(
    tmp_path: Path,
) -> None:
    """S8 no se pierde: si el sample plot no está, el hueco se anuncia."""
    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(
        resultado=_resultado_de_prueba(model_type="PCA"),
        destino=destino,
        figuras={},
    )

    assert salida["figuras_incluidas"] == 0
    assert salida["figuras_ausentes"] == ["pca", "variables"]
    texto = _texto_del_pdf(destino)
    assert "no disponible" in texto
    assert etiqueta("figura_pca", "es") in texto


def test_una_figura_clave_ausente_deja_un_recuadro_visible_y_queda_registrada(
    tmp_path: Path,
) -> None:
    """S8: la ausencia se ve en el documento y se registra en el retorno."""
    figuras = {
        "circos": _png_real("circos", tmp_path),
        "network": _png_real("network", tmp_path),
    }

    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(
        resultado=_resultado_de_prueba(),
        destino=destino,
        figuras=figuras,
    )

    assert salida["figuras_ausentes"] == ["heatmap", "biomarkers"]
    texto = _texto_del_pdf(destino)
    assert etiqueta("figura_heatmap", "es") in texto
    assert "no disponible" in texto


def test_el_recuadro_de_ausencia_nombra_la_figura_en_humanos(tmp_path: Path) -> None:
    """S8: el recuadro dice qué figura falta, no el nombre interno del archivo."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(
        resultado=_resultado_de_prueba(),
        destino=destino,
        figuras={},
    )

    texto = _texto_del_pdf(destino)
    assert etiqueta("figura_heatmap", "es") in texto
    assert "heatmap.png" not in texto


def test_el_pie_de_figura_no_imprime_el_nombre_dos_veces() -> None:
    """Con etiqueta desconocida, el pie dice el nombre una sola vez."""
    assert reglas.pie_de_figura("heatmap.png", Path("heatmap.png")) == "heatmap.png"
    assert (
        reglas.pie_de_figura(etiqueta("figura_circos", "es"), Path("circos.png"))
        == f"{etiqueta('figura_circos', 'es')} — circos.png"
    )


def test_las_figuras_del_job_se_indexan_por_tipo(tmp_path: Path) -> None:
    """La indexación por tipo vive del lado determinista (T3 la reutiliza)."""
    mapa = reglas.figuras_del_job(
        [
            {"kind": "pca", "path": "scores_a.png", "name": "scores_a"},
            {"kind": "pca", "path": "scores_b.png", "name": "scores_b"},
            {"kind": "circos", "path": "circos.png", "name": "circos"},
        ],
        tmp_path,
    )

    assert mapa["pca"] == tmp_path / "scores_a.png"
    assert mapa["circos"] == tmp_path / "circos.png"
    assert len(mapa) == 3


def test_un_tipo_de_modelo_desconocido_no_inventa_figuras_clave() -> None:
    """Un modelo que la regla no conoce no trae figuras clave."""
    # El sPLS-DA ya es un modelo del reporte: el desconocido de verdad es otro.
    assert reglas.figuras_clave("INVENTADO") == ()
    assert reglas.modelo_de({"model_type": "INVENTADO"}) is None


def test_la_regla_de_figuras_no_arrastra_el_rag() -> None:
    """La regla es determinista: no puede depender de ``app.rag`` (S4).

    Se mide en un proceso hijo: la aserción sobre `sys.modules` de pytest
    depende del orden de la suite.
    """
    import subprocess
    import sys

    from app.report import figuras as _figuras

    backend = Path(_figuras.__file__).resolve().parents[2]
    codigo = (
        "import sys, app.report.figuras; "
        "sys.exit(1 if 'app.rag' in sys.modules else 0)"
    )
    resultado = subprocess.run(
        [sys.executable, "-c", codigo],
        cwd=str(backend),
        capture_output=True,
        text=True,
    )

    assert resultado.returncode == 0, (
        f"la regla arrastro app.rag: {resultado.stdout} {resultado.stderr[-400:]}"
    )


def test_el_reporte_sin_figuras_avisa_de_cada_figura_clave(tmp_path: Path) -> None:
    """Sin figuras, cada figura clave ausente se anuncia (nunca en silencio)."""
    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(
        resultado=_resultado_de_prueba(),
        destino=destino,
        figuras=None,
    )

    assert salida["figuras_incluidas"] == 0
    assert sorted(salida["figuras_ausentes"]) == [
        "biomarkers",
        "circos",
        "heatmap",
        "network",
    ]


def test_un_pca_de_varios_bloques_incrusta_un_sample_plot(tmp_path: Path) -> None:
    """D2: la clave repetida entra hasta su tope, y el recorte se dice."""
    bloques = ["breast_TCGA_mrna.csv", "breast_TCGA_mirna.csv", "breast_TCGA_protein.csv"]
    figuras = {}
    for clave, nombre in (
        ("pca", "scores_breast_TCGA_mrna"),
        ("pca:scores_breast_TCGA_mirna", "scores_breast_TCGA_mirna"),
        ("pca:scores_breast_TCGA_protein", "scores_breast_TCGA_protein"),
    ):
        ruta = tmp_path / f"{nombre}.png"
        ruta.write_bytes(_png_minimo(1069, 870))
        figuras[clave] = ruta

    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(
        resultado=_resultado_de_prueba(model_type="PCA", blocks=bloques),
        destino=destino,
        figuras=figuras,
    )

    assert salida["figuras_incluidas"] == 1
    assert salida["figuras_ausentes"] == ["variables"]
    texto = _texto_del_pdf(destino)
    assert etiqueta("figuras_truncadas", "es").format(
        rotulo=etiqueta("figura_pca", "es"),
        mostradas=1,
        bloques=3,
    ) in texto
    # Cada sample plot dice a qué bloque pertenece.
    rotulo = etiqueta("figura_pca", "es")
    assert f"{rotulo} — breast_TCGA_mrna" in texto
    # Los otros dos quedaron fuera y el recorte lo dice.
    assert f"{rotulo} — breast_TCGA_mirna" not in texto
    assert f"{rotulo} — breast_TCGA_protein" not in texto


def test_la_seleccion_agrupa_las_instancias_repetidas_de_un_bloque(
    tmp_path: Path,
) -> None:
    """La regla sabe que hay una figura por bloque, con su bloque."""
    figuras = {}
    for nombre in ("biomarkers_gene", "biomarkers_lipid", "biomarkers_proteina"):
        ruta = tmp_path / f"{nombre}.png"
        ruta.write_bytes(_png_minimo(24, 16))
        figuras[nombre] = ruta

    seleccion = reglas.seleccionar(
        {
            "model_type": "PCA",
            "blocks": ["gene.csv", "lipid.csv", "proteina.csv"],
        },
        {
            "biomarkers": figuras["biomarkers_gene"],
            "biomarkers:biomarkers_lipid": figuras["biomarkers_lipid"],
            "biomarkers:biomarkers_proteina": figuras["biomarkers_proteina"],
        },
    )

    assert [entrada.bloque for entrada in seleccion.biomarcadores] == ["gene", "lipid"]
    assert seleccion.truncadas[0].bloques == 3
    assert seleccion.truncadas[0].mostradas == 2


def test_el_pie_de_figura_nombra_el_bloque() -> None:
    """Cada figura repetida dice a qué bloque pertenece."""
    pie = reglas.pie_de_figura(
        etiqueta("figura_pca", "es"),
        Path("scores_breast_TCGA_mirna.png"),
        "breast_TCGA_mirna",
    )

    assert pie == f"{etiqueta('figura_pca', 'es')} — breast_TCGA_mirna"


def test_el_bloque_de_una_figura_no_se_confunde_con_otro_que_lo_empieza(
    tmp_path: Path,
) -> None:
    """Un bloque que es prefijo de otro no se lleva el nombre del otro."""
    figuras = {}
    for nombre in ("biomarkers_gene", "biomarkers_gene2"):
        ruta = tmp_path / f"{nombre}.png"
        ruta.write_bytes(_png_minimo(24, 16))
        figuras[nombre] = ruta

    seleccion = reglas.seleccionar(
        {"model_type": "PCA", "blocks": ["gene.csv", "gene2.csv"]},
        {
            "biomarkers": figuras["biomarkers_gene"],
            "biomarkers:biomarkers_gene2": figuras["biomarkers_gene2"],
        },
    )

    assert [entrada.bloque for entrada in seleccion.biomarcadores] == [
        "gene",
        "gene2",
    ]


def test_la_tabla_de_biomarcadores_no_aparece_en_un_modelo_no_supervisado(
    tmp_path: Path,
) -> None:
    """Un PCA no selecciona biomarcadores: la sección no se anuncia."""
    resultado: dict[str, Any] = _resultado_de_prueba(model_type="PCA")
    resultado["biomarkers"] = []

    destino = tmp_path / "reporte.pdf"
    generar_reporte(resultado=resultado, destino=destino)

    texto = _texto_del_pdf(destino)
    assert etiqueta("seccion_biomarcadores", "es") not in texto


def test_el_tope_de_figuras_del_reporte_alcanza_para_los_dos_modelos() -> None:
    """El presupuesto del reporte son tres figuras: la regla no pide más."""
    for modelo in reglas.MODELOS.values():
        total = sum(
            figura.maximo_instancias if figura.repetible else 1
            for figura in modelo.figuras
        )
        assert total <= reglas.MAXIMO_FIGURAS


def test_la_regla_sigue_sirviendo_con_un_resultado_minimo() -> None:
    """Un resultado sin bloques ni figuras no rompe la selección."""
    seleccion = reglas.seleccionar({"model_type": "DIABLO"}, None)

    assert [entrada.figura.clave for entrada in seleccion.resumen] == [
        "circos",
        "network",
    ]
    assert [entrada.figura.clave for entrada in seleccion.biomarcadores] == [
        "heatmap",
        "biomarkers",
    ]
    assert reglas.seleccionar({}, None).resumen == ()


def test_la_clave_de_una_figura_tolera_el_nombre_del_archivo(tmp_path: Path) -> None:
    """La clave puede venir como nombre de archivo: se normaliza."""
    figura = tmp_path / "circos.png"
    figura.write_bytes(_png_minimo(4, 4))

    seleccion = reglas.seleccionar(
        {"model_type": "DIABLO"}, {"circos.png": figura}
    )

    assert seleccion.resumen[0].ruta == figura
    assert seleccion.ausentes == ("network", "heatmap", "biomarkers")


def test_un_modelo_desconocido_no_rompe_el_reporte(tmp_path: Path) -> None:
    """Un tipo de modelo que la regla no conoce: el reporte sale igual."""
    figura = tmp_path / "scores.png"
    figura.write_bytes(_png_minimo(4, 4))

    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(
        resultado=_resultado_de_prueba(model_type="INVENTADO"),
        destino=destino,
        figuras={"scores": figura},
    )

    assert destino.is_file()
    assert salida["figuras_incluidas"] == 1
    assert salida["figuras_ausentes"] == []


def test_una_figura_ilegible_no_rompe_el_reporte(tmp_path: Path) -> None:
    """Una figura que no se puede leer deja su recuadro y queda registrada."""
    rota = tmp_path / "circos.png"
    rota.write_bytes(b"esto no es una imagen")

    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(
        resultado=_resultado_de_prueba(),
        destino=destino,
        figuras={"circos": rota},
    )

    assert salida["figuras_incluidas"] == 0
    assert "circos" in salida["figuras_ausentes"]
    texto = _texto_del_pdf(destino)
    assert etiqueta("figura_circos", "es") in texto


# ---------------------------------------------------------------------------
# T7: las figuras ocupan mas espacio (S3)
# ---------------------------------------------------------------------------


def test_una_figura_sola_en_su_seccion_llega_al_alto_maximo(tmp_path: Path) -> None:
    """S3: sola en su sección, la figura usa el alto máximo y el ancho del texto."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(
        resultado=_resultado_de_prueba(),
        destino=destino,
        figuras={"network": _png_real("network", tmp_path)},
    )

    medidas = _medidas_de_las_figuras(destino)
    assert len(medidas) == 1
    ancho, alto = medidas[0]
    assert 11.5 <= alto <= 12.1
    assert ancho == pytest.approx(17.0, abs=0.05)


def test_varias_figuras_en_una_seccion_comparten_el_alto_menor(
    tmp_path: Path,
) -> None:
    """S3: con varias figuras en la sección, la panorámica baja a 9 cm."""
    figuras = {
        "circos": _png_real("circos", tmp_path),
        "network": _png_real("network", tmp_path),
    }

    destino = tmp_path / "reporte.pdf"
    generar_reporte(
        resultado=_resultado_de_prueba(),
        destino=destino,
        figuras=figuras,
    )

    medidas = _medidas_de_las_figuras(destino)
    assert len(medidas) == 2
    alturas = sorted(alto for _ancho, alto in medidas)
    assert alturas[0] == pytest.approx(9.0, abs=0.05)


def test_una_figura_casi_cuadrada_usa_el_ancho_completo_del_texto(
    tmp_path: Path,
) -> None:
    """S3: la casi cuadrada gana con el ancho entero, no con el alto."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(
        resultado=_resultado_de_prueba(),
        destino=destino,
        figuras={"circos": _png_real("circos", tmp_path)},
    )

    medidas = _medidas_de_las_figuras(destino)
    assert len(medidas) == 1
    ancho, alto = medidas[0]
    assert ancho == pytest.approx(17.0, abs=0.05)
    assert alto > 12.0

