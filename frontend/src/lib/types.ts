// Py-Omics Studio — port a Python de la librería mixOmics (R/Bioconductor).
//
// Copyright (C) 2026 Javier Campos
//
// SPDX-License-Identifier: AGPL-3.0-only
//
// This program is free software: you can redistribute it and/or modify
// it under the terms of the GNU Affero General Public License as published by
// the Free Software Foundation, version 3.
//
// This program is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU Affero General Public License for more details.
//
// You should have received a copy of the GNU Affero General Public License
// along with this program.  If not, see <https://www.gnu.org/licenses/>.

/**
 * Tipos compartidos entre el renderer y el preload.
 *
 * Cualquier tipo que cruce el puente IPC (window.pyxAPI) debe estar acá.
 * Los tipos de la API del backend FastAPI también van acá cuando estén
 * definidos formalmente (Pydantic).
 *
 * La sección "Contrato del backend" calcada los esquemas de
 * `backend/app/schemas.py` (fuente de verdad): `Job`, `Progress`,
 * `ModelResult`, `Figure`, `Biomarker`, `Provenance`, `Dataset`,
 * `BlockRef`, `Alignment`, `TargetSpec` y `AlignmentRequest`.
 *
 * Reglas del contrato (S21, S22, S23, S24, S27):
 *   - El backend NO traduce: devuelve `code` + `message_key`, y el renderer
 *     traduce. Por eso el error crudo de un job (`JobError`) y el error
 *     normalizado del cliente (`ApiErrorPayload`) son dos formas distintas
 *     del mismo dato, no dos duplicados.
 *   - El progreso es POR ETAPA, sin porcentaje (S30): la UI muestra una
 *     barra indeterminada con la etiqueta de la etapa.
 *   - La sesión de datos es una RECETA, no las matrices (S29): `Dataset`
 *     lleva rutas, forma e IDs de muestra, nunca los datos.
 */

// ─── Estado del backend ──────────────────────────────────────────────────────

export type BackendStatus = {
  running: boolean;
  port: number;
  logPath: string | null;
  startError: string | null;
};

export type BackendLogEntry = {
  stream: 'stdout' | 'stderr' | 'system';
  text: string;
  timestamp: number;
};

// ─── Configuración de modelos (POC) ──────────────────────────────────────────

/**
 * Tipos de modelo soportados por mixOmics. En la POC los nombres van en inglés
 * (RNF-U-3: nomenclatura científica en inglés).
 *
 * OJO: el contrato del backend acepta `PCA`, `DIABLO` y `sPLS-DA`. El
 * `PLS-DA` (sin dispersión) sigue sin implementarse: el selector lo
 * normaliza a PCA. El tipo del contrato es `BackendModelType`.
 */
export type ModelType =
  | 'PCA'
  | 'PLS-DA'
  | 'sPLS-DA'
  | 'DIABLO'
  | 'sPCA'
  | 'iPCA'
  | 'siPCA';

/**
 * Tipo de modelo que ofrece el selector de la configuración.
 *
 * Son los del contrato (`BackendModelType`, con el RCC) más el `PLS-DA` de
 * la POC, que el selector normaliza a PCA. `ModelType` es el tipo de los
 * datasets de ejemplo, que no sugieren el RCC.
 */
export type ModelTypeConfigurable = ModelType | BackendModelType;

/**
 * Valores de keepX que todavía está editando el usuario.
 *
 * Cada bloque tiene un único número: la cantidad de variables que se
 * seleccionan por componente. Si el bloque no aparece en el registro, su
 * input está vacío y no se envía al backend.
 */
export type KeepXValues = Record<string, number>;

/**
 * Configuración mínima de un modelo para POST /v1/model/.
 * Viaja como JSON al backend; los nombres de los campos siguen la
 * nomenclatura de mixOmics (RNF-U-3).
 *
 * Es la forma de la POC: manda el NOMBRE de un archivo. El contrato real
 * (`ModelRequest`) manda el `dataset_id` de la receta.
 */
export type ModelConfig = {
  model_type: ModelTypeConfigurable;
  n_components: number;
  /** Borrador del control keepX, indexado por nombre de bloque. */
  keepXValues: KeepXValues;
  /** nombre del archivo (no path completo) ya cargado en el backend */
  filename: string;
  /**
   * Bloque X del RCC: el nombre del bloque de variables con el que se
   * ajusta (S2).
   */
  x_block: string;
  /**
   * Bloque Y del RCC: el nombre del bloque de variables con el que se
   * ajusta (S2). Tiene que ser distinto del X.
   */
  y_block: string;
  /** Regularización del RCC (S3). */
  rcc_method: RccMethod;
};

// ─── Contrato del backend (backend/app/schemas.py) ─────────────────────────

