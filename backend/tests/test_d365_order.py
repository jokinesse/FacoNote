"""
Tests de la commande envoyée vers l'extension D365 (pièces + bobines par matière) :
table des codes AR, normalisation, route /api/v1/optimizer/d365-order et
non-régression du cas « pièces seules » (message version 1 inchangé),
groupes par type de façonnage (message version 3 : FSMSPEC, FTO, JD).
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.admin_security import reset_security_state_for_tests
from app.core.constants import (
    D365_COIL_ARTICLES,
    D365_FACONNAGE_BOUNDS,
    D365_FACONNAGE_MATIERES,
    D365_MATIERE_LABELS,
    D365_MAX_GROUPS,
    D365_SHEET_ARTICLES,
    OFFICIAL_MATERIALS,
    STANDARDIZED_MATERIALS,
    normalize_ar_code,
    resolve_material_spec,
)
from app.main import app
from app.models.coils import CoilSummaryEntry
from app.models.pieces_summary import PieceSummaryEntry
from app.services.coil_engine import encode_coil_entry, summarize_coils
from app.services.d365_order import build_d365_order
from app.services.pieces_engine import summarize_pieces
from app.services.reference_service import build_reference

client = TestClient(app)
ORDER = "CC26000236736"
V1_KEYS = {"material", "matiere", "epaisseur", "lengths"}
V2_KEYS = V1_KEYS | {"has_pieces", "coils", "all_articles", "chute_m"}
V3_KEYS = V2_KEYS | {"faconnage"}
FIXTURES = Path(__file__).parent / "fixtures"


def piece(id_: str, dev: int, qty: int, length: float, material: str) -> PieceSummaryEntry:
    return PieceSummaryEntry(id=id_, dev=dev, quantity=qty, unit_length_m=length, material=material)


def coil(id_: str, width: int, qty: int, length: float, material: str) -> CoilSummaryEntry:
    return CoilSummaryEntry(id=id_, width=width, quantity=qty, unit_length_m=length, material=material)


def dump(pieces: list[PieceSummaryEntry], coils: list[CoilSummaryEntry]) -> dict[str, Any]:
    """Réponse telle que la route la rend (clés absentes en version 1)."""
    result: dict[str, Any] = build_d365_order(ORDER, pieces, coils).model_dump(exclude_unset=True)
    return result


# --- Table des codes AR -----------------------------------------------------------------

def test_ar_table_codes_format_and_unique() -> None:
    codes = [code for widths in D365_COIL_ARTICLES.values() for code in widths.values()]
    assert all(re.fullmatch(r"AR\d{8}", c) for c in codes)
    assert len(codes) == len(set(codes))
    assert not set(codes) & set(D365_SHEET_ARTICLES.values())


def test_ar_table_materials_and_widths() -> None:
    assert set(D365_COIL_ARTICLES) <= set(OFFICIAL_MATERIALS)
    for name in ("Zinc Pigmento Rouge 0.8", "Alu 1.5 Brut", "Zinc Perforée 1.0"):
        assert name not in D365_COIL_ARTICLES
    with_1100 = [m for m, widths in D365_COIL_ARTICLES.items() if 1100 in widths]
    assert with_1100 == ["Zinc Naturel 0.8"]
    # Chaque code correspond à une largeur de bobine de la matière
    for material, widths in D365_COIL_ARTICLES.items():
        assert set(widths) <= set(STANDARDIZED_MATERIALS[material].standard_mother_widths_mm), material


def test_ar_table_values() -> None:
    assert D365_COIL_ARTICLES["Zinc Naturel 0.7"][1000] == "AR00002875"  # EN
    assert D365_COIL_ARTICLES["Zinc Naturel 0.8"][1000] == "AR00002872"  # VM
    assert D365_COIL_ARTICLES["Zinc Naturel 0.8"][750] == "AR00021070"
    assert D365_COIL_ARTICLES["Zinc ATZ 0.8"][600] == "AR00002960"
    assert D365_COIL_ARTICLES["Alu RAL 9005 0.7"] == {1000: "AR00112154", 650: "AR00106474"}
    assert D365_COIL_ARTICLES["Alu RAL 7016 0.7"] == {1000: "AR00102719"}
    assert D365_SHEET_ARTICLES == {"Zinc Perforée 1.0": "AR00089875"}


def test_1100_only_in_zinc_naturel_08() -> None:
    with_1100 = sorted({
        spec.name for spec in STANDARDIZED_MATERIALS.values() if 1100 in spec.standard_mother_widths_mm
    })
    assert with_1100 == ["Zinc Naturel 0.8"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("AR-2953", "AR00002953"),
        ("AR-21070", "AR00021070"),
        ("AR00112154", "AR00112154"),
        (" ar 2953 ", "AR00002953"),
        ("AR2953", "AR00002953"),
        ("CHUTE", None),
        ("TEMPS_PROD", None),
        ("AR-", None),
        ("AR-123456789", None),
        ("XAR-2953", None),
        ("", None),
    ],
)
def test_normalize_ar_code(text: str, expected: str | None) -> None:
    assert normalize_ar_code(text) == expected


def test_reference_exposes_coil_articles() -> None:
    ref = {m.name: m for m in build_reference().materials}
    assert [(a.width_mm, a.article) for a in ref["Zinc ATZ 0.8"].d365_coil_articles] == [
        (600, "AR00002960"), (670, "AR00002958"), (750, "AR00002956"), (1000, "AR00002953"),
    ]
    assert ref["Zinc Pigmento Rouge 0.8"].d365_coil_articles == []
    assert ref["Zinc Perforée 1.0"].d365_coil_articles == []


def test_coil_summary_d365_article_and_alias() -> None:
    s = summarize_coils([
        coil("1", 1000, 2, 3.0, "Alu Quartz"),
        coil("2", 1000, 1, 1.0, "Alu RAL 7039 0.7"),
        coil("3", 800, 1, 2.0, "Zinc ATZ 0.8"),
    ])
    rows = {(r.width, r.material): r for r in s.rows if not r.is_empty}
    # L'alias rejoint sa matière officielle (une seule ligne)
    assert rows[(1000, "Alu RAL 7039 0.7")].length_m == 7.0
    assert rows[(1000, "Alu RAL 7039 0.7")].d365_article == "AR00120013"
    assert rows[(800, "Zinc ATZ 0.8")].d365_article is None
    assert all(r.d365_article is None for r in s.rows if r.is_empty)


# --- Non-régression : pièces seules -------------------------------------------------------

def legacy_build_d365_groups(pieces: list[PieceSummaryEntry]) -> tuple[list[dict[str, Any]], list[str]]:
    """Copie fidèle de buildD365Groups (frontend/src/utils/d365Bridge.ts) avant la nouvelle route."""
    summary = summarize_pieces(pieces)
    reference = build_reference()
    groups: list[dict[str, Any]] = []
    unknown: list[str] = []
    for m in summary.materials:
        ref = next((r for r in reference.materials if r.name == m.material), None)
        if ref is None or not ref.d365_matiere:
            unknown.append(m.material)
            continue
        lengths: dict[str, float] = {}
        for bound in reference.piece_bounds_mm:
            row = next(
                (r for r in summary.bound_rows if r.bound == bound and r.material == m.material and not r.is_empty),
                None,
            )
            lengths[str(bound)] = row.length_m if row else 0
        groups.append(
            {"material": m.material, "matiere": ref.d365_matiere, "epaisseur": ref.d365_epaisseur, "lengths": lengths}
        )
    return groups, unknown


PIECES_ONLY_CASES: dict[str, list[PieceSummaryEntry]] = {
    "une matière": [piece("a", 333, 4, 2.5, "Zinc ATZ 0.7"), piece("b", 120, 2, 3.0, "Zinc ATZ 0.7")],
    "plusieurs matières": [
        piece("a", 333, 4, 2.5, "Zinc ATZ 0.7"),
        piece("b", 250, 3, 1.333, "Zinc Quartz 0.8"),
        piece("c", 1000, 1, 6.0, "Alu RAL 7016 0.7"),
        piece("d", 187, 7, 2.15, "Zinc Naturel 0.7"),
    ],
    "DEV à 0 au milieu": [piece("a", 100, 1, 2.0, "Zinc Naturel 0.8"), piece("b", 1100, 2, 4.0, "Zinc Naturel 0.8")],
    "Alu et Zinc, même borne": [
        piece("a", 300, 2, 2.0, "Alu RAL 9005 0.7"),
        piece("b", 290, 1, 1.25, "Zinc ATZ 0.8"),
        piece("c", 300, 5, 3.1, "Alu RAL 7039 0.7"),
        piece("d", 1150, 1, 2.0, "Alu RAL 7016 0.7"),
        piece("e", 175, 3, 0.333, "Alu RAL 9010 0.7"),
    ],
    "décimales": [piece("a", 150, 3, 0.3333, "Zinc Quartz 0.7"), piece("b", 150, 7, 1.0007, "Zinc Quartz 0.7")],
}


@pytest.mark.parametrize("case", list(PIECES_ONLY_CASES))
def test_pieces_only_identical_to_legacy(case: str) -> None:
    pieces = PIECES_ONLY_CASES[case]
    legacy_groups, unknown = legacy_build_d365_groups(pieces)
    assert unknown == []
    data = dump(pieces, [])
    assert data["version"] == 1
    assert data["errors"] == []
    assert data["warnings"] == []
    assert data["groups"] == legacy_groups
    for group in data["groups"]:
        assert set(group) == V1_KEYS
        assert list(group["lengths"]) == [str(b) for b in build_reference().piece_bounds_mm]


FIXTURES_V1 = sorted((FIXTURES / "d365_v1").glob("*.json"))


def test_v1_fixtures_present() -> None:
    assert [p.stem for p in FIXTURES_V1] == ["01_une_matiere", "02_trois_matieres", "03_alu_zinc_decimales"]


@pytest.mark.parametrize("path", FIXTURES_V1, ids=lambda p: p.stem)
def test_pieces_only_identical_to_captured_v1_message(path: Path) -> None:
    """Message v1 capturé sur le site avant le chantier : la route doit rendre les mêmes groupes."""
    fixture = json.loads(path.read_text(encoding="utf-8"))
    order_number = fixture["saisies"]["orderNumber"]
    reset_security_state_for_tests()
    resp = client.post(
        "/api/v1/optimizer/d365-order",
        json={"order_number": order_number, "pieces": fixture["pieces_summary_request"]["entries"]},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["version"] == 1
    assert data["warnings"] == []
    expected = fixture["message_attendu"]
    assert data["errors"] == []
    assert data["order_number"] == expected["orderNumber"]
    assert expected["version"] == data["version"]
    assert data["groups"] == expected["groups"]  # ordre des groupes et des bornes compris
    for group, expected_group in zip(data["groups"], expected["groups"]):
        assert list(group) == list(expected_group)
        assert list(group["lengths"]) == list(expected_group["lengths"])
        assert len(group["lengths"]) == 19


BASE_ORDERS = sorted((FIXTURES / "faconnage_base_2fb1cc5").glob("*__d365-order-v*.json"))


def test_base_orders_present() -> None:
    assert len(BASE_ORDERS) == 20  # 10 matières, v1 et v2


@pytest.mark.parametrize("path", BASE_ORDERS, ids=lambda p: p.stem)
def test_order_same_as_base(path: Path) -> None:
    """Les 10 matières FSM/FSMALU, v1 et v2 : réponse identique à la capture, ordre des clés compris."""
    capture = json.loads(path.read_text(encoding="utf-8"))
    for case in capture["cases"]:
        reset_security_state_for_tests()
        resp = client.post("/api/v1/optimizer/d365-order", json=case["request"])
        assert resp.status_code == 200
        data = resp.json()
        assert json.dumps(data, ensure_ascii=False) == json.dumps(case["response"], ensure_ascii=False)
        assert data["version"] == int(path.stem[-1])
        assert all("faconnage" not in group for group in data["groups"])


def test_official_names_resolve_to_themselves() -> None:
    """Normaliser les matières ne change rien pour les noms officiels (base de la non-régression)."""
    for name in OFFICIAL_MATERIALS:
        assert resolve_material_spec(name).name == name


# --- Pièces et bobines ----------------------------------------------------------------------

def test_pieces_and_coils_same_material() -> None:
    data = dump(
        [piece("a", 333, 4, 2.5, "Zinc ATZ 0.8")],
        [
            coil("1", 1000, 3, 2.5, "Zinc ATZ 0.8"),
            coil("2", 600, 2, 1.005, "Zinc ATZ 0.8"),
            coil("3", 1000, 1, 0.004, "Zinc ATZ 0.8"),
            coil("4", 0, 2, 1.6, "Zinc ATZ 0.8"),
        ],
    )
    assert data["version"] == 2
    assert data["errors"] == [] and data["warnings"] == []
    [group] = data["groups"]
    assert set(group) == V2_KEYS
    assert group["matiere"] == "ATZ" and group["epaisseur"] == "0.8 mm"
    assert group["has_pieces"] is True
    assert group["lengths"]["333"] == 10.0
    assert group["coils"] == [
        {"width_mm": 600, "article": "AR00002960", "quantity_m": 2.01, "quantity_kg": None},
        {"width_mm": 1000, "article": "AR00002953", "quantity_m": 7.5, "quantity_kg": None},
    ]
    assert group["all_articles"] == ["AR00002953", "AR00002956", "AR00002958", "AR00002960"]
    assert group["chute_m"] == 3.2


def test_pieces_only_material_in_v2_order() -> None:
    data = dump(
        [piece("a", 333, 1, 2.0, "Zinc Naturel 0.7"), piece("b", 500, 1, 2.0, "Zinc ATZ 0.7")],
        [coil("1", 750, 1, 3.0, "Zinc ATZ 0.7")],
    )
    groups = {g["material"]: g for g in data["groups"]}
    assert [g["material"] for g in data["groups"]] == ["Zinc ATZ 0.7", "Zinc Naturel 0.7"]
    naturel = groups["Zinc Naturel 0.7"]
    assert naturel["coils"] == [] and naturel["chute_m"] == 0.0 and naturel["has_pieces"] is True
    assert naturel["all_articles"] == ["AR00002875", "AR00002891", "AR00002896", "AR00002904"]
    assert groups["Zinc ATZ 0.7"]["coils"] == [{"width_mm": 750, "article": "AR00002957", "quantity_m": 3.0, "quantity_kg": None}]


def test_coils_only() -> None:
    data = dump([], [coil("1", 1100, 2, 4.0, "Zinc Naturel 0.8"), coil("2", 650, 1, 2.5, "Alu RAL 9005 0.7")])
    assert data["version"] == 2 and data["errors"] == []
    groups = {g["material"]: g for g in data["groups"]}
    assert [g["material"] for g in data["groups"]] == ["Alu RAL 9005 0.7", "Zinc Naturel 0.8"]
    for g in data["groups"]:
        assert g["has_pieces"] is False
        assert all(v == 0 for v in g["lengths"].values()) and len(g["lengths"]) == 19
    assert groups["Zinc Naturel 0.8"]["coils"] == [{"width_mm": 1100, "article": "AR00002869", "quantity_m": 8.0, "quantity_kg": None}]
    assert groups["Zinc Naturel 0.8"]["matiere"] == "ZN"
    assert groups["Alu RAL 9005 0.7"]["coils"] == [{"width_mm": 650, "article": "AR00106474", "quantity_m": 2.5, "quantity_kg": None}]


def test_alias_merges_pieces_and_coils() -> None:
    data = dump(
        [piece("a", 400, 1, 2.0, "Alu Quartz"), piece("b", 400, 1, 1.0, "Alu RAL 7039 0.7")],
        [coil("1", 1000, 1, 2.0, "Alu Quartz 0.7"), coil("2", 1000, 1, 1.0, "Alu RAL 7039 0.7")],
    )
    [group] = data["groups"]
    assert group["material"] == "Alu RAL 7039 0.7"
    assert group["matiere"] == "ALU PREFA 47 PATINA GRAU"
    assert group["lengths"]["400"] == 3.0
    assert group["coils"] == [{"width_mm": 1000, "article": "AR00120013", "quantity_m": 3.0, "quantity_kg": None}]


def test_chute_without_coil_is_sent() -> None:
    data = dump([], [coil("1", 0, 3, 1.111, "Zinc Quartz 0.8")])
    assert data["version"] == 2 and data["errors"] == [] and data["warnings"] == []
    [group] = data["groups"]
    assert group["coils"] == [] and group["chute_m"] == 3.33 and group["has_pieces"] is False
    assert group["all_articles"] == ["AR00002986", "AR00002990", "AR00002992", "AR00002994"]


# --- Bobines sans code : avertissement, le reste part -------------------------------------

def test_1100_atz_warning_rest_sent() -> None:
    data = dump(
        [piece("a", 333, 1, 2.0, "Zinc ATZ 0.7")],
        [coil("1", 1100, 1, 2.0, "Zinc ATZ 0.7"), coil("2", 1000, 1, 2.0, "Zinc ATZ 0.7")],
    )
    assert data["errors"] == []
    assert data["warnings"] == [{
        "material": "Zinc ATZ 0.7", "code": "NO_COIL_ARTICLE",
        "message": "Zinc ATZ 0.7 : pas de code AR. À saisir à la main dans D365 : bobine 1100 : 2 m.",
    }]
    assert data["groups"][0]["coils"] == [{"width_mm": 1000, "article": "AR00002954", "quantity_m": 2.0, "quantity_kg": None}]


@pytest.mark.parametrize(("material", "width"), [("Alu RAL 7016 0.7", 650), ("Alu RAL 9010 0.7", 650)])
def test_alu_650_without_code(material: str, width: int) -> None:
    data = dump([piece("a", 333, 1, 2.0, material)], [coil("1", width, 1, 2.0, material)])
    assert data["errors"] == []
    assert data["version"] == 1  # aucune bobine envoyée : message pièces seules
    assert [w["code"] for w in data["warnings"]] == ["NO_COIL_ARTICLE"]
    assert set(data["groups"][0]) == V1_KEYS


@pytest.mark.parametrize("material", ["Zinc Pigmento Rouge 0.8", "Alu 1.5 Brut", "Cuivre 0.60", "Plomb 1.25"])
def test_material_without_any_code(material: str) -> None:
    data = dump([], [coil("1", 1000, 1, 2.0, material), coil("2", 0, 1, 1.0, material)])
    official = resolve_material_spec(material).name
    assert data["groups"] == []
    assert data["warnings"] == [{
        "material": official, "code": "NO_COIL_ARTICLE",
        "message": f"{official} : pas de code AR. À saisir à la main dans D365 : bobine 1000 : 2 m, chute : 1 m.",
    }]
    assert [e["code"] for e in data["errors"]] == ["EMPTY"]


def test_pigmento_pieces_and_coils() -> None:
    """Pigmento Rouge : les pièces partent (FSMSPEC, v3), les bobines sans code AR non."""
    data = dump([piece("a", 333, 1, 2.0, "Zinc Pigmento Rouge 0.8")], [coil("1", 670, 1, 2.0, "Zinc Pigmento Rouge 0.8")])
    assert data["errors"] == [] and data["version"] == 3
    assert [w["code"] for w in data["warnings"]] == ["NO_COIL_ARTICLE"]
    [group] = data["groups"]
    assert group["material"] == "Zinc Pigmento Rouge 0.8"
    assert group["coils"] == [] and group["all_articles"] == []


def test_alu_brut_pieces_with_coils_elsewhere() -> None:
    data = dump(
        [piece("a", 333, 1, 2.0, "Alu 1.5 Brut")],
        [coil("1", 1000, 1, 2.0, "Alu 1.5 Brut"), coil("2", 1000, 1, 2.0, "Zinc ATZ 0.8")],
    )
    groups = {g["material"]: g for g in data["groups"]}
    assert data["version"] == 3 and data["errors"] == []
    assert groups["Alu 1.5 Brut"]["coils"] == [] and groups["Alu 1.5 Brut"]["all_articles"] == []
    assert groups["Alu 1.5 Brut"]["has_pieces"] is True
    assert groups["Zinc ATZ 0.8"]["faconnage"] == "FSM" and groups["Zinc ATZ 0.8"]["has_pieces"] is False


def test_perforee_sheet_not_coil() -> None:
    data = dump([piece("a", 333, 1, 2.0, "Zinc ATZ 0.8")], [coil("1", 1000, 2, 2.0, "Zinc Perforée 1.0")])
    assert data["version"] == 1 and data["errors"] == []
    assert data["warnings"] == [{
        "material": "Zinc Perforée 1.0", "code": "SHEET_NOT_COIL",
        "message": "Zinc Perforée 1.0 : comptée en feuilles dans D365 (AR00089875). "
                   "À saisir à la main dans D365 : bobine 1000 : 4 m.",
    }]


def test_empty_order() -> None:
    data = dump([], [])
    assert data["groups"] == [] and [e["code"] for e in data["errors"]] == ["EMPTY"]


def test_no_ar_code_in_two_groups() -> None:
    data = dump([], [coil(str(i), w, 1, 1.0, m) for i, (m, widths) in enumerate(D365_COIL_ARTICLES.items()) for w in widths])
    seen: list[str] = [a for g in data["groups"] for a in g["all_articles"]]
    assert len(seen) == len(set(seen))
    assert len(data["groups"]) == len(D365_COIL_ARTICLES)
    assert all(len(g["coils"]) == len(g["all_articles"]) for g in data["groups"])


def test_every_coil_material_has_matiere_label() -> None:
    assert set(D365_COIL_ARTICLES) <= set(D365_MATIERE_LABELS)


# --- Route ---------------------------------------------------------------------------------

def test_api_pieces_only_v1_keys() -> None:
    reset_security_state_for_tests()
    resp = client.post(
        "/api/v1/optimizer/d365-order",
        json={"order_number": ORDER, "pieces": [{"id": "a", "dev": 333, "quantity": 2, "unit_length_m": 2.5,
                                                 "material": "Zinc ATZ 0.7"}]},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert set(data) == {"order_number", "version", "groups", "errors", "warnings"}
    assert data["version"] == 1
    assert set(data["groups"][0]) == V1_KEYS
    assert data["groups"][0]["lengths"]["333"] == 5.0


def test_api_v2_keys_and_nulls() -> None:
    reset_security_state_for_tests()
    resp = client.post(
        "/api/v1/optimizer/d365-order",
        json={"order_number": ORDER, "coils": [{"id": "1", "width": 1000, "quantity": 1, "unit_length_m": 2.0,
                                                "material": "Zinc ATZ 0.8"}]},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["version"] == 2
    assert set(data["groups"][0]) == V2_KEYS


@pytest.mark.parametrize("number", ["CC2600023673", "cc26000236736", "CC260002367360", "", "DD26000236736"])
def test_api_invalid_order_number(number: str) -> None:
    reset_security_state_for_tests()
    resp = client.post("/api/v1/optimizer/d365-order", json={"order_number": number, "pieces": []})
    assert resp.status_code == 422


def test_api_caps_and_extra_fields() -> None:
    reset_security_state_for_tests()
    one = {"id": "a", "dev": 333, "quantity": 1, "unit_length_m": 1.0, "material": "Zinc ATZ 0.7"}
    resp = client.post("/api/v1/optimizer/d365-order", json={"order_number": ORDER, "pieces": [one] * 5001})
    assert resp.status_code == 422
    reset_security_state_for_tests()
    c = {"id": "1", "width": 1000, "quantity": 1, "unit_length_m": 1.0, "material": "Zinc ATZ 0.7"}
    resp = client.post("/api/v1/optimizer/d365-order", json={"order_number": ORDER, "coils": [c] * 2001})
    assert resp.status_code == 422
    reset_security_state_for_tests()
    resp = client.post("/api/v1/optimizer/d365-order", json={"order_number": ORDER, "extra": 1})
    assert resp.status_code == 422


# --- Valeur arrondie à 0,00 m : avertissement, pas envoyée ----------------------------------

def test_coil_rounds_to_zero_not_sent() -> None:
    data = dump(
        [piece("a", 333, 1, 2.0, "Zinc ATZ 0.8")],
        [coil("1", 1000, 1, 0.004, "Zinc ATZ 0.8"), coil("2", 600, 1, 2.0, "Zinc ATZ 0.8")],
    )
    assert data["errors"] == []
    assert data["warnings"] == [{
        "material": "Zinc ATZ 0.8", "code": "ROUNDS_TO_ZERO",
        "message": "Zinc ATZ 0.8 : bobine 1000 de 0,004 m, trop courte, non envoyée.",
    }]
    assert data["groups"][0]["coils"] == [{"width_mm": 600, "article": "AR00002960", "quantity_m": 2.0, "quantity_kg": None}]


def test_chute_rounds_to_zero_not_sent() -> None:
    data = dump(
        [piece("a", 333, 1, 2.0, "Zinc Quartz 0.7")],
        [coil("1", 0, 1, 0.004, "Zinc Quartz 0.7")],
    )
    assert data["errors"] == []
    assert data["version"] == 1  # plus rien de bobine à envoyer : message pièces seules
    assert data["warnings"] == [{
        "material": "Zinc Quartz 0.7", "code": "ROUNDS_TO_ZERO",
        "message": "Zinc Quartz 0.7 : chute de 0,004 m, trop courte, non envoyée.",
    }]
    assert set(data["groups"][0]) == V1_KEYS


def test_coil_rounds_to_zero_only_coil_gives_empty() -> None:
    data = dump([], [coil("1", 1000, 1, 0.004, "Zinc ATZ 0.8")])
    assert data["groups"] == []
    assert [w["code"] for w in data["warnings"]] == ["ROUNDS_TO_ZERO"]
    assert [e["code"] for e in data["errors"]] == ["EMPTY"]


# --- Quantité trop grande pour D365 : envoi refusé ------------------------------------------

def test_coil_quantity_too_large_refused() -> None:
    data = dump([], [coil("1", 1000, 10000, 15.0, "Zinc ATZ 0.8"), coil("2", 600, 1, 2.0, "Zinc ATZ 0.8")])
    assert data["errors"] == [{
        "material": "Zinc ATZ 0.8", "code": "QUANTITY_TOO_LARGE",
        "message": "Envoi refusé : Zinc ATZ 0.8 : bobine 1000 de 150000 m, trop longue (100000 m au plus). "
                   "Vérifiez la saisie.",
    }]


def test_chute_quantity_too_large_refused() -> None:
    data = dump([], [coil("1", 0, 10000, 1000.0, "Zinc Quartz 0.8")])
    assert [(e["material"], e["code"]) for e in data["errors"]] == [("Zinc Quartz 0.8", "QUANTITY_TOO_LARGE")]
    assert "chute de 10000000 m" in data["errors"][0]["message"]


def test_quantity_at_limit_accepted() -> None:
    data = dump([], [coil("1", 1000, 100, 1000.0, "Zinc ATZ 0.8"), coil("2", 0, 100, 1000.0, "Zinc ATZ 0.8")])
    assert data["errors"] == []
    assert data["groups"][0]["coils"][0]["quantity_m"] == 100000.0
    assert data["groups"][0]["chute_m"] == 100000.0


# --- Compte des bobines envoyées (coil-summary) ---------------------------------------------

COUNT_CASES: list[list[CoilSummaryEntry]] = [
    [],
    [coil("1", 1000, 2, 3.0, "Zinc ATZ 0.8"), coil("2", 600, 1, 1.0, "Zinc ATZ 0.8")],
    [coil("1", 1100, 1, 2.0, "Zinc ATZ 0.8"), coil("2", 1100, 1, 2.0, "Zinc Naturel 0.8")],
    [coil("1", 1000, 1, 0.004, "Zinc ATZ 0.8"), coil("2", 0, 1, 0.004, "Zinc ATZ 0.8")],
    [coil("1", 1000, 1, 2.0, "Zinc Perforée 1.0"), coil("2", 670, 1, 2.0, "Zinc Pigmento Rouge 0.8")],
    [coil("1", 0, 1, 2.0, "Zinc Quartz 0.7"), coil("2", 0, 1, 2.0, "Alu 1.5 Brut"), coil("3", 800, 1, 1.0, "Zinc ATZ 0.7")],
    [coil("1", 1000, 1, 2.0, "Alu Quartz"), coil("2", 650, 1, 2.0, "Alu RAL 7039 0.7"), coil("3", 0, 2, 1.0, "Alu Quartz")],
]


@pytest.mark.parametrize("coils", COUNT_CASES)
def test_coil_summary_counts_match_d365_order(coils: list[CoilSummaryEntry]) -> None:
    summary = summarize_coils(coils)
    data = dump([piece("a", 333, 1, 2.0, "Zinc ATZ 0.8")], coils)
    groups = data["groups"]
    sent_coils = sum(len(g.get("coils", [])) for g in groups)
    sent_chutes = sum(1 for g in groups if g.get("chute_m", 0) > 0)
    assert summary.d365_coils_to_send == sent_coils
    assert summary.d365_chutes_to_send == sent_chutes


def test_coil_summary_counts_values() -> None:
    summary = summarize_coils(COUNT_CASES[6])
    assert (summary.d365_coils_to_send, summary.d365_chutes_to_send) == (2, 1)
    reset_security_state_for_tests()
    resp = client.post("/api/v1/optimizer/coil-summary", json={"entries": [
        {"id": "1", "width": 1000, "quantity": 1, "unit_length_m": 2.0, "material": "Zinc ATZ 0.8"},
        {"id": "2", "width": 1100, "quantity": 1, "unit_length_m": 2.0, "material": "Zinc ATZ 0.8"},
    ]})
    assert resp.status_code == 200
    assert resp.json()["d365_coils_to_send"] == 1
    assert resp.json()["d365_chutes_to_send"] == 0


# --- Largeurs standard par matière (1100 seulement en Zinc Naturel 0.8) ---------------------

def test_is_standard_per_material() -> None:
    assert encode_coil_entry("1100", 1, "2", "m", "Zinc ATZ 0.8").is_standard is False
    assert encode_coil_entry("1100", 1, "2", "m", "Zinc Naturel 0.8").is_standard is True
    assert encode_coil_entry("650", 1, "2", "m", "Alu RAL 7016 0.7").is_standard is False
    assert encode_coil_entry("650", 1, "2", "m", "Alu RAL 9005 0.7").is_standard is True
    summary = summarize_coils([coil("1", 1100, 1, 2.0, "Zinc ATZ 0.8"), coil("2", 1100, 1, 2.0, "Zinc Naturel 0.8")])
    rows = {r.material: r for r in summary.rows if r.width == 1100 and not r.is_empty}
    assert rows["Zinc ATZ 0.8"].is_standard is False
    assert rows["Zinc Naturel 0.8"].is_standard is True


def test_reference_coil_widths_per_material() -> None:
    ref = {m.name: m for m in build_reference().materials}
    assert ref["Zinc ATZ 0.8"].coil_widths_mm == [600, 670, 750, 1000]
    assert ref["Zinc Naturel 0.8"].coil_widths_mm == [600, 670, 750, 1000, 1100]


def test_patina_grau_650_sent_in_kilos() -> None:
    # AR00131334 (Alu RAL 7039 0.7, 650) : saisi en kilos dans D365 ; poids = 0,65 m × 10 m × 1,89 kg/m²
    data = dump([], [coil("1", 650, 2, 5.0, "Alu RAL 7039 0.7"), coil("2", 1000, 1, 4.0, "Alu RAL 7039 0.7")])
    [group] = data["groups"]
    assert group["coils"] == [
        {"width_mm": 650, "article": "AR00131334", "quantity_m": 10.0, "quantity_kg": 12.29},
        {"width_mm": 1000, "article": "AR00120013", "quantity_m": 4.0, "quantity_kg": None},
    ]


# --- Types de façonnage : message version 3 (FSMSPEC, FTO, JD) ------------------------------

JD_ZN = "JD · ZN · 0.7 mm"
GALVA = "FTO · GALVA · 1.0 mm"


def dump_cut(
    pieces: list[PieceSummaryEntry],
    coils: list[CoilSummaryEntry] | None = None,
    cut_coils: list[CoilSummaryEntry] | None = None,
    cut_chute_pieces: list[PieceSummaryEntry] | None = None,
) -> dict[str, Any]:
    """Réponse de la route, avec les bobines et les chutes de la découpe."""
    reset_security_state_for_tests()
    resp = client.post("/api/v1/optimizer/d365-order", json={
        "order_number": ORDER,
        "pieces": [p.model_dump() for p in pieces],
        "coils": [c.model_dump() for c in coils or []],
        "cut_coils": [c.model_dump() for c in cut_coils or []],
        "cut_chute_pieces": [p.model_dump() for p in cut_chute_pieces or []],
    })
    assert resp.status_code == 200, resp.text
    result: dict[str, Any] = resp.json()
    return result


def filled(group: dict[str, Any]) -> dict[str, float]:
    return {b: v for b, v in group["lengths"].items() if v}


@pytest.mark.parametrize(
    ("material", "faconnage", "matiere", "epaisseur", "bound"),
    [
        ("Alu 1.5 Brut", "FTO", "ALU BRUT 1.5", "1.5 mm", "1200"),
        ("Zinc Pigmento Rouge 0.8", "FSMSPEC", "PIGMENTO ROUGE", "0.8 mm", "1200"),
        ("Zinc Perforée 1.0", "FSMSPEC", "ZN PERFORE", "1.0 mm", "1200"),
    ],
)
def test_changed_materials_sent_in_v3(material: str, faconnage: str, matiere: str, epaisseur: str, bound: str) -> None:
    """Changements voulus (décisions du 2026-12-12) : ces trois matières partent en v3."""
    data = dump([piece("a", 1150, 2, 2.5, material)], [])
    assert data["version"] == 3 and data["errors"] == [] and data["warnings"] == []
    [group] = data["groups"]
    assert set(group) == V3_KEYS
    assert (group["material"], group["faconnage"], group["matiere"], group["epaisseur"]) == (
        material, faconnage, matiere, epaisseur,
    )
    assert list(group["lengths"]) == [str(b) for b in D365_FACONNAGE_BOUNDS[faconnage]]
    assert filled(group) == {bound: 5.0}
    assert (group["has_pieces"], group["coils"], group["all_articles"], group["chute_m"]) == (True, [], [], 0.0)


def test_former_pigmento_refusal_now_sent() -> None:
    """Saisies de l'ancien refus (fixture historique 04) : envoyées, en v3."""
    fixture = json.loads((FIXTURES / "d365_historique" / "04_pigmento_refuse.json").read_text(encoding="utf-8"))
    data = dump([PieceSummaryEntry(**e) for e in fixture["pieces_summary_request"]["entries"]], [])
    assert data["version"] == 3 and data["errors"] == []
    atz, pigmento = data["groups"]
    assert (atz["faconnage"], atz["matiere"], atz["epaisseur"], len(atz["lengths"])) == ("FSM", "ATZ", "0.8 mm", 19)
    assert (pigmento["faconnage"], pigmento["matiere"], pigmento["epaisseur"]) == ("FSMSPEC", "PIGMENTO ROUGE", "0.8 mm")
    assert len(pigmento["lengths"]) == 20
    assert filled(atz) == {"200": 6.0} and filled(pigmento) == {"300": 2.0}


