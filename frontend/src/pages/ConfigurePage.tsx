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

import { useCallback, useEffect, useRef, useState } from 'react';
import { ModelConfigForm } from '../components/ModelConfigForm';
import {
  api,
  buildErrorMessage,
  buildKeepXSelection,
  type ApiResponse,
} from '../lib/api';
import { useProject } from '../lib/project-state';
import {
  RCC_BLOCKS_ERROR_CODE,
  RCC_BLOCKS_ERROR_KEY,
  RCC_LAMBDA_POR_DEFECTO,
  type Alignment,
  type BackendModelType,
  type Dataset,
  type ModelRequest,
  type PaletteSpec,
  type TargetSpec,
} from '../lib/types';
import { useTranslate } from '../i18n';
import { CloseIcon, WarningIcon } from '../components/icons';

type Props = {
  onBack: () => void;
  onNext: () => void;
};

/**
 * Pantalla de configuración del análisis.
 *
 * Tiene tres secciones (L23): **dataset**, **alineación** y **modelo**. El
 * preprocesamiento no aparece: está diferido (L18).
 *
 * El flujo es el que exige el backend (S3, S4):
 *
 *   1. al entrar se crea la receta de datos con los bloques del proyecto;
 *   2. la alineación se calcula sola (por ID, no por posición: RB-3);
 *   3. el usuario la confirma: sin esa confirmación el model request falla;
 *   4. el usuario elige la variable de clase (obligatoria para DIABLO y
 *      sPLS-DA);
 *   5. se encola el modelo y se navega a la pantalla de resultados.
 *
 * Si la receta ya existe (el usuario vuelve a esta pantalla), se recupera
 * con `GET /v1/datasets/{id}/`: no se crea una receta nueva.
 */
