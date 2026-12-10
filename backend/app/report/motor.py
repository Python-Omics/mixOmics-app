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

"""Motor del reporte PDF (S1-S8).

Arma el documento ejecutivo: encabezado, resumen del pipeline con las
figuras clave, biomarcadores en tabla, interpretación y trazabilidad. Todo lo
que se imprime sale del resultado del análisis: no hay narrativas ni
decisiones del motor.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.lib.utils import ImageReader
from app.report import texto as texto_modulo
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    HRFlowable,
    Image,
    KeepTogether,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from .estilos import (
    ALTO_MAXIMO_FIGURA,
    ALTO_MAXIMO_FIGURA_AMPLIA,
    ALTO_MAXIMO_FIGURA_MULTIPLE,
    ASPECTO_CUADRADO,
    COLOR_FILA,
    COLOR_LINEA,
    FUENTE,
    MARGEN_DERECHO,
    MARGEN_INFERIOR,
    MARGEN_IZQUIERDO,
    MARGEN_SUPERIOR,
    CanvasConPie,
    estilos,
    registrar_fuentes,
)
from .figuras import (
    Entrada,
    FiguraClave,
    Seleccion,
    modelo_de,
    pie_de_figura,
    seleccionar,
)
from .labels import etiqueta

#: Biomarcadores por bloque en la tabla: los de mayor peso absoluto (L6).
MAXIMO_POR_BLOQUE = 20

#: Ancho de la columna de rótulos de las listas de definición (S21): los
#: rótulos van en negrita y los valores arrancan todos en la misma columna.
ANCHO_ROTULO = 5.4 * cm

#: Ancho de la caja de texto (A4 menos los márgenes).
ANCHO_CAJA = A4[0] - MARGEN_IZQUIERDO - MARGEN_DERECHO


# ---------------------------------------------------------------------------
# Formato de valores (S6: nunca un repr crudo de Python)
# ---------------------------------------------------------------------------


def _escapar(texto: Any) -> str:
    """Escapa el markup de reportlab."""
    return str(texto).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _numero(valor: Any, decimales: int = 1, idioma: str = "es") -> str:
    """Formatea un número con el separador decimal del idioma."""
    if valor is None:
        return etiqueta("sin_dato", idioma)
    try:
        texto = f"{float(valor):.{decimales}f}"
    except (TypeError, ValueError):
        return etiqueta("sin_dato", idioma)
    return texto.replace(".", ",") if idioma == "es" else texto


def _porcentaje(valor: Any, decimales: int = 1, idioma: str = "es") -> str:
    """Una razón (0-1) escrita como porcentaje."""
    try:
        return f"{_numero(float(valor) * 100, decimales, idioma)} %"
    except (TypeError, ValueError):
        return etiqueta("sin_dato", idioma)


def _formatear_valor(valor: Any, idioma: str = "es") -> str:
    """Formatea un valor JSON sin dejar reprs crudos de Python (S6)."""
    if valor is None:
        return etiqueta("sin_dato", idioma)
    if isinstance(valor, bool):
        return etiqueta("booleano_si" if valor else "booleano_no", idioma)
    if isinstance(valor, int):
        return str(valor)
    if isinstance(valor, float):
        return _numero(valor, 4, idioma)
    if isinstance(valor, str):
        return valor
    if isinstance(valor, (list, tuple)):
        if not valor:
            return etiqueta("lista_vacia", idioma)
        return ", ".join(_formatear_valor(item, idioma) for item in valor)
    if isinstance(valor, dict):
        if not valor:
            return etiqueta("lista_vacia", idioma)
        return "; ".join(
            f"{clave}: {_formatear_valor(item, idioma)}"
            for clave, item in valor.items()
        )
    return str(valor)


def _campo(rotulo: str, valor: str) -> str:
    """Markup de un campo "rótulo: valor"."""
    return f"<b>{_escapar(rotulo)}:</b> {_escapar(valor)}"


def _carga(valor: Any) -> float:
    """El peso de un biomarcador, como número (0 si no se puede leer)."""
    try:
        return float(valor)
    except (TypeError, ValueError):
        return 0.0


def _entero(valor: Any) -> int:
    """Un componente, como número (0 si no se puede leer)."""
    try:
        return int(valor)
    except (TypeError, ValueError):
        return 0


# ---------------------------------------------------------------------------
# Lectura del resultado
# ---------------------------------------------------------------------------


def _provenance(resultado: dict) -> dict:
    prov = resultado.get("provenance")
    return prov if isinstance(prov, dict) else {}


def _params(resultado: dict) -> dict:
    params = _provenance(resultado).get("params")
    return params if isinstance(params, dict) else {}


def _bloques(resultado: dict) -> list[str]:
    bloques = resultado.get("blocks")
    return [str(b) for b in bloques] if isinstance(bloques, list) else []


def _nombre_bloque(bloque: Any) -> str:
    """El nombre del bloque sin la extensión del archivo.

    En la tabla, el nombre entero del archivo no entra en la celda y
    terminaba partido a mitad de palabra (L5).
    """
    texto = str(bloque)
    return Path(texto).stem or texto


def _muestras(resultado: dict) -> int | None:
    scores = resultado.get("scores")
    if isinstance(scores, dict):
        for valores in scores.values():
            if isinstance(valores, list) and valores:
                return len(valores)
    return None


def _variables_por_bloque(resultado: dict) -> dict[str, int]:
    loadings = resultado.get("loadings")
    conteo: dict[str, int] = {}
    if not isinstance(loadings, dict):
        return conteo
    for bloque, variables in loadings.items():
        if not isinstance(variables, list):
            continue
        identificadores = {
            variable.get("variable_id")
            for variable in variables
            if isinstance(variable, dict)
        }
        conteo[str(bloque)] = len(identificadores)
    return conteo


def _fecha(marca: Any) -> str:
    """Fecha (ISO) de una marca de tiempo, o la marca cruda."""
    if not marca:
        return ""
    try:
        return datetime.fromisoformat(str(marca).replace("Z", "+00:00")).strftime(
            "%Y-%m-%d"
        )
    except ValueError:
        return str(marca)


def _prefijo_de_componente(model_type: str) -> str:
    """El prefijo de los componentes, según el modelo.

    "PC" es la nomenclatura del PCA (RNF-U-3: la nomenclatura publicada no
    se traduce). Los demás modelos nombran sus ejes "comp", como hace
    mixOmics: en un sPLS-DA decir "PC1" sería incorrecto.
    """
    return "PC" if model_type == "PCA" else "Comp"


def _varianza_explicada(resultado: dict, idioma: str) -> str:
    """La varianza explicada, componente por componente (S6).

    Vacía cuando el modelo no la tiene (en un DIABLO es ``None`` por
    diseño): la ausencia esperada no se anuncia como si fuera una falta.
    """
    valores = resultado.get("explained_variance_ratio")
    if not isinstance(valores, list):
        return ""
    prefijo = _prefijo_de_componente(str(resultado.get("model_type") or ""))
    partes = [
        f"{prefijo}{indice} {_porcentaje(valor, 1, idioma)}"
        for indice, valor in enumerate(valores[:10], start=1)
    ]
    return " · ".join(partes)


def _correlacion_maxima(resultado: dict, idioma: str) -> str:
    """La correlación más alta entre bloques, con el par de bloques."""
    correlaciones = resultado.get("correlations")
    if not isinstance(correlaciones, dict):
        return ""
    mejor: tuple[str, float] | None = None
    for par, matriz in correlaciones.items():
        if not isinstance(matriz, list):
            continue
        for fila in matriz:
            if not isinstance(fila, list):
                continue
            for valor in fila:
                try:
                    numero = float(valor)
                except (TypeError, ValueError):
                    continue
                if mejor is None or abs(numero) > abs(mejor[1]):
                    mejor = (str(par), numero)
    if mejor is None:
        return ""
    return f"{_numero(mejor[1], 2, idioma)} ({_par_de_bloques(mejor[0])})"


def _par_de_bloques(par: Any) -> str:
    """El par de bloques de una correlación, sin la extensión del archivo."""
    return " | ".join(_nombre_bloque(parte) for parte in str(par).split("|"))


def _lista_biomarcadores(resultado: dict) -> list[dict]:
    biomarcadores = resultado.get("biomarkers")
    if not isinstance(biomarcadores, list):
        return []
    return [b for b in biomarcadores if isinstance(b, dict)]


def _biomarcadores_de_la_tabla(resultado: dict) -> list[dict]:
    """Los biomarcadores que van a la tabla: hasta 20 por bloque (L6).

    El corte es por bloque y por peso absoluto, no global: en un DIABLO con
    tres bloques el total es 60 filas, no 20.
    """
    marcadores = _lista_biomarcadores(resultado)
    if not marcadores:
        return []
    grupos: dict[str, list[dict]] = {}
    for marcador in marcadores:
        grupos.setdefault(str(marcador.get("block", "")), []).append(marcador)
    orden = [bloque for bloque in _bloques(resultado) if bloque in grupos]
    orden += [bloque for bloque in grupos if bloque not in orden]
    seleccion: list[dict] = []
    for bloque in orden:
        candidatos = sorted(
            grupos[bloque],
            key=lambda marcador: (
                -abs(_carga(marcador.get("loading"))),
                str(marcador.get("variable_id", "")),
                _entero(marcador.get("component")),
            ),
        )
        seleccion.extend(candidatos[:MAXIMO_POR_BLOQUE])
    return seleccion


def _top_biomarcadores(biomarcadores: list[dict], idioma: str, cuantos: int = 3) -> str:
    """Los biomarcadores de mayor peso absoluto, en texto."""
    ordenados = sorted(
        biomarcadores,
        key=lambda b: abs(_carga(b.get("loading"))),
        reverse=True,
    )
    partes = [
        f"{b.get('variable_id')} (loading {_numero(b.get('loading'), 3, idioma)})"
        for b in ordenados[:cuantos]
    ]
    return ", ".join(partes)


def _preprocesamiento(resultado: dict, idioma: str) -> str:
    """La receta de preprocesamiento efectivamente aplicada.

    Vacía cuando no hay pasos: RF-3 todavía no existe, así que la lista
    vacía es la norma y la fila no se imprime (D3).
    """
    pasos = _provenance(resultado).get("preprocessing")
    if not isinstance(pasos, list):
        pasos = _params(resultado).get("preprocessing")
    if not isinstance(pasos, list) or not pasos:
        return ""
    partes = []
    for paso in pasos:
        if not isinstance(paso, dict):
            partes.append(_formatear_valor(paso, idioma))
            continue
        operacion = str(paso.get("op", ""))
        parametros = paso.get("params")
        if isinstance(parametros, dict) and parametros:
            operacion += f" ({_formatear_valor(parametros, idioma)})"
        partes.append(operacion)
    return ", ".join(partes)


def _lista_bloques(resultado: dict) -> str:
    """Los bloques del análisis, sin extensión y uno por línea."""
    return "<br/>".join(_escapar(_nombre_bloque(b)) for b in _bloques(resultado))


def _tamanos_bloque(resultado: dict, idioma: str) -> str:
    """Tamaño de cada bloque: muestras × variables, uno por línea."""
    variables = _variables_por_bloque(resultado)
    if not variables:
        return etiqueta("sin_dato", idioma)
    muestras = _muestras(resultado)
    partes = []
    for bloque, cantidad in variables.items():
        filas = muestras if muestras is not None else 0
        partes.append(f"{_escapar(_nombre_bloque(bloque))} {filas} × {cantidad}")
    return "<br/>".join(partes)


# ---------------------------------------------------------------------------
# Secciones
# ---------------------------------------------------------------------------


def _definiciones(filas: list[tuple[str, str]], est: dict) -> Table:
    """Lista de definición: rótulo en negrita y valores alineados (S21).

    El valor ya viene como markup (puede llevar ``<br/>``); el rótulo se
    escapa porque sale del catálogo.
    """
    tabla = Table(
        [
            [
                Paragraph(_escapar(rotulo), est["rotulo"]),
                Paragraph(valor, est["valor"]),
            ]
            for rotulo, valor in filas
        ],
        colWidths=[ANCHO_ROTULO, ANCHO_CAJA - ANCHO_ROTULO],
    )
    tabla.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                # Sin esto reportlab fija la fuente de la celda en Helvetica
                # y el PDF empotra una fuente ajena a la familia (S3b).
                ("FONT", (0, 0), (-1, -1), FUENTE, 9),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 1),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return tabla


def _seccion(clave: str, idioma: str, est: dict) -> list:
    """Encabezado de sección con su regla de separación."""
    return [
        Paragraph(_escapar(etiqueta(clave, idioma)), est["seccion"]),
        HRFlowable(
            width="100%",
            thickness=0.6,
            color=COLOR_LINEA,
            spaceBefore=1,
            spaceAfter=8,
        ),
    ]


def _encabezado(resultado: dict, idioma: str, est: dict) -> list:
    """El encabezado compacto de la primera hoja (S2: no hay portada).

    Ocupa un espacio chico arriba y el resumen del pipeline sigue en la
    misma hoja. El identificador de la receta no se imprime: no le sirve a
    quien lee el reporte.
    """
    prov = _provenance(resultado)
    modelo = str(resultado.get("model_type") or etiqueta("sin_dato", idioma))
    version = str(prov.get("pythomics_version") or etiqueta("sin_dato", idioma))
    return [
        Paragraph("Pythomics", est["marca"]),
        Paragraph(_escapar(etiqueta("titulo", idioma)), est["titulo"]),
        Paragraph(_escapar(etiqueta("subtitulo", idioma)), est["subtitulo"]),
        _definiciones(
            [
                (
                    etiqueta("encabezado_modelo", idioma),
                    _escapar(modelo),
                ),
                (
                    etiqueta("encabezado_fecha", idioma),
                    _escapar(
                        _fecha(prov.get("created_at")) or etiqueta("sin_dato", idioma)
                    ),
                ),
                (
                    etiqueta("encabezado_version", idioma),
                    _escapar(version),
                ),
            ],
            est,
        ),
    ]


def _resumen(
    resultado: dict,
    idioma: str,
    est: dict,
    seleccion: Seleccion,
) -> tuple[list, int, list[str]]:
    """Resumen del pipeline y las figuras que se alcanzan a incluir."""
    story = _seccion("seccion_resumen", idioma, est)
    muestras = _muestras(resultado)
    variables = sum(_variables_por_bloque(resultado).values())
    filas: list[tuple[str, str]] = [
        (
            etiqueta("rotulo_bloques", idioma),
            _lista_bloques(resultado) or etiqueta("sin_dato", idioma),
        ),
        (
            etiqueta("rotulo_muestras", idioma),
            (
                _escapar(str(muestras))
                if muestras is not None
                else etiqueta("sin_dato", idioma)
            ),
        ),
        (
            etiqueta("rotulo_variables", idioma),
            _escapar(str(variables)) if variables else etiqueta("sin_dato", idioma),
        ),
        (etiqueta("rotulo_tamanos", idioma), _tamanos_bloque(resultado, idioma)),
    ]
    preprocesamiento = _preprocesamiento(resultado, idioma)
    if preprocesamiento:
        filas.append(
            (etiqueta("rotulo_preprocesamiento", idioma), _escapar(preprocesamiento))
        )
    varianza = _varianza_explicada(resultado, idioma)
    if varianza:
        filas.append((etiqueta("rotulo_varianza", idioma), _escapar(varianza)))
    filas.append(
        (
            etiqueta("rotulo_componentes", idioma),
            _escapar(str(resultado.get("n_components") or 0)),
        )
    )
    correlacion = _correlacion_maxima(resultado, idioma)
    if correlacion:
        filas.append(
            (etiqueta("rotulo_correlacion", idioma), _escapar(correlacion))
        )
    story.append(_definiciones(filas, est))

    entradas = list(seleccion.resumen) + list(seleccion.extras)
    if not entradas:
        story.append(
            Paragraph(_escapar(etiqueta("figuras_vacias", idioma)), est["cuerpo"])
        )
        return story, 0, []
    flowables, incluidas, ausentes = _figuras_de_seccion(entradas, idioma, est)
    story.extend(flowables)
    for truncada in seleccion.truncadas:
        story.append(Spacer(1, 4))
        story.append(
            Paragraph(
                _escapar(
                    etiqueta("figuras_truncadas", idioma).format(
                        rotulo=etiqueta(truncada.rotulo, idioma)
                        if truncada.rotulo
                        else truncada.clave,
                        mostradas=truncada.mostradas,
                        bloques=truncada.bloques,
                    )
                ),
                est["cuerpo"],
            )
        )
    return story, incluidas, ausentes


def _imagen_de_figura(ruta: Path, alto_maximo: float) -> Image | None:
    """La figura escalada a la caja de texto, o None si no se puede leer.

    Una figura casi cuadrada usa el ancho completo del texto y su alto sale
    de la proporción: es la que más gana con el ancho (S3).
    """
    try:
        ancho_px, alto_px = ImageReader(str(ruta)).getSize()
    except Exception:
        return None
    if not ancho_px or not alto_px:
        return None
    proporcion = ancho_px / alto_px
    if ASPECTO_CUADRADO[0] <= proporcion <= ASPECTO_CUADRADO[1]:
        escala = min(
            ANCHO_CAJA / ancho_px, ALTO_MAXIMO_FIGURA_AMPLIA / alto_px
        )
    else:
        escala = min(ANCHO_CAJA / ancho_px, alto_maximo / alto_px)
    return Image(str(ruta), width=ancho_px * escala, height=alto_px * escala)


def _recuadro_de_ausencia(figura: FiguraClave, idioma: str, est: dict) -> Table:
    """El recuadro visible que nombra la figura que falta (S8)."""
    rotulo = etiqueta(figura.rotulo, idioma) if figura.rotulo else figura.clave
    texto = etiqueta("figura_ausente", idioma).format(figura=rotulo)
    tabla = Table(
        [[Paragraph(_escapar(texto), est["ausencia"])]],
        colWidths=[ANCHO_CAJA],
    )
    tabla.setStyle(
        TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 0.6, COLOR_LINEA),
                ("BACKGROUND", (0, 0), (-1, -1), COLOR_FILA),
                ("FONT", (0, 0), (-1, -1), FUENTE, 9),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    return tabla


def _figuras_de_seccion(
    entradas: list[Entrada],
    idioma: str,
    est: dict,
) -> tuple[list, int, list[str]]:
    """Flowables de las figuras de una sección, con las ausentes anotadas."""
    flowables: list = []
    incluidas = 0
    ausentes: list[str] = []
    presentes = sum(1 for entrada in entradas if entrada.ruta is not None)
    alto_maximo = (
        ALTO_MAXIMO_FIGURA if presentes <= 1 else ALTO_MAXIMO_FIGURA_MULTIPLE
    )
    for entrada in entradas:
        if entrada.ruta is None:
            flowables.append(_recuadro_de_ausencia(entrada.figura, idioma, est))
            ausentes.append(entrada.figura.clave)
            continue
        imagen = _imagen_de_figura(entrada.ruta, alto_maximo)
        if imagen is None:
            flowables.append(_recuadro_de_ausencia(entrada.figura, idioma, est))
            ausentes.append(entrada.figura.clave)
            continue
        rotulo = (
            etiqueta(entrada.figura.rotulo, idioma) if entrada.figura.rotulo else None
        )
        pie = Paragraph(
            _escapar(pie_de_figura(rotulo, entrada.ruta, entrada.bloque or None)),
            est["pie"],
        )
        flowables.append(KeepTogether([imagen, pie]))
        incluidas += 1
    return flowables, incluidas, ausentes


def _tabla_biomarcadores(
    biomarcadores: list[dict],
    idioma: str,
    est: dict,
) -> list:
    """Tabla de biomarcadores, con el encabezado repetido al partir página."""
    con_estabilidad = any(
        biomarcador.get("stability") is not None for biomarcador in biomarcadores
    )
    if con_estabilidad:
        columnas = (
            "col_bloque",
            "col_componente",
            "col_variable",
            "col_loading",
            "col_estabilidad",
        )
        anchos = (0.20, 0.14, 0.30, 0.14, 0.22)
    else:
        # Sin una sola estabilidad, la columna es un pozo de guiones: no
        # informa nada y ocupa la quinta parte de la tabla (L5, defecto 2).
        columnas = ("col_bloque", "col_componente", "col_variable", "col_loading")
        anchos = (0.22, 0.16, 0.42, 0.20)
    filas = [
        [
            Paragraph(_escapar(etiqueta(clave, idioma)), est["celda_cabecera"])
            for clave in columnas
        ]
    ]
    for biomarcador in biomarcadores:
        fila = [
            Paragraph(
                _escapar(_nombre_bloque(biomarcador.get("block", ""))), est["celda"]
            ),
            Paragraph(_escapar(biomarcador.get("component", "")), est["celda"]),
            Paragraph(_escapar(biomarcador.get("variable_id", "")), est["celda"]),
            Paragraph(
                _escapar(_numero(biomarcador.get("loading"), 3, idioma)),
                est["celda"],
            ),
        ]
        if con_estabilidad:
            estabilidad = biomarcador.get("stability")
            fila.append(
                Paragraph(
                    _escapar(
                        _numero(estabilidad, 3, idioma)
                        if estabilidad is not None
                        else "—"
                    ),
                    est["celda"],
                )
            )
        filas.append(fila)
    tabla = Table(
        filas,
        repeatRows=1,
        colWidths=[ANCHO_CAJA * parte for parte in anchos],
    )
    tabla.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), COLOR_FILA),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("FONT", (0, 0), (-1, -1), FUENTE, 8),
                ("GRID", (0, 0), (-1, -1), 0.25, COLOR_LINEA),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, COLOR_FILA]),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    return [tabla]


def _biomarcadores(
    resultado: dict,
    idioma: str,
    est: dict,
    seleccion: Seleccion,
) -> tuple[list, int, list[str]]:
    """Sección de biomarcadores: el CIM arriba y la tabla de los más pesados."""
    story = _seccion("seccion_biomarcadores", idioma, est)
    flowables, incluidas, ausentes = _figuras_de_seccion(
        list(seleccion.biomarcadores), idioma, est
    )
    story.extend(flowables)
    marcadores = _lista_biomarcadores(resultado)
    if not marcadores:
        story.append(
            Paragraph(_escapar(etiqueta("biomarcadores_vacios", idioma)), est["cuerpo"])
        )
        return story, 0, ausentes
    mostrados = _biomarcadores_de_la_tabla(resultado)
    story.extend(_tabla_biomarcadores(mostrados, idioma, est))
    if len(mostrados) < len(marcadores):
        story.append(Spacer(1, 4))
        story.append(
            Paragraph(
                _escapar(
                    etiqueta("biomarcadores_corte", idioma).format(
                        mostrados=len(mostrados),
                        total=len(marcadores),
                        por_bloque=MAXIMO_POR_BLOQUE,
                    )
                ),
                est["pie"],
            )
        )
    return story, incluidas, ausentes


def _texto_deterministico(resultado: dict, idioma: str) -> list[str]:
    """Interpretación sin LLM: la misma para el mismo resultado."""
    biomarcadores = _lista_biomarcadores(resultado)
    muestras = _muestras(resultado)
    variables = sum(_variables_por_bloque(resultado).values())
    varianza = _varianza_explicada(resultado, idioma)
    correlacion = _correlacion_maxima(resultado, idioma)
    partes = [
        etiqueta("interpretacion_1", idioma).format(
            modelo=resultado.get("model_type") or "—",
            componentes=resultado.get("n_components") or 0,
            bloques=len(_bloques(resultado)),
            muestras=muestras if muestras is not None else 0,
            variables=variables,
        )
    ]
    if varianza:
        partes.append(etiqueta("interpretacion_2", idioma).format(varianza=varianza))
    if biomarcadores:
        partes.append(
            etiqueta("interpretacion_3", idioma).format(
                biomarcadores=len(biomarcadores)
            )
        )
        top = _top_biomarcadores(biomarcadores, idioma)
        if top:
            partes.append(etiqueta("interpretacion_4", idioma).format(top=top))
    if correlacion:
        partes.append(
            etiqueta("interpretacion_5", idioma).format(correlacion=correlacion)
        )
    partes.append(etiqueta("interpretacion_6", idioma))
    return partes


def _bloques_markdown(narrativa: str, est: dict) -> list:
    """Pinta el markdown del LLM con las primitivas de reportlab.

    El LLM escribe markdown (encabezados, negritas, viñetas): sin convertirlo
    el PDF sale con los asteriscos a la vista.
    """
    story: list = []
    for tipo, contenido, nivel in texto_modulo.bloques(narrativa):
        if tipo == texto_modulo.REGLA:
            story.append(HRFlowable(width="100%", thickness=0.5, color=COLOR_LINEA))
            continue
        if tipo == texto_modulo.TITULO:
            estilo = est["subtitulo"] if nivel <= 3 else est["subtitulo2"]
            story.append(Paragraph(contenido, estilo))
            continue
        if tipo == texto_modulo.VINETA:
            story.append(Paragraph(contenido, est["vineta"], bulletText="•"))
            continue
        if contenido:
            story.append(Paragraph(contenido, est["cuerpo"]))
    return story


def _interpretacion(
    resultado: dict,
    idioma: str,
    est: dict,
    narrativa: str | None,
) -> list:
    story = _seccion("seccion_interpretacion", idioma, est)
    if narrativa:
        # El descargo va antes de la narrativa: es la advertencia de que lo
        # que sigue lo escribió un modelo (RB-12). Sale de la app, no del
        # LLM: no depende de que el modelo lo cumpla.
        story.append(Paragraph(etiqueta("descargo_llm", idioma), est["descargo"]))
        story.extend(_bloques_markdown(narrativa, est))
        return story
    for texto in _texto_deterministico(resultado, idioma):
        story.append(Paragraph(_escapar(texto), est["cuerpo"]))
    return story


def _trazabilidad(resultado: dict, idioma: str, est: dict) -> list:
    prov = _provenance(resultado)
    story = _seccion("seccion_trazabilidad", idioma, est)

    versiones = [
        f"pythomics {prov.get('pythomics_version') or etiqueta('sin_dato', idioma)}"
    ]
    if prov.get("r_version"):
        versiones.append(f"R {prov['r_version']}")
    if prov.get("mixomics_version"):
        versiones.append(f"mixOmics {prov['mixomics_version']}")
    story.append(
        Paragraph(
            _campo(etiqueta("rotulo_versiones", idioma), " · ".join(versiones)),
            est["cuerpo"],
        )
    )
    story.append(
        Paragraph(
            _campo(etiqueta("rotulo_semilla", idioma), str(prov.get("seed", "—"))),
            est["cuerpo"],
        )
    )
    story.append(
        Paragraph(
            _campo(
                etiqueta("rotulo_dpi", idioma),
                f"{prov.get('figura_dpi', '—')} dpi",
            ),
            est["cuerpo"],
        )
    )
    if prov.get("created_at"):
        story.append(
            Paragraph(
                _campo(etiqueta("rotulo_fecha", idioma), str(prov["created_at"])),
                est["cuerpo"],
            )
        )

    story.append(Spacer(1, 6))
    story.append(
        Paragraph(
            _escapar(etiqueta("rotulo_parametros", idioma)), est["detalle_rotulo"]
        )
    )
    for clave, valor in _params(resultado).items():
        # Un parámetro nulo está en "sin dato" de nombre, no de valor: no es
        # una ausencia esperada del modelo (D3).
        texto = "—" if valor is None else _formatear_valor(valor, idioma)
        story.append(
            Paragraph(
                f"<b>{_escapar(clave)}:</b> {_escapar(texto)}",
                est["detalle"],
            )
        )

    story.append(Spacer(1, 6))
    story.append(
        Paragraph(_escapar(etiqueta("rotulo_paleta", idioma)), est["detalle_rotulo"])
    )
    paleta = prov.get("palette")
    if isinstance(paleta, dict) and paleta:
        for clave, valor in paleta.items():
            story.append(
                Paragraph(
                    f"<b>{_escapar(clave)}:</b> "
                    f"{_escapar(_formatear_valor(valor, idioma))}",
                    est["detalle"],
                )
            )
    else:
        story.append(
            Paragraph(_escapar(etiqueta("sin_dato", idioma)), est["detalle"])
        )
    return story


# ---------------------------------------------------------------------------
# Construcción del documento
# ---------------------------------------------------------------------------


def _pie(resultado: dict, idioma: str) -> Any:
    """Texto del pie: `Pythomics <versión> · seed <semilla> · pág N/M`."""
    prov = _provenance(resultado)
    version = str(prov.get("pythomics_version") or "—")
    semilla = str(prov.get("seed", "—"))

    def texto(numero: int, total: int) -> str:
        return (
            f"Pythomics {version} · seed {semilla} · "
            f"{etiqueta('pie_pagina', idioma)} {numero}/{total}"
        )

    return texto


def construir_pdf(
    *,
    resultado: dict,
    destino: Path,
    idioma: str = "es",
    figuras: dict[str, Path] | None = None,
    narrativa: str | None = None,
    nombre_dataset: str | None = None,
) -> dict[str, object]:
    """Genera el PDF del reporte y devuelve sus metadatos."""
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    # ``nombre_dataset`` se sigue aceptando (el backend lo resuelve), pero
    # el documento no lo imprime: el identificador de la receta no le sirve
    # a quien lee el reporte (S2).
    est = estilos()
    fuente, _ = registrar_fuentes()

    seleccion = seleccionar(resultado, figuras)
    resumen, incluidas, ausentes = _resumen(resultado, idioma, est, seleccion)
    story: list = []
    story.extend(_encabezado(resultado, idioma, est))
    story.extend(resumen)
    story.append(PageBreak())
    modelo = modelo_de(resultado)
    hay_biomarcadores = (
        modelo.supervisado if modelo else bool(_lista_biomarcadores(resultado))
    )
    if hay_biomarcadores:
        seccion, incluidas_bio, ausentes_bio = _biomarcadores(
            resultado, idioma, est, seleccion
        )
        story.extend(seccion)
        incluidas += incluidas_bio
        ausentes += ausentes_bio
    story.extend(_interpretacion(resultado, idioma, est, narrativa))
    story.append(PageBreak())
    story.extend(_trazabilidad(resultado, idioma, est))

    doc = BaseDocTemplate(
        str(destino),
        pagesize=A4,
        leftMargin=MARGEN_IZQUIERDO,
        rightMargin=MARGEN_DERECHO,
        topMargin=MARGEN_SUPERIOR,
        bottomMargin=MARGEN_INFERIOR,
        title=etiqueta("titulo", idioma),
        author="Pythomics",
        subject="Reporte de análisis multi-ómico",
        invariant=1,
        # Sin esto el lienzo arranca en Helvetica y el PDF empotra además
        # una fuente ajena a la familia del documento (S3b).
        initialFontName=fuente,
    )
    marco = Frame(
        MARGEN_IZQUIERDO,
        MARGEN_INFERIOR,
        ANCHO_CAJA,
        A4[1] - MARGEN_SUPERIOR - MARGEN_INFERIOR,
        id="cuerpo",
    )
    doc.addPageTemplates([PageTemplate(id="reporte", frames=[marco])])

    canvases: list[CanvasConPie] = []

    def maker(*args: object, **kwargs: object) -> CanvasConPie:
        lienzo = CanvasConPie(
            *args,
            pie_texto=_pie(resultado, idioma),
            fuente=fuente,
            **kwargs,
        )
        canvases.append(lienzo)
        return lienzo

    doc.build(story, canvasmaker=maker)
    paginas = canvases[0].total_paginas if canvases else 0
    return {
        "destino": str(destino),
        "paginas": paginas,
        "figuras_incluidas": incluidas,
        "figuras_ausentes": ausentes,
        "figuras_truncadas": [
            {
                "clave": truncada.clave,
                "bloques": truncada.bloques,
                "mostradas": truncada.mostradas,
            }
            for truncada in seleccion.truncadas
        ],
    }
