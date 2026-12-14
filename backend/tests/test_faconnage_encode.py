"""
Saisie par type de façonnage (quick-encode, pieces-encode) : borne aux bornes du type,
poids par le métal, JD à développé exact. Non-régression : capture B0 (commit 2fb1cc5).
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.admin_security import reset_security_state_for_tests
from app.main import app

client = TestClient(app)
BASE = Path(__file__).parent / "fixtures" / "faconnage_base_2fb1cc5"
SERVICES = Path(__file__).parent.parent / "app" / "services"
JD_450 = "JD : développé 430, 530 ou 600 seulement (reçu 450). Autre développé : choisissez un autre type."


def post(path: str, body: dict[str, Any]) -> Any:
    reset_security_state_for_tests()
    return client.post(path, json=body)


def test_base_capture_present() -> None:
    assert len(list(BASE.glob("*__quick-encode.json"))) == 10


@pytest.mark.parametrize("path", sorted(BASE.glob("*__quick-encode.json")), ids=lambda p: p.stem)
def test_quick_encode_same_as_base(path: Path) -> None:
    """Les 10 matières FSM/FSMALU : réponse identique à la capture B0 (dév 1150 compris)."""
    capture = json.loads(path.read_text(encoding="utf-8"))
    for case in capture["cases"]:
        resp = post("/api/v1/optimizer/quick-encode", case["request"])
        assert resp.status_code == 200
        assert resp.json() == case["response"], case["request"]


def quick(material: str, dev: int, qty: int = 2, length: str = "3") -> Any:
    return post(
        "/api/v1/optimizer/quick-encode",
        {"dev_expr": str(dev), "quantity": qty, "length_expr": length, "material": material},
    )


def test_quick_encode_without_article() -> None:
    resp = quick("FTO · GALVA · 1.0 mm", 250)
    assert resp.status_code == 200
    data = resp.json()
    assert data["material"] == "FTO · GALVA · 1.0 mm"
    assert data["weight_net_kg"] == 11.77  # 0.25 × 6 × 7.85 (acier galvanisé 1 mm)
    assert quick("FTO · BARDAGE · 1.0 mm", 250).json()["weight_net_kg"] is None  # métal inconnu : pas de poids
    assert data["surface_net_m2"] == 1.5
    assert data["matched_bound"] == 250


def test_quick_encode_jd_attached_weight() -> None:
    jd = quick("JD · ZN · 0.7 mm", 530).json()
    zn = quick("Zinc Naturel 0.7", 530).json()
    assert jd["material"] == "JD · ZN · 0.7 mm"
    assert jd["matched_bound"] == 530
    assert jd["weight_net_kg"] == zn["weight_net_kg"] == 16.03


def test_quick_encode_jd_dev_not_allowed() -> None:
    resp = quick("JD · ZN · 0.7 mm", 450)
    assert resp.status_code == 422
    assert resp.json()["detail"] == JD_450
    composite = post("/api/v1/optimizer/quick-encode", {"raw_input": "450/2*3", "material": "JD · ZN · 0.7 mm"})
    assert composite.status_code == 422 and composite.json()["detail"] == JD_450


def test_quick_encode_type_bounds() -> None:
    """Changement voulu : Zinc Perforée (FSMSPEC) 1150 -> 1200 ; FTO 1300 -> 1500."""
    assert quick("Zinc Perforée 1.0", 1150).json()["matched_bound"] == 1200
    assert quick("Alu 1.5 Brut", 1300).json()["matched_bound"] == 1500
    assert quick("FTO · GALVA · 1.0 mm", 1201).json()["matched_bound"] == 1250


def test_quick_encode_unknown_key() -> None:
    resp = quick("JD · ZORGLUB · 0.7 mm", 430)
    assert resp.status_code == 422
    assert "Matière inconnue" in resp.json()["detail"]


def test_pieces_encode_by_type() -> None:
    items = [
        {"dev": 530, "quantity": 1, "unit_length_m": 2.0, "material": "JD · ZN · 0.7 mm"},
        {"dev": 1150, "quantity": 1, "unit_length_m": 2.0, "material": "Zinc Perforée 1.0"},
        {"dev": 1150, "quantity": 1, "unit_length_m": 2.0, "material": "Zinc Naturel 0.7"},
        {"dev": 250, "quantity": 2, "unit_length_m": 3.0, "material": "FTO · GALVA · 1.0 mm"},
    ]
    resp = post("/api/v1/optimizer/pieces-encode", {"items": items})
    assert resp.status_code == 200
    entries = resp.json()["entries"]
    assert [e["matched_bound"] for e in entries] == [530, 1200, 1100, 250]
    assert [e["material"] for e in entries] == [i["material"] for i in items]
    assert entries[0]["weight_net_kg"] == 5.34  # 0.53 × 2 × 5.04
    assert entries[3]["weight_net_kg"] == 11.77 and entries[3]["surface_net_m2"] == 1.5


def test_pieces_encode_jd_refused_lists_lines() -> None:
    """Changement de matière vers JD : refus de tout le lot, avec chaque ligne refusée."""
    items = [
        {"dev": 530, "quantity": 1, "unit_length_m": 2.0, "material": "JD · ZN · 0.7 mm", "label": "A"},
        {"dev": 450, "quantity": 1, "unit_length_m": 2.0, "material": "JD · ZN · 0.7 mm", "label": "B"},
        {"dev": 700, "quantity": 1, "unit_length_m": 2.0, "material": "JD · ZN · 0.7 mm"},
    ]
    resp = post("/api/v1/optimizer/pieces-encode", {"items": items})
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert "'B' : " + JD_450 in detail
    assert "'pièce' : JD : développé 430, 530 ou 600 seulement (reçu 700)." in detail
    assert "'A'" not in detail


@pytest.mark.parametrize("file", ["encoder_engine.py", "pieces_engine.py", "d365_order.py"])
def test_no_piece_call_with_default_bounds(file: str) -> None:
    """Pièces : bornes du type (matched_bound) ; find_matched_bound seulement pour la grille Bobine."""
    text = (SERVICES / file).read_text(encoding="utf-8")
    assert "DEV_PIECE_BOUNDS" not in text
    calls = re.findall(r"find_matched_bound\(((?:[^()]|\([^()]*\))*)\)", text)
    for args in calls:
        if args.startswith("dev_mm: float"):
            continue  # définition
        assert "DEV_BOBINE_BOUNDS" in args, args