/**
 * Modelos que acepta el contrato del backend (S6, S31).
 *
 * El DIABLO además necesita R y mixOmics disponibles: eso lo informa
 * `/v1/health` (S26) y la UI deshabilita la opción en vez de fallar.
 *
 * El sPLS-DA es supervisado (exige variable de clase) y mono-bloque: el
 * `keepX` es del único bloque de variables.
 */
export type BackendModelType =
  | 'PCA'
  | 'DIABLO'
  | 'sPLS-DA'
  | 'sPCA'
  | 'iPCA'
  | 'siPCA'
  | 'RCC';

/**
 * Regularización del RCC: 'ridge' (la lambda la pone la app) o
 * 'shrinkage' (la biblioteca la estima).
 */
export type RccMethod = 'ridge' | 'shrinkage';

/**
 * Código de error del backend cuando los dos bloques del RCC no sirven.
 *
 * Lo rechaza la API en el borde, antes de encolar el job (S11).
 */
export const RCC_BLOCKS_ERROR_CODE = 'E_RCC_BLOCKS_INVALID';

/**
 * Clave de i18n de ese error: la misma que deriva el backend de su código
 * (`errors.<camelCaseDelCodigo>`).
 */
export const RCC_BLOCKS_ERROR_KEY = 'errors.rccBlocksInvalid';

/**
 * Lambda por defecto del RCC.
 *
 * La app no la deja editar: el default de la biblioteca (0) es la CCA
 * clásica, que da Cholesky singular cuando hay más variables que muestras.
 */
export const RCC_LAMBDA_POR_DEFECTO = 0.1;

/**
 * Rol de un bloque dentro de la receta.
 *
 * Lo declara el origen del archivo, no el dtype: los fenotipos de mixOmics
 * vienen codificados como enteros, así que una tabla de metadata puede
 * tener todas sus columnas numéricas (S38).
 */
export type BlockRole = 'block' | 'metadata';

/**
 * Tipo de figura que genera el análisis.
 *
 * - `pca`: sample plot del PCA (L21).
 * - `biomarkers`: loading plot del DIABLO (L22).
 * - `circos`: círculo de correlaciones del DIABLO (L22).
 * - `heatmap`: heatmap clusterizado (CIM) del DIABLO.
 * - `network`: red de relevancia del DIABLO.
 *
 * El esquema del backend admite más clases (menciona `cim`); el contrato
 * del MVP cubre estas cinco.
 */
export type FigureKind =
  | 'pca'
  | 'biomarkers'
  | 'circos'
  | 'heatmap'
  | 'network'
  | 'variables'
  | 'correlations'
  | 'arrow';

/**
 * Etapa del pipeline de un job (S30).
 *
 * El progreso es por etapa, sin porcentaje: `DIABLOWrapper` no expone
 * granularidad intra-etapa y un porcentaje estimado sería una mentira. La UI
 * muestra una barra indeterminada con la etiqueta de la etapa.
 */
export type ProgressStage =
  | 'queued'
  | 'load'
  | 'align'
  | 'preprocess'
  | 'fit'
  | 'transform'
  | 'figures';

/** Estados terminales y no terminales de un job (S23). */
export type JobStatus =
  | 'queued'
  | 'running'
  | 'completed'
  | 'failed'
  | 'cancelled';

/**
 * Biomarcador devuelto por el análisis.
 *
 * El backend lo manda siempre con `block` (el bloque del que viene la
 * variable) y con `stability` en `null` cuando el modelo no la reporta.
 * Acá ambos son opcionales porque los componentes que los consumen
 * (`ResultsPanel` y `BiomarkersTable`) todavía no están migrados al
 * contrato: es la segunda mitad de T10 la que puede volverlos obligatorios.
 */
export type Biomarker = {
  variable_id: string;
  loading: number;
  stability?: number;
  component: number;
  block?: string;
};

/** Carga de una variable en un componente del modelo. */
export type VariableLoading = {
  variable_id: string;
  loading: number;
  /** Componente 1-based, como en mixOmics. */
  component: number;
};

/** Figura generada por el análisis (PNG dentro del directorio del job). */
export type Figure = {
  kind: FigureKind;
  /** Ruta de la figura dentro del directorio del job. */
  path: string;
  /**
   * Nombre de la figura SIN extensión: es el nombre que se pide en
   * `GET /v1/files/{job_id}/{name}.png` (L21).
   */
  name: string;
  mime: string;
  width: number | null;
  height: number | null;
};

/** Paso de preprocesamiento registrado en la receta (RF-3, diferido en L18). */
export type PreprocessingStep = {
  op: 'center' | 'scale' | 'impute' | 'filter_zero_var';
  params: Record<string, unknown>;
  applied_at: string | null;
};

/** Variable de clase: bloque de origen + columna. */
export type TargetSpec = {
  /** Nombre del bloque que aporta la variable de clase. */
  block: string;
  /** Columna dentro de ese bloque. */
  column: string;
};

