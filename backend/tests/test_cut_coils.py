"""
Bobines et chutes de la découpe vers D365 (chantier « bobines saisies + découpe ») :
- calculate rend cut_coils (feuilles neuves + chutes de l'atelier) et cut_chute_pieces ;
- d365-order additionne cut_coils aux bobines saisies ; les pièces prises en chute restent dans les DEV
  (décision d'Antoine du 2026-12-02, deuxième réponse) et partent aussi sur la ligne CHUTE ;
- coil-summary compte l'envoi avec cut_entries ;
- sans les champs nouveaux, réponses identiques à l'ancien backend (requêtes de l'ancien frontend figées).
"""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.admin_security import reset_security_state_for_tests
from app.core.constants import OFFICIAL_MATERIALS
from app.main import app
from app.models.coils import CoilSummaryEntry
from app.models.optimizer import OptimizationRequest
from app.models.pieces import ShapedPieceModel
from app.models.pieces_summary import PieceSummaryEntry
from app.services.d365_order import build_d365_order
from app.services.nesting_engine import run_nesting_optimization

client = TestClient(app)
ORDER = "CC26000236736"
ZINC = "Zinc ATZ 0.8"


def piece(id_: str, dev: int, qty: int, length: float, material: str = ZINC) -> PieceSummaryEntry:
    return PieceSummaryEntry(id=id_, dev=dev, quantity=qty, unit_length_m=length, material=material)


def coil(id_: str, width: int, qty: int, length: float, material: str = ZINC) -> CoilSummaryEntry:
    return CoilSummaryEntry(id=id_, width=width, quantity=qty, unit_length_m=length, material=material)


def shaped(id_: str, dev: int, length: float, qty: int, material: str = ZINC, rack: bool = False) -> ShapedPieceModel:
    return ShapedPieceModel(
        id=id_, label=f"Pièce {id_}", dev=dev, length=length, quantity=qty, material=material,
        source_type="RACK_SCRAP" if rack else "BOBINE",
    )


def order(
    pieces: list[PieceSummaryEntry],
    coils: list[CoilSummaryEntry],
    cut_coils: list[CoilSummaryEntry] | None = None,
    cut_chute_pieces: list[PieceSummaryEntry] | None = None,
) -> dict[str, Any]:
    return build_d365_order(ORDER, pieces, coils, cut_coils, cut_chute_pieces).model_dump(exclude_none=True)


def group(data: dict[str, Any], material: str) -> dict[str, Any]:
    return next(g for g in data["groups"] if g["material"] == material)


def post(route: str, body: dict[str, Any]) -> Any:
    reset_security_state_for_tests()
    return client.post(f"/api/v1/optimizer/{route}", json=body)


# --- 1. Sans les champs nouveaux : identique ---------------------------------------------------

FROZEN = json.loads((Path(__file__).parent / "fixtures" / "ancien_frontend.json").read_text(encoding="utf-8"))
UNKNOWN_COIL = "Patina Grau 0.7"  # texte libre sans alias
NEW_CALC_FIELDS = {"cut_coils", "cut_chute_pieces", "lost_kept_scrap_ids", "manual_total_pieces"}
NEW_ROW_FIELDS = {"d365_articles", "d365_article_error"}  # choix du code AR
NEW_SLIT_FIELDS = {
    "cut_positions", "scrap_kind", "scrap_reused_by_op_index",  # plan imprimé au verso
    "reused_scrap_id", "kept_scrap_id",  # chute gardée au lieu d'être réemployée
}


