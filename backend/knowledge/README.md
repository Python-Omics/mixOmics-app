# Base de conocimiento (RAG local)

Coloca aquí documentos que el asistente usará para interpretar resultados de
`mixOmics` y para redactar reportes. La ingesta soporta `.md`, `.txt` y `.pdf`.

## Contenido recomendado

- Guías de interpretación: PCA (scores/loadings, varianza explicada), PLS/PLS-DA,
  DIABLO (integración multi-bloque), biomarcadores y correlaciones entre bloques.
- Glosario de términos y buenas prácticas de reporte científico.
- Notas del proyecto sobre cómo leer las figuras y tablas que genera la app.

## Cómo se indexa

El índice se construye con `POST /v1/rag/index` o con:

```bash
cd backend
.venv/Scripts/python -m scripts.build_rag_index
```

Se persiste en `DATA_DIR/rag_index/`. Los resultados de jobs completados se
pueden incluir como documentos resumidos (sin matrices crudas) con
`include_jobs=true`.

## Privacidad

El RAG es local: embeddings y LLM se ejecutan en la máquina del usuario. No
subas documentos con datos identificables si no quieres que queden en el índice
local.
