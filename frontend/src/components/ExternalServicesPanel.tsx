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

import { useCallback, useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { api } from '../lib/api';
import { useTranslate } from '../i18n';
import { CheckIcon, CloseIcon, WarningIcon } from './icons';
import type {
  LlmKeyStatus,
  LlmModelosResponse,
  LlmProveedor,
  RagEstado,
} from '../lib/types';

/**
 * Sección "Servicios externos" del panel de configuración (P6).
 *
 * Muestra el estado de cada pieza por separado, porque **no todas hacen
 * falta**: el núcleo (ingesta, PCA/DIABLO, figuras, PDF) funciona sin
 * conexión y sin ningún tercero. Solo la interpretación con LLM necesita un
 * proveedor, y el RAG necesita además el índice de embeddings.
 *
 * La API key nunca pasa por acá: el renderer la escribe, el proceso main la
 * cifra en el keyring del SO y desde entonces solo existe cifrada. Si el
 * sistema no tiene almacén, la clave se queda solo en la memoria de la
 * sesión (no se escribe en disco) y el panel avisa que es así. Lo que se
 * muestra es si hay clave, cómo termina y si persiste (RNF-S-1).
 */

/** El estado de una pieza, con su icono y su color. */
type EstadoPieza = 'ok' | 'aviso' | 'error';

const COLOR_ESTADO: Record<EstadoPieza, string> = {
  ok: 'text-pharma-600',
  aviso: 'text-sem-warning',
  error: 'text-sem-error',
};

const ICONO_ESTADO: Record<EstadoPieza, typeof CheckIcon> = {
  ok: CheckIcon,
  aviso: WarningIcon,
  error: CloseIcon,
};

/**
 * Una fila de estado.
 *
 * La severidad se comunica con **el icono y el texto**, no solo con el
 * color (WCAG 1.4.1): un tema apto para daltonismo puede redefinir los
 * colores, pero el triángulo y la cruz no cambian.
 */
function Pieza({
  estado,
  titulo,
  children,
}: {
  estado: EstadoPieza;
  titulo: string;
  children: ReactNode;
}) {
  const Icono = ICONO_ESTADO[estado];
  return (
    <li className="flex gap-2.5">
      <Icono
        className={`w-4 h-4 shrink-0 mt-0.5 ${COLOR_ESTADO[estado]}`}
        aria-hidden="true"
      />
      <div className="min-w-0">
        <p className="text-sm font-medium text-slate-800">{titulo}</p>
        <p className="text-xs text-slate-600 leading-relaxed">{children}</p>
      </div>
    </li>
  );
}

/** Un mensaje de resultado de una acción (guardar, borrar, probar). */
type Mensaje = { estado: EstadoPieza; texto: string };

export function ExternalServicesPanel() {
  const t = useTranslate();
  const [proveedores, setProveedores] = useState<LlmProveedor[]>([]);
  const [elegido, setElegido] = useState('');
  const [modeloElegido, setModeloElegido] = useState('');
  const [modelos, setModelos] = useState<LlmModelosResponse | null>(null);
  const [estadoLocal, setEstadoLocal] = useState<LlmModelosResponse | null>(null);
  const [clave, setClave] = useState<LlmKeyStatus | null>(null);
  const [rag, setRag] = useState<RagEstado | null>(null);
  const [textoClave, setTextoClave] = useState('');
  const [mensaje, setMensaje] = useState<Mensaje | null>(null);
  const [cargando, setCargando] = useState(true);
  const [ocupado, setOcupado] = useState(false);

  /** El modelo por defecto del proveedor elegido. */
  const proveedorElegido = proveedores.find((p) => p.id === elegido) ?? null;

  /** Los modelos que se pueden elegir (los que el proveedor realmente ofrece). */
  const listaModelos = useMemo(() => modelos?.modelos ?? [], [modelos]);

  const consultarModelos = useCallback(
    async (proveedor: string): Promise<LlmModelosResponse | null> => {
      if (!proveedor) return null;
      const res = await api.llmModelos(proveedor);
      return res.ok ? (res.data ?? null) : null;
    },
    [],
  );

  const cargar = useCallback(async () => {
    setCargando(true);
    const [resProveedores, resConfig, resClave, resRag] = await Promise.all([
      api.llmProveedores(),
      api.llmConfig(),
      api.llmKeyStatus(),
      api.ragEstado(),
    ]);

    const lista = resProveedores.ok
      ? (resProveedores.data?.proveedores ?? [])
      : [];
    const cfg = resConfig.ok ? (resConfig.data ?? null) : null;
    const seleccionado = cfg?.proveedor ?? lista[0]?.id ?? '';

    setProveedores(lista);
    setElegido(seleccionado);
    setClave(resClave);
    setRag(resRag.ok ? (resRag.data ?? null) : null);
    setModeloElegido(
      cfg?.modelo ??
        lista.find((p) => p.id === seleccionado)?.modelo_por_defecto ??
        '',
    );
    if (!resProveedores.ok) {
      setMensaje({
        estado: 'error',
        texto: t('settings.ext.providersUnavailable'),
      });
    }
    setCargando(false);

    // El proveedor elegido y el local: si son el mismo, se consulta una vez.
    const [mElegido, mLocal] = await Promise.all([
      consultarModelos(seleccionado),
      seleccionado === 'ollama'
        ? Promise.resolve(null)
        : consultarModelos('ollama'),
    ]);
    setModelos(mElegido);
    // Si el elegido ES el local, su estado es el del local: sin esto, la fila
    // del proveedor local desaparecería de la lista de estado.
    setEstadoLocal(mLocal ?? mElegido);
  }, [consultarModelos, t]);

  useEffect(() => {
    void cargar();
  }, [cargar]);

  /**
   * El modelo elegido tiene que estar en la lista que el proveedor ofrece.
   *
   * El modelo por defecto del proveedor puede no estar instalado (el
   * registro propone `llama3.1:8b`, y en la máquina puede haber
   * `qwen2.5:1.5b`). El `select` mostraría una cosa y el estado valdría
   * otra: al guardar se mandaría el modelo invisible.
   */
  useEffect(() => {
    if (listaModelos.length === 0) return;
    if (modeloElegido && listaModelos.includes(modeloElegido)) return;
    setModeloElegido(listaModelos[0]);
  }, [listaModelos, modeloElegido]);

  /** Cambia el proveedor: consulta sus modelos y elige el que corresponde. */
  const cambiarProveedor = async (proveedor: LlmProveedor) => {
    setElegido(proveedor.id);
    // El modelo guardado era del proveedor anterior: al cambiar de proveedor
    // se vuelve al que ese proveedor propone por defecto.
    setModeloElegido(proveedor.modelo_por_defecto);
    setMensaje(null);
    const res = await consultarModelos(proveedor.id);
    setModelos(res);
  };

  /** Guarda la clave (en el keyring del sistema, o solo en esta sesión). */
  const guardarClave = async () => {
    setOcupado(true);
    const res = await api.llmKeySet(textoClave);
    if (res.ok) {
      setTextoClave('');
      const estado = await api.llmKeyStatus();
      setClave(estado);
      setMensaje({
        estado: 'ok',
        texto: estado.persistida
          ? t('settings.ext.keySaved')
          : t('settings.ext.keyringSessionKey', { final: estado.final ?? '' }),
      });
    } else {
      setMensaje({ estado: 'error', texto: t('settings.ext.keyFailed') });
    }
    setOcupado(false);
  };

  /** Borra la clave del keyring. */
  const borrarClave = async () => {
    setOcupado(true);
    await api.llmKeyClear();
    setClave(await api.llmKeyStatus());
    setMensaje({ estado: 'ok', texto: t('settings.ext.keyCleared') });
    setOcupado(false);
  };

  /** Guarda la elección de proveedor y modelo (sin la clave). */
  const guardarModelo = async () => {
    setOcupado(true);
    const res = await api.llmConfigGuardar(elegido, modeloElegido || null);
    if (res.ok) {
      setMensaje({ estado: 'ok', texto: t('settings.ext.modelSaved') });
    } else {
      setMensaje({ estado: 'error', texto: t('settings.ext.keyFailed') });
    }
    setOcupado(false);
  };

  /** Comprueba que el proveedor responda y qué modelos tiene. */
  const probarConexion = async () => {
    setOcupado(true);
    const res = await consultarModelos(elegido);
    setModelos(res);
    setMensaje({
      estado: res?.alcanzable ? 'ok' : 'error',
      texto: res?.alcanzable ? t('settings.ext.testOk') : t('settings.ext.testFail'),
    });
    setOcupado(false);
  };

  /** El mensaje de estado de un proveedor, según lo que respondió. */
  const mensajeProveedor = (estado: LlmModelosResponse | null): EstadoPieza => {
    if (!estado) return 'aviso';
    if (!estado.alcanzable) return 'error';
    if (estado.modelos.length === 0) return 'aviso';
    return 'ok';
  };

  const textoProveedor = (estado: LlmModelosResponse | null): string => {
    if (!estado) return t('settings.ext.providerUnreachable');
    if (!estado.alcanzable) {
      return proveedorElegido?.requiere_clave && !clave?.configurada
        ? t('settings.ext.providerNeedsKey')
        : t('settings.ext.providerUnreachable');
    }
    if (estado.modelos.length === 0) return t('settings.ext.providerNoModels');
    return t('settings.ext.providerOk', { n: estado.modelos.length });
  };

  if (cargando) {
    return (
      <p className="text-sm text-slate-500" role="status">
        {t('settings.ext.loading')}
      </p>
    );
  }

  const requiereClave = proveedorElegido?.requiere_clave ?? false;

  return (
    <div className="space-y-6">
      <p className="text-xs text-slate-600 leading-relaxed">
        {t('settings.ext.intro')}
      </p>

      {/* ─── Estado por pieza ──────────────────────────────────────────── */}
      <div>
        <p className="text-xs font-medium text-slate-700 mb-3">
          {t('settings.ext.stateHeading')}
        </p>
        <ul className="space-y-3">
          <Pieza
            estado={clave?.persistida ? 'ok' : 'aviso'}
            titulo={t('settings.ext.keyringLabel')}
          >
            {!clave?.configurada ? (
              clave?.disponible ? (
                t('settings.ext.keyringEmpty')
              ) : (
                t('settings.ext.keyringUnavailable')
              )
            ) : clave.persistida ? (
              t('settings.ext.keyringConfigured', { final: clave.final ?? '' })
            ) : (
              t('settings.ext.keyringSessionKey', { final: clave.final ?? '' })
            )}
          </Pieza>

          <Pieza
            estado={
              rag === null
                ? 'aviso'
                : !rag.disponible
                  ? 'error'
                  : rag.indice
                    ? 'ok'
                    : 'aviso'
            }
            titulo={t('settings.ext.embeddingsLabel')}
          >
            {rag === null
              ? t('settings.ext.stateUnavailable')
              : !rag.disponible
                ? t('settings.ext.embeddingsUnavailable')
                : rag.indice
                  ? t('settings.ext.embeddingsOk')
                  : t('settings.ext.embeddingsMissing')}
          </Pieza>

          {estadoLocal && (
            <Pieza
              estado={mensajeProveedor(estadoLocal)}
              titulo={t('settings.ext.localLabel')}
            >
              {estadoLocal.alcanzable
                ? estadoLocal.modelos.length === 0
                  ? t('settings.ext.providerNoModels')
                  : t('settings.ext.providerOk', { n: estadoLocal.modelos.length })
                : t('settings.ext.providerUnreachable')}
            </Pieza>
          )}

          {proveedorElegido && !proveedorElegido.es_local && (
            <Pieza
              estado={mensajeProveedor(modelos)}
              titulo={t('settings.ext.remoteLabel')}
            >
              {textoProveedor(modelos)}
            </Pieza>
          )}
        </ul>
      </div>

      {/* ─── Proveedor ────────────────────────────────────────────────── */}
      <div>
        <p className="text-xs font-medium text-slate-700 mb-3">
          {t('settings.ext.providerHeading')}
        </p>
        <div
          role="radiogroup"
          aria-label={t('settings.ext.providerHeading')}
          className="space-y-2"
        >
          {proveedores.map((p) => {
            const seleccionado = p.id === elegido;
            return (
              <button
                key={p.id}
                type="button"
                role="radio"
                aria-checked={seleccionado}
                onClick={() => void cambiarProveedor(p)}
                className={`w-full flex items-center gap-3 rounded-lg border-2 px-3 py-2.5 text-left transition-colors ${
                  seleccionado
                    ? 'border-pharma-500 bg-pharma-50'
                    : 'border-slate-200 bg-white hover:border-pharma-300 hover:bg-pharma-50'
                }`}
              >
                <span className="flex-1 min-w-0">
                  <span className="block text-sm font-medium text-pharma-700">
                    {p.nombre}
                  </span>
                  <span className="block text-[11px] text-slate-500 truncate">
                    {p.base_url}
                  </span>
                </span>
                <span className="text-[10px] font-semibold uppercase tracking-wide text-slate-500 bg-slate-100 rounded-full px-2 py-0.5">
                  {p.es_local
                    ? t('settings.ext.providerLocalTag')
                    : t('settings.ext.providerRemoteTag')}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      {/* ─── Clave ────────────────────────────────────────────────────── */}
      {requiereClave && (
        <div>
          <p className="text-xs font-medium text-slate-700 mb-2">
            {t('settings.ext.keyHeading')}
          </p>
          {clave?.disponible && (
            <p className="text-[11px] text-slate-500 leading-relaxed mb-3">
              {t('settings.ext.keyHint')}
            </p>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="password"
              value={textoClave}
              onChange={(e) => setTextoClave(e.target.value)}
              placeholder={t('settings.ext.keyPlaceholder')}
              aria-label={t('settings.ext.keyHeading')}
              autoComplete="off"
              className="flex-1 min-w-[12rem] rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-pharma-500 focus:outline-none"
            />
            <button
              type="button"
              onClick={() => void guardarClave()}
              disabled={ocupado || textoClave.trim() === ''}
              className="btn-secondary"
            >
              {t('settings.ext.keySave')}
            </button>
            {clave?.configurada && (
              <button
                type="button"
                onClick={() => void borrarClave()}
                disabled={ocupado}
                className="btn-ghost text-sem-error hover:bg-sem-error-bg"
              >
                {t('settings.ext.keyClear')}
              </button>
            )}
          </div>
        </div>
      )}

      {!requiereClave && proveedorElegido && (
        <p className="text-[11px] text-slate-500">{t('settings.ext.keyNotNeeded')}</p>
      )}

      {/* ─── Modelo ───────────────────────────────────────────────────── */}
      <div>
        <p className="text-xs font-medium text-slate-700 mb-3">
          {t('settings.ext.modelHeading')}
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={modeloElegido}
            onChange={(e) => setModeloElegido(e.target.value)}
            aria-label={t('settings.ext.modelHeading')}
            disabled={listaModelos.length === 0}
            className="flex-1 min-w-[12rem] rounded-md border border-slate-300 bg-white px-3 py-2 text-sm focus:border-pharma-500 focus:outline-none disabled:bg-slate-50 disabled:text-slate-400"
          >
            {listaModelos.length === 0 ? (
              <option value="">{t('settings.ext.modelNone')}</option>
            ) : (
              listaModelos.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))
            )}
          </select>
          <button
            type="button"
            onClick={() => void guardarModelo()}
            disabled={ocupado || listaModelos.length === 0}
            className="btn-secondary"
          >
            {t('settings.ext.modelSave')}
          </button>
        </div>
      </div>

      {/* ─── Probar conexión ──────────────────────────────────────────── */}
      <div>
        <p className="text-xs font-medium text-slate-700 mb-3">
          {t('settings.ext.testHeading')}
        </p>
        <button
          type="button"
          onClick={() => void probarConexion()}
          disabled={ocupado || !elegido}
          className="btn-secondary"
        >
          {t('settings.ext.testButton')}
        </button>
      </div>

      {mensaje && (
        <p
          role="status"
          className={`text-xs rounded px-3 py-2 border ${
            mensaje.estado === 'ok'
              ? 'text-pharma-700 bg-pharma-50 border-pharma-200'
              : mensaje.estado === 'aviso'
                ? 'text-sem-warning bg-sem-warning-bg border-sem-warning-border'
                : 'text-sem-error bg-sem-error-bg border-sem-error-border'
          }`}
        >
          {mensaje.texto}
        </p>
      )}
    </div>
  );
}
