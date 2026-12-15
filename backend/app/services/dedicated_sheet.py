"""
Feuille seule (corniche) : une pièce marquée reçoit sa propre feuille de bobine.
Largeur : la plus petite largeur de bobine de la matière qui contient le DEV.
Seule source de la largeur et des refus (route dedicated-sheets et calculate).
"""

from app.core.constants import UNKNOWN_METAL, resolve_material_spec
from app.models.coils import CoilSummaryEntry
from app.models.dedicated_sheet import DedicatedSheetIssue, DedicatedSheetModel, DedicatedSheetsResponse
from app.models.pieces import ShapedPieceModel
from app.models.pieces_summary import PieceSummaryEntry
from app.services.material_ref import coil_metal
from app.services.sheet_lengths import split_to_max_sheet_length
from app.services.sheets_recap import _split_quantity


class DedicatedSheetError(ValueError):
    """Feuille seule impossible (DEV trop large, largeurs de bobine inconnues)."""


def dedicated_sheet_width(material: str, dev: int) -> int:
    """
    Largeur (mm) de la feuille seule d'une pièce de DEV donné. material : métal ou clé « · ».
    Métal inconnu : refus (jamais de largeur devinée). Aucune bobine assez large : refus.
    """
    spec = resolve_material_spec(material)
    if spec.metal_type == UNKNOWN_METAL:
        raise DedicatedSheetError(f"Feuille seule impossible : largeurs de bobine inconnues pour {material}.")
    widths = [w for w in spec.standard_mother_widths_mm if w >= dev]
    if not widths:
        raise DedicatedSheetError(
            f"Feuille seule impossible : DEV {dev} mm plus large que la plus grande bobine de {material} "
            f"({max(spec.standard_mother_widths_mm)} mm)."
        )
    return min(widths)


def check_dedicated_pieces(pieces: list[ShapedPieceModel]) -> None:
    """
    Contrôle de calculate avant le moteur : chaque pièce BOBINE marquée doit avoir sa feuille.
    pieces : matière déjà ramenée au métal. Refus : DedicatedSheetError (422 dans la route).
    """
    for piece in pieces:
        if piece.dedicated_sheet and piece.source_type in (None, "BOBINE"):
            dedicated_sheet_width(piece.material, piece.dev)


def build_dedicated_sheets(pieces: list[PieceSummaryEntry]) -> DedicatedSheetsResponse:
    """
    Feuilles des lignes marquées et bobines à envoyer depuis ① (ids ded-s-N).
    Bobines regroupées par métal × largeur × longueur de part, dans l'ordre d'apparition ;
    quantité = somme de (quantité × nombre de parts de cette longueur), coupée à 10000 au plus.
    Matière illisible ou feuille impossible : erreur sur la ligne, les autres lignes sont calculées.
    """
    sheets: list[DedicatedSheetModel] = []
    errors: list[DedicatedSheetIssue] = []
    counts: dict[tuple[str, int, float], int] = {}
    for piece in pieces:
        try:
            metal = coil_metal(piece.material)
            width = dedicated_sheet_width(metal, piece.dev)
        except ValueError as exc:
            errors.append(DedicatedSheetIssue(entry_id=piece.id, message=str(exc)))
            continue
        parts = split_to_max_sheet_length(piece.unit_length_m)
        sheets.append(
            DedicatedSheetModel(
                entry_id=piece.id, material=metal, dev=piece.dev, width_mm=width,
                part_lengths_m=parts, quantity=piece.quantity,
            )
        )
        for length in parts:
            key = (metal, width, length)
            counts[key] = counts.get(key, 0) + piece.quantity
    coils: list[CoilSummaryEntry] = []
    for (metal, width, length), count in counts.items():
        for quantity in _split_quantity(count):
            coils.append(
                CoilSummaryEntry(
                    id=f"ded-s-{len(coils) + 1}", width=width, quantity=quantity, unit_length_m=length, material=metal,
                )
            )
    return DedicatedSheetsResponse(sheets=sheets, coils=coils, errors=errors)