def test_pigmento_and_perforee_sent_with_fsm() -> None:
    data = dump([
        piece("a", 333, 1, 2.0, "Zinc ATZ 0.7"),
        piece("b", 333, 1, 2.0, "Zinc Pigmento Rouge 0.8"),
        piece("c", 333, 1, 2.0, "Zinc Perforée 1.0"),
    ], [])
    assert data["version"] == 3 and data["errors"] == []
    assert [(g["faconnage"], g["matiere"]) for g in data["groups"]] == [
        ("FSM", "ATZ"), ("FSMSPEC", "ZN PERFORE"), ("FSMSPEC", "PIGMENTO ROUGE"),
    ]


def test_fsm_and_fsmalu_with_coils_stay_v2() -> None:
    data = dump(
        [piece("a", 1150, 1, 2.0, "Zinc Naturel 0.7"), piece("b", 333, 1, 3.0, "Alu RAL 7016 0.7")],
        [coil("1", 1000, 1, 4.0, "Zinc Naturel 0.7"), coil("2", 0, 1, 1.5, "Alu RAL 7016 0.7")],
    )
    assert data["version"] == 2 and data["errors"] == []
    assert [g["material"] for g in data["groups"]] == ["Alu RAL 7016 0.7", "Zinc Naturel 0.7"]
    for group in data["groups"]:
        assert set(group) == V2_KEYS and len(group["lengths"]) == 19
    assert filled(data["groups"][1]) == {"1100": 2.0}


