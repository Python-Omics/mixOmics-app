# Py-Omics Studio

Py-Omics Studio is a Python port of the `mixOmics` library (R/Bioconductor) for multi-omics
integration, together with a desktop application (Electron) that lets biologists and researchers,
without necessarily having programming experience, **run a complete multi-omics integration and
analysis pipeline**, entirely on their own machine. In other words, the raw matrices never leave
the local environment. The statistical computation runs 100% locally, with a numerical tolerance of
1e-6 against R. The app ships with 3 example datasets (**nutrimouse, srbct, breast.TCGA**) so it can
be tried without bringing your own data.

In future versions, and only with explicit consent, public biological APIs (UniProt, MyGene...) and
LLM services may be queried for additional features that help support the analysis process, always
sending only generic identifiers and aggregated metrics.

![App preview](preview.png)

## Requirements

| Requirement |
|---|
| **Docker** with Compose v2: the image ships Python 3.13, R 4.6.0, mixOmics 6.38.0 and rpy2. |
| **Node ≥ 20.10** and npm ≥ 10: only for the frontend; the app itself runs on the host         |
| The two repositories (app and library) side by side (see below) |


## Setup

### Cloning the repositories

The `pythomics` library is a separate repository, **one level up**:

```bash
# In the directory where you want the repositories cloned:
git clone https://github.com/Python-Omics/mixOmics-app.git
git clone https://github.com/Python-Omics/omics.git
```

They end up side by side:

```
mixomics-python/
├── omics/          ← the pythomics library repository
└── mixOmics-app/   ← this repo
```

This layout is only kept this way until the library is published on PyPI.

### Running

From the directory that holds both repositories:

```bash
cd mixOmics-app
npm run dev
```

The command does, in order:

1. **`npm run setup`**: prepares the environment and the dependencies.
2. **`npm run up`**: starts the backend and makes sure the container runs the
   current code. The first time it builds the image: ~13 min.
3. **The desktop app**: the launcher reads the environment and opens the window.

## What the app does today

The pipeline is three steps: **Load → Configure → Results**.

### 1. Load

`.csv` and `.tsv` files are accepted. The column convention is the Python
one: **one row per sample, one column per variable, and the first column is
the sample ID**.

### 2. Configure

Four sections:

- **Dataset**: the recipe created in the backend (which blocks take part and
  with what role). The backend stores the **recipe**, never the matrices.
- **Alignment**: the intersection of the sample IDs of the blocks, in the
  canonical order of the first block, with a report of the ones dropped per
  block. The user confirms it; without that confirmation the model cannot be
  queued.
- **Model**: PCA, DIABLO, sPLS-DA, sPCA, iPCA, siPCA or RCC, how many
  components, and the class variable.
- **Figure palette**: one color per omics block, one per class of the class
  variable, the two correlation colors (positive and negative) and the
  heatmap's temperature map.

### 3. Results

The results screen shows what the job returns: the current stage
(progress **per stage**), the explained variance, the loadings,
the scores, the biomarkers, the correlations between blocks, the figures and
the traceability of the analysis (library version, R version and mixOmics
version, seed, effective parameters and the SHA-256 fingerprint of the files).


## Test suite

From the root of the repo:

| Command | What it runs |
|---|---|
| `npm test` | The app's test suites, in sequence |
| `npm run test:backend` | The backend one |
| `npm run test:electron` | The Electron process unit tests |
| `npm run test:e2e` | The Playwright E2E over the UI  |
| `npm run test:smoke` | The Electron app  |
| `npm run test:library` | The `pythomics` library one (the other repository) |


## License

**AGPL-3.0-only**. [`LICENSE`](LICENSE).

> The source files carry the license header.
