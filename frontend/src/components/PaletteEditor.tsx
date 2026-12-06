import { useEffect, useRef, useState } from 'react';
import {
  PALETTE_PRESETS,
  colorsForPreset,
  defaultColorAt,
  isValidColor,
  toHex6,
  type PalettePreset,
  type PalettePresetId,
} from '../lib/palette';
import type { BlockRef, PaletteSpec } from '../lib/types';
import { useTranslate } from '../i18n';

type Props = {
  /**
   * Bloques de la receta: de acá sale la cantidad de colores por bloque
   * (S1.1). Solo los bloques con rol `block` participan: la metadata no
   * entra al modelo ni a las figuras.
   */
  blocks: BlockRef[];
  /**
   * Clases distintas del target (S2.1).
   *
   * Vacío si la receta no tiene variable de clase; con una sola clase el
   * grupo de clases no se muestra (S2.3).
   */
  classNames: string[];
  /** Paleta guardada en la receta (`null` si no hay). */
  palette: PaletteSpec | null;
  /** Guarda la paleta en la receta (S5.1). */
  onSave?: (palette: PaletteSpec) => void;
  /**
   * Avisa si la paleta es válida.
   *
   * Un hexadecimal inválido bloquea el envío del análisis (S4.2).
   */
  onValidChange?: (isValid: boolean) => void;
  /** La paleta se está guardando: el botón se deshabilita. */
  saving?: boolean;
};

/** Colores de los bloques: los guardados o, si no hay, los del backend. */
function initialBlockColors(
  blockNames: string[],
  palette: PaletteSpec | null,
): Record<string, string> {
  const colores: Record<string, string> = {};
  blockNames.forEach((name, index) => {
    colores[name] = palette?.block_colors?.[name] ?? defaultColorAt(index);
  });
  return colores;
}

/** Colores de las clases: los guardados o, si no hay, los del backend. */
function initialGroupColors(
  classNames: string[],
  palette: PaletteSpec | null,
): Record<string, string> {
  const colores: Record<string, string> = {};
  classNames.forEach((name, index) => {
    colores[name] = palette?.group_colors?.[name] ?? defaultColorAt(index);
  });
  return colores;
}

/**
 * Indexa una lista de colores por nombre.
 *
 * Si la lista es más corta que los nombres (una paleta con menos colores
 * que bloques o clases), el ciclo se repite.
 */
function colorsByName(
  names: string[],
  colors: string[],
): Record<string, string> {
  const indexados: Record<string, string> = {};
  names.forEach((name, index) => {
    indexados[name] = colors[index] ?? defaultColorAt(index);
  });
  return indexados;
}

/**
 * ¿Los colores son los de un preset?
 *
 * Se usa para saber qué paleta predefinida describe el borrador: si el
 * usuario guardó una paleta que viene de un preset, el selector lo sigue
 * marcando.
 */
function coincideConPreset(
  preset: PalettePreset,
  colores: Record<string, string>,
  nombres: string[],
): boolean {
  return nombres.every(
    (name, index) =>
      (colores[name] ?? '').toLowerCase() ===
      preset.colors[index % preset.colors.length].toLowerCase(),
  );
}

type ColorRowProps = {
  /** Nombre del bloque o de la clase: se muestra al lado del control. */
  name: string;
  /** Color actual (puede ser inválido: por eso el campo es editable). */
  value: string;
  /** Color que se ve en la muestra cuando el valor no es un hexadecimal. */
  fallback: string;
  onChange: (value: string) => void;
  onRestore: () => void;
};

/**
 * Un color: selector nativo del sistema + hexadecimal editable (S4.1).
 *
 * Los dos controles están sincronizados: escribir el hexadecimal actualiza
 * la muestra y mover el selector actualiza el hexadecimal. Al lado va el
 * nombre del bloque o de la clase: la información no depende del color
 * (S4.3).
 */
