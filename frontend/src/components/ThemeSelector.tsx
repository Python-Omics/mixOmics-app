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

import { THEMES, type ThemeId } from '../lib/themes';
import { useTranslate } from '../i18n';

type Props = {
  theme: ThemeId;
  onChange: (id: ThemeId) => void;
};

/** Swatch circular con los 5 colores de la paleta, superpuestos. */
function Palette({ colors }: { colors: readonly string[] }) {
  return (
    <span
      className="flex shrink-0 -space-x-1"
      aria-hidden="true"
    >
      {colors.map((c, i) => (
        <span
          key={i}
          className="w-5 h-5 rounded-full ring-2 ring-white"
          style={{ backgroundColor: c }}
        />
      ))}
    </span>
  );
}

/**
 * Selector de tema de colores.
 *
 * Radio-cards: cada opción muestra la paleta completa y el nombre. Sin
 * descripciones — el color habla por sí mismo.
 *
 * Accesibilidad: `role="radiogroup"` con `role="radio"` + `aria-checked`.
 */
export function ThemeSelector({ theme, onChange }: Props) {
  const t = useTranslate();

  return (
    <div
      role="radiogroup"
      aria-label={t('theme.groupLabel', { count: THEMES.length })}
      className="space-y-2"
    >
      {THEMES.map((def) => {
        const selected = def.id === theme;
        // El nombre del tema es un nombre propio (no se traduce); la marca
        // de aptitud para daltonismo SÍ va por el catálogo.
        const marcaCvd = def.cvdSafe ? t('theme.cvdBadge') : null;
        return (
          <button
            key={def.id}
            type="button"
            role="radio"
            aria-checked={selected}
            aria-label={marcaCvd ? `${def.name} — ${marcaCvd}` : def.name}
            onClick={() => onChange(def.id)}
            className={`w-full flex items-center gap-3 rounded-lg border-2 px-3 py-2.5 transition-colors ${
              selected
                ? 'border-pharma-500 bg-pharma-50'
                : 'border-slate-200 bg-white hover:border-pharma-300 hover:bg-pharma-50'
            }`}
          >
            <Palette colors={def.swatch} />

            <span className="flex-1 text-left text-sm font-medium text-pharma-700">
              {def.name}
            </span>

            {/*
              Marca de TEXTO (no un punto de color): el sello tiene que
              poder leerse sin depender del canal que está en duda. Es el
              mismo lenguaje visual que el sello de las paletas de figuras
              (`palette.cvdSafe`).
            */}
            {marcaCvd && (
              <span className="shrink-0 rounded bg-pharma-100 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-pharma-700">
                {marcaCvd}
              </span>
            )}

            {selected && (
              <span
                className="text-[10px] font-semibold uppercase tracking-wide text-white bg-pharma-500 rounded-full px-2 py-0.5"
                aria-hidden="true"
              >
                {t('theme.active')}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}