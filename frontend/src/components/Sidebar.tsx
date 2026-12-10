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

import type { Step } from '../lib/types';
import { useTranslate } from '../i18n';
import type { MessageKey } from '../i18n/messages';
import { CheckIcon, SettingsIcon } from './icons';

/** Cada paso apunta a su clave de mensaje: el copy vive en el catálogo. */
type StepDef = { id: Step; labelKey: MessageKey };

type Props = {
  steps: StepDef[];
  currentStep: Step;
  onSelect: (step: Step) => void;
  onOpenSettings: () => void;
  onGoHome: () => void;
};

export function Sidebar({
  steps,
  currentStep,
  onSelect,
  onOpenSettings,
  onGoHome,
}: Props) {
  const t = useTranslate();
  const currentIndex = steps.findIndex((s) => s.id === currentStep);

  return (
    <aside className="w-64 bg-pharma-700 text-white flex flex-col shrink-0">
      <div className="p-6 border-b border-pharma-900">
        {/* El título es el botón de volver a Inicio. Va dentro del <h1> para
            que la pantalla del pipeline siga teniendo su único encabezado
            de nivel 1. */}
        <h1 className="text-xl font-bold tracking-tight">
          <button
            type="button"
            onClick={onGoHome}
            title={t('nav.goHome')}
            className="rounded-md hover:text-pharma-100 transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pharma-300"
          >
            {t('app.name')}
          </button>
        </h1>
        <p className="text-xs text-pharma-200 mt-1">
          {t('nav.subtitle')}
        </p>
      </div>

      <nav className="flex-1 p-4" aria-label={t('nav.stepsLabel')}>
        <ol className="space-y-2">
          {steps.map((s, idx) => {
            const active = s.id === currentStep;
            const completed = idx < currentIndex;
            return (
              <li key={s.id}>
                <button
                  type="button"
                  onClick={() => onSelect(s.id)}
                  className={`w-full text-left flex items-center gap-3 px-3 py-2 rounded-md transition-colors ${
                    active
                      ? 'bg-pharma-500 text-white shadow-sm'
                      : completed
                        ? 'text-pharma-100 hover:bg-pharma-800 hover:text-white'
                        : 'text-pharma-200 hover:bg-pharma-800 hover:text-white'
                  }`}
                  aria-current={active ? 'step' : undefined}
                >
                  <span
                    className={`w-7 h-7 rounded-full flex items-center justify-center text-xs font-bold shrink-0 ${
                      active
                        ? 'bg-white text-pharma-700'
                        : completed
                          ? 'bg-pharma-400 text-white'
                          : 'bg-pharma-800 text-pharma-200'
                    }`}
                    aria-hidden="true"
                  >
                    {completed ? <CheckIcon className="w-4 h-4" /> : idx + 1}
                  </span>
                  <span className="text-sm font-medium">{t(s.labelKey)}</span>
                </button>
              </li>
            );
          })}
        </ol>
      </nav>

      <div className="p-4 border-t border-pharma-900">
        <button
          type="button"
          onClick={onOpenSettings}
          className="w-full flex items-center gap-3 px-3 py-2 rounded-md text-pharma-200 hover:bg-pharma-800 hover:text-white transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pharma-300"
          aria-label={t('nav.openSettings')}
        >
          <SettingsIcon className="w-5 h-5" />
          <span className="text-sm font-medium">{t('nav.settings')}</span>
        </button>
      </div>
    </aside>
  );
}