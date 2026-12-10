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

import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  useSyncExternalStore,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react';
import { createPortal } from 'react-dom';
import { api, buildErrorMessage, buildErrorValues, resolveErrorMessageKey } from '../lib/api';
import type {
  Figure,
  FigureKind,
  FigureWarning,
  Job,
  JobWarning,
  ModelResult,
  ProgressStage,
} from '../lib/types';
import { useLang, useTranslate, type Translate } from '../i18n';
import type { MessageKey } from '../i18n/messages';
import {
  resolveWarningMessageKey,
  MOTIVOS_NARRATIVA,
  SUPPORTED_JOB_WARNING_KEYS,
} from '../lib/warnings';
import { BiomarkersTable } from './BiomarkersTable';
import { KnowledgeChat } from './KnowledgeChat';
import { CheckIcon, CloseIcon, WarningIcon } from './icons';

type Props = {
  result: ModelResult;
  jobId: string;
};

/**
 * Etiqueta de cada tipo de figura (S27).
 *
 * El backend manda el `kind` como texto; el renderer lo traduce para que la
 * figura se pueda identificar sin saber la nomenclatura interna.
 */
const FIGURE_KIND_KEYS: Record<FigureKind, MessageKey> = {
  pca: 'results.figureKind.pca',
  biomarkers: 'results.figureKind.biomarkers',
  circos: 'results.figureKind.circos',
  heatmap: 'results.figureKind.heatmap',
  network: 'results.figureKind.network',
  variables: 'results.figureKind.variables',
  correlations: 'results.figureKind.correlations',
  arrow: 'results.figureKind.arrow',
};

/**
 * Claves de aviso del RESULTADO que la UI conoce.
 *
 * Es una whitelist SEPARADA de la de ingesta (`SUPPORTED_INGEST_WARNING_KEYS`,
 * en `FileDetails`): son dos familias de avisos. Si compartieran claves, la
 * tarjeta de avisos de la carga traduciría avisos del análisis (y el
 * análisis aceptaría avisos de la carga).
 *
 * Las dos claves son las que deriva el backend de sus códigos (`W_FIGURE_
 * RENDER_FAILED` y `W_FIGURE_NO_SPACE`).
 */
const SUPPORTED_RESULT_WARNING_KEYS: ReadonlySet<string> = new Set([
  'result.warnings.figureRenderFailed',
  'result.warnings.figureNoSpace',
]);

/**
 * Aviso que el banner de la pantalla de Resultados sabe mostrar.
 *
 * Son dos familias con la misma forma: la del RESULTADO (`result.warnings.*`,
 * las figuras que no se pudieron generar) y la del JOB (`job.warnings.*`, los
 * hechos que el reporte encontró). El banner las junta en una sola lista.
 */
type AvisoDelBanner = FigureWarning | JobWarning;

/**
 * Resuelve la clave de un aviso contra la whitelist de SU familia.
 *
 * Las familias no se mezclan: un aviso del job (`job.warnings.*`) no se
 * resuelve contra la whitelist del resultado, ni al revés. Una clave
 * desconocida (un backend más nuevo) cae en el texto genérico.
 */
function resolverClaveDeAviso(messageKey: string): MessageKey | null {
  const familia = messageKey.startsWith('job.warnings.')
    ? SUPPORTED_JOB_WARNING_KEYS
    : SUPPORTED_RESULT_WARNING_KEYS;
  return resolveWarningMessageKey(messageKey, familia);
}

/**
 * Etiqueta legible de una figura a partir de su nombre interno.
 *
 * El backend manda el nombre interno (`"heatmap"`); el usuario tiene que ver
 * la etiqueta que ya usa la grilla de figuras ("Heatmap clusterizado
 * (CIM)"). Un nombre que no está en el mapa se muestra tal cual: mejor un
 * nombre técnico que una vista rota.
 */
function etiquetaDeFigura(t: Translate, nombre: string): string {
  const clave = FIGURE_KIND_KEYS[nombre as FigureKind];
  return clave ? t(clave) : nombre;
}

/**
 * Avisos del análisis: las figuras que no se pudieron generar.
 *
 * El backend los manda en `result.warnings`. Cada aviso trae el código, la
 * clave de i18n y el nombre interno de la figura que faltó.
 *
 * Se AGRUPAN por código: una línea por código, con las figuras del mismo
 * código unidas por coma. Los dos códigos tienen mensajes DISTINTOS a
 * propósito: la acción del usuario es distinta (esperar y reintentar vs.
 * liberar espacio en disco).
 *
 * El tono es de ADVERTENCIA, no de error: el análisis es válido y completo
 * salvo por esa figura (S4.2).
 */