def test_new_fsm_material_stays_v1() -> None:
    data = dump([piece("a", 1150, 1, 2.0, "FSM · ZN · 1.0 mm")], [])
    assert data["version"] == 1 and data["errors"] == []
    [group] = data["groups"]
    assert set(group) == V1_KEYS
    assert (group["material"], group["matiere"], group["epaisseur"]) == ("FSM · ZN · 1.0 mm", "ZN", "1.0 mm")
    assert len(group["lengths"]) == 19 and filled(group) == {"1100": 2.0}


def test_mixed_types_v3_order_and_bounds() -> None:
    """v3 : tri par type (FSM, FSMALU, FSMSPEC, FTO, JD) puis par clé ; bornes de chaque type."""
    data = dump([
        piece("a", 430, 4, 3.0, JD_ZN),
        piece("b", 600, 1, 3.5, JD_ZN),
        piece("c", 1201, 1, 2.5, "FTO · ALU 7022 · 1.5 mm"),
        piece("d", 1501, 1, 1.0, "Alu 1.5 Brut"),
        piece("e", 1300, 1, 1.0, "FSMSPEC · ZN+ · 0.7 mm"),
        piece("f", 333, 1, 1.0, "Alu RAL 7016 0.7"),
        piece("g", 1150, 1, 1.0, "Zinc Quartz 0.7"),
        piece("h", 333, 1, 1.0, "FSM · ZN · 1.0 mm"),
    ], [])
    assert data["version"] == 3 and data["errors"] == []
    assert [(g["faconnage"], g["material"]) for g in data["groups"]] == [
        ("FSM", "FSM · ZN · 1.0 mm"),
        ("FSM", "Zinc Quartz 0.7"),
        ("FSMALU", "Alu RAL 7016 0.7"),
        ("FSMSPEC", "FSMSPEC · ZN+ · 0.7 mm"),
        ("FTO", "Alu 1.5 Brut"),
        ("FTO", "FTO · ALU 7022 · 1.5 mm"),
        ("JD", JD_ZN),
    ]
    for group in data["groups"]:
        assert set(group) == V3_KEYS
        assert list(group["lengths"]) == [str(b) for b in D365_FACONNAGE_BOUNDS[group["faconnage"]]]
    assert [filled(g) for g in data["groups"]] == [
        {"333": 1.0}, {"1100": 1.0}, {"333": 1.0}, {"1200": 1.0}, {"1500": 1.0}, {"1250": 2.5},
        {"430": 12.0, "600": 3.5},
    ]


