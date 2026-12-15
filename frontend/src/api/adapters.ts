import {
  AutoPieceBreakdownResponse,
  OptimizationResponse,
  ShapedPieceModel,
} from './types';
import type { AutoPieceBreakdown } from '../types';
import {
  OptimizationResult,
  ShapedPiece,
  MaterialType,
} from '../types';

/**
 * Convertit la réponse de calcul du backend FastAPI (OptimizationResponse)
 * vers la structure de vue attendue par les composants UI (OptimizationResult).
 * Aucune logique mathématique n'est recalculée : toutes les valeurs proviennent du moteur FastAPI.
 */
export function mapBackendOptimizationToResult(
  backendData: OptimizationResponse,
  sourcePieces: ShapedPiece[]
): OptimizationResult {
  const motherItemsNeeded = backendData.slits.map((s) => ({
    motherWidth: s.mother_width,
    motherLength: s.mother_length,
    material: s.material,
    slits: [
      {
        motherWidth: s.mother_width,
        motherLength: s.mother_length,
        material: s.material,
        strips: s.strips.map((st) => ({
          pieceId: st.piece_id,
          label: st.label,
          dev: st.dev,
          length: st.length,
          qty: st.qty,
          material: st.material,
        })),
        usedWidth: s.used_width,
        scrapWidth: s.scrap_width,
        isScrapReusable: s.is_scrap_reusable,
        suggestedScrapRef: s.suggested_scrap_ref || undefined,
        yieldPercent: s.yield_percent ?? 0,
        motherSurfaceM2: s.mother_surface_m2 ?? 0,
        scrapRackWidthsMm: s.scrap_rack_widths_mm ?? [],
        scrapRackLossMm: s.scrap_rack_loss_mm ?? 0,
        sourceType: s.source_type || 'MOTHER_COIL',
        dedicatedSheet: s.dedicated_sheet === true,
        sourceLabel: s.source_label || undefined,
        sourceOpIndex: s.source_op_index || undefined,
        originalOffcutLength: s.original_offcut_length || undefined,
        offcutCutLength: s.offcut_cut_length || undefined,
        parentScrapRef: s.parent_scrap_ref || undefined,
        cutPositions: (s.cut_positions ?? []).map((c) => ({
          passNumber: c.pass_number,
          pieceId: c.piece_id,
          label: c.label,
          dev: c.dev,
          length: c.length,
          xStartMm: c.x_start_mm,
          xEndMm: c.x_end_mm,
        })),
        scrapKind: s.scrap_kind ?? 'AUCUNE',
        scrapReusedByOpIndex: s.scrap_reused_by_op_index || undefined,
        reusedScrapId: s.reused_scrap_id || undefined,
        keptScrapId: s.kept_scrap_id || undefined,
      },
    ],
  }));

  // Chutes à ranger : liste, découpage et poids viennent du moteur (restes et bouts tronçonnés en tête)
  const newReusableScrapsCreated = (backendData.reusable_scraps ?? [])
    .map((s, idx) => ({
      id: `scrap-${idx}-${backendData.order_id}`,
      refCode: s.ref,
      material: (s.material.toLowerCase().includes('alu') ? 'ALUMINIUM' : 'ZINC') as MaterialType,
      finish: s.material,
      thickness: '0.7',
      dev: s.width_mm,
      length: s.length_m,
      weightKg: s.weight_kg,
      sourceLabel: s.source_label,
      rackWidthsMm: s.rack_widths_mm,
      rackLossMm: s.rack_loss_mm,
      location: 'RACK_ATELIER',
      dateAdded: new Date(backendData.timestamp * 1000).toISOString(),
      isUsed: false,
    }));

  const workshopScrapProposals = (backendData.workshop_scrap_proposals || []).map((p: any) => {
    const matchedPiece = sourcePieces.find((sp) => sp.id === (p.piece_id || p.pieceId));
    const dev = p.piece_dev ?? p.dev ?? matchedPiece?.dev ?? 0;
    const length = p.piece_length ?? p.length ?? matchedPiece?.length ?? 0;
    const label = p.piece_label ?? p.label ?? matchedPiece?.label ?? 'Pièce isolée';
    const scrapDev = p.recommended_scrap_dev ?? p.rack_scrap_width ?? 250;

    return {
      id: p.id || p.proposal_id || `prop-${p.piece_id}`,
      pieceId: p.piece_id || p.pieceId,
      pieceLabel: label,
      pieceDev: dev,
      pieceLength: length,
      recommendedScrapDev: scrapDev,
      material: p.material || p.rack_scrap_ref || matchedPiece?.material || '',
      reason: p.reason || '',
      motherWidthSaved: p.mother_width_saved ?? p.rack_scrap_width ?? scrapDev,
      motherLengthSaved: p.mother_length_saved ?? p.length ?? length,
      areaSavedM2: p.area_saved_m2 ?? Math.round(((scrapDev / 1000) * length) * 100) / 100,
      weightSavedKg: p.weight_saved_kg ?? 0,
    };
  });

  const appliedWorkshopScraps = (backendData.applied_workshop_scraps || []).map((item: any) => {
    if (typeof item === 'string') {
      return {
        pieceLabel: item,
        pieceDev: 0,
        pieceLength: 0,
        scrapDev: 0,
      };
    }
    return {
      pieceId: item.piece_id || item.pieceId,
      pieceLabel: item.piece_label || 'Pièce',
      pieceDev: item.piece_dev || 0,
      pieceLength: item.piece_length || 0,
      scrapDev: item.scrap_dev || 0,
      material: item.material,
    };
  });

  return {
    orderId: backendData.order_id,
    timestamp: new Date(backendData.timestamp * 1000).toLocaleString('fr-FR'),
    piecesRequired: sourcePieces,
    workshopScrapProposals,
    appliedWorkshopScraps,
    usedScrapsFromStock: [],
    motherItemsNeeded,
    newReusableScrapsCreated,
    totalNetSurfaceM2: backendData.total_net_surface_m2,
    totalGrossSurfaceM2: backendData.total_gross_surface_m2,
    newSheetSurfaceM2: backendData.new_sheet_surface_m2,
    newSheetPiecesSurfaceM2: backendData.new_sheet_pieces_surface_m2,
    reusableScrapSurfaceM2: backendData.reusable_scrap_surface_m2,
    reusableScrapBandsCount: backendData.reusable_scrap_bands_count ?? 0,
    reusableScrapWeightKg: backendData.reusable_scrap_weight_kg ?? 0,
    netLossSurfaceM2: backendData.net_loss_surface_m2,
    materialEfficiencyRate: backendData.material_efficiency_rate,
    netWeightKg: backendData.net_weight_kg,
    grossWeightKg: backendData.gross_weight_kg,
    inputTotals: {
      pieces: backendData.input_total_pieces ?? 0,
      manualPieces: backendData.manual_total_pieces ?? 0,
      lengthM: backendData.input_total_length_m ?? 0,
      surfaceM2: backendData.input_total_surface_m2 ?? 0,
    },
  };
}

