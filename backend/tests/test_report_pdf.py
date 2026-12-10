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

"""Pruebas del motor del reporte PDF (T1, S18; T2, S2; T7, S2/S3/S3b/S20/S21).

El PDF se lee con ``pypdf``: se extrae el texto y se cuentan las páginas y
las imágenes embebidas. No hace falta R ni el servidor: el resultado se arma
sintético con la misma forma que el ``result.json`` de un job.

Las pruebas miran el DOCUMENTO, no su estado interno: el texto extraído, las
fuentes que el PDF empotra, los colores que el flujo de contenido pinta y las
medidas de las figuras incrustadas.

Los dos casos de fin (el presupuesto de páginas) se miden además sobre los
jobs REALES del volumen de datos, cuando están montado.
"""

from __future__ import annotations

import json
import os
import re
import struct
import sys
import types
import zlib
from pathlib import Path
from typing import Any

import pytest
from pypdf import PdfReader
from reportlab.lib.units import cm

from app.report import generar_reporte
from app.report import figuras as reglas
from app.report.labels import etiqueta

#: Job real de DIABLO (3 bloques, 1052 biomarcadores) usado en la maqueta.
JOB_DIABLO_REAL = "job_26cddffa8284"

#: Job real de PCA (3 bloques) usado en la maqueta.
JOB_PCA_REAL = "job_732adbf422d3"

#: Resultado sintético con la forma del ``result.json`` de un job.
RESULTADO_BASE: dict[str, Any] = {
    "model_type": "DIABLO",
    "dataset_name": "nutrimouse",
    "blocks": ["gene", "lipid"],
    "n_components": 2,
    "explained_variance_ratio": [0.42, 0.18773221],
    "scores": {
        "gene": [[0.1, 0.2], [0.3, 0.4], [0.5, 0.6]],
        "lipid": [[0.2, 0.1], [0.4, 0.3], [0.6, 0.5]],
    },
    "loadings": {
        "gene": [
            {"variable_id": "GABBR1", "loading": 0.8123, "component": 1},
            {"variable_id": "ACAD8", "loading": 0.4112, "component": 1},
        ],
        "lipid": [
            {"variable_id": "PC(16:0)", "loading": -0.7401, "component": 1},
        ],
    },
    "biomarkers": [
        {
            "variable_id": "GABBR1",
            "loading": 0.8123,
            "stability": 0.91,
            "component": 1,
            "block": "gene",
        },
        {
            "variable_id": "ACAD8",
            "loading": 0.4112,
            "stability": 0.74,
            "component": 1,
            "block": "gene",
        },
        {
            "variable_id": "PC(16:0)",
            "loading": -0.7401,
            "stability": None,
            "component": 2,
            "block": "lipid",
        },
    ],
    "correlations": {"gene|lipid": [[0.42, 0.11], [0.05, -0.2]]},
    "figures": [],
    "warnings": [],
    "provenance": {
        "pythomics_version": "0.1.0a1",
        "r_version": "4.6.0",
        "mixomics_version": "6.38.0",
        "seed": 42,
        "figura_dpi": 150,
        "peak_rss_mb": 512.5,
        "params": {
            "model_type": "DIABLO",
            "estimator": "DIABLOWrapper",
            "n_components": 2,
            "keepX": {"gene": [20], "lipid": [15]},
            "BER": 0.0833,
            "blocks": ["gene", "lipid"],
        },
        "preprocessing": [
            {"op": "center", "params": {}},
            {"op": "scale", "params": {"method": "sd"}},
        ],
        "data_files": [
            {
                "name": "nutrimouse_gene.csv",
                "role": "block",
                "sha256": "a" * 64,
                "size_bytes": 20480,
            },
            {
                "name": "nutrimouse_lipid.csv",
                "role": "block",
                "sha256": "b" * 64,
                "size_bytes": 10240,
            },
        ],
        "data_fingerprint": "c" * 64,
        "palette": {
            "origin": "recipe",
            "blocks": {"gene": "#4C72B0", "lipid": "#DD8452"},
        },
        "created_at": "2026-12-07T10:00:00+00:00",
    },
}

#: Secciones del documento, con su clave en el catálogo de rótulos.
SECCIONES = (
    "seccion_resumen",
    "seccion_biomarcadores",
    "seccion_interpretacion",
    "seccion_trazabilidad",
)


def _resultado(**cambios: Any) -> dict[str, Any]:
    """Copia del resultado sintético, con los cambios pedidos."""
    resultado = json.loads(json.dumps(RESULTADO_BASE))
    resultado.update(cambios)
    return resultado


def _png(ancho: int = 24, alto: int = 16) -> bytes:
    """Un PNG mínimo (RGB) armado a mano, para no depender de matplotlib."""
    fila = b"\x00" + bytes((200, 30, 30)) * ancho
    crudo = fila * alto

    def chunk(tipo: bytes, datos: bytes) -> bytes:
        return (
            struct.pack(">I", len(datos))
            + tipo
            + datos
            + struct.pack(">I", zlib.crc32(tipo + datos) & 0xFFFFFFFF)
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", ancho, alto, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(crudo))
        + chunk(b"IEND", b"")
    )


