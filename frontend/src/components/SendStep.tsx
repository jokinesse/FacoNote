import React from 'react';
import { Download, Send } from 'lucide-react';
import { D365_ORDER_RE } from '../utils/d365Bridge';
import { StepIntro } from './Header';
import type { CoilArticleChoice, CoilRow } from '../api/types';
import { CoilArticleSelect } from './CoilArticleSelect';

// Étape 3 : envoyer la commande vers l'extension D365, puis ce qu'il reste à faire dans D365.
interface SendStepProps {
  orderNumber: string;
  onOrderChange: (value: string) => void;
  inputRef: React.RefObject<HTMLInputElement | null>;
  pieceLines: number;
  coilLines: number;
  coilCount: number; // comptes du backend
  chuteCount: number;
  isSending: boolean;
  onSend: () => void;
  onBack: () => void;
  coilSource?: 'cut' | 'both'; // bobines et chutes comptées : de la découpe, ou découpe + lignes saisies
  coilsPending?: boolean; // bobines saisies et découpe : la question est posée au clic sur Envoyer
  manualWithoutCoils?: boolean; // pièces hors découpe en ②, mais aucune bobine saisie en ①
  cutToRedo?: boolean; // découpe perdue (F5) ou périmée : envoi bloqué
  onRedoCut?: () => void;
  // Bobines qui partent (lignes du backend, découpe comprise) avec le choix du code article D365
  coilRows?: CoilRow[];
  coilStatus?: 'none' | 'loading' | 'error' | 'ok'; // loading / error : l'envoi attend le tableau à jour
  coilError?: string | null;
  onRetryCoils?: () => void;
  coilArticles?: CoilArticleChoice[];
  onCoilArticleChange?: (material: string, width: number, article: string | null) => void;
  children?: React.ReactNode; // message de retour de l'extension
}

const plural = (n: number, one: string, many: string) => `${n} ${n > 1 ? many : one}`;

