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

import { useEffect, useMemo, useRef, useState } from 'react';
import { PaletteEditor } from './PaletteEditor';
import { buildKeepXSelection } from '../lib/api';
import { useProject } from '../lib/project-state';
import type {
  BackendModelType,
  BlockRef,
  KeepXValues,
  PaletteSpec,
  RccMethod,
} from '../lib/types';
import { useTranslate } from '../i18n';
import { WarningIcon } from './icons';
import type { MessageKey } from '../i18n/messages';

type Props = {
  onValidChange?: (isValid: boolean) => void;
  /**
   * Si el modelo supervisado puede ejecutarse.
   *
   * El DIABLO y el sPLS-DA son supervisados: sin variable de clase el
   * backend rechaza la solicitud con `E_TARGET_COLUMN_MISSING`. La pantalla
   * de configuración sabe si hay una columna elegida y lo pasa por acá.
   */
  supervisedAvailable?: boolean;
  /** Bloques de la receta: de acá salen los nombres y las dimensiones. */
  blocks: BlockRef[];
  /**
   * Paleta de las figuras guardada en la receta (`null` si no hay).
   *
   * La paleta vive en la receta (S5), no en el estado del proyecto: el
   * `ModelRequest` no la lleva.
   */
  palette?: PaletteSpec | null;
  /**
   * Clases distintas del target: una por color (S2).
   *
   * Vacío si la receta no tiene variable de clase.
   */
  paletteClasses?: string[];
  /** Guarda la paleta en la receta. */
  onSavePalette?: (palette: PaletteSpec) => void;
  /** La paleta se está guardando. */
  paletteSaving?: boolean;
};

/**
 * Parámetros propios de cada modelo.
 *
 * `n_components` es común y vive fuera del registro. Cada parámetro declara
 * cómo se renderiza; al sumar un modelo nuevo alcanza con registrar sus
 * parámetros acá, sin cambiar el formulario completo.
 */
type ParameterDef =
  | {
      kind: 'keepX';
      labelKey: MessageKey;
      helpKey: MessageKey;
      /**
       * El modelo se ajusta sobre un solo bloque de variables.
       *
       * El control muestra solo el primero: es el único que usa el backend.
       */
      singleBlock?: boolean;
      /** Aviso para cuando la receta tiene más de un bloque de variables. */
      multiBlockWarningKey?: MessageKey;
    }
  | {
      /**
       * Los dos bloques del RCC (S2) y su regularización (S3).
       *
       * Es un control propio: el RCC no tiene `keepX` y el backend exige
       * dos bloques de variables distintos.
       */
      kind: 'rcc';
      labelKey: MessageKey;
      helpKey: MessageKey;
      xBlockLabelKey: MessageKey;
      yBlockLabelKey: MessageKey;
      methodLabelKey: MessageKey;
    };

const MODEL_PARAMETERS: Record<BackendModelType, ParameterDef[]> = {
  PCA: [],
  DIABLO: [
    {
      kind: 'keepX',
      labelKey: 'model.keepXLabel',
      helpKey: 'model.keepXHelp',
    },
  ],
  'sPLS-DA': [
    {
      kind: 'keepX',
      labelKey: 'model.keepXLabel',
      helpKey: 'model.keepXHelpSingleBlock',
      singleBlock: true,
      multiBlockWarningKey: 'model.splsdaSingleBlockWarning',
    },
  ],
  // El sPCA admite varios bloques: el `keepX` es de cada uno, como en el
  // DIABLO. No pide variable de clase (no es supervisado).
  sPCA: [
    {
      kind: 'keepX',
      labelKey: 'model.keepXLabel',
      helpKey: 'model.keepXHelp',
    },
  ],
  // El iPCA no selecciona variables: no muestra el control de keepX. No pide
  // variable de clase (no es supervisado).
  iPCA: [],
  // El siPCA es el iPCA con selección de variables: el `keepX` es de cada
  // bloque, como en el sPCA.
  siPCA: [
    {
      kind: 'keepX',
      labelKey: 'model.keepXLabel',
      helpKey: 'model.keepXHelp',
    },
  ],
  // El RCC no selecciona variables: no muestra el control de keepX. Lo que
  // pide son los dos bloques (X e Y) y la regularización.
  RCC: [
    {
      kind: 'rcc',
      labelKey: 'model.rccLabel',
      helpKey: 'model.rccHelp',
      xBlockLabelKey: 'model.rccXBlockLabel',
      yBlockLabelKey: 'model.rccYBlockLabel',
      methodLabelKey: 'model.rccMethodLabel',
    },
  ],
};

