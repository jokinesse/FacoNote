"""
Tests de la corniche : largeur de la bobine d'une pièce marquée,
lignes bobine de la route dedicated-sheets.
"""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.admin_security import reset_security_state_for_tests
from app.core.constants import OPEN_COIL_WIDTHS_MM, resolve_material_spec
from app.main import app
from app.models.dedicated_sheet import DedicatedSheetsResponse
from app.models.pieces_summary import PieceSummaryEntry
from app.services.dedicated_sheet import DedicatedSheetError, build_dedicated_sheets, dedicated_sheet_width
from app.services.nesting_engine import split_to_max_sheet_length as nesting_split
from app.services.sheet_lengths import split_to_max_sheet_length

# --- Largeur de la bobine ------------------------------------------------------------------------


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
    """Antoine, 2026-12-14 : « autres 1000 ». Métal connu sans largeurs propres : bobine de 1000, pas de refus."""
    assert dedicated_sheet_width(key, 450) == 1000


# --- Lignes bobine de la route dedicated-sheets --------------------------------------------------

client = TestClient(app)
ROUTE = "/api/v1/optimizer/dedicated-sheets"


def _piece(entry_id: str, dev: int, quantity: int, length_m: float, material: str = "Zinc Naturel 0.7") -> PieceSummaryEntry:
    return PieceSummaryEntry(id=entry_id, dev=dev, quantity=quantity, unit_length_m=length_m, material=material)


def _lines(result: DedicatedSheetsResponse, index: int = 0) -> list[tuple[int, int, float, float]]:
    return [(c.width, c.quantity, c.unit_length_m, c.total_length_m) for c in result.sheets[index].lines]


def test_split_to_max_sheet_length_neutral_module() -> None:
    """Module neutre (sans le moteur) ; le moteur le ré-exporte pour les tests existants."""
    assert split_to_max_sheet_length is nesting_split
    assert split_to_max_sheet_length(13.0) == [4.333, 4.333, 4.334]


def test_one_corniche_one_line() -> None:
    result = build_dedicated_sheets([_piece("e-1", 450, 2, 3.0)])
    assert result.sheets[0].width_mm == 600
    assert _lines(result) == [(600, 2, 3.0, 6.0)]
    assert result.sheets[0].model_dump() == {
        "entry_id": "e-1", "material": "Zinc Naturel 0.7", "dev": 450, "width_mm": 600,
        "lines": [{"width": 600, "quantity": 2, "unit_length_m": 3.0, "total_length_m": 6.0}],
    }
    assert result.errors == []


def test_long_piece_lines_per_part_length() -> None:
    assert _lines(build_dedicated_sheets([_piece("e-1", 450, 1, 8.0)])) == [(600, 2, 4.0, 8.0)]
    assert _lines(build_dedicated_sheets([_piece("e-1", 450, 1, 13.0)])) == [
        (600, 2, 4.333, 8.666),
        (600, 1, 4.334, 4.334),
    ]


def test_lines_per_entry_not_grouped() -> None:
    result = build_dedicated_sheets([_piece("e-1", 450, 2, 3.0), _piece("e-2", 450, 2, 3.0)])
    assert [s.entry_id for s in result.sheets] == ["e-1", "e-2"]
    assert _lines(result, 0) == [(600, 2, 3.0, 6.0)]
    assert _lines(result, 1) == [(600, 2, 3.0, 6.0)]


def test_alias_key_same_metal() -> None:
    result = build_dedicated_sheets(
        [_piece("e-1", 450, 1, 3.0, "JD · ZN · 0.7 mm"), _piece("e-2", 450, 1, 3.0, "Zinc Naturel 0.7")]
    )
    assert [s.material for s in result.sheets] == ["Zinc Naturel 0.7", "Zinc Naturel 0.7"]
    assert _lines(result, 0) == _lines(result, 1) == [(600, 1, 3.0, 3.0)]


