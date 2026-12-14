"""
Choix d'un autre code AR pour une bobine (plusieurs fournisseurs pour une même matière et largeur) :
- contrôle des tables de codes de constants.py, avec un message pour la personne qui ajoute un code ;
- coil-summary : code retenu, codes possibles, erreur si le choix est inconnu ;
- d365-order : code retenu, quantité en kilos selon ce code, all_articles complet ;
- sans choix : d365-order identique à la capture d'avant (versions 1, 2 et 3).
Les codes AR9999xxxx sont factices : ajoutés le temps d'un test, jamais dans les constantes.
"""

import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.admin_security import reset_security_state_for_tests
from app.core.constants import (
    D365_COIL_ARTICLE_LABELS,
    D365_COIL_ARTICLES,
    D365_COIL_ARTICLES_AUTRES,
    D365_COIL_ARTICLES_KG,
    D365_SHEET_ARTICLES,
    OFFICIAL_MATERIALS,
)
from app.main import app

client = TestClient(app)
ORDER = "CC26000236736"
ZN7 = "Zinc Naturel 0.7"
ALU = "Alu RAL 7039 0.7"
DEFAULT = "AR00002875"  # ZN7, 1000
OTHER = "AR99990001"
OTHER_2 = "AR99990002"
# Table telle qu'écrite dans constants.py : pendant les tests, conftest.py la vide
REAL_OTHERS = copy.deepcopy(D365_COIL_ARTICLES_AUTRES)
MAX_CODES_PER_MATERIAL = 20  # plafond de l'extension pour all_articles


def post(route: str, body: dict[str, Any], status: int = 200) -> Any:
    reset_security_state_for_tests()
    resp = client.post(f"/api/v1/optimizer/{route}", json=body)
    assert resp.status_code == status, resp.text
    return resp.json()


def coil(width: int, length: float = 2.0, material: str = ZN7, id_: str = "1") -> dict[str, Any]:
    return {"id": id_, "width": width, "quantity": 1, "unit_length_m": length, "material": material}


def choice(article: str, width: int = 1000, material: str = ZN7) -> dict[str, Any]:
    return {"material": material, "width": width, "article": article}


def order(coils: list[dict[str, Any]], choices: list[dict[str, Any]], **extra: Any) -> Any:
    return post("d365-order", {"order_number": ORDER, "coils": coils, "coil_articles": choices, **extra})


def summary_row(coils: list[dict[str, Any]], choices: list[dict[str, Any]], **extra: Any) -> Any:
    data = post("coil-summary", {"entries": coils, "coil_articles": choices, **extra})
    return next(r for r in data["rows"] if not r["is_empty"])


@pytest.fixture
def others(monkeypatch: pytest.MonkeyPatch) -> None:
    """Codes factices mis dans le dictionnaire lui-même : vus par tous les modules qui l'importent."""
    monkeypatch.setitem(D365_COIL_ARTICLES_AUTRES[ZN7], 1000, (OTHER, OTHER_2))
    monkeypatch.setitem(D365_COIL_ARTICLES_AUTRES[ALU], 650, ("AR99990003",))


# --- Tables de constants.py ------------------------------------------------------------------


def table_problems(others_table: dict[str, dict[int, tuple[str, ...]]]) -> list[str]:
    """Erreurs des tables de codes AR, une phrase par erreur. Vide = tables correctes."""
    problems: list[str] = []
    places: dict[str, str] = {code: f"{m} (feuilles)" for m, code in D365_SHEET_ARTICLES.items()}

    def add(code: str, where: str) -> None:
        if not re.fullmatch(r"AR[0-9]{8}", code):
            problems.append(f"{where} : « {code} » n'est pas un code valide. Il faut AR suivi de 8 chiffres.")
        if code in places:
            problems.append(f"{where} : le code {code} est déjà utilisé pour {places[code]}. Un code ne sert qu'une fois.")
        places.setdefault(code, where)

    for material, widths in D365_COIL_ARTICLES.items():
        for width, code in widths.items():
            add(code, f"{material}, largeur {width}")
    for material, other_widths in others_table.items():
        if material not in OFFICIAL_MATERIALS:
            problems.append(f"D365_COIL_ARTICLES_AUTRES : « {material} » n'est pas une matière officielle.")
        for width, codes in other_widths.items():
            where = f"{material}, largeur {width}"
            if not isinstance(codes, tuple):
                problems.append(f'{where} : il manque une virgule après le code. Écrire ("AR12345678",).')
                continue
            if codes and width not in D365_COIL_ARTICLES.get(material, {}):
                problems.append(f"{where} : pas de code par défaut. Ajoutez-le d'abord dans D365_COIL_ARTICLES.")
            for code in codes:
                add(code, where)
        count = len(D365_COIL_ARTICLES.get(material, {})) + sum(
            len(codes) for codes in other_widths.values() if isinstance(codes, tuple)
        )
        if count > MAX_CODES_PER_MATERIAL:
            problems.append(
                f"{material} : {count} codes en tout, l'extension en accepte {MAX_CODES_PER_MATERIAL} au plus."
            )
    for name, listed in (
        ("D365_COIL_ARTICLE_LABELS", set(D365_COIL_ARTICLE_LABELS)), ("D365_COIL_ARTICLES_KG", D365_COIL_ARTICLES_KG),
    ):
        for code in sorted(listed - set(places)):
            problems.append(f"{name} : le code {code} n'est dans aucune table de bobines.")
    return problems