/**
 * Referencia a un bloque dentro de la receta.
 *
 * La receta es autosuficiente: el worker no necesita reinterpretar el
 * archivo para saber qué columnas son numéricas y cuáles categóricas.
 */
export type BlockRef = {
  /** Nombre del archivo del bloque (por ejemplo 'nutrimouse_gene.csv'). */
  name: string;
  role: BlockRole;
  /** Ruta del archivo en el disco del backend. */
  path: string;
  n_samples: number;
  n_variables: number;
  /** Variables numéricas del bloque, por dtype (no por rol). */
  n_numeric_variables: number;
  /** Columnas que NO son numéricas; el resto se deduce por diferencia. */
  categorical_columns: string[];
  /** IDs de muestra leídos de la primera columna, en orden. */
  sample_ids: string[];
};

/**
 * Decisión de alineación entre bloques, por ID y no por posición (RB-3).
 *
 * El orden de `sample_ids` es parte del contrato: es el orden canónico que
 * usa R, y el que hace comparables las paridades.
 */
export type Alignment = {
  /** IDs de muestra supervivientes, en orden. */
  sample_ids: string[];
  /** IDs descartados por bloque. */
  discarded: Record<string, string[]>;
  /** Si el usuario confirmó la alineación. */
  confirmed: boolean;
};

/**
 * Solicitud de alineación (RF-2, RB-3).
 *
 * El cliente manda los NOMBRES de los bloques, en orden: el primero fija el
 * orden canónico de las muestras.
 */
export type AlignmentRequest = {
  blocks: string[];
  confirmed: boolean;
};

/**
 * Paleta de las figuras: un color por bloque ómico y uno por clase.
 *
 * Es el contrato de `backend/app/schemas.py: PaletteSpec`: los colores son
 * cadenas (hexadecimal o nombre de color de matplotlib) indexadas por el
 * nombre del bloque y por el valor de la clase.
 *
 * Además, la paleta controla dos canales más (S12, S13): el mapa de
 * temperatura del heatmap (`cmap`) y el par de colores de las correlaciones
 * positiva y negativa (`link_colors`, en ese orden).
 *
 * La paleta vive en la RECETA (S5), no en el modelo: el análisis la usa
 * sin que el renderer la mande en el `ModelRequest`.
 */
export type PaletteSpec = {
  /** Un color por bloque ómico, indexado por el nombre del bloque. */
  block_colors: Record<string, string>;
  /** Un color por clase del target, indexado por el valor de la clase. */
  group_colors: Record<string, string>;
  /**
   * Los dos colores de las correlaciones: `[positivo, negativo]` (S13).
   *
   * Vacío: mandan los defaults de la librería (`#CE671C`, `#343434`).
   * Cualquier otro tamaño lo rechaza el backend con `422`.
   */
  link_colors: string[];
  /**
   * El mapa de temperatura del heatmap (CIM), por nombre (S12).
   *
   * `null`: el CIM usa su colormap de siempre (`Spectral_r`).
   */
  cmap: string | null;
};

/**
 * Valores distintos de la columna objetivo.
 *
 * Es el contrato de `backend/app/schemas.py: TargetValues`: el renderer los
 * usa para ofrecer un color por clase antes de correr el análisis (S2).
 */
export type TargetValues = {
  /** Bloque que aporta la variable de clase. */
  block: string;
  /** Columna objetivo dentro del bloque. */
  column: string;
  /** Valores distintos de la columna, en el orden que los devuelve el backend. */
  values: string[];
};

/**
 * Sesión de datos del backend: la receta, nunca las matrices (S29).
 *
 * Las matrices crudas no viajan al renderer (RB-9, RNF-S-3): la receta
 * lleva rutas, forma e IDs de muestra.
 */
export type Dataset = {
  id: string;
  blocks: BlockRef[];
  alignment: Alignment | null;
  preprocessing: PreprocessingStep[];
  target: TargetSpec | null;
  /**
   * Paleta de las figuras guardada en la receta (S5).
   *
   * `null` si la receta no tiene paleta: en ese caso el backend usa sus
   * defaults (S5.4) y el renderer muestra esos mismos defaults.
   */
  palette: PaletteSpec | null;
};

/** Bloque solicitado para una receta: el archivo y el rol que tiene. */
export type DatasetBlockInput = {
  /** Nombre del archivo subido: nunca una ruta. */
  name: string;
  role: BlockRole;
};

/** Progreso del job por etapa, sin porcentaje (S13, S30). */
export type Progress = {
  stage: ProgressStage;
  /** Índice de la etapa actual, base 0 (load=0 ... figures=5). */
  index: number;
  /** Cantidad total de etapas del pipeline. */
  total: number;
};

/**
 * Error crudo del backend, tal como viaja en el sobre
 * `{"error": {"code", "message_key", "detail"}}` (S22).
 *
 * `ApiErrorPayload` es la forma NORMALIZADA que usa el cliente (con
 * `messageKey` en camelCase); esta es la que llega dentro de un job.
 */
