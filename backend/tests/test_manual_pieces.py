"""
Pièces hors découpe (source_type MANUEL) : l'opérateur saisit leur bobine à la main.
Elles ne comptent ni dans le plan, ni dans les bobines, ni dans les totaux de la découpe.
"""

from typing import Any

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
ZN = "Zinc Naturel 0.7"


def piece(pid: str, dev: int, qty: int, length: float, source: str = "BOBINE") -> dict[str, Any]:
    return {
        "id": pid, "label": f"Dév {dev}", "dev": dev, "length": length, "quantity": qty,
        "material": ZN, "source_type": source,
    }


def calculate(pieces: list[dict[str, Any]]) -> dict[str, Any]:
    resp = client.post("/api/v1/optimizer/calculate", json={"material": ZN, "pieces": pieces})
    assert resp.status_code == 200, resp.text
    data: dict[str, Any] = resp.json()
    return {k: v for k, v in data.items() if k not in ("order_id", "timestamp")}


def test_manual_piece_same_plan_as_without_it() -> None:
    """Plan, bobines et totaux identiques à ceux de la même liste sans la pièce hors découpe."""
    others = [piece("a", 333, 6, 3.0), piece("c", 200, 2, 2.0, "RACK_SCRAP"), piece("d", 250, 3, 2.5)]
    with_manual = calculate([others[0], piece("b", 500, 4, 4.0, "MANUEL"), *others[1:]])
    assert with_manual.pop("manual_total_pieces") == 4
    without = calculate(others)
    assert without.pop("manual_total_pieces") == 0
    assert with_manual == without


def test_all_pieces_manual_gives_empty_cut() -> None:
    data = calculate([piece("a", 333, 6, 3.0, "MANUEL")])
    assert data["slits"] == [] and data["cut_coils"] == [] and data["cut_chute_pieces"] == []
    assert data["input_total_pieces"] == 0 and data["manual_total_pieces"] == 6
    assert data["total_gross_surface_m2"] == 0


def test_manual_piece_stays_in_d365_dev_with_typed_coil() -> None:
    """La pièce hors découpe part toujours en DEV ; seule la bobine saisie à la main part pour elle."""
    cut = calculate([piece("a", 333, 1, 3.0, "MANUEL")])
    resp = client.post("/api/v1/optimizer/d365-order", json={
        "order_number": "CC26000236736",
        "pieces": [{"id": "a", "dev": 333, "quantity": 1, "unit_length_m": 3.0, "material": ZN}],
        "coils": [{"id": "1", "width": 1000, "quantity": 1, "unit_length_m": 5.0, "material": ZN}],
        "cut_coils": cut["cut_coils"],
        "cut_chute_pieces": cut["cut_chute_pieces"],
    })
    assert resp.status_code == 200, resp.text
    [group] = resp.json()["groups"]
    assert group["lengths"]["333"] == 3.0
    assert [(c["width_mm"], c["quantity_m"]) for c in group["coils"]] == [(1000, 5.0)]
