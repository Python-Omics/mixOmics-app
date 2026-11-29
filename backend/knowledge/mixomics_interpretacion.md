# Guía de interpretación (mixOmics) — semilla para RAG

## PCA (Análisis de Componentes Principales)

- **Objetivo**: reducción de dimensionalidad no supervisada; resume la variación
  principal de un bloque de variables.
- **Scores (muestras)**: coordenadas de cada muestra en los componentes. Muestras
  cercanas tienen perfiles similares en las variables consideradas. Separa-
  ciones o agrupaciones sugieren estructura en los datos.
- **Loadings (variables)**: peso de cada variable en un componente. Los valores
  absolutos altos indican mayor influencia en ese componente; el signo marca la
  dirección de la asociación.
- **Varianza explicada**: proporción de variabilidad capturada por cada
  componente. Revisar la varianza acumulada ayuda a decidir cuántos componentes
  son informativos.

## DIABLO (integración multi-ómica supervisada)

- **Objetivo**: integrar varios bloques ómicos para discriminar clases y
  seleccionar variables relevantes.
- **Bloques**: cada bloque aporta un tipo de variables; DIABLO busca componentes
  que maximizan la covarianza entre bloques y la relación con la variable de
  clase.
- **Biomarcadores / variables seleccionadas**: variables con loadings
  relevantes (y estabilidad bootstrap, si está disponible) por bloque y
  componente. Su interpretación debe hacerse en el contexto biológico de cada
  ómica.
- **Correlaciones entre bloques**: relación entre los componentes (variates) de
  distintos bloques. Correlaciones altas sugieren concordancia de señal entre
  ómicas en esos ejes latentes.
- **Diseño (`design`) y `keepX`**: controlan la fuerza de conexión entre bloques
  y la sparsidad. Afectan directamente la interpretabilidad.

## Buenas prácticas de interpretación

- Distinguir asociación de causalidad; contrastar hallazgos con conocimiento
  biológico y, si es posible, con datos independientes.
- Considerar tamaño muestral, balance de clases y preprocesamiento
  (centrado/escalado) registrado en la provenance.
- Reportar siempre: modelo, componentes, varianza explicada, parámetros
  efectivos, semilla y versiones de pythomics/R/mixOmics.
- La interpretación es orientativa y no constituye diagnóstico clínico.