/**
 * Convertit un ShapedPiece UI en ShapedPieceModel attendu par l'API FastAPI.
 */
export function mapShapedPieceToModel(p: ShapedPiece): ShapedPieceModel {
  return {
    id: p.id,
    label: p.label || `Pièce ${p.dev}mm`,
    dev: p.dev,
    length: p.length,
    quantity: p.quantity,
    bends: p.bends !== undefined ? p.bends : 2,
    material: p.material || 'Zinc Naturel 0.7',
    workshop_split_reason: p.workshopSplitReason || null,
    notes: p.notes || null,
    original_total_length_requested: p.originalTotalLengthRequested || null,
    source_type: p.sourceType || 'BOBINE',
    ...(p.dedicatedSheet ? { dedicated_sheet: true } : {}),
  };
}

/**
 * Convertit la réponse d'auto-métrage du backend au format d'affichage de l'Optimiseur.
 */
export function mapAutoBreakdown(data: AutoPieceBreakdownResponse): AutoPieceBreakdown {
  return {
    length: data.length,
    quantity: data.quantity,
    totalProduced: data.total_produced,
    requestedMeters: data.requested_meters,
    reason: data.reason,
    source: data.source as AutoPieceBreakdown['source'],
    alternatives: data.alternatives.map((alt) => ({
      length: alt.length,
      quantity: alt.quantity,
      totalProduced: alt.total_produced,
      excess: alt.excess,
      isExact: alt.is_exact,
      isExisting: alt.is_existing,
      isClosest: alt.is_closest,
      score: alt.score,
      label: alt.label,
    })),
  };
}
