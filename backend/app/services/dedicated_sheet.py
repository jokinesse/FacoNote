"""
Feuille seule (corniche) : une pièce marquée reçoit sa propre feuille de bobine.
Largeur : la plus petite largeur de bobine de la matière qui contient le DEV.
Seule source de la largeur et des refus (route dedicated-sheets et calculate).
"""

from app.core.constants import UNKNOWN_METAL, resolve_material_spec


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
