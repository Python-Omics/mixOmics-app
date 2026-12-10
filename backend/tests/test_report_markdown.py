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

"""El markdown del LLM se imprime bien en el PDF (S: el `**` no puede verse).

El modelo escribe markdown (encabezados ``###``, negritas ``**``, viñetas
``-``). ReportLab no lo entiende: sin convertirlo, el PDF sale con los
asteriscos a la vista, que es lo que pasaba.
"""

from __future__ import annotations

from app.report import texto


def test_el_escape_impide_que_el_llm_rompa_el_markup() -> None:
    assert texto.escapar("a < b & c > d") == "a &lt; b &amp; c &gt; d"


def test_la_negrita_se_convierte_en_markup() -> None:
    bloques = texto.bloques("La varianza es **85%** del total.")

    assert bloques == [("parrafo", "La varianza es <b>85%</b> del total.", 0)]


def test_la_cursiva_se_convierte_en_markup() -> None:
    bloques = texto.bloques("Un valor *muy* alto.")

    assert bloques == [("parrafo", "Un valor <i>muy</i> alto.", 0)]


def test_los_encabezados_se_reconocen_con_su_nivel() -> None:
    bloques = texto.bloques("### Varianza explicada\ntexto")

    assert bloques[0] == ("titulo", "Varianza explicada", 3)
    assert bloques[1] == ("parrafo", "texto", 0)


def test_las_vinetas_se_reconocen() -> None:
    bloques = texto.bloques("- primer punto\n* segundo punto")

    assert bloques[0] == ("vineta", "primer punto", 0)
    assert bloques[1] == ("vineta", "segundo punto", 0)


def test_la_regla_horizontal_se_reconoce() -> None:
    bloques = texto.bloques("---")

    assert bloques == [("regla", "", 0)]


def test_el_codigo_en_linea_se_pinta_en_monoespaciada() -> None:
    bloques = texto.bloques("El comando `keepX` define el corte.")

    assert 'Courier' in bloques[0][1]
    assert "keepX" in bloques[0][1]


def test_los_asteriscos_no_quedan_visibles() -> None:
    """El bug reportado: el PDF mostraba los `**` del markdown."""
    bloques = texto.bloques("### Título\n\nTexto con **negrita** y *cursiva*.")

    for _tipo, contenido, _nivel in bloques:
        assert "**" not in contenido
        assert "*" not in contenido.replace("<b>", "").replace("<i>", "").replace(
            "</b>", ""
        ).replace("</i>", "")


def test_un_tag_del_llm_no_puede_romper_el_pdf() -> None:
    bloques = texto.bloques("Un <b>inyectado</b> y un <script>alert(1)</script>.")

    contenido = bloques[0][1]
    assert "&lt;script&gt;" in contenido
    assert "<script>" not in contenido