@pytest.mark.parametrize(
    ("key", "metal", "width", "bound"),
    [
        (JD_ZN, "Zinc Naturel 0.7", 1000, "530"),
        ("FSMALU · ALU 9005 · 0.7 mm", "Alu RAL 9005 0.7", 1000, "600"),
        ("FTO · ALU 7016 · 0.7 mm", "Alu RAL 7016 0.7", 1000, "600"),
    ],
)
def test_attached_pieces_and_coils_one_group(key: str, metal: str, width: int, bound: str) -> None:
    """Pièces d'une clé « TYPE · … » + bobines de son métal : une seule ligne dans l'extension, pas deux."""
    data = dump([piece("a", 530, 2, 3.0, key)], [coil("1", width, 2, 5.0, metal), coil("2", 0, 1, 1.5, metal)])
    assert data["errors"] == [] and data["warnings"] == []
    [group] = data["groups"]
    assert (group["material"], group["has_pieces"], filled(group)) == (key, True, {bound: 6.0})
    assert [(c["article"], c["quantity_m"]) for c in group["coils"]] == [(D365_COIL_ARTICLES[metal][width], 10.0)]
    assert group["all_articles"] == sorted(D365_COIL_ARTICLES[metal].values())
    assert group["chute_m"] == 1.5


def test_two_attached_groups_coils_in_first_only() -> None:
    """Deux types du même métal, sans le nom officiel : bobines sur le premier type, aucun code AR en double."""
    data = dump(
        [piece("a", 530, 1, 3.0, "FTO · ALU 9005 · 0.7 mm"), piece("b", 530, 1, 4.0, "FSMALU · ALU 9005 · 0.7 mm")],
        [coil("1", 1000, 1, 5.0, "Alu RAL 9005 0.7")],
    )
    assert data["errors"] == []
    assert [(g["faconnage"], len(g["coils"]), bool(g["all_articles"])) for g in data["groups"]] == [
        ("FSMALU", 1, True), ("FTO", 0, False),
    ]


