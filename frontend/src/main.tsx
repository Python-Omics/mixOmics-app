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

import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
// Inter (variable font) se incluye en el bundle, no requiere CDN ni red.
// Cubre pesos 100-900 + italic en un solo archivo.
import '@fontsource-variable/inter';
import App from './App';
import { I18nProvider } from './i18n';
import './styles/globals.css';

const container = document.getElementById('root');
if (!container) {
  throw new Error('No se encontró #root en index.html');
}

createRoot(container).render(
  <StrictMode>
    <I18nProvider>
      <App />
    </I18nProvider>
  </StrictMode>,
);

// Ocultar el splash screen después del primer paint de React.
// requestAnimationFrame garantiza que la UI ya se pintó al menos una vez.
requestAnimationFrame(() => {
  const splash = document.getElementById('splash');
  if (splash) {
    splash.classList.add('hidden');
    // Remover del DOM después de la transición para liberar el listener
    setTimeout(() => splash.remove(), 300);
  }
});