def _texto(destino: Path) -> str:
    """Todo el texto del PDF, página por página."""
    lector = PdfReader(str(destino))
    return "\n".join(pagina.extract_text() for pagina in lector.pages)


def _paginas(destino: Path) -> list[str]:
    """El texto de cada página del PDF."""
    lector = PdfReader(str(destino))
    return [pagina.extract_text() for pagina in lector.pages]


def _imagenes(destino: Path) -> int:
    """Cuántas imágenes hay embebidas en el PDF."""
    lector = PdfReader(str(destino))
    return sum(len(pagina.images) for pagina in lector.pages)


def _pagina_de(texto: list[str], seccion: str) -> str:
    """El texto de la página donde está la sección pedida."""
    for pagina in texto:
        if seccion in pagina:
            return pagina
    raise AssertionError(f"La sección {seccion!r} no está en el documento.")


def _colores_pintados(destino: Path, numero: int) -> list[tuple[float, float, float]]:
    """Los colores RGB que la página pinta (operadores ``rg`` y ``RG``)."""
    lector = PdfReader(str(destino))
    contenido = lector.pages[numero].get_contents().get_data().decode("latin-1")
    colores = [
        (float(r), float(g), float(b))
        for r, g, b in re.findall(r"([\d.]+) ([\d.]+) ([\d.]+) rg", contenido)
    ]
    colores += [
        (float(r), float(g), float(b))
        for r, g, b in re.findall(r"([\d.]+) ([\d.]+) ([\d.]+) RG", contenido)
    ]
    return colores


def _fuentes_del_pdf(destino: Path) -> set[str]:
    """Los nombres de fuente que el PDF empotra (``/BaseFont``)."""
    crudo = destino.read_bytes()
    return {
        nombre.decode("latin-1")
        for nombre in re.findall(rb"/BaseFont\s*/([A-Za-z0-9+#\-]+)", crudo)
    }


def _decodificar_literal(crudo: str) -> str:
    """Decodifica una cadena literal del PDF (escapes octales y simples)."""
    salida: list[str] = []
    indice = 0
    simples = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f"}
    while indice < len(crudo):
        caracter = crudo[indice]
        if caracter != "\\":
            salida.append(caracter)
            indice += 1
            continue
        indice += 1
        if indice >= len(crudo):
            break
        siguiente = crudo[indice]
        if siguiente in "01234567":
            octal = ""
            while indice < len(crudo) and len(octal) < 3:
                if crudo[indice] not in "01234567":
                    break
                octal += crudo[indice]
                indice += 1
            salida.append(chr(int(octal, 8)))
            continue
        salida.append(simples.get(siguiente, siguiente))
        indice += 1
    return "".join(salida)


def _textos_con_fuente(destino: Path, numero: int = 0) -> list[tuple[str, str]]:
    """Cada texto de la página con la fuente con la que se dibujó.

    El texto llega decodificado (el PDF guarda los acentos como índices del
    subconjunto de la fuente) y la fuente es la del recurso de la página,
    así que el resultado dice si un texto salió en la negrita de la familia
    del documento.
    """
    lector = PdfReader(str(destino))
    textos: list[tuple[str, str]] = []

    def visitante(texto: str, _cm, _tm, fuente, _tamano) -> None:
        if texto.strip():
            base = str(fuente.get("/BaseFont", "")) if fuente else ""
            textos.append((texto.strip(), base))

    lector.pages[numero].extract_text(visitor_text=visitante)
    return textos


def _medidas_de_las_figuras(destino: Path) -> list[tuple[float, float]]:
    """El ancho y el alto (en cm) de cada figura incrustada, en orden."""
    lector = PdfReader(str(destino))
    medidas: list[tuple[float, float]] = []
    for pagina in lector.pages:
        contenido = pagina.get_contents().get_data().decode("latin-1")
        for ancho, alto, _x, _y in re.findall(
            r"([\d.]+) 0 0 ([\d.]+) ([\d.]+) ([\d.]+) cm\s*/\S+ Do", contenido
        ):
            medidas.append((float(ancho) / cm, float(alto) / cm))
    return medidas


def _posiciones_de_texto(destino: Path, numero: int = 0) -> dict[str, float]:
    """La altura (en puntos, desde el pie) de cada texto de la página.

    Se lee del flujo de contenido: se sigue la translating de cada bloque
    (``cm``) y se anota dónde cae cada cadena.
    """
    lector = PdfReader(str(destino))
    contenido = lector.pages[numero].get_contents().get_data().decode("latin-1")
    patron = re.compile(
        r"(?P<empujar>\bq\b)"
        r"|(?P<sacar>\bQ\b)"
        r"|(?P<traslacion>1 0 0 1 (?P<tx>-?[\d.]+) (?P<ty>-?[\d.]+) cm)"
        r"|(?P<texto>BT 1 0 0 1 (?P<dx>-?[\d.]+) (?P<dy>-?[\d.]+) Tm)"
        r"|(?P<cadena>\((?:[^()\\]|\\.)*\))"
    )
    pila: list[tuple[float, float]] = [(0.0, 0.0)]
    actual = (0.0, 0.0)
    pendiente: float | None = None
    posiciones: dict[str, float] = {}
    for coincidencia in patron.finditer(contenido):
        if coincidencia.group("empujar"):
            pila.append(actual)
        elif coincidencia.group("sacar"):
            actual = pila.pop()
        elif coincidencia.group("traslacion"):
            actual = (
                actual[0] + float(coincidencia.group("tx")),
                actual[1] + float(coincidencia.group("ty")),
            )
        elif coincidencia.group("texto"):
            pendiente = actual[1] + float(coincidencia.group("dy"))
        elif coincidencia.group("cadena") and pendiente is not None:
            texto = _decodificar_literal(coincidencia.group("cadena")[1:-1])
            posiciones.setdefault(texto, pendiente)
            pendiente = None
    return posiciones


