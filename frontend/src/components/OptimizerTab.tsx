import React, { useState, useEffect, useMemo } from 'react';
import {
  FileText,
  Printer,
  RefreshCw,
  CheckCircle2,
  AlertTriangle,
  Info,
  RotateCcw,
  Ban,
} from 'lucide-react';
import { ShapedPiece, OptimizationResult, PieceSource } from '../types';
import { D365_ORDER_RE } from '../utils/d365Bridge';
import { printCutPlan } from '../utils/cutPlanPrint';
import { cleanWorkshopText } from '../utils/textCleaner';
import {
  optimizerApi,
  ApiError,
  mapBackendOptimizationToResult,
  mapShapedPieceToModel,
  useReference,
  SheetsRecapMaterial,
  SheetsRecapTotals,
  StockRecapResponse,
  SheetsCumulMaterial,
  CoilSummaryEntry,
  PieceSummaryEntry,
} from '../api';
import { CuttingPlan2D } from './CuttingPlan2D';
import { AppTab, NextStep, StepIntro } from './Header';
import { CardTitle, KpiStrip, MaterialDot } from './ui';
import { OrderLines } from './OrderLines';

interface OptimizerTabProps {
  initialPieces?: ShapedPiece[];
  onStep?: (tab: AppTab) => void;
  // Bobines et chutes de la découpe, calculées par le backend (calculate.cut_coils), envoyées vers D365.
  // La liste des pièces vient toujours de l'étape ① : ici, lecture seule (sauf le choix bobine / chute).
  onCutResult: (r: CutResult | null) => void;
  // N° de commande de ① (en-tête du plan imprimé) et découpe à refaire (le plan ne correspond plus à ①)
  orderNumber?: string;
  cutToRedo?: boolean;
  // Largeurs de bobine des matières hors référence (sans code AR), rendues par le backend
  coilWidths?: Record<string, number[]>;
  // Bobines et chutes saisies à la main en ①
  manualCoils?: CoilSummaryEntry[];
}

export interface CutResult {
  coils: CoilSummaryEntry[]; // feuilles neuves (largeur > 0) et chutes (largeur 0), telles que rendues par le backend
  chutePieces: PieceSummaryEntry[]; // pièces prises en chute : le backend les retire des DEV
  // Toutes les pièces sont hors découpe : découpe valable, sans bobine ni chute
  allManual: boolean;
  // Au moins une pièce hors découpe : les bobines saisies en ① sont pour elle et s'ajoutent à la découpe
  hasManual: boolean;
  // Au moins une pièce hors découpe qui n'est pas une corniche (la corniche a sa bobine dans ①)
  hasManualOther: boolean;
}

// Valeurs fixes envoyées au calcul (en-tête de la requête, sans effet sur la découpe)
const CLIENT_NAME = 'Client Comptoir Facozinc';
const CHANTIER_REF = 'Chantier Standard';

// Texte d'une ligne selon sa source (pièce scindée entre bobine, chute et hors découpe)
const SPLIT_REASON: Record<PieceSource, string> = {
  BOBINE: 'Débit sur bobine mère',
  RACK_SCRAP: 'Prélèvement sur chute rack',
  MANUEL: 'Hors découpe, bobine saisie à la main',
};
const splitReason = (source: PieceSource, n: number) => `${SPLIT_REASON[source]} (${n} pièce${n > 1 ? 's' : ''})`;
const ID_SUFFIX: Record<PieceSource, string> = { BOBINE: 'bobine', RACK_SCRAP: 'chute', MANUEL: 'manuel' };

// Clé d'une pièce de ① (pièces identiques regroupées) : retrouver un choix « hors découpe » après une nouvelle saisie
const pieceKey = (p: ShapedPiece) => `${p.dev}|${p.length}|${p.material ?? ''}|${p.corniche ? 'C' : ''}`;

// Nouvelle liste venue de ① : les pièces déjà mises hors découpe le restent (jamais plus que la nouvelle quantité)
function keepManual(next: ShapedPiece[], previous: ShapedPiece[]): ShapedPiece[] {
  const manual = new Map<string, number>();
  for (const p of previous) {
    if (p.sourceType === 'MANUEL') manual.set(pieceKey(p), (manual.get(pieceKey(p)) ?? 0) + p.quantity);
  }
  return next.flatMap((p) => {
    const out = Math.min(manual.get(pieceKey(p)) ?? 0, p.quantity);
    if (out === 0) return [p];
    const aside: ShapedPiece = { ...p, quantity: out, sourceType: 'MANUEL', workshopSplitReason: splitReason('MANUEL', out) };
    if (out === p.quantity) return [aside];
    return [{ ...p, quantity: p.quantity - out }, { ...aside, id: `${p.id}-manuel` }];
  });
}

const NO_WIDTHS: Record<string, number[]> = {};
const NO_COILS: CoilSummaryEntry[] = [];

// Poids nul = poids inconnu (métal ou épaisseur sans valeur) : jamais affiché comme 0 kg
const fmtKg = (kg: number) => (kg > 0 ? `${kg.toFixed(1)} kg` : '—');

// Rappel sous la liste : les pièces se changent à l'étape ①
const PIECES_FROM_STEP1 = 'La liste des pièces vient de ① Saisir : ajoutez, corrigez ou supprimez les pièces là-bas.';

