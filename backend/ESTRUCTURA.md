# Backend mixOmics-app

[Universidad de Concepción](https://img.shields.io/badge/Universidad_de_Concepción-UdeC-yellow)]

Esta parte es un ejecutable, lo principal es entender que hace el backend y los endpoints que se utilizan. 
Se piensa dejar esto para que el front sepa que datos entregar y en que formato.

El backend **valida, orquesta y serializa**: no calcula. El cálculo vive en el
worker (un proceso hijo) y las matrices nunca se materializan en la API. El
renderer nunca habla con este servidor: todo pasa por el proxy del proceso
Electron (`window.pyxAPI` → `api:request` → `fetch` a `127.0.0.1:8501`).

## Endpoints

| Endpoint | Método |Descripción |
|----------|--------|------------|
|`/v1/health`| GET | Enpoint para comprobar conexión|
|`/v1/archivos/`| GET | Endpoint para listar archivos subidos|
|`/v1/archivos/`| POST | Endpoint para subir un bloque CSV/TSV (multipart, campo `file`), con validación de la ingesta|
|`/v1/archivos/`| DELETE | Endpoint para borrar archivos|
|`/v1/reporte/`| POST | Endpoint para generar el reporte PDF local de un job completado. Responde `501` si la imagen no incluye las dependencias de RAG (`PYTHOMICS_RAG=0`, el default)|
|`/v1/model/`| POST | Endpoint para encolar un análisis y recibir su `job_id`|
|`/v1/jobs/{job_id}/`| GET | Endpoint para consultar el estado, el progreso y el resultado de un job|
|`/v1/jobs/{job_id}/`| DELETE | Endpoint para cancelar un job y terminar su proceso hijo|
|`/v1/files/{job_id}/{name}.png`| GET | Endpoint para servir una figura generada por un job|
|`/v1/model_llm/`| POST | Alias de `/v1/rag/chat`: análisis preliminar asistido por LLM local a través de los biomarcadores. Responde `501` en builds sin RAG|
|`/v1/rag/index`| POST | (Re)construye el índice RAG local desde `backend/knowledge/` y los resultados de jobs. Responde `501` en builds sin RAG|
|`/v1/rag/chat`| POST | Pregunta/respuesta sobre interpretación con RAG + LLM local (Ollama en loopback). Responde `501` en builds sin RAG|
|`/v1/artefactos/{job_id}/{name}.pdf`| GET | Endpoint para servir un artefacto del job (el reporte PDF)|
|`/v1/llm/proveedores`| GET | Los proveedores de LLM que la app conoce (Ollama local, OpenRouter, OpenAI, Groq)|
|`/v1/llm/modelos`| GET | Los modelos que ofrece un proveedor. Si el proveedor exige clave, la recibe por la cabecera `X-Pythomics-LLM-Key`; sin ella responde `401` (`E_LLM_KEY_MISSING`)|
|`/v1/llm/config`| GET | La elección actual de proveedor y modelo (nunca incluye la clave)|
|`/v1/llm/config`| POST | Guarda la elección de proveedor y modelo en `DATA_DIR/llm.json`. **Nunca guarda la clave**|
|`/v1/rag/estado`| GET | El estado de la pieza de RAG: si la build trae las dependencias y si el índice vectorial ya está construido. Responde siempre, incluso sin el stack de RAG|
|`/v1/datasets/`| POST | Endpoint para crear una receta de datos (bloques y variable de clase)|
|`/v1/datasets/`| GET | Endpoint para listar las recetas guardadas|
|`/v1/datasets/{dataset_id}/`| GET | Endpoint para obtener una receta de datos|
|`/v1/datasets/{dataset_id}/target/`| POST | Endpoint para fijar (o cambiar) la variable de clase de una receta|
|`/v1/datasets/{dataset_id}/align/`| POST | Endpoint para alinear los bloques de una receta por ID de muestra (RF-2)|
|`/v1/datasets/{dataset_id}/palette/`| POST | Endpoint para guardar la paleta de colores de las figuras de una receta|
|`/v1/datasets/{dataset_id}/target/values/`| GET | Endpoint para listar los valores distintos de la variable de clase (para elegir sus colores)|
|`/v1/datasets/{dataset_id}/`| DELETE | Endpoint para borrar una receta de datos|

### Autenticación

**Toda ruta exige el token compartido**: la cabecera `X-Pythomics-Token`. El
token lo genera el proceso Electron al arrancar (`crypto.randomBytes(32)`) y
viaja por el canal del spawn del backend, en la variable de entorno
`PYTHOMICS_API_TOKEN`. Sin el token la API responde `401` con el sobre de
error uniforme.

No es paranoia: escuchar en `127.0.0.1` no vuelve privado al backend. CORS
cerrado impide que una página web **lea** la API, pero no que le **escriba**:
sin una segunda barrera, cualquier página abierta por el usuario podría hacer
`POST /v1/archivos/` y subir o pisar archivos.

### La clave del proveedor de LLM

La clave del proveedor externo (OpenRouter, OpenAI, Groq) **nunca pasa por
este backend**: viaja en la cabecera `X-Pythomics-LLM-Key` y el backend la
usa para hablar con el proveedor. Sin esa cabecera, las rutas que lo
necesitan responden `401` (`E_LLM_KEY_MISSING`).

El **almacén de secretos del sistema operativo es opcional**. La app de
escritorio la custodia así:

- **Con almacén** (keyring del SO): la clave se cifra con `safeStorage` y se
  guarda en el `userData` del usuario (modo `0600`).
- **Sin almacén** (Linux sin `libsecret`, VM, contenedor, CI): la clave se
  guarda **solo en la memoria del proceso principal**, no se escribe nada en
  disco y se pierde al cerrar la app. El proveedor se puede usar igual: hay
  que escribir la clave de nuevo en cada arranque.

En los dos casos el backend ve exactamente lo mismo: la cabecera. La clave
viaja **solo** por las 4 rutas que la necesitan (`/v1/llm/modelos`,
`/v1/rag/chat`, `/v1/model_llm/` y `/v1/reporte/`) y **solo** si el backend
es local (loopback): mandarla a un host remoto la expondría.

### Sobre de error

Los errores de dominio se devuelven como código, nunca como mensaje traducido
(el renderer traduce el `message_key` con su catálogo de i18n):

```json
{ "error": { "code": "E_DUPLICATE_SAMPLES", "message_key": "errors.duplicateSamples",
             "detail": { "file": "nutrimouse_gene.csv", "duplicates": ["S1", "S7"] } } }
```

El registro completo de códigos está en `app/errors.py`.

---

## Ingesta de bloques (RF-1)

`POST /v1/archivos/` recibe **multipart/form-data** con el campo `file`. El
archivo lo lee el proceso Electron, no el renderer: el renderer manda la ruta y
el cuerpo multipart se arma leyendo el archivo del disco.

La convención de columnas es la de Python: **una fila por muestra, una columna
por variable, y la primera columna es el ID de muestra**.

La validación ocurre **antes** de guardar, y si el archivo no la pasa se borra
(no queda basura en el directorio de datos):

| Código | HTTP | Qué detecta |
|---|---|---|
| `E_FILE_EXTENSION` | 400 | La extensión no es `.csv` ni `.tsv` (RB-14) |
| `E_EMPTY_FILE` | 400 | El archivo está vacío o es ilegible |
| `E_MALFORMED_FILE` | 400 | Una fila tiene más o menos campos que el encabezado (indica línea, esperados y encontrados) |
| `E_MISSING_VALUES` | 400 | Hay celdas vacías: sin ellas el modelo devolvería resultados plausibles pero incorrectos |
| `E_DUPLICATE_SAMPLES` | 409 | Hay IDs de muestra duplicados (RB-1); se listan los duplicados |

**Las columnas no numéricas no rechazan la carga**: se registran y se listan
como advertencia (`W_NON_NUMERIC_COLUMNS`, solo en el caso mixto). El **rol**
del archivo (bloque de variables o tabla de metadata) lo declara el cliente,
no el tipo de las columnas: los fenotipos de mixOmics vienen codificados como
enteros, así que una tabla de phenotypes puede tener todas sus columnas
numéricas.

La respuesta informa **hechos**, no juicios: `n_variables` (total),
`n_numeric_variables` (cuántas son numéricas por dtype) y `columns` (los
nombres de todas las columnas de variables, topeadas a 100), para que la
pantalla de configuración ofrezca elegir la columna de clase. El `preview` va
como strings y truncado (5 filas × 8 columnas).

---

## Recetas de datos (datasets)

Un dataset es una **receta**, nunca las matrices: el backend guarda las rutas de
los archivos, su forma, los IDs de muestra, la clasificación de columnas
(numéricas o categóricas) y las decisiones tomadas (variable de clase). Las
matrices crudas no se materializan en la API; el worker es el único que las
carga.

| Concepto | Detalle |
|----------|---------|
| Identificador | `ds_` + 12 hexadecimales (`ds_a1b2c3d4e5f6`). Se valida con un patrón estricto **antes** de construir cualquier ruta: un identificador con otro formato nunca llega al disco |
| Persistencia | Un JSON por receta en `<data_dir>/datasets/<id>.json`, escrito de forma atómica (a un `.tmp` y luego renombrado) |
| Bloques | El cliente manda el **nombre** del archivo, nunca la ruta. El backend resuelve el nombre dentro de su propio directorio de datos y lo parsea con la misma validación de la ingesta |
| Rol del bloque | Lo declara el cliente (`block` o `metadata`); no se deduce del tipo de las columnas |
| Variable de clase | `target` = bloque + columna. En la alta se comprueba que el bloque sea uno de la receta; la columna se valida en la solicitud de modelo |
| Errores | `E_UNKNOWN_BLOCK` (404) si el nombre no resuelve a un archivo propio, `E_UNKNOWN_DATASET` (404) si la receta no existe, `E_TARGET_COLUMN_MISSING` (422) si el bloque del target no está en la receta |

---

## Paleta de las figuras

Los colores de las figuras son **presentacionales**: no cambian ni un número
del análisis, así que la paridad numérica (RB-8) no se ve afectada. La paleta
vive **en la receta** (`palette`), no en la solicitud de modelo: el usuario la
configura una vez por proyecto y todas las corridas de esa receta salen con
los mismos colores.

| Concepto | Detalle |
|----------|---------|
| Solicitud | `{"block_colors": {"gene": "#e6194b"}, "group_colors": {"control": "#4363d8"}, "link_colors": ["#e6194b", "#4363d8"], "cmap": "coolwarm"}`. Los cuatro campos son opcionales: si no viene ninguno, la receta usa los defaults |
| Un color por bloque | `block_colors` mapea **nombre de bloque omico** → color. El número de bloques lo impone la receta: los bloques con rol `block` |
| Un color por clase | `group_colors` mapea **valor de la variable de clase** → color. Las clases se listan con `GET /v1/datasets/{dataset_id}/target/values/`, que lee **solo** esa columna del archivo y devuelve **hasta 64** valores en orden de aparición |
| Correlaciones | `link_colors` es una lista de **exactamente dos** colores: `[positivo, negativo]`. Rige los enlaces del círculo de correlaciones y de la red de relevancia (que se dibuja con `network()`, el sustituto del `plot_network` deprecado). Vacía = los defaults de la biblioteca (`#CE671C` y `#343434`) |
| Escala de temperatura | `cmap` es el **nombre** de un mapa de matplotlib (11 opciones). Rige el heatmap (CIM) y su "Color Key", que es el mismo mapa. `null` = `Spectral_r`, el de siempre. No existe mapa editable a mano: se elige por nombre |
| Formato del color | Hexadecimal (`#RGB`, `#RRGGBB`, `#RRGGBBAA`) o nombre de color de matplotlib. Un color inválido se rechaza con **422** (`E_INVALID_COLOR`) y un mapa inexistente con **422** (`E_INVALID_COLORMAP`) en el borde de la API: ninguno de los dos llega al worker, que corre en un subproceso y moriría con un error opaco |
| Defaults | Sin paleta, las figuras usan `COLORES_BLOQUES` y `COLORES_CLASES` del backend, el `Set1` de seaborn en el sample plot, `Spectral_r` en el CIM y los dos enlaces de la biblioteca: **las figuras no cambian**. Una paleta **parcial** solo pisa lo que nombra |
| Dónde se aplica | El worker lee la paleta de la **receta** en el momento del análisis y la pasa a las 5 figuras de `pythomics.visualizations`: `plot_pca` (por clase), `plot_biomarkers` y `network` (por bloque) y `plot_cim` y `plot_circos` (por bloque y por clase). `plot_biomarkers` y `plot_circos` **solo** reciben `block_colors` cuando la receta tiene paleta: hoy ignoran el color de bloque, así que pasarlos siempre cambiaría la figura de hoy. `cmap` y `link_colors` se pasan **solo** si la receta los define, por la misma razón |
| Trazabilidad | La paleta usada (bloques, clases, `cmap` y `link_colors` **efectivos**) queda en el `provenance` del resultado (RB-7) |

---

## Alineación multi-bloque (RF-2)

`POST /v1/datasets/{dataset_id}/align/` alinea los bloques de una receta **por
ID de muestra y no por posición** (RB-3). La alineación es una **decisión
auditable**: queda registrada en la receta (`alignment`), no es un cálculo
silencioso.

**No materializa matrices.** La intersección se calcula desde la receta: cada
bloque ya tiene sus IDs de muestra, así que la API no abre ningún archivo
(S29). El worker es el único que carga los datos.

| Concepto | Detalle |
|----------|---------|
| Solicitud | `{"blocks": ["gene.csv", "lipid.csv"], "confirmed": true}`. `blocks` es la lista de nombres de los bloques a alinear, en orden, con al menos un elemento |
| Conjunto alineado | Los IDs de muestra presentes en **todos** los bloques seleccionados (intersección) |
| Orden canónico | El del **primer bloque seleccionado**, filtrado a la intersección. Es determinista y es el orden que usa R, así que la paridad numérica no depende del orden de los archivos |
| Descartes | Por bloque, los IDs que ese bloque tiene y que no están en la intersección. **Todos** los bloques alineados aparecen en el diccionario, aunque su lista esté vacía, para que la UI muestre el recuento de forma uniforme |
| Confirmación | `confirmed` registra si el usuario confirmó la alineación. Queda en la receta |
| Idempotencia | Llamarlo dos veces con los mismos bloques da el mismo resultado |
| Re-invocación | Llamarlo con menos bloques realinea: la intersección se recalcula con los bloques de la nueva llamada |
| Errores | `E_UNKNOWN_BLOCK` (404) si un nombre no es un bloque de la receta, `E_NO_COMMON_SAMPLES` (400) si la intersección queda vacía, `E_TARGET_BLOCK_NOT_ALIGNED` (422) si la receta tiene variable de clase y su bloque no está entre los alineados, `E_UNKNOWN_DATASET` (404) si la receta no existe |

**El bloque de la variable de clase tiene que estar alineado (S39).** Si el
archivo de phenotypes no se alinea por ID, el vector de clase tendría que
venir por posición y la clase se asignaría a la muestra equivocada: el modelo
corre y las métricas no significan nada. El backend lo rechaza con
`E_TARGET_BLOCK_NOT_ALIGNED` en vez de dejar pasar el error silencioso.

Respuesta (`Alignment`):

```json
{
  "sample_ids": ["S01", "S02", "..."],
  "discarded": {"gene.csv": ["S37"], "lipid.csv": ["S41", "S42"], "meta.csv": []},
  "confirmed": true
}
```

---

## Jobs y worker

`POST /v1/model/` recibe un `ModelRequest` y responde `202` con
`{"job_id": "job_<12 hex>"}`. El cálculo se ejecuta en un **proceso hijo**:
`python -m app.worker <spec.json>`, lanzado con el mismo intérprete de Python
que corre la API y con `backend/` como directorio de trabajo.

La cola es **serial**: solo un análisis se ejecuta a la vez. Los demás jobs
permanecen en `queued`, lo que evita multiplicar el pico de memoria y respeta
el límite de 4 GB. Los estados son `queued`, `running`, `completed`, `failed`
y `cancelled`.

| Endpoint | Comportamiento |
|----------|----------------|
| `POST /v1/model/` | Valida la receta, crea el directorio del job y encola el trabajo. Si el modelo necesita una dependencia que no está disponible, responde `503` con el sobre de error uniforme |
| `GET /v1/jobs/{job_id}/` | Devuelve el `Job` con estado, progreso, resultado y error. Lee `progress.json`, `result.json` y `error.json` del disco |
| `DELETE /v1/jobs/{job_id}/` | Responde `202`. Si el proceso hijo está corriendo, lo termina; R queda incluido en ese mismo proceso |
| `GET /v1/files/{job_id}/{name}.png` | Sirve un PNG contenido en el directorio del job. El identificador y el nombre se validan antes de resolver la ruta |

El proceso de la API **nunca importa `pythomics.models` ni `rpy2`**. La
disponibilidad se comprueba en un subproceso separado y el cálculo que carga
la biblioteca analítica ocurre únicamente en el worker hijo.

### Protocolo de archivos

Cada job vive en `<DATA_DIR>/jobs/<job_id>/`. El identificador tiene un
formato estricto (`job_` más 12 hexadecimales) y se valida antes de
construir cualquier ruta.

| Archivo | Contenido |
|---------|-----------|
| `spec.json` | Especificación completa: identificadores, receta, bloques, alineación, target, modelo y rutas de salida. Es legible para depurar el trabajo |
| `progress.json` | Etapa actual (`load`, `align`, `preprocess`, `fit`, `transform` o `figures`), índice base 0 y total de 6 etapas. Se reescribe de forma atómica |
| `result.json` | Resultado serializable del análisis |
| `error.json` | Error estructurado cuando el trabajo falla |
| `worker.log` | Salida estándar y de error del proceso hijo |

El preprocesamiento queda fuera del MVP: la etapa `preprocess` deja
constancia, pero no transforma los datos. `NipalsPCA` conserva sus valores
predeterminados (`center=True`, `scale=False`).

---

## Figuras

Las figuras se generan **en el worker**, nunca en la API: el proceso de
FastAPI no importa matplotlib ni `pythomics.visualizations` (S30). La etapa
`figures` del pipeline dibuja las figuras que corresponden al modelo.

| Modelo | Figuras | Biblioteca |
|--------|---------|------------|
| PCA | Un **sample plot** por bloque de variables (PC1 contra PC2) | `pythomics.visualizations.plot_pca` |
| DIABLO | Un **loading plot** (las variables con mayor \|loading\| por bloque) y un **círculo de correlaciones** | `pythomics.visualizations.plot_biomarkers` y `plot_circos` |
| RCC | Un **sample plot** (los dos paneles, X e Y), un **círculo de variables** (los dos paneles), un **loading plot** por bloque, el **barplot de las correlaciones canónicas** y el **arrow plot** entre las variantes de X y las de Y | `pythomics.visualizations.plot_indiv`, `plot_var` y `plot_arrow`; el barplot, `RCCResult.plot(type="barplot")`. El loading plot es propio de la app |

El sample plot **no** sirve para el DIABLO: `plot_pca` usa `model.variates_`,
que el wrapper de DIABLO no expone (sus variates salen de `transform()`).
El loading plot y el círculo sí usan la API de DIABLO/PLS
(`model.names_`, `model.get_biomarkers`, `model.loadings_`, `model.X_dict_` y
`model.transform`).

| Concepto | Detalle |
|----------|---------|
| Qué figura | El sample plot (PC1 contra PC2) de cada bloque de variables del PCA; el loading plot y el círculo de correlaciones del DIABLO |
| Dónde vive | En el directorio del job, como `<nombre>.png` |
| Cómo se llama | `scores_<bloque>` para el sample plot del PCA; `biomarkers` y `circos` para las figuras del DIABLO. En el RCC: `scores` (los dos paneles en una figura), `variables`, `biomarkers_<bloque>`, `canonical_correlations` y `arrow`. `Figure.name` es el nombre **sin** extensión (es el que se pide en la URL) y `Figure.path` es el archivo relativo al directorio del job |
| Kinds | El `Figure.kind` que devuelve la API: `pca` (sample plot), `biomarkers` (loading plot), `circos` (círculo del DIABLO), `heatmap` (CIM), `network` (red de relevancia), `variables` (círculo de variables), `correlations` (barplot de las correlaciones canónicas) y `arrow` (arrow plot). Los dos últimos son propios del RCC |
| Cómo se sirve | `GET /v1/files/{job_id}/{name}.png`, que solo sirve archivos del directorio del job |
| Con variable de clase | El sample plot se colorea por la clase: el frame de metadatos lleva la columna del target, con el índice en los IDs canónicos de muestra. En el círculo, cada clase tiene su color en el anillo de expresión |
| Sin variable de clase | El frame de metadatos va vacío, pero con **una fila por muestra**: la biblioteca concatena los scores con los metadatos, y un número de filas distinto deja filas en blanco en el gráfico |
| Un solo componente | El sample plot del PCA es bidimensional: con un solo componente no se genera figura (queda avisado en el `worker.log`) y el resultado del análisis no se pierde. El DIABLO sí dibuja sus dos figuras con un solo componente |
| Colores | Los colores salen de la receta: ver [Paleta de las figuras](#paleta-de-las-figuras). Sin paleta, cada figura usa su default de siempre |
| Resolución | Las figuras se guardan con `bbox_inches="tight"` (el margen vacío alrededor del dibujo no se guarda) y con el **dpi** que resuelve la app: **150** por defecto. El knob es la variable de entorno `PYTHOMICS_FIGURA_DPI`, que acepta un entero entre **72 y 600**. Un valor inválido (basura, 0, negativo o fuera de rango) **no** tumba el análisis: el worker avisa **una sola vez** en el `worker.log` y usa el default. El dpi se resuelve **una vez por corrida**: todas las figuras de un mismo job salen con la misma resolución |
| Trazabilidad de la resolución | El dpi **efectivo** de la corrida queda en `provenance.figura_dpi` (RB-7): es el valor del entorno cuando era válido, y el default cuando no lo era |

Por qué 150 y no 100 (el default de matplotlib) ni 300: el panel del renderer
muestra la figura en una columna de ~700 px CSS, y una pantalla 2x (Retina)
pide 1400 px de dispositivo. Una figura de 969 px (a 100 dpi) se ve estirada;
a 150 dpi la misma figura mide ~1454 px, o sea que es **nativa** en la
pantalla. Los 300 dpi son el objetivo de **impresión**, no de pantalla:
triplican el peso del archivo (~6 MB por figura de círculos) sin ganar nada
en un monitor.

El formato sigue siendo **PNG**: el vector (SVG/PDF) es otra unidad y no
está autorizada (S2.1).

### Avisos: cuando una figura no se pudo dibujar

En la ruta del **DIABLO**, cada figura se dibuja con respaldo
(`worker.py: _figura_con_respaldo`): si una falla, el job **sigue** y el
resultado sale con las figuras que sí se pudieron. Ese diseño es deliberado
(perder una figura es preferible a perder el análisis), pero sin aviso dejaba
al usuario con "3 figuras" sin poder distinguirlo de "este análisis produce 3
figuras".

| Concepto | Detalle |
|----------|---------|
| Dónde vive | `result.warnings`: una lista de `{code, message_key, detail}`. Job sano: `[]` (nunca `null`) |
| `W_FIGURE_RENDER_FAILED` | La figura levantó una excepción genérica al dibujarse. `message_key`: `result.warnings.figureRenderFailed` |
| `W_FIGURE_NO_SPACE` | La cadena de la excepción contiene un `OSError` con `errno == ENOSPC`. Se separa a propósito porque la acción es distinta: hay que liberar espacio, no reintentar tal cual. `message_key`: `result.warnings.figureNoSpace` |
| `detail` | Solo `{"figure": "heatmap"}`. El texto de la excepción **no** viaja al resultado: puede traer rutas del contenedor y no es traducible. El detalle crudo queda en `worker.log` |
| El aviso no puede tumbar el job | Construir el `FigureWarning` está envuelto en su propio `except`: si el aviso falla, se loguea y se omite |
| Namespace de las claves | `derive_warning_message_key` elige el prefijo **por el código**: `ingest.warnings.*` para avisos de carga y `result.warnings.*` para avisos del análisis. No es un argumento del llamador, para que nadie cruce las dos familias |
| Qué **no** se avisa | Las figuras que faltan **por diseño** (sample plot del PCA con un solo componente; CIM sin variables seleccionadas). Son ausencias esperadas; mezclarlas con fallos entrenaría para ignorar los avisos |
| Ruta del PCA | No tiene respaldo: si una figura del PCA falla, el job queda `failed` con `E_ANALYSIS_FAILED`. No se cambió esa semántica |
| Contrato | `backend/tests/contract.json` exige la **forma** de `result.warnings` en `responses.job`, no su presencia |

---

## DIABLO (RF-8)

El DIABLO es el modelo **supervisado** multi-bloque. Se ajusta con
`pythomics.models.DIABLOWrapper`, que llama a `block.splsda` de mixOmics en
R: el resultado **es** el de R, así que la paridad con mixOmics es inherente
y no se mide aparte (L20).

Como el cálculo ocurre en R, la API degrada a `503` antes de encolar cuando
la máquina no tiene R o no tiene el paquete `mixOmics` (S26). Si R falla
**durante** el job, el job queda en `failed` con un error claro
(`E_ANALYSIS_FAILED`) y la salida de R queda en el `worker.log` del job.

| Concepto | Detalle |
|----------|---------|
| Bloques de variables | Solo los bloques con rol `block`. La tabla de phenotypes aporta la clase, no variables |
| Variable de clase | Es obligatoria: sin `target` la solicitud se rechaza con `E_TARGET_COLUMN_MISSING` (422) y no se encola ningún job. La columna tiene que existir en su bloque; si no, el job falla con el mismo código |
| Orden de las muestras | El vector de clase sale del bloque **alineado**, así que viene en el orden canónico de `alignment.sample_ids`: la clase nunca se asigna a la muestra equivocada (S39) |
| Columna de clase | Nunca es una variable del modelo, aunque su bloque tenga rol `block` |
| `design` | Matriz p×p (p = cantidad de bloques). Sin ella se usa el valor predeterminado de mixOmics (ceros en la diagonal y unos en el resto) y se registra en la provenance |
| `keepX` | Lista por bloque, con un valor por componente (la convención de mixOmics). Un bloque desconocido o una lista de otra longitud es un error del request, no un silencio de R |
| Semilla | La semilla pedida o una generada, registrada en la provenance (RB-6) |

### Resultado

| Campo | Contenido |
|-------|-----------|
| `scores` | Los variates de cada bloque: filas = muestras (en el orden canónico), columnas = componentes |
| `loadings` | El peso de cada variable en cada componente, por bloque |
| `biomarkers` | Las variables que el modelo seleccionó en cada bloque y en cada componente (`get_biomarkers`), con su loading |
| `correlations` | Una matriz por par de bloques, con la clave `"bloqueA|bloqueB"`: la correlación entre los variates de A y los de B (una fila por componente de A, una columna por componente de B) |
| `provenance` | Los parámetros efectivos: `model_type`, `estimator`, `center`, `scale`, `n_components`, `preprocessing`, `blocks`, `target`, `design` y `keepX`. Además, la versión de R y la de mixOmics |

---

## RCC (correlación canónica regularizada)

El RCC relaciona **dos bloques de variables** (X contra Y) con una correlación
canónica regularizada. Es el único modelo que no se apoya en una variable de
clase: no pide `target` y el body del renderer no lo lleva. Se ajusta con
`pythomics.models.rcc`, que es **Python puro** (no necesita R) y no se toca.

El ajuste es **uno solo** (a diferencia del sPCA y el iPCA, que ajustan uno por
bloque): el modelo relaciona X contra Y con un único `rcc(X, Y, ...)`.

| Concepto | Detalle |
|----------|---------|
| `x_block` y `y_block` | Los nombres de los dos bloques de variables. Los dos tienen que existir en la receta, tener rol `block` (nunca `metadata`) y ser **distintos** |
| `method` | `"ridge"` (el default de la app) o `"shrinkage"`. Con `shrinkage` la biblioteca estima la lambda y las que se pasan no se usan |
| `lambda1` y `lambda2` | La penalización ridge de cada bloque. El default de la app es **0.1** en los dos: el 0 de la biblioteca es la CCA clásica, que da Cholesky singular cuando hay más variables que muestras |
| Variable de clase | No se pide: el `target` es opcional y solo colorea el sample plot |
| Ajuste | Uno solo, con los dos bloques. La cantidad de componentes se acota a las variables que tiene cada bloque, que es lo que admite la biblioteca |
| Errores | `E_RCC_BLOCKS_INVALID` (422) en el borde de la API, antes de encolar: `rcc_unknown_block` (un bloque que no está en la receta), `rcc_same_block` (los dos iguales) y `rcc_not_variable_block` (un bloque de metadatos). El `detail` trae los dos nombres y el `reason` del caso |
| Semilla | La semilla pedida o una generada, registrada en la provenance (RB-6) |

### Resultado

| Campo | Contenido |
|-------|-----------|
| `scores` | Los variates de cada bloque: filas = muestras (en el orden canónico), columnas = componentes. Las claves son los dos nombres de bloque |
| `loadings` | El peso de cada variable en cada componente, por bloque (las claves son los dos nombres de bloque) |
| `biomarkers` | Las variables de mayor \|loading\| de cada bloque: el RCC **no selecciona** variables, así que no hay `keepX` |
| `canonical_correlations` | Las correlaciones canónicas, una por componente. Los demás modelos no las reportan y dejan el campo en `null` |
| `explained_variance_ratio` | La del **bloque X**: el RCC tiene una por bloque y el resultado expone una sola |
| `provenance` | Los parámetros efectivos: `estimator` (`rcc`), `method`, `lambda1`, `lambda2`, `n_components`, `blocks`, `x_block` e `y_block` |

---

## Trazabilidad del análisis (provenance)

El resultado trae una `provenance` que permite **repetir y auditar** el
análisis (RB-7, S16, S24). Todo su contenido es JSON.

| Campo | Contenido |
|-------|-----------|
| `pythomics_version` | Versión instalada de la librería (`importlib.metadata`) |
| `seed` | Semilla efectiva: la pedida o la generada y registrada (RB-6) |
| `peak_rss_mb` | **Pico de memoria residente** del proceso que corrió el análisis, en MB (RNF-3: RAM pico durante análisis ≤ 4 GB). Se mide con `resource.getrusage(RUSAGE_SELF)` al final del job (después de las figuras, que son lo que más memoria mueve). En Windows no hay `resource`: el campo queda en `null` |
| `params` | Parámetros **efectivos** del modelo: `model_type`, `estimator`, `center`, `scale`, `n_components`, `preprocessing`, `blocks` y `target`. En el MVP el preprocesamiento son los valores predeterminados de mixOmics (`center=True`, `scale=False`); el preprocesamiento configurable está diferido. El DIABLO suma `design` y `keepX`; el RCC suma `method`, `lambda1`, `lambda2`, `x_block` e `y_block` |
| `preprocessing` | Receta de preprocesamiento aplicada: vacía en el MVP |
| `r_version` y `mixomics_version` | Versión de R y del paquete mixOmics: solo el DIABLO las informa, porque es el único modelo que corre en R |
| `data_files` | Un registro por archivo de datos que entró al trabajo: nombre, rol (`block` o `metadata`), huella **SHA-256** y tamaño en bytes |
| `data_fingerprint` | SHA-256 que resume todos los archivos, en el orden de la receta. Es igual en dos corridas que usaron los mismos archivos y distinta en cuanto uno cambia |
| `created_at` | Marca de tiempo ISO 8601 |

La huella de los datos es lo que liga un resultado a los archivos **exactos**
que lo produjeron: si el archivo cambia en disco, la huella cambia y se nota
que el resultado es de otra corrida.

El pico de RAM es la métrica de **RNF-3**. Ojo con qué mide: es el pico del
**worker** (Python + R embebida vía rpy2 + matplotlib + seaborn), no el de la
app completa — al footprint de Electron/Chromium hay que sumarlo aparte.
Medido sobre `breast.TCGA` (3 bloques, 150 muestras, 526 variables, 2
componentes, con las cuatro figuras): **557 MB** de pico, en 21 s.

---

## Pruebas y contrato compartido

Las pruebas del backend están en `backend/tests/` (`pytest`):

```bash
cd backend && .venv/bin/python -m pytest tests/ -q
```

Cubren la ingesta (parser y HTTP), las recetas, la alineación, la cola de jobs
y el worker, las figuras, la provenance, el DIABLO y **la costura con el
renderer**.

### Cobertura

La cobertura se mide sobre el código de la **app** (`app/`), no sobre el
núcleo matemético de la librería `pythomics` (que vive en el repositorio
hermano `../omics` y mide el equipo de la librería):

```bash
cd backend && .venv/bin/python -m pytest tests/ --cov=app --cov-report=term-missing
```

- Las dependencias de desarrollo viven en `backend/requirements-dev.txt`
  (`pytest`, `httpx2`, `pytest-cov`); no se instalan en producción.
- El **umbral** vive en `backend/pyproject.toml` (`[tool.coverage.report]
  fail_under`), no hardcodeado en el CI: hoy es **60%** y la cobertura medida
  es **68%** (`schemas.py` 100%, `ingest.py` 94%, `errors.py` 93%, `api.py`
  85%, `datasets.py` 82%, `jobs.py` 80%, `capabilities.py` 78%, `paths.py`
  65%, `worker.py` 33%).
- `worker.py` queda bajo porque el cálculo corre en un **subproceso** que
  pytest-cov no ve; con `COVERAGE_PROCESS_START` se puede medir también.

### El contrato compartido

`backend/tests/contract.json` es la **fuente de verdad del contrato entre el
renderer y el backend**: los cuerpos canónicos de las peticiones y los campos
de la respuesta que el renderer lee.

Lo leen los dos lados:

| Lado | Archivo | Qué comprueba |
|---|---|---|
| Backend | `tests/test_contract_seam.py` | Reproduce los cuerpos canónicos contra la **API real** (con los CSV de ejemplo de `frontend/public/datasets/`) y exige que el backend los acepte y que las respuestas traigan los campos declarados |
| Frontend | `frontend/tests/e2e/frontend.spec.ts` | Exige que el renderer mande **exactamente** esos cuerpos y que el mock de Playwright responda con esos campos |

Sin ese archivo, los E2E (que corren contra el mock) y el smoke (que corre
contra el backend real) podrían divergir sin que nadie se entere: el test
seguiría en verde mientras la app le manda al backend algo que este rechaza.
Con el contrato compartido, **una divergencia rompe los dos lados**.

Un endpoint nuevo entra al contrato: si el renderer lo consume, su cuerpo y su
respuesta tienen que estar en `contract.json`.

---

A futuro se podrían añadir más endpoints; el contrato vigente se puede consultar
en la documentación de Swagger (`http://127.0.0.1:8501/docs`) con el token
compartido.