@pytest.mark.parametrize("route", ["calculate", "coil-summary", "d365-order"])
def test_old_frontend_requests_unchanged(route: str) -> None:
    """Requêtes de l'ancien frontend (bbda722) : mêmes réponses champ pour champ, hors champs ajoutés."""
    for case in FROZEN[route]:
        resp = post(route, case["request"])
        if route == "coil-summary" and UNKNOWN_COIL in json.dumps(case["request"], ensure_ascii=False):
            assert resp.status_code == 422  # même changement voulu que pour d365-order, ci-dessous
            assert UNKNOWN_COIL in resp.json()["detail"]
            continue
        assert resp.status_code == 200, resp.text
        data = resp.json()
        if route == "d365-order" and UNKNOWN_COIL in json.dumps(case["request"], ensure_ascii=False):
            # Changement voulu : ce texte partait en silence en Zinc Naturel, l'envoi est maintenant refusé
            assert [(e["code"], e["material"]) for e in data["errors"]] == [("UNKNOWN_MATERIAL", UNKNOWN_COIL)]
            assert data["groups"] == case["response"]["groups"]
            continue
        if route == "calculate":
            data.pop("order_id")
            data.pop("timestamp")
            assert NEW_CALC_FIELDS <= set(data)
            for key in NEW_CALC_FIELDS:
                data.pop(key)
            for slit in data["slits"]:
                assert NEW_SLIT_FIELDS <= set(slit)
                for key in NEW_SLIT_FIELDS:
                    slit.pop(key)
                assert slit.pop("dedicated_sheet") is False  # feuille seule : faux sans pièce marquée
        if route == "coil-summary":
            for row in data["rows"]:
                assert NEW_ROW_FIELDS <= set(row)
                for key in NEW_ROW_FIELDS:
                    row.pop(key)
        assert data == case["response"]
        assert list(data) == list(case["response"])


def test_empty_cut_fields_identical() -> None:
    pieces = [piece("a", 333, 4, 2.5), piece("b", 120, 2, 3.0, "Alu RAL 9005 0.7")]
    coils = [coil("c", 1000, 2, 6.0), coil("d", 0, 1, 2.0)]
    for p, c in ((pieces, []), (pieces, coils), ([], coils)):
        assert order(p, c, [], []) == order(p, c)
        body = {"order_number": ORDER, "pieces": [x.model_dump() for x in p], "coils": [x.model_dump() for x in c]}
        assert post("d365-order", {**body, "cut_coils": [], "cut_chute_pieces": []}).json() == post(
            "d365-order", body
        ).json()


def test_pieces_only_still_v1() -> None:
    data = post("d365-order", {"order_number": ORDER, "pieces": [piece("a", 333, 4, 2.5).model_dump()]}).json()
    assert data["version"] == 1
    assert set(data["groups"][0]) == {"material", "matiere", "epaisseur", "lengths"}


# --- 2. Fusion bobines saisies + découpe --------------------------------------------------------


def test_same_material_same_width_merged() -> None:
    data = order([], [coil("s", 1000, 1, 12.0)], [coil("cut-s-1", 1000, 3, 6.0)])
    g = group(data, ZINC)
    assert [(c["article"], c["quantity_m"]) for c in g["coils"]] == [("AR00002953", 30.0)]


def test_same_material_other_width_two_lines_sorted() -> None:
    data = order([], [coil("s", 1000, 1, 12.0)], [coil("cut-s-1", 670, 1, 6.0)])
    assert [c["width_mm"] for c in group(data, ZINC)["coils"]] == [670, 1000]


def test_two_materials_two_groups() -> None:
    data = order([], [coil("s", 1000, 1, 2.0)], [coil("cut-s-1", 1000, 1, 6.0, "Zinc Naturel 0.7")])
    assert [g["material"] for g in data["groups"]] == ["Zinc ATZ 0.8", "Zinc Naturel 0.7"]


def test_cut_coils_alone_same_as_old_cut_send() -> None:
    """Opérateur a vidé ses bobines : cut_coils seuls = ancien envoi des bobines de la découpe dans coils."""
    pieces = [piece("a", 333, 4, 2.5)]
    cut = [coil("cut-s-1", 1000, 2, 5.0), coil("cut-s-2", 670, 1, 6.0)]
    assert order(pieces, [], cut) == order(pieces, cut)