export const OptimizerTab: React.FC<OptimizerTabProps> = ({ initialPieces = [], onStep, onCutResult, orderNumber = '', cutToRedo = false, coilWidths = NO_WIDTHS, manualCoils = NO_COILS }) => {
  // Pieces to optimize
  const [pieces, setPieces] = useState<ShapedPiece[]>([]);

  // Largeurs rendues avec ces pièces (matières sans code AR)
  const [pieceWidths, setPieceWidths] = useState<Record<string, number[]>>(NO_WIDTHS);

  // Selected default material for optimization
  const [selectedMaterial, setSelectedMaterial] = useState<string>('Zinc Naturel 0.7');

  // Largeurs de bobines : données de référence du backend. L'opérateur peut en désactiver.
  const reference = useReference();
  // Largeurs désactivées, propres à chaque matière (clé = nom de matière)
  const [disabledWidthsByMat, setDisabledWidthsByMat] = useState<Record<string, number[]>>({});

  // Réemploi intelligent des chutes générées dans le même débit (ex: pièce 3.5m découpée dans chute 4m)
  const [useGeneratedScraps, setUseGeneratedScraps] = useState<boolean>(true);
  // Chutes du débit à garder au lieu de les réemployer (identifiants rendus par le moteur)
  const [keptScraps, setKeptScraps] = useState<{ id: string; label: string }[]>([]);
  // Chutes gardées qui n'existent plus dans le plan (leur tôle a changé), rendues par le moteur
  const [lostScrapIds, setLostScrapIds] = useState<string[]>([]);
  const lostScraps = keptScraps.filter((k) => lostScrapIds.includes(k.id));
  const handleKeepScrap = (scrapId: string, keep: boolean, label = '') => {
    setKeptScraps((prev) => {
      const others = prev.filter((k) => k.id !== scrapId);
      return keep ? [...others, { id: scrapId, label }] : others;
    });
    setActionNotice(keep ? 'Chute gardée : ses pièces sont replacées ailleurs.' : 'Chute de nouveau disponible pour les autres pièces.');
  };
  const [hoveredPieceId, setHoveredPieceId] = useState<string | null>(null);

  const handleMovePieceUnits = (
    pieceId: string,
    targetSource: PieceSource,
    requestedCount: number = 1
  ) => {
    setPieces((prev) => {
      const idx = prev.findIndex((p) => p.id === pieceId);
      if (idx === -1) return prev;

      const targetPiece = prev[idx];
      // Corniche : toujours hors découpe, aucun déplacement
      if (targetPiece.corniche) return prev;
      const currentSource = targetPiece.sourceType || 'BOBINE';
      if (currentSource === targetSource) return prev;

      const moveQty = Math.min(targetPiece.quantity, Math.max(1, requestedCount));
      const remainingQty = targetPiece.quantity - moveQty;
      const targetMat = targetPiece.material || selectedMaterial;

      // Chercher une ligne "sœur" existante (même dév, longueur, matière, libellé, plis) dans la destination
      const sisterIdx = prev.findIndex(
        (item, i) =>
          i !== idx &&
          !item.corniche &&
          (item.sourceType || 'BOBINE') === targetSource &&
          item.dev === targetPiece.dev &&
          Math.abs(item.length - targetPiece.length) < 0.001 &&
          (item.material || selectedMaterial) === targetMat &&
          item.label === targetPiece.label &&
          (item.bends ?? 2) === (targetPiece.bends ?? 2)
      );

      const next = [...prev];

      if (remainingQty === 0) {
        if (sisterIdx !== -1) {
          const sister = next[sisterIdx];
          const newTotal = sister.quantity + moveQty;
          next[sisterIdx] = {
            ...sister,
            quantity: newTotal,
            workshopSplitReason: splitReason(targetSource, newTotal),
          };
          next.splice(idx, 1);
        } else {
          next[idx] = {
            ...targetPiece,
            sourceType: targetSource,
            workshopSplitReason: splitReason(targetSource, moveQty),
          };
        }
      } else {
        // Scission partielle : on décrémente la ligne d'origine de moveQty
        next[idx] = {
          ...targetPiece,
          quantity: remainingQty,
          originalTotalLengthRequested: undefined,
          workshopSplitReason: splitReason(currentSource, remainingQty),
        };

        if (sisterIdx !== -1) {
          const sister = next[sisterIdx];
          const newTotal = sister.quantity + moveQty;
          next[sisterIdx] = {
            ...sister,
            quantity: newTotal,
            workshopSplitReason: splitReason(targetSource, newTotal),
          };
        } else {
          const newSister: ShapedPiece = {
            ...targetPiece,
            id: `${targetPiece.id}-${ID_SUFFIX[targetSource]}-${Date.now()}-${Math.floor(Math.random() * 1000)}`,
            quantity: moveQty,
            sourceType: targetSource,
            originalTotalLengthRequested: undefined,
            workshopSplitReason: splitReason(targetSource, moveQty),
          };
          const insertPos = targetSource === 'BOBINE' ? idx : idx + 1;
          next.splice(insertPos, 0, newSister);
        }
      }

      return next;
    });

    const pObj = pieces.find((p) => p.id === pieceId);
    if (pObj) {
      const actualMoved = Math.min(pObj.quantity, Math.max(1, requestedCount));
      if (targetSource === 'RACK_SCRAP') {
        setActionNotice(
          `${actualMoved} pièce(s) "${pObj.label}" (${pObj.dev} mm) passée(s) en chute rack atelier.`
        );
      } else if (targetSource === 'MANUEL') {
        setActionNotice(
          `${actualMoved} pièce(s) de ${pObj.dev} mm hors découpe : saisissez la bobine en ① Saisir.`
        );
      } else {
        setActionNotice(
          `${actualMoved} pièce(s) "${pObj.label}" (${pObj.dev} mm) remise(s) sur bobine mère.`
        );
      }
    }
  };

  const handleMovePieceToScrap = (pieceId: string, count: number = 1) => {
    handleMovePieceUnits(pieceId, 'RACK_SCRAP', count);
  };

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (
        e.target instanceof HTMLInputElement ||
        e.target instanceof HTMLTextAreaElement ||
        e.target instanceof HTMLSelectElement
      ) {
        return;
      }
      if ((e.key === 'c' || e.key === 'C') && hoveredPieceId) {
        e.preventDefault();
        const hovered = pieces.find((p) => p.id === hoveredPieceId);
        if (!hovered || hovered.sourceType === 'MANUEL' || hovered.corniche) return;
        const target = hovered.sourceType === 'RACK_SCRAP' ? 'BOBINE' : 'RACK_SCRAP';
        const qtyToMove = e.shiftKey ? hovered.quantity : 1;
        handleMovePieceUnits(hoveredPieceId, target, qtyToMove);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [hoveredPieceId, pieces, selectedMaterial]);

  // Optimization Result
  const [optimizationResult, setOptimizationResult] = useState<OptimizationResult | null>(null);
  const [cutFromBackend, setCutFromBackend] = useState<CutResult | null>(null);
  const [isCalculating, setIsCalculating] = useState<boolean>(false);
  const [calculationError, setCalculationError] = useState<string | null>(null);

  // Notice and feedback message (replaces alert)
  const [actionNotice, setActionNotice] = useState<string | null>(null);

  // Auto-dismiss notice
  useEffect(() => {
    if (actionNotice) {
      const timer = setTimeout(() => setActionNotice(null), 5000);
      return () => clearTimeout(timer);
    }
  }, [actionNotice]);

  // Sync initial pieces when transferred from Calculator
  // Liste vide = commande vidée en ① : les choix « hors découpe » ne passent pas à la commande suivante
  const orderEmptiedRef = React.useRef(true);
  useEffect(() => {
    if (initialPieces.length === 0) orderEmptiedRef.current = true;
    if (initialPieces && initialPieces.length > 0) {
      const cleaned = initialPieces.map((p) => ({
        ...p,
        label: cleanWorkshopText(p.label),
        workshopSplitReason: cleanWorkshopText(p.workshopSplitReason),
      }));
      const previous = orderEmptiedRef.current ? [] : pieces;
      orderEmptiedRef.current = false;
      setPieces(keepManual(cleaned, previous));
      // Avec les pièces, en une fois : un seul calcul, jamais les anciennes pièces avec les nouvelles largeurs
      setPieceWidths(coilWidths);
      setKeptScraps([]);

      if (cleaned[0]?.material) setSelectedMaterial(cleaned[0].material);

      setActionNotice(`${cleaned.length > 1 ? `${cleaned.length} lignes reprises` : "1 ligne reprise"} de ① Saisir.`);
    }
  }, [initialPieces]);


  // Matières présentes dans la liste (matière par défaut si la liste est vide)
  const usedMaterials = useMemo(() => {
    const names = Array.from(new Set(pieces.map((p) => p.material || selectedMaterial)));
    return names.length > 0 ? names : [selectedMaterial];
  }, [pieces, selectedMaterial]);

  // Largeurs disponibles pour chaque matière utilisée (toute la grille si matière hors liste)
  const widthsByMaterial = useMemo(() => {
    if (!reference) return [] as { material: string; widths: number[] }[];
    return usedMaterials.map((name) => {
      const mat = reference.materials.find((m) => m.name === name);
      return { material: name, widths: mat?.coil_widths_mm ?? pieceWidths[name] ?? reference.coil_widths_mm };
    });
  }, [reference, usedMaterials, pieceWidths]);

  // Largeurs envoyées au moteur, matière par matière, sauf celles désactivées.
  // Tant que la référence n'est pas chargée : aucune liste, le moteur prend ses largeurs par défaut.
  const motherWidthsByMaterial = useMemo(() => {
    if (!reference) return undefined;
    const out: Record<string, number[]> = {};
    for (const { material, widths } of widthsByMaterial) {
      const disabled = disabledWidthsByMat[material] ?? [];
      out[material] = widths.filter((w) => !disabled.includes(w));
    }
    return out;
  }, [reference, widthsByMaterial, disabledWidthsByMat]);

  // Numéro de la dernière requête de calcul : une réponse plus ancienne est ignorée
  const calcRequestRef = React.useRef(0);
  // Core calculation function connectée à l'API FastAPI (/api/v1/optimizer/calculate)
  const calculateOptimization = async (currentPieces = pieces, withGeneratedScraps = useGeneratedScraps) => {
    const requestId = ++calcRequestRef.current;
    // Bobines de la découpe : plus valables dès qu'un nouveau calcul part (jamais l'ancien résultat envoyé)
    setCutFromBackend(null);
    if (currentPieces.length === 0) {
      setOptimizationResult(null);
      setCalculationError(null);
      setIsCalculating(false);
      return;
    }

    setIsCalculating(true);
    setCalculationError(null);

    try {
      const response = await optimizerApi.calculateNesting({
        client_name: CLIENT_NAME,
        chantier_ref: CHANTIER_REF,
        material: selectedMaterial,
        pieces: currentPieces.map(mapShapedPieceToModel),
        mother_widths_by_material: motherWidthsByMaterial,
        use_workshop_scraps: false,
        use_generated_scraps: withGeneratedScraps,
        accepted_proposal_ids: [],
        ...(keptScraps.length > 0 ? { kept_scrap_ids: keptScraps.map((k) => k.id) } : {}),
      });
      if (requestId !== calcRequestRef.current) return;

      const res = mapBackendOptimizationToResult(response.data, currentPieces);
      setOptimizationResult(res);
      setLostScrapIds(response.data.lost_kept_scrap_ids ?? []);
      setSheetsRecap({
        materials: response.data.sheets_recap ?? [],
        totals: response.data.sheets_recap_totals ?? {
          total_sheets: 0, total_length_m: 0, total_surface_m2: 0, total_weight_kg: 0,
        },
        cumul: response.data.sheets_cumul ?? [],
      });
      setCutFromBackend({
        coils: response.data.cut_coils ?? [],
        chutePieces: response.data.cut_chute_pieces ?? [],
        allManual: currentPieces.every((p) => p.sourceType === 'MANUEL'),
        hasManual: currentPieces.some((p) => p.sourceType === 'MANUEL'),
        hasManualOther: currentPieces.some((p) => p.sourceType === 'MANUEL' && !p.corniche),
      });
    } catch (err: any) {
      if (requestId !== calcRequestRef.current) return;
      setCutFromBackend(null);
      console.error('Erreur optimisation API:', err);
      const msg = err instanceof ApiError ? err.message : err.message || "Erreur lors du calcul d'imbrication";
      setCalculationError(msg);
    } finally {
      if (requestId === calcRequestRef.current) setIsCalculating(false);
    }
  };

  // Re-run optimization when pieces or widths change
  useEffect(() => {
    calculateOptimization(pieces, useGeneratedScraps);
  }, [pieces, motherWidthsByMaterial, selectedMaterial, useGeneratedScraps, keptScraps]);

  // Toggle Mother Width
  const handleToggleMotherWidth = (material: string, width: number) => {
    setDisabledWidthsByMat((prev) => {
      const current = prev[material] ?? [];
      const next = current.includes(width) ? current.filter((w) => w !== width) : [...current, width];
      return { ...prev, [material]: next };
    });
  };

  // Feuilles / bobines mères à sortir : calculé par le moteur d'imbrication (sheets_recap)
  const [sheetsRecap, setSheetsRecap] = useState<{
    materials: SheetsRecapMaterial[];
    totals: SheetsRecapTotals;
    cumul: SheetsCumulMaterial[];
  } | null>(null);
  const cutRecap = optimizationResult && pieces.length > 0 ? sheetsRecap : null;

  // Récapitulatif complet : la découpe et les bobines saisies à la main, additionnées par le backend
  const [stockRecap, setStockRecap] = useState<StockRecapResponse | null>(null);
  const [stockRecapError, setStockRecapError] = useState<string | null>(null);
  const hasManualCoils = manualCoils.some((c) => c.width > 0);
  useEffect(() => {
    setStockRecapError(null);
    if (!hasManualCoils) {
      setStockRecap(null);
      return;
    }
    let active = true;
    optimizerApi
      .stockRecap({ cut_recap: cutRecap?.materials ?? [], coils: manualCoils })
      .then((r) => active && setStockRecap(r.data))
      .catch((err: unknown) => {
        if (!active) return;
        setStockRecap(null);
        setStockRecapError(err instanceof Error ? err.message : 'erreur inconnue');
      });
    return () => {
      active = false;
    };
  }, [cutRecap, manualCoils, hasManualCoils]);
  const fullRecap = hasManualCoils && stockRecap ? stockRecap : cutRecap;
  const manualSheets = hasManualCoils ? stockRecap?.manual_sheets ?? 0 : 0;
  const sheetsCumul = fullRecap?.cumul ?? [];

  // Bobines et chutes de la découpe : telles que rendues par le backend (feuilles neuves ou chutes)
  useEffect(() => {
    const cut = optimizationResult && pieces.length > 0 ? cutFromBackend : null;
    onCutResult(cut && (cut.coils.length > 0 || cut.allManual) ? cut : null);
  }, [optimizationResult, cutFromBackend, pieces.length, onCutResult]);

  const sheetsRecapByMaterial = (fullRecap?.materials ?? []).map((m) => ({
    material: m.material,
    density: m.surface_density_kg_m2,
    totalSheets: m.total_sheets,
    totalLengthM: m.total_length_m,
    totalSurfaceM2: m.total_surface_m2,
    totalWeightKg: m.total_weight_kg,
    formatList: m.formats.map((f) => ({
      motherWidth: f.mother_width,
      motherLength: f.mother_length,
      count: f.count,
      totalLengthM: f.total_length_m,
      totalSurfaceM2: f.total_surface_m2,
      totalWeightKg: f.total_weight_kg,
      piecesProduced: f.pieces,
    })),
  }));

  const recapTotals = fullRecap?.totals;
  const withoutWeight = sheetsRecapByMaterial.filter((m) => m.density === 0).map((m) => m.material);
  const grandTotalSheets = recapTotals?.total_sheets ?? 0;
  const grandTotalMeters = recapTotals?.total_length_m ?? 0;
  const grandTotalWeight = recapTotals?.total_weight_kg ?? 0;

  // Totaux de la liste : calculés par le moteur avec l'optimisation
  const totalPiecesCount = optimizationResult?.inputTotals?.pieces ?? 0;
  const manualPiecesCount = optimizationResult?.inputTotals?.manualPieces ?? 0;
  const totalLinearMeters = optimizationResult?.inputTotals?.lengthM ?? 0;

  // Le plan imprimé = la découpe venue du backend, valable pour les pièces de ① (jamais un ancien calcul)
  const printBlockedReason: string | null =
    isCalculating
      ? 'Calcul en cours'
      : cutToRedo
      ? 'Découpe à refaire'
      : calculationError
      ? 'Calcul impossible : corrigez avant d\'imprimer'
      : !optimizationResult || cutFromBackend === null || pieces.length === 0 || cutFromBackend.allManual
      ? 'Aucune découpe à imprimer'
      : null;
  const handlePrintPlan = () => {
    if (printBlockedReason !== null || !optimizationResult || !cutFromBackend) return;
    try {
      printCutPlan({
        sheets: optimizationResult.motherItemsNeeded,
        chutePieces: cutFromBackend.chutePieces,
        manualPieces: pieces.filter((p) => p.sourceType === 'MANUEL'),
        orderNumber: D365_ORDER_RE.test(orderNumber) ? orderNumber : '',
        timestamp: optimizationResult.timestamp,
      });
    } catch (err: any) {
      setActionNotice(err?.message || "Impression impossible dans ce navigateur.");
    }
  };

  // Feuilles à sortir du stock : montré aussi sans découpe, quand il n'y a que des bobines saisies à la main
  const stockRecapCard = sheetsRecapByMaterial.length > 0 && (
            <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-xs space-y-3.5">
              <CardTitle icon={FileText} as="h3">Feuilles à sortir du stock</CardTitle>

              <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)] gap-3 items-start">
              <div className="space-y-3 min-w-0">
                <h5 className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
                  Détail, de la plus grande à la plus petite
                </h5>
                {sheetsRecapByMaterial.map((matGroup, mIdx) => {
                  return (
                    <div
                      key={mIdx}
                      className="bg-white border border-slate-200 rounded-lg overflow-hidden"
                    >
                      <div className="px-3.5 py-2.5 bg-slate-50 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <MaterialDot material={matGroup.material} />
                          <span className="font-bold text-xs text-slate-900">
                            {matGroup.material}
                          </span>
                          <span className="text-[11px] font-mono text-slate-400">
                            ({matGroup.density > 0 ? `${matGroup.density.toFixed(2)} kg/m²` : 'poids inconnu'})
                          </span>
                        </div>

                        <div className="flex items-center gap-2.5 text-xs font-mono text-slate-600 flex-wrap">
                          <span>
                            <strong className="text-faco-blue">{matGroup.totalSheets}</strong>{' '}
                            {matGroup.totalSheets > 1 ? 'feuilles' : 'feuille'}
                          </span>
                          <span>·</span>
                          <span>
                            <strong className="text-slate-800">{matGroup.totalLengthM.toFixed(2)} m</strong>
                          </span>
                          <span>·</span>
                          <span>
                            <strong className="text-slate-800">{matGroup.totalSurfaceM2.toFixed(2)} m²</strong>
                          </span>
                          <span>·</span>
                          <span className="text-faco-blue font-bold">
                            {fmtKg(matGroup.totalWeightKg)}
                          </span>
                        </div>
                      </div>

                      <div
                        className="table-wrapper"
                        tabIndex={0}
                        role="region"
                        aria-label={`Feuilles mères ${matGroup.material}`}
                      >
                        <table className="w-full text-left text-xs">
                          <thead className="bg-slate-50/60 text-slate-500 uppercase tracking-wider text-[10px] border-b border-slate-200 whitespace-nowrap">
                            <tr>
                              <th className="py-2 px-3">Feuille (largeur × longueur)</th>
                              <th className="py-2 px-3 text-right">Qté</th>
                              <th className="py-2 px-3 text-right">Métrage</th>
                              <th className="py-2 px-3 text-right">Poids</th>
                              <th className="py-2 px-3 min-w-[12rem]">Pièces débitées</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-100 font-mono text-[11px]">
                            {matGroup.formatList.map((f, fIdx) => (
                              <tr key={fIdx} className="hover:bg-slate-50/80 transition-colors">
                                <td className="py-2 px-3 whitespace-nowrap">
                                  <span className="font-bold text-faco-blue">{f.motherWidth}</span>
                                  <span className="text-slate-400"> × </span>
                                  <span className="font-bold text-slate-800">{f.motherLength.toFixed(2)} m</span>
                                </td>
                                <td className="py-2 px-3 text-right whitespace-nowrap">
                                  <span className="inline-block min-w-[2rem] px-2 py-0.5 rounded bg-faco-blue-50 text-faco-blue border border-faco-blue-200 font-bold text-center">
                                    {f.count}
                                  </span>
                                </td>
                                <td className="py-2 px-3 text-right text-slate-700 whitespace-nowrap">
                                  {f.totalLengthM.toFixed(2)} m
                                </td>
                                <td className="py-2 px-3 text-right text-slate-600 whitespace-nowrap">
                                  {fmtKg(f.totalWeightKg)}
                                </td>
                                <td className="py-2 px-3">
                                  <div className="flex flex-wrap gap-1">
                                    {f.piecesProduced.length === 0 && (
                                      <span className="font-sans text-slate-500">Bobine saisie</span>
                                    )}
                                    {f.piecesProduced.map((pc, pIdx) => (
                                      <span
                                        key={pIdx}
                                        className="bg-slate-50 border border-slate-200 px-1.5 py-0.5 rounded text-[10px] text-slate-700 whitespace-nowrap"
                                        title={pc.label}
                                      >
                                        {pc.dev} mm × {pc.count}
                                      </span>
                                    ))}
                                  </div>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  );
                })}
              </div>

              <div className="space-y-3 min-w-0">
                <h5 className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
                  Cumul par matière et par borne
                </h5>
                {sheetsCumul.map((c) => (
                  <div
                    key={c.material}
                    className="table-wrapper bg-white border border-slate-200 rounded-lg overflow-hidden"
                    tabIndex={0}
                    role="region"
                    aria-label={`Cumul ${c.material}`}
                  >
                    <div className="px-3 py-2 bg-slate-50 border-b border-slate-200 flex items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1.5 font-bold text-xs text-slate-900">
                        <MaterialDot material={c.material} />
                        {c.material}
                      </span>
                      <span className="font-mono text-xs font-bold text-faco-blue whitespace-nowrap">
                        {c.total_length_m.toFixed(2)} m
                      </span>
                    </div>
                    <table className="w-full text-left text-xs">
                      <thead className="text-slate-500 uppercase tracking-wider text-[10px] border-b border-slate-200 whitespace-nowrap">
                        <tr>
                          <th className="py-1.5 px-3">Borne</th>
                          <th className="py-1.5 px-3 text-right">Métrage</th>
                          <th className="py-1.5 px-3 text-right">Feuilles</th>
                          <th className="py-1.5 px-3 text-right">Poids</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 font-mono text-[11px] whitespace-nowrap">
                        {c.widths.map((w) => (
                          <tr key={w.mother_width} className="hover:bg-slate-50/80 transition-colors">
                            <td className="py-1.5 px-3 font-bold text-faco-blue">{w.mother_width} mm</td>
                            <td className="py-1.5 px-3 text-right font-bold text-slate-800">
                              {w.total_length_m.toFixed(2)} m
                            </td>
                            <td className="py-1.5 px-3 text-right text-slate-700">{w.total_sheets}</td>
                            <td className="py-1.5 px-3 text-right text-slate-600">
                              {fmtKg(w.total_weight_kg)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ))}
              </div>
              </div>
            </div>
          );

  return (
    <div className="space-y-5">
      {/* Message court (transfert depuis le Calculateur, import) */}
      {actionNotice && (
        <div className="bg-faco-blue-50 border border-faco-blue-200 text-faco-blue px-4 py-2 rounded-lg flex items-center justify-between text-xs">
          <div className="flex items-center gap-2">
            <Info className="w-4 h-4 shrink-0" />
            <span className="font-medium">{actionNotice}</span>
          </div>
          <button
            type="button"
            onClick={() => setActionNotice(null)}
            aria-label="Fermer"
            className="text-slate-400 hover:text-slate-700 font-bold ml-3 cursor-pointer"
          >
            ✕
          </button>
        </div>
      )}

      <StepIntro
        step={2}
        title="Découper"
        hint="Calcul automatique des feuilles à sortir et du plan de découpe. Étape facultative."
      />

      {/* 1. Réglages : largeurs de bobine, réemploi des chutes, impression */}
      <div className="bg-white border border-slate-200 rounded-xl px-4 py-3 shadow-xs flex flex-wrap items-center gap-x-6 gap-y-3">
        <div className="flex items-center gap-2">
          {isCalculating && (
            <span className="inline-flex items-center gap-1 text-[11px] text-slate-500">
              <RefreshCw className="w-3 h-3 animate-spin text-faco-blue" />
              Calcul…
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <span className="text-[10px] uppercase font-bold text-slate-500 tracking-wider">Largeurs de bobine</span>
          {widthsByMaterial.map(({ material, widths }) => (
            <div key={material} className="flex items-center gap-1.5">
              {widthsByMaterial.length > 1 && (
                <span className="text-[11px] font-semibold text-slate-600 whitespace-nowrap inline-flex items-center gap-1.5">
                  <MaterialDot material={material} />
                  {material}
                </span>
              )}
              <div className="flex flex-wrap gap-1">
                {widths.map((w) => {
                  const isActive = !(disabledWidthsByMat[material] ?? []).includes(w);
                  return (
                    <button
                      key={w}
                      type="button"
                      onClick={() => handleToggleMotherWidth(material, w)}
                      aria-pressed={isActive}
                      className={`px-2 py-1 rounded text-[11px] font-mono font-semibold transition-colors cursor-pointer border ${
                        isActive
                          ? 'bg-faco-blue text-white border-faco-blue'
                          : 'bg-white text-slate-400 border-slate-200 line-through hover:text-slate-700'
                      }`}
                      title={`${material} : ${isActive ? 'ne plus utiliser' : 'utiliser'} la bobine de ${w} mm`}
                    >
                      {w}
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </div>

        <div className="flex items-center gap-2 ml-auto">
          <label
            className="inline-flex items-center gap-2 text-xs text-slate-700 cursor-pointer select-none"
            title="Réutilise les chutes des feuilles plus longues pour d'autres pièces"
          >
            <input
              type="checkbox"
              checked={useGeneratedScraps}
              onChange={() => setUseGeneratedScraps(!useGeneratedScraps)}
              className="rounded border-slate-300 text-faco-blue focus:ring-0 cursor-pointer"
            />
            <span>Réutiliser les chutes</span>
          </label>
          <button
            type="button"
            onClick={handlePrintPlan}
            disabled={printBlockedReason !== null}
            title={printBlockedReason ?? 'Imprimer le plan de découpe (à mettre au dos de la feuille de commande)'}
            className="px-3 py-1.5 bg-white hover:bg-slate-50 disabled:opacity-40 disabled:cursor-not-allowed text-slate-700 rounded-lg text-xs font-semibold flex items-center gap-1.5 border border-slate-200 transition-colors cursor-pointer"
          >
            <Printer className="w-3.5 h-3.5" />
            <span>
              {isCalculating ? (
                'Calcul…'
              ) : (
                <>
                  Imprimer le plan<span className="hidden sm:inline"> de découpe</span>
                </>
              )}
            </span>
          </button>
        </div>
      </div>

      {calculationError && (
        <div className="bg-red-50 border border-red-200 rounded-xl p-3 flex items-center justify-between gap-3 text-red-700 text-xs">
          <div className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-red-600 shrink-0" />
            <span>{calculationError}</span>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => calculateOptimization()}
              className="text-red-700 text-xs px-2 py-1 rounded bg-white border border-red-200 cursor-pointer"
            >
              Recalculer
            </button>
            <button
              type="button"
              onClick={() => setCalculationError(null)}
              aria-label="Fermer"
              className="text-red-600 hover:text-red-800 text-xs px-2 py-1 cursor-pointer"
            >
              ✕
            </button>
          </div>
        </div>
      )}

      {/* 2. Pièces à débiter : même tableau que « Lignes de la commande » de l'étape Saisir */}
      <OrderLines
        title="Pièces à débiter"
        mainHeader="DEV (mm)"
        lines={pieces.map((p) => ({
          id: p.id,
          main: p.dev,
          quantity: p.quantity,
          quantityNote: p.originalTotalLengthRequested ? `(${p.originalTotalLengthRequested} m auto)` : undefined,
          unitLength: p.length,
          material: p.material || selectedMaterial,
          tone: p.sourceType === 'RACK_SCRAP' ? 'scrap' : p.sourceType === 'MANUEL' ? 'manual' : undefined,
        }))}
        activeMaterial={selectedMaterial}
        readOnly
        defaultOpen
        emptyText="Aucune pièce : saisissez-les en ① Saisir."
        onRowHover={setHoveredPieceId}
        headerActions={
          pieces.length > 0 && (
            <span className="text-xs font-mono text-slate-500 whitespace-nowrap">
              {totalPiecesCount} pièces · {totalLinearMeters.toFixed(2)} m
              {manualPiecesCount > 0 && ` · ${manualPiecesCount} hors découpe`}
            </span>
          )
        }
        extraColumn={{
          header: 'Débit sur',
          title: "Débiter sur une bobine neuve ou prendre une chute de l'atelier (raccourci : touche C)",
          render: (line) => {
            const p = pieces.find((x) => x.id === line.id);
            if (!p) return null;
            if (p.corniche) {
              return (
                <span
                  className="inline-flex items-center px-2 py-0.5 rounded-md bg-faco-blue text-white text-[11px] font-semibold whitespace-nowrap"
                  title="Bobine ajoutée en ① : cette pièce ne passe pas dans la découpe"
                >
                  Corniche
                </span>
              );
            }
            if (p.sourceType === 'MANUEL') {
              return (
                <div className="inline-flex items-center gap-1.5 text-[11px]">
                  <span className="inline-flex items-center gap-1 font-semibold text-slate-600">
                    <Ban className="w-3 h-3" aria-hidden="true" />
                    Hors découpe
                  </span>
                  <button
                    type="button"
                    onClick={() => handleMovePieceUnits(p.id, 'BOBINE', p.quantity)}
                    className="px-1.5 py-0.5 rounded font-semibold text-faco-blue hover:underline cursor-pointer"
                    title="Remettre dans la découpe automatique"
                  >
                    Remettre
                  </button>
                </div>
              );
            }
            const onScrap = p.sourceType === 'RACK_SCRAP';
            return (
            <div className="inline-flex items-center gap-1.5">
              <div className="inline-flex rounded-md border border-slate-200 overflow-hidden text-[11px] font-semibold">
                <button
                  type="button"
                  onClick={() => onScrap && handleMovePieceUnits(p.id, 'BOBINE', p.quantity)}
                  aria-pressed={!onScrap}
                  className={`px-2 py-0.5 cursor-pointer ${
                    !onScrap ? 'bg-faco-blue text-white' : 'bg-white text-slate-500 hover:bg-slate-50'
                  }`}
                  title="Débiter sur une bobine neuve"
                >
                  Bobine
                </button>
                <button
                  type="button"
                  onClick={() => !onScrap && handleMovePieceUnits(p.id, 'RACK_SCRAP', p.quantity)}
                  aria-pressed={onScrap}
                  className={`px-2 py-0.5 border-l border-slate-200 cursor-pointer ${
                    onScrap ? 'bg-amber-500 text-white' : 'bg-white text-slate-500 hover:bg-slate-50'
                  }`}
                  title="Prendre dans les chutes de l'atelier"
                >
                  Chute
                </button>
              </div>
              {p.quantity > 1 && (
                <button
                  type="button"
                  onClick={() => handleMovePieceUnits(p.id, onScrap ? 'BOBINE' : 'RACK_SCRAP', 1)}
                  className="px-1.5 py-0.5 rounded text-[10px] text-slate-500 hover:text-faco-blue hover:bg-slate-100 cursor-pointer"
                  title={onScrap ? 'Remettre 1 pièce sur bobine (C)' : 'Passer 1 seule pièce en chute (C)'}
                >
                  {onScrap ? '1 sur bobine' : '1 en chute'}
                </button>
              )}
              <button
                type="button"
                onClick={(e) => handleMovePieceUnits(p.id, 'MANUEL', e.shiftKey ? 1 : p.quantity)}
                aria-label={`Mettre hors découpe : ${p.quantity} × ${p.dev} mm`}
                className="p-1 rounded text-slate-400 hover:text-faco-blue hover:bg-slate-100 cursor-pointer"
                title={
                  'Hors découpe : ni plan, ni bobine automatique. Vous saisissez la bobine à la main dans ①.' +
                  (p.quantity > 1 ? ' Maj + clic : 1 seule pièce.' : '')
                }
              >
                <Ban className="w-3.5 h-3.5" />
              </button>
            </div>
            );
          },
        }}
      >
        <div className="border-t border-slate-200 bg-slate-50 px-4 py-2.5 flex flex-wrap items-center gap-3 text-xs text-slate-600">
          <Info className="w-4 h-4 text-faco-blue shrink-0" />
          <span>{PIECES_FROM_STEP1}</span>
          {manualPiecesCount > 0 && (
            <strong className="text-slate-700">
              {manualPiecesCount > 1 ? `${manualPiecesCount} pièces hors découpe : saisissez leurs bobines` : '1 pièce hors découpe : saisissez sa bobine'} en ①.
            </strong>
          )}
          {onStep && (
            <button
              type="button"
              onClick={() => onStep('calculator')}
              className="text-faco-blue font-semibold hover:underline cursor-pointer"
            >
              Modifier dans ① Saisir
            </button>
          )}
        </div>
      </OrderLines>

      {/* 3. Résultat du débit */}
      {optimizationResult && (
        <div className="space-y-4">
          {/* L'essentiel en une ligne (valeurs du backend) */}
          <KpiStrip
            items={[
              {
                label: 'À sortir du stock',
                value: String(grandTotalSheets),
                unit: grandTotalSheets > 1 ? 'feuilles' : 'feuille',
                sub:
                  `${grandTotalMeters.toFixed(2)} m · ${grandTotalWeight > 0 ? `${grandTotalWeight} kg brut` : 'poids inconnu'}` +
                  (grandTotalWeight > 0 && withoutWeight.length > 0 ? ` (sans ${withoutWeight.join(', ')})` : '') +
                  (manualSheets > 0 ? ` · dont ${manualSheets} ${manualSheets > 1 ? 'saisies' : 'saisie'}` : ''),
                tone: 'blue',
              },
              {
                label: 'Rendement matière',
                value: optimizationResult.materialEfficiencyRate.toFixed(1),
                unit: '%',
                sub: `${optimizationResult.newSheetPiecesSurfaceM2.toFixed(2)} m² utilisés sur ${optimizationResult.newSheetSurfaceM2.toFixed(2)} m² de feuilles sorties`,
              },
              {
                label: 'Chutes à ranger (≥ 100 mm)',
                value: String(optimizationResult.reusableScrapBandsCount),
                unit: optimizationResult.reusableScrapBandsCount > 1 ? 'bandes' : 'bande',
                sub: `${optimizationResult.reusableScrapSurfaceM2.toFixed(2)} m²`,
                tone: 'green',
              },
              {
                label: 'Perte (< 100 mm)',
                value: optimizationResult.netLossSurfaceM2.toFixed(2),
                unit: 'm²',
                tone: 'muted',
              },
            ]}
          />

          {/* Pièces prises dans les chutes de l'atelier */}
          {optimizationResult.appliedWorkshopScraps && optimizationResult.appliedWorkshopScraps.length > 0 && (
            <div className="bg-amber-50/60 border border-amber-200 rounded-xl px-4 py-3 space-y-2">
              <div className="text-xs font-bold text-amber-900 flex items-center gap-1.5">
                <CheckCircle2 className="w-3.5 h-3.5 text-amber-700" />
                <span>Pris dans les chutes de l'atelier ({optimizationResult.appliedWorkshopScraps.length})</span>
              </div>
              <div className="flex flex-wrap gap-2 text-xs font-mono">
                {optimizationResult.appliedWorkshopScraps.map((s, idx) => (
                  <span
                    key={idx}
                    className="px-2 py-1 rounded-md bg-white border border-amber-200 text-slate-700 flex items-center gap-1.5"
                    title={s.pieceLabel}
                  >
                    <span className="font-bold text-faco-blue">{s.pieceDev} mm</span>
                    <span className="text-slate-500">× {s.pieceLength} m</span>
                    <span className="text-amber-800">→ chute {s.scrapDev} mm</span>
                    {s.pieceId && (
                      <button
                        type="button"
                        onClick={() => handleMovePieceUnits(s.pieceId!, 'BOBINE', 1)}
                        className="ml-1 px-1.5 py-0.5 rounded bg-slate-50 hover:bg-slate-100 text-slate-600 border border-slate-200 text-[10px] font-sans cursor-pointer"
                        title="Remettre cette pièce sur bobine"
                      >
                        <RotateCcw className="w-2.5 h-2.5 inline -mt-0.5" /> bobine
                      </button>
                    )}
                  </span>
                ))}
              </div>
            </div>
          )}

          {stockRecapCard}

          {lostScraps.length > 0 && (
            <div role="alert" className="px-3 py-2 rounded-lg border border-amber-300 bg-amber-50 text-amber-900 text-xs flex flex-wrap items-center gap-x-3 gap-y-1">
              <Info className="w-4 h-4 shrink-0" aria-hidden="true" />
              <span>
                <strong>
                  {lostScraps.length > 1 ? 'Chutes gardées disparues du plan' : 'Chute gardée disparue du plan'} :{' '}
                  {lostScraps.map((k) => k.label).join(', ')}.
                </strong>{' '}
                Le plan a changé : cette feuille n'existe plus. Vérifiez les chutes ci-dessous.
              </span>
              <button
                type="button"
                onClick={() => setKeptScraps((prev) => prev.filter((k) => !lostScrapIds.includes(k.id)))}
                className="font-semibold text-faco-blue hover:underline cursor-pointer"
              >
                Fermer
              </button>
            </div>
          )}

          {/* Visualiseur de Calepinage 2D */}
          <CuttingPlan2D
            motherItems={optimizationResult.motherItemsNeeded}
            selectedMaterial={selectedMaterial}
            onMovePieceToScrap={handleMovePieceToScrap}
            onExcludePiece={(pieceId) => handleMovePieceUnits(pieceId, 'MANUEL', 1)}
            onKeepScrap={handleKeepScrap}
          />

        </div>
      )}

      {!optimizationResult && stockRecapCard}
      {stockRecapError && (
        <div role="alert" className="bg-red-50 border border-red-200 rounded-xl p-3 text-red-700 text-xs">
          Bobines saisies non comptées dans « Feuilles à sortir du stock » : {stockRecapError}
        </div>
      )}

      {onStep && (
        <NextStep
          label="Suivant : envoyer vers D365"
          onClick={() => onStep('send')}
          secondary={
            <button
              type="button"
              onClick={() => onStep('calculator')}
              className="text-sm text-slate-600 hover:text-faco-blue cursor-pointer"
            >
              ← Revenir à la saisie
            </button>
          }
        />
      )}
    </div>
  );
};
