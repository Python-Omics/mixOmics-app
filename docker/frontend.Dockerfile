# syntax=docker/dockerfile:1.7

# Py-Omics Studio — port a Python de la librería mixOmics (R/Bioconductor).
#
# Copyright (C) 2026 Javier Campos
#
# SPDX-License-Identifier: AGPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, version 3.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# Pythomics — imagen del FRONTEND (Node + Playwright).
#
# Para qué sirve: correr la suite E2E de Playwright y el build del renderer
# (typecheck + guardián de i18n + vite build) sin instalar Node ni los
# navegadores en la máquina.
#
# Qué NO necesita: Python. Los E2E corren contra el dev server de Vite con el
# mock del preload inyectado (`playwright.config.ts`), así que no hablan con el
# backend real. Para el backend va `docker/backend.Dockerfile`.
#
# Build
#   docker buildx build -f docker/frontend.Dockerfile -t pythomics-frontend:dev .
#
#
# ── VERSIONES ───────────────────────────────────────────────────────────────
#
#   Node 22      el mínimo del frontend es 20.10 (package.json engines); el CI
#                usa 22, así que la imagen usa 22 para no divergir.
#   Chromium     el que pida la versión de @playwright/test del lockfile: lo
#                instala `npx playwright install`, que lee la versión desde el
#                propio paquete.
#
# Bookworm (Debian 12) para que sea la misma base que la imagen del backend:
# así el `COPY --from` de Node hacia la imagen del smoke copia node/npm sin
# problemas de glibc.
#
FROM node:22-bookworm-slim AS frontend

# Chromium necesita un montón de libs del sistema. La lista es la de
# `npx playwright install --with-deps` para Debian 12.
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        fonts-liberation \
        fonts-noto-color-emoji \
        libasound2 \
        libatk-bridge2.0-0 \
        libatk1.0-0 \
        libatspi2.0-0 \
        libcairo2 \
        libcups2 \
        libdbus-1-3 \
        libdrm2 \
        libgbm1 \
        libglib2.0-0 \
        libnspr4 \
        libnss3 \
        libpango-1.0-0 \
        libx11-6 \
        libxcb1 \
        libxcomposite1 \
        libxdamage1 \
        libxext6 \
        libxfixes3 \
        libxkbcommon0 \
        libxrandr2 \
        libxshmfence1 \
        libxss1 \
        libxtst6 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/pythomics/app/frontend

# Primero el lockfile: `npm ci` es la capa que más se reutiliza (solo cambia
# cuando cambian package.json / package-lock.json, no cuando cambia el código).
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

# Después el código.
COPY frontend/ ./

# El CONTRATO COMPARTIDO (backend/tests/contract.json).
#
# Los 4 tests de "costura con el backend real" lo leen para comparar lo que
# el renderer manda y lo que el mock sirve contra los cuerpos canónicos.
# `rutaContrato()` en tests/e2e/frontend.spec.ts lo busca subiendo TRES
# niveles desde el spec (tests/e2e → tests → frontend → raíz de la app) y de
# ahí `backend/tests/contract.json`.
#
# Por eso esta imagen conserva el layout del repo: el frontend queda en
# /opt/pythomics/app/frontend y el contrato en
# /opt/pythomics/app/backend/tests/contract.json — el mismo layout que usa la
# imagen del backend (que a su vez lo necesita para los datasets de ejemplo).
# Es la simetría del contrato compartido: cada lado necesita un archivo del
# otro, y el contrato es justamente el punto de encuentro.
COPY backend/tests/contract.json /opt/pythomics/app/backend/tests/contract.json

# El navegador de Playwright. Va en su propia capa para no re-descargarse
# cuando cambia el código.
#
# OJO: NO hace falta el binario de Electron acá. npm >= 11.19 bloquea los
# scripts de instalación por defecto, así que `npm ci` no baja el binario de
# electron: los E2E corren en el browser, no en Electron. Para el smoke
# (docker/smoke.Dockerfile) sí hace falta, y ahí se baja a mano.
RUN npx playwright install --with-deps chromium

# Comandos típicos:
#   docker run --rm pythomics-frontend:dev npm run typecheck
#   docker run --rm pythomics-frontend:dev npm run build
#   docker run --rm pythomics-frontend:dev npx playwright test --project=chromium
CMD ["npx", "playwright", "test", "--project=chromium"]
