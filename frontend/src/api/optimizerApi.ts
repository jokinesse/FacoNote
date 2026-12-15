import { apiRequest, ApiResponse } from './client';
import {
  AutoBreakdownRequest,
  AutoPieceBreakdownResponse,
  CoilEncodeRequest,
  CoilEncodeResponse,
  CoilSummaryEntry,
  CoilSummaryRequest,
  CoilSummaryResponse,
  DedicatedSheetsRequest,
  DedicatedSheetsResponse,
  D365OrderRequest,
  D365OrderResponse,
  MaterialChoice,
  MaterialChoiceRequest,
  PieceEncodeItem,
  PiecesEncodeResponse,
  PieceSummaryEntry,
  PiecesSummaryResponse,
  ReferenceResponse,
  SheetsRecapMaterial,
  StockRecapResponse,
  FastEncoderInputRequest,
  FastEncoderEntryResponse,
  OptimizationRequest,
  OptimizationResponse,
} from './types';

export const optimizerApi = {
  /**
   * Données de référence atelier : matières (famille, épaisseur, densité, largeurs de bobines),
   * bornes du calculateur Pièce, grille Bobine, largeurs de chutes de rack.
   */
  async getReference(): Promise<ApiResponse<ReferenceResponse>> {
    return apiRequest<ReferenceResponse>('/api/v1/optimizer/reference', { method: 'GET' });
  },

  /**
   * Clé de groupe d'une matière : {type, matière D365, épaisseur} (écran de choix) ou {material}
   * (sauvegarde, ligne existante, « + Autre nuance... »). Le backend seul fabrique la clé.
   */
  async materialChoice(request: MaterialChoiceRequest): Promise<ApiResponse<MaterialChoice>> {
    return apiRequest<MaterialChoice>('/api/v1/optimizer/material-choice', {
      method: 'POST',
      body: JSON.stringify(request),
    });
  },

  /**
   * Analyse et validation d'une saisie rapide atelier (FastEncoder)
   * Décode l'expression arithmétique et affecte la borne standard.
   */
  async quickEncode(request: FastEncoderInputRequest): Promise<ApiResponse<FastEncoderEntryResponse>> {
    return apiRequest<FastEncoderEntryResponse>('/api/v1/optimizer/quick-encode', {
      method: 'POST',
      body: JSON.stringify(request),
    });
  },

  /**
   * Auto-calepinage du métrage linéaire sans quantité (Quantité = 0)
   * Détermine le découpage optimal en tôles d'atelier (0 chute / diviseurs stricts).
   */
  async autoBreakdown(request: AutoBreakdownRequest): Promise<ApiResponse<AutoPieceBreakdownResponse>> {
    return apiRequest<AutoPieceBreakdownResponse>('/api/v1/optimizer/auto-breakdown', {
      method: 'POST',
      body: JSON.stringify(request),
    });
  },

  /**
   * Calculateur Pièce : validation et calcul d'un lot de pièces déjà décomposées
   * (import du scan IA, résultat d'auto-métrage, variante choisie).
   */
  async piecesEncode(request: { items: PieceEncodeItem[] }): Promise<ApiResponse<PiecesEncodeResponse>> {
    return apiRequest<PiecesEncodeResponse>('/api/v1/optimizer/pieces-encode', {
      method: 'POST',
      body: JSON.stringify(request),
    });
  },

  /**
   * Calculateur Pièce : vue par développement, grille des bornes, totaux, parts en %.
   */
  async piecesSummary(request: { entries: PieceSummaryEntry[] }): Promise<ApiResponse<PiecesSummaryResponse>> {
    return apiRequest<PiecesSummaryResponse>('/api/v1/optimizer/pieces-summary', {
      method: 'POST',
      body: JSON.stringify(request),
    });
  },

  /**
   * Calculateur Bobine : validation et calcul d'une saisie (largeur / quantité / longueur).
   */
  async coilEncode(request: CoilEncodeRequest): Promise<ApiResponse<CoilEncodeResponse>> {
    return apiRequest<CoilEncodeResponse>('/api/v1/optimizer/coil-encode', {
      method: 'POST',
      body: JSON.stringify(request),
    });
  },

  /**
   * Calculateur Bobine : tableau largeur × matière, totaux et chutes par matière.
   */
  async coilSummary(request: CoilSummaryRequest): Promise<ApiResponse<CoilSummaryResponse>> {
    return apiRequest<CoilSummaryResponse>('/api/v1/optimizer/coil-summary', {
      method: 'POST',
      body: JSON.stringify(request),
    });
  },

  /** Feuilles à sortir du stock : découpe (sheets_recap) et bobines saisies à la main. */
  async stockRecap(request: { cut_recap: SheetsRecapMaterial[]; coils: CoilSummaryEntry[] }): Promise<ApiResponse<StockRecapResponse>> {
    return apiRequest<StockRecapResponse>('/api/v1/optimizer/stock-recap', {
      method: 'POST',
      body: JSON.stringify(request),
    });
  },

  /** Feuille seule (corniche) : largeur, feuilles et bobines des lignes marquées, refus par ligne. */
  async dedicatedSheets(request: DedicatedSheetsRequest): Promise<ApiResponse<DedicatedSheetsResponse>> {
    return apiRequest<DedicatedSheetsResponse>('/api/v1/optimizer/dedicated-sheets', {
      method: 'POST',
      body: JSON.stringify(request),
    });
  },

  /**
   * Commande complète (pièces + bobines) prête pour l'extension « Façonote → D365 » :
   * groupes par matière, version du message, erreurs (envoi refusé) et avertissements.
   */
  async d365Order(request: D365OrderRequest): Promise<ApiResponse<D365OrderResponse>> {
    return apiRequest<D365OrderResponse>('/api/v1/optimizer/d365-order', {
      method: 'POST',
      body: JSON.stringify(request),
    });
  },

  /**
   * Calcul d'imbrication et refente longitudinale (Nesting 1D/2D)
   * Optimise la découpe sur tôles mères et chutes de rack.
   */
  async calculateNesting(request: OptimizationRequest): Promise<ApiResponse<OptimizationResponse>> {
    return apiRequest<OptimizationResponse>('/api/v1/optimizer/calculate', {
      method: 'POST',
      body: JSON.stringify(request),
      timeoutMs: 30000, // 30s max pour les calculs d'imbrication lourds
    });
  },
};
