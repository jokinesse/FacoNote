"""
Modèles Pydantic de la corniche : route POST /optimizer/dedicated-sheets.
Une pièce marquée « Corniche » reçoit ses lignes bobine prêtes (largeur, quantité, longueurs), ajoutées en ①.
"""

from pydantic import BaseModel, ConfigDict, Field

from app.models.pieces_summary import PieceSummaryEntry


class DedicatedSheetsRequest(BaseModel):
    """Seulement les lignes pièces marquées « Corniche »."""
    model_config = ConfigDict(extra="forbid")

    pieces: list[PieceSummaryEntry] = Field(default_factory=list, max_length=200)


class DedicatedCoilLine(BaseModel):
    """Ligne bobine d'une corniche : une par longueur de part (quantité ≤ 10000 par ligne)."""
    model_config = ConfigDict(extra="forbid")

    width: int = Field(..., description="Largeur de la bobine (mm)")
    quantity: int = Field(..., description="Quantité de la pièce × nombre de parts de cette longueur")
    unit_length_m: float = Field(..., description="Longueur d'une part (≤ 6 m)")
    total_length_m: float = Field(..., description="Métrage : quantité × longueur unitaire")


class DedicatedSheetModel(BaseModel):
    """Corniche d'une ligne marquée : largeur et lignes bobine."""
    model_config = ConfigDict(extra="forbid")

    entry_id: str
    material: str = Field(..., description="Métal (matière de la bobine)")
    dev: int
    width_mm: int = Field(..., description="Plus petite largeur de bobine de la matière qui contient le DEV")
    lines: list[DedicatedCoilLine] = Field(..., description="Lignes bobine, dans l'ordre des parts")


class DedicatedSheetIssue(BaseModel):
    """Ligne marquée refusée (DEV trop large, matière illisible, largeurs inconnues)."""
    model_config = ConfigDict(extra="forbid")

    entry_id: str
    message: str


class DedicatedSheetsResponse(BaseModel):
    """Lignes bobine de chaque ligne marquée (jamais regroupées) et refus par ligne."""
    model_config = ConfigDict(extra="forbid")

    sheets: list[DedicatedSheetModel]
    errors: list[DedicatedSheetIssue]