/**
 * Opciones de modelo. Solo las que el backend acepta (S6, S31).
 *
 * La descripción vive en el catálogo de mensajes (`descriptionKey`): el copy
 * es traducible, el nombre del modelo no (nomenclatura científica en
 * inglés, RNF-U-3).
 */
const MODEL_OPTIONS: Array<{
  value: BackendModelType;
  label: string;
  descriptionKey: MessageKey;
  requiresClasses: boolean;
}> = [
  {
    value: 'PCA',
    label: 'PCA',
    descriptionKey: 'model.descPCA',
    requiresClasses: false,
  },
  {
    value: 'DIABLO',
    label: 'DIABLO',
    descriptionKey: 'model.descDIABLO',
    requiresClasses: true,
  },
  {
    value: 'sPLS-DA',
    label: 'sPLS-DA',
    descriptionKey: 'model.descSplsda',
    requiresClasses: true,
  },
  {
    value: 'sPCA',
    label: 'sPCA',
    descriptionKey: 'model.descSpca',
    requiresClasses: false,
  },
  {
    value: 'iPCA',
    label: 'iPCA',
    descriptionKey: 'model.descIpca',
    requiresClasses: false,
  },
  {
    value: 'siPCA',
    label: 'siPCA',
    descriptionKey: 'model.descSipca',
    requiresClasses: false,
  },
  {
    value: 'RCC',
    label: 'RCC',
    descriptionKey: 'model.descRcc',
    requiresClasses: false,
  },
];

/** Acota un valor de keepX al rango válido del bloque. */
function parseKeepXValue(raw: string, max: number): number | null {
  if (raw.trim() === '') return null;
  const parsed = Number(raw);
  if (!Number.isFinite(parsed)) return null;
  return Math.min(max, Math.max(0, Math.trunc(parsed)));
}

type KeepXParameterProps = {
  definition: Extract<ParameterDef, { kind: 'keepX' }>;
  blocks: BlockRef[];
  values: KeepXValues;
  onChange: (block: string, raw: string) => void;
};

/**
 * Control simple de selección de variables.
 *
 * Hay un único input por bloque: el número indica cuántas variables se
 * seleccionan por componente. El request repite ese valor para todos los
 * componentes del modelo.
 */
function KeepXParameter({
  definition,
  blocks,
  values,
  onChange,
}: KeepXParameterProps) {
  const t = useTranslate();
  const helpId = 'model-keepx-help';
  const variableBlocks = blocks.filter((block) => block.role === 'block');
  // El sPLS-DA es mono-bloque: el control ofrece el primer bloque de
  // variables, el único que usa el backend.
  const bloques = definition.singleBlock
    ? variableBlocks.slice(0, 1)
    : variableBlocks;

  return (
    <fieldset className="space-y-3" aria-describedby={helpId}>
      <legend className="label">{t(definition.labelKey)}</legend>
      <p id={helpId} className="text-xs text-slate-500">
        {t(definition.helpKey)}
      </p>

      <ul className="space-y-2">
        {bloques.map((block, blockIndex) => {
          const inputId = `model-keepx-${blockIndex}`;
          const infoId = `model-keepx-info-${blockIndex}`;
          const value = values[block.name];

          return (
            <li
              key={block.name}
              className="flex flex-wrap items-end justify-between gap-3 border-t border-pharma-200 pt-3"
            >
              <div id={infoId}>
                <span className="block font-mono text-sm font-medium text-slate-800">
                  {block.name}
                </span>
                <span className="block text-xs text-slate-500">
                  {t('model.keepXBlockVariables', {
                    count: block.n_variables,
                  })}
                </span>
                <span className="block text-xs text-slate-500">
                  {t('model.keepXRange', { max: block.n_variables })}
                </span>
              </div>
              {/*
                El label del input es `sr-only`, y Tailwind posiciona
                `sr-only` en `absolute`. Sin un ancestro posicionado, su
                bloque contenedor es el viewport: el `overflow: auto` de
                <main> no lo recorta y el label se escapa del área
                scrolleable — el documento crece y aparece una segunda
                barra de scroll (la de la página) con un rectángulo
                vacío debajo del shell. Con `relative` el wrapper pasa a
                ser su bloque contenedor y el recorte de <main> vuelve a
                aplicar.
              */}
              <div className="relative w-24">
                <label htmlFor={inputId} className="sr-only">
                  {t('model.keepXInputLabel', { block: block.name })}
                </label>
                <input
                  id={inputId}
                  type="number"
                  inputMode="numeric"
                  min={0}
                  max={block.n_variables}
                  step={1}
                  className="input"
                  value={value ?? ''}
                  aria-describedby={`${helpId} ${infoId}`}
                  onChange={(event) =>
                    onChange(block.name, event.target.value)
                  }
                />
              </div>
            </li>
          );
        })}
      </ul>

      {/*
        El aviso no bloquea: el backend es quien rechaza el análisis con un
        error claro. La UI avisa para que el usuario lo sepa antes.
      */}
      {definition.multiBlockWarningKey && variableBlocks.length > 1 && (
        <p
          role="status"
          className="text-sm text-sem-warning bg-sem-warning-bg border border-sem-warning-border rounded px-3 py-2"
        >
          <span className="inline-flex items-start gap-2">
            <WarningIcon className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{t(definition.multiBlockWarningKey)}</span>
          </span>
        </p>
      )}
    </fieldset>
  );
}