export type JobError = {
  code: string;
  /** Clave i18n que el renderer resuelve. */
  message_key: string;
  detail: Record<string, unknown>;
};

/** Identidad de un archivo de datos que entró al análisis (RB-7). */
export type DataFileFingerprint = {
  name: string;
  role: string;
  /** Huella SHA-256 del contenido del archivo. */
  sha256: string;
  size_bytes: number;
};

/**
 * Paleta que el backend deja en la trazabilidad del análisis (S7.3).
 *
 * Es la paleta EFECTIVAMENTE usada en las figuras, con los defaults ya
 * resueltos: `source` dice de dónde salió (`recipe` o `defaults`) y los
 * colores son los que pintaron las figuras. Del mapa de temperatura y de
 * los colores de correlación también queda constancia: los que se usaron
 * de verdad, no los que se pidieron (S12, S13).
 */
export type PaletteProvenance = {
  /** `recipe` si la paleta vino de la receta; `defaults` si son los del backend. */
  source: 'recipe' | 'defaults';
  /** Un color por bloque omico. */
  block_colors: Record<string, string>;
  /** Un color por clase del target. */
  group_colors: Record<string, string>;
  /** El mapa de temperatura que pintó el heatmap. */
  cmap: string;
  /** Los dos colores de correlación que se usaron: `[positivo, negativo]`. */
  link_colors: string[];
};

/**
 * Trazabilidad del análisis (RB-7): versiones, semilla, parámetros y receta.
 *
 * `seed` es la semilla EFECTIVA (la pedida o la generada): toda operación
 * aleatoria acepta semilla y se registra (RB-6).
 */
export type Provenance = {
  pythomics_version: string;
  r_version: string | null;
  mixomics_version: string | null;
  seed: number;
  /**
   * Pico de memoria residente del proceso que corrió el análisis, en MB
   * (RNF-R-3). Null si la plataforma no permite medirlo (Windows).
   */
  peak_rss_mb?: number | null;
  /** Parámetros efectivos del modelo (JSON-serializables). */
  params: Record<string, unknown>;
  preprocessing: PreprocessingStep[];
  data_files: DataFileFingerprint[];
  /** Huella que resume todos los archivos de datos del análisis. */
  data_fingerprint: string | null;
  /**
   * Paleta de colores efectivamente usada en las figuras (S7.3).
   *
   * El backend la manda con los defaults ya resueltos y dice de dónde
   * salió: de la receta o de sus defaults.
   */
  palette: PaletteProvenance;
  /** Marca de tiempo ISO 8601 de creación del reporte. */
  created_at: string;
};

/**
 * Aviso del análisis sobre una figura que no se pudo generar.
 *
 * Tiene la **misma forma** que `IngestWarning` (`code` + `message_key` +
 * `detail`) a propósito: el backend deriva la clave de i18n del código y el
 * renderer la resuelve contra el catálogo con una whitelist **propia**.
 *
 * El `detail` lleva SOLO el nombre interno de la figura (`"heatmap"`): el
 * texto de la excepción puede traer rutas del contenedor y no es traducible,
 * así que el renderer lo cambia por la etiqueta humana.
 */
/**
 * El detalle de un aviso.
 *
 * `figure` es el nombre interno de la figura que no se pudo incluir;
 * `motivo` es el código corto de por qué falló la narrativa del LLM.
 */
export type WarningDetail = { figure?: string; motivo?: string };

export type FigureWarning = {
  /** Código canónico del aviso (`W_*`). */
  code: string;
  /** Clave de i18n que el renderer resuelve (`result.warnings.*`). */
  message_key: string;
  /** Detalle estructurado del aviso. */
  detail?: WarningDetail;
};

/**
 * Aviso del JOB (no del resultado del análisis).
 *
 * Tiene la **misma forma** que `FigureWarning` a propósito, pero su familia
 * de claves es `job.warnings.*`: el aviso vive en el job (el del reporte),
 * no en el resultado del análisis. Son dos familias y el renderer las
 * resuelve con dos whitelists separadas.
 */
export type JobWarning = {
  /** Código canónico del aviso (`W_*`). */
  code: string;
  /** Clave de i18n que el renderer resuelve (`job.warnings.*`). */
  message_key: string;
  /** Detalle estructurado del aviso. */
  detail?: WarningDetail;
};

/**
 * Resultado del análisis, con whitelist de serialización.
 *
 * `biomarkers` es una lista PLATA de biomarcadores (no un diccionario por
 * bloque) y `correlations` se indexa con la clave `"bloqueA|bloqueB"`, con
 * los bloques en el orden de la receta.
 */
