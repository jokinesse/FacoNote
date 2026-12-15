/**
 * Types TypeScript synchronisés avec les modèles Pydantic v2 du Backend FastAPI FacoNote.
 * Référence : DOCS_PASSATION.md & backend/app/models/
 */

export interface ShapedPieceModel {
  id: string;
  label: string;
  dev: number;
  length: number;
  quantity: number;
  bends?: number;
  material?: string;
  workshop_split_reason?: string | null;
  notes?: string | null;
  original_total_length_requested?: number | null;
  source_type?: 'BOBINE' | 'RACK_SCRAP' | 'MANUEL'; // MANUEL : hors découpe, bobine saisie à la main
  dedicated_sheet?: boolean; // Feuille seule : clé absente quand la ligne n'est pas marquée
}

export interface FastEncoderInputRequest {
  /** Format rapide 'dév/longueur' (ex: '175/8*3') */
  raw_input?: string;
  /** Saisie en 3 cases : chaque case est lue séparément par le backend */
  dev_expr?: string;
  quantity?: number;
  length_expr?: string;
  material?: string;
  length_unit?: 'm' | 'mm';
  preset?: 'DEV_PIECE' | 'DEV_BOBINE';
}

export interface FastEncoderEntryResponse {
  raw_input: string;
  dev: number;
  unit_length_m: number;
  quantity: number;
  total_length_m: number;
  matched_bound: number;
  is_chute: boolean;
  is_auto_breakdown: boolean;
  surface_net_m2: number;
  /** null : matière sans métal connu (saisie et envoi seulement) */
  weight_net_kg: number | null;
  /** Clé de groupe rendue par le backend (nom officiel ou « TYPE · MATIERE · EPAISSEUR ») */
  material: string;
}

// --- Calculateur Bobine (/optimizer/coil-encode et /optimizer/coil-summary) ---

export type MetalFamily = 'ALU' | 'ZINC' | 'AUTRE';

export interface CoilEncodeRequest {
  width: string;
  quantity: number;
  length: string;
  length_unit?: 'm' | 'mm';
  material?: string;
}

export interface CoilEncodeResponse {
  width: number;
  quantity: number;
  unit_length_m: number;
  total_length_m: number;
  material: string;
  is_chute: boolean;
  is_standard: boolean;
}

export interface CoilSummaryEntry {
  id: string;
  width: number;
  quantity: number;
  unit_length_m: number;
  material: string;
}

// Code AR choisi par l'opérateur pour une matière + largeur (à la place du code par défaut)
export interface CoilArticleChoice {
  material: string;
  width: number;
  article: string;
}

// Un code AR possible pour une bobine (le code par défaut en premier)
export interface CoilArticleOption {
  article: string;
  label: string | null; // fournisseur, s'il est connu
  is_default: boolean;
}

export interface CoilSummaryRequest {
  entries: CoilSummaryEntry[];
  cut_entries?: CoilSummaryEntry[]; // bobines de la découpe : comptes d'envoi sur l'ensemble
  coil_articles?: CoilArticleChoice[];
}

export interface CoilSheetDetail {
  id: string;
  quantity: number;
  unit_length_m: number;
}

export interface CoilRow {
  width: number;
  material: string;
  family: MetalFamily;
  is_standard: boolean;
  is_empty: boolean;
  quantity: number;
  length_m: number;
  surface_m2: number;
  weight_kg: number;
  materials_in_width: number;
  available_materials: string[];
  sheets: CoilSheetDetail[];
  d365_article?: string | null; // code retenu (null = pas de code, ou choix refusé)
  d365_articles?: CoilArticleOption[]; // codes possibles, le code par défaut en premier (vide = aucun code)
  d365_article_error?: string | null; // message si le code choisi est refusé
}

export interface CoilChute {
  material: string;
  family: MetalFamily;
  quantity: number;
  length_m: number;
  sheets: CoilSheetDetail[];
}

export interface CoilFamilyTotals {
  quantity: number;
  length_m: number;
  weight_kg: number;
}