def test_errors_per_line() -> None:
    result = build_dedicated_sheets([_piece("e-9", 1200, 1, 3.0), _piece("e-1", 450, 1, 3.0)])
    assert [e.model_dump() for e in result.errors] == [
        {
            "entry_id": "e-9",
            "message": "Feuille seule impossible : DEV 1200 mm plus large que la plus grande bobine "
            "de Zinc Naturel 0.7 (1000 mm).",
        }
    ]
    assert [s.entry_id for s in result.sheets] == ["e-1"]
    assert _lines(result) == [(600, 1, 3.0, 3.0)]


def test_unreadable_key_is_line_error() -> None:
    body = {"pieces": [{"id": "e-1", "dev": 450, "quantity": 1, "unit_length_m": 3.0, "material": "JD · ZORGLUB · 0.7 mm"}]}
    response = client.post(ROUTE, json=body)
    assert response.status_code == 200
    data = response.json()
    assert data["sheets"] == []
    assert [e["entry_id"] for e in data["errors"]] == ["e-1"]
    assert data["errors"][0]["message"]


def test_route_contract() -> None:
    piece = {"id": "e-17", "dev": 450, "quantity": 2, "unit_length_m": 8.0, "material": "Zinc Naturel 0.7"}
    response = client.post(ROUTE, json={"pieces": [piece]})
    assert response.status_code == 200
    assert response.json() == {
        "sheets": [{"entry_id": "e-17", "material": "Zinc Naturel 0.7", "dev": 450, "width_mm": 600,
                    "lines": [{"width": 600, "quantity": 4, "unit_length_m": 4.0, "total_length_m": 16.0}]}],
        "errors": [],
    }
    assert client.post(ROUTE, json={"pieces": [piece], "extra": 1}).status_code == 422
    assert client.post(ROUTE, json={"pieces": [{**piece, "extra": 1}]}).status_code == 422
    assert client.post(ROUTE, json={"pieces": []}).json() == {"sheets": [], "errors": []}
    assert client.post(ROUTE, json={"pieces": [piece] * 201}).status_code == 422


def test_quantity_split_over_10000() -> None:
    """Quantité d'une ligne plafonnée (10000 au plus) : coupée, somme inchangée."""
    result = build_dedicated_sheets([_piece("e-1", 450, 6000, 8.0)])
    quantities = [line.quantity for line in result.sheets[0].lines]
    assert all(q <= 10000 for q in quantities)
    assert sum(quantities) == 12000
    assert all(line.unit_length_m == 4.0 for line in result.sheets[0].lines)
    assert [line.total_length_m for line in result.sheets[0].lines] == [q * 4.0 for q in quantities]


def test_response_has_no_coils_key() -> None:
    piece = {"id": "e-1", "dev": 450, "quantity": 1, "unit_length_m": 13.0, "material": "Zinc Naturel 0.7"}
    data = client.post(ROUTE, json={"pieces": [piece]}).json()
    assert "coils" not in data
    assert "part_lengths_m" not in data["sheets"][0]
    assert data["sheets"][0]["lines"] == [
        {"width": 600, "quantity": 2, "unit_length_m": 4.333, "total_length_m": 8.666},
        {"width": 600, "quantity": 1, "unit_length_m": 4.334, "total_length_m": 4.334},
    ]


# --- calculate ne connaît plus la feuille posée par le moteur --------------------------------------

CALC = "/api/v1/optimizer/calculate"


def _calc_piece(**extra: Any) -> dict[str, Any]:
    return {"id": "e-1", "label": "e-1", "dev": 450, "length": 3.0, "quantity": 2, "material": "Zinc Naturel 0.7",
            **extra}


def test_calculate_refuses_dedicated_sheet_key() -> None:
    reset_security_state_for_tests()
    response = client.post(CALC, json={"pieces": [_calc_piece(dedicated_sheet=True)]})
    assert response.status_code == 422, response.text


def test_slit_has_no_dedicated_sheet_key() -> None:
    reset_security_state_for_tests()
    response = client.post(CALC, json={"pieces": [_calc_piece(), _calc_piece(id="e-2", label="e-2", dev=300)]})
    assert response.status_code == 200, response.text
    slits = response.json()["slits"]
    assert slits
    assert all("dedicated_sheet" not in slit for slit in slits)