function FigureWarningsBanner({ avisos }: { avisos: AvisoDelBanner[] }) {
  const t = useTranslate();

  // Un grupo por código, en el orden en que llegaron los avisos.
  const grupos = new Map<
    string,
    { messageKey: string; cantidad: number; figuras: string[]; motivo: string | null }
  >();

  for (const aviso of avisos) {
    const nombre = aviso.detail?.figure;
    const etiqueta = nombre ? etiquetaDeFigura(t, nombre) : null;
    const motivo = aviso.detail?.motivo ?? null;
    const grupo = grupos.get(aviso.code);
    if (grupo) {
      grupo.cantidad += 1;
      if (etiqueta && !grupo.figuras.includes(etiqueta)) {
        grupo.figuras.push(etiqueta);
      }
      continue;
    }
    grupos.set(aviso.code, {
      messageKey: aviso.message_key,
      cantidad: 1,
      figuras: etiqueta ? [etiqueta] : [],
      motivo,
    });
  }

  const lineas = [...grupos.entries()].map(([codigo, grupo]) => {
    const clave = resolverClaveDeAviso(grupo.messageKey);
    const figuras = grupo.figuras.join(', ');

    // La narrativa del LLM no nombra figuras: su motivo va en el mensaje.
    if (clave && grupo.motivo) {
      const claveMotivo = MOTIVOS_NARRATIVA[grupo.motivo];
      return {
        codigo,
        texto: t(clave, {
          count: grupo.cantidad,
          motivo: claveMotivo ? t(claveMotivo as MessageKey) : grupo.motivo,
        }),
      };
    }

    // Clave desconocida (o sin figura nombrada): texto genérico, nunca la
    // clave cruda (S4.4).
    if (!clave || !figuras) {
      return {
        codigo,
        texto: figuras
          ? t('results.warningGeneric', { figures: figuras })
          : t('results.warningGenericNoFigure', { count: grupo.cantidad }),
      };
    }

    const texto = t(clave, {
      count: grupo.cantidad,
      figures: figuras,
    });
    return {
      codigo,
      texto:
        texto === clave
          ? t('results.warningGeneric', { figures: figuras })
          : texto,
    };
  });

  if (lineas.length === 0) return null;

  return (
    <div
      role="status"
      className="rounded border border-sem-warning-border bg-sem-warning-bg p-3 text-sem-warning"
    >
      <p className="text-sm font-medium">
        {/* Icono + texto: la severidad no depende solo del color (WCAG 1.4.1). */}
        <span className="inline-flex items-start gap-1.5">
          <WarningIcon className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{t('results.warningsTitle')}</span>
        </span>
      </p>
      <ul className="list-disc pl-5 mt-1 space-y-1">
        {lineas.map((linea) => (
          <li key={linea.codigo} className="text-sm">
            {linea.texto}
          </li>
        ))}
      </ul>
    </div>
  );
}

/**
 * Proporción (ancho/alto) a partir de la cual una figura ocupa la fila
 * completa de la grilla.
 *
 * El backend manda el ancho y el alto de cada PNG en el modelo `Figure`:
 * decidir con esos números evita medir la imagen en el DOM (y esperar a
 * que cargue para saber cuánto ocupa).
 *
 * Una figura apaisada (el loading plot multi-panel, el heatmap de loadings
 * y la red de relevancia) se lee mal en media columna; una cuadrada (el
 * círculo de correlaciones) sí.
 */
const PROPORCION_ANCHA = 1.25;

/**
 * Ícono de descarga.
 *
 * Vive acá (y no en `icons.tsx`) porque es el único de la exportación:
 * los íconos compartidos están en `components/icons.tsx`.
 */
function DownloadIcon(props: { className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={props.className}
    >
      <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
      <polyline points="7 10 12 15 17 10" />
      <line x1="12" y1="15" x2="12" y2="3" />
    </svg>
  );
}

/**
 * Estado de una exportación: lo que se le dice al usuario.
 *
 * `tono: 'ok'` es un aviso discreto; `tono: 'error'` es un banner con las
 * variables semánticas (`--sem-error`). Cancelar NO tiene estado: no es
 * un error y no muestra nada (S3.4).
 */
export type EstadoExportacion = {
  tono: 'ok' | 'error';
  texto: string;
  /**
   * Si trae datos, el aviso ofrece "mostrar en carpeta".
   *
   * Es una acción del usuario, no una reacción automática: abrir el explorador
   * después de cada escritura roba el foco en mitad de la lectura de resultados
   * (S3.6). El renderer solo conoce el job y la figura; la ruta la tiene el
   * main (S3.2).
   */
  revelar?: { jobId: string; name: string; label?: string };
};

/**
 * Aviso del resultado de una exportación.
 *
 * El error usa las variables semánticas (`--sem-error`) y SIEMPRE lleva
 * ícono: la severidad no depende solo del color (WCAG 1.4.1).
 */
export function ExportStatusMessage({
  estado,
}: {
  estado: EstadoExportacion | null;
}) {
  const t = useTranslate();
  const [revelando, setRevelando] = useState(false);

  if (!estado) return null;
  const esError = estado.tono === 'error';

  const revelar = async () => {
    if (!estado.revelar) return;
    setRevelando(true);
    try {
      const res = await window.pyxAPI.file.reveal(
        estado.revelar.jobId,
        estado.revelar.name,
      );
      if (!res.ok && res.error) {
        // El fallo al revelar no desmerece la exportación: el archivo ya está
        // escrito. Se avisa en el mismo carril del mensaje.
        setRevelando(false);
        return;
      }
    } finally {
      setRevelando(false);
    }
  };

  return (
    <span className="flex flex-wrap items-center gap-2">
      <p
        role={esError ? 'alert' : 'status'}
        className={
          esError
            ? 'text-sm text-sem-error bg-sem-error-bg border border-sem-error-border rounded px-3 py-2'
            : 'text-xs text-slate-600'
        }
      >
        <span className="inline-flex items-start gap-1.5">
          {esError ? (
            <CloseIcon className="mt-0.5 h-4 w-4 shrink-0" />
          ) : (
            <CheckIcon className="mt-0.5 h-4 w-4 shrink-0" />
          )}
          <span className="break-words">{estado.texto}</span>
        </span>
      </p>
      {!esError && estado.revelar && (
        <button
          type="button"
          onClick={() => void revelar()}
          disabled={revelando}
          aria-label={
            estado.revelar.name === '*'
              ? t('results.revealFolderLabel')
              : t('results.revealFigureLabel', {
                  // La etiqueta traducida de la figura, no el nombre interno
                  // del archivo: "Mostrar scores_demo en el explorador" no le
                  // dice nada a quien escucha la pantalla.
                  kind: estado.revelar.label ?? estado.revelar.name,
                })
          }
          className="btn-secondary px-2 py-1 text-xs"
        >
          {t('results.revealInFolder')}
        </button>
      )}
    </span>
  );
}