export interface CoilTotals {
  quantity: number;
  length_m: number;
  surface_m2: number;
  weight_kg: number;
  chutes_quantity: number;
  chutes_length_m: number;
}

export interface CoilSummaryResponse {
  rows: CoilRow[];
  chutes: CoilChute[];
  totals: CoilTotals;
  alu: CoilFamilyTotals;
  zinc: CoilFamilyTotals;
  materials: CoilMaterialTotals[];
  standard_widths: number[];
  d365_coils_to_send?: number; // lignes bobine envoyées vers D365
  d365_chutes_to_send?: number; // matières dont la chute est envoyée
}

export interface CoilMaterialTotals {
  material: string;
  family: MetalFamily;
  quantity: number;
  length_m: number;
  weight_kg: number;
}

// --- Calculateur Pièce (/optimizer/pieces-encode et /optimizer/pieces-summary) ---

export interface PieceEncodeItem {
  dev: number;
  quantity: number;
  unit_length_m: number;
  material?: string;
  label?: string;
}

export interface PiecesEncodeResponse {
  entries: FastEncoderEntryResponse[];
}

export interface PieceSummaryEntry {
  id: string;
  dev: number;
  quantity: number;
  unit_length_m: number;
  material: string;
}

export interface DedicatedSheetModel {
  entry_id: string;
  material: string;
  dev: number;
  width_mm: number;
  part_lengths_m: number[];
  quantity: number;
}

export interface DedicatedSheetIssue {
  entry_id: string;
  message: string;
}

export interface DedicatedSheetsRequest {
  pieces: PieceSummaryEntry[];
}

export interface DedicatedSheetsResponse {
  sheets: DedicatedSheetModel[];
  coils: CoilSummaryEntry[];
  errors: DedicatedSheetIssue[];
}

export interface PieceCutDetail {
  id: string;
  dev: number;
  quantity: number;
  unit_length_m: number;
  is_shared_dev: boolean;
}

export interface PieceDevRow {
  dev: number;
  bound: number;
  material: string;
  family: MetalFamily;
  quantity: number;
  length_m: number;
  surface_m2: number;
  weight_kg: number | null;
  percent: number;
  is_shared_dev: boolean;
  shared_with_materials: string[];
  cuts: PieceCutDetail[];
}

export interface PieceBoundRow {
  bound: number;
  material: string;
  family: MetalFamily;
  is_empty: boolean;
  quantity: number;
  length_m: number;
  surface_m2: number;
  /** Poids à la borne : plus affiché (compatibilité) */
  weight_kg: number | null;
  /** Poids au développé réel : affiché, les lignes font totals.weight_net_kg ; null sans métal */
  weight_net_kg: number | null;
  percent: number;
  is_multi_material_bound: boolean;
  has_shared_dev: boolean;
  cuts: PieceCutDetail[];
}

export interface PieceMaterialSummary {
  material: string;
  family: MetalFamily;
  quantity: number;
  length_m: number;
  surface_m2: number;
  weight_kg: number | null;
  percent: number;
  faconnage: string;
  matiere_d365: string;
  epaisseur_d365: string;
  /** Matière actuelle rattachée ; null = aucune bobine connue dans D365 */
  official: string | null;
  cut_available: boolean;
  metal: string; // matière de la découpe et des bobines
  coil_widths_mm: number[];
}

export interface PieceFamilyTotals {
  quantity: number;
  length_m: number;
  surface_m2: number;
  weight_kg: number;
}

export interface PiecesSummaryResponse {
  dev_rows: PieceDevRow[];
  bound_rows: PieceBoundRow[];
  materials: PieceMaterialSummary[];
  alu: PieceFamilyTotals;
  zinc: PieceFamilyTotals;
  totals: {
    quantity: number;
    length_m: number;
    surface_bound_m2: number;
    surface_net_m2: number;
    weight_net_kg: number;
    /** Matières sans métal, hors poids (affichées « hors … ») */
    materials_without_weight: string[];
  };
  /** Borne de chaque saisie valide, aux bornes du type de sa matière */
  entry_bounds: PieceEntryBound[];
  /** Saisies à développé interdit par leur type (JD) : hors grille et hors totaux */
  invalid_entries: PieceInvalidEntry[];
}

