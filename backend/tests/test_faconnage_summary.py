"""
Tableau du calculateur Pièce (pieces-summary) par type de façonnage : grille = union des bornes
des types présents, une ligne par clé de groupe, poids par le métal (None sans métal),
saisies JD à développé interdit à part. Non-régression : capture B0 (commit 2fb1cc5).
"""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.admin_security import reset_security_state_for_tests
from app.core.constants import DEV_PIECE_BOUNDS, LEGACY_MATERIAL_FACONNAGE
from app.main import app

client = TestClient(app)
BASE = Path(__file__).parent / "fixtures" / "faconnage_base_2fb1cc5"
NEW_TOP = ("entry_bounds", "invalid_entries")
NEW_MATERIAL = ("faconnage", "matiere_d365", "epaisseur_d365", "official", "cut_available", "metal", "coil_widths_mm")


def summary(entries: list[dict[str, Any]]) -> Any:
    reset_security_state_for_tests()
    return client.post("/api/v1/optimizer/pieces-summary", json={"entries": entries})


def entry(id_: str, dev: int, qty: int, length: float, material: str) -> dict[str, Any]:
    return {"id": id_, "dev": dev, "quantity": qty, "unit_length_m": length, "material": material}


@pytest.mark.parametrize("path", sorted(BASE.glob("*__pieces-summary.json")), ids=lambda p: p.stem)
def test_pieces_summary_same_as_base(path: Path) -> None:
    """Les 10 matières FSM/FSMALU : champs existants identiques à la capture B0 ; champs ajoutés à part."""
    capture = json.loads(path.read_text(encoding="utf-8"))
    [case] = capture["cases"]
    resp = summary(case["request"]["entries"])
    assert resp.status_code == 200
    data = resp.json()
    material = capture["material"]
    # Champs ajoutés
    added_top = {k: data.pop(k) for k in NEW_TOP}
    assert added_top["invalid_entries"] == []
    assert [b["id"] for b in added_top["entry_bounds"]] == [e["id"] for e in case["request"]["entries"]]
    assert [b["bound"] for b in added_top["entry_bounds"]] == [100, 100, 333, 450, 1000, 1100, 1100]
    assert data["totals"].pop("materials_without_weight") == []
    [mat] = data["materials"]
    added = {k: mat.pop(k) for k in NEW_MATERIAL}
    assert added["faconnage"] == LEGACY_MATERIAL_FACONNAGE[material]
    assert added["official"] == added["metal"] == material and added["cut_available"] is True
    # Champs existants : à l'identique, ordre compris
    assert json.dumps(data, ensure_ascii=False) == json.dumps(case["response"], ensure_ascii=False)


def test_empty_summary_grid_unchanged() -> None:
    data = summary([]).json()
    assert [r["bound"] for r in data["bound_rows"]] == list(DEV_PIECE_BOUNDS)
    assert data["entry_bounds"] == [] and data["invalid_entries"] == []


def test_mix_fsm_fto_grid_is_union() -> None:
    data = summary([
        entry("a", 1150, 1, 2.0, "Zinc Naturel 0.7"),
        entry("b", 1201, 1, 2.0, "FTO · GALVA · 1.0 mm"),
        entry("c", 333, 1, 2.0, "FTO · GALVA · 1.0 mm"),
    ]).json()
    bounds = [r["bound"] for r in data["bound_rows"] if r["is_empty"] or r["bound"] not in (333, 1100, 1250)]
    assert sorted({r["bound"] for r in data["bound_rows"]}) == list(DEV_PIECE_BOUNDS) + [1200, 1250, 1500]
    assert bounds == sorted(bounds)
    filled = [(r["bound"], r["material"]) for r in data["bound_rows"] if not r["is_empty"]]
    assert filled == [(333, "FTO · GALVA · 1.0 mm"), (1100, "Zinc Naturel 0.7"), (1250, "FTO · GALVA · 1.0 mm")]
    assert not any(r["bound"] > 1100 and r["material"] == "Zinc Naturel 0.7" for r in data["bound_rows"])
    assert data["entry_bounds"] == [{"id": "a", "bound": 1100}, {"id": "b", "bound": 1250}, {"id": "c", "bound": 333}]