/**
 * Menú de formatos de exportación de una figura.
 *
 * PNG es el único formato que el backend genera hoy. PDF y SVG aparecen
 * deshabilitados y con la aclaración "(de la figura, próximamente)"
 * (S4.3): `/v1/reporte/` devuelve 501, así que un "PDF" a secas se
 * confunde con el reporte diferido.
 *
 * El control va FUERA de la imagen (en el pie de foto): la esquina
 * inferior derecha de varias figuras tiene leyenda, y el `<img>` ya está
 * dentro del botón que abre la vista ampliada (S1.1, S1.3).
 */
function FigureExportMenu({
  etiqueta,
  onExportar,
  exportando,
}: {
  etiqueta: string;
  onExportar: () => void;
  exportando: boolean;
}) {
  const [abierto, setAbierto] = useState(false);
  const contenedorRef = useRef<HTMLDivElement>(null);
  const disparadorRef = useRef<HTMLButtonElement>(null);
  const itemsRef = useRef<(HTMLButtonElement | null)[]>([]);
  const menuId = useId();
  const t = useTranslate();

  // El menú se cierra solo: click afuera o Escape.
  useEffect(() => {
    if (!abierto) return;
    const alClic = (evento: MouseEvent) => {
      const nodo = contenedorRef.current;
      if (nodo && !nodo.contains(evento.target as Node)) {
        setAbierto(false);
      }
    };
    const alEscape = (evento: KeyboardEvent) => {
      if (evento.key === 'Escape') setAbierto(false);
    };
    document.addEventListener('mousedown', alClic);
    document.addEventListener('keydown', alEscape);
    return () => {
      document.removeEventListener('mousedown', alClic);
      document.removeEventListener('keydown', alEscape);
    };
  }, [abierto]);

  // Al abrir, el foco entra al menú (patrón de menú de la ARIA): el
  // teclado no se queda en el disparador.
  useEffect(() => {
    if (abierto) itemsRef.current[0]?.focus();
  }, [abierto]);

  /**
   * Teclado del menú: flechas, Inicio, Fin y Escape (patrón de menú de
   * la ARIA). Los ítems deshabilitados se saltan.
   */
  const alTeclear = (evento: ReactKeyboardEvent<HTMLDivElement>) => {
    const items = itemsRef.current.filter(
      (item): item is HTMLButtonElement => Boolean(item && !item.disabled),
    );
    if (items.length === 0) return;
    const indice = items.indexOf(document.activeElement as HTMLButtonElement);

    if (evento.key === 'ArrowDown') {
      evento.preventDefault();
      items[(indice + 1) % items.length]?.focus();
    } else if (evento.key === 'ArrowUp') {
      evento.preventDefault();
      items[(indice - 1 + items.length) % items.length]?.focus();
    } else if (evento.key === 'Home') {
      evento.preventDefault();
      items[0]?.focus();
    } else if (evento.key === 'End') {
      evento.preventDefault();
      items[items.length - 1]?.focus();
    } else if (evento.key === 'Escape') {
      evento.preventDefault();
      setAbierto(false);
      disparadorRef.current?.focus();
    } else if (evento.key === 'Tab') {
      setAbierto(false);
    }
  };

  return (
    <div className="relative" ref={contenedorRef}>
      <button
        ref={disparadorRef}
        type="button"
        aria-haspopup="menu"
        aria-expanded={abierto}
        aria-controls={abierto ? menuId : undefined}
        aria-label={t('results.figureExportLabel', { kind: etiqueta })}
        onClick={() => setAbierto((valor) => !valor)}
        disabled={exportando}
        className="inline-flex min-h-[2rem] items-center gap-1 rounded border border-slate-300 bg-white px-2 py-1 text-xs text-slate-700 hover:bg-pharma-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-pharma-500 disabled:cursor-not-allowed disabled:opacity-50"
      >
        <DownloadIcon className="h-4 w-4" />
        <span>{t('results.figureExport')}</span>
      </button>
      {abierto && (
        <div
          id={menuId}
          role="menu"
          aria-label={t('results.exportMenuLabel', { kind: etiqueta })}
          onKeyDown={alTeclear}
          className="absolute right-0 z-20 mt-1 w-64 rounded border border-slate-200 bg-white py-1 shadow-lg"
        >
          <button
            ref={(nodo) => {
              itemsRef.current[0] = nodo;
            }}
            type="button"
            role="menuitem"
            onClick={() => {
              setAbierto(false);
              onExportar();
            }}
            className="block w-full px-3 py-2 text-left text-xs text-slate-700 hover:bg-pharma-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-pharma-500"
          >
            {t('results.exportFormatPng')}
          </button>
          <button
            ref={(nodo) => {
              itemsRef.current[1] = nodo;
            }}
            type="button"
            role="menuitem"
            disabled
            aria-disabled="true"
            className="block w-full cursor-not-allowed px-3 py-2 text-left text-xs text-slate-400"
          >
            {t('results.exportFormatPdf')}
          </button>
          <button
            ref={(nodo) => {
              itemsRef.current[2] = nodo;
            }}
            type="button"
            role="menuitem"
            disabled
            aria-disabled="true"
            className="block w-full cursor-not-allowed px-3 py-2 text-left text-xs text-slate-400"
          >
            {t('results.exportFormatSvg')}
          </button>
        </div>
      )}
    </div>
  );
}

