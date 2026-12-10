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

"""Markdown del LLM → ReportLab.

El LLM escribe markdown (encabezados ``###``, negritas ``**``, viñetas
``-``, reglas ``---``) y reportlab no lo entiende: sin convertirlo, el PDF
sale con los asteriscos a la vista.

El modelo de ``../omics/pythomics/reports/biomarker_report.py`` resuelve lo
mismo parseando la línea a mano. Acá se hace una vez, con las primitivas de
reportlab (``<b>``, ``<i>``), que es lo que el motor ya sabe imprimir.

El texto se escapa **antes** de convertir: así los ``<`` que venga del LLM
no pueden romper el markup, y las etiquetas que se insertan quedan intactas.
"""

from __future__ import annotations

import re
from typing import Any

#: ``### título`` → encabezado.
_RE_ENCABEZADO = re.compile(r"^(#{1,6})\s+(.*)$")
#: ``- ítem`` o ``* ítem`` → viñeta.
_RE_VINETA = re.compile(r"^\s*[-*]\s+(.*)$")
#: ``---`` → regla horizontal.
_RE_REGLA = re.compile(r"^\s*-{3,}\s*$")
#: ``**negrita**``.
_RE_NEGRITA = re.compile(r"\*\*(.+?)\*\*")
#: ``*cursiva*`` (después de la negrita, para no pisar los ``**``).
_RE_CURSIVA = re.compile(r"\*(.+?)\*")
#: ```código```.
_RE_CODIGO = re.compile(r"`([^`]+)`")


def escapar(texto: Any) -> str:
    """Escapa el markup de reportlab."""
    return (
        str(texto).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )


def _inline(texto: str) -> str:
    """Convierte el markdown en línea al markup de reportlab.

    El texto tiene que venir **escapado**: las etiquetas que se insertan
    (``<b>``, ``<i>``) tienen que ser las únicas del resultado.
    """
    texto = _RE_NEGRITA.sub(r"<b>\1</b>", texto)
    texto = _RE_CURSIVA.sub(r"<i>\1</i>", texto)
    texto = _RE_CODIGO.sub(r'<font name="Courier">\1</font>', texto)
    return texto


#: Los tipos de bloque que el motor sabe pintar.
TITULO = "titulo"
VINETA = "vineta"
REGLA = "regla"
PARRAFO = "parrafo"


def bloques(texto: Any) -> list[tuple[str, str, int]]:
    """Trocea el markdown en bloques.

    Devuelve una lista de ``(tipo, contenido, nivel)``. El nivel solo
    importa en los encabezados (1 = más grande).
    """
    salida: list[tuple[str, str, int]] = []
    for linea in str(texto).split("\n"):
        if _RE_REGLA.match(linea):
            salida.append((REGLA, "", 0))
            continue

        encabezado = _RE_ENCABEZADO.match(linea.strip())
        if encabezado:
            nivel = len(encabezado.group(1))
            salida.append((TITULO, _inline(escapar(encabezado.group(2))), nivel))
            continue

        vineta = _RE_VINETA.match(linea)
        if vineta:
            salida.append((VINETA, _inline(escapar(vineta.group(1))), 0))
            continue

        if not linea.strip():
            salida.append((PARRAFO, "", 0))
            continue

        salida.append((PARRAFO, _inline(escapar(linea.strip())), 0))
    return salida
