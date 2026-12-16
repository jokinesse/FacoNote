import React, { useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { ChevronDown, Info } from 'lucide-react';
import { optimizerApi, MaterialChoice, ReferenceResponse } from '../api';

// Choix d'une matière : type de façonnage, puis matière de la liste du type, puis épaisseur.
// Le backend seul fabrique et vérifie la clé de groupe (route material-choice) : ici on la reçoit, on ne la compose jamais.

// Réponses déjà reçues (le backend répond toujours la même chose pour un même texte)
const choiceCache = new Map<string, MaterialChoice>();

// Clé ou texte libre -> choix complet (type, matière D365, épaisseur, métal). Rejette avec le message du backend (422).
export async function resolveMaterial(text: string): Promise<MaterialChoice> {
  const cached = choiceCache.get(text);
  if (cached) return cached;
  const res = await optimizerApi.materialChoice({ material: text });
  // Un texte ramené par un alias n'est pas mis en cache : « ramené à » doit se redire à chaque saisie
  if (res.data.resolved_from === undefined) choiceCache.set(text, res.data);
  return res.data;
}

interface ListRect {
  left: number;
  width: number;
  top?: number;
  bottom?: number;
}

// Place d'une liste déroulante : sous son champ, ou au-dessus s'il manque de place
function listRect(field: HTMLInputElement | null): ListRect | null {
  const r = field?.getBoundingClientRect();
  if (!r) return null;
  const below = window.innerHeight - r.bottom;
  const width = Math.max(r.width, 208);
  return below < 250 && r.top > below
    ? { left: r.left, width, bottom: window.innerHeight - r.top + 2 }
    : { left: r.left, width, top: r.bottom + 2 };
}

interface Draft {
  faconnage: string;
  matiere: string;
  epaisseur: string;
}

interface MaterialPickerProps {
  reference: ReferenceResponse | null;
  /** Clé de groupe actuelle (nom officiel ou « TYPE · MATIERE · EPAISSEUR ») */
  materialKey: string;
  /** Un même métal peut correspondre à plusieurs choix de façonnage. */
  materialField?: 'material' | 'metal';
  /** Change quand la clé a enfin pu être relue (après une panne réseau) : le sélecteur la relit aussi */
  reloadKey?: string;
  onChoose: (choice: MaterialChoice) => void;
  /** Appelé après un choix accepté par le backend (ex. remettre le curseur sur DEV) */
  onCommitted?: () => void;
  /** Ligne ou lot : plus petit, sans titre */
  compact?: boolean;
  /** « + Autre matière… » : texte libre ramené à une matière connue par le backend */
  allowFree?: boolean;
  /**
   * Choix affiché mais pas encore validé par le backend : texte à montrer (« Choix à finir : épaisseur »), sinon null.
   * Tant qu'il n'est pas null, le parent bloque ce qui s'appuie sur la matière (ajout, changement, ✓).
   */
  onPendingChange?: (reason: string | null) => void;
}

const optionCls = (selected: boolean, first: boolean) =>
  `px-3 py-1.5 text-xs font-semibold transition-colors cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-faco-blue ${
    first ? '' : 'border-l border-slate-300'
  } ${selected ? 'bg-faco-blue text-white' : 'bg-white text-slate-700 hover:bg-slate-50'}`;

const fieldCls =
  'faco-input bg-slate-50 border border-slate-300 rounded-lg px-2.5 py-1 text-xs font-semibold text-faco-text focus:outline-none focus:border-faco-blue focus:bg-white';

export const MaterialPicker: React.FC<MaterialPickerProps> = ({
  reference,
  materialKey,
  materialField = 'material',
  onChoose,
  onCommitted,
  compact = false,
  allowFree = false,
  onPendingChange,
  reloadKey,
}) => {
  const uid = useId();
  const faconnages = reference?.faconnages ?? [];
  // Choix validé par le backend (celui qui s'applique) et choix affiché (brouillon, pas encore validé)
  const [current, setCurrent] = useState<MaterialChoice | null>(null);
  const [draft, setDraft] = useState<Draft>({ faconnage: 'FSM', matiere: '', epaisseur: '' });
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [freeOpen, setFreeOpen] = useState(false);
  const [freeText, setFreeText] = useState('');
  // Liste des matières : ouverte ou non, texte de filtre, ligne choisie aux flèches (-1 = aucune)
  const [listOpen, setListOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [activeIdx, setActiveIdx] = useState(-1);
  const [rect, setRect] = useState<ListRect | null>(null);
  // Liste des épaisseurs connues : ouverte ou non, ligne choisie aux flèches (-1 = aucune)
  const [epOpen, setEpOpen] = useState(false);
  const [epIdx, setEpIdx] = useState(-1);
  const [epRect, setEpRect] = useState<ListRect | null>(null);
  // Numéro du dernier choix : une réponse du backend arrivée en retard (autre numéro) est ignorée
  const seqRef = useRef(0);
  const readKeyRef = useRef<string | null>(null);
  const typeRefs = useRef<Record<string, HTMLButtonElement | null>>({});
  const matiereRef = useRef<HTMLInputElement>(null);
  const epaisseurRef = useRef<HTMLInputElement>(null);
  const freeRef = useRef<HTMLInputElement>(null);

  // La clé change (autre ligne, choix fait ailleurs) : on relit son type, sa matière et son épaisseur.
  // Clé déjà celle du choix validé (le choix vient d'être fait ici) : rien à relire.
  useEffect(() => {
    const keyChanged = readKeyRef.current !== materialKey;
    readKeyRef.current = materialKey;
    if (current && current[materialField] === materialKey) return;
    // Simple relecture après une panne : un choix commencé ou en cours d'envoi passe avant elle
    if (!keyChanged && (dirty || busy)) return;
    const seq = ++seqRef.current;
    setBusy(false);
    resolveMaterial(materialKey)
      .then((choice) => {
        if (seq !== seqRef.current) return;
        setCurrent(choice);
        setDraft({ faconnage: choice.faconnage, matiere: choice.matiere, epaisseur: choice.epaisseur });
        setDirty(false);
        setError(null);
      })
      .catch((err) => {
        if (seq !== seqRef.current) return;
        setCurrent(null);
        setError(err instanceof Error ? err.message : 'Matière illisible : choisissez le type, puis la matière.');
      });
  }, [materialKey, materialField, reloadKey]);

  const typeRef = faconnages.find((f) => f.code === draft.faconnage);
  const matieres = typeRef?.matieres ?? [];
  const typeCases = typeRef?.epaisseurs ?? [];
  // Cases : celles du type, puis les épaisseurs connues de la matière choisie (rendues par le backend)
  const knownForMatiere = matieres.includes(draft.matiere) ? typeRef?.matiere_epaisseurs?.[draft.matiere] ?? [] : [];
  const cases = [...typeCases, ...knownForMatiere.filter((k) => !typeCases.includes(k))];

  // Choix affiché = choix validé ? Sinon « à finir » : le parent bloque ce qui en dépend.
  const same =
    current !== null &&
    draft.faconnage === current.faconnage &&
    draft.matiere === current.matiere &&
    draft.epaisseur === current.epaisseur;
  const pending = dirty && !same;
  const missing: string[] = [];
  if (!matieres.includes(draft.matiere)) missing.push('matière');
  if (!draft.epaisseur.trim()) missing.push('épaisseur');
  const reason = !pending
    ? busy
      ? 'Choix en cours de validation…'
      : null
    : missing.length > 0
    ? `Choix à finir : ${missing.join(' et ')}`
    : busy
    ? 'Choix en cours de validation…'
    : 'Choix à valider : Entrée';
  const reasonRef = useRef(onPendingChange);
  reasonRef.current = onPendingChange;
  useEffect(() => {
    reasonRef.current?.(reason);
  }, [reason]);
  useEffect(() => () => {
    seqRef.current++; // Une réponse tardive ne doit pas modifier une autre ligne après annulation.
    reasonRef.current?.(null);
  }, []);

  // Toute modification du brouillon rend caduque la réponse d'un choix plus ancien
  const edit = (next: Draft) => {
    seqRef.current++;
    setBusy(false);
    setDraft(next);
    setDirty(true);
    setError(null);
    setInfo(null);
  };

  // Texte tapé -> libellé exact de la liste : égalité (sans casse), sinon un seul libellé qui contient le texte
  const matchMatiere = (text: string, list: string[]): string | null => {
    const t = text.trim().toLowerCase();
    if (!t) return null;
    const exact = list.find((m) => m.toLowerCase() === t);
    if (exact) return exact;
    const partial = list.filter((m) => m.toLowerCase().includes(t));
    return partial.length === 1 ? partial[0] : null;
  };

  // Liste filtrée par le texte tapé : libellé exact, puis début, puis contient
  const filtered = (() => {
    const q = query.trim().toLowerCase();
    if (!q) return matieres;
    const rank = (m: string) => {
      const l = m.toLowerCase();
      return l === q ? 0 : l.startsWith(q) ? 1 : l.includes(q) ? 2 : 3;
    };
    return matieres.filter((m) => rank(m) < 3).sort((a, b) => rank(a) - rank(b));
  })();

  // Épaisseur du nouveau choix : vidée au changement de type ou de matière, sauf
  // (a) même type à cases et épaisseur dans ces cases ; (b) type sans cases et une seule épaisseur connue de la matière.
  const nextEpaisseur = (code: string, matiere: string): string => {
    if (code === draft.faconnage && matiere === draft.matiere && draft.epaisseur) return draft.epaisseur;
    const t = faconnages.find((f) => f.code === code);
    const own = t?.epaisseurs ?? [];
    if (code === draft.faconnage && own.length > 0 && own.includes(draft.epaisseur)) return draft.epaisseur;
    const known = t?.matiere_epaisseurs?.[matiere] ?? [];
    if (own.length === 0 && known.length === 1) return known[0];
    return '';
  };

  const commit = async (d: Draft) => {
    if (!d.matiere) {
      matiereRef.current?.focus();
      return;
    }
    if (!d.epaisseur.trim()) {
      setError('Indiquez l’épaisseur.');
      epaisseurRef.current?.focus();
      return;
    }
    const seq = ++seqRef.current;
    setBusy(true);
    try {
      const res = await optimizerApi.materialChoice({
        faconnage: d.faconnage,
        matiere: d.matiere,
        epaisseur: d.epaisseur.trim(),
      });
      choiceCache.set(res.data.material, res.data);
      // Un choix plus récent a été fait pendant l'attente : cette réponse ne remplace rien
      if (seq !== seqRef.current) return;
      setCurrent(res.data);
      setDraft({ faconnage: res.data.faconnage, matiere: res.data.matiere, epaisseur: res.data.epaisseur });
      setDirty(false);
      setError(null);
      setInfo(null);
      setFreeOpen(false);
      onChoose(res.data);
      onCommitted?.();
    } catch (err) {
      if (seq === seqRef.current) setError(err instanceof Error ? err.message : 'Choix refusé.');
    } finally {
      if (seq === seqRef.current) setBusy(false);
    }
  };

  const closeList = () => {
    setListOpen(false);
    setActiveIdx(-1);
  };
  const measure = () => setRect(listRect(matiereRef.current));
  const measureEp = () => setEpRect(listRect(epaisseurRef.current));
  const openEp = () => {
    measureEp();
    setEpOpen(true);
  };
  const closeEp = () => {
    setEpOpen(false);
    setEpIdx(-1);
  };
  const openList = () => {
    measure();
    setListOpen(true);
  };
  useEffect(() => {
    if (!listOpen && !epOpen) return;
    const follow = () => {
      if (listOpen) measure();
      if (epOpen) measureEp();
    };
    window.addEventListener('scroll', follow, true);
    window.addEventListener('resize', follow);
    return () => {
      window.removeEventListener('scroll', follow, true);
      window.removeEventListener('resize', follow);
    };
  }, [listOpen, epOpen]);

  // Libellé choisi dans la liste (clic, ou Entrée) : exactement celui-là
  const chooseMatiere = (m: string) => {
    const next = { ...draft, matiere: m, epaisseur: nextEpaisseur(draft.faconnage, m) };
    edit(next);
    setQuery('');
    closeList();
    if (next.epaisseur) void commit(next);
    else epaisseurRef.current?.focus();
  };

  const pickType = (code: string, focusType = false) => {
    if (code === draft.faconnage && !focusType) {
      matiereRef.current?.focus();
      return;
    }
    const list = faconnages.find((f) => f.code === code)?.matieres ?? [];
    const keep = draft.matiere && list.includes(draft.matiere) ? draft.matiere : '';
    const next = { faconnage: code, matiere: keep, epaisseur: keep ? nextEpaisseur(code, keep) : '' };
    edit(next);
    closeList();
    if (focusType) {
      typeRefs.current[code]?.focus();
      return;
    }
    // Matière gardée et épaisseur connue : choix complet. Sinon on demande ce qui manque.
    if (keep && next.epaisseur) void commit(next);
    else if (keep) epaisseurRef.current?.focus();
    else matiereRef.current?.focus();
  };

  const onTypeKeys = (index: number) => (e: React.KeyboardEvent) => {
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
    e.preventDefault();
    const step = e.key === 'ArrowRight' ? 1 : -1;
    const next = faconnages[(index + step + faconnages.length) % faconnages.length];
    if (next) pickType(next.code, true);
  };

  // Taper filtre la liste, sans rien choisir : le choix se fait au clic, ou à Entrée
  const onMatiereChange = (text: string) => {
    // L'épaisseur affichée était celle de l'ancienne matière : gardée seulement si c'est une case du type
    edit({ ...draft, matiere: text, epaisseur: typeCases.includes(draft.epaisseur) ? draft.epaisseur : '' });
    setQuery(text);
    setActiveIdx(-1);
    if (!listOpen) openList();
  };

  const onMatiereKeys = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (!listOpen) {
        openList();
        return;
      }
      const last = filtered.length - 1;
      setActiveIdx((i) => (e.key === 'ArrowDown' ? Math.min(i + 1, last) : Math.max(i - 1, 0)));
    } else if (e.key === 'Escape') {
      if (listOpen) {
        e.preventDefault();
        e.stopPropagation();
        closeList();
      } else if (pending && current) {
        // Abandonner le choix en cours : retour au choix validé
        e.preventDefault();
        e.stopPropagation();
        seqRef.current++;
        setBusy(false);
        setDraft({ faconnage: current.faconnage, matiere: current.matiere, epaisseur: current.epaisseur });
        setDirty(false);
        setError(null);
      }
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const typed = draft.matiere.trim().toLowerCase();
      const exact = typed ? matieres.find((m) => m.toLowerCase() === typed) : undefined;
      const found = (activeIdx >= 0 ? filtered[activeIdx] : undefined) ?? exact ?? (filtered.length === 1 ? filtered[0] : undefined);
      if (!found) {
        setError(
          draft.matiere.trim()
            ? `« ${draft.matiere.trim()} » n’est pas dans la liste ${draft.faconnage}. Choisissez une matière de la liste.`
            : 'Choisissez une matière de la liste.'
        );
        return;
      }
      chooseMatiere(found);
    }
  };

  // Épaisseur choisie dans la liste, ou tapée puis Entrée
  const chooseEpaisseur = (epaisseur: string) => {
    const next = { ...draft, epaisseur, matiere: matchMatiere(draft.matiere, matieres) ?? draft.matiere };
    edit(next);
    closeEp();
    void commit(next);
  };

  const onEpaisseurKeys = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (!epOpen) {
        openEp();
        return;
      }
      setEpIdx((i) => (e.key === 'ArrowDown' ? Math.min(i + 1, cases.length - 1) : Math.max(i - 1, cases.length ? 0 : -1)));
    } else if (e.key === 'Escape' && epOpen) {
      e.preventDefault();
      e.stopPropagation();
      closeEp();
    } else if (e.key === 'Enter') {
      e.preventDefault();
      chooseEpaisseur(cases[epIdx] ?? draft.epaisseur);
    }
  };

  const commitFree = async () => {
    const text = freeText.trim();
    if (!text) return;
    const seq = ++seqRef.current;
    setBusy(true);
    try {
      const res = await optimizerApi.materialChoice({ material: text });
      const { resolved_from: _typed, ...choice } = res.data;
      choiceCache.set(choice.material, choice);
      if (seq !== seqRef.current) return;
      setCurrent(res.data);
      setDraft({ faconnage: res.data.faconnage, matiere: res.data.matiere, epaisseur: res.data.epaisseur });
      setDirty(false);
      setError(null);
      setInfo(res.data.resolved_from !== undefined ? `« ${res.data.resolved_from} » ramené à ${res.data.material}` : null);
      setFreeOpen(false);
      setFreeText('');
      onChoose(res.data);
      onCommitted?.();
    } catch (err) {
      // Matière active inchangée : le message dit quoi faire
      if (seq === seqRef.current) setError(err instanceof Error ? err.message : 'Choix refusé.');
    } finally {
      if (seq === seqRef.current) setBusy(false);
    }
  };

  const devRule = materialField === 'material' && typeRef?.dev_exact
    ? `DEV ${typeRef.bounds_mm.slice(0, -1).join(', ')} ou ${typeRef.bounds_mm[typeRef.bounds_mm.length - 1]} mm seulement.`
    : null;

  const textSize = compact ? 'text-[11px]' : 'text-xs';

  return (
    // Entrée valide le choix : elle ne doit pas aussi enregistrer la ligne qui contient ce sélecteur
    <div
      className={`flex flex-col gap-1.5 ${textSize}`}
      onKeyDown={(e) => {
        if (e.key === 'Enter') e.stopPropagation();
      }}
    >
      <div className={compact ? 'flex flex-col items-start gap-1.5' : 'flex flex-wrap items-center gap-x-3 gap-y-1.5'}>
        {!compact && <span className="text-xs font-bold text-faco-blue">Matière</span>}

        <div
          role="radiogroup"
          aria-label="Type de façonnage"
          className="inline-flex rounded-lg border border-slate-300 overflow-hidden"
        >
          {faconnages.length === 0 && (
            <span className="px-3 py-1.5 text-xs text-slate-600">Types de façonnage indisponibles : rechargez la page.</span>
          )}
          {faconnages.map((f, i) => (
            <button
              key={f.code}
              ref={(el) => {
                typeRefs.current[f.code] = el;
              }}
              type="button"
              role="radio"
              aria-checked={draft.faconnage === f.code}
              tabIndex={draft.faconnage === f.code ? 0 : -1}
              onClick={() => pickType(f.code)}
              onKeyDown={onTypeKeys(i)}
              className={optionCls(draft.faconnage === f.code, i === 0)}
            >
              {f.code}
            </button>
          ))}
        </div>

        <label className="flex items-center gap-1.5">
          <span className="font-semibold text-slate-600">Matière D365</span>
          <input
            ref={matiereRef}
            type="text"
            role="combobox"
            aria-expanded={listOpen}
            aria-controls={`${uid}-matieres`}
            aria-autocomplete="list"
            aria-activedescendant={listOpen && activeIdx >= 0 ? `${uid}-opt-${activeIdx}` : undefined}
            value={draft.matiere}
            onChange={(e) => onMatiereChange(e.target.value)}
            onKeyDown={onMatiereKeys}
            onFocus={() => {
              setQuery('');
              openList();
            }}
            onClick={() => {
              if (!listOpen) openList();
            }}
            onBlur={closeList}
            placeholder="Chercher, puis Entrée"
            aria-label={`Matière de la liste ${draft.faconnage}`}
            aria-invalid={error !== null}
            autoComplete="off"
            className={`${fieldCls} w-72 max-w-full`}
          />
          {listOpen &&
            rect &&
            createPortal(
              <ul
                id={`${uid}-matieres`}
                role="listbox"
                // mousedown (y compris sur la barre de défilement) ne doit pas retirer le focus du champ
                onMouseDown={(e) => e.preventDefault()}
                aria-label={`Matières ${draft.faconnage}`}
                style={{ position: 'fixed', left: rect.left, top: rect.top, bottom: rect.bottom, width: rect.width, zIndex: 70 }}
                className="max-h-56 overflow-y-auto rounded-lg border border-slate-300 bg-white py-1 shadow-lg"
              >
                {filtered.length === 0 && <li className="px-3 py-1.5 text-xs text-slate-600">Aucune matière ne correspond.</li>}
                {filtered.map((m, i) => (
                  <li
                    key={m}
                    id={`${uid}-opt-${i}`}
                    role="option"
                    aria-selected={m === draft.matiere}
                    ref={(el) => {
                      if (el && i === activeIdx) el.scrollIntoView({ block: 'nearest' });
                    }}
                    onClick={() => chooseMatiere(m)}
                    className={`cursor-pointer px-3 py-1.5 text-xs ${
                      i === activeIdx ? 'bg-faco-blue text-white' : 'text-slate-800 hover:bg-slate-100'
                    } ${m === draft.matiere ? 'font-bold' : 'font-medium'}`}
                  >
                    {m}
                  </li>
                ))}
              </ul>,
              document.body
            )}
        </label>

        <label className="flex items-center gap-1.5">
          <span className="font-semibold text-slate-600">Épaisseur</span>
          <span className="relative">
            <input
              ref={epaisseurRef}
              type="text"
              role="combobox"
              aria-expanded={epOpen}
              aria-controls={`${uid}-epaisseurs`}
              aria-autocomplete="none"
              aria-activedescendant={epOpen && epIdx >= 0 ? `${uid}-ep-${epIdx}` : undefined}
              value={draft.epaisseur}
              onChange={(e) => {
                edit({ ...draft, epaisseur: e.target.value });
                setEpIdx(-1);
              }}
              onKeyDown={onEpaisseurKeys}
              onFocus={openEp}
              onClick={() => {
                if (!epOpen) openEp();
              }}
              onBlur={closeEp}
              placeholder="ex : 0.7"
              aria-label="Épaisseur (mm)"
              aria-invalid={error !== null}
              autoComplete="off"
              className={`${fieldCls} w-28 pr-7`}
            />
            <ChevronDown className="pointer-events-none absolute right-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" aria-hidden="true" />
          </span>
          {epOpen &&
            epRect &&
            createPortal(
              <ul
                id={`${uid}-epaisseurs`}
                role="listbox"
                onMouseDown={(e) => e.preventDefault()}
                aria-label="Épaisseurs connues"
                style={{ position: 'fixed', left: epRect.left, top: epRect.top, bottom: epRect.bottom, width: epRect.width, zIndex: 70 }}
                className="max-h-56 overflow-y-auto rounded-lg border border-slate-300 bg-white py-1 shadow-lg"
              >
                {cases.length === 0 && (
                  <li className="px-3 py-1.5 text-xs text-slate-600">
                    {matieres.includes(draft.matiere) ? 'Aucune épaisseur connue : tapez-la, puis Entrée.' : 'Choisissez d’abord la matière.'}
                  </li>
                )}
                {cases.map((c, i) => (
                  <li
                    key={c}
                    id={`${uid}-ep-${i}`}
                    role="option"
                    aria-selected={c === draft.epaisseur}
                    ref={(el) => {
                      if (el && i === epIdx) el.scrollIntoView({ block: 'nearest' });
                    }}
                    onClick={() => chooseEpaisseur(c)}
                    className={`cursor-pointer px-3 py-1.5 text-xs ${
                      i === epIdx ? 'bg-faco-blue text-white' : 'text-slate-800 hover:bg-slate-100'
                    } ${c === draft.epaisseur ? 'font-bold' : 'font-medium'}`}
                  >
                    {c}
                  </li>
                ))}
              </ul>,
              document.body
            )}
        </label>

        {allowFree && !freeOpen && (
          <button
            type="button"
            onClick={() => {
              setFreeOpen(true);
              window.setTimeout(() => freeRef.current?.focus(), 0);
            }}
            className="text-xs font-semibold text-faco-blue hover:underline cursor-pointer"
          >
            + Autre matière…
          </button>
        )}
        {allowFree && freeOpen && (
          <span className="flex items-center gap-1.5">
            <input
              ref={freeRef}
              type="text"
              value={freeText}
              onChange={(e) => setFreeText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  void commitFree();
                } else if (e.key === 'Escape') {
                  e.preventDefault();
                  setFreeOpen(false);
                }
              }}
              placeholder="Autre matière…"
              aria-label="Autre matière"
              className={`${fieldCls} w-44 font-mono`}
            />
            <button
              type="button"
              onClick={() => void commitFree()}
              className="px-2 py-1 text-xs font-semibold text-white bg-faco-blue hover:bg-faco-blue-dark rounded-md cursor-pointer"
            >
              Valider
            </button>
          </span>
        )}
      </div>

      {!compact && current && (
        <div className="text-slate-600">
          En cours : <strong className="text-faco-text">{current.material}</strong>
        </div>
      )}
      {devRule && (
        <div className="flex items-center gap-1.5 text-slate-600">
          <Info className="w-3.5 h-3.5 shrink-0 text-faco-blue" aria-hidden="true" />
          <span>{devRule}</span>
        </div>
      )}
      {current && !current.has_coil_article && (
        <div className="flex items-center gap-1.5 text-amber-800">
          <Info className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
          <span>
            Pas encore de code AR : bobines et découpe sont calculées ici, mais ses bobines sont à saisir à la main dans D365.
            {!current.weight_known && ' Poids inconnu pour cette matière.'}
          </span>
        </div>
      )}
      {reason && (
        <div role="status" className="text-amber-800 font-semibold">
          {reason}
        </div>
      )}
      {info && <div className="text-slate-700">{info}</div>}
      {error && (
        <div role="alert" className="text-rose-700 font-medium">
          {error}
        </div>
      )}
    </div>
  );
};