def test_entered_chute_kept_with_cut_coils() -> None:
    data = order([], [coil("s", 0, 1, 2.0)], [coil("cut-s-1", 1000, 1, 6.0)])
    g = group(data, ZINC)
    assert g["chute_m"] == 2.0
    assert g["coils"][0]["quantity_m"] == 6.0


def test_kilos_on_merged_length() -> None:
    merged = order([], [coil("s", 650, 1, 2.0, "Alu RAL 7039 0.7")], [coil("cut-s-1", 650, 1, 3.0, "Alu RAL 7039 0.7")])
    alone = order([], [coil("s", 650, 1, 5.0, "Alu RAL 7039 0.7")])
    assert group(merged, "Alu RAL 7039 0.7")["coils"] == group(alone, "Alu RAL 7039 0.7")["coils"]
    assert group(merged, "Alu RAL 7039 0.7")["coils"][0]["quantity_kg"] is not None


def test_coil_summary_counts_with_cut_entries() -> None:
    entries = [coil("s", 1000, 1, 12.0).model_dump(), coil("t", 0, 1, 2.0).model_dump()]
    cut = [coil("cut-s-1", 1000, 1, 6.0).model_dump(), coil("cut-s-2", 670, 1, 6.0).model_dump(),
           coil("cut-c-1", 0, 2, 3.0, "Zinc Naturel 0.7").model_dump()]
    alone = post("coil-summary", {"entries": entries}).json()
    assert post("coil-summary", {"entries": entries, "cut_entries": []}).json() == alone
    both = post("coil-summary", {"entries": entries, "cut_entries": cut}).json()
    assert (alone["d365_coils_to_send"], alone["d365_chutes_to_send"]) == (1, 1)
    assert (both["d365_coils_to_send"], both["d365_chutes_to_send"]) == (2, 2)


def test_extra_field_and_caps_refused() -> None:
    assert post("d365-order", {"order_number": ORDER, "cut_coilz": []}).status_code == 422
    too_many = [coil(f"cut-s-{i}", 1000, 1, 1.0).model_dump() for i in range(2001)]
    assert post("d365-order", {"order_number": ORDER, "cut_coils": too_many}).status_code == 422
    assert post("coil-summary", {"entries": [], "cut_entries": too_many}).status_code == 422


# --- 3. Chutes de la découpe ---------------------------------------------------------------------


def test_rack_scrap_piece_becomes_chute_and_stays_in_dev() -> None:
    """Pièce passée en chute 2 × 3 m : CHUTE 6,00 m, et toute la saisie part en DEV (5 × 3 m)."""
    resp = run_nesting_optimization(OptimizationRequest(
        material=ZINC, pieces=[shaped("p", 333, 3.0, 3), shaped("p-chute", 333, 3.0, 2, rack=True)],
    ))
    chutes = [c for c in resp.cut_coils if c.width == 0]
    assert [(c.material, c.quantity, c.unit_length_m) for c in chutes] == [(ZINC, 2, 3.0)]
    assert [(p.dev, p.quantity, p.unit_length_m) for p in resp.cut_chute_pieces] == [(333, 2, 3.0)]

    entered = [piece("e1", 333, 5, 3.0)]
    data = order(entered, [], resp.cut_coils, resp.cut_chute_pieces)
    g = group(data, ZINC)
    assert g["chute_m"] == 6.0
    expected_dev = order(entered, [])["groups"][0]["lengths"]
    assert g["lengths"] == expected_dev
    assert g["has_pieces"] is True
    assert data["errors"] == []


def test_all_pieces_in_chute() -> None:
    resp = run_nesting_optimization(OptimizationRequest(
        material=ZINC, pieces=[shaped("p", 200, 2.0, 2, rack=True)],
    ))
    assert resp.sheets_recap == []
    assert [c.width for c in resp.cut_coils] == [0]
    entered = [piece("e1", 200, 2, 2.0)]
    data = order(entered, [], resp.cut_coils, resp.cut_chute_pieces)
    assert data["version"] == 2
    g = group(data, ZINC)
    # Toutes les pièces en chute : elles restent dans les DEV (signalement d'Antoine : « pas les pièces »)
    assert g["has_pieces"] is True
    assert g["lengths"] == order(entered, [])["groups"][0]["lengths"]
    assert g["coils"] == []
    assert g["chute_m"] == 4.0