def test_attached_and_official_pieces_two_groups() -> None:
    data = dump(
        [piece("a", 530, 1, 3.0, JD_ZN), piece("b", 530, 1, 4.0, "Zinc Naturel 0.7")],
        [coil("1", 1000, 1, 5.0, "Zinc Naturel 0.7")],
    )
    official, jd = data["groups"]
    assert data["errors"] == []
    assert (official["material"], filled(official), len(official["coils"])) == ("Zinc Naturel 0.7", {"600": 4.0}, 1)
    assert (jd["material"], filled(jd), jd["coils"], jd["all_articles"]) == (JD_ZN, {"530": 3.0}, [], [])


def test_attached_coil_key_joins_official_group() -> None:
    """Bobine saisie sous une clé rattachée : même ligne que le nom officiel, un seul code AR."""
    data = dump([], [coil("1", 1000, 1, 5.0, JD_ZN), coil("2", 1000, 1, 2.0, "Zinc Naturel 0.7")])
    assert data["version"] == 2 and data["errors"] == []
    [group] = data["groups"]
    assert group["material"] == "Zinc Naturel 0.7"
    assert [(c["article"], c["quantity_m"]) for c in group["coils"]] == [("AR00002875", 7.0)]


def test_fto_pieces_with_fsm_coils() -> None:
    data = dump([piece("a", 250, 1, 2.0, GALVA)], [coil("1", 1000, 1, 3.0, "Zinc ATZ 0.8")])
    assert data["version"] == 3 and data["errors"] == []
    assert [(g["material"], g["has_pieces"], len(g["coils"])) for g in data["groups"]] == [
        ("Zinc ATZ 0.8", False, 1), (GALVA, True, 0),
    ]