function ColorRow({ name, value, fallback, onChange, onRestore }: ColorRowProps) {
  const t = useTranslate();
  const invalido = !isValidColor(value);

  return (
    <li className="flex flex-wrap items-center justify-between gap-3 border-t border-pharma-200 pt-3">
      <span className="min-w-0 truncate font-mono text-sm font-medium text-slate-800">
        {name}
      </span>

      <div className="flex items-center gap-2">
        <input
          type="color"
          value={toHex6(value, fallback)}
          onChange={(event) => onChange(event.target.value)}
          aria-label={t('palette.colorLabel', { name })}
          className="h-9 w-12 cursor-pointer rounded border border-slate-300 bg-white p-1"
        />
        <input
          type="text"
          value={value}
          onChange={(event) => onChange(event.target.value)}
          aria-label={t('palette.hexLabel', { name })}
          aria-invalid={invalido}
          spellCheck={false}
          autoComplete="off"
          className="input w-36 font-mono"
        />
        <button
          type="button"
          onClick={onRestore}
          aria-label={t('palette.restoreDefaultLabel', { name })}
          className="btn-secondary px-3 py-1.5 text-xs"
        >
          {t('palette.restoreDefault')}
        </button>
      </div>

      {invalido && (
        <p role="alert" className="w-full text-xs text-red-700">
          {t('palette.invalidHex', { name })}
        </p>
      )}
    </li>
  );
}

/**
 * Control de la paleta de las figuras.
 *
 * Un color por bloque ómico (S1) y uno por clase del target (S2), con
 * paletas predefinidas (S3) y un botón para restaurar el default de cada
 * color (S3.4). La paleta se guarda en la receta (S5): el análisis la usa
 * solo, sin que el renderer la mande en el model request.
 */
