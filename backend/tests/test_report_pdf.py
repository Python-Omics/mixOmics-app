"""Pruebas del motor del reporte PDF (T1, S18; T2, S2).

El PDF se lee con ``pypdf``: se extrae el texto y se cuentan las páginas y
las imágenes embebidas. No hace falta R ni el servidor: el resultado se arma
sintético con la misma forma que el ``result.json`` de un job.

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
from reportlab.lib.pagesizes import A4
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
    """Los colores RGB que la página pinta (operadores ``rg`` del PDF)."""
    lector = PdfReader(str(destino))
    contenido = lector.pages[numero].get_contents().get_data().decode("latin-1")
    return [
        (float(r), float(g), float(b))
        for r, g, b in re.findall(r"([\d.]+) ([\d.]+) ([\d.]+) rg", contenido)
    ]


def _posiciones_de_la_portada(destino: Path) -> dict[str, float]:
    """La altura (en puntos, desde el pie) de la regla de color y de los datos.

    Se lee del flujo de contenido de la primera página: se sigue la
    translating de cada bloque (``cm``) y se anota dónde cae la regla
    (el rectángulo de la paleta) y la primera línea de datos.
    """
    lector = PdfReader(str(destino))
    contenido = lector.pages[0].get_contents().get_data().decode("latin-1")
    patron = re.compile(
        r"(?P<empujar>\bq\b)"
        r"|(?P<sacar>\bQ\b)"
        r"|(?P<traslacion>1 0 0 1 (?P<tx>-?[\d.]+) (?P<ty>-?[\d.]+) cm)"
        r"|(?P<texto>BT 1 0 0 1 (?P<dx>-?[\d.]+) (?P<dy>-?[\d.]+) Tm)"
        r"|(?P<rectangulo>n (?P<rx>-?[\d.]+) (?P<ry>-?[\d.]+) "
        r"(?P<rw>-?[\d.]+) (?P<rh>-?[\d.]+) re)"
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
        elif coincidencia.group("rectangulo"):
            base = actual[1] + float(coincidencia.group("ry"))
            posiciones.setdefault("regla", base + float(coincidencia.group("rh")))
        elif coincidencia.group("cadena") and pendiente is not None:
            if "Dataset" in coincidencia.group(0):
                posiciones["datos"] = pendiente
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


def test_el_reporte_es_un_pdf_valido_de_cuatro_a_cinco_paginas(tmp_path: Path) -> None:
    """Sale un PDF que se puede leer, con la estructura de 4-5 páginas."""
    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(resultado=_resultado(), destino=destino)

    assert destino.is_file()
    assert destino.read_bytes()[:5] == b"%PDF-"

    lector = PdfReader(str(destino))
    assert len(lector.pages) == salida["paginas"]
    assert 4 <= len(lector.pages) <= 5


def test_las_cinco_secciones_aparecen_en_espanol(tmp_path: Path) -> None:
    """Portada y las cuatro secciones están, con los rótulos en español."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(resultado=_resultado(), destino=destino, idioma="es")
    texto = _texto(destino)

    assert etiqueta("titulo", "es") in texto
    for clave in SECCIONES:
        assert etiqueta(clave, "es") in texto

    # La portada lleva dataset, tipo de análisis, fecha y versión.
    assert "nutrimouse" in texto
    assert "DIABLO" in texto
    assert "2026-12-07" in texto
    assert "0.1.0a1" in texto


def test_no_aparece_el_repr_crudo_de_las_listas(tmp_path: Path) -> None:
    """La varianza explicada se formatea: nunca la lista de Python (S6)."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(resultado=_resultado(), destino=destino, idioma="es")
    texto = _texto(destino)

    assert "PC1 42,0 %" in texto
    assert "PC2 18,8 %" in texto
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
    assert salida["figuras_ausentes"] == ["network", "heatmap"]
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

    assert salida["figuras_ausentes"] == ["network", "heatmap"]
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
    """El motor del PDF no arrastra el paquete opcional del RAG (S4)."""
    import app.report  # noqa: F401

    assert "app.rag" not in sys.modules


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


def test_el_reporte_del_job_diablo_real_cabe_en_cinco_paginas(tmp_path: Path) -> None:
    """S2 con datos reales: el documento ejecutivo no se pasa de 5 páginas."""
    resultado, figuras = _resultado_real(JOB_DIABLO_REAL)

    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(
        resultado=resultado,
        destino=destino,
        figuras=figuras,
    )

    assert salida["paginas"] <= 5


def test_el_reporte_del_job_pca_real_cabe_en_cuatro_paginas(tmp_path: Path) -> None:
    """S2 con datos reales: un PCA entra en 4 páginas y formatea el EVR."""
    resultado, figuras = _resultado_real(JOB_PCA_REAL)

    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(
        resultado=resultado,
        destino=destino,
        figuras=figuras,
    )

    assert salida["paginas"] <= 4
    varianza = resultado["explained_variance_ratio"]
    esperado = f"PC1 {varianza[0] * 100:.1f}".replace(".", ",") + " %"
    assert esperado in _texto(destino)


def test_el_reporte_del_job_pca_real_incrusta_dos_sample_plots(tmp_path: Path) -> None:
    """D1 y D2 con datos reales: dos sample plots y ningún recuadro de falta."""
    resultado, figuras = _resultado_real(JOB_PCA_REAL)

    destino = tmp_path / "reporte.pdf"
    salida = generar_reporte(
        resultado=resultado,
        destino=destino,
        figuras=figuras,
    )

    assert salida["figuras_incluidas"] == 2
    assert salida["figuras_ausentes"] == []
    texto = _texto(destino)
    assert "no disponible" not in texto
    assert etiqueta("figuras_truncadas", "es").format(
        rotulo=etiqueta("figura_pca", "es"),
        mostradas=2,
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


def test_el_caso_de_la_magnitud_del_job_real_cabe_en_cinco_paginas(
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

    assert salida["paginas"] <= 5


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


def test_la_portada_no_imprime_una_lista_corrida_de_nombres_de_archivo(
    tmp_path: Path,
) -> None:
    """L5, defecto 4: la portada no es una corrida de nombres de archivo."""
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
    portada = _paginas(destino)[0]

    assert ".csv" not in portada
    assert etiqueta("portada_bloques", "es").format(n=3) in portada


def test_la_portada_lleva_la_regla_de_la_paleta(tmp_path: Path) -> None:
    """S3: la portada se ancla con los colores de la receta."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(resultado=_resultado(), destino=destino)

    colores = _colores_pintados(destino, 0)
    esperado = (0x4C / 255, 0x72 / 255, 0xB0 / 255)
    assert any(
        all(abs(actual - objetivo) < 0.01 for actual, objetivo in zip(color, esperado))
        for color in colores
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


def test_la_portada_deja_los_datos_contiguos_a_la_regla(tmp_path: Path) -> None:
    """P1: regla y datos forman un bloque en el tercio superior, no en el pie."""
    destino = tmp_path / "reporte.pdf"
    generar_reporte(resultado=_resultado(), destino=destino)

    posiciones = _posiciones_de_la_portada(destino)
    hueco = posiciones["regla"] - posiciones["datos"]
    assert 0 < hueco < 2 * cm
    # Los datos arriba de la mitad: el aire queda debajo, no en el medio de la hoja.
    assert posiciones["datos"] > A4[1] / 2
