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
/** @type {import('tailwindcss').Config} */
export default {
  content: [
    './index.html',
    './src/**/*.{js,ts,jsx,tsx}',
  ],
  theme: {
    extend: {
      colors: {
        // Paleta de marca — los valores vienen de CSS custom properties
        // (ver src/styles/globals.css). Cambiar de tema es cambiar el
        // atributo `data-theme` del <html>, sin recompilar.
        pharma: {
          50:  'var(--p-50)',
          100: 'var(--p-100)',
          200: 'var(--p-200)',
          300: 'var(--p-300)',
          400: 'var(--p-400)',
          500: 'var(--p-500)',
          600: 'var(--p-600)',
          700: 'var(--p-700)',
          800: 'var(--p-800)',
          900: 'var(--p-900)',
        },
        /*
         * Semántica compartida: error y advertencia.
         *
         * Los valores vienen de las custom properties `--sem-*` (ver
         * src/styles/globals.css). Los 5 temas que existían hasta ahora
         * usan los mismos valores que tenía Tailwind hardcodeados
         * (`red-700`/`red-50`/`red-200` y `amber-800`/`amber-50`/
         * `amber-200`), así que el aspecto no cambia; lo que cambia es que
         * un tema apto para daltonismo puede redefinir los roles.
         */
        sem: {
          error: 'var(--sem-error)',
          'error-bg': 'var(--sem-error-bg)',
          'error-border': 'var(--sem-error-border)',
          warning: 'var(--sem-warning)',
          'warning-bg': 'var(--sem-warning-bg)',
          'warning-border': 'var(--sem-warning-border)',
        },
      },
      fontFamily: {
        sans: [
          'Inter Variable',
          'Inter',
          'system-ui',
          '-apple-system',
          'Segoe UI',
          'Roboto',
          'sans-serif',
        ],
        mono: [
          'JetBrains Mono',
          'Menlo',
          'Consolas',
          'monospace',
        ],
      },
    },
  },
  plugins: [],
};