export function ConfigurePage({ onBack, onNext }: Props) {
  const { state, setDatasetId, setJobId, setResult } = useProject();
  const [dataset, setDataset] = useState<Dataset | null>(null);
  const [alignment, setAlignment] = useState<Alignment | null>(null);
  const [target, setTarget] = useState<TargetSpec | null>(null);
  const [targetBlock, setTargetBlock] = useState('');
  const [targetColumn, setTargetColumn] = useState('');
  const [modelValid, setModelValid] = useState(false);
  const [preparando, setPreparando] = useState(true);
  const [ejecutando, setEjecutando] = useState(false);
  const [error, setError] = useState<string | null>(null);
  /**
   * Clases distintas de la variable de clase (S2.1).
   *
   * Vienen de `GET /v1/datasets/{id}/target/values/`: es la única forma de
   * obtenerlas por API (el worker las calcula adentro y el resultado del
   * análisis no las expone).
   */
  const [clasesTarget, setClasesTarget] = useState<string[]>([]);
  /** La paleta se está guardando en la receta. */
  const [guardandoPaleta, setGuardandoPaleta] = useState(false);
  /** La paleta quedó guardada (confirmación para el usuario). */
  const [paletaGuardada, setPaletaGuardada] = useState(false);
  const t = useTranslate();

  /** Traduce el error de una respuesta no exitosa del backend. */
  const describirError = useCallback(
    (res: ApiResponse<unknown>) => {
      // El RCC se rechaza en el borde de la API cuando los dos bloques no
      // sirven: no es un fallo del backend, es una configuración inválida,
      // y el mensaje lo dice.
      if (res.apiError?.code === RCC_BLOCKS_ERROR_CODE) {
        return t(RCC_BLOCKS_ERROR_KEY);
      }
      const detalle = buildErrorMessage(res, t);
      return t('configure.backendError', {
        status: res.status,
        detail: detalle ? ` — ${detalle}` : '',
      });
    },
    [t],
  );

  /**
   * Carga las clases distintas de la variable de clase (S2.1).
   *
   * Si la petición falla, el control de clases no se muestra: la paleta es
   * opcional y no puede bloquear el análisis.
   */
  const cargarClasesTarget = useCallback(
    async (recetaId: string, objetivo: TargetSpec) => {
      try {
        const res = await api.getTargetValues(recetaId);
        if (!res.ok || !res.data) {
          setClasesTarget([]);
          return;
        }
        // El backend puede devolver otra columna: se ignora.
        if (
          res.data.block !== objetivo.block ||
          res.data.column !== objetivo.column
        ) {
          setClasesTarget([]);
          return;
        }
        setClasesTarget(res.data.values);
      } catch {
        setClasesTarget([]);
      }
    },
    [],
  );

  /**
   * Prepara la receta: la crea si no existe y calcula la alineación.
   *
   * El guard con `useRef` evita el doble arranque de `StrictMode` (que
   * monta, desmonta y vuelve a montar los efectos en desarrollo): sin él se
   * crearían dos recetas.
   */
  const iniciado = useRef(false);

  const prepararReceta = async () => {
    setError(null);
    try {
      let receta: Dataset | null = null;

      if (state.datasetId) {
        // La receta ya existe: se recupera, no se crea otra.
        const res = await api.getDataset(state.datasetId);
        if (!res.ok || !res.data) {
          setError(describirError(res));
          return;
        }
        receta = res.data;
      } else {
        const entradas = state.files.map((archivo) => ({
          name: archivo.filename,
          role: archivo.role,
        }));
        if (entradas.length === 0) {
          setPreparando(false);
          return;
        }
        const res = await api.createDataset(entradas);
        if (!res.ok || !res.data) {
          setError(describirError(res));
          return;
        }
        receta = res.data;
        setDatasetId(receta.id);
      }

      setDataset(receta);
      setTarget(receta.target);

      // Las clases del target las necesita el control de paleta.
      if (receta.target) {
        await cargarClasesTarget(receta.id, receta.target);
      }

      // El bloque de la variable de clase: el de fenotipo si lo hay.
      const bloques = receta.blocks;
      const fenotipo = bloques.find((bloque) => bloque.role === 'metadata');
      setTargetBlock((fenotipo ?? bloques[0])?.name ?? '');

      if (receta.alignment) {
        setAlignment(receta.alignment);
        return;
      }

      // La alineación se calcula sola; la confirma el usuario (RF-2).
      const res = await api.alignDataset(receta.id, {
        blocks: bloques.map((bloque) => bloque.name),
        confirmed: false,
      });
      if (!res.ok || !res.data) {
        setError(describirError(res));
        return;
      }
      setAlignment(res.data);
    } catch (err) {
      setError(
        t('configure.backendUnreachable', { detail: (err as Error).message }),
      );
    } finally {
      setPreparando(false);
    }
  };

  useEffect(() => {
    if (iniciado.current) return;
    iniciado.current = true;
    void prepararReceta();
    // La receta se prepara una sola vez, al entrar a la pantalla.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /** Confirma la alineación: sin eso el model request falla. */
  const confirmarAlineacion = async () => {
    if (!dataset) return;
    setEjecutando(true);
    setError(null);
    try {
      const res = await api.alignDataset(dataset.id, {
        blocks: dataset.blocks.map((bloque) => bloque.name),
        confirmed: true,
      });
      if (!res.ok || !res.data) {
        setError(describirError(res));
        return;
      }
      setAlignment(res.data);
    } catch (err) {
      setError(
        t('configure.backendUnreachable', { detail: (err as Error).message }),
      );
    } finally {
      setEjecutando(false);
    }
  };

  /** Fija la variable de clase en la receta (S38). */
  const fijarVariableDeClase = async (
    bloque: string,
    columna: string,
  ) => {
    if (!dataset) return;
    const nuevo: TargetSpec = { block: bloque, column: columna };
    setTarget(nuevo);
    setError(null);
    try {
      const res = await api.setDatasetTarget(dataset.id, nuevo);
      if (!res.ok) {
        setError(describirError(res));
        return;
      }
      if (res.data) setDataset(res.data);
      await cargarClasesTarget(dataset.id, nuevo);
    } catch (err) {
      setError(
        t('configure.backendUnreachable', { detail: (err as Error).message }),
      );
    }
  };

  /**
   * Guarda la paleta de las figuras en la receta (S5.1).
   *
   * El análisis se encola DESPUÉS y usa la paleta guardada: el
   * `ModelRequest` no lleva la paleta (viaja con la receta).
   */
  const guardarPaleta = async (palette: PaletteSpec) => {
    if (!dataset) return;
    setGuardandoPaleta(true);
    setPaletaGuardada(false);
    setError(null);
    try {
      const res = await api.savePalette(dataset.id, palette);
      if (!res.ok) {
        setError(describirError(res));
        return;
      }
      if (res.data) setDataset(res.data);
      setPaletaGuardada(true);
    } catch (err) {
      setError(
        t('configure.backendUnreachable', { detail: (err as Error).message }),
      );
    } finally {
      setGuardandoPaleta(false);
    }
  };

  /** Encola el modelo y navega a la pantalla de resultados. */
  const ejecutarAnalisis = async () => {
    if (!dataset || !puedeEjecutar) return;
    setEjecutando(true);
    setError(null);
    setResult(null);

    // El `PLS-DA` (sin dispersión) no lo implementa nadie: el contrato solo
    // acepta la familia PCA y la PLS, así que se normaliza a PCA.
    const modelo: BackendModelType =
      state.modelConfig.model_type === 'PLS-DA'
        ? 'PCA'
        : state.modelConfig.model_type;
    // El sPLS-DA es mono-bloque: el `keepX` es del primer bloque de
    // variables, el único que usa el worker (con más de uno, el backend
    // rechaza el job).
    const bloquesVariables = dataset.blocks.filter(
      (bloque) => bloque.role === 'block',
    );
    const keepX =
      modelo === 'DIABLO' || modelo === 'sPCA' || modelo === 'siPCA'
        ? buildKeepXSelection(
            state.modelConfig.keepXValues,
            dataset.blocks,
            state.modelConfig.n_components,
          ).keepX
        : modelo === 'sPLS-DA'
          ? buildKeepXSelection(
              state.modelConfig.keepXValues,
              bloquesVariables.slice(0, 1),
              state.modelConfig.n_components,
            ).keepX
          : undefined;
    const solicitud: ModelRequest = {
      dataset_id: dataset.id,
      model_type: modelo,
      n_components: state.modelConfig.n_components,
      seed: state.seed,
      ...(modelo === 'RCC'
        ? {
            // El RCC relaciona dos bloques: viajan como dos campos, sin
            // keepX (no selecciona variables) y sin variable de clase (no
            // es supervisado).
            x_block: state.modelConfig.x_block,
            y_block: state.modelConfig.y_block,
            method: state.modelConfig.rcc_method,
            lambda1: RCC_LAMBDA_POR_DEFECTO,
            lambda2: RCC_LAMBDA_POR_DEFECTO,
          }
        : {}),
      ...(target && modelo !== 'RCC' ? { target } : {}),
      ...(keepX ? { keepX } : {}),
    };

    try {
      const res = await api.runModel(solicitud);
      if (!res.ok || !res.data) {
        setError(describirError(res));
        return;
      }
      setJobId(res.data.job_id);
      onNext();
    } catch (err) {
      setError(
        t('configure.backendUnreachable', { detail: (err as Error).message }),
      );
    } finally {
      setEjecutando(false);
    }
  };

  const alineacionConfirmada = alignment?.confirmed === true;
  const puedeEjecutar =
    Boolean(dataset) && alineacionConfirmada && modelValid && !ejecutando;

  /** Columnas del bloque elegido para la variable de clase. */
  const columnas = state.files.find(
    (archivo) => archivo.filename === targetBlock,
  )?.block?.columns;

  return (
    <div className="max-w-3xl space-y-5">
      <header>
        <h2 className="text-lg font-semibold text-pharma-700">
          {t('configure.title')}
        </h2>
        <p className="text-sm text-slate-600 mt-1">
          {t('configure.description')}
        </p>
      </header>

      {error && (
        <p
          role="alert"
          className="text-sm text-sem-error bg-sem-error-bg border border-sem-error-border rounded px-3 py-2"
        >
          {/* Icono + texto: la severidad no depende solo del color. */}
          <span className="inline-flex items-start gap-2">
            <CloseIcon className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{error}</span>
          </span>
        </p>
      )}

      {/* ── Dataset ─────────────────────────────────────────────────────── */}
      <section
        className="card p-6 space-y-3"
        aria-labelledby="configure-dataset-title"
      >
        <h3
          id="configure-dataset-title"
          className="text-sm font-semibold text-pharma-700"
        >
          {t('configure.datasetTitle')}
        </h3>

        {preparando && (
          <p className="text-sm text-slate-600">{t('configure.datasetPreparing')}</p>
        )}

        {!preparando && !dataset && (
          <p className="text-sm text-sem-warning">
            <span className="inline-flex items-start gap-1.5">
              <WarningIcon className="mt-0.5 h-4 w-4 shrink-0" />
              <span>{t('configure.noFiles')}</span>
            </span>
          </p>
        )}

        {dataset && (
          <>
            <p className="text-xs text-slate-500 font-mono">
              {t('configure.datasetSession', { id: dataset.id })}
            </p>
            <ul className="space-y-1">
              {dataset.blocks.map((bloque) => (
                <li
                  key={bloque.name}
                  className="flex flex-wrap items-baseline gap-2 text-sm"
                >
                  <span className="font-mono text-slate-800">{bloque.name}</span>
                  <span className="text-slate-600">
                    {t('ingest.dimensions', {
                      samples: bloque.n_samples,
                      variables: bloque.n_variables,
                    })}
                  </span>
                  <span className="text-xs uppercase tracking-wide text-pharma-600">
                    {t(
                      bloque.role === 'metadata'
                        ? 'configure.roleMetadata'
                        : 'configure.roleBlock',
                    )}
                  </span>
                </li>
              ))}
            </ul>
          </>
        )}
      </section>

      {/* ── Alineación ──────────────────────────────────────────────────── */}
      <section
        className="card p-6 space-y-3"
        aria-labelledby="configure-alignment-title"
      >
        <h3
          id="configure-alignment-title"
          className="text-sm font-semibold text-pharma-700"
        >
          {t('configure.alignmentTitle')}
        </h3>

        {!alignment && (
          <p className="text-sm text-slate-600">
            {t('configure.alignmentPending')}
          </p>
        )}

        {alignment && (
          <>
            <p className="text-sm text-slate-700">
              {t('configure.alignmentCommon', {
                count: alignment.sample_ids.length,
              })}
            </p>
            <ul className="space-y-1">
              {Object.entries(alignment.discarded).map(([bloque, ids]) => (
                <li key={bloque} className="text-sm text-slate-600">
                  {t('configure.alignmentDiscarded', {
                    block: bloque,
                    count: ids.length,
                  })}
                </li>
              ))}
            </ul>

            {alineacionConfirmada ? (
              <p className="text-sm font-medium text-pharma-700">
                {t('configure.alignmentConfirmed')}
              </p>
            ) : (
              <>
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={confirmarAlineacion}
                  disabled={ejecutando}
                >
                  {ejecutando
                    ? t('configure.alignmentConfirming')
                    : t('configure.alignmentConfirm')}
                </button>
                <p className="text-sm text-sem-warning">
                  <span className="inline-flex items-start gap-1.5">
                    <WarningIcon className="mt-0.5 h-4 w-4 shrink-0" />
                    <span>{t('configure.alignmentNeedConfirm')}</span>
                  </span>
                </p>
              </>
            )}
          </>
        )}
      </section>

      {/* ── Modelo ───────────────────────────────────────────────────────── */}
      <section
        className="card p-6 space-y-4"
        aria-labelledby="configure-model-title"
      >
        <h3
          id="configure-model-title"
          className="text-sm font-semibold text-pharma-700"
        >
          {t('configure.modelTitle')}
        </h3>

        <div className="space-y-2">
          <h4 className="text-sm font-medium text-slate-700">
            {t('configure.targetTitle')}
          </h4>
          <p className="text-xs text-slate-500">
            {t('configure.targetOptional')}
          </p>
          <div className="grid grid-cols-2 gap-4">
            <div>
              <label htmlFor="target_block" className="label">
                {t('configure.targetBlockLabel')}
              </label>
              <select
                id="target_block"
                className="input"
                value={targetBlock}
                onChange={(e) => {
                  setTargetBlock(e.target.value);
                  // Cambiar de bloque invalida la columna elegida: la
                  // variable de clase se vuelve a fijar.
                  setTargetColumn('');
                  setTarget(null);
                  setClasesTarget([]);
                }}
              >
                {(dataset?.blocks ?? []).map((bloque) => (
                  <option key={bloque.name} value={bloque.name}>
                    {bloque.name}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="target_column" className="label">
                {t('configure.targetColumnLabel')}
              </label>
              <select
                id="target_column"
                className="input"
                value={targetColumn}
                onChange={(e) => {
                  setTargetColumn(e.target.value);
                  if (e.target.value) {
                    void fijarVariableDeClase(targetBlock, e.target.value);
                  }
                }}
              >
                <option value="">{t('configure.targetColumnNone')}</option>
                {(columnas ?? []).map((columna) => (
                  <option key={columna} value={columna}>
                    {columna}
                  </option>
                ))}
              </select>
            </div>
          </div>
        </div>

        <ModelConfigForm
          onValidChange={setModelValid}
          supervisedAvailable={Boolean(target)}
          blocks={dataset?.blocks ?? []}
          palette={dataset?.palette ?? null}
          paletteClasses={clasesTarget}
          onSavePalette={guardarPaleta}
          paletteSaving={guardandoPaleta}
        />

        {paletaGuardada && (
          <p className="text-sm text-pharma-700">{t('palette.saved')}</p>
        )}
      </section>

      <footer className="flex justify-between pt-2">
        <button type="button" className="btn-secondary" onClick={onBack}>
          {t('configure.back')}
        </button>
        <button
          type="button"
          className="btn-primary"
          onClick={ejecutarAnalisis}
          disabled={!puedeEjecutar}
        >
          {ejecutando ? t('configure.running') : t('configure.run')}
        </button>
      </footer>
    </div>
  );
}
