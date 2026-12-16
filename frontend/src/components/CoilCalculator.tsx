import React, { useEffect, useRef, useState } from 'react';
import { OrderLines, OrderLineDraft } from './OrderLines';
import {
  Calculator,
  Download,
  Filter,
  
  Plus,
  
  
} from 'lucide-react';
import { CoilEntry } from '../types';
import { ApiError, CoilArticleChoice, CoilSummaryResponse, optimizerApi, useReference } from '../api';
import { CoilArticleSelect } from './CoilArticleSelect';
import {
  
  BTN_SECONDARY,
  CELL_SHARED_EDGE,
  DeleteButton,
  MaterialFilterButtons,
  Notice,
  ROW_SHARED,
  SharedBadge,
  KpiStrip,
  useDeleteAction,
  CardTitle,
  MaterialBadge,
} from './ui';

// Calculateur Bobine : saisies propres à l'onglet Bobine, séparées du tableau des pièces.
// On saisit la largeur de bobine consommée (0 = chute), la quantité et la longueur.
// Tous les calculs sont faits par le backend :
// - /optimizer/coil-encode valide et calcule chaque saisie,
// - /optimizer/coil-summary calcule le tableau (largeur × matière, totaux, chutes par matière).
// Ce composant garde seulement la liste des saisies et gère l'affichage.

interface CoilCalculatorProps {
  activeMaterial: string;
  // Matières de lignes refusées au chargement (texte -> message) : lignes en rouge, hors du tableau
  badMaterials?: Record<string, string>;
  // Matières des lignes sauvegardées pas encore relues : le tableau attend
  paused?: boolean;
  // Matière affichée sans bobine possible (ou choix pas fini) : message, ajout bloqué, jamais de repli sur la matière d'avant
  blockReason?: string | null;
  lengthUnit: 'm' | 'mm';
  onMaterialChange: (material: string) => void;
  // Saisies bobine gardées dans FastEncoder (commande commune, sauvegardée)
  entries: CoilEntry[];
  setEntries: React.Dispatch<React.SetStateAction<CoilEntry[]>>;
  // Codes AR choisis (commande commune, gardés dans FastEncoder) ; article null = retour au code par défaut
  coilArticles: CoilArticleChoice[];
  onCoilArticleChange: (material: string, width: number, article: string | null) => void;
  // Comptes rendus par le backend : bobines et chutes qui partiront vers D365
  // Comptes d'envoi et matières des lignes saisies (lus dans la réponse coil-summary du backend)
  onSendCounts: (coils: number, chutes: number, materials: string[]) => void;
}

// Poids nul sur une ligne remplie = poids inconnu (matière sans densité) : jamais affiché comme 0 kg
const fmtKg = (kg: number) => (kg > 0 ? `${kg.toFixed(1)} kg` : '—');

const fmt = (value: number, decimals = 2) =>
  value.toLocaleString('fr-BE', { minimumFractionDigits: decimals, maximumFractionDigits: decimals });