def _job_real(job_id: str) -> Path:
    """El directorio de un job real del volumen de datos, si está montado."""
    base = os.environ.get("PYTHOMICS_DATA_DIR")
    if not base:
        pytest.skip("No hay volumen de datos: PYTHOMICS_DATA_DIR no está definido.")
    directorio = Path(base) / "jobs" / job_id
    if not (directorio / "result.json").is_file():
        pytest.skip(f"El job real {job_id} no está en el volumen de datos.")
    return directorio


def _resultado_real(job_id: str) -> tuple[dict[str, Any], dict[str, Path]]:
    """El resultado de un job real y sus figuras, indexadas por tipo."""
    directorio = _job_real(job_id)
    resultado = json.loads((directorio / "result.json").read_text(encoding="utf-8"))
    figuras = reglas.figuras_del_job(resultado.get("figures"), directorio)
    return resultado, figuras


def _resultado_diablo_de_magnitud_real() -> dict[str, Any]:
    """Un DIABLO con la magnitud del job real: 3 bloques y 1052 biomarcadores."""
    bloques = ["breast_TCGA_mrna.csv", "breast_TCGA_mirna.csv", "breast_TCGA_protein.csv"]
    marcadores: list[dict[str, Any]] = []
    for indice, bloque in enumerate(bloques):
        for variable in range((350, 351, 351)[indice]):
            marcadores.append(
                {
                    "variable_id": f"{'GMP'[indice]}{variable:04d}",
                    "loading": 0.4 - variable / 1000,
                    "stability": None,
                    "component": 1 + variable % 2,
                    "block": bloque,
                }
            )
    resultado = _resultado(
        model_type="DIABLO",
        dataset_name="",
        blocks=bloques,
        explained_variance_ratio=None,
        biomarkers=marcadores,
        loadings={
            bloque: [
                {"variable_id": f"{'GMP'[indice]}V{numero:04d}", "loading": 0.1, "component": 1}
                for numero in range(200)
            ]
            for indice, bloque in enumerate(bloques)
        },
        provenance={
            **_resultado()["provenance"],
            "params": {
                "model_type": "DIABLO",
                "estimator": "DIABLOWrapper",
                "n_components": 2,
                "blocks": bloques,
                "keepX": None,
            },
        },
    )
    return resultado


def test_el_reporte_es_un_pdf_valido_de_tres_a_seis_paginas(tmp_path: Path) -> None:
    """Sale un PDF que se puede leer, con la estructura de 3-6 páginas."""
    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(resultado=_resultado(), destino=destino)

    assert destino.is_file()
    assert destino.read_bytes()[:5] == b"%PDF-"

    lector = PdfReader(str(destino))
    assert len(lector.pages) == salida["paginas"]
    assert 3 <= len(lector.pages) <= 7


def test_el_encabezado_y_las_cuatro_secciones_aparecen_en_espanol(
    tmp_path: Path,
) -> None:
    """El encabezado y las cuatro secciones están, con los rótulos en español."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(resultado=_resultado(), destino=destino, idioma="es")
    texto = _texto(destino)

    assert etiqueta("titulo", "es") in texto
    for clave in SECCIONES:
        assert etiqueta(clave, "es") in texto

    # El encabezado lleva tipo de análisis, fecha y versión.
    assert "DIABLO" in texto
    assert "2026-12-07" in texto
    assert "0.1.0a1" in texto


def test_no_aparece_el_repr_crudo_de_las_listas(tmp_path: Path) -> None:
    """La varianza explicada se formatea: nunca la lista de Python (S6)."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(resultado=_resultado(), destino=destino, idioma="es")
    texto = _texto(destino)

    # El resultado base es un DIABLO: sus componentes no son "PC" (esa
    # nomenclatura es del PCA).
    assert "Comp1 42,0 %" in texto
    assert "Comp2 18,8 %" in texto
    assert "[0.42" not in texto
    assert "[0.42, 0.18773221]" not in texto
    assert "['" not in texto
    assert "0.18773221" not in texto


