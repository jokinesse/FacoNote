"""
Tests du tableau du calculateur Pièce (pieces-summary) et de l'encodage structuré (pieces-encode).
Les règles reproduisent l'interface d'avant la migration : vue par développement et totaux nets,
grille des bornes à la largeur de la borne, surface du pied de tableau aux bornes.
"""

from collections.abc import Iterable

import pytest
from fastapi.testclient import TestClient

from app.core.admin_security import reset_security_state_for_tests
from app.core.constants import DEV_PIECE_BOUNDS
from app.main import app
from app.models.pieces_summary import PieceEncodeItem, PieceSummaryEntry
from app.services.pieces_engine import encode_pieces, summarize_pieces

client = TestClient(app)


def entry(id_: str, dev: int, qty: int, length: float, material: str) -> PieceSummaryEntry:
    return PieceSummaryEntry(id=id_, dev=dev, quantity=qty, unit_length_m=length, material=material)


def test_empty_summary_has_all_bounds() -> None:
    s = summarize_pieces([])
    assert [r.bound for r in s.bound_rows] == list(DEV_PIECE_BOUNDS)
    assert all(r.is_empty for r in s.bound_rows)
    assert s.dev_rows == []
    assert s.totals.length_m == 0.0


def test_dev_rows_net_values_and_percent() -> None:
    s = summarize_pieces([
        entry("a", 180, 2, 3.0, "Zinc Quartz 0.7"),   # 6 m, borne 187
        entry("b", 180, 1, 4.0, "Zinc Quartz 0.7"),   # 4 m
        entry("c", 250, 5, 2.0, "Alu RAL 7016 0.7"),  # 10 m
    ])
    zinc = next(r for r in s.dev_rows if r.dev == 180)
    assert zinc.bound == 187
    assert zinc.quantity == 3
    assert zinc.length_m == 10.0
    assert zinc.surface_m2 == 1.8            # 0.180 × 10
    assert zinc.weight_kg == 9.07            # 1.8 × 5.04 = 9.072
    assert zinc.percent == 50.0
    assert [c.id for c in zinc.cuts] == ["a", "b"]

    alu = next(r for r in s.dev_rows if r.dev == 250)
    assert alu.weight_kg == 4.72             # 2.5 m² × 1.89 = 4.725
    assert s.totals.length_m == 20.0
    assert s.totals.quantity == 8


def test_bound_rows_use_bound_width() -> None:
    s = summarize_pieces([entry("a", 180, 2, 3.0, "Zinc Quartz 0.7")])
    row = next(r for r in s.bound_rows if r.bound == 187)
    assert not row.is_empty
    assert row.surface_m2 == 1.12            # 0.187 × 6 = 1.122
    assert row.weight_kg == 5.65             # 1.122 × 5.04 = 5.655
    assert row.percent == 100.0
    assert s.totals.surface_bound_m2 == 1.12
    assert s.totals.surface_net_m2 == 1.08   # 0.180 × 6
    assert s.totals.weight_net_kg == 5.44    # 1.08 × 5.04


def test_shared_dev_and_multi_material_bound() -> None:
    s = summarize_pieces([
        entry("a", 150, 1, 2.0, "Zinc Quartz 0.7"),
        entry("b", 150, 1, 2.0, "Alu RAL 7016 0.7"),
        entry("c", 120, 1, 2.0, "Zinc Quartz 0.7"),
    ])
    rows_150 = [r for r in s.dev_rows if r.dev == 150]
    assert all(r.is_shared_dev for r in rows_150)
    assert rows_150[0].shared_with_materials == ["Zinc Quartz 0.7"]
    assert not next(r for r in s.dev_rows if r.dev == 120).is_shared_dev

    bound_150 = [r for r in s.bound_rows if r.bound == 150]
    assert len(bound_150) == 2
    assert all(r.is_multi_material_bound and r.has_shared_dev for r in bound_150)
    bound_120 = next(r for r in s.bound_rows if r.bound == 120)
    assert not bound_120.is_multi_material_bound and not bound_120.has_shared_dev


def test_material_and_family_totals() -> None:
    s = summarize_pieces([
        entry("a", 200, 2, 3.0, "Zinc Quartz 0.7"),
        entry("b", 200, 1, 3.0, "Zinc Naturel 0.8"),
        entry("c", 300, 1, 4.0, "Alu RAL 9005 0.7"),
    ])
    assert [m.material for m in s.materials] == ["Alu RAL 9005 0.7", "Zinc Naturel 0.8", "Zinc Quartz 0.7"]
    assert s.zinc.quantity == 3 and s.zinc.length_m == 9.0
    assert s.zinc.weight_kg == round(6.05 + 3.46, 2)   # 1.2 m² × 5.04 + 0.6 m² × 5.76
    assert s.alu.length_m == 4.0
    assert s.alu.weight_kg == 2.27                     # 1.2 m² × 1.89
    assert sum(m.percent for m in s.materials) == pytest.approx(100.0, abs=0.2)


