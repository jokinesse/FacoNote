"""
Modèles Pydantic pour l'optimisation de calepinage, refente et décomposition de métrage.
Spécification technique : Section 4.3, 5.1 et 3.2 du Cahier des Charges.
"""

from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_core import PydanticCustomError
from app.models.coils import CoilSummaryEntry
from app.models.pieces import ShapedPieceModel
from app.models.pieces_summary import PieceSummaryEntry


# Plafonds par requête : protègent le moteur de refente contre les requêtes géantes.
# Une commande réelle a au plus 50 lignes (Antoine, 2026-12-11) ; 5000 pièces se calculent en quelques secondes.
# Le total ne vaut que pour /calculate : l'auto-métrage ne dépend que du nombre de lignes.
MAX_PIECES_PER_REQUEST: int = 200
MAX_TOTAL_QUANTITY_PER_REQUEST: int = 5000


def _check_total_quantity(pieces: list[ShapedPieceModel]) -> list[ShapedPieceModel]:
    """Refuse une liste dont la somme des quantités dépasse MAX_TOTAL_QUANTITY_PER_REQUEST."""
    total = sum(p.quantity for p in pieces)
    if total > MAX_TOTAL_QUANTITY_PER_REQUEST:
        raise PydanticCustomError(
            "total_quantity_too_large",
            "Trop de pièces pour un seul calcul : {total} ({cap} au plus). Partagez la commande.",
            {"total": total, "cap": MAX_TOTAL_QUANTITY_PER_REQUEST},
        )
    return pieces

class AutoPieceBreakdownAlternative(BaseModel):
    """
    Proposition alternative de découpage pour un métrage linéaire sans quantité.
    """
    model_config = ConfigDict(extra="forbid")

    length: float = Field(..., description="Longueur unitaire de la pièce en mètres")
    quantity: int = Field(..., description="Nombre de pièces résultant du calepinage")
    total_produced: float = Field(..., description="Métrage total produit en mètres")
    excess: float = Field(..., description="Excédent ou chute linéaire en mètres")
    is_exact: bool = Field(..., description="Vrai si 0 chute (tombe pile)")
    is_existing: bool = Field(..., description="Vrai si correspond à une longueur déjà présente sur le bon")
    is_closest: bool = Field(False, description="Vrai si c'est la proposition non-exacte la plus proche")
    score: float = Field(..., description="Score algorithmique de pertinence")
    label: str = Field(..., description="Libellé explicatif pour l'opérateur")


class AutoPieceBreakdownResponse(BaseModel):
    """
    Résultat complet de l'auto-calepinage du métrage linéaire.
    """
    model_config = ConfigDict(extra="forbid")

    length: float = Field(..., description="Longueur unitaire recommandée en mètres")
    quantity: int = Field(..., description="Quantité recommandée de pièces")
    total_produced: float = Field(..., description="Métrage total résultant")
    requested_meters: float = Field(..., description="Métrage demandé par le client")
    reason: str = Field(..., description="Justification de la proposition retenue")
    source: Literal["existing_pieces", "standard_exact", "standard_rounded"] = Field(
        ..., description="Origine de la recommandation principale"
    )
    alternatives: list[AutoPieceBreakdownAlternative] = Field(
        ..., description="Liste ordonnée de toutes les alternatives viables"
    )


class AutoBreakdownRequest(BaseModel):
    """
    Requête d'auto-métrage transmise à l'endpoint /api/v1/optimizer/auto-breakdown.
    """
    model_config = ConfigDict(extra="forbid")

    total_meters: float = Field(..., gt=0.0, le=500.0, description="Métrage linéaire total requis en mètres")
    current_pieces: list[ShapedPieceModel] = Field(
        default_factory=list, max_length=MAX_PIECES_PER_REQUEST, description="Pièces déjà existantes sur la commande pour harmonisation de débit"
    )
    target_material: str = Field("Zinc Naturel 0.7", description="Matière ciblée pour la recherche de cohortes")
    forced_length: Optional[float] = Field(None, gt=0.0, description="Longueur forcée manuellement par l'opérateur")


