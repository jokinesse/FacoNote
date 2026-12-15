"""
Feuille seule dans la découpe (calculate) : garde-fou de non-régression avant le moteur.
Drapeau absent = drapeau à false : réponse identique (pièces seules sans le bouton).
"""

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.admin_security import reset_security_state_for_tests
from app.main import app

client = TestClient(app)
FROZEN_CALCULATE: list[dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "calculate_33ae929.json").read_text(encoding="utf-8")
)


def _calculate(payload: dict[str, Any]) -> dict[str, Any]:
    reset_security_state_for_tests()
    resp = client.post("/api/v1/optimizer/calculate", json=payload)
    assert resp.status_code == 200, resp.text
    data: dict[str, Any] = resp.json()
    data.pop("order_id")
    data.pop("timestamp")
    return data


@pytest.mark.parametrize("case", FROZEN_CALCULATE, ids=[c["name"] for c in FROZEN_CALCULATE])
def test_flag_absent_equals_flag_false(case: dict[str, Any]) -> None:
    payload = case["payload"]
    flagged = {**payload, "pieces": [{**p, "dedicated_sheet": False} for p in payload["pieces"]]}
    assert json.dumps(_calculate(flagged), ensure_ascii=False) == json.dumps(_calculate(payload), ensure_ascii=False)


# --- Tâche 4 : feuille fixée d'abord, reste au réemploi, sinon au rack ---

ZN = "Zinc Naturel 0.7"


def _p(pid: str, dev: int, length: float, qty: int = 1, *, ded: bool = False, material: str = ZN,
       source: str | None = None) -> dict[str, Any]:
    piece: dict[str, Any] = {"id": pid, "label": pid, "dev": dev, "length": length, "quantity": qty,
                             "material": material}
    if ded:
        piece["dedicated_sheet"] = True
    if source is not None:
        piece["source_type"] = source
    return piece


def _post(pieces: list[dict[str, Any]], **extra: Any) -> Any:
    reset_security_state_for_tests()
    return client.post("/api/v1/optimizer/calculate", json={"pieces": pieces, **extra})