/**
 * ¿La figura ocupa la fila completa?
 *
 * Sin dimensiones conocidas se asume que sí: el operador se quejó de que
 * las figuras se veían chicas, así que el error por defecto es darlas más
 * espacio (la vista ampliada siempre está disponible).
 */
function esAncha(figura: Figure): boolean {
  if (!figura.width || !figura.height) return true;
  return figura.width / figura.height >= PROPORCION_ANCHA;
}

/**
 * Figura abierta en la vista ampliada.
 *
 * La imagen ya está cargada (viene del mismo `blob:` URL que la miniatura):
 * abrirla en grande no vuelve a pedirla al backend.
 */
type FiguraAmpliada = {
  figura: Figure;
  url: string;
  etiqueta: string;
};

/**
 * Vista ampliada de una figura.
 *
 * Es la solución estándar para figuras científicas: el PNG original tiene
 * más píxeles de los que entran en la grilla, así que se abre en grande.
 *
 * Accesibilidad (RNF-U-1):
 *   - role="dialog" + aria-modal + nombre accesible
 *   - Escape cierra, el backdrop cierra, y el foco vuelve al disparador
 *   - el foco entra al diálogo (botón de cerrar) y no sale de él
 */
function FigureLightbox({
  abierta,
  onClose,
}: {
  abierta: FiguraAmpliada | null;
  onClose: () => void;
}) {
  const cerrarRef = useRef<HTMLButtonElement>(null);
  const t = useTranslate();

  useEffect(() => {
    if (!abierta) return;

    const onKey = (evento: KeyboardEvent) => {
      if (evento.key === 'Escape') {
        evento.stopPropagation();
        onClose();
        return;
      }
      // El diálogo tiene un solo control: el foco no sale de él. El
      // trampa vive en el documento (y no en el div) porque al hacer
      // click en la imagen el foco se va al <body>.
      if (evento.key === 'Tab') {
        evento.preventDefault();
        cerrarRef.current?.focus();
      }
    };
    document.addEventListener('keydown', onKey);

    // El foco entra en el diálogo: sin esto, el teclado sigue en el
    // disparador que quedó detrás del overlay.
    cerrarRef.current?.focus();

    return () => document.removeEventListener('keydown', onKey);
  }, [abierta, onClose]);

  if (!abierta) return null;

  /*
   * El overlay se monta en el `body`: dentro del panel de resultados
   * heredaría el `space-y` del contenedor (un margen que lo baja 16 px) y
   * quedaría recortado por el `overflow` de <main>.
   */
  return createPortal(
    <div
      className="fixed inset-0 z-50 flex items-center justify-center"
      role="dialog"
      aria-modal="true"
      aria-label={t('results.figureDialog', { kind: abierta.etiqueta })}
    >
      {/*
        Backdrop clickeable. El contenedor NO lleva padding: el padding
        delimitaría el fondo y el click fuera de la imagen dejaría de
        cerrar. El margen va en el panel.
      */}
      <div
        className="absolute inset-0 bg-slate-900/70"
        onClick={onClose}
        aria-hidden="true"
      />

      {/*
        El panel se ajusta al contenido (`w-fit`): si estirara el ancho
        taparía el fondo, y el click fuera de la imagen dejaría de cerrar.
      */}
      <div className="relative m-4 flex w-fit max-w-[92vw] flex-col items-center gap-3">
        <div className="flex w-full items-center justify-between gap-3">
          <p className="text-sm font-medium text-white">
            {abierta.etiqueta}
          </p>
          <button
            ref={cerrarRef}
            type="button"
            onClick={onClose}
            className="btn-secondary"
            aria-label={t('results.figureClose')}
          >
            {t('results.figureClose')}
          </button>
        </div>
        <img
          src={abierta.url}
          alt={t('results.figureAlt', { kind: abierta.etiqueta })}
          className="max-h-[75vh] w-auto max-w-full rounded border border-slate-200 bg-white object-contain"
        />
      </div>
    </div>,
    document.body,
  );
}

/**
 * Figura del análisis.
 *
 * La figura es binaria: viaja por el canal `api:file` como base64 y el
 * renderer arma un `blob:` URL (S27). El renderer nunca accede al puerto del
 * backend.
 *
 * La miniatura es un botón: al activarlo se abre la vista ampliada de la
 * misma imagen.
 */