def test_entered_chute_plus_cut_chute_summed() -> None:
    resp = run_nesting_optimization(OptimizationRequest(material=ZINC, pieces=[shaped("p", 200, 3.0, 2, rack=True)]))
    data = order([piece("e1", 200, 2, 3.0)], [coil("s", 0, 1, 2.0)], resp.cut_coils, resp.cut_chute_pieces)
    assert group(data, ZINC)["chute_m"] == 8.0


def test_chute_in_material_without_ar_warns() -> None:
    mat = "Alu 1.5 Brut"
    resp = run_nesting_optimization(OptimizationRequest(material=mat, pieces=[shaped("p", 200, 2.0, 1, mat, rack=True)]))
    data = order([piece("e1", 200, 1, 2.0, mat)], [], resp.cut_coils, resp.cut_chute_pieces)
    # Chute non envoyée (pas de code AR, avertissement) ; la pièce part en DEV
    assert [g["lengths"]["200"] for g in data["groups"] if g["material"] == mat] == [2.0]
    assert any(w["material"] == mat for w in data["warnings"])


def test_partial_entry_and_other_length_dev_unchanged() -> None:
    """Chute prise sur des saisies de longueurs différentes, même dév : DEV identiques à la saisie."""
    entered = [piece("e1", 150, 2, 2.0), piece("e2", 150, 1, 5.0), piece("e3", 400, 1, 2.0)]
    chute = [piece("cut-p-1", 150, 1, 2.0), piece("cut-p-2", 150, 1, 1.5)]
    data = order(entered, [], [coil("cut-c-1", 0, 1, 2.0), coil("cut-c-2", 0, 1, 1.5)], chute)
    # 150 : 9 m saisis, rien retiré ; 400 : inchangé
    assert data["errors"] == []
    assert group(data, ZINC)["lengths"] == order(entered, [])["groups"][0]["lengths"]
    assert group(data, ZINC)["chute_m"] == 3.5


def test_chute_pieces_not_in_entries_refused() -> None:
    data = order([piece("e1", 150, 1, 2.0)], [], [coil("cut-c-1", 0, 1, 2.0)], [piece("cut-p-1", 333, 1, 2.0)])
    assert [e["code"] for e in data["errors"]] == ["CUT_PIECES_MISMATCH"]
    assert "Zinc ATZ 0.8 dév 333" in data["errors"][0]["message"]
    assert data["errors"][0]["material"] == ZINC


def test_chute_tolerance_half_mm_per_piece() -> None:
    """Longueurs à 0,4 mm près par pièce : retrouvées ; à 1 mm près par pièce sur 3 pièces : refusées."""
    entered = [piece("e1", 150, 3, 2.0)]
    ok = order(entered, [], [coil("cut-c-1", 0, 3, 1.9996)], [piece("cut-p-1", 150, 3, 1.9996)])
    assert ok["errors"] == []
    assert group(ok, ZINC)["lengths"] == order(entered, [])["groups"][0]["lengths"]
    ko = order(entered, [], [coil("cut-c-1", 0, 3, 2.001)], [piece("cut-p-1", 150, 3, 2.001)])
    assert [e["code"] for e in ko["errors"]] == ["CUT_PIECES_MISMATCH"]


def test_put_back_on_coil_no_chute() -> None:
    resp = run_nesting_optimization(OptimizationRequest(material=ZINC, pieces=[shaped("p", 333, 3.0, 5)]))
    assert all(c.width > 0 for c in resp.cut_coils)
    assert resp.cut_chute_pieces == []


# --- 4. Propositions de chutes : seules les acceptées --------------------------------------------


def _isolated() -> list[ShapedPieceModel]:
    return [shaped("p-iso", 120, 2.0, 1, "Zinc Naturel 0.7"), shaped("p-iso2", 150, 2.5, 1, "Zinc Naturel 0.7")]


