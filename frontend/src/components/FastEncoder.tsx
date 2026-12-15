import React, { useState, useRef, useEffect, useMemo, useCallback } from 'react';
import { OrderSnapshot, useOrderHistory } from '../utils/useOrderHistory';
import { OrderLines, OrderLineDraft } from './OrderLines';
import { SendStep } from './SendStep';
import type { CutResult } from './OptimizerTab';
import { AppTab, NextStep, StepIntro } from './Header';
import type { CoilArticleChoice, CoilSummaryEntry, CoilSummaryResponse, D365OrderResponse } from '../api';
import {
  Calculator,
  Plus,
  Filter,
  Info,
} from 'lucide-react';
import {
  CoilEntry,
  EncodedEntry,
  SheetPreset,
  ShapedPiece,
  STANDARD_MATERIALS,
  DEFAULT_MATERIAL,
} from '../types';
import {
  optimizerApi,
  ApiError,
  BreakdownOption,
  FastEncoderEntryResponse,
  PieceCutDetail,
  PiecesSummaryResponse,
  MaterialChoice,
  useReference,
} from '../api';
import {
  D365_ORDER_RE,
  clearSavedOrder,
  loadSavedOrder,
  postToExtension,
  saveOrder,
} from '../utils/d365Bridge';
import { printBoundSheet } from '../utils/boundSheetPrint';
import { WorkshopCalculator } from './WorkshopCalculator';
import { VisualPreEncoderModal } from './VisualPreEncoderModal';
import { CoilCalculator } from './CoilCalculator';
import { OrderBar } from './OrderBar';
import {
  CELL_SHARED_EDGE,
  DeleteButton,
  MaterialFilterButtons,
  Notice,
  ROW_SHARED,
  SharedBadge,
  KpiStrip,
  useDeleteAction,
  useNotify,
  CardTitle,
  MaterialBadge,
  CoilsChoice,
  CoilsChoiceDialog,
  NoCoilsChoice,
  NoCoilsDialog,
  NoPiecesChoice,
  NoPiecesDialog,
} from './ui';
import { MaterialPicker, resolveMaterial } from './MaterialPicker';

// Envoi depuis ① avec une découpe valable : ses bobines et chutes ne partent pas d'ici
const CUT_NOT_FROM_STEP1 = 'Bobines de la découpe non envoyées : elles partent depuis ③ Envoyer vers D365.';

const CUT_TO_REDO =
  'Découpe à refaire (page rechargée ou pièces changées). Repassez par ② Découper.';

interface FastEncoderProps {
  view: 'input' | 'send';
  cutResult: CutResult | null;
  onTransferToOptimizer: (pieces: ShapedPiece[], coilWidths: Record<string, number[]>) => void;
  onStep: (tab: AppTab, direct?: boolean) => void;
  registerGoToCut: (fn: () => void) => void;
  // Remontés à App pour l'impression du plan de ② (n° de commande, découpe à refaire)
  onOrderState?: (orderNumber: string, cutToRedo: boolean) => void;
  // Bobines et chutes saisies en ① : reprises dans « Feuilles à sortir du stock » de l'étape ②
  onManualCoils?: (coils: CoilSummaryEntry[]) => void;
  // Plus aucune pièce en ① (commande vidée)
  onPiecesEmptied?: () => void;
}

// Réponse de la route corniche, rangée par pièce : lignes bobine rendues et refus (texte du backend)
type CornicheResult = { lines: Map<string, CoilEntry[]>; refused: Map<string, string> };