class OptimizationRequest(BaseModel):
    """
    Requête d'optimisation de refente transmise à /api/v1/optimizer/calculate.
    Conforme Section 5.1.
    """
    model_config = ConfigDict(extra="forbid")

    client_name: str = Field("Client Comptoir", description="Nom du client")
    chantier_ref: str = Field("Chantier Standard", description="Référence du chantier")
    material: str = Field("Zinc Naturel 0.7", description="Matière globale par défaut")
    pieces: list[ShapedPieceModel] = Field(
        ..., min_length=1, max_length=MAX_PIECES_PER_REQUEST, description="Liste des pièces à imbriquer"
    )
    available_mother_widths: Optional[list[int]] = Field(None, description="Laizes mères en stock autorisées")
    mother_widths_by_material: Optional[dict[str, list[int]]] = Field(
        None,
        description="Laizes autorisées par matière (prioritaire sur available_mother_widths pour la matière concernée)",
    )
    use_workshop_scraps: bool = Field(False, description="Activer la substitution par des bandes de rack")
    use_generated_scraps: bool = Field(
        True,
        description="Réutiliser les chutes générées dans le même débit pour les pièces plus courtes compatibles (ex: 3.5m dans chute de 4m)",
    )
    accepted_proposal_ids: Optional[list[str]] = Field(None, description="IDs des propositions de substitution acceptées")
    kept_scrap_ids: list[str] = Field(
        default_factory=list, max_length=2000,
        description="Chutes du débit à garder au lieu de les réemployer (reused_scrap_id d'un calcul précédent) ; "
        "leurs pièces sont refaites ailleurs. Identifiant absent du plan : rendu dans lost_kept_scrap_ids",
    )

    _cap_pieces = field_validator("pieces")(_check_total_quantity)


class SlitStripModel(BaseModel):
    """Bande de tôle issue de la refente longitudinale."""
    model_config = ConfigDict(extra="forbid")

    piece_id: str
    label: str
    dev: int
    length: float
    qty: int
    material: str


class CutPositionModel(BaseModel):
    """Passe de refente sur une tôle : une par exemplaire de bande, cotes depuis le bord 0 de la tôle."""
    model_config = ConfigDict(extra="forbid")

    pass_number: int = Field(..., description="Numéro de la passe sur la tôle (1-based), dans l'ordre des bandes")
    piece_id: str = Field(..., description="Identifiant de la pièce coupée par cette passe")
    label: str = Field(..., description="Libellé de la pièce")
    dev: int = Field(..., description="Largeur de la bande (développé) en mm")
    length: float = Field(..., description="Longueur de la bande en mètres")
    x_start_mm: int = Field(..., description="Début de la bande depuis le bord 0 de la tôle, en mm")
    x_end_mm: int = Field(..., description="Fin de la bande depuis le bord 0 de la tôle, en mm (cote de butée)")


ScrapKind = Literal["RANGEE", "REEMPLOYEE", "PERTE", "AUCUNE"]