def _calc(pieces: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    resp = _post(pieces, **extra)
    assert resp.status_code == 200, resp.text
    data: dict[str, Any] = resp.json()
    return data


def _dedicated(data: dict[str, Any]) -> list[tuple[int, dict[str, Any]]]:
    """(numéro d'OP, tôle) des feuilles seules."""
    return [(i, s) for i, s in enumerate(data["slits"], start=1) if s["dedicated_sheet"]]


def _ops_of(data: dict[str, Any], piece_id: str) -> list[tuple[int, dict[str, Any]]]:
    return [(i, s) for i, s in enumerate(data["slits"], start=1)
            if any(st["piece_id"] == piece_id for st in s["strips"])]


def test_corniche_alone_on_own_sheet() -> None:
    data = _calc([_p("cor", 450, 3.0, ded=True), _p("p120", 120, 3.0)])
    ded = _dedicated(data)
    assert len(ded) == 1
    op, sheet = ded[0]
    assert sheet["mother_width"] == 600
    assert sheet["source_type"] == "MOTHER_COIL"
    assert [(st["piece_id"], st["dev"], st["qty"]) for st in sheet["strips"]] == [("cor", 450, 1)]
    ((_, reused),) = _ops_of(data, "p120")
    assert reused["source_type"] == "REUSED_OFFCUT"
    assert reused["source_op_index"] == op
    assert reused["mother_width"] == 150
    assert reused["dedicated_sheet"] is False


def test_same_pieces_without_flag_mix() -> None:
    data = _calc([_p("cor", 450, 3.0), _p("p120", 120, 3.0)])
    assert _dedicated(data) == []
    assert any({st["dev"] for st in s["strips"]} == {450, 120} for s in data["slits"])


def test_rest_to_rack() -> None:
    data = _calc([_p("cor", 450, 3.0, ded=True)])
    ((_, sheet),) = _dedicated(data)
    assert sheet["scrap_width"] == 150
    assert sheet["scrap_kind"] == "RANGEE"
    assert sheet["scrap_rack_widths_mm"] == [150]
    assert len(data["reusable_scraps"]) == 1


def test_rest_reused_by_shorter_piece() -> None:
    data = _calc([_p("cor", 450, 4.0, ded=True), _p("p140", 140, 2.0)])
    ((op, _),) = _dedicated(data)
    ((_, reused),) = _ops_of(data, "p140")
    assert reused["source_type"] == "REUSED_OFFCUT"
    assert reused["source_op_index"] == op
    assert reused["offcut_cut_length"] == 2.0


def test_no_reuse_when_disabled() -> None:
    data = _calc([_p("cor", 450, 3.0, ded=True), _p("p120", 120, 3.0)], use_generated_scraps=False)
    ((_, sheet),) = _dedicated(data)
    assert sheet["scrap_kind"] == "RANGEE"
    ((_, own),) = _ops_of(data, "p120")
    assert own["source_type"] == "MOTHER_COIL"
    assert own["dedicated_sheet"] is False
    assert [st["piece_id"] for st in own["strips"]] == ["p120"]


def test_corniche_never_in_longer_offcut() -> None:
    data = _calc([_p("p300", 300, 5.0), _p("cor", 250, 3.0, ded=True)])
    ops = _ops_of(data, "cor")
    assert len(ops) == 1
    _, sheet = ops[0]
    assert sheet["source_type"] == "MOTHER_COIL"
    assert sheet["mother_width"] == 600
    assert sheet["dedicated_sheet"] is True
    assert [st["piece_id"] for st in sheet["strips"]] == ["cor"]


def test_quantity_n_gives_n_sheets() -> None:
    data = _calc([_p("cor", 450, 3.0, 3, ded=True)])
    ded = _dedicated(data)
    assert len(ded) == 3
    assert all(s["strips"][0]["qty"] == 1 and s["mother_width"] == 600 for _, s in ded)


def test_long_corniche_parts() -> None:
    data = _calc([_p("cor", 450, 8.0, ded=True)])
    ded = _dedicated(data)
    assert [(s["mother_width"], s["mother_length"]) for _, s in ded] == [(600, 4.0), (600, 4.0)]


def test_dev_equal_width_no_scrap() -> None:
    data = _calc([_p("cor", 600, 3.0, ded=True)])
    ((_, sheet),) = _dedicated(data)
    assert sheet["scrap_width"] == 0
    assert sheet["scrap_kind"] == "AUCUNE"


def test_no_rack_proposal_on_dedicated() -> None:
    data = _calc([_p("cor", 200, 3.0, ded=True)])
    assert len(_dedicated(data)) == 1
    assert [p for p in data["workshop_scrap_proposals"] if p["piece_id"] == "cor"] == []


def test_flag_ignored_outside_bobine() -> None:
    manual = _calc([_p("m", 450, 3.0, ded=True, source="MANUEL")])
    assert manual["slits"] == []
    assert manual["manual_total_pieces"] == 1
    rack = _calc([_p("r", 200, 3.0, ded=True, source="RACK_SCRAP")])
    assert len(rack["applied_workshop_scraps"]) == 1
    assert _dedicated(rack) == []


def test_sheet_counted_everywhere() -> None:
    data = _calc([_p("cor", 450, 3.0, ded=True)])
    ((mat,),) = [data["sheets_recap"]]
    ((fmt),) = mat["formats"]
    assert (fmt["mother_width"], fmt["mother_length"], fmt["count"]) == (600, 3.0, 1)
    assert [c["width"] for c in data["cut_coils"]] == [600]
    reset_security_state_for_tests()
    resp = client.post("/api/v1/optimizer/stock-recap", json={"cut_recap": data["sheets_recap"]})
    assert resp.status_code == 200, resp.text
    assert resp.json()["totals"]["total_sheets"] == 1


def test_cut_coils_equal_route_coils() -> None:
    data = _calc([_p("a", 450, 8.0, 2, ded=True), _p("b", 300, 3.0, ded=True)])
    reset_security_state_for_tests()
    resp = client.post("/api/v1/optimizer/dedicated-sheets", json={"pieces": [
        {"id": "a", "dev": 450, "quantity": 2, "unit_length_m": 8.0, "material": ZN},
        {"id": "b", "dev": 300, "quantity": 1, "unit_length_m": 3.0, "material": ZN},
    ]})
    assert resp.status_code == 200, resp.text

    def bag(coils: list[dict[str, Any]]) -> Counter[tuple[str, int, float, int]]:
        return Counter((c["material"], c["width"], c["unit_length_m"], c["quantity"]) for c in coils)

    assert bag(data["cut_coils"]) == bag(resp.json()["coils"])


def test_calculate_check_after_metal() -> None:
    data = _calc([_p("cor", 430, 3.0, ded=True, material="JD · ZN · 0.7 mm")])
    ((_, sheet),) = _dedicated(data)
    assert sheet["mother_width"] == 600


def test_calculate_unreadable_key_marked_422() -> None:
    resp = _post([_p("cor", 430, 3.0, ded=True, material="JD · ZORGLUB · 0.7 mm")])
    assert resp.status_code == 422, resp.text
    assert isinstance(resp.json()["detail"], str)


def test_kept_scrap_on_dedicated_rest() -> None:
    pieces = [_p("cor", 450, 3.0, ded=True), _p("p120", 120, 3.0)]
    ((_, reused),) = _ops_of(_calc(pieces), "p120")
    scrap_id = reused["reused_scrap_id"]
    assert scrap_id
    data = _calc(pieces, kept_scrap_ids=[scrap_id])
    ((_, sheet),) = _dedicated(data)
    assert sheet["kept_scrap_id"] == scrap_id
    assert sheet["scrap_kind"] == "RANGEE"
    ((_, own),) = _ops_of(data, "p120")
    assert own["source_type"] == "MOTHER_COIL"
    assert data["lost_kept_scrap_ids"] == []


def test_entry_order_kept() -> None:
    data = _calc([_p("first", 300, 3.0), _p("cor", 450, 3.0, ded=True)])
    ((op_first, _),) = _ops_of(data, "first")
    ((op_cor, _),) = _ops_of(data, "cor")
    assert op_cor > op_first


def test_calculate_refuses_too_wide() -> None:
    resp = _post([_p("cor", 1200, 3.0, ded=True)])
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"] == (
        "Feuille seule impossible : DEV 1200 mm plus large que la plus grande bobine de Zinc Naturel 0.7 (1000 mm)."
    )
    assert _post([_p("cor", 1200, 3.0)]).status_code == 200
