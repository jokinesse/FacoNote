"""
Tests de la route POST /api/v1/optimizer/material-choice : le backend seul fabrique et vérifie
la clé de groupe d'une matière (type de façonnage, libellé D365, épaisseur).
"""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.admin_security import reset_security_state_for_tests
from app.main import app

client = TestClient(app)
URL = "/api/v1/optimizer/material-choice"


def post(body: dict[str, Any]) -> Any:
    reset_security_state_for_tests()
    return client.post(URL, json=body)


def test_choice_form_attached() -> None:
    resp = post({"faconnage": "JD", "matiere": "ZN", "epaisseur": "0,7"})
    assert resp.status_code == 200
    assert resp.json() == {
        "material": "JD · ZN · 0.7 mm", "faconnage": "JD", "matiere": "ZN",
        "epaisseur": "0.7 mm", "official": "Zinc Naturel 0.7", "cut_available": True,
        "metal": "Zinc Naturel 0.7", "has_coil_article": True, "weight_known": True,
    }


def test_choice_form_canonical() -> None:
    resp = post({"faconnage": "FSM", "matiere": "ZN", "epaisseur": "0.7 mm"})
    assert resp.status_code == 200
    assert resp.json() == {
        "material": "Zinc Naturel 0.7", "faconnage": "FSM", "matiere": "ZN",
        "epaisseur": "0.7 mm", "official": "Zinc Naturel 0.7", "cut_available": True,
        "metal": "Zinc Naturel 0.7", "has_coil_article": True, "weight_known": True,
    }


def test_choice_form_without_article() -> None:
    resp = post({"faconnage": "FTO", "matiere": "GALVA", "epaisseur": "1"})
    assert resp.status_code == 200
    assert resp.json() == {
        "material": "FTO · GALVA · 1.0 mm", "faconnage": "FTO", "matiere": "GALVA",
        "epaisseur": "1.0 mm", "official": None, "cut_available": True,
        "metal": "FTO · GALVA · 1.0 mm", "has_coil_article": False, "weight_known": True,
    }


def test_material_form_key() -> None:
    resp = post({"material": "JD · ZN · 0.7 mm"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["material"] == "JD · ZN · 0.7 mm" and "resolved_from" not in data


def test_material_form_official_name() -> None:
    resp = post({"material": "Zinc ATZ 0.8"})
    assert resp.status_code == 200
    assert resp.json() == {
        "material": "Zinc ATZ 0.8", "faconnage": "FSM", "matiere": "ATZ",
        "epaisseur": "0.8 mm", "official": "Zinc ATZ 0.8", "cut_available": True,
        "metal": "Zinc ATZ 0.8", "has_coil_article": True, "weight_known": True,
    }


@pytest.mark.parametrize(
    ("text", "official"), [("zinc noir 0.8", "Zinc ATZ 0.8"), ("alu", "Alu RAL 7016 0.7"), ("Alu Quartz", "Alu RAL 7039 0.7")]
)
def test_material_form_alias(text: str, official: str) -> None:
    resp = post({"material": text})
    assert resp.status_code == 200
    data = resp.json()
    assert data["material"] == official and data["official"] == official
    assert data["resolved_from"] == text


@pytest.mark.parametrize("text", ["tôle bleue", "Cuivre 0.60", "JD · ZORGLUB · 0.7 mm", "JD · ZN"])
def test_material_form_unknown(text: str) -> None:
    resp = post({"material": text})
    assert resp.status_code == 422
    assert resp.json()["detail"] == f"Matière inconnue : {text}. Choisissez le type, puis la matière."


@pytest.mark.parametrize(
    "body",
    [
        {"faconnage": "FSM", "matiere": "ALU 7016", "epaisseur": "0.7 mm"},  # hors liste du type
        {"faconnage": "FSM", "matiere": "ZN", "epaisseur": ""},  # épaisseur vide
        {"faconnage": "FSM", "matiere": "ZN", "epaisseur": "0 · 7"},  # séparateur interdit
        {"faconnage": "FSMSPEC", "matiere": "ZN+", "epaisseur": "abc"},
        {"faconnage": "ZZZ", "matiere": "ZN", "epaisseur": "0.7"},
    ],
)
def test_choice_form_refused(body: dict[str, Any]) -> None:
    resp = post(body)
    assert resp.status_code == 422
    assert isinstance(resp.json()["detail"], str)


@pytest.mark.parametrize(
    "body",
    [
        {"material": "Zinc ATZ 0.8", "faconnage": "FSM"},  # champs mêlés
        {"faconnage": "FSM", "matiere": "ZN"},  # choix incomplet
        {},
        {"material": "Zinc ATZ 0.8", "autre": 1},  # champ inconnu
    ],
)
def test_request_shape_refused(body: dict[str, Any]) -> None:
    assert post(body).status_code == 422