class SlitNestResultModel(BaseModel):
    """Résultat de découpe sur une laize mère ou sur une chute de débit réemployée."""
    model_config = ConfigDict(extra="forbid")

    mother_width: int
    mother_length: float
    material: str
    strips: list[SlitStripModel]
    used_width: int
    scrap_width: int
    is_scrap_reusable: bool
    suggested_scrap_ref: Optional[str] = None
    yield_percent: float = Field(
        0.0,
        description=(
            "Rendement de la tôle, en % : pièces coupées dans la tôle et dans les reprises de sa chute "
            "(chute de chute comprise) / surface de la tôle. Sans reprise : largeur utilisée / largeur"
        ),
    )
    mother_surface_m2: float = Field(0.0, description="Surface de la tôle (largeur × longueur) en m²")
    scrap_rack_widths_mm: list[int] = Field(
        default_factory=list,
        description="Chute à ranger découpée en bandes du rack, de la plus large à la plus étroite "
        "(ex. [250, 100] pour 350 mm) ; vide si la chute n'est pas rangée",
    )
    scrap_rack_loss_mm: int = Field(
        0, description="Largeur de la chute à ranger qui reste sous 100 mm après ce découpage, comptée en perte"
    )

    # Champs pour le réemploi intelligent de chutes inter-longueurs (ex: pièce de 3.5m dans chute de 4m)
    source_type: Literal["MOTHER_COIL", "REUSED_OFFCUT"] = Field(
        "MOTHER_COIL", description="Origine de la tôle (bobine neuve ou chute d'une opération précédente)"
    )
    source_label: Optional[str] = Field(
        None, description="Libellé explicatif de la source (ex: 'Chute 320 mm × 4.0 m issue de OP #1')"
    )
    source_op_index: Optional[int] = Field(
        None, description="Numéro de l'opération parente ayant généré cette chute (1-based)"
    )
    original_offcut_length: Optional[float] = Field(
        None, description="Longueur initiale de la chute avant mise à longueur en mètres (ex: 4.0)"
    )
    offcut_cut_length: Optional[float] = Field(
        None,
        description="Bout tronçonné en tête de la chute reprise, en mètres : original_offcut_length - mother_length "
        "(ex: chute 2.0 m gardée à 1.7 m : 0.3) ; None sur une feuille neuve",
    )
    parent_scrap_ref: Optional[str] = Field(
        None, description="Référence de la chute parente consommée (ex: 'CHU-ALU-320-4.0M')"
    )
    reused_scrap_id: Optional[str] = Field(
        None,
        description="Identifiant de la chute reprise par cette tôle, à renvoyer dans kept_scrap_ids pour la garder ; "
        "None sur une feuille neuve, ou si cette chute est trop petite pour le rack (100 mm × 1 m)",
    )
    kept_scrap_id: Optional[str] = Field(
        None, description="Identifiant de la chute de cette tôle si l'opérateur a demandé de la garder ; None sinon"
    )

    # Plan de découpe imprimé (cotes calculées ici, jamais dans le navigateur)
    cut_positions: list[CutPositionModel] = Field(
        default_factory=list,
        description="Passes de refente de la tôle, une par exemplaire, contiguës depuis 0 dans l'ordre de strips ; "
        "x_end_mm de la dernière = used_width",
    )
    scrap_kind: ScrapKind = Field(
        "AUCUNE",
        description="Nature de la chute de la tôle : RANGEE (rangée au rack), REEMPLOYEE (reprise par une tôle "
        "suivante du plan), PERTE (reste non rangé), AUCUNE (scrap_width = 0)",
    )
    scrap_reused_by_op_index: Optional[int] = Field(
        None, description="Numéro (1-based) de la tôle du plan qui reprend la chute de celle-ci ; None sinon"
    )
    dedicated_sheet: bool = Field(
        False, description="Vrai seulement sur la feuille seule d'une pièce marquée (corniche seule sur sa bande)"
    )


class WorkshopScrapProposalModel(BaseModel):
    """Proposition de substitution d'une pièce isolée par une chute de rack."""
    model_config = ConfigDict(extra="forbid")

    id: str
    piece_id: str
    piece_label: str
    piece_dev: int
    piece_length: float
    recommended_scrap_dev: int  # 100, 120, 150, 200, 250 mm
    material: str
    reason: str
    mother_width_saved: int
    mother_length_saved: float
    area_saved_m2: float
    weight_saved_kg: float


class AppliedWorkshopScrapModel(BaseModel):
    """Chute de rack appliquée en substitution d'une refente."""
    model_config = ConfigDict(extra="forbid")

    piece_id: str
    piece_label: str
    piece_dev: int
    piece_length: float
    scrap_dev: int
    material: str


