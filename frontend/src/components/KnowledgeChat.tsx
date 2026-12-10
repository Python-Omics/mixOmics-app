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

import { useCallback, useEffect, useRef, useState } from 'react';
import { api, buildErrorMessage } from '../lib/api';
import { Markdown } from '../lib/markdown';
import { useTranslate } from '../i18n';
import { CloseIcon, WarningIcon } from './icons';
import type { RagSource } from '../lib/types';

type Props = {
  /** Job de análisis que se usa como contexto de la pregunta. */
  jobId: string;
};

/** Una pregunta y su respuesta. */
type Turno = {
  pregunta: string;
  respuesta?: string;
  fuentes?: RagSource[];
  error?: string;
};

/** Si la función está disponible y por qué no. */
type Disponibilidad = 'cargando' | 'listo' | 'sin-rag' | 'sin-indice';

/**
 * Chat con la base de conocimiento (RAG).
 *
 * Es una función **opcional**: el análisis no la necesita y el núcleo de la
 * app funciona sin ella. Por eso la sección avisa cuando no está disponible
 * en vez de fallar.
 *
 * Las respuestas del modelo vienen en markdown: se pintan con `Markdown`.
 */
export function KnowledgeChat({ jobId }: Props) {
  const t = useTranslate();
  const [disponibilidad, setDisponibilidad] =
    useState<Disponibilidad>('cargando');
  const [turnos, setTurnos] = useState<Turno[]>([]);
  const [pregunta, setPregunta] = useState('');
  const [ocupado, setOcupado] = useState(false);
  const finRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  // El textarea crece con lo que se escribe, hasta un tope: más allá
  // scrollea él, y el alto de la tarjeta queda estable.
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 120)}px`;
  }, [pregunta]);

  useEffect(() => {
    let vivo = true;
    (async () => {
      const res = await api.ragEstado();
      if (!vivo) return;
      if (!res.ok || !res.data) {
        setDisponibilidad('listo');
        return;
      }
      setDisponibilidad(res.data.disponible ? 'listo' : 'sin-rag');
    })();
    return () => {
      vivo = false;
    };
  }, []);

  // La conversación se autodesplaza al último turno.
  useEffect(() => {
    finRef.current?.scrollIntoView({ block: 'nearest' });
  }, [turnos]);

  const preguntar = useCallback(async () => {
    const texto = pregunta.trim();
    if (!texto || ocupado) return;

    setOcupado(true);
    setPregunta('');
    setTurnos((previos) => [...previos, { pregunta: texto }]);

    const res = await api.ragChat(texto, jobId);
    setTurnos((previos) => {
      const ultimo = previos[previos.length - 1];
      if (!ultimo) return previos;
      if (res.ok) {
        return [
          ...previos.slice(0, -1),
          {
            ...ultimo,
            respuesta: res.data?.answer ?? '',
            fuentes: res.data?.sources ?? [],
          },
        ];
      }
      return [
        ...previos.slice(0, -1),
        { ...ultimo, error: buildErrorMessage(res, t) ?? t('common.error') },
      ];
    });
    setOcupado(false);
  }, [ocupado, pregunta, jobId, t]);

  // Sin el stack de RAG la función no existe: no se muestra una caja que no
  // puede responder. El estado de la pieza se explica en Servicios Externos.
  if (disponibilidad === 'sin-rag') return null;

  return (
    <section className="card p-6 space-y-3" aria-labelledby="results-chat-title">
      <div>
        <h3
          id="results-chat-title"
          className="text-sm font-semibold text-pharma-700"
        >
          {t('results.chatTitle')}
        </h3>
        <p className="text-xs text-slate-500 leading-relaxed mt-1">
          {t('results.chatIntro')}
        </p>
      </div>

      {turnos.length === 0 && (
        <p className="text-sm text-slate-500">{t('results.chatEmpty')}</p>
      )}

      {/* La conversación no crece con cada pregunta: ocupa un alto fijo y
          scrollea adentro (si no, la página se alarga endlessly). */}
      <ul className="space-y-4 max-h-80 overflow-y-auto pr-1">
        {turnos.map((turno, indice) => (
          <li key={indice} className="space-y-2">
            <p className="text-sm font-medium text-pharma-700">
              {turno.pregunta}
            </p>

            {ocupado && indice === turnos.length - 1 && !turno.respuesta && (
              <p className="text-sm text-slate-500" role="status">
                {t('results.chatThinking')}
              </p>
            )}

            {turno.error && (
              <p
                role="status"
                className="text-sm text-sem-error bg-sem-error-bg border border-sem-error-border rounded px-3 py-2"
              >
                <span className="inline-flex items-start gap-1.5">
                  <CloseIcon className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>{turno.error}</span>
                </span>
              </p>
            )}

            {turno.respuesta !== undefined && (
              <div className="border-l-2 border-slate-200 pl-3">
                <Markdown text={turno.respuesta} />
              </div>
            )}

            {turno.fuentes && turno.fuentes.length > 0 && (
              <details className="text-xs text-slate-600">
                <summary className="cursor-pointer text-slate-500">
                  {t('results.chatSources', { count: turno.fuentes.length })}
                </summary>
                <ul className="mt-1 space-y-1">
                  {turno.fuentes.map((fuente, i) => (
                    <li key={i} className="leading-relaxed">
                      <span className="font-mono text-slate-700">
                        {fuente.source}
                      </span>
                      {fuente.score != null && (
                        <span className="text-slate-400">
                          {' '}
                          ({fuente.score.toFixed(3)})
                        </span>
                      )}
                      {fuente.excerpt && (
                        <span className="block text-slate-500">
                          {fuente.excerpt}
                        </span>
                      )}
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </li>
        ))}
      </ul>

      {/* El input ocupa el ancho y crece hacia abajo (hasta un tope); el
          botón va debajo, no al costado. */}
      <div className="pt-1 space-y-2">
        <textarea
          ref={inputRef}
          value={pregunta}
          onChange={(e) => setPregunta(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              void preguntar();
            }
          }}
          rows={1}
          placeholder={t('results.chatPlaceholder')}
          aria-label={t('results.chatPlaceholder')}
          disabled={ocupado}
          className="w-full resize-none rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-pharma-500 focus:outline-none disabled:bg-slate-50"
        />
        <div className="flex justify-end">
          <button
            type="button"
            onClick={() => void preguntar()}
            disabled={ocupado || pregunta.trim() === ''}
            className="btn-secondary"
          >
            {t('results.chatAsk')}
          </button>
        </div>
      </div>

      <p className="text-[11px] text-slate-500 leading-relaxed">
        <span className="inline-flex items-start gap-1.5">
          <WarningIcon className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>{t('results.chatDraftNotice')}</span>
        </span>
      </p>

      <div ref={finRef} />
    </section>
  );
}