def test_tables_are_valid() -> None:
    problems = table_problems(REAL_OTHERS)
    assert not problems, "Codes AR à corriger dans constants.py :\n- " + "\n- ".join(problems)


@pytest.mark.parametrize(
    ("material", "width", "codes", "expected"),
    [
        (ZN7, 1000, ("AR-2953",), "« AR-2953 » n'est pas un code valide"),
        (ZN7, 1000, ("AR00002953",), "déjà utilisé pour Zinc ATZ 0.8, largeur 1000"),
        (ZN7, 1000, (OTHER, OTHER), "déjà utilisé pour Zinc Naturel 0.7, largeur 1000"),
        (ZN7, 1000, ("AR00089875",), "déjà utilisé pour Zinc Perforée 1.0 (feuilles)"),
        (ZN7, 1000, OTHER, "il manque une virgule"),
        (ZN7, 1100, (OTHER,), "pas de code par défaut"),
        (ZN7, 1000, tuple(f"AR9999{i:04d}" for i in range(17)), "21 codes en tout"),
    ],
)
def test_table_mistakes_are_explained(
    monkeypatch: pytest.MonkeyPatch, material: str, width: int, codes: Any, expected: str
) -> None:
    monkeypatch.setitem(D365_COIL_ARTICLES_AUTRES[material], width, codes)
    assert any(expected in problem for problem in table_problems(D365_COIL_ARTICLES_AUTRES))


def test_table_unknown_material_and_unused_label_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(D365_COIL_ARTICLES_AUTRES, "Zinc naturel", {})
    monkeypatch.setitem(D365_COIL_ARTICLE_LABELS, OTHER, "VM")
    problems = table_problems(D365_COIL_ARTICLES_AUTRES)
    assert any("« Zinc naturel » n'est pas une matière officielle" in p for p in problems)
    assert any(f"le code {OTHER} n'est dans aucune table" in p for p in problems)


def test_table_twenty_codes_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(D365_COIL_ARTICLES_AUTRES[ZN7], 1000, tuple(f"AR9999{i:04d}" for i in range(16)))
    assert not any("codes en tout" in p for p in table_problems(D365_COIL_ARTICLES_AUTRES))


def test_other_codes_have_a_slot_for_each_default() -> None:
    """Un emplacement par code par défaut : il n'y a que le code à écrire."""
    for material, widths in D365_COIL_ARTICLES.items():
        missing = set(widths) - set(REAL_OTHERS.get(material, {}))
        assert not missing, f"D365_COIL_ARTICLES_AUTRES : ajoutez {material}, largeurs {sorted(missing)} (vide : ())."


def test_confirmed_suppliers() -> None:
    assert D365_COIL_ARTICLE_LABELS[DEFAULT] == "EN"
    for material, widths in ((ZN7, (750, 670, 600)), ("Zinc Naturel 0.8", (1100, 1000, 750, 670, 600))):
        for width in widths:
            assert D365_COIL_ARTICLE_LABELS[D365_COIL_ARTICLES[material][width]] == "VM"


# --- coil-summary ----------------------------------------------------------------------------


