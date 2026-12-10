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
# Pythomics — imagen del BACKEND (FastAPI + R + mixOmics + pythomics).
#
# Esta imagen es el ENTORNO de desarrollo y de CI. No es el runtime del
# producto: la app que se entrega sigue siendo el instalador de Electron.
#
# Targets
#   base  → Python 3.13 + la app + pythomics[viz].
#           PCA sí; DIABLO no (la sonda de capabilities.py responde
#           r_available=false y la API devuelve 503 E_R_NOT_AVAILABLE).
#   full  → base + R 4.6.0 + mixOmics (Bioconductor 3.24) + rpy2. Todo.
#   build → full + PyInstaller: produce el bundle del backend.
#           Es el rol de largo plazo (build environment del artefacto).
#
# Build
#   docker buildx build \
#     --build-context omics=../omics \
#     -f docker/backend.Dockerfile --target full -t pythomics-backend:full .
#
# El contexto nombrado `omics` es la librería (repo privado, hermano de este).
# El contexto principal es la raíz de mixOmics-app.
#
#
# ── LAYOUT (imprescindible — no cambiar sin releer esto) ────────────────────
#
#   /opt/pythomics/
#   ├── app/backend/    ← app/backend      (copia de esta app)
#   └── omics/          ← la librería      (contexto nombrado)
#
# `backend/requirements.txt` trae `-e ../../omics[r,viz]`. Desde
# /opt/pythomics/app/backend, `../../omics` resuelve /opt/pythomics/omics ✓
# — por eso `omics` NO es hermano de `backend`, sino hermano de `app`.
#
# El mismo layout sirve para el smoke: frontend/electron/main.cjs calcula
#   projectRoot = resolve(__dirname, '..', '..') → /opt/pythomics/app
#   backendDir  = projectRoot + '/backend'    → /opt/pythomics/app/backend ✓
#
#
# ── VERSIONES (todas verificadas contra los repos upstream) ────────────────
#
#   Python      3.13        (mínimo que pide pythomics: requires-python >=3.13)
#   R           4.6.0       .deb de Posit (cdn.posit.co/r/debian-12/pkgs/).
#                           El .deb es autocontenido: trae R.h, Rinternals.h,
#                           libR.so y Rscript en /opt/R/4.6.0. NO hace falta
#                           el paquete -dev (no existe).
#   rpy2        3.6.9       rpy2-rinterface 3.6.7 exige R >= 4.5 (R_MIN_VERSION).
#   Bioconduct. 3.24        release actual (↔ R 4.6). mixOmics 6.38.0.
#
#   Este es el MISMO par de R/Bioconductor que usa hoy el CI (R de CRAN), así
#   que migrar el CI a esta imagen no cambia los resultados numéricos.
#
ARG PYTHON_VERSION=3.13
ARG DEBIAN_SUITE=bookworm
ARG R_VERSION=4.6.0
ARG BIOC_VERSION=3.24
ARG RPY2_VERSION=3.6.9


# ═══════════════════════════════════════════════════════════════════════════
# base — Python + la app + la librería sin R
# ═══════════════════════════════════════════════════════════════════════════
FROM python:${PYTHON_VERSION}-slim-${DEBIAN_SUITE} AS base

ARG PYTHOMICS_EXTRAS=viz
ARG PYTHOMICS_DEV_DEPS=1
# El stack RAG (sentence-transformers → torch 805 MB + transformers) solo lo
# necesitan los endpoints de RAG, que hoy responden 501. Con esto en 0 la
# imagen se saves ~950 MB. Cuando el RAG se implemente, el default pasa a 1.
ARG PYTHOMICS_RAG=0

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_ROOT_USER_ACTION=ignore

