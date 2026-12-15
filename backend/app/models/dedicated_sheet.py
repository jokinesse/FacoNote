"""
Modèles Pydantic de la feuille seule (corniche) : route POST /optimizer/dedicated-sheets.
Une pièce marquée reçoit sa propre feuille ; la route rend sa largeur et les bobines à envoyer depuis ①.
"""

from pydantic import BaseModel, ConfigDict, Field

from app.models.coils import CoilSummaryEntry
from app.models.pieces_summary import PieceSummaryEntry


class DedicatedSheetsRequest(BaseModel):
    """Seulement les lignes pièces marquées « Feuille seule »."""
    model_config = ConfigDict(extra="forbid")

    pieces: list[PieceSummaryEntry] = Field(default_factory=list, max_length=200)


class DedicatedSheetModel(BaseModel):
    """Feuille seule d'une ligne marquée."""
    model_config = ConfigDict(extra="forbid")

    entry_id: str
    material: str = Field(..., description="Métal (matière de la bobine)")
    dev: int
    width_mm: int = Field(..., description="Plus petite largeur de bobine de la matière qui contient le DEV")
    part_lengths_m: list[float] = Field(..., description="Longueur unitaire coupée en parts égales (≤ 6 m)")
    quantity: int


class DedicatedSheetIssue(BaseModel):
    """Ligne marquée refusée (DEV trop large, matière illisible, largeurs inconnues)."""
    model_config = ConfigDict(extra="forbid")

    entry_id: str
    message: str


class DedicatedSheetsResponse(BaseModel):
    """Feuilles des lignes marquées, bobines regroupées (métal × largeur × longueur) et refus par ligne."""
    model_config = ConfigDict(extra="forbid")

    sheets: list[DedicatedSheetModel]
    coils: list[CoilSummaryEntry]
    errors: list[DedicatedSheetIssue]