export type ModelResult = {
  model_type: string;
  /** Nombres de los bloques que participaron del análisis. */
  blocks: string[];
  n_components: number;
  /** Varianza explicada por componente, si el modelo la reporta. */
  explained_variance_ratio: number[] | null;
  /** Scores por bloque: filas = muestras, columnas = componentes. */
  scores: Record<string, number[][]>;
  /** Loadings por bloque. */
  loadings: Record<string, VariableLoading[]>;
  /** Biomarcadores seleccionados, en lista plana. */
  biomarkers: Biomarker[];
  /**
   * Curtosis de cada componente, indexada por su nombre (`IPC1`, `IPC2`).
   *
   * Solo la familia PCA independiente la reporta: viene vacía en los demás.
   */
  kurtosis?: Record<string, number>;
  /** Matriz de mezcla (componente x componente) de la familia iPCA. */
  mixing?: number[][];
  /** Matriz de desmezcla (componente x componente) de la familia iPCA. */
  unmixing?: number[][];
  /** Correlaciones entre bloques, indexadas por `"bloqueA|bloqueB"`. */
  correlations: Record<string, number[][]>;
  /**
   * Correlaciones canónicas del RCC: una por componente.
   *
   * Solo el RCC las reporta: los demás modelos las dejan vacías.
   */
  canonical_correlations?: number[] | null;
  figures: Figure[];
  /**
   * Avisos del análisis: las figuras que no se pudieron generar.
   *
   * Es OPCIONAL a propósito: un paquete de una versión anterior no trae
   * el campo, así que el renderer lo trata como lista vacía (y no como
   * "no hay avisos" ni como un error).
   */
  warnings?: FigureWarning[];
  provenance: Provenance;
};

/** Estado de un job de análisis asíncrono (S4, S23). */
export type Job = {
  job_id: string;
  status: JobStatus;
  progress: Progress | null;
  result: ModelResult | null;
  error: JobError | null;
  /**
   * Avisos del job.
   *
   * En un job de análisis la lista va vacía: los avisos del análisis viven
   * en `result.warnings`. En un job de REPORTE son los hechos que el
   * reporte encontró (una figura que el análisis declaró y que ya no está
   * en disco).
   *
   * Es OPCIONAL a propósito: un job de una versión anterior no trae el
   * campo, así que el renderer lo trata como lista vacía.
   */
  warnings?: JobWarning[];
};

/** Identificador de un job aceptado por la API (`202 {job_id}`). */
export type JobAccepted = {
  job_id: string;
};

/**
 * Solicitud de ejecución de un modelo (RF-4 PCA / RF-8 DIABLO).
 *
 * El backend NO recibe archivos: recibe el `dataset_id` de la receta y los
 * parámetros del modelo. La alineación y el preprocesamiento son pasos
 * explícitos y ya registrados en la receta (S3, S17).
 */
export type ModelRequest = {
  dataset_id: string;
  model_type: BackendModelType;
  n_components: number;
  /** Variables a conservar por bloque (convención de mixOmics). */
  keepX?: Record<string, number[]>;
  /** Matriz de diseño p×p del DIABLO; sin ella, el default de mixOmics. */
  design?: number[][];
  /** Variable de clase para modelos supervisados. */
  target?: TargetSpec;
  /** Semilla aleatoria (RB-6); sin ella, el backend genera y registra una. */
  seed?: number;
  /**
   * Bloque X del RCC: el nombre del bloque de variables con el que se
   * ajusta. El RCC relaciona dos bloques y no lleva `keepX`.
   */
  x_block?: string;
  /** Bloque Y del RCC: tiene que ser distinto del X. */
  y_block?: string;
  /** Regularización del RCC: 'ridge' o 'shrinkage'. */
  method?: RccMethod;
  /** Penalización ridge del bloque X del RCC. */
  lambda1?: number;
  /** Penalización ridge del bloque Y del RCC. */
  lambda2?: number;
};

/**
 * Solicitud de generación del reporte PDF (`POST /v1/reporte/`).
 *
 * El reporte es un job como los de análisis: responde `202 {job_id}` y su
 * estado se consulta con `getJob`. El PDF se sirve después por
 * `/v1/artefactos/{job_id}/reporte.pdf`.
 */
export type ReportRequest = {
  /** Job de análisis ya terminado al que se le pide el reporte. */
  job_id: string;
  /** Idioma del reporte (RNF-U-3: el idioma de la app). */
  language: 'es' | 'en';
  /**
   * Narrativa interpretativa de un modelo local.
   *
   * Apagada por defecto (S13): sin ella el PDF es determinista.
   */
  include_llm_narrative: boolean;
};

/**
 * Pregunta para el análisis preliminar asistido por LLM
 * (`POST /v1/model_llm/`).
 *
 * El esquema del backend (`RagChatRequest`) no acepta campos extra: la
 * pregunta es obligatoria y el resto es opcional.
 */
export type RagChatRequest = {
  /** Pregunta del usuario (cómo interpretar el resultado). */
  question: string;
  /** Job de análisis completado que se usa como contexto. */
  job_id?: string;
  /** Idioma de la respuesta. */
  language?: 'es' | 'en';
  /** Cantidad de fragmentos de conocimiento a recuperar. */
  top_k?: number;
};