export const SendStep: React.FC<SendStepProps> = ({
  orderNumber,
  onOrderChange,
  inputRef,
  pieceLines,
  coilLines,
  coilCount,
  chuteCount,
  isSending,
  onSend,
  onBack,
  coilSource,
  coilsPending = false,
  cutToRedo = false,
  manualWithoutCoils = false,
  onRedoCut,
  coilRows = [],
  coilStatus = 'none',
  coilError = null,
  onRetryCoils,
  coilArticles = [],
  onCoilArticleChange,
  children,
}) => {
  const isEmpty = pieceLines === 0 && coilLines === 0;
  const invalid = orderNumber !== '' && !D365_ORDER_RE.test(orderNumber);
  return (
    <div className="space-y-4">
      <StepIntro
        step={3}
        title="Envoyer vers D365"
        hint="Indiquez le n° de la commande D365 et envoyez. Le pré-remplissage se fait ensuite dans D365."
      />

      <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)] gap-4 items-start">
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-xs space-y-4">
          <div>
            <label htmlFor="send-order" className="block text-xs font-semibold text-slate-600 mb-1">
              N° de commande D365
            </label>
            <input
              id="send-order"
              ref={inputRef}
              type="text"
              value={orderNumber}
              onChange={(e) => onOrderChange(e.target.value.toUpperCase().replace(/\s+/g, ''))}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  onSend();
                }
              }}
              placeholder="CC26000000000"
              maxLength={13}
              aria-invalid={invalid}
              className={`faco-input w-full max-w-xs bg-white border-2 rounded-lg px-3 py-2 text-lg font-mono font-bold focus:outline-none ${
                invalid ? 'border-rose-400' : 'border-slate-300 focus:border-faco-blue'
              }`}
            />
            <p className={`text-xs mt-1 ${invalid ? 'text-rose-600' : 'text-slate-400'}`}>
              CC suivi de 11 chiffres
            </p>
          </div>

          <div className="text-sm text-slate-700">
            {isEmpty ? (
              <span className="text-slate-400">La commande est vide : revenez à l'étape 1 pour la saisir.</span>
            ) : (
              <>
                À envoyer : <strong>{plural(pieceLines, 'ligne pièce', 'lignes pièce')}</strong>
                {coilCount + chuteCount > 0 && (
                  <>
                    {' '}et{' '}
                    <strong>
                      {[
                        coilCount > 0 ? plural(coilCount, 'bobine', 'bobines') : '',
                        chuteCount > 0 ? plural(chuteCount, 'chute', 'chutes') : '',
                      ]
                        .filter(Boolean)
                        .join(' + ')}
                      {coilSource === 'both' ? ' (découpe + saisies)' : coilSource === 'cut' ? ' (découpe)' : ''}
                    </strong>
                  </>
                )}
                {coilsPending && (
                  <>
                    {' '}et <strong>les bobines</strong> (découpe et lignes saisies : à choisir à l'envoi)
                  </>
                )}
                .
              </>
            )}
          </div>

          {!isEmpty && coilStatus !== 'none' && (coilRows.length > 0 || coilStatus === 'error' || coilStatus === 'loading') && onCoilArticleChange && (
            <div className="space-y-1.5">
              <h2 className="text-xs font-semibold text-slate-600">
                {coilsPending ? 'Bobines de la découpe seule · article D365' : 'Bobines · article D365'}
              </h2>
              {coilsPending && (
                <p className="text-[11px] text-slate-600">
                  Vos bobines saisies à l'étape ① ne sont pas dans cette liste : la question est posée au clic sur Envoyer.
                </p>
              )}
              {coilRows.length > 0 && (
              <ul className="divide-y divide-slate-100 border border-slate-200 rounded-lg">
                {coilRows.map((row) => (
                  <li key={`${row.material}-${row.width}`} className="px-3 py-1.5 flex flex-wrap items-start gap-x-4 gap-y-1">
                    <span className="text-xs text-slate-700 w-72 shrink-0 pt-1">
                      <strong>{row.material}</strong> · {row.width} mm · {row.length_m.toFixed(2)} m
                    </span>
                    <CoilArticleSelect row={row} choices={coilArticles} onChoose={onCoilArticleChange} idPrefix="envoi-article" />
                  </li>
                ))}
              </ul>
              )}
              {coilStatus === 'loading' && <p className="text-[11px] text-slate-500">Calcul des bobines en cours…</p>}
              {coilStatus === 'error' && (
                <p role="alert" className="text-[11px] text-rose-700 flex flex-wrap items-center gap-2">
                  <span>Calcul des bobines impossible ({coilError}). L'envoi reste bloqué.</span>
                  {onRetryCoils && (
                    <button type="button" onClick={onRetryCoils} className="font-semibold text-faco-blue hover:underline cursor-pointer">
                      Réessayer
                    </button>
                  )}
                </p>
              )}
            </div>
          )}

          {manualWithoutCoils && !isEmpty && (
            <div role="status" className="px-3 py-2 rounded-lg border border-amber-300 bg-amber-50 text-amber-900 text-xs">
              <strong>Pièces hors découpe sans bobine</strong> : aucune bobine n'est saisie à la main en ① pour elles.
            </div>
          )}

          {cutToRedo && !isEmpty && (
            <div role="alert" className="px-3 py-2 rounded-lg border border-amber-300 bg-amber-50 text-amber-900 text-xs flex flex-wrap items-center gap-2">
              <span>
                <strong>Découpe à refaire</strong> : elle n'est plus à jour (page rechargée ou pièces changées).
                L'envoi reprend après une nouvelle découpe.
              </span>
              {onRedoCut && (
                <button
                  type="button"
                  onClick={onRedoCut}
                  className="px-2.5 py-1 font-semibold text-white bg-faco-blue hover:bg-faco-blue-dark rounded-md cursor-pointer"
                >
                  ② Refaire la découpe
                </button>
              )}
            </div>
          )}

          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={onSend}
              disabled={isSending || isEmpty || cutToRedo || coilStatus === 'loading' || coilStatus === 'error'}
              className="px-5 py-2.5 bg-faco-blue hover:bg-faco-blue-dark disabled:opacity-40 text-white font-semibold rounded-lg text-sm flex items-center gap-2 shadow-xs cursor-pointer"
            >
              <Send className="w-4 h-4" />
              <span>{isSending ? 'Envoi…' : 'Envoyer vers D365'}</span>
            </button>
            <button
              type="button"
              onClick={onBack}
              className="px-3 py-2 text-sm text-slate-600 hover:text-faco-blue cursor-pointer"
            >
              ← Revenir à la saisie
            </button>
          </div>

          {children}
        </div>

        <div className="space-y-3">
        <div className="bg-faco-blue-50 border border-faco-blue-200 rounded-xl p-5 text-sm text-slate-700">
          <h2 className="font-bold text-faco-blue mb-2">Ensuite, dans D365</h2>
          <ol className="list-decimal pl-5 space-y-1.5">
            <li>Ouvrez la commande, en mode Modifier.</li>
            <li>
              Dans le panneau Façonote, cliquez sur <strong>Pré-remplir</strong>, matière par matière.
            </li>
            <li>Pour les bobines : ouvrez la Nomenclature, puis <strong>Pré-remplir les bobines</strong>.</li>
            <li>Vérifiez, puis enregistrez dans D365.</li>
          </ol>
          <p className="text-xs text-slate-500 mt-3">
            Renvoyer une commande corrigée remplace la précédente dans l'extension.
          </p>
        </div>
        {/* Lien unique de l'extension (chauve.click/ext suit toujours la dernière version) */}
        <a
          href="https://chauve.click/ext"
          className="w-full px-4 py-2.5 bg-faco-blue hover:bg-faco-blue-dark text-white font-semibold rounded-lg text-sm flex items-center justify-center gap-2 shadow-xs"
        >
          <Download className="w-4 h-4" />
          <span>Télécharger l'extension D365</span>
        </a>
        </div>
      </div>
    </div>
  );
};
