"""
Modèles Pydantic des données de référence atelier (matières, largeurs, bornes).
Le frontend lit ces données au lieu d'avoir ses propres listes : une seule source.
"""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.coils import MetalFamily


class D365CoilArticle(BaseModel):
    """Code article D365 d'une bobine dans une largeur."""
    model_config = ConfigDict(extra="forbid")

    width_mm: int
    article: str = Field(..., description="Code article D365 (« AR » + 8 chiffres)")


class MaterialReference(BaseModel):
    """Une matière officielle et ses caractéristiques."""
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., description="Libellé officiel (ex: 'Zinc Quartz 0.7')")
    group: str = Field(..., description="Groupe d'affichage (ex: 'Zinc épaisseur 0.7')")
    finish: str = Field(..., description="Finition (ex: 'Quartz', 'RAL 7016')")
    family: MetalFamily
    thickness_mm: float
    surface_density_kg_m2: float
    coil_widths_mm: list[int] = Field(..., description="Largeurs de bobines disponibles pour cette matière")
    d365_matiere: str | None = Field(None, description="Champ « Matières » dans D365 (None = pas encore connu)")
    d365_epaisseur: str = Field(..., description="Champ « Epaisseur » dans D365 (ex: '0.7 mm')")
    d365_coil_articles: list[D365CoilArticle] = Field(
        default_factory=list, description="Codes article D365 des bobines (vide = aucun code)"
    )
    faconnage: str = Field(..., description="Type de façonnage D365 par défaut (page de d365_matiere)")


class FaconnageReference(BaseModel):
    """Un type de façonnage D365 : liste « Matières », cases d'épaisseur, bornes « Longueur »."""
    model_config = ConfigDict(extra="forbid")

    code: str = Field(..., description="FSM, FSMALU, FSMSPEC, FTO ou JD")
    matieres: list[str] = Field(..., description="Libellés exacts de la liste « Matières » D365 du type")
    epaisseurs: list[str] = Field(..., description="Cases d'épaisseur pré-remplies (vide = saisie libre seule)")
    matiere_epaisseurs: dict[str, list[str]] = Field(
        ..., description="Épaisseurs connues par matière du type (métal actuel) ; matière absente = rien de connu"
    )
    bounds_mm: list[int] = Field(..., description="Bornes « Longueur » de la page D365 du type")
    dev_exact: bool = Field(..., description="Le développé doit valoir une borne (JD : 430, 530 ou 600)")


class ReferenceResponse(BaseModel):
    """Toutes les données de référence utilisées par l'interface."""
    model_config = ConfigDict(extra="forbid")

    materials: list[MaterialReference]
    piece_bounds_mm: list[int] = Field(..., description="Bornes du calculateur Pièce")
    coil_widths_mm: list[int] = Field(..., description="Grille du calculateur Bobine (toutes largeurs confondues)")
    scrap_widths_mm: list[int] = Field(..., description="Largeurs des chutes de rack pré-coupées")
    faconnages: list[FaconnageReference] = Field(..., description="Types de façonnage, dans l'ordre des boutons")


class MaterialChoiceRequest(BaseModel):
    """
    Choix d'une matière : {faconnage, matiere, epaisseur} (écran de choix)
    ou {material} (sauvegarde, ligne existante, « + Autre nuance... »), jamais les deux.
    """
    model_config = ConfigDict(extra="forbid")

    faconnage: str | None = Field(None, max_length=20, description="Type de façonnage (FSM, FSMALU, FSMSPEC, FTO, JD)")
    matiere: str | None = Field(None, max_length=100, description="Libellé exact de la liste « Matières » du type")
    epaisseur: str | None = Field(None, max_length=40, description="Case du type ou saisie libre (ex: '0,7')")
    material: str | None = Field(None, max_length=100, description="Clé de groupe, nom officiel ou alias")

    @model_validator(mode="after")
    def _one_form(self) -> Self:
        choice = (self.faconnage, self.matiere, self.epaisseur)
        if self.material is not None:
            if any(v is not None for v in choice):
                raise ValueError("Donnez soit la matière, soit le type, la matière D365 et l'épaisseur, pas les deux.")
        elif any(v is None for v in choice):
            raise ValueError("Choix incomplet : type, matière D365 et épaisseur sont demandés.")
        return self


class MaterialChoiceResponse(BaseModel):
    """Matière choisie : clé de groupe (à garder telle quelle) et son groupe D365."""
    model_config = ConfigDict(extra="forbid")

    material: str = Field(..., description="Clé de groupe : nom officiel ou « TYPE · MATIERE · EPAISSEUR »")
    faconnage: str
    matiere: str = Field(..., description="Champ « Matières » D365")
    epaisseur: str = Field(..., description="Champ « Epaisseur » D365")
    official: str | None = Field(..., description="Matière actuelle rattachée ; null = aucune bobine connue dans D365")
    cut_available: bool = Field(..., description="Découpe et bobines possibles (toujours vrai depuis le 14/12/2026)")
    metal: str = Field(..., description="Matière de la découpe et des bobines : official, sinon la clé elle-même")
    has_coil_article: bool = Field(..., description="Au moins un code AR connu : l'extension remplit ses bobines")
    weight_known: bool = Field(..., description="Poids calculable (métal et épaisseur connus)")
    resolved_from: str | None = Field(
        None, description="Texte reçu, quand il a été ramené par un alias (absent sinon)"
    )
