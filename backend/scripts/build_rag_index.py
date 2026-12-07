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
