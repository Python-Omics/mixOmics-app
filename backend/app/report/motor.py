"""Motor del reporte PDF (S1-S8).

Arma el documento ejecutivo: portada, resumen del pipeline con las figuras
clave, biomarcadores en tabla, interpretación y trazabilidad. Todo lo que se
imprime sale del resultado del análisis: no hay narrativas ni decisiones del
motor.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.lib.utils import ImageReader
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
    COLOR_CABECERA,
    COLOR_FILA,
    COLOR_LINEA,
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

#: Reparto vertical de la portada: la marca y el título arriba, el bloque de
#: la regla de color y los datos anclado al pie de la hoja (P1). El aire del
#: medio es el de la portada; lo que no puede quedar es un hueco entre la
#: regla y los datos.
ESPACIO_PORTADA_REGLA = 2.4 * cm
ESPACIO_PORTADA_DATOS = 0.8 * cm

#: Alto máximo de una figura cuando la sección trae más de una: dos sample
#: plots tienen que caber en la misma hoja del resumen.
ALTO_MAXIMO_FIGURA_MULTIPLE = 6.5 * cm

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


def _campo_lista(rotulo: str, valor: str) -> str:
    """Markup de un campo cuyo valor ya viene con marca (lista vertical)."""
    return f"<b>{_escapar(rotulo)}:</b> {valor}"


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


def _nombre_dataset(resultado: dict) -> str:
    """Nombre del dataset analizado, si el resultado lo trae."""
    for fuente in (resultado, _provenance(resultado), _params(resultado)):
        if not isinstance(fuente, dict):
            continue
        for clave in ("dataset_name", "dataset_id", "nombre_dataset"):
            valor = fuente.get(clave)
            if valor:
                return str(valor)
    return ""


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


def _varianza_explicada(resultado: dict, idioma: str) -> str:
    """La varianza explicada, componente por componente (S6).

    Vacía cuando el modelo no la tiene (en un DIABLO es ``None`` por
    diseño): la ausencia esperada no se anuncia como si fuera una falta.
    """
    valores = resultado.get("explained_variance_ratio")
    if not isinstance(valores, list):
        return ""
    partes = [
        f"PC{indice} {_porcentaje(valor, 1, idioma)}"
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


def _colores_de_paleta(resultado: dict) -> list[str]:
    """Los colores de la receta, en el orden de los bloques."""
    paleta = _provenance(resultado).get("palette")
    if not isinstance(paleta, dict):
        return []
    crudos = paleta.get("block_colors")
    if not isinstance(crudos, dict):
        crudos = paleta.get("blocks")
    colores: list[str] = []
    if isinstance(crudos, dict):
        for bloque in _bloques(resultado):
            valor = crudos.get(bloque)
            if valor is None:
                valor = crudos.get(_nombre_bloque(bloque))
            if isinstance(valor, str) and valor.startswith("#"):
                colores.append(valor)
    if not colores:
        grupos = paleta.get("group_colors")
        if isinstance(grupos, dict):
            colores = [
                valor
                for valor in grupos.values()
                if isinstance(valor, str) and valor.startswith("#")
            ]
    return colores


def _regla_de_paleta(resultado: dict) -> Table | None:
    """La regla de colores de la receta: el ancla visual de la portada."""
    colores = _colores_de_paleta(resultado)
    if not colores:
        return None
    tabla = Table(
        [["" for _ in colores]],
        colWidths=[ANCHO_CAJA / len(colores)] * len(colores),
        rowHeights=[0.32 * cm],
    )
    estilo = [
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]
    for indice, color in enumerate(colores):
        estilo.append(
            ("BACKGROUND", (indice, 0), (indice, 0), colors.HexColor(color))
        )
    tabla.setStyle(TableStyle(estilo))
    return tabla


# ---------------------------------------------------------------------------
# Secciones
# ---------------------------------------------------------------------------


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


def _portada(resultado: dict, idioma: str, est: dict) -> list:
    """La portada: marca, título, línea de RB-9, regla de color y datos."""
    prov = _provenance(resultado)
    modelo = str(resultado.get("model_type") or etiqueta("sin_dato", idioma))
    cabecera = [
        Paragraph("Pythomics", est["marca"]),
        Spacer(1, 10),
        Paragraph(_escapar(etiqueta("titulo", idioma)), est["titulo"]),
        Paragraph(_escapar(etiqueta("subtitulo", idioma)), est["subtitulo"]),
    ]
    pie: list = []
    regla = _regla_de_paleta(resultado)
    if regla is not None:
        pie.append(regla)
        pie.append(Spacer(1, ESPACIO_PORTADA_DATOS))
    pie.append(
        Paragraph(
            _campo(
                etiqueta("portada_dataset", idioma),
                _dataset_de_portada(resultado, idioma),
            ),
            est["cuerpo"],
        )
    )
    pie.append(
        Paragraph(_campo(etiqueta("portada_modelo", idioma), modelo), est["cuerpo"])
    )
    pie.append(
        Paragraph(
            _campo(
                etiqueta("portada_fecha", idioma),
                _fecha(prov.get("created_at")) or etiqueta("sin_dato", idioma),
            ),
            est["cuerpo"],
        )
    )
    pie.append(
        Paragraph(
            _campo(
                etiqueta("portada_version", idioma),
                str(prov.get("pythomics_version") or etiqueta("sin_dato", idioma)),
            ),
            est["cuerpo"],
        )
    )
    return cabecera + [Spacer(1, ESPACIO_PORTADA_REGLA)] + pie


def _dataset_de_portada(resultado: dict, idioma: str) -> str:
    """El dataset del análisis; si no tiene nombre, cuántos bloques tiene."""
    nombre = _nombre_dataset(resultado)
    if nombre:
        return nombre
    bloques = len(_bloques(resultado))
    if bloques == 1:
        return etiqueta("portada_bloque", idioma)
    return etiqueta("portada_bloques", idioma).format(n=bloques)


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
    story.append(
        Paragraph(
            _campo_lista(
                etiqueta("rotulo_bloques", idioma),
                _lista_bloques(resultado) or etiqueta("sin_dato", idioma),
            ),
            est["cuerpo"],
        )
    )
    story.append(
        Paragraph(
            _campo(
                etiqueta("rotulo_muestras", idioma),
                str(muestras) if muestras is not None else etiqueta("sin_dato", idioma),
            ),
            est["cuerpo"],
        )
    )
    story.append(
        Paragraph(
            _campo(
                etiqueta("rotulo_variables", idioma),
                str(variables) if variables else etiqueta("sin_dato", idioma),
            ),
            est["cuerpo"],
        )
    )
    story.append(
        Paragraph(
            _campo_lista(
                etiqueta("rotulo_tamanos", idioma),
                _tamanos_bloque(resultado, idioma),
            ),
            est["cuerpo"],
        )
    )
    preprocesamiento = _preprocesamiento(resultado, idioma)
    if preprocesamiento:
        story.append(
            Paragraph(
                _campo(etiqueta("rotulo_preprocesamiento", idioma), preprocesamiento),
                est["cuerpo"],
            )
        )
    varianza = _varianza_explicada(resultado, idioma)
    if varianza:
        story.append(
            Paragraph(
                _campo(etiqueta("rotulo_varianza", idioma), varianza),
                est["cuerpo"],
            )
        )
    story.append(
        Paragraph(
            _campo(
                etiqueta("rotulo_componentes", idioma),
                str(resultado.get("n_components") or 0),
            ),
            est["cuerpo"],
        )
    )
    correlacion = _correlacion_maxima(resultado, idioma)
    if correlacion:
        story.append(
            Paragraph(
                _campo(etiqueta("rotulo_correlacion", idioma), correlacion),
                est["cuerpo"],
            )
        )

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
    """La figura escalada a la caja de texto, o None si no se puede leer."""
    try:
        ancho_px, alto_px = ImageReader(str(ruta)).getSize()
    except Exception:
        return None
    if not ancho_px or not alto_px:
        return None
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
                ("BACKGROUND", (0, 0), (-1, 0), COLOR_CABECERA),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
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


def _interpretacion(
    resultado: dict,
    idioma: str,
    est: dict,
    narrativa: str | None,
) -> list:
    story = _seccion("seccion_interpretacion", idioma, est)
    if narrativa:
        for parrafo in str(narrativa).split("\n"):
            if parrafo.strip():
                story.append(Paragraph(_escapar(parrafo.strip()), est["cuerpo"]))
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
        Paragraph(_escapar(etiqueta("rotulo_archivos", idioma)), est["detalle_rotulo"])
    )
    archivos = prov.get("data_files")
    if isinstance(archivos, list) and archivos:
        for archivo in archivos:
            if not isinstance(archivo, dict):
                continue
            story.append(
                Paragraph(
                    f"<b>{_escapar(archivo.get('name', ''))}</b> "
                    f"({_escapar(archivo.get('role', ''))}) · "
                    f"{_escapar(archivo.get('sha256', ''))} · "
                    f"{_escapar(archivo.get('size_bytes', ''))} B",
                    est["detalle"],
                )
            )
    else:
        story.append(
            Paragraph(_escapar(etiqueta("sin_dato", idioma)), est["detalle"])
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
    if nombre_dataset:
        # El nombre real de la receta lo resuelve el backend: el motor solo
        # lo usa si viene (sin él, la portada cae en el conteo de bloques).
        resultado = {**resultado, "dataset_name": nombre_dataset}
    est = estilos()
    fuente, _ = registrar_fuentes()

    seleccion = seleccionar(resultado, figuras)
    resumen, incluidas, ausentes = _resumen(resultado, idioma, est, seleccion)
    story: list = []
    story.extend(_portada(resultado, idioma, est))
    story.append(PageBreak())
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
            *args, pie_texto=_pie(resultado, idioma), fuente=fuente, **kwargs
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