export interface PieceEntryBound {
  id: string;
  bound: number;
}

export interface PieceInvalidEntry {
  id: string;
  material: string;
  dev: number;
  message: string;
}

// --- Données de référence (/optimizer/reference) ---

export interface MaterialReference {
  name: string;
  group: string;
  finish: string;
  family: MetalFamily;
  thickness_mm: number;
  surface_density_kg_m2: number;
  coil_widths_mm: number[];
  d365_matiere: string | null; // champ « Matières » dans D365 (null = pas encore connu)
  d365_epaisseur: string; // champ « Epaisseur » dans D365, ex. « 0.7 mm »
  faconnage: string; // type de façonnage D365 par défaut
}

// Un type de façonnage D365 : liste « Matières », cases d'épaisseur, bornes « Longueur »
export interface FaconnageReference {
  code: string;
  matieres: string[];
  epaisseurs: string[]; // vide = saisie libre seule
  bounds_mm: number[];
  dev_exact: boolean; // JD : le développé doit valoir une borne
  /** Épaisseurs connues de chaque matière du type (matière absente = rien de connu) */
  matiere_epaisseurs?: Record<string, string[]>;
}

// --- Choix d'une matière (/optimizer/material-choice) ---

export type MaterialChoiceRequest =
  | { faconnage: string; matiere: string; epaisseur: string }
  | { material: string };

export interface MaterialChoice {
  /** Clé de groupe à garder telle quelle : jamais composée côté navigateur */
  material: string;
  faconnage: string;
  matiere: string;
  epaisseur: string;
  official: string | null;
  cut_available: boolean;
  metal: string; // matière de la découpe et des bobines
  has_coil_article: boolean; // false : bobines à saisir à la main dans D365
  weight_known: boolean;
  /** Présent quand un alias a servi (« + Autre nuance... ») : texte reçu */
  resolved_from?: string;
}

export interface ReferenceResponse {
  materials: MaterialReference[];
  piece_bounds_mm: number[];
  coil_widths_mm: number[];
  scrap_widths_mm: number[];
  faconnages: FaconnageReference[];
}

export interface AutoBreakdownRequest {
  total_meters: number;
  current_pieces?: ShapedPieceModel[];
  target_material?: string;
  forced_length?: number | null;
}

export interface BreakdownOption {
  length: number;
  quantity: number;
  total_produced: number;
  excess: number;
  is_exact: boolean;
  is_existing: boolean;
  is_closest: boolean;
  score: number;
  label: string;
}

export interface AutoPieceBreakdownResponse {
  length: number;
  quantity: number;
  total_produced: number;
  requested_meters: number;
  reason: string;
  source: string;
  alternatives: BreakdownOption[];
}

export interface StripModel {
  piece_id: string;
  label: string;
  dev: number;
  length: number;
  qty: number;
  material: string;
}

/** Une passe de coupe, cotes calculées par le backend (butée = x_end_mm) */
export interface CutPositionApi {
  pass_number: number;
  piece_id: string;
  label: string;
  dev: number;
  length: number;
  x_start_mm: number;
  x_end_mm: number;
}

export type ScrapKind = 'RANGEE' | 'REEMPLOYEE' | 'PERTE' | 'AUCUNE';

export interface SlitModel {
  mother_width: number;
  mother_length: number;
  material: string;
  strips: StripModel[];
  used_width: number;
  scrap_width: number;
  is_scrap_reusable: boolean;
  suggested_scrap_ref: string | null;
  yield_percent?: number;
  mother_surface_m2?: number;
  scrap_rack_widths_mm?: number[];
  scrap_rack_loss_mm?: number;
  source_type?: 'MOTHER_COIL' | 'REUSED_OFFCUT';
  dedicated_sheet?: boolean; // vrai seulement sur la feuille de la corniche
  source_label?: string | null;
  source_op_index?: number | null;
  original_offcut_length?: number | null;
  offcut_cut_length?: number | null;
  parent_scrap_ref?: string | null;
  cut_positions?: CutPositionApi[];
  scrap_kind?: ScrapKind;
  scrap_reused_by_op_index?: number | null;
  reused_scrap_id?: string | null; // chute reprise par cette tôle
  kept_scrap_id?: string | null; // chute de cette tôle, gardée à la demande de l'opérateur
}