export const CoilCalculator: React.FC<CoilCalculatorProps> = ({
  activeMaterial,
  badMaterials = {},
  paused = false,
  blockReason = null,
  lengthUnit,
  onMaterialChange,
  entries,
  setEntries,
  coilArticles,
  onCoilArticleChange,
  onSendCounts,
}) => {
  const reference = useReference();
  const [inputWidth, setInputWidth] = useState<string>('');
  const [inputQuantity, setInputQuantity] = useState<string>('1');
  const [inputLength, setInputLength] = useState<string>('');
  const [feedback, setFeedback] = useState<{ success: boolean; message: string } | null>(null);
  // Alerte « même largeur dans une autre matière » après une saisie
  const [sharedWarning, setSharedWarning] = useState<string | null>(null);
  const pendingSharedCheckRef = useRef<{ width: number; material: string } | null>(null);
  // Suppressions : confirmation Oui / Non et message communs à tout le site
  const deleteAction = useDeleteAction();
  // 'ALL', 'ALU', 'ZINC' ou le nom exact d'une matière (ex : Zinc ATZ 0.7)
  const [materialFilter, setMaterialFilter] = useState<string>('ALL');
  const [hideEmpty, setHideEmpty] = useState(false);
  const [summary, setSummary] = useState<CoilSummaryResponse | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const summaryRequestRef = useRef(0);

  const widthRef = useRef<HTMLInputElement>(null);
  const qtyRef = useRef<HTMLInputElement>(null);
  const lengthRef = useRef<HTMLInputElement>(null);

  const addRef = useRef<HTMLButtonElement>(null);
  const fields = [widthRef, qtyRef, lengthRef];

  const focus = (ref: React.RefObject<HTMLInputElement | null>) => {
    ref.current?.focus();
    ref.current?.select();
  };

  // Navigation clavier entre les 3 cases :
  // Entrée = case suivante, et sur Longueur : ajout direct. Maj+Entrée = case précédente.
  // Flèches gauche/droite = case voisine quand le curseur est au bord du texte.
  // Le bouton Ajouter ne s'atteint qu'avec Tab ou la souris.
  const handleFieldKeys = (index: number) => (e: React.KeyboardEvent<HTMLInputElement>) => {
    const input = e.currentTarget;
    const len = input.value.length;
    const atStart = input.selectionStart === 0 && input.selectionEnd === 0;
    const atEnd = input.selectionStart === len && input.selectionEnd === len;

    if (e.key === 'Enter') {
      e.preventDefault();
      if (e.shiftKey) {
        if (index > 0) focus(fields[index - 1]);
      } else if (index < fields.length - 1) {
        focus(fields[index + 1]);
      } else {
        handleAdd();
      }
    } else if (e.key === 'ArrowRight' && atEnd && index < fields.length - 1) {
      e.preventDefault();
      focus(fields[index + 1]);
    } else if (e.key === 'ArrowLeft' && atStart && index > 0) {
      e.preventDefault();
      focus(fields[index - 1]);
    }
  };

  const handleAdd = async () => {
    if (isSubmitting) return;
    if (blockReason) {
      setFeedback({ success: false, message: blockReason });
      return;
    }
    if (inputWidth.trim() === '') {
      setFeedback({ success: false, message: 'Largeur de bobine manquante (en mm, ou 0 pour une chute).' });
      focus(widthRef);
      return;
    }
    if (inputLength.trim() === '') {
      setFeedback({ success: false, message: `Longueur manquante (en ${lengthUnit}, ex : 3.5 ou 2*1.5+4).` });
      focus(lengthRef);
      return;
    }

    setIsSubmitting(true);
    try {
      const res = await optimizerApi.coilEncode({
        width: inputWidth.trim(),
        quantity: parseInt(inputQuantity, 10) || 0,
        length: inputLength.trim(),
        length_unit: lengthUnit,
        material: activeMaterial,
      });
      const d = res.data;
      const entry: CoilEntry = {
        id: `coil-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        width: d.width,
        quantity: d.quantity,
        unitLength: d.unit_length_m,
        totalLength: d.total_length_m,
        material: d.material,
        isChute: d.is_chute,
        time: new Date().toLocaleTimeString('fr-BE'),
      };
      setEntries((prev) => [entry, ...prev]);
      // Vérifié quand le backend a recalculé le tableau
      pendingSharedCheckRef.current = d.is_chute ? null : { width: d.width, material: d.material };
      if (d.is_chute) setSharedWarning(null);

      setFeedback({
        success: true,
        message: d.is_chute
          ? `Chute ajoutée : ${d.quantity} × ${fmt(d.unit_length_m, 3)} m = ${fmt(d.total_length_m, 3)} m [${d.material}]`
          : `Ajouté : bobine ${d.width} mm · ${d.quantity} × ${fmt(d.unit_length_m, 3)} m = ${fmt(d.total_length_m, 3)} m [${d.material}]` +
            (d.is_standard ? '' : ' — largeur hors standard'),
      });

      // Retour sur la case Largeur, vidée comme dans le calculateur des pièces
      setInputWidth('');
      setInputQuantity('1');
      setInputLength('');
      focus(widthRef);
    } catch (err) {
      const message = err instanceof ApiError || err instanceof Error ? err.message : 'Calcul impossible.';
      setFeedback({ success: false, message });
      // Remet le curseur sur la case en cause
      if (/largeur|width/i.test(message)) focus(widthRef);
      else if (/quantit/i.test(message)) focus(qtyRef);
      else focus(lengthRef);
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleDelete = (id: string) => {
    const entry = entries.find((e) => e.id === id);
    if (!entry) return;
    const what = entry.isChute
      ? `la ligne chute · ${entry.quantity} × ${entry.unitLength} m`
      : `la ligne ${entry.width} mm · ${entry.quantity} × ${entry.unitLength} m`;
    deleteAction(what, () => setEntries((prev) => prev.filter((e) => e.id !== id)), true);
  };

  const handleDeleteGroup = (material: string, width: number | null) => {
    deleteAction(width === null ? `les chutes (${material})` : `Largeur ${width} mm (${material})`, () =>
      setEntries((prev) =>
        prev.filter((e) =>
          width === null
            ? !(e.isChute && e.material === material)
            : !(!e.isChute && e.material === material && e.width === width)
        )
      ),
      true
    );
  };

  // Correction d'une ligne sur place : le backend relit et recalcule la ligne, qui garde sa place.
  const handleSaveEntry = async (id: string, draft: OrderLineDraft): Promise<string | null> => {
    const qty = parseInt(draft.quantity, 10);
    if (draft.main.trim() === '' || isNaN(qty) || qty < 1) {
      return 'Largeur (0 = chute) et quantité (1 ou plus) obligatoires.';
    }
    try {
      const res = await optimizerApi.coilEncode({
        width: draft.main.trim(),
        quantity: qty,
        length: draft.unitLength.trim(),
        length_unit: 'm',
        material: draft.material,
      });
      const d = res.data;
      setEntries((prev) =>
        prev.map((e) =>
          e.id === id
            ? {
                ...e,
                width: d.width,
                quantity: d.quantity,
                unitLength: d.unit_length_m,
                totalLength: d.total_length_m,
                material: d.material,
                isChute: d.is_chute,
              }
            : e
        )
      );
      pendingSharedCheckRef.current = d.is_chute ? null : { width: d.width, material: d.material };
      setFeedback({
        success: true,
        message: `Ligne corrigée : ${d.is_chute ? 'Chute' : `bobine ${d.width} mm`} · ${d.quantity} × ${fmt(d.unit_length_m, 3)} m = ${fmt(d.total_length_m, 3)} m [${d.material}]`+
          (d.is_chute || d.is_standard ? '' : ' — largeur hors standard'),
      });
      return null;
    } catch (err) {
      return err instanceof Error ? err.message : 'Correction refusée par le calcul.';
    }
  };

  // Actions sur plusieurs lignes cochées (le tableau est recalculé par le backend)
  const handleBulkMaterial = (ids: string[], material: string) => {
    const set = new Set(ids);
    setEntries((prev) => prev.map((e) => (set.has(e.id) ? { ...e, material } : e)));
    setFeedback({
      success: true,
      message: `${ids.length} ${ids.length > 1 ? 'lignes passent' : 'ligne passe'} en : ${material}`,
    });
  };

  // Chaque copie se place juste au-dessus de sa ligne d'origine
  const handleBulkDuplicate = (ids: string[]) => {
    const set = new Set(ids);
    const stamp = Date.now();
    const time = new Date().toLocaleTimeString('fr-BE');
    setEntries((prev) =>
      prev.flatMap((e, i) =>
        set.has(e.id) ? [{ ...e, id: `coil-${stamp}-d${i}-${Math.random().toString(36).slice(2, 6)}`, time }, e] : [e]
      )
    );
    setFeedback({
      success: true,
      message: `${ids.length} ${ids.length > 1 ? 'lignes dupliquées' : 'ligne dupliquée'}`,
    });
  };

  const handleBulkDelete = (ids: string[]) => {
    const set = new Set(ids);
    deleteAction(
      `${ids.length} ${ids.length > 1 ? 'lignes bobine' : 'ligne bobine'}`,
      () => setEntries((prev) => prev.filter((e) => !set.has(e.id))),
      true
    );
  };

  const handleApplyActiveMaterialToAll = () => {
    setEntries((prev) => prev.map((e) => ({ ...e, material: activeMaterial })));
    setFeedback({ success: true, message: `Toutes les lignes passent en : ${activeMaterial}` });
  };

  // Tableau recalculé par le backend à chaque changement des saisies.
  // On ignore les réponses d'une requête dépassée par une plus récente.
  useEffect(() => {
    if (paused) return;
    const requestId = ++summaryRequestRef.current;
    const payload = {
      entries: [...entries].filter((e) => badMaterials[e.material] === undefined).reverse().map((e) => ({
        id: e.id,
        width: e.width,
        quantity: e.quantity,
        unit_length_m: e.unitLength,
        material: e.material,
      })),
      ...(coilArticles.length > 0 ? { coil_articles: coilArticles } : {}),
    };
    optimizerApi
      .coilSummary(payload)
      .then((res) => {
        if (requestId !== summaryRequestRef.current) return;
        setSummary(res.data);
        onSendCounts(res.data.d365_coils_to_send ?? 0, res.data.d365_chutes_to_send ?? 0, [
          ...new Set([...(res.data.materials ?? []).map((m) => m.material), ...res.data.chutes.map((c) => c.material)]),
        ]);
      })
      .catch((err) => {
        if (requestId !== summaryRequestRef.current) return;
        const message = err instanceof Error ? err.message : 'erreur inconnue';
        setFeedback({ success: false, message: `Récapitulatif des bobines impossible : ${message}` });
      });
  }, [entries, badMaterials, paused, coilArticles]);

  // Après une saisie : si la même largeur existe dans une autre matière, on prévient
  // (l'information vient du backend : materials_in_width).
  useEffect(() => {
    const pending = pendingSharedCheckRef.current;
    if (!pending || !summary) return;
    const row = summary.rows.find((r) => !r.is_empty && r.width === pending.width && r.material === pending.material);
    if (!row) return;
    pendingSharedCheckRef.current = null;
    const others = summary.rows
      .filter((r) => !r.is_empty && r.width === row.width && r.material !== row.material)
      .map((r) => r.material);
    setSharedWarning(
      row.materials_in_width > 1
        ? `Attention : la largeur ${row.width} mm existe aussi en ${others.join(', ')}. Vérifiez la matière avant de continuer.`
        : null
    );
  }, [summary]);

  const rows = summary?.rows ?? [];
  const chutes = summary?.chutes ?? [];
  const totals = summary?.totals ?? {
    quantity: 0, length_m: 0, surface_m2: 0, weight_kg: 0, chutes_quantity: 0, chutes_length_m: 0,
  };
  const aluSummary = summary?.alu ?? { quantity: 0, length_m: 0, weight_kg: 0 };
  const zincSummary = summary?.zinc ?? { quantity: 0, length_m: 0, weight_kg: 0 };

  // Filtres d'affichage (pas de calcul)
  const filteredRows = rows.filter((r) => {
    if (r.is_empty) return !hideEmpty && materialFilter === 'ALL';
    return materialFilter === 'ALL' || r.family === materialFilter || r.material === materialFilter;
  });
  // Nombre de lignes affichées par largeur, pour fusionner la case Largeur
  const visibleRowsPerWidth = new Map<number, number>();
  for (const r of filteredRows) {
    visibleRowsPerWidth.set(r.width, (visibleRowsPerWidth.get(r.width) || 0) + 1);
  }
  const filteredChutes = chutes.filter(
    (c) => materialFilter === 'ALL' || c.family === materialFilter || c.material === materialFilter
  );
  const materialTotals = summary?.materials ?? [];

  // Matière filtrée qui n'existe plus dans le tableau : retour à « Toutes »
  useEffect(() => {
    if (
      !['ALL', 'ALU', 'ZINC'].includes(materialFilter) &&
      summary &&
      !summary.materials.some((m) => m.material === materialFilter) &&
      !summary.chutes.some((c) => c.material === materialFilter)
    ) {
      setMaterialFilter('ALL');
    }
  }, [summary, materialFilter]);

  const handleExportCSV = () => {
    const lines = ['Largeur_bobine_mm;Matiere;Nombre;Metrage_m;Surface_m2;Poids_kg'];
    for (const r of rows) {
      if (!r.is_empty) lines.push(`${r.width};${r.material};${r.quantity};${r.length_m};${r.surface_m2};${r.weight_kg}`);
    }
    for (const c of chutes) {
      lines.push(`CHUTE;${c.material};${c.quantity};${c.length_m};;`);
    }
    const blob = new Blob(['﻿' + lines.join('\n')], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `facozinc_bobines_${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  };

  const inputClass =
    'faco-input w-full bg-slate-50 border border-slate-300 rounded-lg px-3 py-2 text-sm font-mono font-bold placeholder:text-slate-400 focus:outline-none focus:border-faco-blue focus:bg-white';
  const labelClass = 'text-[11px] font-semibold text-slate-600 block mb-1';
  const hasData = entries.length > 0;

  return (
    <div className="space-y-4">
      {/* Saisie */}
      <div className="faco-card bg-white border border-slate-200 rounded-xl p-4 shadow-2xs space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-sm font-bold text-faco-text">
            {blockReason ? (
              <span className="text-amber-800">{blockReason}</span>
            ) : (
              <>
                Bobines en <span className="text-faco-blue">{activeMaterial}</span>
              </>
            )}
          </span>
          <div className="flex items-center gap-1 flex-wrap ml-auto">
            <span className="text-[11px] text-slate-500 mr-1">Largeur rapide :</span>
            {(reference?.materials.find((m) => m.name === activeMaterial)?.coil_widths_mm ??
              summary?.standard_widths ??
              []
            ).map((w) => (
              <button
                key={w}
                type="button"
                onClick={() => {
                  setInputWidth(String(w));
                  focus(qtyRef);
                }}
                className={`px-2 py-1 rounded-md text-xs font-mono font-bold border transition-colors cursor-pointer ${
                  inputWidth === String(w)
                    ? 'bg-faco-blue text-white border-faco-blue'
                    : 'bg-slate-50 text-slate-700 border-slate-300 hover:bg-slate-100'
                }`}
                title={`Bobine de ${w} mm`}
              >
                {w}
              </button>
            ))}
            <button
              type="button"
              onClick={() => {
                setInputWidth('0');
                focus(qtyRef);
              }}
              className={`px-2 py-1 rounded-md text-xs font-bold border transition-colors cursor-pointer ${
                inputWidth === '0'
                  ? 'bg-amber-500 text-white border-amber-500'
                  : 'bg-amber-50 text-amber-800 border-amber-200 hover:bg-amber-100'
              }`}
              title="Noter une chute (largeur 0)"
            >
              Chute
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-4 gap-3 items-end">
          <div>
            <label htmlFor="coilWidth" className={labelClass}>
              Largeur bobine (mm)
            </label>
            <input
              id="coilWidth"
              ref={widthRef}
              type="text"
              inputMode="decimal"
              value={inputWidth}
              onChange={(e) => setInputWidth(e.target.value)}
              onKeyDown={handleFieldKeys(0)}
              placeholder="ex : 1000 (0 = chute)"
              className={`${inputClass} text-faco-blue`}
            />
          </div>

          <div>
            <label htmlFor="coilQty" className={labelClass}>
              Qté
            </label>
            <input
              id="coilQty"
              ref={qtyRef}
              type="text"
              inputMode="numeric"
              value={inputQuantity}
              onChange={(e) => setInputQuantity(e.target.value)}
              onKeyDown={handleFieldKeys(1)}
              placeholder="ex : 4"
              className={`${inputClass} text-faco-text`}
            />
          </div>

          <div>
            <label htmlFor="coilLength" className={labelClass}>
              Longueur ({lengthUnit})
            </label>
            <input
              id="coilLength"
              ref={lengthRef}
              type="text"
              inputMode="decimal"
              value={inputLength}
              onChange={(e) => setInputLength(e.target.value)}
              onKeyDown={handleFieldKeys(2)}
              placeholder={lengthUnit === 'mm' ? 'ex : 3500' : 'ex : 3.5'}
              className={`${inputClass} text-faco-text`}
            />
          </div>

          <div>
            <button
              ref={addRef}
              type="button"
              disabled={isSubmitting || blockReason !== null}
              title={blockReason ?? undefined}
              onClick={handleAdd}
              onKeyDown={(e) => {
                // Entrée = Ajouter. On bloque la propagation, sinon la calculette d'atelier
                // (raccourcis clavier globaux) intercepte Entrée et annule le clic.
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  e.stopPropagation();
                  handleAdd();
                } else if ((e.key === 'Enter' && e.shiftKey) || e.key === 'ArrowLeft') {
                  e.preventDefault();
                  e.stopPropagation();
                  focus(lengthRef);
                }
              }}
              className="faco-btn w-full py-2 bg-faco-orange hover:bg-faco-orange-hover focus:bg-faco-orange-hover text-white font-semibold rounded-lg text-sm flex items-center justify-center gap-1.5 transition-colors shadow-2xs cursor-pointer focus:outline-none focus:ring-2 focus:ring-faco-blue focus:ring-offset-2"
            >
              <Plus className="w-4 h-4" />
              <span>Ajouter</span>
            </button>
          </div>
        </div>

        <p className="text-[10px] text-slate-400">
          Entrée : case suivante · Entrée sur Longueur : ajouter · Maj+Entrée ou ← : revenir en arrière · → : avancer
        </p>

        {feedback && (
          <Notice
            kind={feedback.success ? 'success' : 'error'}
            message={feedback.message}
            onClose={() => setFeedback(null)}
          />
        )}
        {sharedWarning && (
          <Notice kind="warning" message={sharedWarning} onClose={() => setSharedWarning(null)} />
        )}
      </div>

      {/* Lignes de la commande : chaque ligne se corrige sur place */}
      <OrderLines
        mainHeader="Largeur (mm)"
        materialField="metal"
        mainHint="0 = chute"
        lines={entries.map((item) => ({
          id: item.id,
          main: item.width,
          mainLabel: item.isChute ? 'Chute' : undefined,
          quantity: item.quantity,
          unitLength: item.unitLength,
          totalLength: item.totalLength,
          material: item.material,
          time: item.time,
          quantityNote: item.cornicheOf ? 'Corniche' : undefined,
        }))}
        activeMaterial={activeMaterial}
        activePending={blockReason}
        rowErrors={Object.fromEntries(
          entries.filter((e) => badMaterials[e.material] !== undefined).map((e) => [e.id, badMaterials[e.material]])
        )}
        onSave={handleSaveEntry}
        onDelete={handleDelete}
        onApplyActiveMaterialToAll={handleApplyActiveMaterialToAll}
        onBulkMaterial={handleBulkMaterial}
        onBulkDuplicate={handleBulkDuplicate}
        onBulkDelete={handleBulkDelete}
      />

      {/* Chiffres clés (backend) */}
      <KpiStrip
        items={[
          { label: 'Métrage total', value: totals.length_m.toFixed(2), unit: 'm', tone: 'blue' },
          { label: 'Feuilles', value: String(totals.quantity) },
          {
            label: 'Surface et poids',
            value: totals.surface_m2.toFixed(2),
            unit: 'm²',
            sub: totals.quantity > 0 ? fmtKg(totals.weight_kg) : '0.0 kg',
          },
          { label: 'Chutes (hors totaux)', value: totals.chutes_length_m.toFixed(2), unit: 'm', tone: 'orange' },
        ]}
      />

      {/* Tableau des bobines */}
      <div className="faco-card bg-white border border-slate-200 rounded-xl overflow-hidden shadow-2xs">
        <div className="px-4 py-3 border-b border-slate-200 flex flex-wrap items-center justify-between gap-3 bg-slate-50">
          <CardTitle icon={Calculator}>Récapitulatif des bobines</CardTitle>
          <div className="flex items-center gap-2 flex-wrap">
            <button
              type="button"
              onClick={handleExportCSV}
              disabled={!hasData}
              className={BTN_SECONDARY}
            >
              <Download className="w-3.5 h-3.5" />
              <span>Exporter en CSV</span>
            </button>
          </div>
        </div>

        {/* Filtre matière */}
        {totals.quantity + totals.chutes_quantity > 0 && (
          <div className="px-4 py-2 bg-slate-50 border-b border-slate-200 flex flex-wrap items-center gap-1.5">
            <span className="text-[11px] font-bold text-slate-500 uppercase tracking-wider flex items-center gap-1">
              <Filter className="w-3 h-3 text-slate-400" />
              <span>Filtrer :</span>
            </span>
            <button
              type="button"
              onClick={() => setMaterialFilter('ALL')}
              className={`px-2.5 py-1 rounded-md text-xs font-semibold border transition-all cursor-pointer ${
                materialFilter === 'ALL'
                  ? 'bg-faco-blue text-white border-faco-blue shadow-2xs'
                  : 'bg-white text-slate-600 border-slate-200 hover:bg-slate-100'
              }`}
            >
              Toutes ({totals.length_m.toFixed(1)} m · {totals.quantity} {totals.quantity > 1 ? 'feuilles' : 'feuille'})
            </button>
            {aluSummary.quantity > 0 && (
              <button
                type="button"
                onClick={() => setMaterialFilter('ALU')}
                className={`px-2.5 py-1 rounded-md text-xs font-semibold border transition-all cursor-pointer flex items-center gap-1.5 ${
                  materialFilter === 'ALU'
                    ? 'bg-faco-blue text-white border-faco-blue shadow-2xs'
                    : 'bg-sky-50 text-faco-blue border-sky-200 hover:bg-sky-100'
                }`}
              >
                <span className="px-1.5 py-0.2 bg-faco-blue text-white rounded text-[9px] font-black">ALU</span>
                <span>
                  {aluSummary.length_m.toFixed(1)} m ({aluSummary.quantity} {aluSummary.quantity > 1 ? 'feuilles' : 'feuille'} · {aluSummary.weight_kg.toFixed(1)} kg)
                </span>
              </button>
            )}
            {zincSummary.quantity > 0 && (
              <button
                type="button"
                onClick={() => setMaterialFilter('ZINC')}
                className={`px-2.5 py-1 rounded-md text-xs font-semibold border transition-all cursor-pointer flex items-center gap-1.5 ${
                  materialFilter === 'ZINC'
                    ? 'bg-slate-700 text-white border-slate-700 shadow-2xs'
                    : 'bg-slate-100 text-slate-800 border-slate-300 hover:bg-slate-200'
                }`}
              >
                <span className="px-1.5 py-0.2 bg-slate-700 text-white rounded text-[9px] font-black">ZINC</span>
                <span>
                  {zincSummary.length_m.toFixed(1)} m ({zincSummary.quantity} {zincSummary.quantity > 1 ? 'feuilles' : 'feuille'} · {zincSummary.weight_kg.toFixed(1)} kg)
                </span>
              </button>
            )}
            {/* Filtre par matière précise (Naturel, ATZ, Quartz… et épaisseur séparés) */}
            {materialTotals.length > 1 && (
              <MaterialFilterButtons
                unit="feuille"
                items={materialTotals.map((m) => ({
                  material: m.material,
                  family: m.family,
                  lengthM: m.length_m,
                  count: m.quantity,
                }))}
                selected={materialFilter}
                onSelect={setMaterialFilter}
              />
            )}
          </div>
        )}

        <div className="px-4 py-1.5 bg-slate-50/50 border-b border-slate-100 flex items-center justify-between text-xs text-slate-500">
          <span className="text-[11px]">Largeurs standard</span>
          <label className="flex items-center gap-1.5 cursor-pointer text-[11px] font-medium text-slate-600 hover:text-slate-900 select-none">
            <input
              type="checkbox"
              checked={hideEmpty}
              onChange={(e) => setHideEmpty(e.target.checked)}
              className="rounded border-slate-300 text-faco-blue focus:ring-0 cursor-pointer"
            />
            <span>Masquer les largeurs vides (0 m)</span>
          </label>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-100 text-slate-600 font-semibold border-b border-slate-200 uppercase tracking-wider text-[11px]">
              <tr>
                <th className="py-2.5 px-4">Largeur (mm)</th>
                <th className="py-2.5 px-4">Matière</th>
                <th className="py-2.5 px-4">Détail des feuilles sorties</th>
                <th className="py-2.5 px-4">Article D365</th>
                <th className="py-2.5 px-4 text-right">Qté</th>
                <th className="py-2.5 px-4 text-right">Métrage (m)</th>
                <th className="py-2.5 px-4 text-right">Surface</th>
                <th className="py-2.5 px-4 text-right">Poids</th>
                <th className="py-2.5 px-4 text-right"></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 font-mono">
              {filteredRows.map((row, index) => {
                const isEmpty = row.is_empty;
                const sharedCount = row.materials_in_width;
                const isShared = !isEmpty && sharedCount > 1;
                const isFirstOfWidth = index === 0 || filteredRows[index - 1].width !== row.width;
                const span = visibleRowsPerWidth.get(row.width) || 1;
                return (
                  <tr
                    key={`${row.width}-${row.material || 'vide'}`}
                    className={`transition-colors ${
                      isEmpty
                        ? 'bg-slate-50/50 hover:bg-slate-50 text-slate-400'
                        : isShared
                        ? ROW_SHARED
                        : 'bg-white hover:bg-slate-50/80'
                    }`}
                  >
                    {isFirstOfWidth && (
                      <td
                        rowSpan={span}
                        className={`py-2 px-4 font-bold text-faco-text align-top ${
                          isShared ? CELL_SHARED_EDGE : ''
                        }`}
                      >
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span className={`tabular-nums font-mono text-sm ${isEmpty ? 'text-slate-400' : ''}`}>{row.width}</span>
                          <span className={isEmpty ? 'text-slate-400' : ''}>mm</span>
                          {!row.is_standard && (
                            <span className="px-1.5 py-0.2 rounded-full text-[9px] font-bold font-sans bg-amber-100 text-amber-900 border border-amber-300">
                              hors standard
                            </span>
                          )}
                        </div>
                        {isShared && (
                          <div className="mt-1">
                            <SharedBadge
                              label={`Même largeur · ${sharedCount} matières`}
                              materials={rows
                                .filter((r) => !r.is_empty && r.width === row.width)
                                .map((r) => r.material)}
                            />
                          </div>
                        )}
                      </td>
                    )}
                    <td className="py-2 px-4">{isEmpty ? <span className="text-slate-300">-</span> : <MaterialBadge material={row.material} />}</td>
                    <td className="py-2 px-4 text-[11px]">
                      {isEmpty ? (
                        <span className="font-sans text-slate-400" title={row.available_materials.join('\n')}>
                          {row.available_materials.length === 0
                            ? '-'
                            : row.available_materials.length > 4
                            ? `${row.available_materials.length} matières disponibles`
                            : row.available_materials.join(' · ')}
                        </span>
                      ) : (
                        <div className="flex flex-wrap items-center gap-1.5">
                          {[...row.sheets].reverse().map((e) => (
                            <span
                              key={e.id}
                              className="inline-flex items-center whitespace-nowrap text-[10px] font-mono px-2 py-0.5 rounded border bg-slate-100 text-slate-700 border-slate-200"
                            >
                              {e.quantity} × {e.unit_length_m} m
                            </span>
                          ))}
                        </div>
                      )}
                    </td>
                    <td className="py-2 px-4">
                      {isEmpty ? (
                        <span className="text-slate-300">-</span>
                      ) : (
                        <CoilArticleSelect row={row} choices={coilArticles} onChoose={onCoilArticleChange} idPrefix="saisie-article" />
                      )}
                    </td>
                    <td className="py-2 px-4 text-right tabular-nums">
                      {isEmpty ? <span className="text-slate-300">-</span> : <span className="text-faco-text font-semibold">{row.quantity}</span>}
                    </td>
                    <td className="py-2 px-4 text-right tabular-nums font-bold text-xs">
                      {isEmpty ? <span className="text-slate-300">0.00 m</span> : <span className="text-faco-blue">{row.length_m.toFixed(2)} m</span>}
                    </td>
                    <td className="py-2 px-4 text-right tabular-nums">
                      {isEmpty ? <span className="text-slate-300">-</span> : `${row.surface_m2.toFixed(2)} m²`}
                    </td>
                    <td className="py-2 px-4 text-right tabular-nums">
                      {isEmpty ? <span className="text-slate-300">-</span> : fmtKg(row.weight_kg)}
                    </td>
                    <td className="py-2 px-4 text-right">
                      {!isEmpty && (
                        <DeleteButton
                          title={`Supprimer la largeur ${row.width} mm (${row.material})`}
                          onClick={() => handleDeleteGroup(row.material, row.width)}
                        />
                      )}
                    </td>
                  </tr>
                );
              })}

              {filteredChutes.map((c) => (
                <tr key={`chute-${c.material}`} className="bg-amber-50/50 text-amber-900 border-t border-amber-200">
                  <td className="py-2 px-4 font-bold">Chutes</td>
                  <td className="py-2 px-4"><MaterialBadge material={c.material} /></td>
                  <td className="py-2 px-4 text-[11px]">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {[...c.sheets].reverse().map((e) => (
                        <span
                          key={e.id}
                          className="inline-flex items-center whitespace-nowrap text-[10px] font-mono px-2 py-0.5 rounded border bg-amber-100/80 text-amber-900 border-amber-200"
                        >
                          {e.quantity} × {e.unit_length_m} m
                        </span>
                      ))}
                    </div>
                  </td>
                  <td className="py-2 px-4"></td>
                  <td className="py-2 px-4 text-right tabular-nums font-bold">{c.quantity}</td>
                  <td className="py-2 px-4 text-right tabular-nums font-bold text-faco-orange">{c.length_m.toFixed(2)} m</td>
                  <td className="py-2 px-4 text-right">-</td>
                  <td className="py-2 px-4 text-right">-</td>
                  <td className="py-2 px-4 text-right">
                    <DeleteButton
                      title={`Supprimer les chutes (${c.material})`}
                      onClick={() => handleDeleteGroup(c.material, null)}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

    </div>
  );
};
