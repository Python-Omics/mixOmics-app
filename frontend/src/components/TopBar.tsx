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
import { QuestionIcon, ChartIcon } from './icons';

type Props = {
  currentStep: Step;
  onOpenTutorial: () => void;
  onOpenExampleDatasets: () => void;
};

/** Títulos de cada paso: el copy vive en el catálogo de mensajes. */
const STEP_TITLES: Record<Step, MessageKey> = {
  load: 'topbar.step.load',
  configure: 'topbar.step.configure',
  results: 'topbar.step.results',
};

export function TopBar({ currentStep, onOpenTutorial, onOpenExampleDatasets }: Props) {
  const t = useTranslate();

  return (
    <header className="h-14 bg-white border-b border-pharma-200 flex items-center justify-between px-6 shrink-0">
      <div className="flex items-center gap-3">
        <span className="text-sm font-medium text-slate-700">
          {t(STEP_TITLES[currentStep])}
        </span>
      </div>

      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={onOpenExampleDatasets}
          className="btn-secondary"
          aria-label={t('topbar.datasetsLabel')}
        >
          <ChartIcon className="w-4 h-4" />
          <span>{t('topbar.datasets')}</span>
        </button>
        <button
          type="button"
          onClick={onOpenTutorial}
          className="btn-secondary"
          aria-label={t('topbar.tutorialLabel')}
        >
          <QuestionIcon className="w-4 h-4" />
          <span>{t('topbar.tutorial')}</span>
        </button>
      </div>
    </header>
  );
}