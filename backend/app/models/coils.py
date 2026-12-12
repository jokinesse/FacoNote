"""
Modèles Pydantic du calculateur Bobine (onglet Bobine du calculateur atelier).
On saisit la largeur de bobine consommée (0 = chute), la quantité et la longueur.
Le backend valide chaque saisie et calcule le tableau récapitulatif.
"""

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

MetalFamily = Literal["ALU", "ZINC", "AUTRE"]


class CoilEncodeRequest(BaseModel):
    """Saisie brute d'une ligne bobine, telle que tapée par l'opérateur."""
    model_config = ConfigDict(extra="forbid")

    width: str = Field(
        ..., min_length=1, max_length=64,
        description="Largeur de bobine en mm, expression autorisée (ex: '1000'). 0 = chute",
    )
    quantity: int = Field(..., ge=1, le=10000, description="Nombre de feuilles")
    length: str = Field(
        ..., min_length=1, max_length=128,
        description="Longueur d'une feuille, expression autorisée (ex: '3.5' ou '2*1.5+4')",
    )
    length_unit: Literal["m", "mm"] = Field("m", description="Unité de la longueur saisie")
    material: str = Field("Zinc Naturel 0.7", min_length=1, max_length=100, description="Matière")


class CoilEncodeResponse(BaseModel):
    """Saisie bobine validée et calculée."""
    model_config = ConfigDict(extra="forbid")

    width: int = Field(..., description="Largeur de bobine en mm (0 = chute)")
    quantity: int = Field(..., description="Nombre de feuilles")
    unit_length_m: float = Field(..., description="Longueur d'une feuille en mètres")
    total_length_m: float = Field(..., description="Métrage total de la saisie en mètres")
    material: str = Field(..., description="Matière normalisée")
    is_chute: bool = Field(..., description="Vrai si largeur 0 (chute notée hors totaux)")
    is_standard: bool = Field(..., description="Vrai si la largeur est une largeur de bobine de la matière")


class CoilSummaryEntry(BaseModel):
    """Une saisie bobine déjà validée, envoyée pour le calcul du tableau."""
    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1, max_length=64, description="Identifiant de la saisie côté interface")
    width: int = Field(..., ge=0, le=5000, description="Largeur de bobine en mm (0 = chute)")
    quantity: int = Field(..., ge=1, le=10000, description="Nombre de feuilles")
    unit_length_m: float = Field(..., gt=0.0, le=1000.0, description="Longueur d'une feuille en mètres")
    material: str = Field(..., min_length=1, max_length=100, description="Matière")


class CoilArticleChoice(BaseModel):
    """Code AR choisi par l'opérateur pour une bobine (matière + largeur), à la place du code par défaut."""
    model_config = ConfigDict(extra="forbid")

    material: str = Field(..., min_length=1, max_length=100, description="Matière (un alias rejoint sa matière)")
    width: int = Field(..., ge=1, le=5000, description="Largeur de bobine en mm")
    article: str = Field(..., min_length=1, max_length=20, description="Code article D365 choisi")


class CoilSummaryRequest(BaseModel):
    """Liste des saisies bobines, de la plus ancienne à la plus récente."""
    model_config = ConfigDict(extra="forbid")

    entries: list[CoilSummaryEntry] = Field(default_factory=list, max_length=2000)
    cut_entries: list[CoilSummaryEntry] = Field(
        default_factory=list, max_length=2000,
        description=(
            "Bobines et chutes de la découpe (calculate.cut_coils), ajoutées aux saisies : "
            "les comptes d365_coils_to_send / d365_chutes_to_send portent alors sur l'ensemble. "
            "Vide = tableau identique à celui des seules saisies"
        ),
    )
    coil_articles: list[CoilArticleChoice] = Field(
        default_factory=list, max_length=2000,
        description="Codes AR choisis (saisies et découpe) ; matière et largeur absentes d'ici = code par défaut",
    )


class CoilSheetDetail(BaseModel):
    """Détail d'une saisie dans une ligne du tableau (ex: 3 × 2.5 m)."""
    model_config = ConfigDict(extra="forbid")

    id: str
    quantity: int
    unit_length_m: float


class CoilArticleOption(BaseModel):
    """Un code AR possible pour une bobine."""
    model_config = ConfigDict(extra="forbid")

    article: str = Field(..., description="Code article D365 (« AR » + 8 chiffres)")
    label: str | None = Field(..., description="Fournisseur (None = pas renseigné)")
    is_default: bool = Field(..., description="Vrai pour le code retenu sans choix de l'opérateur")


class CoilRowModel(BaseModel):
    """Ligne du tableau : une largeur de bobine dans une matière (ou largeur standard vide)."""
    model_config = ConfigDict(extra="forbid")

    width: int
    material: str = Field(..., description="Matière (vide pour une largeur standard sans saisie)")
    family: MetalFamily
    is_standard: bool
    is_empty: bool
    quantity: int
    length_m: float
    surface_m2: float
    weight_kg: float
    materials_in_width: int = Field(..., description="Nombre de matières utilisant cette largeur")
    available_materials: list[str] = Field(
        default_factory=list, description="Matières officielles disponibles dans cette largeur"
    )
    sheets: list[CoilSheetDetail]
    d365_article: str | None = Field(
        None, description="Code article D365 retenu pour la bobine (None = pas de code, choix refusé ou ligne vide)"
    )
    d365_articles: list[CoilArticleOption] = Field(
        default_factory=list, description="Codes AR possibles, celui par défaut en premier (vide = aucun code)"
    )
    d365_article_error: str | None = Field(
        None, description="Message si le code choisi est inconnu ou si plusieurs codes sont choisis (None = correct)"
    )


class CoilChuteModel(BaseModel):
    """Chutes notées pour une matière (hors totaux)."""
    model_config = ConfigDict(extra="forbid")

    material: str
    family: MetalFamily
    quantity: int
    length_m: float
    sheets: list[CoilSheetDetail]


class CoilFamilyTotals(BaseModel):
    """Totaux d'une famille de métal (ALU ou ZINC)."""
    model_config = ConfigDict(extra="forbid")

    quantity: int
    length_m: float
    weight_kg: float


class CoilMaterialTotals(BaseModel):
    """Totaux d'une matière précise (ex : Zinc ATZ 0.7), pour le filtre par matière."""
    model_config = ConfigDict(extra="forbid")

    material: str
    family: MetalFamily
    quantity: int
    length_m: float
    weight_kg: float


class CoilTotalsModel(BaseModel):
    """Totaux généraux du calcul bobines (chutes exclues)."""
    model_config = ConfigDict(extra="forbid")

    quantity: int
    length_m: float
    surface_m2: float
    weight_kg: float
    chutes_quantity: int
    chutes_length_m: float


class CoilSummaryResponse(BaseModel):
    """Tableau récapitulatif complet du calculateur Bobine."""
    model_config = ConfigDict(extra="forbid")

    rows: list[CoilRowModel]
    chutes: list[CoilChuteModel]
    totals: CoilTotalsModel
    alu: CoilFamilyTotals
    zinc: CoilFamilyTotals
    materials: list[CoilMaterialTotals] = Field(default_factory=list)
    standard_widths: list[int]
    d365_coils_to_send: int = Field(
        0, description="Lignes bobine envoyées vers D365 (code AR et quantité arrondie > 0)"
    )
    d365_chutes_to_send: int = Field(
        0, description="Matières dont la chute est envoyée vers D365 (code AR et quantité arrondie > 0)"
    )