def test_same_group_written_two_ways_merged() -> None:
    data = dump([piece("a", 430, 1, 2.0, JD_ZN), piece("b", 430, 1, 1.0, "JD · ZN · 0,7")], [])
    [group] = data["groups"]
    assert group["material"] == JD_ZN and filled(group) == {"430": 3.0}


def test_jd_dev_not_allowed() -> None:
    data = dump([piece("a", 450, 1, 2.0, JD_ZN), piece("b", 450, 2, 1.0, JD_ZN), piece("c", 430, 1, 1.0, JD_ZN)], [])
    assert data["errors"] == [{
        "material": JD_ZN, "code": "DEV_NOT_ALLOWED",
        "message": f"Envoi refusé : {JD_ZN} : JD : développé 430, 530 ou 600 seulement (reçu 450). "
                   "Autre développé : choisissez un autre type.",
    }]


def test_jd_only_invalid_dev_not_reported_as_empty() -> None:
    data = dump([piece("a", 450, 1, 2.0, JD_ZN)], [])
    assert [e["code"] for e in data["errors"]] == ["DEV_NOT_ALLOWED"]
    assert data["groups"] == []


@pytest.mark.parametrize("key", ["JD · ZORGLUB · 0.7 mm", "JD · ZN", "JD·ZN·0.7 mm", "FTO · GALVA · abc"])
@pytest.mark.parametrize("field", ["pieces", "coils", "cut_coils", "cut_chute_pieces"])
def test_unreadable_key_refused_never_500(field: str, key: str) -> None:
    """Clé illisible ou matière retirée d'une liste, dans n'importe quelle saisie : envoi refusé avec le nom."""
    ok = piece("ok", 430, 1, 2.0, "Zinc Naturel 0.7")
    bad_piece, bad_coil = piece("ko", 430, 1, 2.0, key), coil("ko", 1000, 1, 2.0, key)
    data = {
        "pieces": lambda: dump_cut([ok, bad_piece, bad_piece]),
        "coils": lambda: dump_cut([ok], coils=[bad_coil]),
        "cut_coils": lambda: dump_cut([ok], cut_coils=[bad_coil]),
        "cut_chute_pieces": lambda: dump_cut([ok], cut_chute_pieces=[bad_piece]),
    }[field]()
    assert data["errors"] == [{
        "material": key, "code": "UNKNOWN_MATERIAL",
        "message": f"Envoi refusé : matière inconnue : {key}. Choisissez le type, puis la matière.",
    }]