def test_summary_default_first_then_others(others: None) -> None:
    row = summary_row([coil(1000)], [])
    assert row["d365_article"] == DEFAULT
    assert row["d365_articles"] == [
        {"article": DEFAULT, "label": "EN", "is_default": True},
        {"article": OTHER, "label": None, "is_default": False},
        {"article": OTHER_2, "label": None, "is_default": False},
    ]
    assert row["d365_article_error"] is None


def test_summary_without_code_or_empty_row() -> None:
    data = post("coil-summary", {"entries": [coil(800, material="Zinc ATZ 0.8")]})
    for row in data["rows"]:  # 800 sans code AR, et les largeurs standard vides
        assert (row["d365_article"], row["d365_articles"], row["d365_article_error"]) == (None, [], None)


@pytest.mark.parametrize("article", [OTHER, DEFAULT])
def test_summary_choice_kept(others: None, article: str) -> None:
    row = summary_row([coil(1000)], [choice(article)])
    assert (row["d365_article"], row["d365_article_error"]) == (article, None)


def test_summary_choice_on_cut_entries(others: None) -> None:
    body = {"entries": [], "cut_entries": [coil(1000)], "coil_articles": [choice(OTHER)]}
    data = post("coil-summary", body)
    assert [r["d365_article"] for r in data["rows"] if not r["is_empty"]] == [OTHER]
    assert data["d365_coils_to_send"] == 1


def test_summary_unknown_choice(others: None) -> None:
    body = {"entries": [coil(1000)], "coil_articles": [choice("AR99999999")]}
    data = post("coil-summary", body)
    row = next(r for r in data["rows"] if not r["is_empty"])
    assert row["d365_article"] is None
    assert row["d365_article_error"] == (
        "Zinc Naturel 0.7 : code AR99999999 inconnu pour la bobine 1000. Choisissez un code de la liste."
    )
    assert [a["article"] for a in row["d365_articles"]] == [DEFAULT, OTHER, OTHER_2]
    assert data["d365_coils_to_send"] == 0


def test_summary_unreadable_choice_material() -> None:
    body = {"entries": [coil(1000)], "coil_articles": [choice(DEFAULT, material="Matière X")]}
    assert "Matière X" in post("coil-summary", body, 422)["detail"]


# --- d365-order ------------------------------------------------------------------------------


def test_order_uses_choice_for_entered_and_cut_coils(others: None) -> None:
    data = order([coil(1000, 2.0)], [choice(OTHER)], cut_coils=[coil(1000, 3.0, id_="cut-s-1"), coil(670, 1.0)])
    assert data["errors"] == []
    group = data["groups"][0]
    assert [(c["width_mm"], c["article"], c["quantity_m"]) for c in group["coils"]] == [
        (670, "AR00002896", 1.0), (1000, OTHER, 5.0),
    ]
    assert group["all_articles"] == sorted([*D365_COIL_ARTICLES[ZN7].values(), OTHER, OTHER_2])


def test_order_choice_on_cut_coils_alone(others: None) -> None:
    data = order([], [choice(OTHER)], cut_coils=[coil(1000)])
    assert [c["article"] for c in data["groups"][0]["coils"]] == [OTHER]


def test_order_default_kept_without_choice(others: None) -> None:
    data = order([coil(1000)], [])
    assert [c["article"] for c in data["groups"][0]["coils"]] == [DEFAULT]


@pytest.mark.parametrize("alias", ["Alu Quartz", "FSMALU · ALU PREFA 47 PATINA GRAU · 0.7 mm"])
def test_choice_material_alias(others: None, alias: str) -> None:
    """Alias ou clé de groupe : ramené à la matière officielle, comme une saisie."""
    picked = [choice("AR99990003", 650, alias)]
    assert summary_row([coil(650, material=ALU)], picked)["d365_article"] == "AR99990003"
    assert order([coil(650, material=ALU)], picked)["groups"][0]["coils"][0]["article"] == "AR99990003"


def test_kilos_follow_the_chosen_code(others: None, monkeypatch: pytest.MonkeyPatch) -> None:
    entry = [coil(650, 5.0, ALU)]
    by_default = order(entry, [])["groups"][0]["coils"][0]
    picked = order(entry, [choice("AR99990003", 650, ALU)])["groups"][0]["coils"][0]
    assert by_default["quantity_kg"] > 0
    assert picked["quantity_kg"] is None  # l'autre code se saisit en mètres
    monkeypatch.setattr("app.services.d365_order.D365_COIL_ARTICLES_KG", frozenset({"AR99990003"}))
    assert order(entry, [])["groups"][0]["coils"][0]["quantity_kg"] is None
    in_kg = order(entry, [choice("AR99990003", 650, ALU)])["groups"][0]["coils"][0]
    assert in_kg["quantity_kg"] == by_default["quantity_kg"]