/**
 * Respuesta del análisis preliminar con LLM.
 *
 * `sources` son los fragmentos que respaldan la respuesta (la trazabilidad
 * que exige RB-12).
 */
export type RagChatResponse = {
  answer: string;
  sources?: RagSource[];
};

/**
 * Un fragmento de la base de conocimiento que respalda una respuesta.
 *
 * `source` es el nombre del documento de donde salió; `excerpt` el trozo.
 */
export type RagSource = {
  source: string;
  score: number | null;
  excerpt: string;
};

/**
 * Figura servida por el canal `api:file`: el PNG en base64.
 *
 * El renderer arma un `blob:` URL a partir del base64; el binario nunca
 * viaja dentro del JSON del job (S27).
 */
export type FigurePayload = {
  mime: string;
  dataBase64: string;
};

// ─── Exportación de figuras al disco ────────────────────────────────────────

/**
 * Tipo de artefacto que se exporta al disco.
 *
 * `figura` es el default (y lo que hace el canal desde siempre): el
 * proceso main arma `/v1/files/{job_id}/{name}.png`. `reporte` arma
 * `/v1/artefactos/{job_id}/{name}.pdf`. El renderer nunca manda rutas en
 * ninguno de los dos casos.
 */
export type ArtifactKind = 'figura' | 'reporte';

/**
 * Resultado de exportar UNA figura al disco (canal `file:save`).
 *
 * `canceled` NO es un error: el usuario cerró el diálogo nativo (S3.4).
 * La UI no muestra ningún banner en ese caso.
 *
 * `renamed` dice que hubo que agregar un sufijo (`-2`, `-3`…) porque el
 * destino ya tenía un archivo con ese nombre: nunca se pisa nada (S2.3).
 */
export type SaveFigureResult = {
  ok: boolean;
  /** El usuario canceló el diálogo: no es un error. */
  canceled: boolean;
  /** Ruta absoluta del archivo escrito (`null` si no se escribió). */
  path: string | null;
  /** Cuántos archivos se escribieron (0 o 1). */
  written: number;
  /** Si el archivo se renombró para no pisar uno existente. */
  renamed: boolean;
  /** Bytes escritos. */
  bytes: number;
  /** Detalle del fallo (red o escritura). */
  error?: string;
};

/**
 * Resultado de exportar TODAS las figuras de una corrida (canal
 * `file:save-all`).
 *
 * La exportación masiva no abre un diálogo por archivo: por eso el
 * destino nunca se pisa y los nombres que ya existen se renombran (S2.3).
 */
export type SaveAllFiguresResult = {
  ok: boolean;
  /** El usuario canceló el diálogo de carpeta: no es un error. */
  canceled: boolean;
  /** Carpeta de destino. */
  directory: string | null;
  /** Cuántos archivos se escribieron. */
  written: number;
  /** Si alguno se renombró para no pisar uno existente. */
  renamed: boolean;
  /** Rutas absolutas de los archivos escritos. */
  files: string[];
  /** Nombres de las figuras que no se pudieron escribir. */
  failed: string[];
  /** Detalle del fallo (red o escritura). */
  error?: string;
};

/**
 * Resultado de "mostrar en carpeta".
 *
 * La ruta la resuelve el proceso main desde su registro de últimas
 * exportaciones: el renderer aporta solo el job y la figura (S3.2), así que
 * este canal no sirve para revelar un archivo arbitrario del disco.
 */
export type RevealResult = {
  ok: boolean;
  /** Ruta que se mostró en el explorador. */
  path?: string;
  /** La costura de prueba (`PYTHOMICS_EXPORT_DIR`) no abre exploradores. */
  skipped?: boolean;
  error?: string;
};

/**
 * Llamada a un canal de exportación, registrada por el mock de Playwright.
 *
 * `payload` es el payload CRUDO que recibió el canal: los tests assertan
 * que no lleva ninguna ruta (el renderer solo manda el job y el nombre).
 */
export type FileCallRecord = {
  channel: 'file:save' | 'file:save-all' | 'file:reveal';
  payload: Record<string, unknown>;
};

// ─── UI / navegación ─────────────────────────────────────────────────────────

/**
 * Pantalla activa. `home` es la pantalla de Inicio (hero + CTA, sin sidebar);
 * `pipeline` es el flujo de 3 pasos con el sidebar.
 *
 * Estado de dos niveles, sin router: `screen` decide cuál de las dos se
 * renderiza y `Step` solo aplica dentro de `pipeline`.
 */
export type Screen = 'home' | 'pipeline';

export type Step = 'load' | 'configure' | 'results';

// ─── API expuesta por el preload (window.pyxAPI) ────────────────────────────