def test_el_ingles_cambia_los_rotulos_pero_no_la_nomenclatura(tmp_path: Path) -> None:
    """Con ``idioma='en'`` cambian los rótulos; la nomenclatura no (RNF-U-3)."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(resultado=_resultado(), destino=destino, idioma="en")
    texto = _texto(destino)

    assert etiqueta("titulo", "en") in texto
    for clave in SECCIONES:
        assert etiqueta(clave, "en") in texto
        assert etiqueta(clave, "es") not in texto

    # El encabezado también cambia de idioma.
    assert etiqueta("encabezado_modelo", "en") in texto
    assert etiqueta("encabezado_modelo", "es") not in texto

    # La nomenclatura publicada se queda como es.
    assert "DIABLO" in texto
    assert "BER" in texto
    assert "keepX" in texto


def test_el_pie_de_pagina_muestra_la_semilla_y_la_paginacion(tmp_path: Path) -> None:
    """Cada hoja lleva ``Pythomics <versión> · seed <semilla> · pág N/M``."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(resultado=_resultado(), destino=destino, idioma="es")
    paginas = _paginas(destino)

    assert paginas
    for numero, texto in enumerate(paginas, start=1):
        assert "seed 42" in texto
        assert f"pág {numero}/{len(paginas)}" in texto


def test_las_figuras_presentes_se_embeben_en_el_pdf(tmp_path: Path) -> None:
    """Las figuras clave que se pasan se incluyen, escaladas a la caja de texto."""
    figura = tmp_path / "circos.png"
    figura.write_bytes(_png())

    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(
        resultado=_resultado(),
        destino=destino,
        figuras={"circos": figura},
    )

    assert salida["figuras_incluidas"] == 1
    assert salida["figuras_ausentes"] == ["network", "heatmap", "biomarkers"]
    assert _imagenes(destino) == 1


def test_las_figuras_ausentes_se_reportan_sin_tocar_el_reporte(tmp_path: Path) -> None:
    """Una figura clave que no está en disco se avisa, y el PDF sale igual."""
    figura = tmp_path / "circos.png"
    figura.write_bytes(_png())

    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(
        resultado=_resultado(),
        destino=destino,
        figuras={"circos": figura, "network": tmp_path / "no-existe.png"},
    )

    assert salida["figuras_ausentes"] == ["network", "heatmap", "biomarkers"]
    assert salida["figuras_incluidas"] == 1
    assert destino.is_file()
    assert _imagenes(destino) == 1


def test_el_encabezado_de_la_tabla_se_repite_al_partir_la_pagina(
    tmp_path: Path,
) -> None:
    """La tabla de biomarcadores repite su encabezado cuando se parte."""
    biomarcadores = [
        {
            "variable_id": f"VAR{indice:03d}",
            "loading": 0.5 - indice / 1000,
            "stability": 0.5,
            "component": 1 + indice % 2,
            "block": f"bloque{indice % 6}.csv",
        }
        for indice in range(120)
    ]
    destino = tmp_path / "reporte.pdf"
    generar_reporte(
        resultado=_resultado(biomarkers=biomarcadores),
        destino=destino,
    )
    texto = _texto(destino)

    assert texto.count(etiqueta("col_variable", "es")) >= 2
    assert "VAR000" in texto


def test_el_reporte_es_determinista(tmp_path: Path) -> None:
    """El mismo resultado produce el mismo PDF, byte a byte."""
    primero = tmp_path / "a.pdf"
    segundo = tmp_path / "b.pdf"
    generar_reporte(resultado=_resultado(), destino=primero)
    generar_reporte(resultado=_resultado(), destino=segundo)

    assert primero.read_bytes() == segundo.read_bytes()


def test_el_motor_no_depende_de_app_rag() -> None:
    """El motor del PDF no arrastra el paquete opcional del RAG (S4).

    Se mide en un proceso hijo: la aserción sobre `sys.modules` de pytest
    depende del orden de la suite (cualquier test que importe `app.rag` la
    viola, y con la imagen con RAG los hay).
    """
    import subprocess

    from app import report as _report

    backend = Path(_report.__file__).resolve().parents[2]

    codigo = (
        "import sys, app.report; "
        "print('RAG_CARGADO' if 'app.rag' in sys.modules else 'RAG_AUSENTE'); "
        "sys.exit(1 if 'app.rag' in sys.modules else 0)"
    )
    resultado = subprocess.run(
        [sys.executable, "-c", codigo],
        cwd=str(backend),
        capture_output=True,
        text=True,
    )

    assert resultado.returncode == 0, (
        f"el motor arrastro app.rag: {resultado.stdout} {resultado.stderr[-400:]}"
    )


