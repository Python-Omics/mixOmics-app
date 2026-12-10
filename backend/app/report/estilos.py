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

"""Tipografía, márgenes y pie de página del reporte (S1, S3).

La fuente es DejaVu Sans embebida: las figuras de matplotlib usan la misma
familia, así que el documento y las figuras hablan la misma tipografía. Si
el TTF no está (sistema sin el paquete de fuentes), se cae a Helvetica.

La paleta del documento es negro y grises neutros (S3): la única cromía son
las figuras incrustadas. El registro de la familia (S3b) es lo que hace que
``<b>`` use la negrita de DejaVu y no un fallback de otra fuente.
"""

from __future__ import annotations

from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

#: Rutas del DejaVu Sans en la imagen.
RUTA_DEJAVU = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
RUTA_DEJAVU_NEGRITA = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")

#: Nombres con los que se registran las fuentes.
FUENTE = "Pythomics-DejaVu"
FUENTE_NEGRITA = "Pythomics-DejaVu-Bold"

#: Márgenes del documento (S3: en un solo lugar).
MARGEN_SUPERIOR = 2 * cm
MARGEN_INFERIOR = 2 * cm
MARGEN_IZQUIERDO = 2 * cm
MARGEN_DERECHO = 2 * cm

#: Altura del pie de página desde el borde inferior.
ALTURA_PIE = 1.1 * cm

#: Alto máximo de una figura: deja sitio para el pie de foto y la leyenda.
#: La legibilidad manda sobre el conteo de hojas (S3).
ALTO_MAXIMO_FIGURA = 12 * cm

#: Alto máximo de una figura cuando la sección trae varias.
ALTO_MAXIMO_FIGURA_MULTIPLE = 9 * cm

#: Alto máximo de una figura casi cuadrada: usa el ancho completo del texto
#: y su alto sale de la proporción, así que puede pasarse del alto máximo.
ALTO_MAXIMO_FIGURA_AMPLIA = 18 * cm

#: Rango de proporción (ancho/alto) en el que una figura se considera
#: cuadrada: es la que gana si el ancho del texto entero.
ASPECTO_CUADRADO = (0.85, 1.2)

#: Colores del documento: negro y grises neutros. Sin azul (S3).
COLOR_NEGRO = colors.black
COLOR_TEXTO = colors.HexColor("#1A1A1A")
COLOR_SUAVE = colors.HexColor("#5A5A5A")
COLOR_FILA = colors.HexColor("#F2F2F2")
COLOR_LINEA = colors.HexColor("#D5D5D5")


def _registrar(nombre: str, ruta: Path) -> None:
    """Registra un TTF, salvo que ya esté registrado."""
    if nombre in pdfmetrics.getRegisteredFontNames():
        return
    pdfmetrics.registerFont(TTFont(nombre, str(ruta)))


def registrar_fuentes() -> tuple[str, str]:
    """Registra DejaVu Sans y devuelve los nombres de la normal y la negrita."""
    if not RUTA_DEJAVU.is_file():
        return "Helvetica", "Helvetica-Bold"
    _registrar(FUENTE, RUTA_DEJAVU)
    if RUTA_DEJAVU_NEGRITA.is_file():
        _registrar(FUENTE_NEGRITA, RUTA_DEJAVU_NEGRITA)
        # S3b: sin esto, el ``<b>`` del markup resuelve a la fuente normal
        # y el PDF empotra además un Helvetica de relleno.
        pdfmetrics.registerFontFamily(
            FUENTE,
            normal=FUENTE,
            bold=FUENTE_NEGRITA,
            italic=FUENTE,
            boldItalic=FUENTE_NEGRITA,
        )
        return FUENTE, FUENTE_NEGRITA
    pdfmetrics.registerFontFamily(
        FUENTE, normal=FUENTE, bold=FUENTE, italic=FUENTE, boldItalic=FUENTE
    )
    return FUENTE, FUENTE