export function PaletteEditor({
  blocks,
  classNames,
  palette,
  onSave,
  onValidChange,
  saving = false,
}: Props) {
  const t = useTranslate();

  const blockNames = blocks
    .filter((bloque) => bloque.role === 'block')
    .map((bloque) => bloque.name);

  const [blockColors, setBlockColors] = useState<Record<string, string>>(() =>
    initialBlockColors(blockNames, palette),
  );
  const [groupColors, setGroupColors] = useState<Record<string, string>>(() =>
    initialGroupColors(classNames, palette),
  );
  const [presetId, setPresetId] = useState<PalettePresetId | null>(null);

  /**
   * Firma del contenido de la receta.
   *
   * El borrador se reinicia cuando cambia la receta (una paleta nueva, un
   * bloque más, otras clases). Es una cadena para no depender de la
   * identidad de los arrays: si no, el efecto se dispararía en cada render.
   */
  const firma = JSON.stringify({ blockNames, classNames, palette });

  useEffect(() => {
    const nuevosBloques = initialBlockColors(blockNames, palette);
    const nuevasClases = initialGroupColors(classNames, palette);
    setBlockColors(nuevosBloques);
    setGroupColors(nuevasClases);
    // La paleta predefinida se sigue marcando solo si describe los colores
    // nuevos; si no, no hay ninguna marcada.
    setPresetId((previo) => {
      if (!previo) return null;
      const preset = PALETTE_PRESETS.find((p) => p.id === previo);
      if (!preset) return null;
      const bloquesOk = coincideConPreset(preset, nuevosBloques, blockNames);
      const clasesOk = coincideConPreset(preset, nuevasClases, classNames);
      return bloquesOk && clasesOk ? previo : null;
    });
    // `firma` resume todo lo que se usa acá adentro.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [firma]);

  const hayClases = classNames.length > 1;

  const esValido =
    blockNames.every((name) => isValidColor(blockColors[name] ?? '')) &&
    (!hayClases ||
      classNames.every((name) => isValidColor(groupColors[name] ?? '')));

  // Aviso al padre cuando la validez cambia (no en cada render).
  const ultimaValidez = useRef<boolean | null>(null);
  useEffect(() => {
    if (!onValidChange) return;
    if (ultimaValidez.current === esValido) return;
    ultimaValidez.current = esValido;
    onValidChange(esValido);
  }, [esValido, onValidChange]);

  /** Aplica una paleta predefinida a los bloques y a las clases (S3.2). */
  const aplicarPreset = (preset: PalettePreset) => {
    setPresetId(preset.id);
    setBlockColors(
      colorsByName(blockNames, colorsForPreset(preset, blockNames.length)),
    );
    setGroupColors(
      colorsByName(classNames, colorsForPreset(preset, classNames.length)),
    );
  };

  /** Edita un color a mano: la paleta predefinida deja de describirla. */
  const cambiarColor = (
    destino: 'block' | 'group',
    name: string,
    value: string,
  ) => {
    setPresetId(null);
    if (destino === 'block') {
      setBlockColors((previos) => ({ ...previos, [name]: value }));
    } else {
      setGroupColors((previos) => ({ ...previos, [name]: value }));
    }
  };

  /** Devuelve un color al default del backend (S3.4). */
  const restaurar = (destino: 'block' | 'group', name: string, index: number) => {
    setPresetId(null);
    const defaultColor = defaultColorAt(index);
    if (destino === 'block') {
      setBlockColors((previos) => ({ ...previos, [name]: defaultColor }));
    } else {
      setGroupColors((previos) => ({ ...previos, [name]: defaultColor }));
    }
  };

  const guardar = () => {
    if (!esValido || !onSave) return;
    onSave({
      block_colors: { ...blockColors },
      group_colors: { ...groupColors },
    });
  };

  return (
    <fieldset className="space-y-4 rounded-lg border border-slate-200 p-4">
      <legend className="label">{t('palette.title')}</legend>
      <p className="text-xs text-slate-500">{t('palette.description')}</p>

      {/* ── Paletas predefinidas (S3) ───────────────────────────────────── */}
      <div className="space-y-2">
        <div
          role="radiogroup"
          aria-label={t('palette.presetLegend')}
          className="flex flex-wrap gap-2"
        >
          {PALETTE_PRESETS.map((preset) => {
            const seleccionado = presetId === preset.id;
            return (
              <button
                key={preset.id}
                type="button"
                role="radio"
                aria-checked={seleccionado}
                aria-label={preset.name}
                onClick={() => aplicarPreset(preset)}
                className={`flex items-center gap-2 rounded-lg border-2 px-2.5 py-1.5 transition-colors ${
                  seleccionado
                    ? 'border-pharma-500 bg-pharma-50'
                    : 'border-slate-200 bg-white hover:border-pharma-300 hover:bg-pharma-50'
                }`}
              >
                <span aria-hidden="true" className="flex -space-x-1">
                  {preset.colors.slice(0, 6).map((color, index) => (
                    <span
                      key={index}
                      className="h-4 w-4 rounded-full ring-2 ring-white"
                      style={{ backgroundColor: color }}
                    />
                  ))}
                </span>
                <span className="text-xs font-medium text-pharma-700">
                  {preset.name}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      {/* ── Un color por bloque ómico (S1) ──────────────────────────────── */}
      {blockNames.length > 0 && (
        <fieldset className="space-y-2">
          <legend className="label">{t('palette.blockLegend')}</legend>
          <ul className="space-y-2">
            {blockNames.map((name, index) => (
              <ColorRow
                key={name}
                name={name}
                value={blockColors[name] ?? ''}
                fallback={defaultColorAt(index)}
                onChange={(value) => cambiarColor('block', name, value)}
                onRestore={() => restaurar('block', name, index)}
              />
            ))}
          </ul>
        </fieldset>
      )}

      {/* ── Un color por clase del target (S2) ──────────────────────────── */}
      {hayClases && (
        <fieldset className="space-y-2">
          <legend className="label">{t('palette.classLegend')}</legend>
          <ul className="space-y-2">
            {classNames.map((name, index) => (
              <ColorRow
                key={name}
                name={name}
                value={groupColors[name] ?? ''}
                fallback={defaultColorAt(index)}
                onChange={(value) => cambiarColor('group', name, value)}
                onRestore={() => restaurar('group', name, index)}
              />
            ))}
          </ul>
        </fieldset>
      )}

      {!esValido && (
        <p
          role="alert"
          className="text-sm text-amber-800 bg-amber-50 border border-amber-200 rounded px-3 py-2"
        >
          {t('palette.invalidSummary')}
        </p>
      )}

      <div className="flex items-center gap-3">
        <button
          type="button"
          className="btn-primary"
          onClick={guardar}
          disabled={!esValido || saving || !onSave}
        >
          {saving ? t('palette.saving') : t('palette.save')}
        </button>
      </div>
    </fieldset>
  );
}
