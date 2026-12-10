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

import { useEffect, useRef, useState } from 'react';
import { CloseIcon, ExternalLinkIcon, PaletteIcon } from './icons';
import { ExternalServicesPanel } from './ExternalServicesPanel';
import { ThemeSelector } from './ThemeSelector';
import { useTheme } from '../lib/use-theme';
import { LANG_LABELS, LANGS, useLang, useTranslate } from '../i18n';
import type { MessageKey } from '../i18n/messages';

type Props = {
  open: boolean;
  onClose: () => void;
};

/**
 * Secciones del panel de configuración. Solo una activa por ahora.
 * El `labelKey` es una clave de mensaje: el copy vive en el catálogo.
 */
const SECTIONS = [
  {
    id: 'personalization',
    labelKey: 'settings.personalization',
    icon: PaletteIcon,
  },
  {
    id: 'externalServices',
    labelKey: 'settings.ext.section',
    icon: ExternalLinkIcon,
  },
] as const satisfies ReadonlyArray<{
  id: string;
  labelKey: MessageKey;
  icon: typeof PaletteIcon;
}>;

type SectionId = (typeof SECTIONS)[number]['id'];

/**
 * Modal de configuración — panel horizontal.
 *
 * Layout: sidebar de secciones a la izquierda, contenido de la sección
 * seleccionada a la derecha. Escala a más secciones sin tocar el layout
 * (API key de LLM, backend, privacidad, etc.).
 *
 * Accesibilidad:
 *   - role="dialog" + aria-modal + aria-labelledby
 *   - Cierre con Escape, backdrop clickeable, focus inicial en cerrar
 *   - Sidebar como <nav> con aria-current en la sección activa
 */
export function SettingsModal({ open, onClose }: Props) {
  const closeRef = useRef<HTMLButtonElement>(null);
  const { theme, setTheme } = useTheme();
  const { lang, setLang } = useLang();
  const t = useTranslate();
  const [section, setSection] = useState<SectionId>('personalization');

  useEffect(() => {
    if (!open) return;

    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);

    // Foco inicial en el botón de cerrar (accesibilidad)
    closeRef.current?.focus();

    return () => document.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  const active = SECTIONS.find((s) => s.id === section) ?? SECTIONS[0];
  const ActiveIcon = active.icon;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="settings-title"
    >
      {/* Backdrop clickeable */}
      <div
        className="absolute inset-0 bg-slate-900/50"
        onClick={onClose}
        aria-hidden="true"
      />

      {/* Panel horizontal: sidebar + contenido */}
      <div className="relative w-full max-w-3xl bg-white rounded-lg shadow-xl border border-slate-200 flex overflow-hidden">
        {/* ─── Sidebar de secciones ─────────────────────────────────────── */}
        <nav
          className="w-52 shrink-0 bg-pharma-700 p-3 flex flex-col"
          aria-label={t('settings.sectionsLabel')}
        >
          <p className="px-3 pt-1 pb-3 text-[10px] font-semibold uppercase tracking-wider text-pharma-100">
            {t('settings.sectionsHeading')}
          </p>
          <ul className="space-y-1">
            {SECTIONS.map((s) => {
              const isActive = s.id === section;
              const Icon = s.icon;
              return (
                <li key={s.id}>
                  <button
                    type="button"
                    onClick={() => setSection(s.id)}
                    aria-current={isActive ? 'page' : undefined}
                    className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-md text-left text-sm transition-colors ${
                      isActive
                        ? 'bg-pharma-500 text-white font-medium'
                        : 'text-pharma-100 hover:bg-pharma-800'
                    }`}
                  >
                    <Icon className="w-4 h-4 shrink-0" />
                    <span>{t(s.labelKey)}</span>
                  </button>
                </li>
              );
            })}
          </ul>

          {/* Espacio para futuras secciones (API key, backend, etc.) */}
          <div className="mt-auto pt-4 px-3 border-t border-pharma-800">
            <p className="text-[10px] text-pharma-200 leading-relaxed">
              {t('settings.moreSections')}
            </p>
          </div>
        </nav>

        {/* ─── Contenido ───────────────────────────────────────────────── */}
        <div className="flex-1 flex flex-col min-w-0 max-h-[80vh]">
          {/* Header del panel */}
          <div className="flex items-start justify-between gap-4 p-5 pb-3 border-b border-slate-200 shrink-0">
            <h2
              id="settings-title"
              className="text-base font-semibold text-pharma-700"
            >
              {t('settings.title')}
            </h2>
            <button
              ref={closeRef}
              type="button"
              onClick={onClose}
              className="btn-ghost text-slate-500 hover:text-slate-700 shrink-0"
              aria-label={t('settings.closeLabel')}
            >
              <CloseIcon className="w-5 h-5" />
            </button>
          </div>

          {/* Cuerpo scrolleable */}
          <div className="flex-1 overflow-y-auto p-5">
            {active.id === 'personalization' && (
              <section aria-label={t('settings.personalization')}>
                <div className="flex items-center gap-2.5 mb-4">
                  <ActiveIcon className="w-4 h-4 text-pharma-500 shrink-0" />
                  <h3 className="text-sm font-semibold text-pharma-700">
                    {t(active.labelKey)}
                  </h3>
                </div>
                <p className="text-xs font-medium text-slate-700 mb-3">
                  {t('settings.themeHeading')}
                </p>
                <ThemeSelector theme={theme} onChange={setTheme} />

                {/* Selector de idioma — mismo patrón visual que los temas */}
                <div className="mt-6">
                  <p className="text-xs font-medium text-slate-700 mb-3">
                    {t('settings.languageHeading')}
                  </p>
                  <div
                    role="radiogroup"
                    aria-label={t('settings.languageHeading')}
                    className="space-y-2"
                  >
                    {LANGS.map((langOption) => {
                      const selected = langOption === lang;
                      return (
                        <button
                          key={langOption}
                          type="button"
                          role="radio"
                          aria-checked={selected}
                          aria-label={LANG_LABELS[langOption]}
                          onClick={() => setLang(langOption)}
                          className={`w-full flex items-center gap-3 rounded-lg border-2 px-3 py-2.5 transition-colors ${
                            selected
                              ? 'border-pharma-500 bg-pharma-50'
                              : 'border-slate-200 bg-white hover:border-pharma-300 hover:bg-pharma-50'
                          }`}
                        >
                          <span className="flex-1 text-left text-sm font-medium text-pharma-700">
                            {LANG_LABELS[langOption]}
                          </span>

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
                </div>
              </section>
            )}

            {active.id === 'externalServices' && (
              <section aria-label={t('settings.ext.section')}>
                <div className="flex items-center gap-2.5 mb-4">
                  <ActiveIcon className="w-4 h-4 text-pharma-500 shrink-0" />
                  <h3 className="text-sm font-semibold text-pharma-700">
                    {t(active.labelKey)}
                  </h3>
                </div>
                <ExternalServicesPanel />
              </section>
            )}
          </div>

          {/* Footer */}
          <div className="flex justify-end p-4 px-5 border-t border-slate-200 shrink-0">
            <button type="button" onClick={onClose} className="btn-secondary">
              {t('settings.close')}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}