/** Chute à ranger calculée par le moteur (reste d'une tôle ou bout tronçonné en tête d'une reprise) */
export interface ReusableScrapApiModel {
  ref: string;
  material: string;
  width_mm: number;
  length_m: number;
  source_label: string;
  rack_widths_mm: number[];
  rack_loss_mm: number;
  surface_m2: number;
  weight_kg: number;
}

export interface AppliedScrapModel {
  piece_id?: string;
  piece_label?: string;
  piece_dev?: number;
  piece_length?: number;
  scrap_dev?: number;
  material?: string;
}

export interface ScrapProposalModel {
  id?: string;
  proposal_id?: string;
  piece_id: string;
  piece_label?: string;
  label?: string;
  piece_dev?: number;
  dev?: number;
  piece_length?: number;
  length?: number;
  recommended_scrap_dev?: number;
  rack_scrap_width?: number;
  rack_scrap_ref?: string;
  material?: string;
  initial_loss_percent?: number;
  reason: string;
  mother_width_saved?: number;
  mother_length_saved?: number;
  area_saved_m2?: number;
  weight_saved_kg?: number;
}

export interface OptimizationRequest {
  client_name?: string;
  chantier_ref?: string;
  material?: string;
  pieces: ShapedPieceModel[];
  available_mother_widths?: number[];
  mother_widths_by_material?: Record<string, number[]>;
  use_workshop_scraps?: boolean;
  use_generated_scraps?: boolean;
  accepted_proposal_ids?: string[] | null;
  kept_scrap_ids?: string[]; // chutes à garder au lieu de les réemployer
}

export interface OptimizationResponse {
  order_id: string;
  timestamp: number;
  material_efficiency_rate: number;
  total_net_surface_m2: number;
  total_gross_surface_m2: number;
  new_sheet_surface_m2: number;
  new_sheet_pieces_surface_m2: number;
  reusable_scrap_surface_m2: number;
  reusable_scrap_bands_count?: number;
  reusable_scrap_weight_kg?: number;
  reusable_scraps?: ReusableScrapApiModel[];
  net_loss_surface_m2: number;
  net_weight_kg: number;
  gross_weight_kg: number;
  slits: SlitModel[];
  workshop_scrap_proposals: ScrapProposalModel[];
  applied_workshop_scraps: (AppliedScrapModel | string)[];
  summary_message: string;
  sheets_recap?: SheetsRecapMaterial[];
  input_total_pieces?: number;
  manual_total_pieces?: number; // pièces hors découpe, absentes des autres totaux
  input_total_length_m?: number;
  input_total_surface_m2?: number;
  sheets_recap_totals?: SheetsRecapTotals;
  sheets_cumul?: SheetsCumulMaterial[];
  cut_coils?: CoilSummaryEntry[]; // bobines et chutes de la découpe, prêtes pour d365-order
  cut_chute_pieces?: PieceSummaryEntry[]; // pièces prises en chute (ligne CHUTE ; elles restent dans les DEV)
  lost_kept_scrap_ids?: string[]; // chutes gardées qui n'existent plus dans ce plan
}

// Feuilles / bobines mères neuves à sortir (calculé par le moteur d'imbrication)
export interface SheetsRecapMaterial {
  material: string;
  surface_density_kg_m2: number;
  total_sheets: number;
  total_length_m: number;
  total_surface_m2: number;
  total_weight_kg: number;
  formats: {
    mother_width: number;
    mother_length: number;
    count: number;
    total_length_m: number;
    total_surface_m2: number;
    total_weight_kg: number;
    pieces: { label: string; dev: number; count: number }[];
  }[];
}