def estilos() -> dict[str, ParagraphStyle]:
    """Devuelve los estilos del documento, con la fuente ya registrada."""
    normal, negrita = registrar_fuentes()
    return {
        "titulo": ParagraphStyle(
            "titulo",
            fontName=negrita,
            fontSize=18,
            leading=22,
            textColor=COLOR_NEGRO,
            spaceAfter=2,
        ),
        "marca": ParagraphStyle(
            "marca",
            fontName=negrita,
            fontSize=9,
            leading=12,
            textColor=COLOR_NEGRO,
            spaceAfter=2,
        ),
        "subtitulo": ParagraphStyle(
            "subtitulo",
            fontName=normal,
            fontSize=9,
            leading=12,
            textColor=COLOR_SUAVE,
            spaceAfter=8,
        ),
        "rotulo": ParagraphStyle(
            "rotulo",
            fontName=negrita,
            fontSize=9,
            leading=12,
            textColor=COLOR_NEGRO,
            spaceAfter=0,
        ),
        "valor": ParagraphStyle(
            "valor",
            fontName=normal,
            fontSize=9,
            leading=12,
            textColor=COLOR_TEXTO,
            spaceAfter=0,
        ),
        "detalle_rotulo": ParagraphStyle(
            "detalle_rotulo",
            fontName=negrita,
            fontSize=8.5,
            leading=11,
            textColor=COLOR_NEGRO,
            spaceAfter=2,
        ),
        "detalle": ParagraphStyle(
            "detalle",
            fontName=normal,
            fontSize=8.5,
            leading=11,
            textColor=COLOR_TEXTO,
            leftIndent=10,
            spaceAfter=1,
        ),
        "seccion": ParagraphStyle(
            "seccion",
            fontName=negrita,
            fontSize=13,
            leading=16,
            textColor=COLOR_NEGRO,
            spaceAfter=8,
        ),
        "cuerpo": ParagraphStyle(
            "cuerpo",
            fontName=normal,
            fontSize=9.5,
            leading=13,
            textColor=COLOR_TEXTO,
            spaceAfter=3,
        ),
        # Encabezados del markdown del LLM (###, ####): un nivel por estilo.
        "subtitulo": ParagraphStyle(
            "subtitulo",
            fontName=negrita,
            fontSize=11,
            leading=14,
            textColor=COLOR_NEGRO,
            spaceBefore=6,
            spaceAfter=3,
        ),
        "subtitulo2": ParagraphStyle(
            "subtitulo2",
            fontName=negrita,
            fontSize=10,
            leading=13,
            textColor=COLOR_NEGRO,
            spaceBefore=4,
            spaceAfter=2,
        ),
        "vineta": ParagraphStyle(
            "vineta",
            fontName=normal,
            fontSize=9.5,
            leading=13,
            textColor=COLOR_TEXTO,
            leftIndent=14,
            bulletIndent=4,
            spaceAfter=2,
        ),
        # La caja del descargo: el LLM no es una fuente (RB-12).
        "descargo": ParagraphStyle(
            "descargo",
            fontName=normal,
            fontSize=8,
            leading=11,
            textColor=COLOR_NEGRO,
            borderWidth=0.6,
            borderColor=COLOR_LINEA,
            borderPadding=6,
            backColor=COLOR_FILA,
            spaceBefore=4,
            spaceAfter=8,
        ),
        "pie": ParagraphStyle(
            "pie",
            fontName=normal,
            fontSize=7.5,
            leading=9,
            textColor=COLOR_SUAVE,
            spaceAfter=8,
        ),
        "ausencia": ParagraphStyle(
            "ausencia",
            fontName=normal,
            fontSize=9,
            leading=12,
            textColor=COLOR_SUAVE,
            alignment=1,
        ),
        "celda": ParagraphStyle(
            "celda",
            fontName=normal,
            fontSize=8,
            leading=10,
            textColor=COLOR_TEXTO,
        ),
        "celda_cabecera": ParagraphStyle(
            "celda_cabecera",
            fontName=negrita,
            fontSize=8,
            leading=10,
            textColor=COLOR_NEGRO,
        ),
    }


class CanvasConPie(canvas.Canvas):
    """Canvas que dibuja el pie cuando ya sabe cuántas páginas tiene el PDF.

    ``canvasmaker`` no sabe el total de páginas mientras construye: el pie
    con "pág N/M" se dibuja al final, con el total ya conocido.
    """

    def __init__(
        self,
        *args: object,
        pie_texto=None,
        fuente: str = "Helvetica",
        **kwargs: object,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._estados: list[dict] = []
        self._pie_texto = pie_texto
        self._fuente = fuente
        self.total_paginas = 0

    def showPage(self) -> None:
        self._estados.append(dict(self.__dict__))
        self._startPage()

    def save(self) -> None:
        total = len(self._estados)
        for estado in self._estados:
            self.__dict__.update(estado)
            self._dibujar_pie(self._pageNumber, total)
            super().showPage()
        self.total_paginas = total
        super().save()

    def _dibujar_pie(self, numero: int, total: int) -> None:
        if self._pie_texto is None:
            return
        self.setFont(self._fuente, 7.5)
        self.setFillColor(COLOR_SUAVE)
        self.drawCentredString(A4[0] / 2, ALTURA_PIE, self._pie_texto(numero, total))