type RccParameterProps = {
  definition: Extract<ParameterDef, { kind: 'rcc' }>;
  blocks: BlockRef[];
  /** Bloque X elegido. */
  xBlock: string;
  /** Bloque Y elegido. */
  yBlock: string;
  /** Regularización elegida. */
  method: RccMethod;
  /** Cambia los dos bloques (o uno de los dos). */
  onChangeBlocks: (xBlock: string, yBlock: string) => void;
  /** Cambia la regularización. */
  onChangeMethod: (method: RccMethod) => void;
};

/**
 * Control de los dos bloques del RCC y de su regularización.
 *
 * El RCC relaciona dos bloques de variables: uno es X y el otro es Y, y
 * tienen que ser distintos. Solo se ofrecen los bloques de variables
 * (nunca el de metadatos).
 */
function RccParameter({
  definition,
  blocks,
  xBlock,
  yBlock,
  method,
  onChangeBlocks,
  onChangeMethod,
}: RccParameterProps) {
  const t = useTranslate();
  const helpId = 'model-rcc-help';
  const variableBlocks = blocks.filter((block) => block.role === 'block');
  const suficientes = variableBlocks.length >= 2;

  return (
    <fieldset className="space-y-3" aria-describedby={helpId}>
      <legend className="label">{t(definition.labelKey)}</legend>
      <p id={helpId} className="text-xs text-slate-500">
        {t(definition.helpKey)}
      </p>

      {!suficientes && (
        <p
          role="status"
          className="text-sm text-sem-warning bg-sem-warning-bg border border-sem-warning-border rounded px-3 py-2"
        >
          <span className="inline-flex items-start gap-2">
            <WarningIcon className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{t('model.rccNeedsTwoBlocks')}</span>
          </span>
        </p>
      )}

      <div className="grid grid-cols-2 gap-4">
        <div>
          <label htmlFor="rcc_x_block" className="label">
            {t(definition.xBlockLabelKey)}
          </label>
          <select
            id="rcc_x_block"
            className="input"
            value={xBlock}
            onChange={(event) => onChangeBlocks(event.target.value, yBlock)}
          >
            {variableBlocks.map((block) => (
              <option key={block.name} value={block.name}>
                {block.name}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="rcc_y_block" className="label">
            {t(definition.yBlockLabelKey)}
          </label>
          <select
            id="rcc_y_block"
            className="input"
            value={yBlock}
            onChange={(event) => onChangeBlocks(xBlock, event.target.value)}
          >
            {variableBlocks.map((block) => (
              <option key={block.name} value={block.name}>
                {block.name}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="max-w-xs">
        <label htmlFor="rcc_method" className="label">
          {t(definition.methodLabelKey)}
        </label>
        <select
          id="rcc_method"
          className="input"
          value={method}
          onChange={(event) =>
            onChangeMethod(event.target.value as RccMethod)
          }
        >
          <option value="ridge">{t('model.rccMethodRidge')}</option>
          <option value="shrinkage">{t('model.rccMethodShrinkage')}</option>
        </select>
      </div>
    </fieldset>
  );
}

/**
 * Form de configuración de modelo. Maneja su propia validación (los inputs)
 * y sincroniza con el estado global del proyecto.
 */
export function ModelConfigForm({
  onValidChange,
  supervisedAvailable,
  blocks,
  palette,
  paletteClasses,
  onSavePalette,
  paletteSaving,
}: Props) {
  const { state, setModelConfig } = useProject();
  const cfg = state.modelConfig;
  const t = useTranslate();

  /**
   * Validez de la paleta de las figuras.
   *
   * Un hexadecimal inválido bloquea el envío del análisis (S4.2): el
   * control de paleta avisa cuando cambia.
   */
  const [paletaValida, setPaletaValida] = useState(true);

  /**
   * El tipo de modelo vive en el estado del proyecto, que es compartido con
   * otras pantallas. Como el contrato del backend solo acepta PCA, DIABLO y
   * sPLS-DA (S6), un valor que no esté en el contrato se normaliza a PCA: el
   * catálogo de datasets de ejemplo sugiere `sPLS-DA` para uno de ellos.
   */
  const soportado = MODEL_OPTIONS.some((opcion) => opcion.value === cfg.model_type);
  useEffect(() => {
    if (!soportado) {
      setModelConfig({ model_type: 'PCA' });
    }
  }, [soportado, setModelConfig]);

  const selected = MODEL_OPTIONS.find((opcion) => opcion.value === cfg.model_type);
  const modelo: BackendModelType = selected?.value ?? 'PCA';
  const requiereClase = selected?.requiresClasses ?? false;
  const parametros = MODEL_PARAMETERS[modelo] ?? [];
  // El sPLS-DA es mono-bloque: solo se mira el primer bloque de variables,
  // el único cuyo keepX viaja en el request.
  const bloquesKeepX =
    modelo === 'sPLS-DA'
      ? blocks.filter((block) => block.role === 'block').slice(0, 1)
      : blocks;
  const keepXSelection = buildKeepXSelection(
    cfg.keepXValues,
    bloquesKeepX,
    cfg.n_components,
  );

  /**
   * Los bloques de variables de la receta: los unicos que el RCC puede
   * relacionar (nunca el de metadatos).
   */
  const bloquesVariables = useMemo(
    () => blocks.filter((block) => block.role === 'block'),
    [blocks],
  );

  /**
   * El RCC necesita dos bloques de variables **distintos**: sin eso no se
   * puede configurar (S2).
   */
  const rccBloquesOk =
    modelo !== 'RCC' ||
    (bloquesVariables.length >= 2 &&
      cfg.x_block !== '' &&
      cfg.y_block !== '' &&
      cfg.x_block !== cfg.y_block);

  /**
   * Los dos bloques del RCC se eligen solos: el primero y el segundo de la
   * receta. Si el estado todavia no tiene (o tiene bloques que ya no
   * existen), se corrigen.
   *
   * Dos bloques iguales NO se corrigen: el usuario puede elegirlos y el
   * formulario les dice que no sirven (S2).
   */
  useEffect(() => {
    if (modelo !== 'RCC' || bloquesVariables.length < 2) return;
    const nombres = bloquesVariables.map((bloque) => bloque.name);
    const x = nombres.includes(cfg.x_block) ? cfg.x_block : nombres[0];
    const y = nombres.includes(cfg.y_block)
      ? cfg.y_block
      : (nombres.find((nombre) => nombre !== x) ?? nombres[1]);
    if (x !== cfg.x_block || y !== cfg.y_block) {
      setModelConfig({ x_block: x, y_block: y });
    }
  }, [modelo, bloquesVariables, cfg.x_block, cfg.y_block, setModelConfig]);

  const isValid =
    cfg.n_components >= 1 &&
    cfg.n_components <= 10 &&
    (!requiereClase || supervisedAvailable === true) &&
    // El PCA y el iPCA no muestran el control de keepX: no hay nada que
    // validar de la selección de variables.
    (modelo === 'PCA' || modelo === 'iPCA' || keepXSelection.valid) &&
    rccBloquesOk &&
    paletaValida;

  /** Actualiza un input y acota su valor al número de variables del bloque. */
  const cambiarKeepX = (blockName: string, raw: string) => {
    const block = blocks.find((candidate) => candidate.name === blockName);
    if (!block) return;

    const value = parseKeepXValue(raw, block.n_variables);
    const keepXValues = { ...cfg.keepXValues };
    if (value === null) {
      delete keepXValues[blockName];
    } else {
      keepXValues[blockName] = value;
    }
    setModelConfig({ keepXValues });
  };

  // Aviso al padre cuando la validez cambia (no en cada render).
  const ultimaValidez = useRef<boolean | null>(null);
  useEffect(() => {
    if (!onValidChange) return;
    if (ultimaValidez.current === isValid) return;
    ultimaValidez.current = isValid;
    onValidChange(isValid);
  }, [isValid, onValidChange]);

  return (
    <form
      className="space-y-4"
      onSubmit={(e) => e.preventDefault()}
      aria-label={t('model.formLabel')}
    >
      <div
        role="radiogroup"
        aria-label={t('model.typeLabel')}
        className="flex flex-wrap items-center gap-4"
      >
        {MODEL_OPTIONS.map((opcion) => (
          <label key={opcion.value} className="flex items-center gap-2 text-sm">
            <input
              type="radio"
              name="model_type"
              value={opcion.value}
              checked={modelo === opcion.value}
              onChange={() => setModelConfig({ model_type: opcion.value })}
            />
            <span className="font-medium text-slate-800">{opcion.label}</span>
          </label>
        ))}
      </div>

      {selected && (
        <p className="text-xs text-slate-500">
          {t(selected.descriptionKey)}
        </p>
      )}

      <div className="max-w-xs">
        <label htmlFor="n_components" className="label">
          {t('model.componentsLabel')}
        </label>
        <input
          id="n_components"
          type="number"
          min={1}
          max={10}
          className="input"
          value={cfg.n_components}
          onChange={(e) =>
            setModelConfig({ n_components: Number(e.target.value) || 1 })
          }
        />
      </div>

      {parametros.map((parameter) => {
        if (parameter.kind === 'keepX') {
          return (
            <KeepXParameter
              key={parameter.kind}
              definition={parameter}
              blocks={blocks}
              values={cfg.keepXValues}
              onChange={cambiarKeepX}
            />
          );
        }
        return (
          <RccParameter
            key={parameter.kind}
            definition={parameter}
            blocks={blocks}
            xBlock={cfg.x_block}
            yBlock={cfg.y_block}
            method={cfg.rcc_method}
            onChangeBlocks={(x, y) => setModelConfig({ x_block: x, y_block: y })}
            onChangeMethod={(method) => setModelConfig({ rcc_method: method })}
          />
        );
      })}

      {/*
        La paleta de las figuras vive en la receta (S5): se edita acá, en
        el paso de configuración (S5.3), y se aplica sola a cada análisis
        de esa receta (S5.2).
      */}
      <PaletteEditor
        blocks={blocks}
        classNames={paletteClasses ?? []}
        palette={palette ?? null}
        onSave={onSavePalette}
        onValidChange={setPaletaValida}
        saving={paletteSaving}
      />

      {!isValid && (
        <p
          role="alert"
          className="text-sm text-sem-warning bg-sem-warning-bg border border-sem-warning-border rounded px-3 py-2"
        >
          {/*
            Icono + texto: la severidad no puede depender solo del color
            (WCAG 1.4.1). El icono es decorativo para el lector de
            pantalla: el texto ya la comunica.
          */}
          <span className="inline-flex items-start gap-2">
            <WarningIcon className="mt-0.5 h-4 w-4 shrink-0" />
            <span>
              {t('model.invalidMissing')}{' '}
              {cfg.n_components < 1 || cfg.n_components > 10
                ? `${t('model.invalidComponents')} `
                : ''}
              {requiereClase && !supervisedAvailable
                ? t('model.invalidNoTarget')
                : ''}
              {modelo === 'RCC' && !rccBloquesOk
                ? `${t('model.invalidRccBlocks')} `
                : ''}
            </span>
          </span>
        </p>
      )}
    </form>
  );
}
