"""
Modèles Pydantic de la commande envoyée vers l'extension « Façonote → D365 » :
pièces (DEV) et bobines d'une même commande, regroupées par matière (une page D365 par groupe).
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.coils import CoilArticleChoice, CoilSummaryEntry
from app.models.pieces_summary import PieceSummaryEntry


class D365OrderRequest(BaseModel):
    """Saisies pièces et bobines d'une commande, de la plus ancienne à la plus récente."""
    model_config = ConfigDict(extra="forbid")

    order_number: str = Field(..., pattern=r"^CC\d{11}$", description="N° de commande D365 (CC + 11 chiffres)")
    pieces: list[PieceSummaryEntry] = Field(default_factory=list, max_length=5000)
    coils: list[CoilSummaryEntry] = Field(default_factory=list, max_length=2000)
    cut_coils: list[CoilSummaryEntry] = Field(
        default_factory=list, max_length=2000,
        description=(
            "Bobines et chutes de la découpe (calculate.cut_coils), additionnées aux bobines saisies "
            "(même matière et même largeur = une seule ligne). Vide = envoi identique à avant"
        ),
    )
    cut_chute_pieces: list[PieceSummaryEntry] = Field(
        default_factory=list, max_length=5000,
        description=(
            "Pièces prises dans les chutes de l'atelier (calculate.cut_chute_pieces) : elles partent "
            "sur la ligne CHUTE (cut_coils) et restent dans les DEV ; contrôlées contre les pièces "
            "saisies (CUT_PIECES_MISMATCH sinon)"
        ),
    )
    coil_articles: list[CoilArticleChoice] = Field(
        default_factory=list, max_length=2000,
        description=(
            "Codes AR choisis pour les bobines saisies et celles de la découpe (UNKNOWN_COIL_ARTICLE si le choix "
            "est inconnu ou contradictoire). Vide = codes par défaut, envoi identique à avant"
        ),
    )


class D365OrderCoil(BaseModel):
    """
    Une bobine à saisir dans la grille Nomenclature : quantité = longueur totale en mètres,
    sauf les codes de D365_COIL_ARTICLES_KG, saisis en kilos (quantity_kg renseigné).
    """
    model_config = ConfigDict(extra="forbid")

    width_mm: int
    article: str = Field(..., description="Code article D365 (« AR » + 8 chiffres)")
    quantity_m: float = Field(..., description="Longueur totale en mètres, 2 décimales")
    quantity_kg: float | None = Field(
        None, description="Poids en kilos, 2 décimales, à saisir à la place des mètres ; null = saisie en mètres"
    )


class D365OrderGroup(BaseModel):
    """
    Une matière de la commande (une tâche dans l'extension).
    Message version 1 (pièces seules) : seulement material, matiere, epaisseur, lengths.
    Message version 3 (au moins un groupe FSMSPEC, FTO ou JD) : champs de la version 2 + faconnage.
    """
    model_config = ConfigDict(extra="forbid")

    material: str = Field(..., description="Clé de groupe : nom officiel ou « TYPE · MATIERE · EPAISSEUR »")
    matiere: str | None = Field(..., description="Champ « Matières » D365 (None si inconnu, bobines seules)")
    epaisseur: str | None = Field(..., description="Champ « Epaisseur » D365 (None si inconnu, bobines seules)")
    lengths: dict[str, float] = Field(..., description="Borne (mm) -> longueur (m), toutes les bornes du type de façonnage")
    has_pieces: bool | None = None
    coils: list[D365OrderCoil] | None = None
    all_articles: list[str] | None = Field(
        None, description="Tous les codes AR de la matière (reconnaissance de la grille)"
    )
    chute_m: float | None = Field(None, description="Chutes de la matière en mètres, 2 décimales")
    faconnage: str | None = Field(None, description="Type de façonnage D365 ; version 3 seulement, absent en v1 et v2")


D365OrderIssueCode = Literal[
    "NO_MATIERE_LABEL", "EMPTY", "NO_COIL_ARTICLE", "SHEET_NOT_COIL", "ROUNDS_TO_ZERO", "QUANTITY_TOO_LARGE",
    "CUT_PIECES_MISMATCH", "DEV_NOT_ALLOWED", "UNKNOWN_MATERIAL", "TOO_MANY_GROUPS",
    "UNKNOWN_COIL_ARTICLE",
]


class D365OrderIssue(BaseModel):
    """Erreur (envoi refusé) ou avertissement (envoi du reste)."""
    model_config = ConfigDict(extra="forbid")

    material: str | None = Field(..., description="Matière concernée (None si plusieurs ou aucune)")
    code: D365OrderIssueCode
    message: str


class D365OrderResponse(BaseModel):
    """Commande prête pour l'extension. errors non vide = envoi refusé."""
    model_config = ConfigDict(extra="forbid")

    order_number: str
    version: Literal[1, 2, 3] = Field(
        ..., description="1 = pièces seules, 2 = avec bobines, 3 = au moins un groupe FSMSPEC, FTO ou JD"
    )
    groups: list[D365OrderGroup]
    errors: list[D365OrderIssue] = Field(default_factory=list)
    warnings: list[D365OrderIssue] = Field(default_factory=list)
