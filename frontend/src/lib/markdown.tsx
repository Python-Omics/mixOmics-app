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

import { Fragment, type ReactNode } from 'react';

/**
 * Markdown del LLM → React.
 *
 * El modelo escribe markdown (encabezados `###`, negritas `**`, viñetas
 * `-`) y en la interfaz eso se ve crudo si no se convierte. Es el mismo
 * problema que en el PDF, resuelto con las primitivas de React.
 *
 * Sin dependencias: el repo no tiene librería de markdown y no hace falta
 * una para cuatro primitivas.
 *
 * **Seguro por construcción**: se construye nodos de React, nunca HTML en
 * crudo. Un `<script>` del modelo se muestra como texto.
 */

const RE_ENCABEZADO = /^(#{1,6})\s+(.*)$/;
const RE_VINETA = /^\s*[-*]\s+(.*)$/;
//: Los tres tipos de marca en línea, con su grupo de captura.
const RE_EN_LINEA = /(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)/g;

/**
 * Convierte el markdown en línea a nodos de React.
 *
 * @param texto Texto ya escapado por React (nunca HTML en crudo).
 */
function enLinea(texto: string): ReactNode[] {
  return texto
    .split(RE_EN_LINEA)
    .filter((parte) => parte !== '')
    .map((parte, indice) => {
      if (parte.startsWith('**') && parte.endsWith('**')) {
        return <strong key={indice}>{parte.slice(2, -2)}</strong>;
      }
      if (parte.startsWith('*') && parte.endsWith('*')) {
        return <em key={indice}>{parte.slice(1, -1)}</em>;
      }
      if (parte.startsWith('`') && parte.endsWith('`')) {
        return (
          <code
            key={indice}
            className="font-mono text-[0.9em] bg-slate-100 text-slate-800 px-1 py-0.5 rounded"
          >
            {parte.slice(1, -1)}
          </code>
        );
      }
      return <Fragment key={indice}>{parte}</Fragment>;
    });
}

/**
 * Pinta el markdown de un texto del modelo.
 *
 * @param texto El texto crudo del LLM.
 * @param className Clases del contenedor.
 */
export function Markdown({
  text,
  className,
}: {
  text: string;
  className?: string;
}) {
  const bloques: ReactNode[] = [];
  let clave = 0;
  let vinetas: ReactNode[] = [];

  const cerrarVinetas = () => {
    if (vinetas.length === 0) return;
    bloques.push(
      <ul key={`ul-${clave++}`} className="list-disc pl-5 space-y-0.5 my-1">
        {vinetas}
      </ul>,
    );
    vinetas = [];
  };

  for (const linea of String(text).split('\n')) {
    const encabezado = RE_ENCABEZADO.exec(linea);
    if (encabezado) {
      cerrarVinetas();
      const nivel = Math.min(encabezado[1].length, 4);
      const Etiqueta = nivel <= 2 ? 'h3' : 'h4';
      bloques.push(
        <Etiqueta
          key={`h-${clave++}`}
          className={
            nivel <= 2
              ? 'text-sm font-semibold text-pharma-700 mt-3 mb-1'
              : 'text-xs font-semibold text-pharma-700 mt-2 mb-0.5'
          }
        >
          {enLinea(encabezado[2])}
        </Etiqueta>,
      );
      continue;
    }

    const vineta = RE_VINETA.exec(linea);
    if (vineta) {
      vinetas.push(
        <li key={`li-${clave++}`} className="text-sm text-slate-700">
          {enLinea(vineta[1])}
        </li>,
      );
      continue;
    }

    if (!linea.trim()) {
      cerrarVinetas();
      continue;
    }

    cerrarVinetas();
    bloques.push(
      <p key={`p-${clave++}`} className="text-sm text-slate-700 leading-relaxed">
        {enLinea(linea)}
      </p>,
    );
  }
  cerrarVinetas();

  return <div className={className}>{bloques}</div>;
}