# build-essential: rpy2 se compila. Las libs de imagen: matplotlib/pycirclize.
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        build-essential \
        git \
        fonts-dejavu-core \
        fonts-liberation \
        libfreetype6 \
        libgl1 \
        libglib2.0-0 \
        libjpeg62-turbo \
        libpng16-16 \
    && rm -rf /var/lib/apt/lists/*

# El usuario sin privilegios se crea ANTES de los COPY, porque los COPY usan
# --chown=pythomics:pythomics. (RNF-S-2)
#
# uid 1000 para que el código montado desde el host (normalmente uid 1000) sea
# escribible: pytest escribe __pycache__ y .pytest_cache en el árbol de fuentes.
#
# El chown va en los COPY (--chown), NO como `chown -R` después: un chown
# recursivo copia la capa entera y duplicaba 1.1 GB en la imagen.
RUN (id -u pythomics >/dev/null 2>&1 \
     || useradd --create-home --uid 1000 --shell /bin/bash pythomics) \
 && mkdir -p /data \
 && chown pythomics:pythomics /data

WORKDIR /opt/pythomics

# La librería (contexto nombrado) y el backend de la app.
#
# OJO 1: las rutas de COPY son relativas al CONTEXTO (la raíz de mixOmics-app),
#        no al layout de la imagen.
#
# OJO 2: el contexto nombrado `omics` se copia SELECTIVO, no entero. Un
#        `COPY --from=omics /` se traía también su `_venv` (915 MB) y sus
#        `results/` (99 MB): el `.dockerignore` de un contexto nombrado NO es
#        un mecanismo fiable (verificado: `omics.dockerignore` en la raíz del
#        contexto principal se ignoró). La app solo necesita el paquete, sus
#        tests y los metadatos de build.
COPY --from=omics --chown=pythomics:pythomics pythomics/ /opt/pythomics/omics/pythomics/
COPY --from=omics --chown=pythomics:pythomics tests/ /opt/pythomics/omics/tests/
COPY --from=omics --chown=pythomics:pythomics pyproject.toml README.md /opt/pythomics/omics/
COPY --chown=pythomics:pythomics backend/ /opt/pythomics/app/backend/
# Los datasets de ejemplo (2.5 MB) también hacen falta acá: la suite del
# backend los usa. test_contract_seam.py los busca en
# `Path(__file__).resolve().parents[2] / "frontend" / "public" / "datasets"`,
# y parents[2] desde /opt/pythomics/app/backend/tests es /opt/pythomics/app —
# la raíz de la app. El layout de arriba ya cumple esa cuenta.
COPY --chown=pythomics:pythomics frontend/public/datasets/ /opt/pythomics/app/frontend/public/datasets/

# Las dependencias de la app SIN la línea de la librería: la librería se
# instala aparte, con los extras que pida el build (viz en base, r+viz en full).
#
# --extra-index-url apunta al índice de torch CPU-only: PyPI trae la build con
# CUDA (~2.5 GB de libs nvidia) y los wheels `+cpu` de ese índice tienen mayor
# versión local, así que pip elige el de CPU. Sin esto, la imagen pesa ~3 GB más.
RUN grep -vF -- '-e ../../omics' /opt/pythomics/app/backend/requirements.txt > /tmp/req-app.txt \
 && if [ "$PYTHOMICS_RAG" != "1" ]; then \
        grep -vE '^(sentence-transformers|llama-index-embeddings-huggingface|llama-index-llms-openai)' \
            /tmp/req-app.txt > /tmp/req-app-sin-rag.txt \
        && mv /tmp/req-app-sin-rag.txt /tmp/req-app.txt; \
    fi \
 && pip install --extra-index-url https://download.pytorch.org/whl/cpu -r /tmp/req-app.txt \
 && rm -f /tmp/req-app.txt

# La librería, editable: el código de omics/ se monta en runtime y se ve sin
# reinstall. La ruta es ABSOLUTA a propósito (ver LAYOUT).
RUN pip install -e "/opt/pythomics/omics[${PYTHOMICS_EXTRAS}]"

# Dependencias de desarrollo (pytest, pytest-cov, httpx2). Viven aparte en
# requirements-dev.txt; ese archivo hace `-r requirements.txt`, que volvería a
# instalar la librería con el extra [r] — imposible sin R en este target.
RUN if [ "$PYTHOMICS_DEV_DEPS" = "1" ]; then \
        grep -vF -- '-r requirements.txt' \
            /opt/pythomics/app/backend/requirements-dev.txt > /tmp/req-dev.txt \
        && pip install -r /tmp/req-dev.txt \
        && rm -f /tmp/req-dev.txt; \
    fi

USER pythomics

ENV PYTHOMICS_DATA_DIR=/data

WORKDIR /opt/pythomics/app/backend

VOLUME ["/data"]
EXPOSE 8501

# El healthcheck necesita el token: api.py aplica require_token a TODAS las
# rutas, /v1/health incluida. Sin PYTHOMICS_API_TOKEN no hay API utilizable,
# y que el contenedor quede "unhealthy" es la señal correcta.
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
    CMD curl -fsS -H "X-Pythomics-Token: ${PYTHOMICS_API_TOKEN}" \
        http://127.0.0.1:8501/v1/health || exit 1

CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8501"]


# ═══════════════════════════════════════════════════════════════════════════
# full — base + R + mixOmics + rpy2
# ═══════════════════════════════════════════════════════════════════════════
FROM base AS full

USER root

# El layout de la R de Posit NO es el de /usr/lib/R:
#
#   /opt/R/<ver>/bin/          → R, Rscript (en el PATH)
#   /opt/R/<ver>/lib/R/        → R_HOME  (bin, include, lib, library, etc)
#   /opt/R/<ver>/lib/R/lib/libR.so
#   /opt/R/<ver>/lib/R/library/ → site-library (ahí queda mixOmics)
#
# rpy2 lee la variable R_HOME del entorno (no pasa por el launcher), así que
# tiene que apuntar a /lib/R: con /opt/R/<ver> busca libR.so donde no está.
# El launcher de R, en cambio, ignora la variable y usa la suya — que coincide.
#
# No se define R_SHARE_DIR: este layout no tiene share/R (base va en
# library/base) y R lo calcula solo desde R_HOME.
#
# Este bloque va DESPUÉS de instalar Bioconductor a propósito: el ENV invalida
# las capas que lo siguen, y la instalación de Bioconductor tarda ~10 min. Con
# el ENV acá, tocar una variable de R no la vuelve a invalidar.
ARG R_VERSION
ARG BIOC_VERSION
ARG RPY2_VERSION
ARG R_DEB_URL=https://cdn.posit.co/r/debian-12/pkgs

ENV PATH=/opt/R/${R_VERSION}/bin:$PATH

# Los headers de sistema que necesitan los paquetes de R al compilarse desde
# el código fuente. La lista es la de las imágenes oficiales de R (rocker/
# r-base): sin libuv1-dev, el paquete `fs` falla con "fatal error: uv.h".
#
# gfortran y las -dev de R: mgcv, Matrix, nlme y compañía se compilan.
RUN apt-get update && apt-get install -y --no-install-recommends \
        gfortran \
        libbz2-dev \
        libcairo2-dev \
        libcurl4-openssl-dev \
        libdeflate-dev \
        libfontconfig1-dev \
        libfreetype6-dev \
        libfribidi-dev \
        libgdbm-dev \
        libgit2-dev \
        libglib2.0-dev \
        libgmp-dev \
        libharfbuzz-dev \
        libicu-dev \
        libjpeg-dev \
        liblzma-dev \
        libmpfr-dev \
        libopenblas-dev \
        libpango1.0-dev \
        libpaper-utils \
        libpcre2-dev \
        libpng-dev \
        libreadline-dev \
        librsvg2-dev \
        libsecret-1-dev \
        libsodium-dev \
        libssl-dev \
        libtiff-dev \
        libtool \
        libudunits2-dev \
        libuv1-dev \
        libx11-dev \
        libxml2-dev \
        libxt-dev \
        zlib1g-dev \
    && curl -fsSL -o /tmp/r.deb "${R_DEB_URL}/r-${R_VERSION}_1_amd64.deb" \
    && apt-get install -y --no-install-recommends /tmp/r.deb \
    && rm -f /tmp/r.deb \
    && rm -rf /var/lib/apt/lists/* \
    && R --version | head -1

# mixOmics desde Bioconductor, con el release FIJADO: sin `version=` el build
# deriva con cada BiocManager.
RUN Rscript -e "options(repos = c(CRAN = 'https://cloud.r-project.org')); \
      if (!requireNamespace('BiocManager', quietly = TRUE)) install.packages('BiocManager'); \
      BiocManager::install('mixOmics', version = '${BIOC_VERSION}', ask = FALSE, update = FALSE, \
                           Ncpus = max(1L, parallel::detectCores() - 1L)); \
      library(mixOmics); \
      cat('mixOmics', as.character(packageVersion('mixOmics')), '\n')"

# rpy2 se compila contra la R de arriba: va DESPUÉS de instalarla.
# Se fija la versión para que el build sea reproducible.
ENV R_HOME=/opt/R/${R_VERSION}/lib/R \
    R_INCLUDE_DIR=/opt/R/${R_VERSION}/lib/R/include \
    LD_LIBRARY_PATH=/opt/R/${R_VERSION}/lib/R/lib

# Con RAG=1 se suman los extras [annot] (biothings_client, para el anotador
# de genes) y [llm] (openai). Sin RAG no entran: son de la parte opcional.
# El ARG se redeclara: los de la etapa base no se heredan solos.
ARG PYTHOMICS_RAG=0
RUN pip install "rpy2==${RPY2_VERSION}" \
 && if [ "$PYTHOMICS_RAG" = "1" ]; then \
        pip install -e "/opt/pythomics/omics[r,viz,annot,llm]"; \
    else \
        pip install -e "/opt/pythomics/omics[r,viz]"; \
    fi \
 && python -c "import rpy2.robjects as ro; print('R via rpy2:', ro.r('R.version.string')[0])"

USER pythomics


# ═══════════════════════════════════════════════════════════════════════════
# build — full + PyInstaller: produce el bundle del backend
# ═══════════════════════════════════════════════════════════════════════════
FROM full AS build

USER root

ARG PYTHON_VERSION

# Para el bundle, la librería va como instalación NORMAL (no editable):
# PyInstaller no resuelve bien los installs editables (no encuentra el paquete
# y el bundle queda sin `pythomics`).
RUN pip uninstall -y pythomics \
 && pip install "/opt/pythomics/omics[r,viz]" \
 && pip install "pyinstaller>=6"

WORKDIR /opt/pythomics/app/backend

# DOS binarios, no uno:
#
#   pythomics-backend → la API (main.py). No importa pythomics: la API no
#                        calcula (por diseño, RNF). Sirve la API y spawnea el
#                        worker.
#   pythomics-worker  → el subproceso que sí calcula (jobs.py lo spawnea como
#                        `sys.executable -m app.worker`).
#
# --collect-all es OBLIGATORIO: app/worker.py importa pythomics DE FORMA LAZIA
# (dentro de funciones, líneas 399/647/1078…), así que el análisis estático de
# PyInstaller no las ve y el bundle salía sin la librería ni sin rpy2.
#
# Lo que NO se puede empaquetar: R. rpy2 hace dlopen de libR.so desde R_HOME,
# así que R tiene que existir en el sistema destino (riesgo R9 del plan).
RUN pyinstaller --noconfirm --clean \
      --name pythomics-backend \
      --collect-all pythomics --collect-all rpy2 \
      --distpath /opt/pythomics/dist \
      --workpath /tmp/pyi-work-backend \
      --specpath /tmp/pyi-spec \
      main.py \
 && pyinstaller --noconfirm --clean \
      --name pythomics-worker \
      --collect-all pythomics --collect-all rpy2 \
      --distpath /opt/pythomics/dist \
      --workpath /tmp/pyi-work-worker \
      --specpath /tmp/pyi-spec \
      app/worker.py

USER pythomics

CMD ["/opt/pythomics/dist/pythomics-backend/pythomics-backend"]