# --- Surface affichée au développé réel (décision du 2026-11-17) ----------------------
# Le bandeau « Surface et poids » et le pied « Total général » affichent totals.surface_net_m2,
# sur la même base que le poids (totals.weight_net_kg). totals.surface_bound_m2 reste rendu
# (compatibilité) mais n'est plus affiché.


def test_displayed_surface_uses_real_dev_like_weight() -> None:
    s = summarize_pieces([
        entry("a", 165, 10, 3.0, "Zinc Quartz 0.7"),  # borne 175 : 30 m
        entry("b", 280, 4, 6.0, "Zinc Quartz 0.7"),   # borne 285 : 24 m
        entry("c", 410, 2, 2.5, "Zinc Quartz 0.7"),   # borne 450 : 5 m
    ])
    # Avant : aux bornes 0.175 × 30 + 0.285 × 24 + 0.450 × 5 = 5.25 + 6.84 + 2.25
    assert s.totals.surface_bound_m2 == 14.34
    # Après : au développé réel 0.165 × 30 + 0.280 × 24 + 0.410 × 5 = 4.95 + 6.72 + 2.05
    assert s.totals.surface_net_m2 == 13.72
    # Poids inchangé : 24.95 + 33.87 + 10.33
    assert s.totals.weight_net_kg == 69.15
    # Surface et poids concordent (une seule matière) : 13.72 × 5.04 = 69.15
    assert round(s.totals.surface_net_m2 * 5.04, 2) == s.totals.weight_net_kg


def test_displayed_surface_matches_dev_rows_and_materials() -> None:
    s = summarize_pieces([
        entry("a", 180, 2, 3.0, "Zinc Quartz 0.7"),   # borne 187
        entry("b", 185, 1, 4.0, "Zinc Quartz 0.7"),   # même borne 187, autre dév
        entry("c", 180, 1, 2.0, "Alu RAL 7016 0.7"),  # même dév, autre matière
    ])
    assert s.totals.surface_net_m2 == round(sum(r.surface_m2 for r in s.dev_rows), 2)
    assert s.totals.surface_net_m2 == round(sum(m.surface_m2 for m in s.materials), 2)
    assert s.totals.surface_net_m2 == round(s.zinc.surface_m2 + s.alu.surface_m2, 2)
    assert s.totals.surface_net_m2 == 2.18           # 1.08 + 0.74 + 0.36
    assert s.totals.surface_bound_m2 == 2.24         # 1.12 + 0.75 + 0.37


def test_displayed_surface_equal_when_dev_is_a_bound() -> None:
    s = summarize_pieces([entry("a", 250, 3, 2.0, "Zinc Naturel 0.7")])
    assert s.totals.surface_net_m2 == s.totals.surface_bound_m2 == 1.5


def test_displayed_surface_empty_order() -> None:
    s = summarize_pieces([])
    assert s.totals.surface_net_m2 == 0.0
    assert s.totals.weight_net_kg == 0.0


def test_api_pieces_summary_returns_real_dev_surface() -> None:
    reset_security_state_for_tests()
    res = client.post(
        "/api/v1/optimizer/pieces-summary",
        json={"entries": [{"id": "a", "dev": 180, "quantity": 2, "unit_length_m": 3, "material": "Zinc Quartz 0.7"}]},
    )
    assert res.status_code == 200
    totals = res.json()["totals"]
    assert totals["surface_net_m2"] == 1.08
    assert totals["weight_net_kg"] == 5.44
    assert totals["surface_bound_m2"] == 1.12   # toujours rendu (compatibilité)


# --- Poids par borne au développé réel (décision du 2026-12-02) -------------------------
# Le tableau « Récapitulatif par borne » affiche bound_rows[].weight_net_kg : somme des poids
# au développé réel des pièces de la ligne (mêmes lignes et mêmes arrondis que dev_rows et
# totals.weight_net_kg). bound_rows[].weight_kg (à la borne) reste rendu (compatibilité).


