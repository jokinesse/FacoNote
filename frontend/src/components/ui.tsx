import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { AlertTriangle, Camera, CheckCircle2, Layers, Trash2, X, type LucideIcon } from 'lucide-react';
import { materialColor, materialFamily } from '../utils/materialColor';

// Éléments communs à tout le site, pour que les actions se comportent partout pareil :
// - confirmation de suppression (fenêtre Oui / Non) et message après suppression,
// - bouton poubelle,
// - badge « même dév / même largeur dans plusieurs matières ».

type NoticeKind = 'success' | 'error' | 'warning';

interface UiContextValue {
  confirmDelete: (what: string) => Promise<boolean>;
  notify: (message: string, kind?: NoticeKind) => void;
}

const UiContext = createContext<UiContextValue | null>(null);

export const UiProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [pending, setPending] = useState<{ what: string; resolve: (ok: boolean) => void } | null>(null);
  const [toast, setToast] = useState<{ id: number; kind: NoticeKind; message: string } | null>(null);
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const confirmDelete = useCallback(
    (what: string) => new Promise<boolean>((resolve) => setPending({ what, resolve })),
    []
  );

  const notify = useCallback((message: string, kind: NoticeKind = 'success') => {
    if (toastTimer.current) clearTimeout(toastTimer.current);
    setToast({ id: Date.now(), kind, message });
    toastTimer.current = setTimeout(() => setToast(null), 4000);
  }, []);

  const answer = useCallback(
    (ok: boolean) => {
      if (!pending) return;
      pending.resolve(ok);
      setPending(null);
    },
    [pending]
  );

  // Tant que la fenêtre est ouverte, elle capte le clavier (sinon la calculette
  // d'atelier ou d'autres raccourcis réagiraient aussi). Entrée = Oui, Échap = Non.
  useEffect(() => {
    if (!pending) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Tab') return;
      e.stopPropagation();
      if (e.key === 'Enter') {
        e.preventDefault();
        const focused = document.activeElement as HTMLElement | null;
        answer(focused?.dataset.confirm !== 'no');
      } else if (e.key === 'Escape') {
        e.preventDefault();
        answer(false);
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [pending, answer]);

  return (
    <UiContext.Provider value={{ confirmDelete, notify }}>
      {children}

      {pending && (
        <div
          className="fixed inset-0 z-[300] bg-slate-900/40 flex items-center justify-center p-4"
          onClick={() => answer(false)}
        >
          <div
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="confirm-title"
            className="bg-white rounded-xl border border-slate-200 shadow-xl w-full max-w-sm p-5 space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start gap-3">
              <div className="p-2 rounded-full bg-rose-50 text-rose-600 shrink-0">
                <Trash2 className="w-4 h-4" />
              </div>
              <div className="space-y-1">
                <h2 id="confirm-title" className="text-sm font-bold text-faco-text">
                  Confirmer la suppression
                </h2>
                <p className="text-xs text-slate-600">
                  Supprimer <strong className="text-faco-text">{pending.what}</strong> ?
                </p>
                <p className="text-[11px] text-slate-400">Cette action est irréversible.</p>
              </div>
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                data-confirm="no"
                onClick={() => answer(false)}
                className={BTN_SECONDARY}
              >
                Non, annuler
              </button>
              <button
                type="button"
                autoFocus
                onClick={() => answer(true)}
                className="px-3 py-1.5 text-xs font-bold text-white bg-rose-600 hover:bg-rose-500 rounded-lg transition-colors flex items-center gap-1 cursor-pointer"
              >
                <Trash2 className="w-3.5 h-3.5" />
                <span>Oui, supprimer</span>
              </button>
            </div>
          </div>
        </div>
      )}

      {toast && (
        <div className="no-print fixed bottom-4 left-1/2 -translate-x-1/2 z-[250] w-[calc(100%-2rem)] max-w-md">
          <Notice key={toast.id} kind={toast.kind} message={toast.message} onClose={() => setToast(null)} shadow />
        </div>
      )}
    </UiContext.Provider>
  );
};

const useUi = (): UiContextValue => {
  const ctx = useContext(UiContext);
  if (!ctx) throw new Error('UiProvider manquant');
  return ctx;
};

export const useNotify = () => useUi().notify;

// Toutes les suppressions du site passent par ici : même question, même message après.
export const useDeleteAction = () => {
  const { confirmDelete, notify } = useUi();
  return useCallback(
    async (what: string, action: () => void) => {
      if (!(await confirmDelete(what))) return false;
      action();
      notify(`Supprimé : ${what}`);
      return true;
    },
    [confirmDelete, notify]
  );
};

// Message (succès, erreur, alerte), même rendu partout.
export const Notice: React.FC<{
  kind: NoticeKind;
  message: React.ReactNode;
  onClose?: () => void;
  shadow?: boolean;
}> = ({ kind, message, onClose, shadow }) => {
  const style =
    kind === 'success'
      ? 'bg-emerald-50 border-emerald-200 text-emerald-800'
      : kind === 'warning'
      ? 'bg-amber-50 border-amber-300 text-amber-900'
      : 'bg-rose-50 border-rose-200 text-rose-800';
  const Icon = kind === 'success' ? CheckCircle2 : AlertTriangle;
  return (
    <div
      role={kind === 'success' ? 'status' : 'alert'}
      className={`px-3 py-2 rounded-lg border text-xs flex items-center justify-between gap-2 ${style} ${
        shadow ? 'shadow-lg' : ''
      }`}
    >
      <span className="flex items-center gap-2">
        <Icon className="w-4 h-4 shrink-0" />
        <span>{message}</span>
      </span>
      {onClose && (
        <button
          type="button"
          onClick={onClose}
          className="p-0.5 opacity-60 hover:opacity-100 cursor-pointer"
          aria-label="Fermer le message"
        >
          <X className="w-3.5 h-3.5" />
        </button>
      )}
    </div>
  );
};

// Bouton poubelle des lignes de tableau et d'historique.
export const DeleteButton: React.FC<{ title: string; onClick: () => void }> = ({ title, onClick }) => (
  <button
    type="button"
    onClick={onClick}
    className="p-1 text-slate-400 hover:text-rose-600 hover:bg-rose-50 rounded transition-colors cursor-pointer"
    title={title}
    aria-label={title}
  >
    <Trash2 className="w-3.5 h-3.5" />
  </button>
);

// Alerte « même dév / même largeur présente dans plusieurs matières ».
export const SharedBadge: React.FC<{ label: string; materials: string[] }> = ({ label, materials }) => (
  <span
    className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold font-sans bg-amber-100 text-amber-900 border border-amber-300"
    title={materials.length > 0 ? `Aussi en : ${materials.join(', ')}` : 'Présent dans plusieurs matières'}
  >
    <Layers className="w-3 h-3 text-amber-600 shrink-0" />
    <span>{label}</span>
  </span>
);

// Bouton d'analyse IA (croquis, photo, PDF) : même libellé, même style dans le Calculateur et l'Optimiseur.
// Placé en dernier dans la barre du haut de la première carte de chaque onglet.
export const AiScanButton: React.FC<{ onClick: () => void }> = ({ onClick }) => (
  <button
    type="button"
    onClick={onClick}
    className="px-3 py-1.5 bg-slate-50 hover:bg-slate-100 text-faco-blue font-semibold rounded-lg text-xs flex items-center gap-1.5 border border-slate-200 transition-colors cursor-pointer"
    title="Scanner un croquis, une photo ou un plan PDF avec l'IA"
  >
    <Camera className="w-3.5 h-3.5 text-faco-sky" />
    <span>Scanner</span>
  </button>
);

// Classes communes
export const BTN_SECONDARY =
  'px-2.5 py-1.5 text-xs font-medium text-slate-600 bg-white hover:bg-slate-100 disabled:opacity-40 border border-slate-200 rounded-lg transition-colors flex items-center gap-1 cursor-pointer';
export const BTN_DANGER =
  'px-2.5 py-1.5 text-xs font-medium text-rose-700 bg-rose-50 hover:bg-rose-100 disabled:opacity-40 border border-rose-200 rounded-lg transition-colors flex items-center gap-1 cursor-pointer';
// Ligne de tableau dont le dév / la largeur existe dans plusieurs matières
export const ROW_SHARED = 'bg-amber-50/30 hover:bg-amber-50/60';
export const CELL_SHARED_EDGE = 'shadow-[inset_4px_0_0_#fbbf24]';

// Boutons de filtre par matière précise (ex : Zinc Naturel 0.7 et Zinc ATZ 0.7 séparés).
// Les totaux affichés viennent du backend.
export interface MaterialFilterItem {
  material: string;
  family: string;
  lengthM: number;
  count: number;
}

export const MaterialFilterButtons: React.FC<{
  items: MaterialFilterItem[];
  selected: string;
  onSelect: (material: string) => void;
}> = ({ items, selected, onSelect }) => (
  <>
    {items.map((m) => {
      const isActive = selected === m.material;
      const color = materialColor(m.material);
      return (
        <button
          key={m.material}
          type="button"
          onClick={() => onSelect(isActive ? 'ALL' : m.material)}
          className={`px-2.5 py-1 rounded-md text-xs font-semibold border transition-all cursor-pointer inline-flex items-center gap-1.5 ${
            isActive ? 'text-white shadow-2xs' : 'bg-white text-faco-text border-slate-300 hover:bg-slate-50'
          }`}
          style={isActive ? { backgroundColor: color, borderColor: color } : undefined}
          title={`Afficher seulement ${m.material}`}
        >
          {!isActive && <MaterialDot material={m.material} />}
          {m.material} ({m.lengthM.toFixed(1)}m · {m.count} pcs)
        </button>
      );
    })}
  </>
);

// Chiffres clés sur une seule bande (même rendu dans Saisir et Découper). Valeurs déjà calculées par le backend.
export interface KpiItem {
  label: string;
  value: string;
  unit?: string;
  sub?: string;
  tone?: 'blue' | 'dark' | 'green' | 'orange' | 'muted';
}
const KPI_TONE: Record<NonNullable<KpiItem['tone']>, string> = {
  blue: 'text-faco-blue',
  dark: 'text-faco-text',
  green: 'text-emerald-700',
  orange: 'text-faco-orange',
  muted: 'text-slate-600',
};
export const KpiStrip: React.FC<{ items: KpiItem[] }> = ({ items }) => (
  <div
    className={`bg-white border border-slate-200 rounded-xl shadow-xs grid grid-cols-2 ${
      items.length >= 4 ? 'lg:grid-cols-4' : 'lg:grid-cols-3'
    } divide-x divide-slate-100`}
  >
    {items.map((k) => (
      <div key={k.label} className="px-4 py-3 min-w-0">
        <div className="text-[10px] uppercase font-bold text-slate-500 tracking-wider">{k.label}</div>
        <div className="mt-0.5 font-mono">
          <span className={`text-xl font-bold ${KPI_TONE[k.tone ?? 'dark']}`}>{k.value}</span>
          {k.unit && <span className="text-xs text-slate-500"> {k.unit}</span>}
        </div>
        {k.sub && <div className="text-[11px] font-mono text-slate-500 truncate">{k.sub}</div>}
      </div>
    ))}
  </div>
);

// Titre de carte : même rendu partout (icône dans un carré bleu clair, texte un peu plus marqué).
export const CardTitle: React.FC<{ icon: LucideIcon; children: React.ReactNode; as?: 'h2' | 'h3' | 'span' }> = ({
  icon: Icon,
  children,
  as: Tag = 'h2',
}) => (
  <span className="flex items-center gap-2.5 min-w-0">
    <span className="w-7 h-7 rounded-lg bg-faco-blue-50 text-faco-blue flex items-center justify-center shrink-0">
      <Icon className="w-4 h-4" aria-hidden="true" />
    </span>
    <Tag className="text-[15px] font-bold text-faco-text leading-tight">{children}</Tag>
  </span>
);

// Pastille de couleur propre à la matière (même teinte partout sur le site)
export const MaterialDot: React.FC<{ material: string; className?: string }> = ({ material, className = '' }) => (
  <span
    aria-hidden="true"
    className={`inline-block w-2.5 h-2.5 rounded-full shrink-0 ring-1 ring-black/10 ${className}`}
    style={{ backgroundColor: materialColor(material) }}
  />
);

// Badge matière : étiquette ALU / ZINC dans la couleur de la matière, puis le nom
export const MaterialBadge: React.FC<{ material: string; muted?: boolean }> = ({ material, muted = false }) => {
  if (muted) {
    return (
      <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded text-[10px] font-sans text-slate-400 bg-slate-50 border border-slate-200">
        <span className="w-1.5 h-1.5 rounded-full bg-slate-300 shrink-0"></span>
        <span className="truncate max-w-[140px]">{material}</span>
      </span>
    );
  }
  const family = materialFamily(material);
  const name = family ? material.replace(family === 'ALU' ? /^Alu\s*/i : /^Zinc\s*/i, '') : material;
  return (
    <span
      className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-[11px] font-sans font-medium border bg-white text-faco-text border-slate-200 shadow-2xs"
      title={material}
    >
      {family ? (
        <span
          className="px-1.5 rounded text-[9px] font-black text-white tracking-wider"
          style={{ backgroundColor: materialColor(material) }}
        >
          {family}
        </span>
      ) : (
        <MaterialDot material={material} />
      )}
      <span className="truncate max-w-[150px] font-bold">{name}</span>
    </span>
  );
};

// Boîte « Le tableau des bobines n'est pas vide » (passage à la découpe ou envoi) : 3 choix.
// Vider = action par défaut (focus, Entrée) ; Tab passe à Ajouter puis Annuler ; Échap = Annuler.
// Capte le clavier tant qu'elle est ouverte, comme « Confirmer la suppression ».
export type CoilsChoice = 'clear' | 'add' | 'cancel';

export const CoilsChoiceDialog: React.FC<{
  lines: number; // lignes bobine ou chute saisies (compte de lignes, pas un calcul)
  materials: string[]; // matières lues dans la réponse coil-summary du backend
  onChoose: (choice: CoilsChoice) => void;
}> = ({ lines, materials, onChoose }) => {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Tab') return;
      e.stopPropagation();
      if (e.key === 'Enter') {
        e.preventDefault();
        const focused = document.activeElement as HTMLElement | null;
        const choice = focused?.dataset.choice as CoilsChoice | undefined;
        onChoose(choice ?? 'clear');
      } else if (e.key === 'Escape') {
        e.preventDefault();
        onChoose('cancel');
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [onChoose]);

  return (
    <div className="fixed inset-0 z-[300] bg-slate-900/40 flex items-center justify-center p-4" onClick={() => onChoose('cancel')}>
      <div
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="coils-choice-title"
        className="bg-white rounded-xl border border-slate-200 shadow-xl w-full max-w-md p-5 space-y-4"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start gap-3">
          <div className="p-2 rounded-full bg-amber-50 text-amber-700 shrink-0">
            <Layers className="w-4 h-4" />
          </div>
          <div className="space-y-1.5">
            <h2 id="coils-choice-title" className="text-sm font-bold text-faco-text">
              Le tableau des bobines n'est pas vide
            </h2>
            <p className="text-xs text-slate-600">
              <strong className="text-faco-text">
                {lines} {lines > 1 ? 'lignes bobine ou chute saisies' : 'ligne bobine ou chute saisie'} à la main
              </strong>
              {materials.length > 0 && <> ({materials.join(', ')})</>}. La découpe prévoit aussi des bobines et des
              chutes.
            </p>
            <p className="text-[11px] text-slate-500">
              Vider : seules les bobines et chutes de la découpe partent (Ctrl+Z remet les lignes). Ajouter : les
              lignes saisies partent avec celles de la découpe (même matière et même largeur = une seule ligne,
              additionnée).
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-choice="clear"
            autoFocus
            onClick={() => onChoose('clear')}
            className="px-3 py-1.5 text-xs font-bold text-white bg-faco-blue hover:bg-faco-blue-dark rounded-lg transition-colors cursor-pointer"
          >
            Vider les bobines
          </button>
          <button type="button" data-choice="add" onClick={() => onChoose('add')} className={BTN_SECONDARY}>
            Ajouter à la découpe
          </button>
          <button type="button" data-choice="cancel" onClick={() => onChoose('cancel')} className={BTN_SECONDARY}>
            Annuler (Échap)
          </button>
        </div>
      </div>
    </div>
  );
};

// Envoi depuis ① sans aucune ligne bobine ou chute : Envoyer (par défaut, Entrée), Découper, ou Annuler (Échap)
export type NoCoilsChoice = 'send' | 'cut' | 'cancel';
// cutDone : une découpe valable existe (ses bobines ne partent pas depuis ①)
export const NoCoilsDialog: React.FC<{ cutDone?: boolean; onChoose: (choice: NoCoilsChoice) => void }> = ({
  cutDone = false,
  onChoose,
}) => {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Tab') return;
      e.stopPropagation();
      if (e.key === 'Enter') {
        e.preventDefault();
        const focused = document.activeElement as HTMLElement | null;
        const choice = focused?.dataset.choice as NoCoilsChoice | undefined;
        onChoose(choice ?? 'send');
      } else if (e.key === 'Escape') {
        e.preventDefault();
        onChoose('cancel');
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [onChoose]);

  return (
    <div className="fixed inset-0 z-[300] bg-slate-900/40 flex items-center justify-center p-4" onClick={() => onChoose('cancel')}>
      <div
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="no-coils-title"
        className="bg-white rounded-xl border border-slate-200 shadow-xl w-full max-w-md p-5 space-y-4"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start gap-3">
          <div className="p-2 rounded-full bg-amber-50 text-amber-700 shrink-0">
            <Layers className="w-4 h-4" />
          </div>
          <div className="space-y-1.5">
            <h2 id="no-coils-title" className="text-sm font-bold text-faco-text">
              Aucune bobine dans la commande
            </h2>
            <p className="text-xs text-slate-600">
              {cutDone
                ? 'Seules les pièces partent vers D365 (DEV) : les bobines découpées ne partiront pas, elles partent seulement depuis ③ Envoyer.'
                : "Seules les pièces partent vers D365 (DEV). Pour les bobines, passez par ② Découper ou saisissez-les dans l'onglet Bobine."}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-choice="send"
            autoFocus
            onClick={() => onChoose('send')}
            className="px-3 py-1.5 text-xs font-bold text-white bg-faco-blue hover:bg-faco-blue-dark rounded-lg transition-colors cursor-pointer"
          >
            Envoyer les pièces
          </button>
          <button type="button" data-choice="cut" onClick={() => onChoose('cut')} className={BTN_SECONDARY}>
            Découper
          </button>
          <button type="button" data-choice="cancel" onClick={() => onChoose('cancel')} className={BTN_SECONDARY}>
            Annuler (Échap)
          </button>
        </div>
      </div>
    </div>
  );
};

// Envoi depuis ① avec des lignes bobine ou chute mais aucune pièce : confirmer que c'est voulu.
// Envoyer les bobines (par défaut, Entrée) ou Annuler (Échap).
export type NoPiecesChoice = 'send' | 'cancel';
export const NoPiecesDialog: React.FC<{ onChoose: (choice: NoPiecesChoice) => void }> = ({ onChoose }) => {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Tab') return;
      e.stopPropagation();
      if (e.key === 'Enter') {
        e.preventDefault();
        const focused = document.activeElement as HTMLElement | null;
        const choice = focused?.dataset.choice as NoPiecesChoice | undefined;
        onChoose(choice ?? 'send');
      } else if (e.key === 'Escape') {
        e.preventDefault();
        onChoose('cancel');
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [onChoose]);

  return (
    <div className="fixed inset-0 z-[300] bg-slate-900/40 flex items-center justify-center p-4" onClick={() => onChoose('cancel')}>
      <div
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="no-pieces-title"
        className="bg-white rounded-xl border border-slate-200 shadow-xl w-full max-w-md p-5 space-y-4"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start gap-3">
          <div className="p-2 rounded-full bg-amber-50 text-amber-700 shrink-0">
            <AlertTriangle className="w-4 h-4" />
          </div>
          <div className="space-y-1.5">
            <h2 id="no-pieces-title" className="text-sm font-bold text-faco-text">
              Aucune pièce dans la commande
            </h2>
            <p className="text-xs text-slate-600">
              Seules les bobines et chutes saisies partiront vers D365, sans aucun DEV. Est-ce voulu ?
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-choice="send"
            autoFocus
            onClick={() => onChoose('send')}
            className="px-3 py-1.5 text-xs font-bold text-white bg-faco-blue hover:bg-faco-blue-dark rounded-lg transition-colors cursor-pointer"
          >
            Envoyer les bobines
          </button>
          <button type="button" data-choice="cancel" onClick={() => onChoose('cancel')} className={BTN_SECONDARY}>
            Annuler (Échap)
          </button>
        </div>
      </div>
    </div>
  );
};
