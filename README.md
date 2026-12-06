# Pythomics

Pythomics es un port a Python de la librería `mixOmics` (R/Bioconductor) para integración multi-ómica, junto con una aplicación de escritorio (Electron) que permite a biólogos e investigadores, sin necesariamente experiencia en programación, **ejecutar un pipeline completo de integración y análisis multi-ómico**, todo en el equipo del usuario. Es decir, las matrices crudas nunca salen del entorno local. El cálculo estadístico se ejecuta 100% en local, con tolerancia numérica 1e-6 frente a R. La app trae 3 datasets de ejemplo (**nutrimouse, srbct, breast.TCGA**) para probarla sin necesidad de datos propios.

En versiones futuras, y solo con consentimiento explícito, se podrán consultar APIs biológicas públicas (UniProt, MyGene...) y servicios de LLM para funcionalidades adicionales que ayuden a apoyar el proceso de análisis, pero siempre enviando únicamente identificadores genéricos y métricas agregadas.

![Vista previa de la app](preview.png)

## Requisitos

| Requisito |
|---|
| **Docker** con Compose v2: imagen trae Python 3.13, R 4.6.0, mixOmics 6.38.0 y rpy2. |
| **Node ≥ 20.10** y npm ≥ 10: solo para frontend, app corre en el host         |
| Los dos repos (app y librería) juntos (ver abajo) |


## Setup

### Opción 1: descargando zip demo

[![Descargar el paquete de demostración (240 MB)](pythomics-demo.svg)](https://github.com/Python-Omics/mixOmics-app/releases/download/demo/pythomics-demo-full.zip)

Descomprimir el zip y:

```bash
cd mixOmics-app
npm run dev
```

El paquete trae los dos repositorios, las dependencias ya instaladas y los
binarios de **Linux, Windows y macOS**: el setup elige los de la plataforma
donde se abre, así que no hace falta red ni `npm install`. Los únicos
requisitos son **Docker** (con Docker Desktop corriendo) y **Node ≥ 20.10**. La
primera vez se compila la imagen del backend: **~13 min**.

### Opción 2: clonando repositorios manualmente

La librería `pythomics` es un repositorio aparte, **un nivel arriba**:

```bash
# En el directorio donde se quieran clonar los repositorios:
git clone https://github.com/Python-Omics/mixOmics-app.git
git clone https://github.com/Python-Omics/omics.git
```

Quedan así, uno al lado del otro:

```
mixomics-python/
├── omics/          ← el repositorio de la librería pythomics
└── mixOmics-app/   ← este repo
```

Esto únicamente se mantiene así mientras no se publique la librería en PyPI.

### Ejecución

Desde el mismo directorio donde están ambos repositorios:

```bash
cd mixOmics-app
npm run dev
```

El comando hace, en orden:

1. **`npm run setup`**: prepara entorno y dependencias.
2. **`npm run up`**: levanta el backend y se asegura de que el contenedor corra
   el código actual. La primera vez compila la imagen: ~13 min.
3. **La app de escritorio**: launcher lee entorno y abre la ventana.

## Qué hace la app hoy

El pipeline son tres pasos: **Cargar → Configurar → Resultados**.

### 1. Cargar

Se aceptan archivos `.csv` y `.tsv`. La convención de columnas es la
de Python: **una fila por muestra, una columna por variable, y la primera
columna es el ID de muestra**.

### 2. Configurar

Tres secciones:

- **Dataset**: la receta que se crea en el backend (qué bloques entran y con
  qué rol). El backend guarda la **receta**, nunca las matrices.
- **Alineación**: intersección de los IDs de muestra de los bloques, en el
  orden canónico del primer bloque, con el reporte de las descartadas por
  bloque. El usuario la confirma; sin esa confirmación el modelo no se puede
  encolar.
- **Modelo**: PCA o DIABLO (por ahora), cantidad de componentes y variable de clase.
- **Paleta de las figuras**: un color por bloque ómico, uno por clase de la
  variable de clase, los dos colores de las correlaciones (positiva y negativa) y
  el mapa de temperatura del heatmap.

### 3. Resultados

La pantalla de resultados muestra lo que devuelve el job: la etapa actual
(progreso **por etapa**), la varianza explicada, los loadings,
los scores, los biomarcadores, las correlaciones entre bloques, las figuras y
la trazabilidad del análisis (versión de la librería, de R y de mixOmics,
semilla, parámetros efectivos y huella SHA-256 de los archivos).


## Suite de pruebas

Desde la raíz del repo:

| Comando | Qué corre |
|---|---|
| `npm test` | Las tres suites de la app, en secuencia |
| `npm run test:backend` | La del backend |
| `npm run test:e2e` | Los E2E de Playwright sobre la UI  |
| `npm run test:smoke` | La app Electron  |
| `npm run test:library` | La de la librería `pythomics` (el otro repositorio) |


## Licencia

**GPL-3.0-or-later**. [`LICENSE`](LICENSE).

> Pendiente: agregar las cabeceras GPL en los archivos fuente.