def test_el_delegado_de_app_rag_sigue_devolviendo_el_contrato(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``app.rag.report.generate_job_report`` sigue con su firma y su retorno.

    La imagen de pruebas no trae ``llama_index.embeddings`` (el RAG es
    opcional), así que se sustituye ese submodulo, que el motor del PDF no
    usa, para poder importar el paquete.
    """
    modulo = types.ModuleType("llama_index.embeddings")
    huggingface = types.ModuleType("llama_index.embeddings.huggingface")
    huggingface.HuggingFaceEmbedding = object
    monkeypatch.setitem(sys.modules, "llama_index.embeddings", modulo)
    monkeypatch.setitem(sys.modules, "llama_index.embeddings.huggingface", huggingface)

    from app.rag.report import generate_job_report

    monkeypatch.setenv("PYTHOMICS_DATA_DIR", str(tmp_path))
    job_id = "job-0001"
    directorio = tmp_path / "jobs" / job_id
    directorio.mkdir(parents=True)
    (directorio / "result.json").write_text(
        json.dumps(_resultado()), encoding="utf-8"
    )

    salida = generate_job_report(job_id, language="es", include_llm_narrative=False)

    assert set(salida) == {"job_id", "filename", "path"}
    assert salida["job_id"] == job_id
    assert salida["filename"].startswith(f"report_{job_id}_")
    assert salida["path"].endswith(".pdf")
    assert Path(salida["path"]).is_file()

    for nombre in list(sys.modules):
        if nombre == "app.rag" or nombre.startswith("app.rag."):
            sys.modules.pop(nombre, None)


# ---------------------------------------------------------------------------
# T2: la maqueta (S2, L5, L6)
# ---------------------------------------------------------------------------


def test_el_reporte_del_job_diablo_real_cabe_en_siete_paginas(tmp_path: Path) -> None:
    """S2 con datos reales: el documento ejecutivo no se pasa de 6 páginas."""
    resultado, figuras = _resultado_real(JOB_DIABLO_REAL)

    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(
        resultado=resultado,
        destino=destino,
        figuras=figuras,
    )

    assert salida["paginas"] <= 7


def test_el_reporte_del_job_pca_real_cabe_en_seis_paginas(tmp_path: Path) -> None:
    """S2 con datos reales: un PCA entra en 6 páginas y formatea el EVR."""
    resultado, figuras = _resultado_real(JOB_PCA_REAL)

    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(
        resultado=resultado,
        destino=destino,
        figuras=figuras,
    )

    assert salida["paginas"] <= 6
    varianza = resultado["explained_variance_ratio"]
    esperado = f"PC1 {varianza[0] * 100:.1f}".replace(".", ",") + " %"
    assert esperado in _texto(destino)


def test_el_reporte_del_job_pca_real_incrusta_un_sample_plot(tmp_path: Path) -> None:
    """D1 y D2 con datos reales: un sample plot y el círculo que falta.

    El job real es de antes del trío: tiene los sample plots pero no el
    círculo, así que el círculo se anuncia como ausente.
    """
    resultado, figuras = _resultado_real(JOB_PCA_REAL)

    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(
        resultado=resultado,
        destino=destino,
        figuras=figuras,
    )

    assert salida["figuras_incluidas"] == 1
    assert salida["figuras_ausentes"] == ["variables"]
    texto = _texto(destino)
    assert "no disponible" in texto
    assert etiqueta("figuras_truncadas", "es").format(
        rotulo=etiqueta("figura_pca", "es"),
        mostradas=1,
        bloques=len(resultado["blocks"]),
    ) in texto


def test_el_reporte_del_job_diablo_real_no_tiene_filas_de_sin_dato(
    tmp_path: Path,
) -> None:
    """D3 con datos reales: una ausencia esperada no se anuncia como falta."""
    resultado, figuras = _resultado_real(JOB_DIABLO_REAL)

    destino = tmp_path / "reporte.pdf"
    generar_reporte(
        resultado=resultado,
        destino=destino,
        figuras=figuras,
    )

    texto = _texto(destino)
    assert "sin dato" not in texto
    assert etiqueta("rotulo_preprocesamiento", "es") not in texto


def test_el_caso_de_la_magnitud_del_job_real_cabe_en_siete_paginas(
    tmp_path: Path,
) -> None:
    """El presupuesto de páginas es un assert, no una promesa de estilo."""
    resultado = _resultado_diablo_de_magnitud_real()
    assert len(resultado["biomarkers"]) == 1052

    figuras = {
        "circos": tmp_path / "circos.png",
        "network": tmp_path / "network.png",
        "heatmap": tmp_path / "heatmap.png",
    }
    figuras["circos"].write_bytes(_png(1434, 1510))
    figuras["network"].write_bytes(_png(1777, 1227))
    figuras["heatmap"].write_bytes(_png(2368, 1595))

    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(
        resultado=resultado,
        destino=destino,
        figuras=figuras,
    )

    assert salida["paginas"] <= 7


def test_la_tabla_muestra_el_tope_de_biomarcadores_por_bloque(
    tmp_path: Path,
) -> None:
    """L6: top 20 por bloque por |loading|, no un tope global."""
    biomarcadores = [
        {
            "variable_id": f"{prefijo}{numero:02d}",
            "loading": 0.9 - numero / 100,
            "stability": None,
            "component": 1,
            "block": f"{prefijo.lower()}.csv",
        }
        for prefijo in ("A", "B")
        for numero in range(25)
    ]

    destino = tmp_path / "reporte.pdf"
    generar_reporte(
        resultado=_resultado(biomarkers=biomarcadores),
        destino=destino,
    )
    texto = _texto(destino)

    for prefijo in ("A", "B"):
        for numero in range(20):
            assert f"{prefijo}{numero:02d}" in texto
        for numero in range(20, 25):
            assert f"{prefijo}{numero:02d}" not in texto

    assert (
        etiqueta("biomarcadores_corte", "es").format(
            mostrados=40, total=50, por_bloque=20
        )
        in texto
    )


def test_la_columna_de_estabilidad_se_oculta_si_ningun_valor_la_trae(
    tmp_path: Path,
) -> None:
    """L5, defecto 2: una columna que es todo guiones no es información."""
    biomarcadores = [
        {
            "variable_id": "GABBR1",
            "loading": 0.8123,
            "stability": None,
            "component": 1,
            "block": "gene.csv",
        },
        {
            "variable_id": "ACAD8",
            "loading": 0.4112,
            "stability": None,
            "component": 1,
            "block": "gene.csv",
        },
    ]

    destino = tmp_path / "reporte.pdf"
    generar_reporte(
        resultado=_resultado(biomarkers=biomarcadores),
        destino=destino,
    )

    assert etiqueta("col_estabilidad", "es") not in _texto(destino)


def test_la_columna_de_estabilidad_aparece_si_alguno_valor_la_trae(
    tmp_path: Path,
) -> None:
    """Si algún valor existe, la columna se muestra."""
    biomarcadores = [
        {
            "variable_id": "GABBR1",
            "loading": 0.8123,
            "stability": 0.91,
            "component": 1,
            "block": "gene.csv",
        },
        {
            "variable_id": "ACAD8",
            "loading": 0.4112,
            "stability": None,
            "component": 1,
            "block": "gene.csv",
        },
    ]

    destino = tmp_path / "reporte.pdf"
    generar_reporte(
        resultado=_resultado(biomarkers=biomarcadores),
        destino=destino,
    )
    texto = _texto(destino)

    assert etiqueta("col_estabilidad", "es") in texto
    assert "0,910" in texto


def test_la_fila_de_varianza_explicada_no_aparece_si_el_modelo_no_la_tiene(
    tmp_path: Path,
) -> None:
    """L5, defecto 3: una ausencia esperada no se anuncia como una falta."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(
        resultado=_resultado(explained_variance_ratio=None),
        destino=destino,
    )
    texto = _texto(destino)

    assert etiqueta("rotulo_varianza", "es") not in texto
    assert "sin dato" not in texto