def test_no_accepted_proposal_none_applied() -> None:
    base = run_nesting_optimization(OptimizationRequest(material="Zinc Naturel 0.7", pieces=_isolated()))
    assert len(base.workshop_scrap_proposals) >= 2
    resp = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7", pieces=_isolated(), use_workshop_scraps=True, accepted_proposal_ids=[],
    ))
    assert resp.applied_workshop_scraps == []
    assert resp.cut_chute_pieces == []
    assert all(c.width > 0 for c in resp.cut_coils)
    # Plan de coupe et rendement : ceux du calcul de base
    assert resp.material_efficiency_rate == base.material_efficiency_rate
    assert [s.model_dump() for s in resp.slits] == [s.model_dump() for s in base.slits]
    assert resp.sheets_recap == base.sheets_recap


def test_only_accepted_proposal_applied_and_sent_as_chute() -> None:
    base = run_nesting_optimization(OptimizationRequest(material="Zinc Naturel 0.7", pieces=_isolated()))
    first = next(p for p in base.workshop_scrap_proposals if p.piece_id == "p-iso")
    resp = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7", pieces=_isolated(), use_workshop_scraps=True, accepted_proposal_ids=[first.id],
    ))
    assert [s.piece_id for s in resp.applied_workshop_scraps] == ["p-iso"]
    assert [(c.width, c.quantity, c.unit_length_m) for c in resp.cut_coils if c.width == 0] == [(0, 1, 2.0)]
    assert [(p.dev, p.unit_length_m) for p in resp.cut_chute_pieces] == [(120, 2.0)]
    data = order(
        [piece("e1", 120, 1, 2.0, "Zinc Naturel 0.7"), piece("e2", 150, 1, 2.5, "Zinc Naturel 0.7")],
        [], resp.cut_coils, resp.cut_chute_pieces,
    )
    assert data["errors"] == []
    assert group(data, "Zinc Naturel 0.7")["chute_m"] == 2.0


# --- 5. Ids des bobines de la découpe ------------------------------------------------------------


def test_cut_coil_ids_short_unique_and_accepted() -> None:
    longest = max(OFFICIAL_MATERIALS, key=len)
    pieces = [shaped(f"p{i}", 100 + 30 * i, 0.5 + 0.25 * i, 1, longest) for i in range(30)]
    pieces += [shaped(f"r{i}", 120, 1.0 + i, 1, longest, rack=True) for i in range(5)]
    resp = post("calculate", {"material": longest, "pieces": [p.model_dump() for p in pieces]}).json()
    ids = [c["id"] for c in resp["cut_coils"]] + [p["id"] for p in resp["cut_chute_pieces"]]
    assert len(ids) == len(set(ids))
    assert all(len(i) <= 64 and longest not in i for i in ids)
    formats = sum(len(m["formats"]) for m in resp["sheets_recap"])
    assert len([c for c in resp["cut_coils"] if c["width"] > 0]) == formats
    sent = post("d365-order", {
        "order_number": ORDER,
        "pieces": [piece(p.id, p.dev, p.quantity, p.length, longest).model_dump() for p in pieces],
        "cut_coils": resp["cut_coils"],
        "cut_chute_pieces": resp["cut_chute_pieces"],
    })
    assert sent.status_code == 200
    assert not any(e["code"] == "CUT_PIECES_MISMATCH" for e in sent.json()["errors"])


def test_cut_coils_match_sheets_recap() -> None:
    resp = run_nesting_optimization(OptimizationRequest(
        material=ZINC, pieces=[shaped("a", 333, 2.5, 4), shaped("b", 1000, 6.0, 1, "Alu RAL 9005 0.7")],
    ))
    expected = [
        (m.material, f.mother_width, f.count, f.mother_length) for m in resp.sheets_recap for f in m.formats
    ]
    assert [(c.material, c.width, c.quantity, c.unit_length_m) for c in resp.cut_coils] == expected