def test_bound_row_weight_uses_real_dev() -> None:
    s = summarize_pieces([entry("a", 180, 2, 3.0, "Zinc Quartz 0.7")])
    row = next(r for r in s.bound_rows if r.bound == 187)
    assert row.weight_kg == 5.65             # avant : 0.187 × 6 × 5.04 = 5.655 (à la borne)
    assert row.weight_net_kg == 5.44         # après : 0.180 × 6 × 5.04 = 5.443 (dév réel)
    assert row.weight_net_kg == s.totals.weight_net_kg


def test_bound_row_weight_several_devs_and_materials() -> None:
    s = summarize_pieces([
        entry("a", 180, 2, 3.0, "Zinc Quartz 0.7"),   # borne 187 : 0.180 × 6 × 5.04 = 5.44
        entry("b", 185, 1, 4.0, "Zinc Quartz 0.7"),   # borne 187 : 0.185 × 4 × 5.04 = 3.73
        entry("c", 180, 1, 2.0, "Alu RAL 7016 0.7"),  # borne 187 : 0.180 × 2 × 1.89 = 0.68
    ])
    zinc = next(r for r in s.bound_rows if r.bound == 187 and r.material == "Zinc Quartz 0.7")
    alu = next(r for r in s.bound_rows if r.bound == 187 and r.material == "Alu RAL 7016 0.7")
    assert zinc.weight_net_kg == 9.17        # 5.44 + 3.73 (à la borne : 9.42)
    assert zinc.weight_kg == 9.42
    assert alu.weight_net_kg == 0.68         # (à la borne : 0.71)
    assert alu.weight_kg == 0.71
    assert s.totals.weight_net_kg == 9.85


def weight_sum(weights: Iterable[float | None]) -> float:
    """Somme arrondie de poids tous connus (None = matière sans métal : échec du test)."""
    total = 0.0
    for weight in weights:
        assert weight is not None
        total += weight
    return round(total, 2)


def test_bound_rows_weight_sum_equals_total() -> None:
    s = summarize_pieces([
        entry("a", 165, 10, 3.0, "Zinc Quartz 0.7"),  # borne 175 : 24.95 (borne : 26.46)
        entry("b", 280, 4, 6.0, "Zinc Quartz 0.7"),   # borne 285 : 33.87 (borne : 34.47)
        entry("c", 410, 2, 2.5, "Zinc Quartz 0.7"),   # borne 450 : 10.33 (borne : 11.34)
    ])
    filled = [r for r in s.bound_rows if not r.is_empty]
    assert [r.weight_net_kg for r in filled] == [24.95, 33.87, 10.33]
    assert weight_sum(r.weight_net_kg for r in filled) == s.totals.weight_net_kg == 69.15
    # Avant : les lignes à la borne ne s'additionnaient pas au total
    assert weight_sum(r.weight_kg for r in filled) == 72.27


def test_bound_rows_weight_sum_equals_total_mixed() -> None:
    s = summarize_pieces([
        entry("a", 101, 3, 1.37, "Zinc Quartz 0.7"),
        entry("b", 119, 7, 2.15, "Zinc Quartz 0.7"),
        entry("c", 119, 2, 0.83, "Alu RAL 7016 0.7"),
        entry("d", 333, 5, 4.4, "Zinc Naturel 0.8"),
        entry("e", 349, 1, 6.0, "Zinc Naturel 0.8"),
        entry("f", 1250, 1, 2.0, "Alu RAL 9005 0.7"),
    ])
    filled = [r for r in s.bound_rows if not r.is_empty]
    assert weight_sum(r.weight_net_kg for r in filled) == s.totals.weight_net_kg
    assert weight_sum(m.weight_kg for m in s.materials) == s.totals.weight_net_kg
    for m in s.materials:
        rows = [r for r in filled if r.material == m.material]
        assert weight_sum(r.weight_net_kg for r in rows) == m.weight_kg
    assert all(r.weight_net_kg == 0.0 for r in s.bound_rows if r.is_empty)


def test_bound_row_weight_equal_when_dev_is_a_bound() -> None:
    s = summarize_pieces([entry("a", 250, 3, 2.0, "Zinc Naturel 0.7")])
    row = next(r for r in s.bound_rows if r.bound == 250)
    assert row.weight_net_kg == row.weight_kg


def test_api_pieces_summary_returns_bound_row_net_weight() -> None:
    reset_security_state_for_tests()
    res = client.post(
        "/api/v1/optimizer/pieces-summary",
        json={"entries": [{"id": "a", "dev": 180, "quantity": 2, "unit_length_m": 3, "material": "Zinc Quartz 0.7"}]},
    )
    assert res.status_code == 200
    row = next(r for r in res.json()["bound_rows"] if r["bound"] == 187)
    assert row["weight_net_kg"] == 5.44
    assert row["weight_kg"] == 5.65          # toujours rendu (compatibilité)


