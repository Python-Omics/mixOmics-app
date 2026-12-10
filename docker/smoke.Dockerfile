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
# Pythomics — imagen del SMOKE (la app Electron real, headless).
#
# Qué verifica: que la app compilada arranca, que el renderer monta, que la
# CSP no bloquea nada, que el log rota, que el canal de figuras valida el
# nombre y —si el backend respondió— que la figura llega de punta a punta.
# Es el guardián de la build de producción, que estuvo rota una vez sin que
# nadie lo notara (todo el mundo trabajaba con `npm run dev`).
#
# Por qué una imagen aparte: el smoke necesita DOS mundos en el mismo
# contenedor — el frontend (Node + Electron + un display virtual) y el backend
# (Python + pythomics), porque el proceso Electron spawnea el backend.
#
#
# ── Build (el orden importa: la imagen del backend va primero) ──────────────
#
#   docker buildx build --build-context omics=../omics \
#     -f docker/backend.Dockerfile --target base -t pythomics-backend:base --load .
#   docker buildx build -f docker/smoke.Dockerfile -t pythomics-smoke:dev --load .
#
#
# ── Sobre qué imagen del backend se apoya ──────────────────────────────────
#
# `base` y NO `full`: el smoke solo corre un job **PCA**, que es Python puro
# (NipalsPCA) y no necesita R. Con `base` la imagen pesa 1.3 GB menos y se
# construye 7 minutos más rápido. Cuando el smoke necesite DIABLO, se cambia
# a `full` y nada más.
#
# El layout lo fija el código real:
#   frontend/electron/main.cjs → projectRoot = resolve(__dirname, '..', '..')
#   con el frontend en /opt/pythomics/app/frontend, projectRoot queda en
#   /opt/pythomics/app y backendDir en /opt/pythomics/app/backend — que es
#   exactamente donde la imagen del backend deja el backend. ✓
#
FROM pythomics-backend:base AS smoke

USER root

# Node 22, copiado de la imagen oficial en vez de instalado por apt: node y el
# backend son las dos bases Debian 12 (bookworm), así que el glibc coincide y
# el copy es limpio.
COPY --from=node:22-bookworm-slim /usr/local/ /usr/local/

# Las librerías que Electron necesita (son las mismas que lista el CI) más
# xvfb para el display virtual: en un contenedor no hay servidor X.
RUN apt-get update && apt-get install -y --no-install-recommends \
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
        libgtk-3-0 \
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
        xvfb \
        xauth \
        fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

# /tmp/.X11-unix es donde X guarda el socket del display. Xvfb NO lo puede
# crear si no es root ("_XSERVTransmkdir: ERROR: euid != 0"), y sin el socket
# Electron falla con "Missing X server or $DISPLAY" y xvfb-run se queda
# esperando. Se crea en la imagen, con los permisos estándar (1777).
RUN mkdir -p /tmp/.X11-unix && chmod 1777 /tmp/.X11-unix

# Electron no puede usar el sandbox de Chromium sin el binario `chrome-sandbox`
# con el bit setuid (que el runner no trae): se desactiva por entorno, igual
# que hace el CI. NO es una comprobación del sandbox: el smoke verifica la
# app, no el aislamiento.
ENV ELECTRON_DISABLE_SANDBOX=1 \
    LIBGL_ALWAYS_SOFTWARE=1 \
    HOME=/home/pythomics

USER pythomics

WORKDIR /opt/pythomics/app/frontend

# El lockfile primero: la capa de `npm ci` se reutiliza mientras no cambien
# package.json / package-lock.json.
COPY --chown=pythomics:pythomics frontend/package.json frontend/package-lock.json ./
RUN npm ci

# El código después. El .dockerignore deja fuera node_modules y dist.
COPY --chown=pythomics:pythomics frontend/ ./

# El binario de Electron: npm >= 11.19 bloquea los scripts de instalación por
# defecto, así que `npm ci` NO lo baja. Hay que correr el instalador a mano
# (es lo que hace el CI).
RUN node node_modules/electron/install.js \
 && test -x node_modules/electron/dist/electron

# El smoke real: compila la app de producción y abre Electron contra el
# build, con el display virtual de Xvfb.
#
# OJO: NO se usa `xvfb-run`. En este entorno su protocolo de espera no
# funciona: xvfb-run espera el SIGUSR1 con el que Xvfb avisa que está listo
# para aceptar conexiones, y ese aviso no llega → se queda en `wait` para
# siempre y la variable DISPLAY nunca se exporta (Electron falla con
# "Missing X server or $DISPLAY"). Por eso el Xvfb se levanta a mano y el
# DISPLAY se fija explícitamente.
#
# El display es un 1280x1024 de software (LIBGL_ALWAYS_SOFTWARE=1): el smoke
# solo necesita que el renderer monte, no que se vea nada.
CMD ["sh", "-c", "Xvfb :99 -screen 0 1280x1024x24 -nolisten tcp >/tmp/xvfb.log 2>&1 & sleep 2; DISPLAY=:99 exec npm run smoke"]