function FigureImage({
  jobId,
  figure,
  onOpen,
}: {
  jobId: string;
  figure: Figure;
  onOpen: (ampliada: FiguraAmpliada, disparador: HTMLButtonElement) => void;
}) {
  const [url, setUrl] = useState<string | null>(null);
  const [fallo, setFallo] = useState(false);
  const [exportando, setExportando] = useState(false);
  const [estado, setEstado] = useState<EstadoExportacion | null>(null);
  const t = useTranslate();
  // Guarda la URL creada para poder revocarla al desmontar.
  const urlRef = useRef<string | null>(null);

  useEffect(() => {
    let vivo = true;

    void (async () => {
      const res = await api.getFigure(jobId, figure.name);
      if (!vivo) return;
      if (!res.ok || !res.data) {
        setFallo(true);
        return;
      }
      const binario = atob(res.data.dataBase64);
      const bytes = new Uint8Array(binario.length);
      for (let i = 0; i < binario.length; i += 1) {
        bytes[i] = binario.charCodeAt(i);
      }
      const creada = URL.createObjectURL(
        new Blob([bytes], { type: res.data.mime }),
      );
      urlRef.current = creada;
      setUrl(creada);
    })();

    return () => {
      vivo = false;
      if (urlRef.current) {
        URL.revokeObjectURL(urlRef.current);
        urlRef.current = null;
      }
    };
  }, [jobId, figure.name]);

  const clave = FIGURE_KIND_KEYS[figure.kind as FigureKind];
  const etiqueta = clave ? t(clave) : figure.kind;
  const dimensiones =
    figure.width && figure.height
      ? t('results.figureDimensions', {
          width: figure.width,
          height: figure.height,
        })
      : null;

  /**
   * Exporta la figura al disco.
   *
   * El payload es solo `{jobId, name}`: el renderer NO manda rutas. El
   * destino lo elige el usuario en el diálogo nativo del proceso main.
   *
   * Cancelar no es un error: no se muestra ningún aviso (S3.4).
   */
  const exportar = async () => {
    setExportando(true);
    try {
      const res = await window.pyxAPI.file.save(jobId, figure.name);
      if (res.canceled) {
        setEstado(null);
        return;
      }
      if (!res.ok) {
        setEstado({
          tono: 'error',
          texto: t('results.exportError', {
            detail: res.error ?? t('common.error'),
          }),
        });
        return;
      }
      setEstado({
        tono: 'ok',
        texto: res.renamed
          ? t('results.exportDoneRenamed', { path: res.path ?? '' })
          : t('results.exportDone', { path: res.path ?? '' }),
        // La ruta no viaja acá: el main la tiene registrada bajo este par.
        revelar: { jobId, name: figure.name, label: etiqueta },
      });
    } catch (err) {
      setEstado({
        tono: 'error',
        texto: t('results.exportError', {
          detail: (err as Error).message,
        }),
      });
    } finally {
      setExportando(false);
    }
  };

  return (
    <figure className="space-y-2">
      {url ? (
        <button
          type="button"
          onClick={(evento) =>
            onOpen({ figura: figure, url, etiqueta }, evento.currentTarget)
          }
          aria-label={t('results.figureExpand', { kind: etiqueta })}
          className="block w-full rounded focus:outline-none focus-visible:ring-2 focus-visible:ring-pharma-500"
        >
          <img
            src={url}
            alt={t('results.figureAlt', { kind: etiqueta })}
            className="h-auto max-w-full w-full rounded border border-slate-200"
          />
        </button>
      ) : !fallo ? (
        <p className="text-sm text-slate-500">{t('results.figureLoading')}</p>
      ) : (
        <p className="text-sm text-sem-error">
          {/* Icono + texto: la severidad no depende solo del color. */}
          <span className="inline-flex items-start gap-1.5">
            <CloseIcon className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{t('results.figureError')}</span>
          </span>
        </p>
      )}
      {/*
        El aviso de la exportación va ANTES del pie de foto: en un
        `<figure>` el `<figcaption>` tiene que ser el primer o el último
        hijo.
      */}
      <ExportStatusMessage estado={estado} />
      <figcaption className="flex items-center justify-between gap-3 text-xs text-slate-500">
        <span>{etiqueta}</span>
        <span className="flex items-center gap-3">
          {dimensiones && (
            <span className="font-mono text-slate-400">{dimensiones}</span>
          )}
          {/* El control solo existe si la figura cargó (S1.4). */}
          {url && (
            <FigureExportMenu
              etiqueta={etiqueta}
              onExportar={exportar}
              exportando={exportando}
            />
          )}
        </span>
      </figcaption>
    </figure>
  );
}

// ─────────────────────────────────────────────────────────────────────────────
// Reporte PDF (S16)
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Nombre del artefacto del reporte, SIN extensión.
 *
 * La extensión no la decide el renderer: sale del `content-type` de la
 * respuesta del backend (`application/pdf` → `.pdf`). El nombre lo usa el
 * proceso main para armar la URL `/v1/artefactos/{job_id}/reporte.pdf`.
 */
const NOMBRE_REPORTE = 'reporte';

/**
 * Frecuencia del polling del job del reporte.
 *
 * La misma que el polling del análisis: el renderer es el dueño de la
 * máquina de estados de la UI.
 */
const POLLING_MS = 700;

/**
 * Etapas del job del reporte.
 *
 * El backend arma el reporte con las etapas del ANÁLISIS (`load` y
 * `figures`): no hay una etapa nueva, así que el rótulo es el mismo que el
 * de la barra del análisis (S16).
 */
const ETAPAS_DEL_REPORTE: Partial<Record<ProgressStage, MessageKey>> = {
  load: 'job.stage.load',
  figures: 'job.stage.figures',
};

/**
 * Avisos del job de reporte, compartidos entre la cabecera y el panel.
 *
 * El control del reporte se dibuja en la cabecera de la pantalla de
 * Resultados (junto a "Exportar todas") y el banner de avisos se dibuja en
 * el panel: los dos son HERMANOS en el árbol de React, no ancestros. Sin
 * este store, el aviso del job de reporte no llegaría al banner, y el
 * banner es UNO solo (dos avisos del mismo hecho es ruido).
 */
type AvisosDelReporte = {
  /** Job de análisis al que pertenecen los avisos. */
  analysisJobId: string;
  warnings: JobWarning[];
};

let avisosDelReporte: AvisosDelReporte = { analysisJobId: '', warnings: [] };
const suscriptoresDelReporte = new Set<() => void>();

/** Publica los avisos del job de reporte. */
function publicarAvisosDelReporte(
  analysisJobId: string,
  warnings: JobWarning[],
) {
  avisosDelReporte = { analysisJobId, warnings };
  suscriptoresDelReporte.forEach((notificar) => notificar());
}