def test_dev_above_all_bounds_goes_to_max_bound() -> None:
    s = summarize_pieces([entry("a", 1250, 1, 2.0, "Zinc Naturel 0.7")])
    assert next(r for r in s.dev_rows).bound == 1100


def test_encode_pieces() -> None:
    out = encode_pieces([
        PieceEncodeItem(dev=179.6, quantity=4, unit_length_m=2.5, material="zinc quartz", label="Bavette"),
    ])
    assert len(out) == 1
    e = out[0]
    assert e.dev == 180
    assert e.matched_bound == 187
    assert e.total_length_m == 10.0
    assert e.material == "Zinc Quartz 0.7"
    assert e.surface_net_m2 == 1.8
    assert e.raw_input == "Bavette"


def test_api_pieces_routes() -> None:
    reset_security_state_for_tests()
    enc = client.post(
        "/api/v1/optimizer/pieces-encode",
        json={"items": [{"dev": 250, "quantity": 2, "unit_length_m": 3, "material": "Zinc Quartz 0.7"}]},
    )
    assert enc.status_code == 200
    assert enc.json()["entries"][0]["matched_bound"] == 250

    bad = client.post(
        "/api/v1/optimizer/pieces-encode",
        json={"items": [{"dev": 0, "quantity": 1, "unit_length_m": 3}]},
    )
    assert bad.status_code == 422

    summ = client.post(
        "/api/v1/optimizer/pieces-summary",
        json={"entries": [{"id": "a", "dev": 250, "quantity": 2, "unit_length_m": 3, "material": "Zinc Quartz 0.7"}]},
    )
    assert summ.status_code == 200
    data = summ.json()
    assert data["totals"]["length_m"] == 6.0
    assert len(data["bound_rows"]) == len(DEV_PIECE_BOUNDS)


# --- Saisie en 3 cases (quick-encode avec dev_expr / quantity / length_expr) -------------

def test_three_fields_length_formula_applies_per_piece() -> None:
    from app.services.encoder_engine import encode_three_fields

    item = encode_three_fields("175", 4, "2+1", "Zinc Quartz 0.7", "m")
    assert item.quantity == 4
    assert item.unit_length_m == 3.0
    assert item.total_length_m == 12.0     # et non 9 m comme avec '175/4*2+1'
    assert item.matched_bound == 175


def test_three_fields_auto_breakdown_and_units() -> None:
    from app.services.encoder_engine import encode_three_fields

    auto = encode_three_fields("15+120+40", 0, "11.5", "Zinc Naturel 0.7", "m")
    assert auto.dev == 175
    assert auto.is_auto_breakdown is True
    assert auto.unit_length_m == 11.5

    mm = encode_three_fields("250", 2, "3500", "Zinc Naturel 0.7", "mm")
    assert mm.unit_length_m == 3.5 and mm.total_length_m == 7.0

    with pytest.raises(ValueError, match="Développement"):
        encode_three_fields("0", 1, "2", "Zinc Naturel 0.7", "m")
    with pytest.raises(ValueError, match="Longueur"):
        encode_three_fields("175", 1, "abc", "Zinc Naturel 0.7", "m")


def test_api_quick_encode_three_fields() -> None:
    reset_security_state_for_tests()
    resp = client.post(
        "/api/v1/optimizer/quick-encode",
        json={"dev_expr": "175", "quantity": 4, "length_expr": "2+1", "material": "Zinc Quartz 0.7"},
    )
    assert resp.status_code == 200
    assert resp.json()["total_length_m"] == 12.0
    # L'ancien format reste accepté
    old = client.post("/api/v1/optimizer/quick-encode", json={"raw_input": "175/2*3"})
    assert old.status_code == 200 and old.json()["total_length_m"] == 6.0


def test_frontend_affiche_la_surface_au_developpe_reel() -> None:
    """Garde-fou : le frontend n'affiche plus la surface aux bornes (décision du 2026-11-17).

    Seul le type de la réponse (api/types.ts) peut encore nommer surface_bound_m2.
    """
    from pathlib import Path

    src = Path(__file__).resolve().parents[2] / "frontend" / "src"
    if not src.is_dir():
        pytest.skip("frontend/src absent")
    fautifs = [
        str(f.relative_to(src))
        for f in src.rglob("*.ts*")
        if f.name != "types.ts" and "surface_bound" in f.read_text(encoding="utf-8")
    ]
    assert fautifs == []