def test_jd_attached_and_fsm_two_lines_same_family_and_weight() -> None:
    data = summary([entry("j", 530, 2, 3.0, "JD · ZN · 0.7 mm"), entry("z", 530, 2, 3.0, "Zinc Naturel 0.7")]).json()
    mats = {m["material"]: m for m in data["materials"]}
    assert list(mats) == ["JD · ZN · 0.7 mm", "Zinc Naturel 0.7"]
    jd, zn = mats["JD · ZN · 0.7 mm"], mats["Zinc Naturel 0.7"]
    assert jd["family"] == zn["family"] == "ZINC"
    assert jd["weight_kg"] == zn["weight_kg"] == 16.03
    assert (jd["faconnage"], jd["matiere_d365"], jd["epaisseur_d365"]) == ("JD", "ZN", "0.7 mm")
    assert jd["official"] == "Zinc Naturel 0.7" and jd["cut_available"] is True
    assert (zn["faconnage"], zn["matiere_d365"]) == ("FSM", "ZN")
    filled = [(r["bound"], r["material"]) for r in data["bound_rows"] if not r["is_empty"]]
    assert filled == [(530, "JD · ZN · 0.7 mm"), (600, "Zinc Naturel 0.7")]
    assert data["zinc"]["weight_kg"] == 32.06
    assert data["totals"]["weight_net_kg"] == 32.06
    assert data["dev_rows"][0]["is_shared_dev"] is True


def test_material_with_unknown_metal_has_no_weight() -> None:
    data = summary([entry("g", 250, 2, 3.0, "FTO · BARDAGE · 1.0 mm"), entry("z", 250, 1, 2.0, "Zinc ATZ 0.8")]).json()
    mats = {m["material"]: m for m in data["materials"]}
    bardage = mats["FTO · BARDAGE · 1.0 mm"]
    assert bardage["weight_kg"] is None and bardage["surface_m2"] == 1.5
    assert bardage["family"] == "AUTRE" and bardage["official"] is None and bardage["cut_available"] is True
    assert (bardage["faconnage"], bardage["matiere_d365"], bardage["epaisseur_d365"]) == ("FTO", "BARDAGE", "1.0 mm")
    rows = [r for r in data["bound_rows"] if r["material"] == "FTO · BARDAGE · 1.0 mm"]
    assert [(r["weight_kg"], r["weight_net_kg"]) for r in rows] == [(None, None)]
    assert [r["weight_kg"] for r in data["dev_rows"] if r["material"] == "FTO · BARDAGE · 1.0 mm"] == [None]
    assert data["totals"]["materials_without_weight"] == ["FTO · BARDAGE · 1.0 mm"]
    assert data["totals"]["weight_net_kg"] == mats["Zinc ATZ 0.8"]["weight_kg"] == 2.88
    assert data["totals"]["length_m"] == 8.0 and data["totals"]["surface_net_m2"] == 2.0
    assert data["alu"]["quantity"] == 0 and data["zinc"]["quantity"] == 1


def test_jd_dev_not_allowed_is_invalid_entry() -> None:
    data = summary([entry("ok", 430, 1, 2.0, "JD · ZN · 0.7 mm"), entry("ko", 450, 3, 2.0, "JD · ZN · 0.7 mm")]).json()
    assert data["invalid_entries"] == [{
        "id": "ko", "material": "JD · ZN · 0.7 mm", "dev": 450,
        "message": "JD : développé 430, 530 ou 600 seulement (reçu 450). Autre développé : choisissez un autre type.",
    }]
    assert data["entry_bounds"] == [{"id": "ok", "bound": 430}]
    assert data["totals"]["quantity"] == 1 and data["totals"]["length_m"] == 2.0
    assert [r["dev"] for r in data["dev_rows"]] == [430]
    assert all(c["id"] != "ko" for r in data["bound_rows"] for c in r["cuts"])
    assert [m["quantity"] for m in data["materials"]] == [1]


def test_unknown_key_refused() -> None:
    resp = summary([entry("x", 430, 1, 2.0, "JD · ZORGLUB · 0.7 mm")])
    assert resp.status_code == 200  # la ligne est signalée, le reste du tableau se calcule
    [invalid] = resp.json()["invalid_entries"]
    assert (invalid["id"], invalid["material"]) == ("x", "JD · ZORGLUB · 0.7 mm")
    assert "Matière inconnue" in invalid["message"]
