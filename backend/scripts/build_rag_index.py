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

"""Construye el índice RAG local desde la línea de comandos.

Uso (desde `backend/` con el venv activo):

    python -m scripts.build_rag_index
    python -m scripts.build_rag_index --no-jobs
"""

from __future__ import annotations

import argparse

from app.rag.index_store import build_or_load_index


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Construir índice RAG (LlamaIndex local)"
    )
    parser.add_argument(
        "--no-jobs",
        action="store_true",
        help="No incluir resúmenes de resultados de jobs completados",
    )
    args = parser.parse_args()

    _, stats = build_or_load_index(rebuild=True, include_jobs=not args.no_jobs)
    print("Índice construido:")
    for key, value in stats.items():
        print(f"  {key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
