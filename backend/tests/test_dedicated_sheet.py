"""
Tests de la feuille seule (corniche) : largeur de la feuille d'une pièce marquée,
feuilles et bobines de la route dedicated-sheets.
"""

import pytest

from app.core.constants import OPEN_COIL_WIDTHS_MM, resolve_material_spec
from app.services.dedicated_sheet import DedicatedSheetError, dedicated_sheet_width

# --- Tâche 1 : largeur de la feuille --------------------------------------------------------------


@pytest.mark.parametrize(
    ("material", "dev", "width"),
    [
        ("Zinc Naturel 0.7", 450, 600),
        ("Zinc Naturel 0.7", 600, 600),
        ("Zinc Naturel 0.7", 601, 670),
        ("Zinc Naturel 0.7", 751, 1000),
        ("Zinc Naturel 0.8", 1050, 1100),
        ("Alu RAL 7016 0.7", 660, 1000),
    ],
)
def test_width_smallest_coil_holding_dev(material: str, dev: int, width: int) -> None:
    assert dedicated_sheet_width(material, dev) == width


def test_perforee_only_1000() -> None:
    assert dedicated_sheet_width("Zinc Perforée 1.0", 300) == 1000


def test_dev_wider_than_largest_coil_refused() -> None:
    with pytest.raises(DedicatedSheetError) as exc:
        dedicated_sheet_width("Zinc Naturel 0.7", 1200)
    assert str(exc.value) == (
        "Feuille seule impossible : DEV 1200 mm plus large que la plus grande bobine de Zinc Naturel 0.7 (1000 mm)."
    )


def test_unknown_metal_refused() -> None:
    key = "FTO · BARDAGE · 1.0 mm"  # cas INCONNU de test_material_ref.py
    with pytest.raises(DedicatedSheetError) as exc:
        dedicated_sheet_width(key, 450)
    assert str(exc.value) == f"Feuille seule impossible : largeurs de bobine inconnues pour {key}."


def test_key_without_ar_code_uses_open_widths() -> None:
    key = "JD · ZN+ · 0.7 mm"  # clé ZINC sans matière actuelle rattachée
    assert resolve_material_spec(key).standard_mother_widths_mm == OPEN_COIL_WIDTHS_MM["ZINC"]
    assert dedicated_sheet_width(key, 450) == 600


@pytest.mark.parametrize("key", ["FTO · INOX BRUT · 1.5 mm", "FTO · GALVA · 1.0 mm", "FSMSPEC · CU · 0.6 mm"])
def test_known_metal_without_widths_gets_1000(key: str) -> None:
    """Antoine, 2026-12-14 : « autres 1000 ». Métal connu sans largeurs propres : feuille de 1000, pas de refus."""
    assert dedicated_sheet_width(key, 450) == 1000
