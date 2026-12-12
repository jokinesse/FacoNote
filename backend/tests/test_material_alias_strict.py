"""Texte libre : jamais ramené à une matière, un RAL ou une épaisseur que le texte ne nomme pas."""

import pytest
from fastapi.testclient import TestClient

from app.core.constants import (
    D365_FACONNAGE_MATIERES,
    D365_MATIERE_METAL,
    FACONNAGES,
    OFFICIAL_MATERIALS,
)
from app.main import app
from app.models.coils import CoilSummaryEntry
from app.services.d365_order import build_d365_order
from app.services.material_ref import UnknownMaterialError, ref_from_choice, ref_from_text
from app.services.reference_service import build_reference

client = TestClient(app)
LABELS = sorted({label for labels in D365_FACONNAGE_MATIERES.values() for label in labels})


@pytest.mark.parametrize("suffix", ["", " 0.7", " 0.8 mm", " 1.0", " 1,5"])
@pytest.mark.parametrize("label", LABELS)
def test_d365_label_never_becomes_another_material(label: str, suffix: str) -> None:
    """Chaque libellé D365 tapé en texte libre : refusé, ou ramené à une matière qui porte ce libellé."""
    for text in (label + suffix, (label + suffix).lower()):
        try:
            ref, _ = ref_from_text(text)
        except UnknownMaterialError:
            continue
        own = {(matiere, ep) for (matiere, ep), metal in D365_MATIERE_METAL.items() if metal == ref.official}
        assert label in {matiere for matiere, _ in own}, f"{text} -> {ref.key}"


@pytest.mark.parametrize("text", [
    "PIGMENTO BLEU 0.8", "ALU 7022", "QZ+", "INOX BRUT 1.5", "ALU BRUT 2.0", "alu 7016 1.5",
    "Zinc Naturel 1.0", "zinc naturel 1 mm", "alu ral 7037", "tôle bleue", "Pigmento + Rouge",
    "alu rouge", "pigment brun", "alu vert", "alu bleu", "alu prefa", "inox 1.5 brut", "inox naturel",
    "laiton naturel", "zinc 7016",
])
def test_contradictory_text_is_refused(text: str) -> None:
    with pytest.raises(UnknownMaterialError):
        ref_from_text(text)
    response = client.post("/api/v1/optimizer/material-choice", json={"material": text})
    assert response.status_code == 422


@pytest.mark.parametrize(("text", "expected"), [
    ("zinc noir 0.8", "Zinc ATZ 0.8"), ("zinc noir", "Zinc ATZ 0.7"), ("alu", "Alu RAL 7016 0.7"),
    ("quartz 0,8", "Zinc Quartz 0.8"), ("ral 9010", "Alu RAL 9010 0.7"), ("alu 7016 0.7 mm", "Alu RAL 7016 0.7"),
    ("pigmento rouge", "Zinc Pigmento Rouge 0.8"), ("1.5 brut", "Alu 1.5 Brut"), ("zinc perforé", "Zinc Perforée 1.0"),
    ("naturel", "Zinc Naturel 0.7"), ("couvertine alu 7016", "Alu RAL 7016 0.7"), ("gris bleu", "Alu RAL 7016 0.7"), ("alu quartz", "Alu RAL 7039 0.7"), ("anthra 0.8", "Zinc ATZ 0.8"), ("alu blanc", "Alu RAL 9010 0.7"),
])
def test_known_aliases_still_work(text: str, expected: str) -> None:
    ref, resolved_from = ref_from_text(text)
    assert (ref.key, resolved_from) == (expected, text)


@pytest.mark.parametrize("name", OFFICIAL_MATERIALS)
def test_official_names_unchanged(name: str) -> None:
    assert ref_from_text(name.upper())[0].official == name


@pytest.mark.parametrize("text", ["tôle bleue", "ALU 7022", "Zinc Naturel 1.0"])
def test_unknown_coil_text_is_refused(text: str) -> None:
    coil = CoilSummaryEntry(id="c", width=1000, quantity=1, unit_length_m=5, material=text)
    result = build_d365_order("CC26000000001", [], [coil])
    assert [e.code for e in result.errors] == ["UNKNOWN_MATERIAL"]
    assert result.groups == []


def test_copper_coil_keeps_its_warning() -> None:
    coil = CoilSummaryEntry(id="c", width=1000, quantity=1, unit_length_m=5, material="Cuivre 0.60")
    result = build_d365_order("CC26000000001", [], [coil])
    assert "NO_COIL_ARTICLE" in [w.code for w in result.warnings]


@pytest.mark.parametrize("text", ["Cuivre 0.60mm", "cuivre", "plomb"])
def test_copper_and_lead_text_never_crashes(text: str) -> None:
    body = {"entries": [{"id": "c", "width": 1000, "quantity": 1, "unit_length_m": 5, "material": text}]}
    assert client.post("/api/v1/optimizer/coil-summary", json=body).status_code == 200


def test_quick_encode_refuses_unknown_text() -> None:
    body = {"shorthand": "300x2x1.5", "dev": 300, "quantity": 2, "length_m": 1.5, "material": "tôle bleue"}
    assert client.post("/api/v1/optimizer/quick-encode", json=body).status_code == 422


@pytest.mark.parametrize("code", FACONNAGES)
def test_reference_known_thicknesses(code: str) -> None:
    ref = next(f for f in build_reference().faconnages if f.code == code)
    for matiere, epaisseurs in ref.matiere_epaisseurs.items():
        assert matiere in ref.matieres
        assert all(ref_from_choice(code, matiere, ep).official is not None for ep in epaisseurs)


def test_reference_known_thicknesses_examples() -> None:
    known = {f.code: f.matiere_epaisseurs for f in build_reference().faconnages}
    assert known["FSMALU"]["ALU 7016"] == ["0.7 mm"]
    assert known["FTO"]["ALU BRUT 1.5"] == ["1.5 mm"]
    assert known["JD"]["ZN"] == ["0.7 mm", "0.8 mm"]
    assert "GALVA" not in known["FTO"]


@pytest.mark.parametrize("text", ["tôle bleue", "ALU 7022", "Zinc Naturel 1.0"])
def test_every_route_refuses_contradictory_text(text: str) -> None:
    """Aucune route ne ramène en silence un texte inconnu à une matière voisine."""
    coil = {"id": "c", "width": 1000, "quantity": 1, "unit_length_m": 5, "material": text}
    piece = {"id": "p", "dev": 300, "quantity": 1, "unit_length_m": 2, "material": text}
    base = "/api/v1/optimizer/"
    assert client.post(base + "coil-summary", json={"entries": [coil]}).status_code == 422
    pieces = {"items": [{"dev": 300, "quantity": 1, "unit_length_m": 2, "material": text}]}
    assert client.post(base + "pieces-encode", json=pieces).status_code == 422
    data = client.post(base + "pieces-summary", json={"entries": [piece]}).json()
    assert [(e["id"], e["material"]) for e in data["invalid_entries"]] == [("p", text)]
    assert data["materials"] == []