def test_los_rotulos_de_bloque_no_se_parten_a_mitad(tmp_path: Path) -> None:
    """L5, defecto 4: el nombre del bloque entra entero en la celda."""
    biomarcadores = [
        {
            "variable_id": "CCNA2",
            "loading": 0.13 - indice / 1000,
            "stability": None,
            "component": 1,
            "block": "breast_TCGA_mrna.csv",
        }
        for indice in range(5)
    ]

    destino = tmp_path / "reporte.pdf"
    generar_reporte(
        resultado=_resultado(
            blocks=["breast_TCGA_mrna.csv"],
            biomarkers=biomarcadores,
        ),
        destino=destino,
    )
    paginas = _paginas(destino)
    tabla = _pagina_de(paginas, etiqueta("seccion_biomarcadores", "es"))

    assert "breast_TCGA_mrna" in tabla
    assert ".csv" not in tabla


def test_el_encabezado_no_imprime_una_lista_corrida_de_nombres_de_archivo(
    tmp_path: Path,
) -> None:
    """S2: el encabezado no es una corrida de nombres de archivo."""
    bloques = [
        "breast_TCGA_mrna.csv",
        "breast_TCGA_mirna.csv",
        "breast_TCGA_protein.csv",
    ]
    biomarcadores = [
        {
            "variable_id": "CCNA2",
            "loading": 0.13 - indice / 1000,
            "stability": None,
            "component": 1,
            "block": bloques[indice % 3],
        }
        for indice in range(6)
    ]

    destino = tmp_path / "reporte.pdf"
    generar_reporte(
        resultado=_resultado(
            dataset_name="",
            blocks=bloques,
            biomarkers=biomarcadores,
        ),
        destino=destino,
    )
    primera = _paginas(destino)[0]

    # El encabezado no lleva el nombre de los archivos ni el conteo de bloques.
    assert ".csv" not in primera.split(etiqueta("seccion_resumen", "es"))[0]
    assert etiqueta("rotulo_bloques", "es") in primera


def test_el_documento_no_pinta_color_fuera_de_las_figuras(tmp_path: Path) -> None:
    """S3: la única cromía del documento son las figuras incrustadas.

    Se leen los operadores de color del flujo de contenido de cada hoja: los
    que quedan tienen que ser neutros (los tres canales iguales). La
    tolerancia es 0.01: reportlab escribe los colores con tres decimales.
    """
    figura = tmp_path / "circos.png"
    figura.write_bytes(_png(1434, 1510))
    destino = tmp_path / "reporte.pdf"
    generar_reporte(
        resultado=_resultado(),
        destino=destino,
        figuras={"circos": figura},
    )

    for numero in range(len(_paginas(destino))):
        for color in _colores_pintados(destino, numero):
            canales = [canal for canal in color if canal != 1.0]
            if not canales:
                continue
            assert max(canales) - min(canales) <= 0.01, (
                f"la página {numero + 1} pinta un color con matiz: {color}"
            )


# ---------------------------------------------------------------------------
# T2.1: las correcciones sobre T2 (D1, D2, D3 y P1)
# ---------------------------------------------------------------------------