def test_order_unknown_choice_refused(others: None) -> None:
    data = order([coil(1000)], [choice("AR99999999")])
    assert data["errors"] == [{
        "material": ZN7, "code": "UNKNOWN_COIL_ARTICLE",
        "message": "Envoi refusé : Zinc Naturel 0.7 : code AR99999999 inconnu pour la bobine 1000. "
                   "Choisissez un code de la liste.",
    }]
    assert not any(g["coils"] for g in data["groups"])  # jamais le code par défaut à la place


@pytest.mark.parametrize("article", ["AR00002891", "AR00002872"])
def test_code_of_another_width_or_material_refused(article: str) -> None:
    assert [e["code"] for e in order([coil(1000)], [choice(article)])["errors"]] == ["UNKNOWN_COIL_ARTICLE"]


def test_choice_where_no_code_exists_refused() -> None:
    data = order([coil(800, material="Zinc ATZ 0.8")], [choice(OTHER, 800, "Zinc ATZ 0.8")])
    assert [e["code"] for e in data["errors"]] == ["UNKNOWN_COIL_ARTICLE"]


def test_contradictory_choices_refused(others: None) -> None:
    picked = [choice("AR00131334", 650, ALU), choice("AR99990003", 650, "Alu Quartz")]
    data = order([coil(650, material=ALU)], picked)
    assert [(e["code"], e["message"]) for e in data["errors"]] == [(
        "UNKNOWN_COIL_ARTICLE",
        "Envoi refusé : Alu RAL 7039 0.7 : plusieurs codes choisis pour la bobine 650 "
        "(AR00131334, AR99990003). Gardez-en un seul.",
    )]
    row = summary_row([coil(650, material=ALU)], picked)
    assert row["d365_article"] is None and "plusieurs codes" in row["d365_article_error"]


def test_same_choice_twice_accepted(others: None) -> None:
    data = order([coil(1000)], [choice(OTHER), choice(OTHER)])
    assert data["errors"] == [] and data["groups"][0]["coils"][0]["article"] == OTHER


def test_choice_for_absent_width_ignored(others: None) -> None:
    unused = [choice("AR99999999", 750), choice(OTHER, 1000, "Zinc ATZ 0.8")]
    assert order([coil(1000)], unused) == order([coil(1000)], [])


def test_order_unreadable_choice_material_refused() -> None:
    data = order([coil(1000)], [choice(DEFAULT, material="Matière X")])
    assert [(e["code"], e["material"]) for e in data["errors"]] == [("UNKNOWN_MATERIAL", "Matière X")]


# --- Non-régression : rien de nouveau dans le message sans choix -----------------------------

BASE = json.loads((Path(__file__).parent / "fixtures" / "d365_order_base_7ca2700.json").read_text(encoding="utf-8"))


def test_base_has_the_three_versions() -> None:
    assert {case["response"]["version"] for case in BASE} == {1, 2, 3}


@pytest.mark.parametrize("extra", [{}, {"coil_articles": []}], ids=["sans champ", "champ vide"])
@pytest.mark.parametrize("case", BASE, ids=lambda c: c["name"])
def test_order_without_choice_same_as_base(case: dict[str, Any], extra: dict[str, Any]) -> None:
    """
    Capture faite avant l'ajout du choix : même texte JSON, ordre des clés compris.
    Cas v3 repris depuis : bobines Zinc Naturel 0.7 dans le groupe des pièces JD ZN 0.7 (une seule ligne).
    """
    data = post("d365-order", {**case["request"], **extra})
    assert json.dumps(data, ensure_ascii=False) == json.dumps(case["response"], ensure_ascii=False)


def test_pieces_only_ignores_choices(others: None) -> None:
    case = next(c for c in BASE if c["response"]["version"] == 1)
    picked = [choice(OTHER), choice(DEFAULT, material="Matière X")]
    assert post("d365-order", {**case["request"], "coil_articles": picked}) == case["response"]