class SheetPieceCountModel(BaseModel):
    """Pièces produites dans un format de feuille mère."""
    model_config = ConfigDict(extra="forbid")

    label: str
    dev: int
    count: int


class SheetFormatRecapModel(BaseModel):
    """Feuilles mères d'un même format (largeur × longueur) à sortir."""
    model_config = ConfigDict(extra="forbid")

    mother_width: int
    mother_length: float
    count: int
    total_length_m: float
    total_surface_m2: float
    total_weight_kg: float
    pieces: list[SheetPieceCountModel]


class SheetsRecapMaterialModel(BaseModel):
    """Feuilles mères à sortir pour une matière."""
    model_config = ConfigDict(extra="forbid")

    material: str
    surface_density_kg_m2: float
    total_sheets: int
    total_length_m: float
    total_surface_m2: float
    total_weight_kg: float
    formats: list[SheetFormatRecapModel]


class SheetsCumulWidthModel(BaseModel):
    """Cumul des longueurs à sortir pour une borne (largeur de bobine mère) d'une matière."""
    model_config = ConfigDict(extra="forbid")

    mother_width: int
    total_length_m: float
    total_sheets: int
    total_weight_kg: float


class SheetsCumulMaterialModel(BaseModel):
    """Cumul des longueurs à sortir pour une matière, borne par borne (de la plus large à la plus étroite)."""
    model_config = ConfigDict(extra="forbid")

    material: str
    total_length_m: float
    total_sheets: int
    total_weight_kg: float
    widths: list[SheetsCumulWidthModel]


class SheetsRecapTotalsModel(BaseModel):
    """Totaux des feuilles mères à sortir, toutes matières."""
    model_config = ConfigDict(extra="forbid")

    total_sheets: int = 0
    total_length_m: float = 0.0
    total_surface_m2: float = 0.0
    total_weight_kg: float = 0.0


class StockRecapRequest(BaseModel):
    """Feuilles de la découpe (sheets_recap de calculate) et bobines saisies à la main."""
    model_config = ConfigDict(extra="forbid")

    cut_recap: list[SheetsRecapMaterialModel] = Field(default_factory=list, max_length=200)
    coils: list[CoilSummaryEntry] = Field(default_factory=list, max_length=2000)


class StockRecapResponse(BaseModel):
    """Toutes les feuilles à sortir du stock. Un format sans pièce (pieces vide) = bobine saisie à la main."""
    model_config = ConfigDict(extra="forbid")

    materials: list[SheetsRecapMaterialModel]
    totals: SheetsRecapTotalsModel
    cumul: list[SheetsCumulMaterialModel]
    manual_sheets: int = Field(..., description="Feuilles saisies à la main, comprises dans les totaux")


class ReusableScrapModel(BaseModel):
    """Chute à ranger au rack (reste d'une tôle ou bout tronçonné en tête d'une reprise), calculée par le moteur."""
    model_config = ConfigDict(extra="forbid")

    ref: str = Field(..., description="Référence de la chute entière (ex. CHU-ZN-600-1.0M)")
    material: str
    width_mm: int = Field(..., description="Largeur de la chute entière en mm")
    length_m: float
    source_label: str = Field(..., description="Origine (ex. « Reste de OP #2 », « Bout tronçonné en tête de OP #2 »)")
    rack_widths_mm: list[int] = Field(default_factory=list, description="Bandes du rack (ex. [250, 250, 100])")
    rack_loss_mm: int = Field(0, description="Largeur sous 100 mm qui reste, comptée en perte")
    surface_m2: float = Field(..., description="Surface des bandes du rack en m²")
    weight_kg: float = Field(..., description="Poids des bandes du rack en kg (surface × poids au m² de la matière)")