// Cumul des longueurs à sortir par matière puis par borne (calculé par le backend)
export interface SheetsCumulMaterial {
  material: string;
  total_length_m: number;
  total_sheets: number;
  total_weight_kg: number;
  widths: {
    mother_width: number;
    total_length_m: number;
    total_sheets: number;
    total_weight_kg: number;
  }[];
}

export interface SheetsRecapTotals {
  total_sheets: number;
  total_length_m: number;
  total_surface_m2: number;
  total_weight_kg: number;
}

// Toutes les feuilles à sortir : découpe + bobines saisies à la main (un format sans pièce = saisi à la main)
export interface StockRecapResponse {
  materials: SheetsRecapMaterial[];
  totals: SheetsRecapTotals;
  cumul: SheetsCumulMaterial[];
  manual_sheets: number;
}

export interface MobileSessionResponse {
  session_id: string;
  created_at: number;
  qr_url: string;
}

export interface MobileUploadRequest {
  session_id: string;
  image_base64: string;
  filename?: string;
  note?: string;
}

export interface MobileStatusResponse {
  session_id: string;
  status: 'waiting' | 'ready' | 'expired' | 'not_found';
  has_image: boolean;
  image_base64: string | null;
  filename: string | null;
  note: string | null;
  created_at: number;
}

export interface DocumentParseRequest {
  file_base64?: string | null;
  mime_type?: string;
  manual_text?: string | null;
  standard_length?: number;
}

export interface DocumentParseResponse {
  client: string;
  chantier: string;
  detected_finish: string;
  pieces: ShapedPieceModel[];
  raw_observations?: string | null;
  notes?: string | null;
}

export interface ImageProcessRequest {
  image_base64: string;
  rotation_deg?: number;
  contrast_boost?: number;
}

export interface ImageProcessResponse {
  data_uri: string;
  mime_type: string;
  width: number;
  height: number;
}

export interface ApiErrorDetail {
  loc?: Array<string | number>;
  msg?: string;
  type?: string;
}

export class ApiError extends Error {
  public status: number;
  public details?: ApiErrorDetail[] | string;
  public executionTimeMs?: number;

  constructor(message: string, status: number, details?: ApiErrorDetail[] | string, executionTimeMs?: number) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.details = details;
    this.executionTimeMs = executionTimeMs;
  }
}

// --- Commande envoyée vers l'extension (route d365-order) ---

export interface D365OrderRequest {
  order_number: string;
  pieces: PieceSummaryEntry[];
  coils: CoilSummaryEntry[];
  cut_coils?: CoilSummaryEntry[];
  cut_chute_pieces?: PieceSummaryEntry[];
  coil_articles?: CoilArticleChoice[];
}

export interface D365OrderCoil {
  width_mm: number;
  article: string;
  quantity_m: number;
  // Poids à saisir à la place des mètres (codes saisis en kilos dans D365) ; null = mètres
  quantity_kg: number | null;
}

// Version 1 : seulement material, matiere, epaisseur, lengths. Version 2 : les autres champs aussi.
// Version 3 (FSMSPEC, FTO ou JD présent) : version 2 + faconnage.
export interface D365OrderGroup {
  material: string;
  matiere: string | null;
  epaisseur: string | null;
  lengths: Record<string, number>;
  has_pieces?: boolean;
  coils?: D365OrderCoil[];
  all_articles?: string[];
  chute_m?: number;
  // Version 3 seulement (absent en version 1 et 2)
  faconnage?: string;
}

export interface D365OrderIssue {
  material: string | null;
  code: 'NO_MATIERE_LABEL' | 'EMPTY' | 'NO_COIL_ARTICLE' | 'SHEET_NOT_COIL' | 'ROUNDS_TO_ZERO' | 'QUANTITY_TOO_LARGE' | 'CUT_PIECES_MISMATCH' | 'DEV_NOT_ALLOWED' | 'UNKNOWN_MATERIAL' | 'TOO_MANY_GROUPS' | 'UNKNOWN_COIL_ARTICLE';
  message: string;
}

export interface D365OrderResponse {
  order_number: string;
  version: 1 | 2 | 3;
  groups: D365OrderGroup[];
  errors: D365OrderIssue[];
  warnings: D365OrderIssue[];
}
