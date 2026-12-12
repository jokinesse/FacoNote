import React from 'react';
import type { CoilArticleChoice, CoilRow } from '../api/types';

// Choix du code article D365 (AR) d'une ligne de bobine, commun au tableau de ① et à l'étape ③.
// Rien n'est calculé ici : les codes possibles, le code par défaut (is_default) et le refus d'un
// choix (d365_article_error) viennent de la réponse coil-summary du backend.
// Le code affiché est celui de la commande (le choix gardé), pas celui d'une réponse en retard.

export const choiceFor = (choices: CoilArticleChoice[], material: string, width: number) =>
  choices.find((c) => c.material === material && c.width === width);

interface Props {
  row: CoilRow;
  choices: CoilArticleChoice[];
  // article = null : retour au code par défaut (le choix est retiré de la commande)
  onChoose: (material: string, width: number, article: string | null) => void;
  idPrefix: string;
}

export const CoilArticleSelect: React.FC<Props> = ({ row, choices, onChoose, idPrefix }) => {
  const options = row.d365_articles ?? [];
  const error = row.d365_article_error ?? null;
  const errorLine = error ? (
    <span role="alert" className="text-[11px] leading-tight text-rose-700 font-sans">
      {error}
    </span>
  ) : null;

  if (options.length === 0) {
    return (
      <div className="flex flex-col gap-0.5 font-sans">
        <span className="text-[11px] text-slate-400">pas de code D365</span>
        {errorLine}
        {choiceFor(choices, row.material, row.width) && (
          <button
            type="button"
            onClick={() => onChoose(row.material, row.width, null)}
            className="self-start text-[11px] text-faco-blue hover:underline cursor-pointer"
          >
            retirer le choix
          </button>
        )}
      </div>
    );
  }

  const defaultOption = options.find((o) => o.is_default) ?? options[0];
  const chosen = choiceFor(choices, row.material, row.width)?.article;
  const value = chosen ?? defaultOption.article;
  const known = options.some((o) => o.article === value);
  const changed = value !== defaultOption.article;
  const id = `${idPrefix}-${row.material.replace(/\W+/g, '_')}-${row.width}`;
  const label = (article: string, supplier: string | null, isDefault: boolean) =>
    `${article}${supplier ? ` (${supplier})` : ''}${options.length > 1 && isDefault ? ' · par défaut' : ''}`;

  return (
    <div className="flex flex-col gap-0.5 font-sans">
      <div className="flex items-center gap-1.5">
        <select
          id={id}
          aria-label={`Article D365, bobine ${row.width} mm ${row.material}`}
          aria-invalid={error ? true : undefined}
          value={value}
          onChange={(e) => {
            const picked = options.find((o) => o.article === e.target.value);
            onChoose(row.material, row.width, !picked || picked.is_default ? null : picked.article);
          }}
          className={`faco-input font-mono text-[11px] rounded-md border px-1.5 py-1 bg-white cursor-pointer focus:outline-none focus:border-faco-blue ${
            error ? 'border-rose-400 text-rose-700' : changed ? 'border-amber-400 bg-amber-50 text-amber-900 font-semibold' : 'border-slate-300 text-slate-700'
          }`}
        >
          {!known && <option value={value}>{value} (inconnu)</option>}
          {options.map((o) => (
            <option key={o.article} value={o.article}>
              {label(o.article, o.label, o.is_default)}
            </option>
          ))}
        </select>
        {changed && (
          <button
            type="button"
            onClick={() => onChoose(row.material, row.width, null)}
            title={`Revenir au code par défaut ${defaultOption.article}`}
            className="text-[11px] text-faco-blue hover:underline cursor-pointer whitespace-nowrap"
          >
            code par défaut
          </button>
        )}
      </div>
      {errorLine}
    </div>
  );
};
