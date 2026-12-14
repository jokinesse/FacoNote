"""
Matières sans code AR (ZN+, GALVA…) : bobines, découpe et poids calculés comme les autres, rien d'envoyé pour
leurs bobines. Récapitulatif des feuilles à sortir : découpe + bobines saisies à la main.
"""

from typing import Any

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
ZNP = "FSMSPEC · ZN+ · 0.7 mm"
ZN = "Zinc Naturel 0.7"


def post(route: str, body: dict[str, Any]) -> dict[str, Any]:
    resp = client.post(f"/api/v1/optimizer/{route}", json=body)
    assert resp.status_code == 200, resp.text
    data: dict[str, Any] = resp.json()
    return data


def cut(material: str) -> dict[str, Any]:
    return post("calculate", {"material": material, "pieces": [
        {"id": "a", "label": "x", "dev": 333, "length": 3.0, "quantity": 6, "material": material}]})


def coil(cid: str, width: int, qty: int, length: float, material: str) -> dict[str, Any]:
    return {"id": cid, "width": width, "quantity": qty, "unit_length_m": length, "material": material}


def test_cut_same_plan_as_same_metal() -> None:
    """ZN+ 0.7 : même plan, mêmes poids que Zinc Naturel 0.7 (même métal, épaisseur et largeurs), sous sa clé."""
    plus, zinc = cut(ZNP), cut(ZN)
    for field in ("material_efficiency_rate", "gross_weight_kg", "sheets_recap_totals"):
        assert plus[field] == zinc[field]
    assert {c["material"] for c in plus["cut_coils"]} == {ZNP}


def test_coil_summary_row() -> None:
    data = post("coil-summary", {"entries": [coil("1", 1000, 2, 5.0, ZNP)]})
    [row] = [r for r in data["rows"] if not r["is_empty"]]
    assert (row["material"], row["family"], row["length_m"], row["weight_kg"]) == (ZNP, "ZINC", 10.0, 50.4)
    assert row["d365_article"] is None and data["d365_coils_to_send"] == 0


def test_stock_recap_adds_manual_coils() -> None:
    recap = cut(ZN)["sheets_recap"]
    data = post("stock-recap", {"cut_recap": recap, "coils": [
        coil("1", 750, 2, 4.0, ZN), coil("2", 750, 1, 4.0, ZN), coil("3", 0, 1, 2.0, ZN), coil("4", 1000, 1, 5.0, ZNP)]})
    assert [m["material"] for m in data["materials"]] == [ZN, ZNP]
    by_hand = [f for f in data["materials"][0]["formats"] if not f["pieces"]]
    assert [(f["mother_width"], f["mother_length"], f["count"], f["total_length_m"], f["total_weight_kg"]) for f in by_hand] == [
        (750, 4.0, 3, 12.0, 45.36)]
    assert [f for f in data["materials"][0]["formats"] if f["pieces"]] == recap[0]["formats"]
    assert data["manual_sheets"] == 4
    assert data["totals"]["total_sheets"] == recap[0]["total_sheets"] + 4
    assert data["totals"]["total_length_m"] == recap[0]["total_length_m"] + 17.0
    assert [(w["mother_width"], w["total_length_m"]) for w in data["cumul"][1]["widths"]] == [(1000, 5.0)]


def test_stock_recap_without_manual_coil_is_cut_recap() -> None:
    result = cut(ZN)
    data = post("stock-recap", {"cut_recap": result["sheets_recap"], "coils": []})
    assert data["materials"] == result["sheets_recap"]
    assert data["totals"] == result["sheets_recap_totals"] and data["cumul"] == result["sheets_cumul"]
    assert data["manual_sheets"] == 0