/**
 * Error estructurado que devuelve el backend, dentro del sobre
 * `{"error": {"code", "message_key", "detail"}}`.
 *
 * - `code`: código estable del backend (`E_*`).
 * - `messageKey`: clave de i18n que el renderer resuelve en sus catálogos.
 * - `detail`: datos estructurados del error (archivo, IDs duplicados, ...).
 */
export type ApiErrorPayload = {
  code: string;
  messageKey: string;
  detail?: Record<string, unknown>;
};

export type ApiResponse<T = unknown> = {
  ok: boolean;
  status: number;
  data?: T;
  error?: string;
  /**
   * Error estructurado del backend, ya normalizado.
   *
   * Lo puebla la capa del renderer (`withApiError` en `lib/api.ts`), no el
   * puente IPC: por eso es opcional y solo aparece cuando la respuesta no
   * fue OK y el cuerpo trae el sobre del backend.
   */
  apiError?: ApiErrorPayload;
};

/** Response de GET /v1/archivos/ (archivos cargados en el backend). */
export type FilesResponse = {
  archivos: string[];
  total: number;
  ruta: string;
};

/** Advertencia no bloqueante emitida durante la ingesta de un bloque. */
export type IngestWarning = {
  code: string;
  message_key: string;
  columns?: string[];
  detail?: Record<string, unknown>;
};

/**
 * Response de POST /v1/archivos/ (subida multipart de un CSV/TSV).
 *
 * El backend describe el bloque ingerido con hechos, no con juicios: no
 * dice "esto es metadata", dice cuántas columnas son numéricas por dtype y
 * cuáles son las columnas de variables. El ROL del bloque (matriz del modelo
 * vs. tabla de fenotipo) lo determina el origen del archivo en el renderer
 * (ver `FileRole` en `lib/project-state.tsx`).
 */
export type UploadResponse = {
  block: {
    /** Nombre del bloque (nombre del archivo sin extensión). */
    name: string;
    /** Nombre del archivo ingerido en el backend. */
    filename: string;
    /** Cantidad de muestras (filas) del bloque. */
    n_samples: number;
    /**
     * Cantidad TOTAL de variables del bloque: todas las columnas de
     * variables (sin la del ID de muestra), numéricas **y** no numéricas.
     *
     * Antes contaba solo las numéricas; ahora es el total, y el detalle
     * numérico vive en `n_numeric_variables`.
     */
    n_variables: number;
    /**
     * Cantidad de columnas que son numéricas POR DTYPE.
     *
     * Ojo: los fenotipos de mixOmics vienen codificados como enteros
     * (`genotype` 1/2, `diet` 1/3/5), así que un archivo de metadata puede
     * tener todas sus columnas numéricas. Este número NO dice cuántas
     * features tiene el bloque ni si es metadata.
     */
    n_numeric_variables: number;
    /**
     * Nombres de todas las columnas de variables del bloque (sin la del ID
     * de muestra). El backend las topa a 100.
     *
     * Es la lista de candidatas a columna de clase.
     */
    columns: string[];
    /** Columna que contiene los IDs de muestra. */
    sample_id_column: string;
  };
  warnings: IngestWarning[];
  preview: { columns: string[]; rows: string[][] };
};

/** Response de DELETE /v1/archivos/?nombre_archivo=... */
export type DeleteResponse = {
  mensaje: string;
};

/**
 * Registro de una llamada al backend. Lo usa el mock de Playwright para
 * verificar contra qué rutas pega el frontend (tests E2E).
 */
export type ApiCallRecord = {
  method: string;
  path: string;
  body?: unknown;
  filename?: string;
  /** Ruta local entregada al canal de subida. */
  sourcePath?: string;
  /** Contenido opcional del fallback para assets sin ruta local. */
  content?: string;
};

/**
 * Un proveedor de LLM que la app conoce.
 *
 * `es_local` distingue los que corren en la máquina (Ollama) de los que
 * mandan datos afuera (OpenRouter, OpenAI, Groq).
 */
export interface LlmProveedor {
  id: string;
  nombre: string;
  base_url: string;
  requiere_clave: boolean;
  es_local: boolean;
  modelo_por_defecto: string;
}

/** Los proveedores que la app conoce. */
export interface LlmProveedoresResponse {
  proveedores: LlmProveedor[];
}

/**
 * Los modelos que ofrece un proveedor.
 *
 * `alcanzable` distingue "no respondió" de "respondió y no tiene modelos".
 */
export interface LlmModelosResponse {
  proveedor: string;
  alcanzable: boolean;
  modelos: string[];
  detalle: string | null;
}

/** La elección del usuario: qué proveedor y qué modelo. */
export interface LlmConfig {
  proveedor: string;
  modelo: string | null;
  base_url: string | null;
}

/** El estado de la pieza de RAG: dependencias e índice vectorial. */
export interface RagEstado {
  disponible: boolean;
  indice: boolean;
  modelo_embeddings: string;
}