/** Suscripción al store de avisos (para `useSyncExternalStore`). */
function suscribirAvisosDelReporte(notificar: () => void) {
  suscriptoresDelReporte.add(notificar);
  return () => {
    suscriptoresDelReporte.delete(notificar);
  };
}

/** Instantánea del store: la referencia cambia solo cuando se publica. */
function leerAvisosDelReporte(): AvisosDelReporte {
  return avisosDelReporte;
}

/**
 * Control del reporte PDF (S16).
 *
 * El botón encola el reporte (`POST /v1/reporte/`): responde `202
 * {job_id}` y el reporte es un job de la MISMA cola que los análisis, así
 * que su progreso va en la misma barra y con las mismas etiquetas de etapa.
 *
 * El renderer NUNCA manda rutas: el PDF lo baja y lo escribe el proceso
 * main (el canal `file:save` con `kind: 'reporte'`), que es el que le
 * pregunta al usuario el destino (S3.2). El botón "Guardar como…" es el
 * que dispara esa escritura: generar el reporte no guarda nada solo, y no
 * abre el explorador (S3.6).
 */
function ReportControls({ jobId }: { jobId: string }) {
  const t = useTranslate();
  const { lang } = useLang();
  /** Narrativa del LLM: apagada por defecto (S13). */
  const [narrativa, setNarrativa] = useState(false);
  /** Job del reporte, una vez encolado. */
  const [reportJobId, setReportJobId] = useState<string | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [encolando, setEncolando] = useState(false);
  const [guardando, setGuardando] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [estado, setEstado] = useState<EstadoExportacion | null>(null);

  /**
   * Polling del job del reporte.
   *
   * Se consulta hasta que llega a un estado terminal, igual que el
   * análisis (S23).
   */
  useEffect(() => {
    if (!reportJobId) return;

    let vivo = true;
    let timer: number | undefined;

    const consultar = async () => {
      const res = await api.getJob(reportJobId);
      if (!vivo) return;
      if (res.ok && res.data) {
        const actual = res.data;
        setJob(actual);
        if (
          actual.status === 'completed' ||
          actual.status === 'failed' ||
          actual.status === 'cancelled'
        ) {
          return;
        }
      }
      timer = window.setTimeout(consultar, POLLING_MS);
    };

    void consultar();

    return () => {
      vivo = false;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [reportJobId]);

  /**
   * Los avisos del job van al banner del panel.
   *
   * El aviso del reporte es un hecho del JOB (no del resultado del
   * análisis), así que se publica aparte y el banner lo junta con los del
   * resultado.
   */
  useEffect(() => {
    if (job?.status !== 'completed') return;
    publicarAvisosDelReporte(jobId, job.warnings ?? []);
  }, [job, jobId]);

  const enCurso = job?.status === 'queued' || job?.status === 'running';
  const listo = job?.status === 'completed';
  const etapa = job?.progress?.stage;
  const etiquetaEtapa = etapa
    ? t(ETAPAS_DEL_REPORTE[etapa] ?? 'results.reportRunning')
    : null;

  /**
   * Error del job del reporte, si el job falló.
   *
   * El backend no traduce: manda `code` + `message_key` y el renderer
   * resuelve la clave contra el catálogo (S22).
   */
  const errorDelJob = (() => {
    if (job?.status !== 'failed' || !job.error) return null;
    const clave = resolveErrorMessageKey({
      code: job.error.code,
      messageKey: job.error.message_key,
      detail: job.error.detail,
    });
    if (!clave) return t('common.error');
    const texto = t(clave, buildErrorValues(job.error.detail));
    return texto === clave ? t('common.error') : texto;
  })();

  /** Encola el reporte del análisis terminado. */
  const generar = async () => {
    setEncolando(true);
    setError(null);
    setEstado(null);
    setJob(null);
    try {
      const res = await api.runReport({
        job_id: jobId,
        language: lang,
        include_llm_narrative: narrativa,
      });
      if (!res.ok || !res.data) {
        setError(
          buildErrorMessage(res, t) ??
            t('results.reportError', { detail: t('common.error') }),
        );
        return;
      }
      setReportJobId(res.data.job_id);
    } catch (err) {
      setError(
        t('results.reportError', { detail: (err as Error).message }),
      );
    } finally {
      setEncolando(false);
    }
  };

  /** Escribe el PDF en el destino que elige el usuario. */
  const guardar = async () => {
    setGuardando(true);
    try {
      const res = await window.pyxAPI.file.save(jobId, NOMBRE_REPORTE, 'reporte');
      // Cancelar no es un error: no se muestra ningún aviso (S3.4).
      if (res.canceled) {
        setEstado(null);
        return;
      }
      if (!res.ok) {
        setEstado({
          tono: 'error',
          texto: t('results.reportSaveError', {
            detail: res.error ?? t('common.error'),
          }),
        });
        return;
      }
      setEstado({
        tono: 'ok',
        texto: res.renamed
          ? t('results.reportDoneRenamed', { path: res.path ?? '' })
          : t('results.reportDone', { path: res.path ?? '' }),
        // La ruta no viaja acá: el main la tiene registrada bajo este par.
        revelar: { jobId, name: NOMBRE_REPORTE, label: t('results.reportName') },
      });
    } catch (err) {
      setEstado({
        tono: 'error',
        texto: t('results.reportSaveError', { detail: (err as Error).message }),
      });
    } finally {
      setGuardando(false);
    }
  };

  return (
    <div className="flex flex-col items-end gap-2">
      <div className="flex flex-wrap items-center justify-end gap-2">
        <label className="flex items-center gap-1.5 text-xs text-slate-600">
          <input
            type="checkbox"
            checked={narrativa}
            onChange={(evento) => setNarrativa(evento.target.checked)}
            disabled={encolando || enCurso}
            className="h-3.5 w-3.5 rounded border-slate-300"
          />
          <span>{t('results.reportNarrative')}</span>
        </label>
        <button
          type="button"
          className="btn-secondary focus-visible:ring-2 focus-visible:ring-pharma-500"
          onClick={() => void generar()}
          disabled={encolando || enCurso}
        >
          {encolando || enCurso
            ? t('results.reportRunning')
            : t('results.reportButton')}
        </button>
      </div>
      {enCurso && etapa && (
        <div className="w-56 space-y-1">
          {/*
            Barra INDETERMINADA: el progreso es por etapa y no tiene
            porcentaje (S30), así que no lleva `aria-valuenow`.
          */}
          <div
            role="progressbar"
            aria-label={t('results.reportProgressLabel')}
            className="h-2 w-full rounded-full bg-pharma-100 overflow-hidden"
          >
            <div className="h-full w-1/3 animate-pulse bg-pharma-500" />
          </div>
          <p className="text-xs text-slate-600">{etiquetaEtapa}</p>
        </div>
      )}
      {listo && (
        <button
          type="button"
          className="btn-secondary focus-visible:ring-2 focus-visible:ring-pharma-500"
          onClick={() => void guardar()}
          disabled={guardando}
        >
          {t('results.reportSaveAs')}
        </button>
      )}
      {(error ?? errorDelJob) && (
        <p
          role="alert"
          className="text-xs text-sem-error bg-sem-error-bg border border-sem-error-border rounded px-2 py-1"
        >
          {/* Icono + texto: la severidad no depende solo del color. */}
          <span className="inline-flex items-start gap-1.5">
            <CloseIcon className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{error ?? errorDelJob}</span>
          </span>
        </p>
      )}
      <ExportStatusMessage estado={estado} />
    </div>
  );
}

/**
 * Control "Exportar todas": exporta TODAS las figuras de la corrida con
 * un solo selector de carpeta (S2.1).
 *
 * El renderer manda la lista de NOMBRES de las figuras: la carpeta la
 * elige el usuario en el diálogo nativo del proceso main, y el proceso
 * main nunca pisa lo que ya está en la carpeta (S2.3).
 */
export function ExportAllButton({
  jobId,
  names,
}: {
  jobId: string;
  names: string[];
}) {
  const [exportando, setExportando] = useState(false);
  const [estado, setEstado] = useState<EstadoExportacion | null>(null);
  const t = useTranslate();

  const exportar = async () => {
    setExportando(true);
    try {
      const res = await window.pyxAPI.file.saveAll(jobId, names);
      // Cancelar no es un error: no se muestra ningún aviso (S3.4).
      if (res.canceled) {
        setEstado(null);
        return;
      }
      if (!res.ok) {
        setEstado({
          tono: 'error',
          texto: t('results.exportAllError', {
            detail: res.error ?? t('common.error'),
          }),
        });
        return;
      }
      setEstado({
        tono: 'ok',
        texto: res.renamed
          ? t('results.exportAllDoneRenamed', {
              count: res.written,
              folder: res.directory ?? '',
            })
          : t('results.exportAllDone', {
              count: res.written,
              folder: res.directory ?? '',
            }),
        // En la exportación masiva se revela la carpeta, no un archivo.
        revelar: { jobId, name: '*' },
      });
    } catch (err) {
      setEstado({
        tono: 'error',
        texto: t('results.exportAllError', {
          detail: (err as Error).message,
        }),
      });
    } finally {
      setExportando(false);
    }
  };

  return (
    <div className="flex flex-col items-end gap-2">
      {/*
        "Exportar todas" y el control del reporte van juntos: son las dos
        acciones de salida de la pantalla (S16).
      */}
      <div className="flex flex-wrap items-center justify-end gap-3">
        <button
          type="button"
          className="btn-secondary focus-visible:ring-2 focus-visible:ring-pharma-500"
          onClick={exportar}
          disabled={exportando}
          aria-label={t('results.exportAllLabel')}
        >
          <DownloadIcon className="h-4 w-4" />
          {exportando ? t('results.exportAllRunning') : t('results.exportAll')}
        </button>
        <ReportControls jobId={jobId} />
      </div>
      <ExportStatusMessage estado={estado} />
    </div>
  );
}

/**
 * Panel de resultados del análisis.
 *
 * Consume el `ModelResult` real del backend (`backend/app/schemas.py`): no
 * adivina la forma del resultado. Muestra las figuras (por el canal de
 * figuras), la varianza explicada, los biomarcadores, las correlaciones
 * entre bloques y la trazabilidad del análisis (RB-7).
 */
export function ResultsPanel({ result, jobId }: Props) {
  const t = useTranslate();

  /** Figura abierta en la vista ampliada (null = cerrada). */
  const [ampliada, setAmpliada] = useState<FiguraAmpliada | null>(null);
  /** Disparador que abrió la vista: el foco vuelve ahí al cerrar. */
  const disparadorRef = useRef<HTMLButtonElement | null>(null);

  const abrirAmpliada = useCallback(
    (figura: FiguraAmpliada, disparador: HTMLButtonElement) => {
      disparadorRef.current = disparador;
      setAmpliada(figura);
    },
    [],
  );

  const cerrarAmpliada = useCallback(() => {
    setAmpliada(null);
    // El foco vuelve al disparador: el teclado no se pierde en el overlay.
    disparadorRef.current?.focus();
  }, []);

  /**
   * Avisos del job de reporte.
   *
   * Los publica el control del reporte (que vive en la cabecera): el
   * banner los junta con los del resultado del análisis, para que el
   * usuario lea UN aviso por hecho.
   */
  const avisosDelReporte = useSyncExternalStore(
    suscribirAvisosDelReporte,
    leerAvisosDelReporte,
  );
  const avisosDelJob =
    avisosDelReporte.analysisJobId === jobId ? avisosDelReporte.warnings : [];

  return (
    <div className="space-y-4">
      {/*
        Avisos del análisis (las figuras que no se pudieron generar) y los
        del job de reporte (las figuras que ya no están en disco): van en
        el MISMO banner, porque son el mismo hecho para el usuario. Van
        ARRIBA de la grilla de figuras: es lo primero que hay que leer
        antes de mirar los resultados (S4.1).
      */}
      <FigureWarningsBanner
        avisos={[...(result.warnings ?? []), ...avisosDelJob]}
      />

      {/*
        Sin figuras no hay "Exportar todas" en la cabecera (allí vive el
        control del reporte, S16): el botón tiene que existir igual, así
        que va acá.
      */}
      {result.figures.length === 0 && <ReportControls jobId={jobId} />}

      {result.figures.length > 0 && (
        <section
          className="card p-6 space-y-3"
          aria-labelledby="results-figures-title"
        >
          <h3
            id="results-figures-title"
            className="text-sm font-semibold text-pharma-700"
          >
            {t('results.figuresTitle')}
          </h3>
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {result.figures.map((figura) => (
              <div
                key={`${figura.name}-${figura.kind}`}
                className={esAncha(figura) ? 'lg:col-span-2' : undefined}
              >
                <FigureImage
                  jobId={jobId}
                  figure={figura}
                  onOpen={abrirAmpliada}
                />
              </div>
            ))}
          </div>
        </section>
      )}

      {result.explained_variance_ratio &&
        result.explained_variance_ratio.length > 0 && (
          <section
            className="card p-6 space-y-2"
            aria-labelledby="results-variance-title"
          >
            <h3
              id="results-variance-title"
              className="text-sm font-semibold text-pharma-700"
            >
              {t('results.varianceTitle')}
            </h3>
            <ul className="text-sm text-slate-700 space-y-1">
              {result.explained_variance_ratio.map((valor, indice) => (
                <li key={indice} className="flex gap-3">
                  <span className="text-slate-500">
                    {t('biomarkers.component', { component: indice + 1 })}
                  </span>
                  <span className="font-mono">{valor.toFixed(4)}</span>
                </li>
              ))}
            </ul>
          </section>
        )}

      {result.canonical_correlations &&
        result.canonical_correlations.length > 0 && (
          <section
            className="card p-6 space-y-2"
            aria-labelledby="results-canonical-title"
          >
            <h3
              id="results-canonical-title"
              className="text-sm font-semibold text-pharma-700"
            >
              {t('results.canonicalTitle')}
            </h3>
            <ul className="text-sm text-slate-700 space-y-1">
              {result.canonical_correlations.map((valor, indice) => (
                <li key={indice} className="flex gap-3">
                  <span className="text-slate-500">
                    {t('biomarkers.component', { component: indice + 1 })}
                  </span>
                  <span className="font-mono">{valor.toFixed(4)}</span>
                </li>
              ))}
            </ul>
          </section>
        )}

      {result.biomarkers.length > 0 && (
        <BiomarkersTable biomarkers={result.biomarkers} />
      )}

      {/* El chat va al final: primero se ven los resultados, después se
          pregunta sobre ellos. Es opcional y avisa si no está disponible. */}
      <KnowledgeChat jobId={jobId} />

      <section
        className="card p-6 space-y-2"
        aria-labelledby="results-provenance-title"
      >
        <h3
          id="results-provenance-title"
          className="text-sm font-semibold text-pharma-700"
        >
          {t('results.provenanceTitle')}
        </h3>
        <dl className="text-sm text-slate-700 space-y-1">
          <div className="flex gap-3">
            <dt className="text-slate-500">{t('results.provenanceSeed')}</dt>
            <dd className="font-mono">{result.provenance.seed}</dd>
          </div>
          {result.provenance.peak_rss_mb != null && (
            <div className="flex gap-3">
              <dt className="text-slate-500">
                {t('results.provenancePeakMemory')}
              </dt>
              <dd className="font-mono">
                {t('results.provenancePeakMemoryValue', {
                  mb: result.provenance.peak_rss_mb,
                })}
              </dd>
            </div>
          )}
          <div className="flex gap-3">
            <dt className="text-slate-500">
              {t('results.provenanceVersions')}
            </dt>
            <dd className="font-mono">
              pythomics {result.provenance.pythomics_version}
              {result.provenance.r_version
                ? ` · R ${result.provenance.r_version}`
                : ''}
              {result.provenance.mixomics_version
                ? ` · mixOmics ${result.provenance.mixomics_version}`
                : ''}
            </dd>
          </div>
          {result.provenance.data_files.length > 0 && (
            <div className="flex gap-3">
              <dt className="text-slate-500">
                {t('results.provenanceFiles')}
              </dt>
              <dd className="font-mono">
                {result.provenance.data_files
                  .map((archivo) => archivo.name)
                  .join(', ')}
              </dd>
            </div>
          )}
        </dl>
      </section>

      <FigureLightbox abierta={ampliada} onClose={cerrarAmpliada} />
    </div>
  );
}
