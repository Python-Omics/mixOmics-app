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

"""API local de Pythomics.

Capas:

- El **renderer** nunca habla HTTP con este servidor: todo pasa por el proxy
  del proceso Electron (``window.pyxAPI`` -> ``api:request`` -> fetch a
  ``127.0.0.1:8501``).
- Esta API **valida, orquesta y serializa**. No calcula: el cálculo vive en el
  worker (T7), que es el único proceso que importa ``pythomics`` y R.
- Los errores se devuelven **como código**, nunca como mensaje traducido: el
  renderer resuelve el ``message_key`` contra su catálogo de i18n (S22).

Las formas de request y response viven en :mod:`app.schemas` y los códigos de
error en :mod:`app.errors`.
"""

import os
import shutil
from pathlib import Path

from fastapi import (
    Depends,
    FastAPI,
    File,
    Header,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse, JSONResponse

from app.auth import LLM_KEY_HEADER, TOKEN_HEADER, check_token
from app.capabilities import probe_capabilities_async
from app.datasets import DatasetStore
from app.errors import ErrorCode, PythomicsError
from app.ingest import SUPPORTED_EXTENSIONS, parse_block, read_column_values
from app.jobs import JobManager, JobPaths
from app.paths import resolve_data_dir, resolve_datasets_dir, resolve_jobs_dir, resolve_rag_index_dir


#: Dependencias que la imagen puede excluir a propósito (build con PYTHOMICS_RAG=0).
_DEPS_RAG_OPCIONALES = frozenset({"llama_index", "sentence_transformers", "reportlab"})

try:
    from app import rag as _rag
except ModuleNotFoundError as exc:
    # Solo falta de una dep opcional cuenta como "RAG no instalado": un ImportError
    # interno de app/rag tiene que reventar, no degradar a 501 silencioso.
    if (exc.name or "").partition(".")[0] in _DEPS_RAG_OPCIONALES:
        _rag = None
    else:
        raise
from app.schemas import (
    MAPAS_COLOR_MATPLOTLIB,
    Alignment,
    AlignmentRequest,
    BlockRef,
    BlockSummary,
    Dataset,
    DatasetBlockInput,
    DatasetCreate,
    DatasetListResponse,
    DatasetSummary,
    DeleteResponse,
    FilesResponse,
    Health,
    IngestResponse,
    Job,
    JobAccepted,
    ModelRequest,
    PaletteSpec,
    RagChatRequest,
    LLMConfig,
    LLMConfigRequest,
    LLMModelosResponse,
    RagEstadoResponse,
    LLMProveedoresResponse,
    RagChatResponse,
    RagIndexRequest,
    RagIndexResponse,
    RagSource,
    ReportRequest,
    TargetSpec,
    TargetValues,
    es_color_valido,
    es_colormap_valido,
)


def _requerir_rag(endpoint: str) -> None:
    """501 si la build no trajo las dependencias de RAG; no toca a los demas endpoints."""
    if _rag is None:
        raise PythomicsError(
            ErrorCode.E_NOT_IMPLEMENTED,
            detail={"endpoint": endpoint, "reason": "rag_dependencies_missing"},
        )


def _requerir_rag_narrativa(endpoint: str) -> None:
    """La narrativa del LLM necesita el stack RAG; el PDF determinista no.

    El error es el del LLM no disponible (503), no un 501 genérico: la
    parte determinista del reporte se puede generar igual.
    """
    if _rag is None:
        raise PythomicsError(
            ErrorCode.E_RAG_LLM_UNAVAILABLE,
            detail={"endpoint": endpoint, "reason": "rag_dependencies_missing"},
        )


async def require_token(
    x_pythomics_token: str | None = Header(default=None, alias=TOKEN_HEADER),
) -> None:
    """Exige el token compartido que envia el proceso Electron.

    CORS cerrado impide que una pagina web **lea** la API, pero no que le
    **escriba**: el navegador manda la peticion y solo bloquea la lectura de
    la respuesta. Sin este token, cualquier pagina abierta por el usuario
    podria subir o pisar los archivos del backend. Ver ``app.auth``.

    Es **async** a proposito: una dependencia sincrona se ejecuta en el
    threadpool de FastAPI, que tiene 40 hilos. Con 40 peticiones
    simultaneas, cada una retiene un hilo y la API entera se congela: hasta
    el endpoint mas rapido se queda sin hilo. Siendo async, la comprobacion
    corre en el event loop y no consume hilo.
    """
    if not check_token(x_pythomics_token):
        raise PythomicsError(ErrorCode.E_UNAUTHORIZED)


app = FastAPI(
    title="API de mixOmics",
    version="1.0.0",
    dependencies=[Depends(require_token)],
)

# ---------------------------------------------------------------------------
# CORS: deliberadamente ausente.
#
# El renderer NUNCA habla HTTP con el backend: todo pasa por el proxy del
# proceso Electron (window.pyxAPI -> api:request -> fetch a 127.0.0.1:8501).
# O sea, no hay ningún consumidor cross-origin legítimo.
#
# Antes había allow_origins=["*"] junto a allow_credentials=True, que además
# de ser innecesario exponía el backend: Starlette refleja el Origin de
# cualquier página que el usuario tenga abierta, y esa página podía leer las
# respuestas de 127.0.0.1:8501 (los archivos cargados y los resultados).
# Con el backend guardando datos del usuario, eso no se deja abierto.
#
# Si alguna vez hace falta acceso desde el navegador, se agrega una lista
# explícita de orígenes — nunca "*".
# ---------------------------------------------------------------------------

# La ruta de datos se resuelve al IMPORTAR el módulo, no en main.py. Así
# `uvicorn app.api:app` arranca con el mismo estado que `python main.py`.
app.state.DATA_DIR = resolve_data_dir()

# El registro de recetas vive en un subdirectorio del directorio de datos:
# un JSON por receta, con la forma y las decisiones, nunca las matrices.
app.state.DATASET_STORE = DatasetStore(resolve_datasets_dir())

# La cola de jobs es serial y vive en el mismo directorio de datos. El gestor
# solo lanza procesos hijo: este proceso nunca importa pythomics.models.
app.state.JOB_MANAGER = JobManager(resolve_jobs_dir(app.state.DATA_DIR))


@app.exception_handler(PythomicsError)
async def pythomics_error_handler(
    request: Request, exc: PythomicsError
) -> JSONResponse:
    """Convierte un error del dominio en el sobre estándar de la API.

    El sobre es ``{"error": {"code", "message_key", "detail"}}``. El renderer
    traduce el ``message_key``; el ``detail`` lleva los datos estructurados
    (archivo, IDs duplicados, cuántas muestras se descartaron).
    """
    return JSONResponse(
        status_code=exc.http_status,
        content=exc.to_envelope().model_dump(),
    )


# ------------------------------------------------------------------------------
# Endpoints
# ------------------------------------------------------------------------------


@app.get("/v1/health", response_model=Health, status_code=status.HTTP_200_OK)
async def health() -> Health:
    """Estado del backend y capacidades del entorno.

    ``capabilities`` dice qué se puede ejecutar **en esta máquina**: si R o
    mixOmics faltan, la UI deshabilita DIABLO en vez de fallar en seco (S26).

    La sonda corre en un subproceso, con **single-flight**: ante una ráfaga
    de peticiones en cache frío se lanza un solo subproceso, no uno por
    peticion. La espera ocurre en el event loop (el cerrojo es de asyncio),
    asi que las peticiones que esperan no retienen un hilo del threadpool.
    Ver :mod:`app.capabilities`.
    """
    return Health(
        status="ok",
        version="1.0.0",
        data_dir=str(app.state.DATA_DIR),
        capabilities=await probe_capabilities_async(),
    )


@app.get(
    "/v1/archivos/",
    response_model=FilesResponse,
    status_code=status.HTTP_200_OK,
)
def get_archivos(request: Request) -> FilesResponse:
    """Lista los archivos cargados en el backend.

    Es **sincrono**: lee el directorio, y esa E/S bloquea. FastAPI corre los
    endpoints sincronos en su threadpool, que es lo que corresponde.
    """
    data_dir = request.app.state.DATA_DIR

    try:
        elementos = os.listdir(data_dir)
        archivos = [
            nombre
            for nombre in elementos
            if os.path.isfile(os.path.join(data_dir, nombre))
        ]
    except OSError as exc:
        raise PythomicsError(
            ErrorCode.E_UNEXPECTED,
            detail={"reason": str(exc)},
        ) from exc

    return FilesResponse(archivos=archivos, total=len(archivos), ruta=str(data_dir))


@app.post(
    "/v1/archivos/",
    response_model=IngestResponse,
    status_code=status.HTTP_201_CREATED,
)
def cargar_data(request: Request, file: UploadFile = File(...)) -> IngestResponse:
    """Recibe, guarda y valida un bloque CSV/TSV.

    La extensión se comprueba **antes** de escribir (RB-14). Después se
    guarda el archivo, se valida con :func:`app.ingest.parse_block` y se
    devuelve el resumen y la vista previa. Si la validación falla, el archivo
    inválido se elimina para no dejar basura en el directorio de datos.
    """
    data_dir = request.app.state.DATA_DIR
    nombre_seguro = _nombre_seguro(file.filename)
    extension = Path(nombre_seguro).suffix.lower()

    if extension not in SUPPORTED_EXTENSIONS:
        file.file.close()
        raise PythomicsError(
            ErrorCode.E_FILE_EXTENSION,
            detail={
                "file": nombre_seguro,
                "allowed_extensions": sorted(SUPPORTED_EXTENSIONS),
            },
        )

    ruta_archivo = Path(data_dir) / nombre_seguro

    try:
        with ruta_archivo.open("wb") as buffer_destino:
            shutil.copyfileobj(file.file, buffer_destino)
    except OSError as exc:
        raise PythomicsError(
            ErrorCode.E_UNEXPECTED,
            detail={"reason": str(exc)},
        ) from exc
    finally:
        file.file.close()

    try:
        parsed = parse_block(ruta_archivo, nombre_seguro)
    except PythomicsError:
        # La carga es una operación de guardado: si el bloque no supera la
        # validación, no debe quedar un archivo que luego se liste como válido.
        try:
            ruta_archivo.unlink(missing_ok=True)
        except OSError:
            # Preservar el error de validación original es más importante que
            # reemplazarlo por un fallo secundario al limpiar el directorio.
            pass
        raise

    return IngestResponse(
        block=BlockSummary(
            name=parsed.name,
            filename=parsed.filename,
            n_samples=parsed.n_samples,
            n_variables=parsed.n_variables,
            n_numeric_variables=parsed.n_numeric_variables,
            columns=parsed.columns,
            sample_id_column=parsed.sample_id_column,
        ),
        warnings=parsed.warnings,
        preview=parsed.preview,
    )


@app.delete(
    "/v1/archivos/",
    response_model=DeleteResponse,
    status_code=status.HTTP_200_OK,
)
def delete_archivos(request: Request, nombre_archivo: str) -> DeleteResponse:
    """Borra un archivo por nombre (va como query param, no como path)."""
    data_dir = request.app.state.DATA_DIR
    nombre_seguro = _nombre_seguro(nombre_archivo)
    ruta_archivo = os.path.join(data_dir, nombre_seguro)

    if not os.path.exists(ruta_archivo):
        raise PythomicsError(
            ErrorCode.E_UNKNOWN_BLOCK,
            detail={"file": nombre_seguro},
        )

    try:
        os.remove(ruta_archivo)
    except OSError as exc:
        raise PythomicsError(
            ErrorCode.E_UNEXPECTED,
            detail={"reason": str(exc)},
        ) from exc

    return DeleteResponse(mensaje="Archivo eliminado.")


# ------------------------------------------------------------------------------
# Recetas de datos (T4): el dataset como recurso, nunca las matrices
# ------------------------------------------------------------------------------


@app.post(
    "/v1/datasets/",
    response_model=Dataset,
    status_code=status.HTTP_201_CREATED,
)
def crear_dataset(request: Request, payload: DatasetCreate) -> Dataset:
    """Crea una receta de datos: los archivos que componen el análisis.

    El cliente manda **nombres** de archivo, nunca rutas: el backend resuelve
    el archivo dentro de su propio directorio de datos, lo parsea con
    :func:`app.ingest.parse_block` y guarda solo la forma, los IDs de
    muestra y la clasificación por columna. Las matrices no se materializan
    en la API (S29): eso es del worker.

    El **rol** de cada bloque lo declara el cliente (``block`` o
    ``metadata``): no se deduce del dtype (S38).
    """
    data_dir = Path(request.app.state.DATA_DIR)
    store: DatasetStore = request.app.state.DATASET_STORE

    bloques = [
        _construir_bloque(data_dir, entrada) for entrada in payload.blocks
    ]

    target = payload.target
    if target is not None:
        _validar_target(bloques, target)

    return store.create(bloques, target)


@app.get(
    "/v1/datasets/",
    response_model=DatasetListResponse,
    status_code=status.HTTP_200_OK,
)
def listar_datasets(request: Request) -> DatasetListResponse:
    """Lista las recetas guardadas, con un resumen de cada una.

    El listado no arrastra los bloques: solo el identificador, cuantos
    bloques tiene y si ya tiene variable de clase.
    """
    store: DatasetStore = request.app.state.DATASET_STORE
    recetas = store.list()

    return DatasetListResponse(
        datasets=[
            DatasetSummary(
                id=receta.id,
                n_blocks=len(receta.blocks),
                target=receta.target,
            )
            for receta in recetas
        ],
        total=len(recetas),
    )


@app.get(
    "/v1/datasets/{dataset_id}/",
    response_model=Dataset,
    status_code=status.HTTP_200_OK,
)
def obtener_dataset(request: Request, dataset_id: str) -> Dataset:
    """Devuelve la receta completa: bloques, forma, IDs y decisiones."""
    store: DatasetStore = request.app.state.DATASET_STORE
    return store.get(dataset_id)


@app.post(
    "/v1/datasets/{dataset_id}/target/",
    response_model=Dataset,
    status_code=status.HTTP_200_OK,
)
def fijar_target(request: Request, dataset_id: str, target: TargetSpec) -> Dataset:
    """Fija (o cambia) la variable de clase de una receta.

    El bloque del target tiene que ser uno de los bloques de la receta. La
    **columna** no se valida acá: la valida el model request, que es el que
    sabe qué columnas existen (S38).
    """
    store: DatasetStore = request.app.state.DATASET_STORE
    receta = store.get(dataset_id)

    _validar_target(receta.blocks, target)
    receta.target = target

    return store.save(receta)


@app.post(
    "/v1/datasets/{dataset_id}/align/",
    response_model=Alignment,
    status_code=status.HTTP_200_OK,
)
def alinear_dataset(
    request: Request, dataset_id: str, payload: AlignmentRequest
) -> Alignment:
    """Alinea los bloques de una receta **por ID** y no por posición (RB-3).

    La intersección se calcula **desde la receta**: cada bloque ya tiene sus
    IDs de muestra, así que la API no abre ni materializa ninguna matriz
    (S29). El orden canónico es el del **primer bloque seleccionado**, que es
    determinista y es el orden que usa R.

    La decisión queda registrada en la receta: la alineación es auditable, no
    un cálculo silencioso (S29). La operación es **idempotente** (llamar dos
    veces con los mismos bloques da el mismo resultado) y **re-invocable**
    (llamarla con menos bloques realinea).
    """
    store: DatasetStore = request.app.state.DATASET_STORE
    receta = store.get(dataset_id)

    bloques = _bloques_seleccionados(receta, payload.blocks)
    _validar_bloque_del_target(receta, bloques)
    alineacion = _calcular_alineacion(bloques, payload.confirmed)

    receta.alignment = alineacion
    store.save(receta)

    return alineacion


@app.post(
    "/v1/datasets/{dataset_id}/palette/",
    response_model=Dataset,
    status_code=status.HTTP_200_OK,
)
def fijar_paleta(
    request: Request, dataset_id: str, palette: PaletteSpec
) -> Dataset:
    """Guarda la paleta de colores de las figuras de una receta (S5).

    La paleta vive **en la receta**: el usuario la configura una vez por
    proyecto y todas las corridas de esa receta salen con los mismos
    colores (S5.2). El worker la lee de la receta cuando corre el análisis.

    Los colores se validan **aquí**, en el borde de la API (S7.1): un
    hexadecimal (``#RGB``, ``#RRGGBB``, ``#RRGGBBAA``) o un nombre de color
    de matplotlib. Un color inválido se rechaza con 422 y la receta no se
    toca: nunca llega al worker, que corre en un subproceso y moriría con
    un error opaco (S7.2).

    La paleta puede traer además los dos canales de S12/S13: los **colores de
    correlación** (``link_colors``: exactamente dos, el positivo y el
    negativo) y el **mapa de temperatura** del heatmap (``cmap``: el nombre
    de un mapa de la lista permitida). Cada uno se rechaza con su propio
    error si no cumple.
    """
    store: DatasetStore = request.app.state.DATASET_STORE
    receta = store.get(dataset_id)

    _validar_paleta(palette)
    receta.palette = palette

    return store.save(receta)


@app.get(
    "/v1/datasets/{dataset_id}/target/values/",
    response_model=TargetValues,
    status_code=status.HTTP_200_OK,
)
def obtener_valores_del_target(
    request: Request, dataset_id: str
) -> TargetValues:
    """Lista los valores distintos de la variable de clase de una receta.

    Es lo que permite elegir **un color por clase** (S2.1): hoy las clases
    las calcula el worker adentro del subproceso y no hay ninguna forma de
    obtenerlas por API. La vista previa de la ingesta trae cinco filas, así
    que no alcanza.

    Se lee **solo** la columna del target del archivo del bloque, no la
    matriz entera, y la cantidad de valores se topa (S2.1).
    """
    store: DatasetStore = request.app.state.DATASET_STORE
    receta = store.get(dataset_id)

    target = receta.target
    if target is None:
        raise PythomicsError(
            ErrorCode.E_TARGET_NOT_SET,
            detail={"dataset_id": dataset_id},
        )

    _validar_target(receta.blocks, target)

    bloque = next(
        (
            candidato
            for candidato in receta.blocks
            if candidato.name == target.block
        ),
        None,
    )
    if bloque is None:
        raise PythomicsError(
            ErrorCode.E_TARGET_COLUMN_MISSING,
            detail={"block": target.block, "column": target.column},
        )

    data_dir = Path(request.app.state.DATA_DIR)
    ruta = _resolver_bloque(data_dir, bloque.name)

    valores = read_column_values(ruta, bloque.name, target.column)

    return TargetValues(
        block=target.block,
        column=target.column,
        values=valores,
    )


@app.delete(
    "/v1/datasets/{dataset_id}/",
    response_model=DeleteResponse,
    status_code=status.HTTP_200_OK,
)
def borrar_dataset(request: Request, dataset_id: str) -> DeleteResponse:
    """Borra una receta. Los archivos de datos no se tocan."""
    store: DatasetStore = request.app.state.DATASET_STORE
    store.delete(dataset_id)
    return DeleteResponse(mensaje="Dataset eliminado.")


def _nombre_seguro(nombre: str | None) -> str:
    """Reduce un nombre de archivo a su base, igual en Windows y en Linux.

    ``os.path.basename`` solo separa con el separador del sistema: en Linux
    un nombre con barras invertidas (``..\\..\\x.csv``) se tomaría entero y
    quedaría como un archivo raro dentro del directorio de datos. Se
    normalizan las dos familias de separadores para que el resultado sea el
    mismo en cualquier sistema operativo.
    """
    return (nombre or "").replace("\\", "/").rsplit("/", 1)[-1]


def _resolver_bloque(data_dir: Path, nombre: str) -> Path:
    """Resuelve un nombre de archivo dentro del directorio de datos.

    El nombre tiene que ser **un nombre de archivo** del directorio de datos:
    nada de rutas y nada de ``..``. Un nombre que no resuelve a un archivo
    propio es ``E_UNKNOWN_BLOCK``; no se busca fuera del directorio.
    """
    if not nombre or nombre != Path(nombre).name:
        raise PythomicsError(
            ErrorCode.E_UNKNOWN_BLOCK,
            detail={"file": nombre},
        )

    candidato = data_dir / nombre

    try:
        base = data_dir.resolve()
        resuelto = candidato.resolve()
    except OSError as exc:
        raise PythomicsError(
            ErrorCode.E_UNKNOWN_BLOCK,
            detail={"file": nombre, "reason": str(exc)},
        ) from exc

    if resuelto != base and base not in resuelto.parents:
        raise PythomicsError(
            ErrorCode.E_UNKNOWN_BLOCK,
            detail={"file": nombre},
        )

    if not candidato.is_file():
        raise PythomicsError(
            ErrorCode.E_UNKNOWN_BLOCK,
            detail={"file": nombre},
        )

    return candidato


def _construir_bloque(data_dir: Path, entrada: DatasetBlockInput) -> BlockRef:
    """Arma la referencia de un bloque a partir del archivo real.

    La forma, los IDs de muestra y la clasificación por columna salen del
    archivo parseado; el rol lo declara el cliente.
    """
    ruta = _resolver_bloque(data_dir, entrada.name)
    parseado = parse_block(ruta, entrada.name)

    return BlockRef(
        name=entrada.name,
        role=entrada.role,
        path=str(ruta),
        n_samples=parseado.n_samples,
        n_variables=parseado.n_variables,
        n_numeric_variables=parseado.n_numeric_variables,
        categorical_columns=list(parseado.categorical_columns),
        sample_ids=list(parseado.sample_ids),
    )


def _validar_target(bloques: list[BlockRef], target: TargetSpec) -> None:
    """Comprueba que el bloque del target sea uno de los bloques de la receta.

    La columna no se valida acá: la validación de la columna y de su tipo
    ocurre en el model request (S38).
    """
    nombres = {bloque.name for bloque in bloques}

    if target.block not in nombres:
        raise PythomicsError(
            ErrorCode.E_TARGET_COLUMN_MISSING,
            detail={
                "block": target.block,
                "available_blocks": sorted(nombres),
            },
        )


def _validar_paleta(palette: PaletteSpec) -> None:
    """Comprueba que todos los colores de la paleta tengan un formato válido.

    Se acepta un hexadecimal (``#RGB``, ``#RRGGBB`` o ``#RRGGBBAA``) o un
    nombre de color de matplotlib (S1.3). Un color inválido se rechaza
    **aquí**, en el borde de la API (S7.1): si llegara al worker, el job
    moriría en el subproceso con un error opaco (S7.2).

    Además del color, la paleta puede traer los dos canales de S12/S13: los
    colores de correlación (``link_colors``) y el mapa de temperatura del
    heatmap (``cmap``). Cada uno con su regla.
    """
    for eje, colores in (
        ("block_colors", palette.block_colors),
        ("group_colors", palette.group_colors),
    ):
        invalidos = {
            nombre: color
            for nombre, color in colores.items()
            if not es_color_valido(color)
        }
        if invalidos:
            raise PythomicsError(
                ErrorCode.E_INVALID_COLOR,
                detail={
                    "axis": eje,
                    "invalid_colors": invalidos,
                    "allowed_formats": [
                        "#RGB",
                        "#RRGGBB",
                        "#RRGGBBAA",
                        "matplotlib_color_name",
                    ],
                },
            )

    _validar_colores_de_correlacion(palette.link_colors)
    _validar_colormap(palette.cmap)


def _validar_colores_de_correlacion(colores: list[str]) -> None:
    """Los colores de correlación son exactamente dos: positivo y negativo.

    Se acepta la lista **vacía** (mandan los defaults de la biblioteca) o
    una de **exactamente dos** colores válidos (S13.2). Cualquier otro
    largo, o un color que no sea un hexadecimal ni un nombre de matplotlib,
    se rechaza con 422: es el mismo criterio que el de los otros ejes de la
    paleta, así que el error es ``E_INVALID_COLOR``.
    """
    if not colores:
        return

    if len(colores) != 2:
        raise PythomicsError(
            ErrorCode.E_INVALID_COLOR,
            detail={
                "axis": "link_colors",
                "expected_length": 2,
                "received_length": len(colores),
                "allowed_formats": [
                    "#RGB",
                    "#RRGGBB",
                    "#RRGGBBAA",
                    "matplotlib_color_name",
                ],
            },
        )

    invalidos = {
        str(indice): color
        for indice, color in enumerate(colores)
        if not es_color_valido(color)
    }
    if invalidos:
        raise PythomicsError(
            ErrorCode.E_INVALID_COLOR,
            detail={
                "axis": "link_colors",
                "invalid_colors": invalidos,
                "allowed_formats": [
                    "#RGB",
                    "#RRGGBB",
                    "#RRGGBBAA",
                    "matplotlib_color_name",
                ],
            },
        )


def _validar_colormap(cmap: str | None) -> None:
    """El mapa de temperatura tiene que estar en la lista permitida.

    El mapa viaja al heatmap y lo usa seaborn: un nombre que matplotlib no
    conoce rompería el dibujo del job (S12.2). La lista es estática y
    acotada (S12.4); un nombre fuera de ella se rechaza con 422 y con su
    propio código (``E_INVALID_COLORMAP``): no es lo mismo que un color
    inválido, y el renderer traduce por código.
    """
    if cmap is None:
        return

    if not es_colormap_valido(cmap):
        raise PythomicsError(
            ErrorCode.E_INVALID_COLORMAP,
            detail={
                "cmap": cmap,
                "allowed": list(MAPAS_COLOR_MATPLOTLIB),
            },
        )


def _bloques_seleccionados(receta: Dataset, nombres: list[str]) -> list[BlockRef]:
    """Devuelve los bloques de la receta pedidos por el cliente, en su orden.

    El orden de la petición importa: el **primer bloque seleccionado** fija el
    orden canónico de las muestras (el que usa R).

    Un nombre que no es un bloque de la receta es ``E_UNKNOWN_BLOCK``: no se
    alinea contra un bloque que no existe. Un nombre repetido se cuenta una
    sola vez.
    """
    por_nombre = {bloque.name: bloque for bloque in receta.blocks}
    elegidos: list[BlockRef] = []
    ya_elegidos: set[str] = set()

    for nombre in nombres:
        bloque = por_nombre.get(nombre)
        if bloque is None:
            raise PythomicsError(
                ErrorCode.E_UNKNOWN_BLOCK,
                detail={
                    "block": nombre,
                    "available_blocks": sorted(por_nombre),
                },
            )
        if nombre in ya_elegidos:
            continue
        ya_elegidos.add(nombre)
        elegidos.append(bloque)

    return elegidos


def _validar_bloque_del_target(receta: Dataset, bloques: list[BlockRef]) -> None:
    """Exige que el bloque de la variable de clase esté en la alineación.

    Si el archivo de phenotypes no se alinea por ID, el vector de clase
    tendría que venir por posición y la clase se asignaría a la muestra
    equivocada: el modelo corre y las métricas no significan nada (S39).

    Solo aplica a las recetas supervisadas: una receta sin variable de clase
    se puede alinar con los bloques que el usuario elija.
    """
    target = receta.target
    if target is None:
        return

    alineados = {bloque.name for bloque in bloques}
    if target.block in alineados:
        return

    raise PythomicsError(
        ErrorCode.E_TARGET_BLOCK_NOT_ALIGNED,
        detail={
            "block": target.block,
            "aligned_blocks": sorted(alineados),
        },
    )


def _calcular_alineacion(
    bloques: list[BlockRef], confirmed: bool
) -> Alignment:
    """Calcula la intersección de IDs y el reporte de descartadas.

    No abre ningún archivo: los IDs de muestra de cada bloque ya están en la
    receta (S29).

    ``bloques`` nunca llega vacío: la petición exige al menos un bloque y un
    nombre que no pertenece a la receta es un error, no un bloque omitido.
    """
    comunes = set(bloques[0].sample_ids)
    for bloque in bloques[1:]:
        comunes &= set(bloque.sample_ids)

    if not comunes:
        raise PythomicsError(
            ErrorCode.E_NO_COMMON_SAMPLES,
            detail={
                "blocks": [bloque.name for bloque in bloques],
                "n_common": 0,
            },
        )

    # Orden canónico: el del primer bloque, filtrado a la intersección.
    muestra_ids = [
        identificador
        for identificador in bloques[0].sample_ids
        if identificador in comunes
    ]

    # Descartadas: lo que le sobra a cada bloque. Todos los bloques
    # alineados aparecen en el diccionario, aunque no descarten nada: la UI
    # muestra el recuento de forma uniforme.
    descartadas = {
        bloque.name: [
            identificador
            for identificador in bloque.sample_ids
            if identificador not in comunes
        ]
        for bloque in bloques
    }

    return Alignment(
        sample_ids=muestra_ids,
        discarded=descartadas,
        confirmed=confirmed,
    )


@app.get(
    "/v1/jobs/{job_id}/",
    response_model=Job,
    status_code=status.HTTP_200_OK,
)
def obtener_job(request: Request, job_id: str) -> Job:
    """Devuelve el estado, el progreso y el resultado de un job.

    El identificador se valida antes de construir la ruta del directorio. Los
    archivos del protocolo se leen en cada consulta, de modo que el resultado
    y el error no dependen solo del estado en memoria.
    """
    manager: JobManager = request.app.state.JOB_MANAGER
    return manager.get(job_id)


@app.delete(
    "/v1/jobs/{job_id}/",
    response_model=JobAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def cancelar_job(request: Request, job_id: str) -> JobAccepted:
    """Cancela un job.

    Si el cálculo ya está corriendo, se mata el proceso hijo. Como R vive
    embebido en ese proceso, no hay que terminar un proceso de R aparte.
    """
    manager: JobManager = request.app.state.JOB_MANAGER
    manager.cancel(job_id)
    return JobAccepted(job_id=job_id)


@app.get("/v1/files/{job_id}/{name}.png")
def obtener_figura(request: Request, job_id: str, name: str) -> FileResponse:
    """Sirve una figura PNG que pertenece al directorio del job.

    El identificador y el nombre se validan antes de resolver la ruta. La
    comprobación final de contención impide que un symlink o un nombre con
    traversal haga salir la lectura del directorio del job.
    """
    manager: JobManager = request.app.state.JOB_MANAGER
    resuelto = _resolver_artefacto(manager, job_id, name, ".png")
    return FileResponse(resuelto, media_type="image/png")


@app.get("/v1/artefactos/{job_id}/{name}.pdf")
def obtener_artefacto(request: Request, job_id: str, name: str) -> FileResponse:
    """Sirve un artefacto PDF de un job (el reporte).

    La ruta es **aditiva**: la de las figuras queda intacta. Las dos usan el
    mismo resolvedor, con la misma contención anti-traversal.
    """
    manager: JobManager = request.app.state.JOB_MANAGER
    resuelto = _resolver_artefacto(manager, job_id, name, ".pdf")
    return FileResponse(resuelto, media_type="application/pdf")


def _resolver_artefacto(
    manager: JobManager,
    job_id: str,
    name: str,
    extension: str,
) -> Path:
    """Resuelve un archivo del directorio de un job, sin salir de él.

    Es el resolvedor compartido por las dos rutas de artefactos (las figuras
    PNG y el PDF del reporte). La contención se comprueba por partida doble:
    el nombre tiene que ser un nombre de archivo (nada de rutas) y el
    archivo resuelto tiene que estar dentro del directorio del job.
    """
    paths = JobPaths.for_job(manager.root, job_id)

    if (
        not name
        or name != Path(name).name
        or "/" in name
        or "\\" in name
    ):
        raise PythomicsError(
            ErrorCode.E_JOB_NOT_FOUND,
            detail={"job_id": job_id, "name": name},
        )

    candidato = paths.directory / f"{name}{extension}"
    try:
        raiz = manager.root.resolve()
        base = paths.directory.resolve()
        resuelto = candidato.resolve()
    except OSError as exc:
        raise PythomicsError(
            ErrorCode.E_JOB_NOT_FOUND,
            detail={"job_id": job_id, "name": name, "reason": str(exc)},
        ) from exc

    if (
        base.parent != raiz
        or base not in resuelto.parents
        or not resuelto.is_file()
    ):
        raise PythomicsError(
            ErrorCode.E_JOB_NOT_FOUND,
            detail={"job_id": job_id, "name": name},
        )

    return resuelto


@app.post(
    "/v1/rag/index",
    response_model=RagIndexResponse,
    status_code=status.HTTP_200_OK,
)
def construir_indice_rag(
    request: Request, payload: RagIndexRequest
) -> RagIndexResponse:
    """(Re)construye el índice RAG local.

    El índice vive dentro del directorio de datos del backend y combina el
    conocimiento curado con resúmenes de resultados de jobs completados. Es una
    operación explícita: la primera carga de embeddings puede tardar.
    """
    _requerir_rag("/v1/rag/index")
    try:
        _, stats = _rag.build_or_load_index(
            data_dir=request.app.state.DATA_DIR,
            rebuild=True,
            include_jobs=payload.include_jobs,
        )
    except Exception as exc:
        raise PythomicsError(
            ErrorCode.E_RAG_INDEX_NOT_READY,
            detail={"reason": str(exc)},
        ) from exc

    return RagIndexResponse(
        documents=int(stats.get("documents", 0)),
        chunks=int(stats.get("chunks", 0)),
        index_dir=str(stats.get("index_dir", "")),
    )


@app.post(
    "/v1/rag/chat",
    response_model=RagChatResponse,
    status_code=status.HTTP_200_OK,
)
def chat_rag(
    request: Request,
    payload: RagChatRequest,
    x_pythomics_llm_key: str | None = Header(default=None, alias=LLM_KEY_HEADER),
) -> RagChatResponse:
    """Responde preguntas sobre interpretación usando RAG + LLM local.

    Si se indica ``job_id``, se valida que el job esté completado y se añade su
    resultado agregado como contexto. No se envían matrices crudas al LLM.

    La clave del proveedor llega por cabecera y se usa solo para esta
    consulta: no se guarda en disco ni en la configuración.
    """
    _requerir_rag("/v1/rag/chat")
    if payload.job_id:
        manager: JobManager = request.app.state.JOB_MANAGER
        job = manager.get(payload.job_id)
        if job.status != "completed" or job.result is None:
            raise PythomicsError(
                ErrorCode.E_JOB_RESULT_NOT_FOUND,
                detail={"job_id": payload.job_id, "status": job.status},
            )

    try:
        # El proveedor y el modelo los elige el usuario: el chat tiene que
        # hablar con el mismo cliente que el reporte, no con el global.
        from app.llm.cliente import cliente_configurado

        cliente = cliente_configurado(
            api_key=x_pythomics_llm_key or None,
            data_dir=request.app.state.DATA_DIR,
        )
        out = _rag.answer_question(
            payload.question,
            job_id=payload.job_id,
            language=payload.language,
            top_k=payload.top_k,
            proveedor=cliente,
            api_key=x_pythomics_llm_key or None,
        )
    except Exception as exc:
        # Causas típicas: Ollama apagado, modelo no descargado o índice ausente.
        raise PythomicsError(
            ErrorCode.E_RAG_LLM_UNAVAILABLE,
            detail={"reason": str(exc)},
        ) from exc

    return RagChatResponse(
        answer=out["answer"],
        sources=[RagSource(**source) for source in out.get("sources", [])],
    )


@app.post(
    "/v1/reporte/",
    response_model=JobAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def crear_reporte(
    request: Request,
    payload: ReportRequest,
    x_pythomics_llm_key: str | None = Header(default=None, alias=LLM_KEY_HEADER),
) -> JobAccepted:
    """Encola el reporte PDF de un job de análisis ya terminado.

    El reporte es un **job**: se genera en el proceso hijo, en su propia cola
    (para no bloquear los análisis mientras consulta al LLM). El PDF es uno
    por análisis (``reporte.pdf`` en el directorio del job de análisis), así
    que regenerarlo reescribe el mismo archivo.

    La parte determinista no necesita el stack RAG: solo la narrativa del
    LLM lo pide, y si se pide sin stack, el error es el del LLM no
    disponible.
    """
    manager: JobManager = request.app.state.JOB_MANAGER

    if payload.include_llm_narrative:
        # El guard va antes que la búsqueda del job: si la narrativa no se
        # puede dar, el usuario lo sabe ya, sin esperar por el job.
        _requerir_rag_narrativa("/v1/reporte/")

    job = manager.get(payload.job_id)
    if job.status != "completed" or job.result is None:
        raise PythomicsError(
            ErrorCode.E_JOB_RESULT_NOT_FOUND,
            detail={"job_id": payload.job_id, "status": job.status},
        )

    store: DatasetStore = request.app.state.DATASET_STORE
    nombre = _nombre_de_la_receta(store, manager.dataset_id(payload.job_id))

    job_id = manager.create_report(
        analysis_job_id=payload.job_id,
        analysis_dir=manager.root / payload.job_id,
        language=payload.language,
        include_llm_narrative=payload.include_llm_narrative,
        dataset_name=nombre,
        llm_key=x_pythomics_llm_key or None,
    )
    return JobAccepted(job_id=job_id)


def _nombre_de_la_receta(store: DatasetStore, dataset_id: str | None) -> str:
    """El nombre real de la receta del análisis, si todavía existe.

    Lo resuelve el proceso de la API: el hijo no alcanza el registro de
    recetas. La receta no tiene campo de nombre, así que lo que se puede
    resolver es su identificador.
    """
    if not dataset_id:
        return ""

    try:
        receta = store.get(dataset_id)
    except PythomicsError:
        return ""

    return receta.id


#: Los modelos que necesitan variable de clase (supervisados).
MODELOS_SUPERVISADOS = {"DIABLO", "sPLS-DA"}


def _validar_bloques_del_rcc(
    bloques: list[BlockRef],
    x_block: str | None,
    y_block: str | None,
) -> None:
    """Exige dos bloques de variables distintos para el RCC (S11).

    El RCC relaciona dos bloques: los dos tienen que existir en la receta,
    ser bloques de variables (no tablas de metadatos) y ser distintos.

    El error es propio (``E_RCC_BLOCKS_INVALID``, 422) y lleva su ``reason``:
    un bloque que no existe no es lo mismo que dos bloques iguales.
    """
    por_nombre = {bloque.name: bloque for bloque in bloques}

    for nombre in (x_block, y_block):
        if nombre is None or nombre not in por_nombre:
            raise PythomicsError(
                ErrorCode.E_RCC_BLOCKS_INVALID,
                detail={
                    "reason": "rcc_unknown_block",
                    "block": nombre,
                    "x_block": x_block,
                    "y_block": y_block,
                    "available_blocks": sorted(por_nombre),
                },
            )

    if x_block == y_block:
        raise PythomicsError(
            ErrorCode.E_RCC_BLOCKS_INVALID,
            detail={
                "reason": "rcc_same_block",
                "x_block": x_block,
                "y_block": y_block,
            },
        )

    for nombre, campo in ((x_block, "x_block"), (y_block, "y_block")):
        if por_nombre[nombre].role != "block":
            raise PythomicsError(
                ErrorCode.E_RCC_BLOCKS_INVALID,
                detail={
                    "reason": "rcc_not_variable_block",
                    "block": nombre,
                    "field": campo,
                    "x_block": x_block,
                    "y_block": y_block,
                },
            )


def _slug_de_modelo(model_type: str) -> str:
    """El nombre canónico en minúsculas, sin guiones: ``sPLS-DA`` -> ``splsda``."""
    return model_type.lower().replace("-", "")


@app.post(
    "/v1/model/",
    response_model=JobAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
async def ejecutar_modelo(
    request: Request,
    payload: ModelRequest,
) -> JobAccepted:
    """Acepta un modelo y lo entrega a la cola serial de jobs.

    La API solo valida la receta y crea la especificación del trabajo. La
    materialización de las matrices y el ajuste del modelo ocurren en un
    proceso hijo, que se consulta con ``GET /v1/jobs/{job_id}/``.
    """
    store: DatasetStore = request.app.state.DATASET_STORE
    receta = store.get(payload.dataset_id)
    if payload.target is not None:
        _validar_target(receta.blocks, payload.target)
    if payload.model_type == "RCC":
        _validar_bloques_del_rcc(
            receta.blocks, payload.x_block, payload.y_block
        )

    capabilities = await probe_capabilities_async()
    if payload.model_type == "DIABLO":
        # El DIABLO es **Python puro** (el modelo nativo de la biblioteca):
        # no necesita R ni el paquete de mixOmics.
        if not capabilities.pythomics:
            raise PythomicsError(
                ErrorCode.E_R_NOT_AVAILABLE,
                detail={
                    "model_type": payload.model_type,
                    "capability": "pythomics",
                },
            )
    elif not capabilities.pythomics:
        raise PythomicsError(
            ErrorCode.E_R_NOT_AVAILABLE,
            detail={
                "model_type": payload.model_type,
                "capability": "pythomics",
            },
        )

    # El DIABLO y el sPLS-DA son supervisados: sin variable de clase no hay
    # nada que ajustar. Se comprueba acá, antes de encolar, para que el
    # usuario reciba el error en la respuesta y no en el polling del job.
    target = payload.target if payload.target is not None else receta.target
    if payload.model_type in MODELOS_SUPERVISADOS and target is None:
        raise PythomicsError(
            ErrorCode.E_TARGET_COLUMN_MISSING,
            detail={
                "reason": f"{_slug_de_modelo(payload.model_type)}_requires_target",
                "model_type": payload.model_type,
            },
        )

    manager: JobManager = request.app.state.JOB_MANAGER
    job_id = manager.create(receta, payload)
    return JobAccepted(job_id=job_id)


@app.post(
    "/v1/model_llm/",
    response_model=RagChatResponse,
    status_code=status.HTTP_200_OK,
)
def ejecutar_modelo_llm(
    request: Request,
    payload: RagChatRequest,
    x_pythomics_llm_key: str | None = Header(default=None, alias=LLM_KEY_HEADER),
) -> RagChatResponse:
    """Alias de compatibilidad: análisis preliminar asistido por LLM local.

    Ejecuta el mismo flujo RAG que ``/v1/rag/chat``. Se mantiene la ruta para
    no romper clientes que ya la tenían prevista, pero sin servicios externos.

    La cabecera de la clave se declara y se pasa: al llamar a ``chat_rag``
    como función de Python, el valor por defecto de FastAPI (``Header(None)``)
    llegaría como un objeto y no como una cadena.
    """
    _requerir_rag("/v1/model_llm/")
    return chat_rag(request, payload, x_pythomics_llm_key)


# ─────────────────────────────────────────────────────────────────────────────
# Proveedores de LLM (P3)
#
# RNF-S-1: la API key **nunca** se guarda en el backend. Llega por cabecera en
# cada request (la manda el proceso Electron, que la tiene en el keyring del
# SO), se usa para esa llamada y se descarta. Lo que se guarda es solo la
# referencia: qué proveedor y qué modelo.
#
# Estas rutas no mandan datos del análisis a ningún lado: solo le preguntan al
# proveedor qué modelos tiene (RB-9).
# ─────────────────────────────────────────────────────────────────────────────


@app.get(
    "/v1/rag/estado",
    response_model=RagEstadoResponse,
    status_code=status.HTTP_200_OK,
)
def estado_rag() -> RagEstadoResponse:
    """El estado de la pieza de RAG: dependencias e índice vectorial.

    Responde **siempre**, también en una build sin el stack de RAG: la UI
    necesita poder decir "aquí falta algo" sin que la consulta falle.
    """
    indice = resolve_rag_index_dir() / "docstore.json"
    return RagEstadoResponse(
        disponible=_rag is not None,
        indice=indice.is_file(),
        modelo_embeddings=os.environ.get(
            "PYTHOMICS_EMBED_MODEL",
            "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        ),
    )


@app.get(
    "/v1/llm/proveedores",
    response_model=LLMProveedoresResponse,
    status_code=status.HTTP_200_OK,
)
def listar_proveedores_llm() -> LLMProveedoresResponse:
    """Los proveedores de LLM que la app conoce."""
    from app.llm.proveedores import resumen_de_proveedores

    return LLMProveedoresResponse(proveedores=resumen_de_proveedores())


@app.get(
    "/v1/llm/modelos",
    response_model=LLMModelosResponse,
    status_code=status.HTTP_200_OK,
)
def listar_modelos_llm(
    proveedor: str,
    x_pythomics_llm_key: str | None = Header(default=None, alias=LLM_KEY_HEADER),
) -> LLMModelosResponse:
    """Los modelos que ofrece un proveedor.

    Es también el "probar conexión": si el proveedor no responde, la respuesta
    lo dice en vez de fallar.
    """
    from app.llm.modelos import ErrorDeProveedor, estado_del_proveedor
    from app.llm.proveedores import obtener_proveedor

    encontrado = obtener_proveedor(proveedor)
    if encontrado is None:
        raise PythomicsError(
            ErrorCode.E_LLM_PROVIDER_UNKNOWN,
            detail={"proveedor": proveedor, "conocidos": sorted(_ids_de_proveedores())},
        )
    if encontrado.requiere_clave and not x_pythomics_llm_key:
        raise PythomicsError(
            ErrorCode.E_LLM_KEY_MISSING,
            detail={"proveedor": encontrado.id},
        )

    estado = estado_del_proveedor(encontrado, api_key=x_pythomics_llm_key)
    if not estado["alcanzable"]:
        raise PythomicsError(
            ErrorCode.E_LLM_PROVIDER_UNREACHABLE,
            detail={
                "proveedor": encontrado.id,
                "base_url": encontrado.base_url,
                "motivo": estado["detalle"],
            },
        )
    return LLMModelosResponse(
        proveedor=encontrado.id,
        alcanzable=True,
        modelos=list(estado["modelos"]),
        detalle=None,
    )


@app.get(
    "/v1/llm/config",
    response_model=LLMConfig,
    status_code=status.HTTP_200_OK,
)
def leer_config_llm(request: Request) -> LLMConfig:
    """La elección actual del usuario: proveedor y modelo."""
    from app.llm.config import leer_configuracion

    configuracion = leer_configuracion(request.app.state.DATA_DIR)
    return LLMConfig(
        proveedor=configuracion.proveedor,
        modelo=configuracion.modelo,
        base_url=configuracion.base_url,
    )


@app.post(
    "/v1/llm/config",
    response_model=LLMConfig,
    status_code=status.HTTP_200_OK,
)
def guardar_config_llm(request: Request, payload: LLMConfigRequest) -> LLMConfig:
    """Guarda la elección del proveedor y el modelo.

    No lleva la API key: esa nunca se escribe en el backend (RNF-S-1).
    """
    from app.llm.config import ConfiguracionLLM, guardar_configuracion
    from app.llm.proveedores import obtener_proveedor

    if obtener_proveedor(payload.proveedor) is None:
        raise PythomicsError(
            ErrorCode.E_LLM_PROVIDER_UNKNOWN,
            detail={"proveedor": payload.proveedor, "conocidos": sorted(_ids_de_proveedores())},
        )

    configuracion = ConfiguracionLLM(
        proveedor=payload.proveedor,
        modelo=payload.modelo,
        base_url=payload.base_url,
    )
    guardar_configuracion(configuracion, request.app.state.DATA_DIR)
    return LLMConfig(
        proveedor=configuracion.proveedor,
        modelo=configuracion.modelo,
        base_url=configuracion.base_url,
    )


def _ids_de_proveedores() -> list[str]:
    """Los ids de proveedor conocidos (para los mensajes de error)."""
    from app.llm.proveedores import registro_de_proveedores

    return list(registro_de_proveedores())