/**
 * Estado de la clave del proveedor de LLM.
 *
 * La clave **nunca** viaja al renderer: el proceso main la tiene cifrada en
 * el keyring del SO (o, si el sistema no tiene almacén, solo en la memoria de
 * la sesión) y solo informa si está configurada y cómo termina.
 */
export interface LlmKeyStatus {
  /** Si el sistema operativo tiene un almacén de secretos utilizable. */
  disponible: boolean;
  /** Si hay una clave guardada. */
  configurada: boolean;
  /** Los últimos cuatro caracteres de la clave, o `null` si no hay. */
  final: string | null;
  /**
   * Si la clave viene del archivo cifrado del sistema operativo.
   *
   * Sin almacén (`disponible === false`) la clave vive solo en la memoria de
   * la sesión: se pierde al cerrar la app.
   */
  persistida: boolean;
}

/** Respuesta de un canal de la custodia de la clave. */
export interface LlmKeyAction {
  ok: boolean;
  error?: string;
}

export interface PyxAPI {
  getBackendStatus(): Promise<BackendStatus>;
  restartBackend(): Promise<{ ok: boolean; error?: string }>;
  /**
   * Obtiene la ruta de un archivo elegido o arrastrado por el usuario.
   * `webUtils.getPathForFile` es la API soportada desde Electron 32.
   */
  getPathForFile(file: File): string;

  api: {
    request<T = unknown>(
      method: string,
      path: string,
      body?: unknown,
    ): Promise<ApiResponse<T>>;
    get<T = unknown>(path: string): Promise<ApiResponse<T>>;
    post<T = unknown>(path: string, body?: unknown): Promise<ApiResponse<T>>;
    delete<T = unknown>(path: string): Promise<ApiResponse<T>>;
    /**
     * Sube un archivo como multipart/form-data (campo `file`).
     *
     * `path` es la ruta local en disco. `content` queda como fallback para
     * assets estáticos que no tienen una ruta que Electron pueda abrir.
     */
    upload(
      path: string,
      filename: string,
      content?: string,
    ): Promise<ApiResponse<UploadResponse>>;
    /**
     * Pide una figura (PNG) de un job.
     *
     * No usa `api:request`: ese canal devuelve JSON o texto, y una figura
     * es binaria. El proceso main pide el PNG al backend con el token
     * compartido y devuelve `{mime, dataBase64}` (S27). El token nunca
     * llega al renderer.
     *
     * `name` es el nombre de la figura SIN extensión (L21): la URL que
     * arma el proceso main es `/v1/files/{job_id}/{name}.png`.
     */
    getFigure(jobId: string, name: string): Promise<ApiResponse<FigurePayload>>;
  };

  /**
   * Custodia de la clave del proveedor de LLM.
   *
   * `set` es el único canal por el que la clave entra al proceso main (y de
   * ahí, cifrada, al keyring del SO). Ningún canal devuelve el texto plano.
   */
  llmKey: {
    status(): Promise<LlmKeyStatus>;
    set(clave: string): Promise<LlmKeyAction>;
    clear(): Promise<LlmKeyAction>;
  };

  /**
   * Exportación de figuras al disco.
   *
   * El renderer NO manda rutas: solo el identificador del job y el nombre
   * de la figura. El destino lo elige el usuario en el diálogo nativo del
   * proceso main, y la escritura la hace ese proceso (S3.2, S3.3).
   */
  file: {
    /**
     * Exporta una figura. `name` es el nombre SIN extensión.
     *
     * `kind` dice qué artefacto es: `figura` (default) o `reporte`. El
     * proceso main arma la URL según el tipo; la extensión sale siempre del
     * `content-type` de la respuesta.
     */
    save(
      jobId: string,
      name: string,
      kind?: ArtifactKind,
    ): Promise<SaveFigureResult>;
    /** Exporta todas las figuras de la corrida a una carpeta. */
    saveAll(jobId: string, names: string[]): Promise<SaveAllFiguresResult>;
    /**
     * Muestra en el explorador lo último exportado de esa figura.
     *
     * `name` con `'*'` revela la carpeta de la exportación masiva. Es acción
     * del usuario: exportar NO abre el explorador por sí solo (S3.6).
     */
    reveal(jobId: string, name: string): Promise<RevealResult>;
  };

  onBackendLog(callback: (entry: BackendLogEntry) => void): () => void;
  onBackendExit(
    callback: (info: { code: number | null; signal: string | null }) => void,
  ): () => void;
  onBackendError(callback: (err: { message: string }) => void): () => void;
}

declare global {
  interface Window {
    pyxAPI: PyxAPI;
    /**
     * Llamadas al backend registradas por el mock de Playwright.
     * Solo existe en el entorno de tests.
     */
    __apiCalls?: ApiCallRecord[];
    /**
     * Llamadas a los canales de exportación registradas por el mock.
     * Solo existe en el entorno de tests.
     */
    __fileCalls?: FileCallRecord[];
  }
}