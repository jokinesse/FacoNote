"""
Feuille seule dans la découpe (calculate) : garde-fou de non-régression avant le moteur.
Drapeau absent = drapeau à false : réponse identique (pièces seules sans le bouton).
"""

import json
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