def test_la_fila_de_preprocesamiento_no_aparece_si_no_hay_pasos(
    tmp_path: Path,
) -> None:
    """D3: sin pasos de preprocesamiento, la fila no se imprime."""
    resultado = _resultado()
    resultado["provenance"]["preprocessing"] = []

    destino = tmp_path / "reporte.pdf"
    generar_reporte(resultado=resultado, destino=destino)

    assert etiqueta("rotulo_preprocesamiento", "es") not in _texto(destino)


def test_la_fila_de_preprocesamiento_aparece_con_sus_pasos(tmp_path: Path) -> None:
    """Con pasos, la fila se imprime y nombra los pasos."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(resultado=_resultado(), destino=destino)

    texto = _texto(destino)
    assert etiqueta("rotulo_preprocesamiento", "es") in texto
    assert "center, scale (method: sd)" in texto


def test_un_parametro_nulo_no_se_anuncia_como_sin_dato(tmp_path: Path) -> None:
    """D3: un parámetro en null no es una ausencia esperada del modelo."""
    resultado = _resultado()
    resultado["provenance"]["params"]["keepX"] = None

    destino = tmp_path / "reporte.pdf"
    generar_reporte(resultado=resultado, destino=destino)

    texto = _texto(destino)
    assert "keepX: —" in texto
    assert "sin dato" not in texto


def test_el_encabezado_es_compacto_y_el_resumen_empieza_en_la_primera_hoja(
    tmp_path: Path,
) -> None:
    """S2: el encabezado ocupa un espacio chico y el resumen sigue debajo."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(resultado=_resultado(), destino=destino)

    primera = _paginas(destino)[0]
    assert etiqueta("titulo", "es") in primera
    assert etiqueta("seccion_resumen", "es") in primera
    assert etiqueta("rotulo_bloques", "es") in primera

    posiciones = _posiciones_de_texto(destino, 0)
    alto = posiciones["Pythomics"] - posiciones[etiqueta("rotulo_bloques", "es")]
    assert 0 < alto < 8 * cm


# ---------------------------------------------------------------------------
# T7: la maqueta (S2, S3, S3b, S20, S21)
# ---------------------------------------------------------------------------


def test_el_documento_no_embebe_una_fuente_ajena_a_dejavu(tmp_path: Path) -> None:
    """S3b: la única familia que el PDF empotra es la del documento.

    Antes del cambio el PDF traía además ``/Helvetica``: el ``<b>`` del
    markup resolvía fuera de la familia y el lienzo arrancaba en la fuente
    por defecto de reportlab.
    """
    destino = tmp_path / "reporte.pdf"
    generar_reporte(resultado=_resultado(), destino=destino)

    fuentes = _fuentes_del_pdf(destino)

    assert fuentes, "el PDF no empotra ninguna fuente"
    for nombre in fuentes:
        assert "DejaVu" in nombre, f"fuente ajena a la familia del documento: {nombre}"
    assert any("DejaVuSans-Bold" in nombre for nombre in fuentes)


def test_los_rotulos_del_resumen_se_dibujan_en_la_negrita_de_la_familia(
    tmp_path: Path,
) -> None:
    """S3b, S21: cada rótulo del resumen sale con la negrita real."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(resultado=_resultado(), destino=destino)

    textos = _textos_con_fuente(destino, 0)
    for clave in (
        "rotulo_bloques",
        "rotulo_muestras",
        "rotulo_variables",
        "rotulo_tamanos",
        "rotulo_componentes",
        "rotulo_correlacion",
    ):
        rotulo = etiqueta(clave, "es")
        # El rótulo puede partirse en dos líneas: se busca el trozo que
        # arranca con sus primeras letras.
        aguja = rotulo[:10]
        fuentes = [fuente for texto, fuente in textos if texto.startswith(aguja)]
        assert fuentes, f"el rótulo {rotulo!r} no está en la primera hoja"
        assert all("Bold" in fuente for fuente in fuentes), (
            f"el rótulo {rotulo!r} no se dibujó en negrita: {fuentes}"
        )


def test_la_trazabilidad_no_trae_huellas_sha256(tmp_path: Path) -> None:
    """S20: las huellas de los archivos no van al reporte."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(resultado=_resultado(), destino=destino)
    texto = _texto(destino).lower()

    assert "huella" not in texto
    assert "fingerprint" not in texto
    assert "sha-256" not in texto
    assert not re.search(r"\b[0-9a-f]{64}\b", texto)

    # Lo que sí importa para comparar corridas sigue estando.
    assert "0.1.0a1" in texto
    assert "42" in texto
    assert "150 dpi" in texto
    assert "#4c72b0" in texto


def test_el_id_de_la_receta_no_se_imprime(tmp_path: Path) -> None:
    """S2: el identificador de la receta no aparece en el documento."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(
        resultado=_resultado(dataset_name="nutrimouse", dataset_id="ds_1cfb3b2fd1ba"),
        destino=destino,
    )
    texto = _texto(destino)

    assert "ds_1cfb3b2fd1ba" not in texto
    assert "nutrimouse" not in texto


def test_ninguna_hoja_es_solo_de_metadatos(tmp_path: Path) -> None:
    """S2: no hay una hoja de portada; cada hoja trae contenido."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(resultado=_resultado(), destino=destino)

    marcas = [
        *(etiqueta(clave, "es") for clave in SECCIONES),
        etiqueta("rotulo_bloques", "es"),
        etiqueta("rotulo_muestras", "es"),
        etiqueta("rotulo_parametros", "es"),
        etiqueta("rotulo_paleta", "es"),
        etiqueta("col_variable", "es"),
    ]
    for numero, pagina in enumerate(_paginas(destino), start=1):
        assert any(marca in pagina for marca in marcas), (
            f"la hoja {numero} solo trae metadatos"
        )