export const FastEncoder: React.FC<FastEncoderProps> = ({ view, cutResult, onTransferToOptimizer, onStep, registerGoToCut, onOrderState, onManualCoils, onPiecesEmptied }) => {
  const [preset, setPreset] = useState<SheetPreset>('DEV_PIECE');
  // Feuille en cours sauvegardée dans le navigateur (survit à F5), effacée par « Vider »
  const [savedSheet] = useState(() => loadSavedOrder());
  const [entriesHistory, setEntriesHistory] = useState<EncodedEntry[]>(() => savedSheet?.pieces ?? []);
  const entriesRef = useRef(entriesHistory);
  entriesRef.current = entriesHistory;
  // Saisies Bobine : gardées ici pour partir avec la commande et survivre à F5
  const [coilEntries, setCoilEntries] = useState<CoilEntry[]>(() => savedSheet?.coils ?? []);
  // Codes AR choisis pour les bobines (matière + largeur), communs à ① et ③ ; vide = codes par défaut du backend
  const [coilArticles, setCoilArticles] = useState<CoilArticleChoice[]>(() => savedSheet?.coilArticles ?? []);
  // article null = retour au code par défaut (le choix est retiré)
  const changeCoilArticle = useCallback((material: string, width: number, article: string | null) => {
    setExtStatus(null); // un refus ou un envoi précédent ne vaut plus pour ce choix
    setCoilArticles((prev) => {
      const others = prev.filter((c) => !(c.material === material && c.width === width));
      if (article === null) return others.length === prev.length ? prev : others;
      const current = prev.find((c) => c.material === material && c.width === width);
      return current?.article === article ? prev : [...others, { material, width, article }];
    });
  }, []);

  // Matière active : clé de groupe rendue par le backend (route material-choice). Les nouvelles saisies la prennent.
  const [activeMaterial, setActiveMaterial] = useState<string>(
    () => savedSheet?.activeMaterial || DEFAULT_MATERIAL
  );
  const reference = useReference();
  // Détail du choix actif (type, matière D365, épaisseur, métal, découpe possible) : lu au backend, jamais composé ici
  const [activeChoice, setActiveChoice] = useState<MaterialChoice | null>(null);
  // Choix affiché dans le sélecteur pas encore validé par le backend (« Choix à finir : épaisseur ») : saisie bloquée
  const [materialPending, setMaterialPending] = useState<string | null>(null);
  // Matières des lignes (pièces et bobines) refusées par le backend au chargement : texte -> message. Lignes rouges, à corriger.
  const [badMaterials, setBadMaterials] = useState<Record<string, string>>({});
  // Tableau recalculé par le backend (pieces-summary) à chaque changement des saisies.
  // On ignore les réponses d'une requête dépassée par une plus récente.
  const [summary, setSummary] = useState<PiecesSummaryResponse | null>(null);
  const summaryRequestRef = useRef(0);
  // Matières des lignes sauvegardées relues au backend au chargement (sans lignes : rien à vérifier)
  const [materialsChecked, setMaterialsChecked] = useState<boolean>(
    () => !savedSheet || (savedSheet.pieces.length === 0 && savedSheet.coils.length === 0)
  );
  // Matière des bobines : toujours un métal connu (les bobines ne se saisissent que sur les 13 matières)
  const [coilMaterial, setCoilMaterial] = useState<string>(DEFAULT_MATERIAL);

  // N° de commande D365 et envoi vers l'extension « Façonote → D365 »
  const [orderNumber, setOrderNumber] = useState<string>(() => savedSheet?.orderNumber ?? '');
  const [isSendingToExt, setIsSendingToExt] = useState<boolean>(false);
  const [extStatus, setExtStatus] = useState<{ kind: 'success' | 'error' | 'warning'; message: string } | null>(null);
  const orderInputRef = useRef<HTMLInputElement>(null);
  const sendOrderInputRef = useRef<HTMLInputElement>(null);
  const [coilSendCounts, setCoilSendCounts] = useState<{ coils: number; chutes: number }>({ coils: 0, chutes: 0 });
  // Matières des lignes Bobine saisies (réponse coil-summary), pour la boîte « Le tableau des bobines n'est pas vide »
  const [coilMaterials, setCoilMaterials] = useState<string[]>([]);
  // Choix « Ajouter à la découpe » : valable pour ces lignes bobine-là (une ligne changée = question reposée)
  const [coilsAddedFor, setCoilsAddedFor] = useState<CoilEntry[] | null>(null);
  // Boîte ouverte au passage à ② (cut) ou au clic sur Envoyer (send)
  const [coilsQuestion, setCoilsQuestion] = useState<'cut' | 'send' | null>(null);
  // Envoi depuis ① sans ligne bobine ou chute : la boîte « Aucune bobine » est ouverte
  const [noCoilsQuestion, setNoCoilsQuestion] = useState(false);
  // Envoi depuis ① avec des bobines mais aucune pièce : la boîte « Aucune pièce » est ouverte
  const [noPiecesQuestion, setNoPiecesQuestion] = useState(false);
  // Une découpe comptait pour cette commande (sauvegardé) : perdue (F5) ou périmée = « Découpe à refaire »
  const [cutDone, setCutDone] = useState<boolean>(() => savedSheet?.cutDone ?? false);
  const notify = useNotify();

  // 3-case input states
  const [inputDev, setInputDev] = useState<string>('');
  const [inputLength, setInputLength] = useState<string>('2.0');
  const [inputQuantity, setInputQuantity] = useState<string>('1');
  const [lengthUnit, setLengthUnit] = useState<'m' | 'mm'>('m');

  // Suppressions : confirmation Oui / Non et message communs à tout le site
  const deleteAction = useDeleteAction();

  // Alerte « même dév dans une autre matière » après une saisie
  const [sharedWarning, setSharedWarning] = useState<string | null>(null);
  const pendingSharedCheckRef = useRef<{ dev: number; material: string } | null>(null);

  // Visual Pre-Encoder Modal State
  const [isVisualModalOpen, setIsVisualModalOpen] = useState<boolean>(false);

  // Live feedback banner
  const [lastFeedback, setLastFeedback] = useState<{
    success: boolean;
    message: string;
    boundMatched?: number;
    executionTimeMs?: number;
  } | null>(() =>
    savedSheet && savedSheet.pieces.length > 0
      ? { success: true, message: `Commande restaurée : ${savedSheet.pieces.length} ligne(s) pièce retrouvée(s).` }
      : null
  );

  // API loading & auto-calepinage alternatives
  const [isSubmitting, setIsSubmitting] = useState<boolean>(false);
  const [breakdownAlternatives, setBreakdownAlternatives] = useState<BreakdownOption[]>([]);

  // Multi-material & view mode states
  const [selectedMaterialFilter, setSelectedMaterialFilter] = useState<string>('ALL');
  const [hideEmptyBounds, setHideEmptyBounds] = useState<boolean>(true);

  // Refs for smooth Tab/Enter navigation between the 3 boxes
  const devRef = useRef<HTMLInputElement>(null);
  const lengthRef = useRef<HTMLInputElement>(null);
  const qtyRef = useRef<HTMLInputElement>(null);
  const addBtnRef = useRef<HTMLButtonElement>(null);

  // Navigation clavier entre les 3 cases (Dév → Quantité → Longueur) :
  // Entrée = case suivante, et sur Longueur : ajout direct. Maj+Entrée = case précédente.
  // Flèches gauche/droite au bord du texte = case voisine. Le bouton Ajouter : Tab ou souris.
  const pieceFields = [devRef, qtyRef, lengthRef];
  const focusField = (ref: React.RefObject<HTMLInputElement | null>) => {
    ref.current?.focus();
    ref.current?.select();
  };
  const handlePieceFieldKeys = (index: number) => (e: React.KeyboardEvent<HTMLInputElement>) => {
    const input = e.currentTarget;
    const len = input.value.length;
    const atStart = input.selectionStart === 0 && input.selectionEnd === 0;
    const atEnd = input.selectionStart === len && input.selectionEnd === len;

    if (e.key === 'Enter') {
      e.preventDefault();
      if (e.shiftKey) {
        if (index > 0) focusField(pieceFields[index - 1]);
      } else if (index === 0 && inputDev.includes('/')) {
        // Saisie rapide "dév/longueur" : validation directe
        handleSubmitEntry();
      } else if (index < pieceFields.length - 1) {
        focusField(pieceFields[index + 1]);
      } else {
        handleSubmitEntry();
      }
    } else if (e.key === 'ArrowRight' && atEnd && index < pieceFields.length - 1) {
      e.preventDefault();
      focusField(pieceFields[index + 1]);
    } else if (e.key === 'ArrowLeft' && atStart && index > 0) {
      e.preventDefault();
      focusField(pieceFields[index - 1]);
    }
  };

  // Focus Dev input on load
  useEffect(() => {
    devRef.current?.focus();
  }, []);

  // La matière active est relue au backend : au chargement (sauvegarde), puis à chaque changement.
  // Texte illisible (ancienne sauvegarde) : matière de départ et message, jamais un zinc silencieux.
  // Panne réseau ou serveur : nouvel essai toutes les 4 s, saisie bloquée en attendant.
  const materialCheckedRef = useRef(false);
  const [materialRetry, setMaterialRetry] = useState(0);
  const [linesRetry, setLinesRetry] = useState(0);
  const materialUnread = activeChoice === null || activeChoice.material !== activeMaterial;
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    resolveMaterial(activeMaterial)
      .then((choice) => {
        if (!active) return;
        setActiveChoice(choice);
        setCoilMaterial(choice.metal);
        if (!materialCheckedRef.current) {
          materialCheckedRef.current = true;
          if (choice.material !== activeMaterial) {
            setActiveMaterial(choice.material);
            setLastFeedback({
              success: true,
              message: `Matière sauvegardée « ${activeMaterial} » ramenée à ${choice.material}.`,
            });
          }
        }
      })
      .catch((err) => {
        if (!active) return;
        setActiveChoice(null);
        // Refus du backend (422) : la matière sauvegardée est illisible, on repart du défaut.
        // Panne réseau ou serveur : la matière active ne change pas, le message le dit, et on réessaie.
        if (err instanceof ApiError && err.status === 422) {
          if (!materialCheckedRef.current && activeMaterial !== DEFAULT_MATERIAL) {
            materialCheckedRef.current = true;
            setActiveMaterial(DEFAULT_MATERIAL);
            setLastFeedback({ success: false, message: `${err.message} Choisissez la matière avant de saisir.` });
          }
        } else {
          setLastFeedback({
            success: false,
            message: `Matière « ${activeMaterial} » non vérifiée, nouvel essai dans 4 s : ${err instanceof Error ? err.message : 'erreur inconnue'}`,
          });
          timer = setTimeout(() => setMaterialRetry((n) => n + 1), 4000);
        }
      });
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [activeMaterial, materialRetry]);

  // Preset switch
  const handlePresetChange = (newPreset: SheetPreset) => {
    setPreset(newPreset);
    setLastFeedback(null);
  };
  const isCoilMode = preset === 'DEV_BOBINE';

  // Annuler / rétablir sur plusieurs niveaux (lignes pièces et bobines de la commande)
  const orderSnapshot = useMemo<OrderSnapshot>(
    () => ({ pieces: entriesHistory, coils: coilEntries, coilArticles }),
    [entriesHistory, coilEntries, coilArticles]
  );
  const restoreSnapshot = useCallback((snap: OrderSnapshot) => {
    setEntriesHistory(snap.pieces);
    setCoilEntries(snap.coils);
    setCoilArticles(snap.coilArticles);
  }, []);
  const orderHistory = useOrderHistory(orderSnapshot, restoreSnapshot);
  // Commande vide (lignes supprimées une à une) : la suivante repart des codes AR par défaut.
  // Pas un niveau d'historique de plus : Annuler rend les lignes avec leur choix.
  const { absorbNext } = orderHistory;
  useEffect(() => {
    if (entriesHistory.length > 0 || coilEntries.length > 0 || coilArticles.length === 0) return;
    absorbNext();
    setCoilArticles([]);
  }, [entriesHistory, coilEntries, coilArticles, absorbNext]);

  // Au chargement, chaque matière distincte des lignes sauvegardées (pièces et bobines) est relue par le backend
  // (material-choice) : un ancien texte libre (« zinc noir 0.8 ») est ramené à sa matière, et le dit ; un refus (422)
  // laisse la ligne telle quelle, en rouge avec le message. Jamais de remplacement silencieux, jamais de ligne perdue.
  useEffect(() => {
    if (materialsChecked) return;
    const pieceTexts = new Set(entriesHistory.map((e) => e.material).filter(Boolean));
    const coilTexts = new Set(coilEntries.map((e) => e.material).filter(Boolean));
    const texts = [...new Set([...pieceTexts, ...coilTexts])];
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    Promise.all(
      texts.map((t) =>
        resolveMaterial(t).then(
          (choice) => ({ t, choice, err: null as unknown }),
          (err: unknown) => ({ t, choice: null, err })
        )
      )
    ).then((results) => {
      if (!alive) return;
      const pieceMap: Record<string, string> = {};
      const coilMap: Record<string, string> = {};
      const bad: Record<string, string> = {};
      const notes: string[] = [];
      let unreachable: string | null = null;
      for (const r of results) {
        if (r.choice) {
          if (pieceTexts.has(r.t) && r.choice.material !== r.t) {
            pieceMap[r.t] = r.choice.material;
            notes.push(`« ${r.t} » → ${r.choice.material}`);
          }
          if (coilTexts.has(r.t)) {
            if (r.choice.metal !== r.t) {
              coilMap[r.t] = r.choice.metal;
              if (!pieceMap[r.t]) notes.push(`« ${r.t} » → ${r.choice.metal}`);
            }
          }
        } else if (r.err instanceof ApiError && r.err.status === 422) {
          bad[r.t] = r.err.message;
        } else {
          unreachable = r.err instanceof Error ? r.err.message : 'erreur inconnue';
        }
      }
      if (unreachable) {
        // Rien n'est changé à moitié : tout est relu au prochain essai
        setLastFeedback({
          success: false,
          message: `Matières des lignes non vérifiées, nouvel essai dans 4 s : ${unreachable}`,
        });
        timer = setTimeout(() => setLinesRetry((n) => n + 1), 4000);
        return;
      }
      const piecesChanged = Object.keys(pieceMap).length > 0;
      const coilsChanged = Object.keys(coilMap).length > 0;
      if (piecesChanged || coilsChanged) {
        orderHistory.absorbNext();
        if (piecesChanged)
          setEntriesHistory((prev) => prev.map((e) => (pieceMap[e.material] ? { ...e, material: pieceMap[e.material] } : e)));
        if (coilsChanged)
          setCoilEntries((prev) => prev.map((e) => (coilMap[e.material] ? { ...e, material: coilMap[e.material] } : e)));
      }
      setBadMaterials(bad);
      setMaterialsChecked(true);
      const badTexts = Object.keys(bad);
      if (badTexts.length > 0) {
        setLastFeedback({
          success: false,
          message:
            (notes.length > 0 ? `Matières ramenées : ${notes.join(' ; ')}. ` : '') +
            `Matière refusée : ${Object.values(bad).join(' ')} Les lignes concernées restent en rouge : corrigez-les.`,
        });
      } else if (notes.length > 0) {
        setLastFeedback({ success: true, message: `Matières de la feuille restaurée ramenées : ${notes.join(' ; ')}.` });
      }
    });
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [linesRetry]);
  const handleUndo = () => {
    const text = orderHistory.undo();
    if (text) notify(`Annulé : ${text}`);
  };
  const handleRedo = () => {
    const text = orderHistory.redo();
    if (text) notify(`Rétabli : ${text}`);
  };
  // Ctrl+Z / Ctrl+Y (ou Ctrl+Maj+Z) hors d'un champ de saisie, quand le Calculateur est affiché
  const rootRef = useRef<HTMLDivElement>(null);
  const undoKeysRef = useRef({ handleUndo, handleRedo });
  undoKeysRef.current = { handleUndo, handleRedo };
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
      if (!rootRef.current || rootRef.current.offsetParent === null) return;
      const el = e.target as HTMLElement | null;
      if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || el.isContentEditable)) return;
      const key = e.key.toLowerCase();
      if (key === 'z' && !e.shiftKey) {
        e.preventDefault();
        undoKeysRef.current.handleUndo();
      } else if (key === 'y' || (key === 'z' && e.shiftKey)) {
        e.preventDefault();
        undoKeysRef.current.handleRedo();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  // Ajoute à l'historique des saisies déjà calculées par le backend
  const addEncodedEntries = (encoded: FastEncoderEntryResponse[]) => {
    const now = new Date().toLocaleTimeString();
    const stamp = Date.now();
    const newEntries: EncodedEntry[] = encoded.map((entry, i) => ({
      id: `entry-${stamp}-${i}-${Math.random().toString(36).substring(2, 6)}`,
      rawInput: entry.raw_input,
      dev: entry.dev,
      lengthExpression: `${entry.quantity} × ${entry.unit_length_m}m`,
      unitLength: entry.unit_length_m,
      quantity: entry.quantity,
      evaluatedLength: entry.total_length_m,
      matchedBound: entry.matched_bound,
      isChute: false,
      material: entry.material,
      timestamp: now,
    }));
    // L'historique est affiché du plus récent au plus ancien
    setEntriesHistory((prev) => [...newEntries.reverse(), ...prev]);
    // Vérifié quand le backend a recalculé le tableau
    const last = encoded[encoded.length - 1];
    pendingSharedCheckRef.current = last ? { dev: last.dev, material: last.material } : null;
  };

  // Saisie : tous les calculs sont faits par le backend.
  // - 3 cases : quick-encode lit chaque case séparément (développé, quantité, longueur)
  // - format rapide "dév/longueur" dans la 1re case : quick-encode avec l'expression complète
  // - quantité 0 : auto-métrage (quick-encode pour lire les cases, auto-breakdown, pieces-encode)
  const handleSubmitEntry = async (
    overrideDev?: string,
    overrideLen?: string,
    overrideQty?: string
  ) => {
    const devStr = overrideDev !== undefined ? overrideDev : inputDev;
    const lenStr = overrideLen !== undefined ? overrideLen : inputLength;
    const qtyStr = overrideQty !== undefined ? overrideQty : inputQuantity;

    // Le choix de matière affiché n'est pas validé : la pièce partirait avec l'ancienne matière
    if (materialPending) {
      setLastFeedback({ success: false, message: `${materialPending}. Terminez le choix de matière avant d’ajouter la pièce.` });
      return;
    }
    if (materialUnread) {
      setLastFeedback({ success: false, message: 'Matière en cours de vérification : réessayez dans un instant.' });
      return;
    }

    if (!devStr.trim()) {
      setLastFeedback({
        success: false,
        message: 'Saisissez le DEV en mm (ex : 175).',
      });
      devRef.current?.focus();
      return;
    }

    const isQuickFormat = devStr.includes('/');
    const parsedQty = qtyStr.trim() === '' ? 1 : parseInt(qtyStr, 10);
    if (!isQuickFormat && (isNaN(parsedQty) || parsedQty < 0)) {
      setLastFeedback({ success: false, message: 'Quantité invalide : nombre entier (0 = métrage automatique).' });
      qtyRef.current?.focus();
      return;
    }

    setIsSubmitting(true);
    setBreakdownAlternatives([]);

    try {
      // Cas 1 : quantité 0 -> auto-métrage du métrage linéaire (Section 3.2 du CDC)
      if (!isQuickFormat && parsedQty === 0) {
        const check = await optimizerApi.quickEncode({
          dev_expr: devStr.trim(),
          quantity: 0,
          length_expr: lenStr.trim(),
          material: activeMaterial,
          length_unit: lengthUnit,
        });
        const dev = check.data.dev;
        const totalMeters = check.data.unit_length_m;

        const currentPiecesForEngine = (summary?.bound_rows ?? [])
          .filter((row) => !row.is_empty)
          .map((row, idx) => ({
            id: `p-${idx}`,
            label: `Pièce borne ${row.bound}mm`,
            dev: row.bound,
            length: 2.0,
            quantity: Math.min(row.quantity || 1, 1000),
            material: row.material,
          }));

        const breakdownResp = await optimizerApi.autoBreakdown({
          total_meters: totalMeters,
          current_pieces: currentPiecesForEngine,
          target_material: activeMaterial,
        });
        const breakdown = breakdownResp.data;
        setBreakdownAlternatives(breakdown.alternatives || []);

        const encoded = await optimizerApi.piecesEncode({
          items: [
            {
              dev,
              quantity: breakdown.quantity,
              unit_length_m: breakdown.length,
              material: activeMaterial,
              label: `DEV ${dev} · ${breakdown.quantity} pièces × ${breakdown.length} m (total ${totalMeters} m)`,
            },
          ],
        });
        addEncodedEntries(encoded.data.entries);

        setLastFeedback({
          success: true,
          message: `Métrage de ${totalMeters} m réparti : ${breakdown.quantity} pièces de ${breakdown.length} m (${breakdown.reason})`,
          executionTimeMs: breakdownResp.executionTimeMs,
        });

        setInputDev('');
        setInputLength('2.0');
        setInputQuantity('1');
        devRef.current?.focus();
        return;
      }

      // Cas 2 : saisie normale
      const apiResult = await optimizerApi.quickEncode(
        isQuickFormat
          ? { raw_input: devStr.trim(), material: activeMaterial, length_unit: lengthUnit, preset: 'DEV_PIECE' }
          : {
              dev_expr: devStr.trim(),
              quantity: parsedQty,
              length_expr: lenStr.trim() || '2.0',
              material: activeMaterial,
              length_unit: lengthUnit,
            }
      );

      const entry = apiResult.data;
      addEncodedEntries([entry]);

      setLastFeedback({
        success: true,
        message: `Ajouté : DEV ${entry.dev} mm · ${entry.quantity} × ${entry.unit_length_m} m = ${entry.total_length_m} m [${entry.material}] → borne ${entry.matched_bound} mm${entry.weight_net_kg === null ? '' : ` · ${entry.weight_net_kg} kg`}`,
        boundMatched: entry.matched_bound,
        executionTimeMs: apiResult.executionTimeMs,
      });

      setInputDev('');
      devRef.current?.focus();
    } catch (err: any) {
      const errorMsg =
        err instanceof ApiError
          ? err.message
          : err.message || 'Calcul impossible.';
      setLastFeedback({
        success: false,
        message: errorMsg,
      });
      devRef.current?.focus();
    } finally {
      setIsSubmitting(false);
    }
  };

  // Variante d'auto-métrage : remplace la dernière saisie, recalculée par le backend
  const handleApplyAlternative = async (alt: BreakdownOption) => {
    const last = entriesHistory[0];
    const devToUse = last?.dev || 175;
    const material = last ? last.material : activeMaterial;
    try {
      const res = await optimizerApi.piecesEncode({
        items: [
          {
            dev: devToUse,
            quantity: alt.quantity,
            unit_length_m: alt.length,
            material,
            label: `DEV ${devToUse} · ${alt.label}`,
          },
        ],
      });
      const removedCoils = last ? cornicheLinesOf(new Set([last.id])).length : 0;
      if (last) {
        setEntriesHistory((prev) => prev.filter((e) => e.id !== last.id));
        dropLinked(new Set([last.id]));
      }
      addEncodedEntries(res.data.entries);
      setLastFeedback({
        success: true,
        message: `Plan de découpe appliqué : ${alt.quantity} pièces de ${alt.length} m (total ${alt.total_produced} m)${removedCoils > 0 ? ` · ${removedCoils} ${removedCoils > 1 ? 'lignes bobine' : 'ligne bobine'} Corniche retirée${removedCoils > 1 ? 's' : ''}` : ''}`,
      });
      setBreakdownAlternatives([]);
    } catch (err) {
      const message = err instanceof Error ? err.message : 'erreur inconnue';
      setLastFeedback({ success: false, message: `Plan de découpe refusé : ${message}` });
    }
  };

  // Corniche : la route rend les lignes bobine de chaque pièce marquée. Le site ne calcule rien, il copie ces lignes.
  const cornicheCalls = useRef(0);
  const [cornicheBusy, setCornicheBusy] = useState(false);
  // Texte de blocage tant qu'un appel de la route est en cours (envoi et découpe refusés), sinon null
  const cornicheBlock = (): string | null =>
    cornicheBusy ? 'Calcul de la corniche en cours : réessayez dans un instant.' : null;

  // Appel de la route pour ces pièces. Rend les lignes par pièce et les refus par pièce ; rejette si le réseau tombe.
  // Ne touche à aucun état de la commande.
  const fetchCornicheLines = async (pieces: EncodedEntry[]): Promise<CornicheResult> => {
    const result: CornicheResult = { lines: new Map(), refused: new Map() };
    if (pieces.length === 0) return result;
    cornicheCalls.current += 1;
    setCornicheBusy(true);
    try {
      const res = await optimizerApi.dedicatedSheets({
        pieces: pieces.map((e) => ({
          id: e.id,
          dev: e.dev,
          quantity: e.quantity || 1,
          unit_length_m: e.unitLength,
          material: e.material,
        })),
      });
      const time = new Date().toLocaleTimeString('fr-BE');
      for (const sheet of res.data.sheets) {
        result.lines.set(
          sheet.entry_id,
          sheet.lines.map((l, i) => ({
            id: `coil-corniche-${Date.now()}-${i}-${Math.random().toString(36).slice(2, 6)}`,
            width: l.width,
            quantity: l.quantity,
            unitLength: l.unit_length_m,
            totalLength: l.total_length_m,
            material: sheet.material,
            isChute: false,
            cornicheOf: sheet.entry_id,
            time,
          }))
        );
      }
      for (const err of res.data.errors) result.refused.set(err.entry_id, err.message);
      return result;
    } finally {
      cornicheCalls.current -= 1;
      if (cornicheCalls.current === 0) setCornicheBusy(false);
    }
  };
  const cornicheFailure = (err: unknown) =>
    `Corniche impossible : ${err instanceof Error ? err.message : 'erreur inconnue'}`;

  // Pose pièces et lignes dans le même tour (une seule entrée Ctrl+Z). Les lignes liées à une pièce prennent la place
  // de la première ancienne, sinon sont ajoutées en tête. Pièce refusée : drapeau et lignes retirés. Rend les refus.
  const applyCorniche = (update: (prev: EncodedEntry[]) => EncodedEntry[], result: CornicheResult): string[] => {
    // Pendant l'appel, la pièce a pu être supprimée, décochée ou annulée (Ctrl+Z) : seules les pièces encore
    // présentes et marquées corniche (état à jour lu dans le ref) reçoivent leurs lignes
    const stillMarked = new Set(update(entriesRef.current).filter((e) => e.corniche === true).map((e) => e.id));
    setEntriesHistory((prev) =>
      update(prev).map((item) => {
        if (!result.refused.has(item.id)) return item;
        const { corniche: _off, ...rest } = item;
        return rest;
      })
    );
    setCoilEntries((prev) => {
      let next = prev;
      for (const id of [...result.lines.keys(), ...result.refused.keys()]) {
        if (!stillMarked.has(id) && !result.refused.has(id)) continue;
        const fresh = result.lines.get(id) ?? [];
        const at = next.findIndex((c) => c.cornicheOf === id);
        const rest = next.filter((c) => c.cornicheOf !== id);
        next = at === -1 ? [...fresh, ...rest] : [...rest.slice(0, at), ...fresh, ...rest.slice(at)];
      }
      return next;
    });
    return [...result.refused.values()];
  };

  // Lignes bobine liées à ces pièces (comptées pour le message de suppression)
  const cornicheLinesOf = (ids: Set<string>) => coilEntries.filter((c) => c.cornicheOf !== undefined && ids.has(c.cornicheOf));
  const withLinked = (what: string, ids: Set<string>) => {
    const n = cornicheLinesOf(ids).length;
    return n > 0 ? `${what} et ${n} ${n > 1 ? 'lignes bobine' : 'ligne bobine'} Corniche` : what;
  };
  const dropLinked = (ids: Set<string>) => setCoilEntries((prev) => prev.filter((c) => !(c.cornicheOf !== undefined && ids.has(c.cornicheOf))));

  // Bouton « Corniche » d'une ligne : allumer = la route rend la ligne bobine (refus : message, rien ne change) ;
  // éteindre = drapeau et lignes retirés, sans appel
  const handleToggleCorniche = async (id: string) => {
    const entry = entriesHistory.find((e) => e.id === id);
    if (!entry) return;
    if (entry.corniche) {
      setEntriesHistory((prev) =>
        prev.map((item) => {
          if (item.id !== id) return item;
          const { corniche: _off, ...rest } = item;
          return rest;
        })
      );
      dropLinked(new Set([id]));
      return;
    }
    try {
      const result = await fetchCornicheLines([entry]);
      const refusal = result.refused.get(id);
      if (refusal !== undefined) {
        setLastFeedback({ success: false, message: refusal });
        return;
      }
      applyCorniche((prev) => prev.map((item) => (item.id === id ? { ...item, corniche: true } : item)), result);
    } catch (err) {
      setLastFeedback({ success: false, message: cornicheFailure(err) });
    }
  };

  // Correction d'une ligne sur place : le backend relit et recalcule la ligne, qui garde sa place.
  const handleSaveEntry = async (entryId: string, draft: OrderLineDraft): Promise<string | null> => {
    const qty = parseInt(draft.quantity, 10);
    if (!draft.main.trim() || isNaN(qty) || qty < 1) {
      return 'DEV et quantité (1 ou plus) obligatoires.';
    }
    try {
      const res = await optimizerApi.quickEncode({
        dev_expr: draft.main.trim(),
        quantity: qty,
        length_expr: draft.unitLength.trim() || '2.0',
        material: draft.material,
        length_unit: 'm',
      });
      const e = res.data;
      const correct = (item: EncodedEntry): EncodedEntry => ({
        ...item,
        rawInput: e.raw_input,
        dev: e.dev,
        lengthExpression: `${e.quantity} × ${e.unit_length_m}m`,
        unitLength: e.unit_length_m,
        quantity: e.quantity,
        evaluatedLength: e.total_length_m,
        matchedBound: e.matched_bound,
        material: e.material,
      });
      const apply = (prev: EncodedEntry[]) => prev.map((item) => (item.id === entryId ? correct(item) : item));
      const current = entriesHistory.find((item) => item.id === entryId);
      // Pièce corniche : la route recalcule sa ligne avec les valeurs rendues, avant tout changement d'état
      let refusals: string[] = [];
      if (current?.corniche) refusals = applyCorniche(apply, await fetchCornicheLines([correct(current)]));
      else setEntriesHistory(apply);
      pendingSharedCheckRef.current = { dev: e.dev, material: e.material };
      setLastFeedback(
        refusals.length > 0
          ? { success: false, message: refusals.join(' ') }
          : {
              success: true,
              message: `Ligne corrigée : DEV ${e.dev} mm · ${e.quantity} × ${e.unit_length_m} m = ${e.total_length_m} m [${e.material}]`,
              boundMatched: e.matched_bound,
            }
      );
      return null;
    } catch (err) {
      return err instanceof Error ? err.message : 'Correction refusée par le calcul.';
    }
  };

  // Changement de matière d'une ligne, d'un lot ou de tout : le backend recalcule borne et poids de chaque saisie,
  // ou refuse (ex. JD hors 430, 530, 600). Refus = aucune ligne changée, message affiché.
  const changeMaterial = async (ids: string[], material: string): Promise<boolean> => {
    if (materialPending) {
      setLastFeedback({ success: false, message: `Matière non changée : ${materialPending}.` });
      return false;
    }
    const set = new Set(ids);
    const targets = entriesHistory.filter((e) => set.has(e.id));
    if (targets.length === 0) return false;
    const encodable = targets.filter((e) => !e.isChute && e.dev > 0);
    try {
      const res =
        encodable.length > 0
          ? await optimizerApi.piecesEncode({
              items: encodable.map((e) => ({
                dev: e.dev,
                quantity: e.quantity || 1,
                unit_length_m: e.unitLength,
                material,
                label: `DEV ${e.dev} mm · ${e.quantity || 1} × ${e.unitLength} m`,
              })),
            })
          : null;
      const byId = new Map<string, FastEncoderEntryResponse>();
      encodable.forEach((e, i) => {
        if (res) byId.set(e.id, res.data.entries[i]);
      });
      const apply = (prev: EncodedEntry[]) =>
        prev.map((item) => {
          if (!set.has(item.id)) return item;
          const r = byId.get(item.id);
          return r ? { ...item, material: r.material, matchedBound: r.matched_bound } : { ...item, material };
        });
      // Pièces corniche : la route recalcule leurs lignes avec la nouvelle matière, avant tout changement d'état
      const cornicheTargets = apply(targets).filter((t) => t.corniche && !t.isChute && t.dev > 0);
      const cornicheResult = await fetchCornicheLines(cornicheTargets);
      const refusals = applyCorniche(apply, cornicheResult);
      const shown = res && res.data.entries.length > 0 ? res.data.entries[0].material : material;
      setLastFeedback({
        success: true,
        message:
          ids.length === entriesHistory.length && ids.length > 1
            ? `Toutes les lignes passent en : ${shown}`
            : `${ids.length} ${ids.length > 1 ? 'lignes passent' : 'ligne passe'} en : ${shown}`,
      });
      if (refusals.length > 0) setLastFeedback({ success: false, message: refusals.join(' ') });
      return true;
    } catch (err) {
      const message = err instanceof Error ? err.message : 'erreur inconnue';
      setLastFeedback({ success: false, message: `Matière non changée (aucune ligne modifiée) : ${message}` });
      return false;
    }
  };

  // Toutes les saisies prennent la matière active
  const handleApplyActiveMaterialToAll = () => {
    void changeMaterial(entriesHistory.map((e) => e.id), activeMaterial);
  };

  // Actions sur plusieurs lignes cochées (le tableau est recalculé par le backend)
  const handleBulkMaterial = (ids: string[], material: string) => {
    void changeMaterial(ids, material);
  };

  // Chaque copie se place juste au-dessus de sa ligne d'origine
  const handleBulkDuplicate = async (ids: string[]) => {
    const set = new Set(ids);
    const stamp = Date.now();
    const now = new Date().toLocaleTimeString();
    const copyOf = new Map<string, EncodedEntry>();
    entriesHistory.forEach((item, i) => {
      if (set.has(item.id))
        copyOf.set(item.id, { ...item, id: `entry-${stamp}-d${i}-${Math.random().toString(36).substring(2, 6)}`, timestamp: now });
    });
    const duplicate = (prev: EncodedEntry[]) =>
      prev.flatMap((item) => (set.has(item.id) && copyOf.has(item.id) ? [copyOf.get(item.id)!, item] : [item]));
    const cornicheCopies = [...copyOf.values()].filter((c) => c.corniche && !c.isChute && c.dev > 0);
    let refusals: string[] = [];
    if (cornicheCopies.length > 0) {
      // Chaque copie corniche reçoit ses propres lignes. Panne : copie refusée, rien ne change.
      try {
        refusals = applyCorniche(duplicate, await fetchCornicheLines(cornicheCopies));
      } catch (err) {
        setLastFeedback({ success: false, message: `Copie refusée. ${cornicheFailure(err)}` });
        return;
      }
    } else {
      setEntriesHistory(duplicate);
    }
    setLastFeedback(
      refusals.length > 0
        ? { success: false, message: refusals.join(' ') }
        : { success: true, message: `${ids.length} ${ids.length > 1 ? 'lignes dupliquées' : 'ligne dupliquée'}` }
    );
  };

  const handleBulkDelete = (ids: string[]) => {
    const set = new Set(ids);
    deleteAction(
      withLinked(`${ids.length} ${ids.length > 1 ? 'lignes pièce' : 'ligne pièce'}`, set),
      () => {
        setEntriesHistory((prev) => prev.filter((e) => !set.has(e.id)));
        dropLinked(set);
      },
      true
    );
  };

  // Suppression d'une saisie de l'historique (le tableau est recalculé par le backend)
  const handleDeleteHistoryEntry = (entryId: string) => {
    const entry = entriesHistory.find((e) => e.id === entryId);
    if (!entry) return;
    deleteAction(
      withLinked(`la ligne ${entry.dev} mm · ${entry.quantity || 1} × ${entry.unitLength} m`, new Set([entryId])),
      () => {
        setEntriesHistory((prev) => prev.filter((e) => e.id !== entryId));
        dropLinked(new Set([entryId]));
      },
      true
    );
  };

  // Vider l'onglet Pièce : seulement les pièces (le n° et les bobines restent)
  const handleClearPieces = () => {
    if (entriesHistory.length === 0) return;
    deleteAction(withLinked('toutes les lignes pièce', new Set(entriesHistory.map((e) => e.id))), () => {
      setEntriesHistory([]);
      dropLinked(new Set(entriesHistory.map((e) => e.id)));
      setLastFeedback(null);
      setSharedWarning(null);
      devRef.current?.focus();
    });
  };

  // Vider les bobines seulement (les pièces et le n° restent)
  const handleClearCoils = () => {
    if (coilEntries.length === 0) return;
    deleteAction(
      'toutes les lignes bobine',
      () => {
        setCoilEntries([]);
        setCoilArticles([]);
        setCoilsAddedFor(null);
      },
      true
    );
  };

  // Vider la commande : pièces, bobines, n°, sauvegarde. Avec un n° valide, la commande est aussi vidée dans l'extension.
  const handleClearOrder = () => {
    if (entriesHistory.length === 0 && coilEntries.length === 0 && !orderNumber) return;
    const order = D365_ORDER_RE.test(orderNumber) ? orderNumber : null;
    const what = order
      ? `toute la commande (pièces, bobines) et la commande ${order} dans l'extension D365`
      : 'toute la commande (pièces, bobines, n° de commande)';
    deleteAction(what, () => {
      setEntriesHistory([]);
      setCoilEntries([]);
      setCoilArticles([]);
      setCoilsAddedFor(null);
      setCutDone(false);
      setOrderNumber('');
      clearSavedOrder();
      setLastFeedback(null);
      setSharedWarning(null);
      setExtStatus(null);
      if (order) {
        postToExtension({ type: 'CLEAR', orderNumber: order })
          .then((reply) =>
            setExtStatus(
              reply.type === 'ACK'
                ? { kind: 'success', message: reply.message || `Commande ${order} vidée de l'extension.` }
                : { kind: 'error', message: `Extension : ${reply.error || 'erreur inconnue'}` }
            )
          )
          .catch((err: Error) => setExtStatus({ kind: 'warning', message: err.message }));
      }
    });
  };

  // Envoi vers l'extension : la commande est assemblée par le backend (groupes, version, erreurs)
  const handleSendToExtension = async () => {
    const focusOrder = () => (view === 'send' ? sendOrderInputRef : orderInputRef).current?.focus();
    const order = orderNumber.trim();
    if (!D365_ORDER_RE.test(order)) {
      setExtStatus({ kind: 'error', message: 'N° de commande D365 invalide : CC suivi de 11 chiffres (ex. CC26000236736).' });
      focusOrder();
      return;
    }
    if (cutToRedo) {
      setExtStatus({ kind: 'error', message: CUT_TO_REDO });
      return;
    }
    const cornicheProblem = cornicheBlock();
    if (cornicheProblem) {
      setExtStatus({ kind: 'error', message: `Envoi refusé. ${cornicheProblem}` });
      return;
    }
    // Bobines saisies et découpe valable : jamais de choix silencieux
    if (coilsChoicePending) {
      setCoilsQuestion('send');
      return;
    }
    if (sendCoilStatus === 'loading' || sendCoilStatus === 'error') {
      setExtStatus({
        kind: 'error',
        message:
          sendCoilStatus === 'loading'
            ? 'Calcul des bobines en cours : réessayez dans un instant.'
            : `Calcul des bobines impossible (${sendSummaryHere?.error}). Cliquez sur Réessayer, l'envoi reste bloqué.`,
      });
      return;
    }
    await sendNow(order, coilEntries);
  };

  // Envoi depuis ① : les pièces et les lignes Bobine saisies seulement, jamais la découpe.
  // Sans aucune ligne bobine ou chute : boîte « Aucune bobine » (Envoyer par défaut, Découper, Annuler).
  // Bobines sans aucune pièce : boîte « Aucune pièce » (Envoyer les bobines par défaut, Annuler).
  const handleSendFromInput = () => {
    const order = orderNumber.trim();
    if (!D365_ORDER_RE.test(order)) {
      setExtStatus({ kind: 'error', message: 'N° de commande D365 invalide : CC suivi de 11 chiffres (ex. CC26000236736).' });
      orderInputRef.current?.focus();
      return;
    }
    const cornicheProblem = cornicheBlock();
    if (cornicheProblem) {
      setExtStatus({ kind: 'error', message: `Envoi refusé. ${cornicheProblem}` });
      return;
    }
    // Corniche seule : sa bobine est déjà dans ①, pas de question
    if (entriesHistory.some((e) => !e.isChute && e.dev > 0 && !e.corniche) && typedCoils.length === 0) {
      setNoCoilsQuestion(true);
      return;
    }
    if (!hasPieces && coilEntries.length > 0) {
      setNoPiecesQuestion(true);
      return;
    }
    void sendNow(order, coilEntries, false);
  };
  const handleNoPiecesChoice = (choice: NoPiecesChoice) => {
    setNoPiecesQuestion(false);
    if (choice === 'send') void sendNow(orderNumber.trim(), coilEntries, false);
  };
  const handleNoCoilsChoice = (choice: NoCoilsChoice) => {
    setNoCoilsQuestion(false);
    if (choice === 'send') void sendNow(orderNumber.trim(), coilEntries, false);
    else if (choice === 'cut') goToCut();
  };

  // Pièces de ①, lignes Bobine (coils) et, si withCut et la découpe est valable, ses bobines et chutes
  // (le backend additionne)
  const sendNow = async (order: string, coils: CoilEntry[], withCut = true) => {
    const refusedText = refusedMessage(summary?.invalid_entries ?? []);
    if (refusedText) {
      setExtStatus({ kind: 'error', message: `Envoi refusé. ${refusedText}` });
      return;
    }
    const cornicheProblem = cornicheBlock();
    if (cornicheProblem) {
      setExtStatus({ kind: 'error', message: `Envoi refusé. ${cornicheProblem}` });
      return;
    }
    const useCut = withCut && cutValid;
    // Envoi depuis ① alors qu'une découpe valable existe : le dire dans le message d'envoi
    const cutLeftBehind = !withCut && cutValid;
    if (entriesHistory.filter((e) => !e.isChute && e.dev > 0).length === 0 && coils.length === 0 && !useCut) {
      setExtStatus({ kind: 'error', message: 'Rien à envoyer : saisissez des pièces ou des bobines.' });
      return;
    }
    setIsSendingToExt(true);
    setExtStatus(null);
    try {
      const res = await optimizerApi.d365Order({
        order_number: order,
        pieces: buildSummaryPayload().entries,
        coils: coilPayload(coils),
        ...(coilArticles.length > 0 ? { coil_articles: coilArticles } : {}),
        ...(useCut ? { cut_coils: cutResult!.coils, cut_chute_pieces: cutResult!.chutePieces } : {}),
      });
      // Envoi direct : l'extension remplace la commande qu'elle a déjà pour ce n°
      await sendPrepared(res.data, cutLeftBehind);
    } catch (err) {
      const message = err instanceof Error ? err.message : 'erreur inconnue';
      setExtStatus({ kind: 'error', message });
    } finally {
      setIsSendingToExt(false);
    }
  };

  // Transmet à l'extension ce que le backend a préparé (route d365-order)
  const sendPrepared = async (data: D365OrderResponse, cutLeftBehind = false) => {
    const { groups, version, errors, warnings, order_number: order } = data;
    if (errors.length > 0) {
      setExtStatus({ kind: 'error', message: errors.map((e) => e.message).join(' ') });
      return;
    }
    const reply = await postToExtension(
      { type: 'SEND', sentAt: new Date().toISOString(), orderNumber: order, groups },
      version
    );
    if (reply.type !== 'ACK') {
      const detail = reply.error || 'envoi refusé';
      setExtStatus({
        kind: 'error',
        message: /Version de message non gérée/.test(detail)
          ? version === 3
            ? 'Extension trop ancienne pour FSMSPEC, FTO et JD : installer la 0.5.0 (chauve.click/ext). FSM et FSMALU passent toujours.'
            : 'Extension trop ancienne pour les bobines : installer la 0.4.0 (chauve.click/ext). Les pièces seules passent toujours.'
          : `Extension : ${detail}`,
      });
      return;
    }
    const ok = reply.message || `Commande ${order} reçue par l'extension.`;
    const base =
      `${ok} Pré-remplissez maintenant dans D365, matière par matière.` +
      (cutLeftBehind ? ` ${CUT_NOT_FROM_STEP1}` : '');
    if (warnings.length > 0) {
      setExtStatus({ kind: 'warning', message: `${base} ${warnings.map((w) => w.message).join(' ')}` });
    } else {
      setExtStatus({ kind: 'success', message: base });
    }
    notify(ok);
  };

  // Supprimer une ligne Borne × matière du tableau
  const handleResetIntervalRow = (bound: number, targetMaterial?: string) => {
    deleteAction(
      targetMaterial ? `Borne ${bound} mm (${targetMaterial})` : `Borne ${bound} mm`,
      () => {
        const gone = new Set(
          entriesHistory
            .filter((e) => entryBoundById.get(e.id) === bound && (!targetMaterial || e.material === targetMaterial))
            .map((e) => e.id)
        );
        setEntriesHistory((prev) => prev.filter((e) => !gone.has(e.id)));
        dropLinked(gone);
      },
      true
    );
  };

  // Feuille A4 « pièces par borne » (imprimante ou PDF), avec le tableau recalculé à l'instant par le backend
  const [isPrinting, setIsPrinting] = useState<boolean>(false);
  const handlePrintBounds = async () => {
    if (entriesHistory.filter((e) => !e.isChute && e.dev > 0).length === 0) {
      setLastFeedback({ success: false, message: 'Aucune pièce à imprimer : saisissez-les d’abord.' });
      return;
    }
    if (!materialsChecked) {
      setLastFeedback({ success: false, message: 'Matières des lignes en cours de vérification : réessayez dans un instant.' });
      return;
    }
    // Une ligne refusée manquerait sur la feuille : on n'imprime pas avant correction
    const stale = refusedMessage(summary?.invalid_entries ?? []);
    if (stale) {
      setLastFeedback({ success: false, message: `Impression refusée. ${stale}` });
      return;
    }
    setIsPrinting(true);
    try {
      const fresh = await optimizerApi.piecesSummary(buildSummaryPayload());
      const refused = refusedMessage(fresh.data.invalid_entries);
      if (refused) {
        setLastFeedback({ success: false, message: `Impression refusée. ${refused}` });
        return;
      }
      printBoundSheet(fresh.data, D365_ORDER_RE.test(orderNumber) ? orderNumber : '');
    } catch (err) {
      const message = err instanceof Error ? err.message : 'erreur inconnue';
      setLastFeedback({ success: false, message: `Impression impossible : ${message}` });
    } finally {
      setIsPrinting(false);
    }
  };

  // Vers la découpe : chaque matière sous sa matière de calcul (champ metal du tableau, rendu par le backend).
  // Pièces identiques (même dév, longueur, matière) regroupées. Rend false si rien n'est parti.
  const handleTransfer = (): boolean => {
    if (!summary) {
      setLastFeedback({ success: false, message: 'Le tableau se calcule encore : réessayez dans un instant.' });
      return false;
    }
    // Une ligne refusée manquerait dans la découpe, sans un mot : on refuse tant qu'il en reste
    const refusedText = refusedMessage(summary.invalid_entries);
    if (refusedText) {
      setLastFeedback({ success: false, message: `Découpe refusée. ${refusedText}` });
      return false;
    }
    const metalByKey = new Map(summary.materials.map((m) => [m.material, m.metal]));
    // Largeurs de bobine proposées à l'étape ② (matières sans code AR comprises)
    const coilWidths = Object.fromEntries(summary.materials.map((m) => [m.metal, m.coil_widths_mm]));
    const activePieces: ShapedPiece[] = [];
    const nonChuteEntries = entriesHistory.filter((e) => !e.isChute && e.dev > 0);
    // Une saisie toute fraîche n'est pas encore dans le tableau : on attend, on ne la laisse pas de côté
    const known = new Set(summary.materials.map((m) => m.material));
    if (nonChuteEntries.some((e) => !known.has(e.material))) {
      setLastFeedback({ success: false, message: 'Le tableau se calcule encore : réessayez dans un instant.' });
      return false;
    }

    const pieceMap = new Map<
      string,
      { dev: number; length: number; quantity: number; bound: number | undefined; material: string; corniche: boolean }
    >();
    // L'historique est du plus récent au plus ancien : on envoie dans l'ordre de saisie
    for (const entry of [...nonChuteEntries].reverse()) {
      const metal = metalByKey.get(entry.material);
      if (!metal) continue;
      const key = `${entry.dev}-${entry.unitLength}-${metal}-${entry.corniche ? 'C' : ''}`;
      const existing = pieceMap.get(key);
      if (existing) {
        existing.quantity += entry.quantity || 1;
      } else {
        pieceMap.set(key, {
          dev: entry.dev,
          length: entry.unitLength,
          quantity: entry.quantity || 1,
          bound: entryBoundById.get(entry.id),
          material: metal,
          corniche: entry.corniche === true,
        });
      }
    }

    let idx = 1;
    pieceMap.forEach((val) => {
      activePieces.push({
        id: `transf-entry-${idx++}-${Date.now()}`,
        label: val.corniche ? `Corniche DEV ${val.dev} mm` : `Façonnage DEV ${val.dev} mm`,
        dev: val.dev,
        length: val.length,
        quantity: val.quantity,
        bends: 2,
        material: val.material,
        // Corniche : hors découpe (sa matière vient de la ligne bobine de ①), jamais dans le plan
        ...(val.corniche ? { sourceType: 'MANUEL' as const, corniche: true } : {}),
        workshopSplitReason: val.corniche
          ? 'Corniche : bobine ajoutée en ①'
          : `Saisie Calculateur : ${val.quantity} pièces × ${val.length} m` +
            (val.bound !== undefined ? ` (Borne ≤ ${val.bound} mm)` : ''),
      });
    });

    if (activePieces.length === 0) {
      setLastFeedback({
        success: false,
        message: 'Saisissez d’abord des pièces.',
      });
      return false;
    }

    onTransferToOptimizer(activePieces, coilWidths);
    return true;
  };
  // Étape 2 : les pièces partent vers la découpe seulement si elles ont changé depuis le dernier passage
  // (sinon les choix faits dans la découpe, comme les chutes, sont gardés)
  const lastTransferredRef = useRef<EncodedEntry[] | null>(null);
  // Découpe valable : faite sur ces pièces de ① (depuis le dernier F5), avec des bobines ou des chutes
  const hasPieces = entriesHistory.some((e) => !e.isChute && e.dev > 0);
  const cutValid =
    hasPieces &&
    cutResult !== null &&
    (cutResult.coils.length > 0 || cutResult.allManual) &&
    lastTransferredRef.current !== null &&
    lastTransferredRef.current === entriesHistory;
  // Une découpe comptait mais n'est plus valable (F5, pièces changées) : envoi bloqué jusqu'à une nouvelle découpe
  const cutToRedo = cutDone && hasPieces && !cutValid;
  useEffect(() => {
    onOrderState?.(orderNumber, cutToRedo);
  }, [orderNumber, cutToRedo, onOrderState]);
  useEffect(() => {
    onManualCoils?.(coilPayload(coilEntries));
  }, [coilEntries, onManualCoils]);
  useEffect(() => {
    if (cutValid) setCutDone(true);
    else if (!hasPieces) setCutDone(false);
  }, [cutValid, hasPieces]);
  const noPieceLeft = entriesHistory.length === 0;
  // Plus aucune pièce (commande vidée) : ② oublie les pièces mises hors découpe
  useEffect(() => {
    if (noPieceLeft) onPiecesEmptied?.();
  }, [noPieceLeft]);
  // Bobines saisies et découpe valable sans choix pour ces lignes : la question est posée avant l'envoi
  // Lignes tapées : sans les lignes de corniche (rendues par la route), hors de la question et de « Vider ».
  // Sans corniche, c'est coilEntries lui-même : rien ne change.
  const typedCoils = useMemo(
    () => (coilEntries.some((e) => e.cornicheOf !== undefined) ? coilEntries.filter((e) => e.cornicheOf === undefined) : coilEntries),
    [coilEntries]
  );
  const coilsChosen = typedCoils.length > 0 && coilsAddedFor === typedCoils;
  // Pièces hors découpe : les bobines saisies sont les leurs, elles s'ajoutent à la découpe sans question
  const hasManualPieces = cutResult?.hasManual ?? false;
  const coilsChoicePending = cutValid && !hasManualPieces && typedCoils.length > 0 && !coilsChosen;

  const continueToCut = () => {
    // Pièces déjà passées et découpe valable : on garde les choix faits dans la découpe (chutes)
    if (!hasPieces || (lastTransferredRef.current === entriesHistory && cutValid)) {
      onStep('optimizer', true);
      return;
    }
    if (handleTransfer()) lastTransferredRef.current = entriesHistory;
  };
  const goToCut = () => {
    const cornicheProblem = cornicheBlock();
    if (cornicheProblem) {
      setLastFeedback({ success: false, message: `Découpe refusée. ${cornicheProblem}` });
      return;
    }
    if (hasPieces && typedCoils.length > 0 && !coilsChosen && !hasManualPieces) {
      setCoilsQuestion('cut');
      return;
    }
    continueToCut();
  };
  // Réponse de la boîte : Vider (lignes Bobine retirées, Ctrl+Z les remet), Ajouter, ou Annuler (rien ne change)
  const handleCoilsChoice = (choice: CoilsChoice) => {
    const origin = coilsQuestion;
    setCoilsQuestion(null);
    if (choice === 'cancel' || origin === null) return;
    if (choice === 'clear') {
      const n = typedCoils.length;
      // Les lignes de corniche restent : elles appartiennent à leur pièce
      setCoilEntries((prev) => prev.filter((e) => e.cornicheOf !== undefined));
      setCoilsAddedFor(null);
      // Ctrl+Z ne marche qu'à l'étape ① : le dire quand on n'y reste pas (découpe, ou écran ③)
      const away = origin === 'cut' || view === 'send';
      notify(`Supprimé : ${n} ${n > 1 ? 'lignes bobine ou chute' : 'ligne bobine ou chute'}${away ? ' (Ctrl+Z à l’étape ①)' : ''}`);
      if (origin === 'send') {
        // Pas d'envoi d'office après Vider : l'opérateur relit puis clique Envoyer
        setExtStatus({ kind: 'warning', message: 'Bobines saisies vidées. Cliquez sur Envoyer vers D365 pour envoyer les bobines et chutes de la découpe.' });
        return;
      }
    } else {
      setCoilsAddedFor(typedCoils);
    }
    if (origin === 'cut') continueToCut();
    else sendNow(orderNumber.trim(), coilEntries);
  };
  registerGoToCut(goToCut);


  const coilPayload = (coils: CoilEntry[]) =>
    [...coils]
      .filter((e) => badMaterials[e.material] === undefined)
      .reverse()
      .map((e) => ({
        id: e.id,
        width: e.width,
        quantity: e.quantity,
        unit_length_m: e.unitLength,
        material: e.material,
      }));
  // Les lignes à matière refusée au chargement n'entrent pas dans le tableau (elles restent en rouge, envoi bloqué)
  const buildSummaryPayload = () => ({
    entries: [...entriesHistory]
      .reverse()
      .filter((e) => !e.isChute && e.dev > 0 && badMaterials[e.material] === undefined)
      .map((e) => ({
        id: e.id,
        dev: e.dev,
        quantity: e.quantity || 1,
        unit_length_m: e.unitLength,
        material: e.material,
      })),
  });
  useEffect(() => {
    // Attend que les matières des lignes sauvegardées soient relues (sinon le calcul se ferait sur des textes périmés)
    if (!materialsChecked) return;
    const requestId = ++summaryRequestRef.current;
    const payload = buildSummaryPayload();
    optimizerApi
      .piecesSummary(payload)
      .then((res) => {
        if (requestId === summaryRequestRef.current) setSummary(res.data);
      })
      .catch((err) => {
        if (requestId !== summaryRequestRef.current) return;
        const message = err instanceof Error ? err.message : 'erreur inconnue';
        setLastFeedback({ success: false, message: `Récapitulatif impossible : ${message}` });
      });
  }, [entriesHistory, badMaterials, materialsChecked]);

  // Sauvegarde de la feuille en cours dans le navigateur
  useEffect(() => {
    saveOrder({
      orderNumber,
      activeMaterial,
      pieces: entriesHistory,
      coils: coilEntries,
      ...(coilArticles.length > 0 ? { coilArticles } : {}),
      ...(cutDone ? { cutDone: true } : {}),
    });
  }, [entriesHistory, coilEntries, coilArticles, orderNumber, activeMaterial, cutDone]);

  // Écran ③ : bobines et chutes qui partiront (saisies, découpe comprise), lues dans coil-summary du backend :
  // comptes d'envoi, et lignes avec leurs codes AR possibles. Le tableau ne vaut que pour la demande qui l'a produit (key) :
  // pendant un recalcul ou après un échec, l'envoi est bloqué.
  const sendCoils = cutValid && !coilsChoicePending ? coilEntries : null;
  const sendCoilRequest =
    view === 'send' && (coilEntries.length > 0 || cutValid)
      ? {
          entries: coilsChoicePending ? [] : coilPayload(coilEntries),
          ...(cutValid && cutResult ? { cut_entries: cutResult.coils } : {}),
          ...(coilArticles.length > 0 ? { coil_articles: coilArticles } : {}),
        }
      : null;
  const sendCoilKey = sendCoilRequest ? JSON.stringify(sendCoilRequest) : null;
  const [sendSummary, setSendSummary] = useState<
    { key: string; data: CoilSummaryResponse | null; error: string | null } | null
  >(null);
  const [sendRetry, setSendRetry] = useState(0);
  useEffect(() => {
    if (sendCoilKey === null) {
      setSendSummary(null);
      return;
    }
    let active = true;
    optimizerApi
      .coilSummary(JSON.parse(sendCoilKey))
      .then((res) => {
        if (active) setSendSummary({ key: sendCoilKey, data: res.data, error: null });
      })
      .catch((err) => {
        if (active)
          setSendSummary({ key: sendCoilKey, data: null, error: err instanceof Error ? err.message : 'erreur inconnue' });
      });
    return () => {
      active = false;
    };
  }, [sendCoilKey, sendRetry]);
  const sendSummaryHere = sendSummary && sendSummary.key === sendCoilKey ? sendSummary : null;
  const sendSummaryFresh = sendSummaryHere?.data ?? null;
  // Les lignes du dernier tableau restent affichées pendant un recalcul (le focus de la liste ne saute pas),
  // mais l'envoi attend le tableau de la demande en cours.
  const sendCoilStatus: 'none' | 'loading' | 'error' | 'ok' =
    sendCoilKey === null ? 'none' : sendSummaryHere === null ? 'loading' : sendSummaryHere.error !== null ? 'error' : 'ok';
  const cutSendCounts =
    sendCoils && sendSummaryFresh
      ? { coils: sendSummaryFresh.d365_coils_to_send ?? 0, chutes: sendSummaryFresh.d365_chutes_to_send ?? 0 }
      : null;

  // Totaux (backend). Surface et poids : au développement réel.
  const totalLengthM = summary?.totals.length_m ?? 0;
  const totalCount = summary?.totals.quantity ?? 0;
  const totalSurfaceM2 = summary?.totals.surface_net_m2 ?? 0;
  const totalWeightEstKg = summary?.totals.weight_net_kg ?? 0;
  // Matières sans métal connu : leur poids n'existe pas (« — »), le total dit « hors … »
  const withoutWeight = summary?.totals.materials_without_weight ?? [];
  const weightSub = `${totalWeightEstKg.toFixed(1)} kg${withoutWeight.length > 0 ? ` · hors ${withoutWeight.join(', ')}` : ''}`;
  // Borne de chaque saisie, rendue par le backend aux bornes du type de sa matière
  const entryBoundById = useMemo(
    () => new Map((summary?.entry_bounds ?? []).map((b) => [b.id, b.bound])),
    [summary]
  );
  // Saisies refusées par leur type (ex. JD hors 430, 530, 600) : en rouge, envoi bloqué par le backend
  const invalidById = useMemo(
    () => ({
      ...Object.fromEntries((summary?.invalid_entries ?? []).map((e) => [e.id, e.message])),
      ...Object.fromEntries(
        entriesHistory.filter((e) => badMaterials[e.material] !== undefined).map((e) => [e.id, badMaterials[e.material]])
      ),
    }),
    [summary, entriesHistory, badMaterials]
  );
  // Lignes refusées (type JD hors 430, 530, 600 ; matière illisible au chargement) : texte à montrer, ou null s'il n'y en a pas.
  // Découpe, impression et envoi restent bloqués tant qu'il y en a (sinon ces lignes manqueraient sans un mot).
  function refusedMessage(invalid: { message: string }[]): string | null {
    const used = (m: string) => badMaterials[m] !== undefined;
    const bad = [...entriesHistory, ...coilEntries].filter((e) => used(e.material));
    const n = invalid.length + bad.length;
    if (n === 0) return null;
    const texts = [...new Set([...invalid.map((e) => e.message), ...bad.map((e) => badMaterials[e.material])])];
    return `${n} ${n > 1 ? 'lignes refusées' : 'ligne refusée'} : ${texts.join(' ')} L'envoi, la découpe et l'impression restent bloqués tant que ${n > 1 ? 'ces lignes ne sont pas corrigées' : 'cette ligne n’est pas corrigée'} (ouvrez « Lignes de la commande »).`;
  }
  const refusedNotice = refusedMessage(summary?.invalid_entries ?? []);

  // Import du scan IA : les pièces sont validées et calculées par le backend (pieces-encode)
  const handleImportPiecesFromVisual = async (
    pieces: ShapedPiece[],
    metadata?: { client?: string; chantier?: string; detectedMaterial?: string }
  ) => {
    if (materialPending) {
      setLastFeedback({ success: false, message: `${materialPending}. Terminez le choix de matière avant d’importer.` });
      return;
    }
    const usable = pieces.filter((p) => p.dev > 0 && p.quantity > 0 && p.length > 0);
    const skipped = pieces.length - usable.length;
    if (usable.length === 0) {
      setLastFeedback({
        success: false,
        message: "Aucun profil exploitable dans l'import (développé, quantité ou longueur manquant).",
      });
      return;
    }

    try {
      const res = await optimizerApi.piecesEncode({
        items: usable.map((p) => ({
          dev: p.dev,
          quantity: p.quantity,
          unit_length_m: p.length,
          material: p.material || activeMaterial,
          label: `[Vision IA] ${p.label} (Dév ${p.dev}mm) · ${p.quantity} pcs × ${p.length}m`,
        })),
      });
      addEncodedEntries(res.data.entries);

      if (metadata?.detectedMaterial && STANDARD_MATERIALS.includes(metadata.detectedMaterial)) {
        setActiveMaterial(metadata.detectedMaterial);
      }

      setLastFeedback({
        success: true,
        message:
          `${usable.length} profil(s) importé(s) et injecté(s) avec succès dans le calculateur !` +
          (skipped > 0 ? ` (${skipped} ignoré(s) : développé, quantité ou longueur manquant)` : ''),
      });
    } catch (err) {
      const message = err instanceof Error ? err.message : 'erreur inconnue';
      setLastFeedback({ success: false, message: `Import IA refusé par le calcul : ${message}` });
    }
  };

  // Lignes du tableau (backend), au format attendu par l'affichage
  const toCuts = (cuts: PieceCutDetail[]) =>
    [...cuts].reverse().map((c) => ({
      id: c.id,
      dev: c.dev,
      quantity: c.quantity,
      unitLength: c.unit_length_m,
      isShared: c.is_shared_dev,
    }));

  // Après une saisie : si le même dév existe dans une autre matière, on prévient
  // (l'information vient du backend : is_shared_dev / shared_with_materials).
  useEffect(() => {
    const pending = pendingSharedCheckRef.current;
    if (!pending || !summary) return;
    const row = summary.dev_rows.find((r) => r.dev === pending.dev && r.material === pending.material);
    if (!row) return;
    pendingSharedCheckRef.current = null;
    setSharedWarning(
      row.is_shared_dev
        ? `Attention : le DEV ${row.dev} mm existe aussi en ${row.shared_with_materials.join(', ')}. Vérifiez la matière avant de continuer.`
        : null
    );
  }, [summary]);

  const tableIntervalRows = (summary?.bound_rows ?? []).map((r) => ({
    id: `bound-${r.bound}-${r.material || 'vide'}`,
    bound: r.bound,
    // Ligne vide : affichée (grisée) avec la matière en cours
    material: r.is_empty ? activeMaterial : r.material,
    metalFamily: r.family,
    count: r.quantity,
    accumulatedLength: r.length_m,
    surface: r.surface_m2,
    // Poids au développé réel (backend) : les lignes font le total en pied
    weightEst: r.weight_net_kg,
    percent: r.percent,
    isMultiMaterialBound: r.is_multi_material_bound,
    hasSharedDev: r.has_shared_dev,
    entries: toCuts(r.cuts),
  }));

  const materialsSummary = (summary?.materials ?? []).map((m) => ({
    material: m.material,
    metalFamily: m.family,
    count: m.quantity,
    lengthM: m.length_m,
    surfaceM2: m.surface_m2,
    weightKg: m.weight_kg,
    percent: m.percent,
  }));

  const toFamily = (f?: { quantity: number; length_m: number; surface_m2: number; weight_kg: number }) => ({
    count: f?.quantity ?? 0,
    lengthM: f?.length_m ?? 0,
    surfaceM2: f?.surface_m2 ?? 0,
    weightKg: f?.weight_kg ?? 0,
  });
  const aluSummary = toFamily(summary?.alu);
  const zincSummary = toFamily(summary?.zinc);

  // Filtres d'affichage (pas de calcul)
  // Matière filtrée qui n'existe plus dans le tableau (lignes supprimées) : retour à « Toutes »
  useEffect(() => {
    if (
      !['ALL', 'ALU', 'ZINC'].includes(selectedMaterialFilter) &&
      summary &&
      !summary.materials.some((m) => m.material === selectedMaterialFilter)
    ) {
      setSelectedMaterialFilter('ALL');
    }
  }, [summary, selectedMaterialFilter]);

  const matchesFilter = (family: string, material: string) =>
    selectedMaterialFilter === 'ALL' ||
    (selectedMaterialFilter === 'ALU' && family === 'ALU') ||
    (selectedMaterialFilter === 'ZINC' && family === 'ZINC') ||
    material === selectedMaterialFilter;

  const filteredIntervalRows = tableIntervalRows.filter((r) => {
    if (hideEmptyBounds && r.accumulatedLength <= 0) return false;
    if (r.count === 0) return selectedMaterialFilter === 'ALL';
    return matchesFilter(r.metalFamily, r.material);
  });

  return (
    <div ref={rootRef} className="space-y-4">
      {coilsQuestion && (
        <CoilsChoiceDialog lines={typedCoils.length} materials={coilMaterials} onChoose={handleCoilsChoice} />
      )}
      {noCoilsQuestion && <NoCoilsDialog cutDone={cutValid} onChoose={handleNoCoilsChoice} />}
      {noPiecesQuestion && <NoPiecesDialog onChoose={handleNoPiecesChoice} />}
      {view === 'send' && (
        <SendStep
          orderNumber={orderNumber}
          onOrderChange={setOrderNumber}
          inputRef={sendOrderInputRef}
          pieceLines={entriesHistory.length}
          coilLines={coilEntries.length}
          coilCount={cutSendCounts ? cutSendCounts.coils : coilEntries.length === 0 || coilsChoicePending ? 0 : coilSendCounts.coils}
          chuteCount={cutSendCounts ? cutSendCounts.chutes : coilEntries.length === 0 || coilsChoicePending ? 0 : coilSendCounts.chutes}
          isSending={isSendingToExt}
          onSend={handleSendToExtension}
          onBack={() => onStep('calculator')}
          coilSource={cutSendCounts && !cutResult?.allManual ? (coilEntries.length > 0 ? 'both' : 'cut') : undefined}
          coilsPending={coilsChoicePending}
          manualWithoutCoils={cutValid && (cutResult?.hasManualOther ?? false) && typedCoils.length === 0}
          coilRows={sendSummary?.data ? sendSummary.data.rows.filter((r) => !r.is_empty) : []}
          coilStatus={sendCoilStatus}
          coilError={sendSummaryHere?.error ?? null}
          onRetryCoils={() => setSendRetry((n) => n + 1)}
          coilArticles={coilArticles}
          onCoilArticleChange={changeCoilArticle}
          cutToRedo={cutToRedo}
          onRedoCut={() => onStep('optimizer')}
        >
          {extStatus && (
            <Notice kind={extStatus.kind} message={extStatus.message} onClose={() => setExtStatus(null)} />
          )}
        </SendStep>
      )}
      <div className={view === 'send' ? 'hidden' : 'space-y-4'}>
      <StepIntro
        step={1}
        title="Saisir la commande"
        hint="Saisissez les pièces et les bobines. Cliquez sur une ligne pour la corriger."
      />
      <OrderBar
        orderNumber={orderNumber}
        onOrderChange={setOrderNumber}
        inputRef={orderInputRef}
        pieceLines={entriesHistory.length}
        coilLines={coilEntries.length}
        coilCount={coilEntries.length === 0 ? 0 : coilSendCounts.coils}
        chuteCount={coilEntries.length === 0 ? 0 : coilSendCounts.chutes}
        isSending={isSendingToExt}
        onSend={handleSendFromInput}
        onOptimize={goToCut}
        onPrint={handlePrintBounds}
        isPrinting={isPrinting}
        onClearPieces={handleClearPieces}
        onClearCoils={handleClearCoils}
        onClearOrder={handleClearOrder}
        onUndo={handleUndo}
        onRedo={handleRedo}
        undoCount={orderHistory.undoCount}
        redoCount={orderHistory.redoCount}
      >
        {cutValid && (
          <div className="px-3 py-2 rounded-lg border border-faco-blue-200 bg-faco-blue-50 text-faco-blue text-xs flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className="flex items-center gap-2">
              <Info className="w-4 h-4 shrink-0" />
              <span>
                Découpe faite : ses bobines et chutes partent depuis ③ Envoyer vers D365, pas d'ici. Si les pièces
                changent, la découpe est à refaire.
              </span>
            </span>
            <button
              type="button"
              onClick={() => onStep('send')}
              className="font-semibold hover:underline cursor-pointer whitespace-nowrap"
            >
              Aller à ③ Envoyer vers D365
            </button>
          </div>
        )}
        {extStatus && (
          <Notice kind={extStatus.kind} message={extStatus.message} onClose={() => setExtStatus(null)} />
        )}
      </OrderBar>


      {/* Compact Input & Controls Card */}
      <div className="faco-card bg-white border border-slate-200 rounded-xl p-4 shadow-2xs space-y-3.5">
        {/* Ce qu'on saisit : pièces ou bobines (choix principal de l'écran) */}
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-sm font-semibold text-slate-700">Je saisis</span>
          <div className="inline-flex rounded-lg border border-slate-300 overflow-hidden" role="group" aria-label="Type de saisie">
            <button
              type="button"
              onClick={() => handlePresetChange('DEV_PIECE')}
              aria-pressed={!isCoilMode}
              className={`px-4 py-1.5 text-sm font-semibold transition-colors cursor-pointer ${
                !isCoilMode ? 'bg-faco-blue text-white' : 'bg-white text-slate-600 hover:bg-slate-50'
              }`}
            >
              des pièces
            </button>
            <button
              type="button"
              onClick={() => handlePresetChange('DEV_BOBINE')}
              aria-pressed={isCoilMode}
              className={`px-4 py-1.5 text-sm font-semibold border-l border-slate-300 transition-colors cursor-pointer ${
                isCoilMode ? 'bg-faco-blue text-white' : 'bg-white text-slate-600 hover:bg-slate-50'
              }`}
            >
              des bobines
            </button>
          </div>
          <span className="text-xs text-slate-400 hidden md:inline">
            {isCoilMode ? 'Largeur de bobine, quantité, longueur' : 'DEV, quantité, longueur'}
          </span>
        </div>

        {/* Matière et unité */}
        <div className={`flex flex-wrap items-center justify-between gap-3 ${isCoilMode ? '' : 'pb-3 border-b border-slate-100'}`}>
          <MaterialPicker
            reference={reference}
            materialKey={activeMaterial}
            onChoose={(choice) => setActiveMaterial(choice.material)}
            onCommitted={() => devRef.current?.focus()}
            onPendingChange={setMaterialPending}
            reloadKey={activeChoice?.material}
            allowFree
          />

          <div className="flex flex-wrap items-center gap-2">
            {/* Unit switch */}
            <div className="flex bg-slate-100 rounded-lg border border-slate-200 p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setLengthUnit('m')}
                className={`px-2.5 py-1 rounded-md text-xs font-medium transition-colors cursor-pointer ${
                  lengthUnit === 'm'
                    ? 'bg-white text-faco-blue font-semibold shadow-2xs'
                    : 'text-slate-500 hover:text-faco-text'
                }`}
              >
                m
              </button>
              <button
                type="button"
                onClick={() => setLengthUnit('mm')}
                className={`px-2.5 py-1 rounded-md text-xs font-medium transition-colors cursor-pointer ${
                  lengthUnit === 'mm'
                    ? 'bg-white text-faco-blue font-semibold shadow-2xs'
                    : 'text-slate-500 hover:text-faco-text'
                }`}
              >
                mm
              </button>
            </div>


          </div>
        </div>

        <div className={isCoilMode ? 'hidden' : 'space-y-3.5'}>
        {/* The 3 Input Fields Grid */}
        <div className="grid grid-cols-1 sm:grid-cols-4 gap-3 items-end">
          <div>
            <label
              htmlFor="caseDev"
              className="text-[11px] font-semibold text-slate-600 block mb-1"
            >
              {preset === 'DEV_BOBINE' ? 'Largeur de bobine (mm)' : 'DEV (mm)'}
            </label>
            <input
              id="caseDev"
              ref={devRef}
              type="text"
              value={inputDev}
              onChange={(e) => setInputDev(e.target.value)}
              onKeyDown={handlePieceFieldKeys(0)}
              placeholder={preset === 'DEV_BOBINE' ? 'ex : 650 (0 = chute)' : 'ex : 175'}
              className="faco-input w-full bg-slate-50 border border-slate-300 rounded-lg px-3 py-2 text-sm font-mono font-bold text-faco-blue placeholder:text-slate-400 focus:outline-none focus:border-faco-blue focus:bg-white"
            />
          </div>

          <div>
            <label
              htmlFor="caseQty"
              className="text-[11px] font-semibold text-slate-600 block mb-1"
            >
              Qté <span className="text-[10px] font-normal text-slate-400">(0 = métrage auto)</span>
            </label>
            <input
              id="caseQty"
              ref={qtyRef}
              type="text"
              inputMode="numeric"
              value={inputQuantity}
              onChange={(e) => setInputQuantity(e.target.value)}
              onKeyDown={handlePieceFieldKeys(1)}
              placeholder="ex : 4"
              className="faco-input w-full bg-slate-50 border border-slate-300 rounded-lg px-3 py-2 text-sm font-mono font-bold text-faco-text placeholder:text-slate-400 focus:outline-none focus:border-faco-blue focus:bg-white"
            />
          </div>

          <div>
            <label
              htmlFor="caseLength"
              className="text-[11px] font-semibold text-slate-600 block mb-1"
            >
              Longueur ({lengthUnit})
            </label>
            <input
              id="caseLength"
              ref={lengthRef}
              type="text"
              value={inputLength}
              onChange={(e) => setInputLength(e.target.value)}
              onKeyDown={handlePieceFieldKeys(2)}
              placeholder="ex : 2.0"
              className="faco-input w-full bg-slate-50 border border-slate-300 rounded-lg px-3 py-2 text-sm font-mono font-bold text-faco-text placeholder:text-slate-400 focus:outline-none focus:border-faco-blue focus:bg-white"
            />
          </div>

          <div>
            <button
              ref={addBtnRef}
              type="button"
              disabled={isSubmitting || materialPending !== null}
              title={materialPending ?? undefined}
              onClick={() => handleSubmitEntry()}
              onKeyDown={(e) => {
                // Entrée = Ajouter. On bloque la propagation, sinon la calculette d'atelier
                // (raccourcis clavier globaux) intercepte Entrée et annule le clic.
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  e.stopPropagation();
                  if (!isSubmitting) handleSubmitEntry();
                } else if ((e.key === 'Enter' && e.shiftKey) || e.key === 'ArrowLeft') {
                  e.preventDefault();
                  e.stopPropagation();
                  focusField(lengthRef);
                }
              }}
              className="faco-btn w-full py-2 bg-faco-orange hover:bg-faco-orange-hover focus:bg-faco-orange-hover disabled:opacity-50 text-white font-semibold rounded-lg text-sm flex items-center justify-center gap-1.5 transition-colors shadow-2xs cursor-pointer focus:outline-none focus:ring-2 focus:ring-faco-blue focus:ring-offset-2"
            >
              {isSubmitting ? (
                <>
                  <div className="w-3.5 h-3.5 border-2 border-white border-t-transparent rounded-full animate-spin" />
                  <span>Calcul…</span>
                </>
              ) : (
                <>
                  <Plus className="w-4 h-4" />
                  <span>Ajouter</span>
                </>
              )}
            </button>
          </div>
        </div>

        {/* Live Feedback */}
        {lastFeedback && (
          <Notice
            kind={lastFeedback.success ? 'success' : 'error'}
            message={lastFeedback.message}
            onClose={() => setLastFeedback(null)}
          />
        )}
        {sharedWarning && (
          <Notice kind="warning" message={sharedWarning} onClose={() => setSharedWarning(null)} />
        )}
        {refusedNotice && <Notice kind="error" message={refusedNotice} />}
        </div>
      </div>

      {/* Calculateur Bobine (séparé du tableau des pièces) */}
      <div className={isCoilMode ? '' : 'hidden'}>
        <CoilCalculator
          activeMaterial={coilMaterial}
          badMaterials={badMaterials}
          paused={!materialsChecked}
          blockReason={
            materialPending
              ? `${materialPending}. Terminez le choix de matière avant d’ajouter une bobine.`
              : materialUnread
              ? 'Matière en cours de vérification.'
              : null
          }
          lengthUnit={lengthUnit}
          onMaterialChange={setCoilMaterial}
          entries={coilEntries}
          setEntries={setCoilEntries}
          coilArticles={coilArticles}
          onCoilArticleChange={changeCoilArticle}
          onSendCounts={(coils, chutes, materials) => {
            setCoilSendCounts({ coils, chutes });
            setCoilMaterials(materials);
          }}
        />
      </div>

      <div className={isCoilMode ? 'hidden' : 'space-y-4'}>
      {breakdownAlternatives.length > 0 && (
        <div className="bg-white border border-faco-sky/40 rounded-xl p-3 space-y-2 shadow-2xs">
          <div className="text-[11px] font-bold text-faco-blue uppercase tracking-wider flex items-center justify-between">
            <span>Autres plans de découpe :</span>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {breakdownAlternatives.map((alt, idx) => (
              <button
                key={idx}
                type="button"
                onClick={() => handleApplyAlternative(alt)}
                className={`px-2.5 py-1 rounded-md text-xs font-mono transition-all border cursor-pointer ${
                  alt.is_exact
                    ? 'bg-emerald-50 border-emerald-300 text-emerald-800 hover:bg-emerald-100'
                    : 'bg-slate-50 border-slate-200 text-slate-700 hover:bg-slate-100'
                }`}
              >
                {alt.label}
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Lignes de la commande : chaque ligne se corrige sur place */}
      {!isCoilMode && (
        <OrderLines
          mainHeader="DEV (mm)"
          lines={entriesHistory.map((item) => ({
            id: item.id,
            main: item.dev,
            quantity: item.quantity,
            unitLength: item.unitLength,
            totalLength: item.evaluatedLength,
            material: item.material,
            time: item.timestamp,
          }))}
          activeMaterial={activeMaterial}
          onSave={handleSaveEntry}
          onDelete={handleDeleteHistoryEntry}
          onApplyActiveMaterialToAll={handleApplyActiveMaterialToAll}
          onBulkMaterial={handleBulkMaterial}
          onBulkDuplicate={handleBulkDuplicate}
          onBulkDelete={handleBulkDelete}
          rowErrors={invalidById}
          extraColumn={{
            header: 'Corniche',
            title: 'Ajoute en ① une bobine de la largeur qui contient le DEV. La pièce ne passe plus dans la découpe.',
            render: (line) => {
              const entry = entriesHistory.find((e) => e.id === line.id);
              if (!entry || entry.isChute || entry.dev <= 0) return null;
              const marked = entry.corniche === true;
              const linked = coilEntries.find((c) => c.cornicheOf === entry.id);
              return (
                <button
                  type="button"
                  onClick={() => void handleToggleCorniche(entry.id)}
                  aria-pressed={marked}
                  className={`px-2 py-0.5 rounded-md border text-[11px] font-semibold cursor-pointer whitespace-nowrap ${
                    marked
                      ? 'bg-faco-blue text-white border-faco-blue'
                      : 'bg-white text-slate-500 border-slate-200 hover:bg-slate-50'
                  }`}
                >
                  {marked ? (linked ? `Corniche · ${linked.width} mm` : 'Corniche · ligne bobine retirée') : 'Corniche'}
                </button>
              );
            },
          }}
          activePending={materialPending}
          renderMaterialEditor={(value, onChange, onPending) => (
            <MaterialPicker
              reference={reference}
              materialKey={value}
              onChoose={(c) => onChange(c.material)}
              onPendingChange={onPending}
              compact
            />
          )}
        />
      )}

      {/* Chiffres clés (backend) */}
      <KpiStrip
        items={[
          { label: 'Métrage total', value: totalLengthM.toFixed(2), unit: 'm', tone: 'blue' },
          { label: 'Pièces', value: String(totalCount) },
          {
            label: 'Surface et poids',
            value: totalSurfaceM2.toFixed(2),
            unit: 'm²',
            sub: weightSub,
          },
        ]}
      />

      {/* Main Table: Accumulated Intervals & Multi-Material Management */}
      <div className="faco-card bg-white border border-slate-200 rounded-xl overflow-hidden shadow-2xs">
        {/* Table Top Controls Bar */}
        <div className="px-4 py-3 border-b border-slate-200 flex flex-wrap items-center justify-between gap-3 bg-slate-50">
          <div className="flex items-center gap-3 flex-wrap">
            <CardTitle icon={Calculator}>Récapitulatif par borne</CardTitle>

          </div>

          <div className="flex items-center gap-2 flex-wrap">
          </div>
        </div>


        {/* Multi-Material Filter & Distribution Toolbar */}
        {materialsSummary.length > 0 && (
          <div className="px-4 py-2 bg-slate-50 border-b border-slate-200 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-1.5 flex-wrap">
              <span className="text-[11px] font-bold text-slate-500 uppercase tracking-wider flex items-center gap-1">
                <Filter className="w-3 h-3 text-slate-400" />
                <span>Filtrer :</span>
              </span>

              <button
                type="button"
                onClick={() => setSelectedMaterialFilter('ALL')}
                className={`px-2.5 py-1 rounded-md text-xs font-semibold border transition-all cursor-pointer ${
                  selectedMaterialFilter === 'ALL'
                    ? 'bg-faco-blue text-white border-faco-blue shadow-2xs'
                    : 'bg-white text-slate-600 border-slate-200 hover:bg-slate-100'
                }`}
              >
                Toutes ({totalLengthM.toFixed(1)} m · {totalCount} {totalCount > 1 ? 'pièces' : 'pièce'})
              </button>

              {aluSummary.count > 0 && (
                <button
                  type="button"
                  onClick={() => setSelectedMaterialFilter('ALU')}
                  className={`px-2.5 py-1 rounded-md text-xs font-semibold border transition-all cursor-pointer flex items-center gap-1.5 ${
                    selectedMaterialFilter === 'ALU'
                      ? 'bg-faco-blue text-white border-faco-blue shadow-2xs'
                      : 'bg-sky-50 text-faco-blue border-sky-200 hover:bg-sky-100'
                  }`}
                >
                  <span className="px-1.5 py-0.2 bg-faco-blue text-white rounded text-[9px] font-black">
                    ALU
                  </span>
                  <span>
                    {aluSummary.lengthM.toFixed(1)} m ({aluSummary.count} {aluSummary.count > 1 ? 'pièces' : 'pièce'} · {aluSummary.weightKg.toFixed(1)} kg)
                  </span>
                </button>
              )}

              {zincSummary.count > 0 && (
                <button
                  type="button"
                  onClick={() => setSelectedMaterialFilter('ZINC')}
                  className={`px-2.5 py-1 rounded-md text-xs font-semibold border transition-all cursor-pointer flex items-center gap-1.5 ${
                    selectedMaterialFilter === 'ZINC'
                      ? 'bg-slate-700 text-white border-slate-700 shadow-2xs'
                      : 'bg-slate-100 text-slate-800 border-slate-300 hover:bg-slate-200'
                  }`}
                >
                  <span className="px-1.5 py-0.2 bg-slate-700 text-white rounded text-[9px] font-black">
                    ZINC
                  </span>
                  <span>
                    {zincSummary.lengthM.toFixed(1)} m ({zincSummary.count} {zincSummary.count > 1 ? 'pièces' : 'pièce'} · {zincSummary.weightKg.toFixed(1)} kg)
                  </span>
                </button>
              )}

              {/* Filtre par matière précise (Naturel, ATZ, Quartz… et épaisseur séparés) */}
              {materialsSummary.length > 1 && (
                <MaterialFilterButtons
                  unit="pièce"
                  items={materialsSummary.map((m) => ({
                    material: m.material,
                    family: m.metalFamily,
                    lengthM: m.lengthM,
                    count: m.count,
                  }))}
                  selected={selectedMaterialFilter}
                  onSelect={setSelectedMaterialFilter}
                />
              )}
            </div>

            {/* Proportional visual split-bar */}
            {materialsSummary.length > 1 && (
              <div className="flex items-center gap-2 text-xs font-mono text-slate-600">
                <div
                  className="w-32 h-2.5 rounded-full overflow-hidden bg-slate-200 flex border border-slate-300 shrink-0"
                  title="Répartition par matière"
                >
                  {materialsSummary.map((m) => (
                    <div
                      key={m.material}
                      style={{ width: `${m.percent}%` }}
                      title={`${m.material} : ${m.lengthM} m (${m.percent} %)`}
                      className={`h-full ${
                        m.metalFamily === 'ALU'
                          ? 'bg-faco-blue'
                          : m.metalFamily === 'AUTRE'
                          ? 'bg-slate-400'
                          : m.material.includes('Rouge')
                          ? 'bg-rose-500'
                          : 'bg-slate-600'
                      }`}
                    />
                  ))}
                </div>
                <span className="text-[11px] font-bold text-slate-500">
                  {materialsSummary.length} matières actives
                </span>
              </div>
            )}
          </div>
        )}

        {/* Option : masquer les bornes vides */}
        <div className="px-4 py-1.5 bg-slate-50/50 border-b border-slate-100 flex items-center justify-between text-xs text-slate-500">
          <span className="text-[11px]">Bornes standard</span>
          <label className="flex items-center gap-1.5 cursor-pointer text-[11px] font-medium text-slate-600 hover:text-slate-900 select-none">
            <input
              type="checkbox"
              checked={hideEmptyBounds}
              onChange={(e) => setHideEmptyBounds(e.target.checked)}
              className="rounded border-slate-300 text-faco-blue focus:ring-0 cursor-pointer"
            />
            <span>Masquer les bornes vides (0 m)</span>
          </label>
        </div>

        <div
          tabIndex={0}
          role="region"
          aria-label="Récapitulatif par borne"
          className="table-wrapper"
        >
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-100 text-slate-600 font-semibold border-b border-slate-200 uppercase tracking-wider text-[11px]">
                <tr>
                  <th className="py-2.5 px-4">Borne (mm)</th>
                  <th className="py-2.5 px-4">Matière</th>
                  <th className="py-2.5 px-4">Détail des pièces</th>
                  <th className="py-2.5 px-4 text-right">Qté</th>
                  <th className="py-2.5 px-4 text-right">Métrage (m)</th>
                  <th className="py-2.5 px-4 text-right">Part</th>
                  <th className="py-2.5 px-4 text-right">Poids</th>
                  <th className="py-2.5 px-4 text-right"></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 font-mono">
                {filteredIntervalRows.map((row) => {
                  const isHighlighted =
                    lastFeedback?.boundMatched === row.bound &&
                    row.accumulatedLength > 0;
                  const hasSharedDev = row.hasSharedDev;

                  return (
                    <tr
                      key={row.id}
                      className={`transition-colors ${
                        hasSharedDev
                          ? ROW_SHARED
                          : isHighlighted
                          ? 'bg-faco-sky/10 font-semibold'
                          : row.accumulatedLength > 0
                          ? 'bg-white hover:bg-slate-50/80'
                          : 'bg-slate-50/50 hover:bg-slate-50 text-slate-400'
                      }`}
                    >
                      <td className={`py-2 px-4 font-bold text-faco-text ${hasSharedDev ? CELL_SHARED_EDGE : ''}`}>
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span className="tabular-nums font-mono text-sm">{row.bound}</span> mm
                          {hasSharedDev && <SharedBadge label="Même DEV" materials={[]} />}
                        </div>
                      </td>
                      <td className="py-2 px-4">
                        <MaterialBadge material={row.material} muted={row.count === 0} />
                      </td>
                      <td className="py-2 px-4 text-[11px]">
                        {preset === 'DEV_BOBINE' && row.count === 0 ? (
                          <span className="font-sans text-slate-400">
                            {row.bound === 600 && 'Zinc : Naturel · ATZ · Quartz'}
                            {row.bound === 650 && 'Alu 0.7 : RAL 9005 · 7039'}
                            {row.bound === 670 && 'Zinc : Naturel · ATZ · Quartz · Pigmento Rouge'}
                            {row.bound === 750 && 'Zinc : Naturel · ATZ · Quartz'}
                            {row.bound === 1000 && 'Zinc & Alu : toutes nuances'}
                            {row.bound === 1100 && 'Zinc 0.7 / 0.8 : Naturel · ATZ · Quartz'}
                          </span>
                        ) : (
                          <div className="flex flex-wrap items-center gap-1.5">
                            {row.entries.map((entry) => {
                              const isEntryShared = entry.isShared;
                              return (
                                <span
                                  key={entry.id}
                                  className={`inline-flex items-center gap-1 text-[10px] font-mono px-2 py-0.5 rounded border ${
                                    isEntryShared
                                      ? 'bg-amber-100/80 text-amber-900 border-amber-300 font-bold'
                                      : 'bg-slate-100 text-slate-700 border-slate-200'
                                  }`}
                                  title={
                                    isEntryShared
                                      ? `DEV ${entry.dev} mm aussi présent dans d'autres matières`
                                      : undefined
                                  }
                                >
                                  <span className="font-bold text-faco-blue">
                                    {entry.dev}mm
                                  </span>
                                  {isEntryShared && (
                                    <span className="text-[9px] px-1 py-0.2 bg-amber-200 rounded font-black text-amber-900">
                                      Même DEV
                                    </span>
                                  )}
                                  <span className="text-slate-500 font-normal whitespace-nowrap">
                                    ({entry.quantity} × {entry.unitLength} m)
                                  </span>
                                </span>
                              );
                            })}
                            {row.count === 0 && <span className="text-slate-300">-</span>}
                          </div>
                        )}
                      </td>
                      <td className="py-2 px-4 text-right tabular-nums">
                        {row.count > 0 ? (
                          <span className="text-faco-text font-semibold">{row.count}</span>
                        ) : (
                          <span className="text-slate-300">-</span>
                        )}
                      </td>
                      <td className="py-2 px-4 text-right tabular-nums font-bold text-xs">
                        {row.accumulatedLength > 0 ? (
                          <span className="text-faco-blue">
                            {row.accumulatedLength.toFixed(2)} m
                          </span>
                        ) : (
                          <span className="text-slate-300">0.00 m</span>
                        )}
                      </td>
                      <td className="py-2 px-4 text-right tabular-nums text-slate-500">
                        {row.accumulatedLength > 0 ? `${row.percent}%` : '-'}
                      </td>
                      <td className="py-2 px-4 text-right tabular-nums text-slate-600 font-medium">
                        {row.accumulatedLength > 0 ? (
                          row.weightEst === null ? (
                            <span title="Matière sans métal connu : pas de poids">—</span>
                          ) : (
                            `${row.weightEst} kg`
                          )
                        ) : (
                          '-'
                        )}
                      </td>
                      <td className="py-2 px-4 text-right">
                        {row.accumulatedLength > 0 && (
                          <DeleteButton
                            title={`Supprimer la borne ${row.bound} mm (${row.material})`}
                            onClick={() => handleResetIntervalRow(row.bound, row.material)}
                          />
                        )}
                      </td>
                    </tr>
                  );
                })}

              </tbody>
              {/* Total général, aligné sur les colonnes du tableau */}
              <tfoot className="bg-slate-100 text-faco-text font-bold border-t border-slate-200">
                <tr>
                  <td colSpan={3} className="py-2.5 px-4">
                    <span className="uppercase text-[11px] tracking-wider text-faco-blue">Total</span>
                    <span className="ml-3 font-mono text-[11px] font-normal text-slate-600">{totalSurfaceM2.toFixed(2)} m²</span>
                    {materialsSummary.length > 1 && (
                      <div className="text-[10px] font-normal text-slate-500 mt-0.5">
                        {aluSummary.count > 0 && `Alu : ${aluSummary.lengthM} m (${aluSummary.weightKg} kg)`}
                        {aluSummary.count > 0 && zincSummary.count > 0 && ' · '}
                        {zincSummary.count > 0 && `Zinc : ${zincSummary.lengthM} m (${zincSummary.weightKg} kg)`}
                      </div>
                    )}
                  </td>
                  <td className="py-2.5 px-4 text-right font-mono">{totalCount}</td>
                  <td className="py-2.5 px-4 text-right font-mono text-faco-blue text-sm">{totalLengthM.toFixed(2)} m</td>
                  <td className="py-2.5 px-4 text-right font-mono text-slate-500">100%</td>
                  <td className="py-2.5 px-4 text-right font-mono text-faco-blue">
                    {totalWeightEstKg.toFixed(1)} kg
                    {withoutWeight.length > 0 && (
                      <div className="text-[10px] font-normal text-slate-500 whitespace-normal">hors {withoutWeight.join(', ')}</div>
                    )}
                  </td>
                  <td className="py-2.5 px-4"></td>
                </tr>
              </tfoot>
            </table>
        </div>
      </div>

      {/* Workshop Numpad Calculator Widget */}
      <WorkshopCalculator
        onInsertDev={(dev) => {
          setInputDev(dev.toString());
          devRef.current?.focus();
        }}
        onInsertLength={(len) => {
          setInputLength(len.toString());
          lengthRef.current?.focus();
        }}
        onInsertQty={(qty) => {
          setInputQuantity(qty.toString());
          qtyRef.current?.focus();
        }}
        onDirectAddEntry={(dev) => {
          handleSubmitEntry(dev.toString(), inputLength || '2.0', inputQuantity || '1');
        }}
      />

      </div>

      <VisualPreEncoderModal
        isOpen={isVisualModalOpen}
        onClose={() => setIsVisualModalOpen(false)}
        onImportPieces={handleImportPiecesFromVisual}
        currentDefaultMaterial={coilMaterial}
      />

      <NextStep
        label="Suivant : découper"
        onClick={goToCut}
        secondary={
          <button
            type="button"
            onClick={() => {
              onStep('send');
            }}
            className="text-sm text-slate-600 hover:text-faco-blue cursor-pointer"
            title="La découpe est facultative"
          >
            Passer directement à l'envoi
          </button>
        }
      />
      </div>
    </div>
  );
};