def test_historic_metal_in_pieces_refused() -> None:
    """Métal historique sans type de façonnage (Cuivre 0.60) : refus, comme avant."""
    data = dump([piece("a", 333, 1, 2.0, "Cuivre 0.60")], [])
    assert [(e["material"], e["code"]) for e in data["errors"]] == [("Cuivre 0.60", "UNKNOWN_MATERIAL")]


def test_coil_of_material_without_article_announced() -> None:
    """Bobine d'une matière sans code AR : les pièces partent, la bobine est annoncée à saisir à la main."""
    data = dump_cut([piece("a", 250, 1, 2.0, GALVA)], coils=[coil("1", 1000, 1, 2.0, GALVA)])
    assert data["errors"] == []
    assert data["warnings"] == [{
        "material": GALVA, "code": "NO_COIL_ARTICLE",
        "message": f"{GALVA} : pas de code AR. À saisir à la main dans D365 : bobine 1000 : 2 m.",
    }]
    [group] = data["groups"]
    assert (group["material"], group["has_pieces"], group["coils"], group["all_articles"]) == (GALVA, True, [], [])


def test_too_many_groups() -> None:
    keys = [f"FTO · {m} · {e}" for m in D365_FACONNAGE_MATIERES["FTO"][:8] for e in ("2.0 mm", "3.0 mm", "0.6 mm", "0.8 mm")]
    at_limit = dump([piece(str(i), 333, 1, 1.0, k) for i, k in enumerate(keys[:D365_MAX_GROUPS])], [])
    assert len(at_limit["groups"]) == 30 and at_limit["errors"] == []
    over = dump([piece(str(i), 333, 1, 1.0, k) for i, k in enumerate(keys[:D365_MAX_GROUPS + 1])], [])
    assert over["errors"] == [{
        "material": None, "code": "TOO_MANY_GROUPS",
        "message": "Envoi refusé : 31 matières différentes dans la commande (30 au plus).",
    }]