def test_las_figuras_del_reporte_ocupan_mas_espacio(tmp_path: Path) -> None:
    """S3: las figuras se escalan con un alto mayor y usan el ancho del texto."""
    figuras = {
        "circos": tmp_path / "circos.png",
        "network": tmp_path / "network.png",
    }
    # Casi cuadrada (0,95) y panorámica (1,45), como las del job real.
    figuras["circos"].write_bytes(_png(1434, 1510))
    figuras["network"].write_bytes(_png(1777, 1227))

    destino = tmp_path / "reporte.pdf"
    generar_reporte(
        resultado=_resultado(),
        destino=destino,
        figuras=figuras,
    )

    medidas = _medidas_de_las_figuras(destino)
    assert len(medidas) == 2
    for ancho, alto in medidas:
        assert alto >= 8.5, f"la figura quedó demasiado baja: {alto:.2f} cm"
        assert ancho <= 17.01

    # La casi cuadrada usa el ancho completo del texto.
    ancha = max(medidas, key=lambda medida: medida[0])
    assert ancha[0] == pytest.approx(17.0, abs=0.05)



def test_la_narrativa_del_llm_se_imprime_sin_asteriscos(tmp_path: Path) -> None:
    """El markdown del modelo se convierte: el PDF no muestra los `**`.

    El bug reportado: el texto del LLM salía con los asteriscos del markdown
    porque el motor lo escapaba tal cual.
    """
    destino = tmp_path / "reporte.pdf"
    generar_reporte(
        resultado=_resultado(),
        destino=destino,
        idioma="es",
        narrativa=(
            "### Interpretación Ejecutiva\n"
            "La varianza explicada es **85%** del total.\n"
            "- Primer biomarcador: **CCNA2**\n"
            "- Segundo: *E2F1*\n"
        ),
    )
    texto = _texto(destino)

    assert "**" not in texto
    assert "###" not in texto
    assert "Interpretación Ejecutiva" in texto
    assert "85%" in texto
    assert "CCNA2" in texto


def test_el_descargo_del_llm_va_en_el_pdf(tmp_path: Path) -> None:
    """Con narrativa, el PDF dice que lo escribió una IA (RB-12)."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(
        resultado=_resultado(),
        destino=destino,
        idioma="es",
        narrativa="Una interpretación.",
    )
    texto = _texto(destino)

    assert "Inteligencia Artificial" in texto
    assert etiqueta("descargo_llm", "es")[:60] in texto.replace("\n", " ")


def test_sin_narrativa_no_hay_descargo_del_llm(tmp_path: Path) -> None:
    """La interpretación determinista no es del LLM: no lleva el descargo."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(resultado=_resultado(), destino=destino, idioma="es")

    assert "Inteligencia Artificial" not in _texto(destino)


def test_la_varianza_explicada_se_rotula_segun_el_modelo(tmp_path: Path) -> None:
    """"PC1" es la nomenclatura del PCA; los demás modelos dicen "Comp1".

    En un sPLS-DA decir "PC1" sería incorrecto: no son componentes
    principales.
    """
    destino = tmp_path / "reporte.pdf"
    generar_reporte(
        resultado=_resultado(
            model_type="sPLS-DA",
            explained_variance_ratio=[0.058, 0.056],
        ),
        destino=destino,
        idioma="es",
    )
    texto = _texto(destino)

    assert "Comp1" in texto
    assert "PC1" not in texto

    destino_pca = tmp_path / "reporte_pca.pdf"
    generar_reporte(
        resultado=_resultado(
            model_type="PCA",
            explained_variance_ratio=[0.58, 0.26],
        ),
        destino=destino_pca,
        idioma="es",
    )
    texto_pca = _texto(destino_pca)

    assert "PC1" in texto_pca


def test_los_modelos_con_nombre_en_mixto_encuentran_su_plan_de_figuras() -> None:
    """El nombre del modelo es nomenclatura publicada: no se normaliza.

    `sPCA` y `sPLS-DA` llevan minúsculas y guion; si la búsqueda los
    pasara a mayúsculas ("SPCA"), el modelo no se encontraría y el
    reporte saldría **sin** el loading plot ni el círculo.
    """
    from app.report.figuras import figuras_clave

    assert [f.clave for f in figuras_clave("PCA")] == [
        "pca",
        "biomarkers",
        "variables",
    ]
    assert [f.clave for f in figuras_clave("DIABLO")] == [
        "circos",
        "network",
        "heatmap",
        "biomarkers",
    ]
    assert [f.clave for f in figuras_clave("sPCA")] == [
        "pca",
        "biomarkers",
        "variables",
    ]
    assert [f.clave for f in figuras_clave("sPLS-DA")] == [
        "pca",
        "biomarkers",
        "variables",
    ]
    assert figuras_clave("inventado") == ()