class OptimizationResponse(BaseModel):
    """
    Synthèse globale de découpe et de nesting.
    """
    model_config = ConfigDict(extra="forbid")

    order_id: str
    timestamp: float
    material_efficiency_rate: float = Field(..., description="Taux de rendement matière (ex: 94.5%)")
    total_net_surface_m2: float = Field(..., description="Surface nette des pièces en m²")
    total_gross_surface_m2: float = Field(..., description="Surface brute des tôles mères en m²")
    new_sheet_surface_m2: float = Field(..., description="Surface des feuilles neuves sorties (sans les chutes du stock) en m²")
    new_sheet_pieces_surface_m2: float = Field(
        ..., description="Surface des pièces faites dans les feuilles neuves (reprises de chute comprises) en m²"
    )
    reusable_scrap_surface_m2: float = Field(
        ..., description="Surface des chutes à ranger, en bandes du rack (100 à 250 mm), en m²"
    )
    reusable_scrap_bands_count: int = Field(
        0,
        description="Nombre de bandes du rack à ranger : chutes finales découpées en largeurs du rack "
        "(les chutes réemployées n'y sont jamais)",
    )
    reusable_scrap_weight_kg: float = Field(0.0, description="Poids total des bandes du rack à ranger en kg")
    reusable_scraps: list[ReusableScrapModel] = Field(
        default_factory=list,
        description="Chutes à ranger : restes des tôles et bouts tronçonnés en tête des reprises, "
        "chacune découpée en bandes du rack",
    )
    net_loss_surface_m2: float = Field(
        ..., description="Perte sèche (chutes non rangées et reste sous 100 mm des chutes rangées) en m²"
    )
    net_weight_kg: float = Field(..., description="Poids net des pièces façonnées en kg")
    gross_weight_kg: float = Field(..., description="Poids brut des bobines/feuilles mères débitées en kg")
    slits: list[SlitNestResultModel] = Field(default_factory=list)
    workshop_scrap_proposals: list[WorkshopScrapProposalModel] = Field(default_factory=list)
    applied_workshop_scraps: list[AppliedWorkshopScrapModel] = Field(default_factory=list)
    summary_message: str = Field("", description="Synthèse d'atelier pour l'opérateur")
    sheets_recap: list[SheetsRecapMaterialModel] = Field(
        default_factory=list, description="Feuilles / bobines mères neuves à sortir, par matière et par format"
    )
    input_total_pieces: int = Field(0, description="Nombre total de pièces demandées (sans les pièces hors découpe)")
    manual_total_pieces: int = Field(0, description="Nombre de pièces hors découpe (source_type MANUEL), absentes de tous les autres totaux")
    input_total_length_m: float = Field(0.0, description="Métrage linéaire total des pièces demandées")
    input_total_surface_m2: float = Field(0.0, description="Surface nette totale des pièces demandées")
    sheets_recap_totals: SheetsRecapTotalsModel = Field(
        default_factory=SheetsRecapTotalsModel, description="Totaux des feuilles mères à sortir"
    )
    sheets_cumul: list[SheetsCumulMaterialModel] = Field(
        default_factory=list, description="Cumul des longueurs à sortir par matière puis par borne (largeur)"
    )
    cut_coils: list[CoilSummaryEntry] = Field(
        default_factory=list,
        description=(
            "Bobines de la découpe prêtes pour d365-order / coil-summary : une entrée par format de feuille "
            "neuve (largeur, nombre, longueur) et une chute (largeur 0) par matière et longueur de pièce "
            "prise dans les chutes de l'atelier. Ids courts générés ici (cut-s-N, cut-c-N)"
        ),
    )
    cut_chute_pieces: list[PieceSummaryEntry] = Field(
        default_factory=list,
        description=(
            "Pièces prises dans les chutes de l'atelier (passées à la main ou propositions acceptées), "
            "par matière, développé et longueur : à retirer des DEV dans d365-order (ids cut-p-N)"
        ),
    )
    lost_kept_scrap_ids: list[str] = Field(
        default_factory=list,
        description="Chutes de kept_scrap_ids qui n'existent plus dans ce plan (leur tôle a changé) : à signaler à l'opérateur",
    )