# --- Types de façonnage et découpe ----------------------------------------------------------

def test_cut_chute_found_in_attached_pieces() -> None:
    """Contrôle par métal : une chute Zinc Naturel 0.7 se retrouve dans des pièces JD ZN 0.7."""
    data = dump_cut(
        [piece("a", 530, 2, 3.0, JD_ZN)],
        cut_coils=[coil("cut-c-1", 0, 1, 3.0, "Zinc Naturel 0.7")],
        cut_chute_pieces=[piece("cut-p-1", 530, 1, 3.0, "Zinc Naturel 0.7")],
    )
    assert data["errors"] == [] and data["version"] == 3
    [jd] = data["groups"]
    assert filled(jd) == {"530": 6.0}  # les pièces prises en chute restent dans les DEV
    assert jd["material"] == JD_ZN and jd["chute_m"] == 3.0


def test_material_without_article_kept_apart_by_cut_check() -> None:
    chute = [piece("cut-p-1", 333, 1, 2.0, "Zinc Naturel 0.7")]
    galva, zinc = piece("g", 333, 1, 2.0, GALVA), piece("z", 333, 1, 2.0, "Zinc Naturel 0.7")
    assert dump_cut([galva, zinc], cut_chute_pieces=chute)["errors"] == []
    refused = dump_cut([galva], cut_chute_pieces=chute)
    assert [e["code"] for e in refused["errors"]] == ["CUT_PIECES_MISMATCH"]


def test_free_text_without_alias_is_refused_not_sent_as_zinc() -> None:
    """Texte libre qui ne rejoint aucune matière : envoi refusé, jamais un « ZN » silencieux."""
    result = build_d365_order(ORDER, [piece("p1", 300, 2, 1.5, "tôle bleue")], [])
    assert [(e.code, e.material) for e in result.errors] == [("UNKNOWN_MATERIAL", "tôle bleue")]
    assert result.groups == []


def test_known_alias_is_still_sent() -> None:
    result = build_d365_order(ORDER, [piece("p1", 300, 2, 1.5, "zinc noir 0.8")], [])
    assert result.errors == []
    assert [g.material for g in result.groups] == ["Zinc ATZ 0.8"]
