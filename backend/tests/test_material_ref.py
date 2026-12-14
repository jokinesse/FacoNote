"""
Tests de la référence d'une matière par type de façonnage (material_ref) :
clé de groupe D365, rattachement au métal, épaisseur, bornes par type.
"""

import pytest

from app.core.constants import (
    D365_FACONNAGE_MATIERES,
    D365_MATIERE_LABELS,
    LEGACY_MATERIAL_FACONNAGE,
    OFFICIAL_MATERIALS,
    STANDARDIZED_MATERIALS,
    d365_epaisseur_label,
    resolve_material_spec,
)
from app.services.material_ref import (
    DevNotAllowedError,
    MaterialRef,
    UnknownMaterialError,
    bounds_for,
    matched_bound,
    metal_name,
    normalize_epaisseur,
    ref_from_choice,
    resolve_ref,
    to_metal,
)

# Table §2.3 du plan : matière actuelle -> (type, libellé D365, épaisseur)
LEGACY_REFS = {
    "Zinc Naturel 0.7": ("FSM", "ZN", "0.7 mm"),
    "Zinc Naturel 0.8": ("FSM", "ZN", "0.8 mm"),
    "Zinc ATZ 0.7": ("FSM", "ATZ", "0.7 mm"),
    "Zinc ATZ 0.8": ("FSM", "ATZ", "0.8 mm"),
    "Zinc Quartz 0.7": ("FSM", "QZ", "0.7 mm"),
    "Zinc Quartz 0.8": ("FSM", "QZ", "0.8 mm"),
    "Alu RAL 7016 0.7": ("FSMALU", "ALU 7016", "0.7 mm"),
    "Alu RAL 9010 0.7": ("FSMALU", "ALU 9010", "0.7 mm"),
    "Alu RAL 9005 0.7": ("FSMALU", "ALU PREFA 03 NOIR P10", "0.7 mm"),
    "Alu RAL 7039 0.7": ("FSMALU", "ALU PREFA 47 PATINA GRAU", "0.7 mm"),
    "Alu 1.5 Brut": ("FTO", "ALU BRUT 1.5", "1.5 mm"),
    "Zinc Pigmento Rouge 0.8": ("FSMSPEC", "PIGMENTO ROUGE", "0.8 mm"),
    "Zinc Perforée 1.0": ("FSMSPEC", "ZN PERFORE", "1.0 mm"),  # « 1.0 mm » : format Q2
}


def test_legacy_table_covers_the_13() -> None:
    assert set(LEGACY_REFS) == set(OFFICIAL_MATERIALS)
    for name, (faconnage, matiere, epaisseur) in LEGACY_REFS.items():
        assert LEGACY_MATERIAL_FACONNAGE[name] == faconnage
        assert D365_MATIERE_LABELS[name] == matiere
        assert d365_epaisseur_label(STANDARDIZED_MATERIALS[name].thickness_mm) == epaisseur


@pytest.mark.parametrize("name", OFFICIAL_MATERIALS)
def test_official_names(name: str) -> None:
    faconnage, matiere, epaisseur = LEGACY_REFS[name]
    expected = MaterialRef(key=name, faconnage=faconnage, matiere=matiere, epaisseur=epaisseur, official=name)
    assert resolve_ref(name) == expected
    # Choix du type par défaut : clé = nom officiel (canonique)
    assert ref_from_choice(faconnage, matiere, epaisseur) == expected


@pytest.mark.parametrize(
    ("text", "official"),
    [
        ("zinc noir 0.8", "Zinc ATZ 0.8"),
        ("Alu Quartz", "Alu RAL 7039 0.7"),
        ("Zinc Perforée 1", "Zinc Perforée 1.0"),
        ("alu", "Alu RAL 7016 0.7"),
    ],
)
def test_alias_resolves_to_official(text: str, official: str) -> None:
    ref = resolve_ref(text)
    assert ref.key == official and ref.official == official


@pytest.mark.parametrize("text", ["Cuivre 0.60", "Plomb 1.25"])
def test_historic_metal_without_type_is_unknown(text: str) -> None:
    with pytest.raises(UnknownMaterialError):
        resolve_ref(text)


def test_fsm_default_is_canonical() -> None:
    assert ref_from_choice("FSM", "ZN", "0.7 mm").key == "Zinc Naturel 0.7"
    assert ref_from_choice("FSM", "ZN", "0,7").key == "Zinc Naturel 0.7"


def test_fsm_thickness_one_is_written_with_decimal() -> None:
    """FSM « 1 » : case D365 « 1.0 mm » (format confirmé par Antoine)."""
    for text in ("1", "1 mm", "1,0"):
        assert ref_from_choice("FSM", "ATZ", text).key == "FSM · ATZ · 1.0 mm"


def test_fsm_new_thickness_has_no_metal() -> None:
    ref = ref_from_choice("FSM", "ZN", "1.0 mm")
    assert ref == MaterialRef(key="FSM · ZN · 1.0 mm", faconnage="FSM", matiere="ZN", epaisseur="1.0 mm", official=None)


@pytest.mark.parametrize(
    ("faconnage", "matiere", "epaisseur", "key", "official"),
    [
        ("JD", "ZN", "0.7 mm", "JD · ZN · 0.7 mm", "Zinc Naturel 0.7"),
        ("FTO", "ALU 7016", "0.7 mm", "FTO · ALU 7016 · 0.7 mm", "Alu RAL 7016 0.7"),
        ("FSMALU", "ALU 9005", "0.7 mm", "FSMALU · ALU 9005 · 0.7 mm", "Alu RAL 9005 0.7"),
        ("JD", "ZN", "1.0 mm", "JD · ZN · 1.0 mm", None),
        ("JD", "ZN+", "0.7 mm", "JD · ZN+ · 0.7 mm", None),
        ("JD", "PIGMENTO ROUGE", "0.8 mm", "JD · PIGMENTO ROUGE · 0.8 mm", "Zinc Pigmento Rouge 0.8"),
        ("FSMSPEC", "PIGMENTO + ROUGE", "0.8 mm", "FSMSPEC · PIGMENTO + ROUGE · 0.8 mm", None),
        ("FTO", "GALVA", "1.0 mm", "FTO · GALVA · 1.0 mm", None),
    ],
)
def test_attached_to_metal(faconnage: str, matiere: str, epaisseur: str, key: str, official: str | None) -> None:
    ref = ref_from_choice(faconnage, matiere, epaisseur)
    assert (ref.key, ref.faconnage, ref.matiere, ref.epaisseur, ref.official) == (
        key, faconnage, matiere, epaisseur, official,
    )
    # Clé reconstruite = elle-même
    assert resolve_ref(key) == ref


def test_fto_alu_brut_is_legacy() -> None:
    assert ref_from_choice("FTO", "ALU BRUT 1.5", "1.5 mm").key == "Alu 1.5 Brut"


def test_zn_perfore_line_q2() -> None:
    """Ligne ZN PERFORE à « 1.0 mm » (format de l'épaisseur, Q2)."""
    assert ref_from_choice("FSMSPEC", "ZN PERFORE", "1 mm").key == "Zinc Perforée 1.0"
    assert ref_from_choice("FSMSPEC", "ZN PERFORE", "0.8 mm").official is None


@pytest.mark.parametrize(
    ("faconnage", "matiere", "epaisseur"),
    [
        ("FSM", "ALU 7016", "0.7 mm"),  # matière hors liste du type
        ("FSM", "zn", "0.7 mm"),  # libellé exact seulement
        ("XYZ", "ZN", "0.7 mm"),  # type inconnu
        ("FSM", "ZN", ""),  # épaisseur vide
        ("FSM", "ZN", "abc"),
        ("FSM", "ZN", "0 · 7"),
        ("FSMSPEC", "ZN+", "2.5/4 mm"),  # texte non numérique hors des cases du type
    ],
)
def test_choice_refused(faconnage: str, matiere: str, epaisseur: str) -> None:
    with pytest.raises(ValueError):
        ref_from_choice(faconnage, matiere, epaisseur)


def test_fto_text_thickness_box() -> None:
    assert ref_from_choice("FTO", "GALVA", "2.5/4 mm").key == "FTO · GALVA · 2.5/4 mm"
    assert ref_from_choice("FTO", "GALVA", "2,5/4").epaisseur == "2.5/4 mm"


@pytest.mark.parametrize(
    "key",
    [
        "JD · ZORGLUB · 0.7 mm",  # matière inconnue (ou retirée d'une liste)
        "JD · ZN",  # clé illisible
        "JD · ZN · 0.7 mm · X",
        "QQ · ZN · 0.7 mm",
        "JD · ZN · abc",
    ],
)
def test_unknown_key(key: str) -> None:
    with pytest.raises(UnknownMaterialError):
        resolve_ref(key)


def test_non_canonical_key_resolves_to_canonical() -> None:
    """Deux clés ne visent jamais le même groupe D365 : la clé du type par défaut rend le nom officiel."""
    assert resolve_ref("FSM · ZN · 0.7 mm").key == "Zinc Naturel 0.7"
    assert resolve_ref("JD · ZN · 0,7").key == "JD · ZN · 0.7 mm"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0.7 mm", "0.7 mm"),
        ("0.7", "0.7 mm"),
        ("0,7", "0.7 mm"),
        (" 0 , 7  mm ", "0.7 mm"),
        ("0.70", "0.7 mm"),
        ("1", "1.0 mm"),
        ("1 mm", "1.0 mm"),
        ("1.00mm", "1.0 mm"),
        ("0,75", "0.75 mm"),
        ("10", "10.0 mm"),
        ("2.5", "2.5 mm"),
        ("0.7MM", "0.7 mm"),
    ],
)
def test_normalize_epaisseur(text: str, expected: str) -> None:
    assert normalize_epaisseur(text) == expected


@pytest.mark.parametrize(
    "text",
    ["", "   ", "mm", "0", "0 mm", "-1", "10.5", "11", "0.755", "abc", "2.5/4 mm", "0.7 · mm", "1" * 21, "0.7 cm"],
)
def test_normalize_epaisseur_refused(text: str) -> None:
    with pytest.raises(ValueError):
        normalize_epaisseur(text)


def test_bounds_for() -> None:
    assert len(bounds_for(resolve_ref("Zinc Naturel 0.7"))) == 19
    assert bounds_for(resolve_ref("JD · ZN · 0.7 mm")) == (430, 530, 600)
    assert bounds_for(resolve_ref("Zinc Perforée 1.0"))[-1] == 1200
    assert bounds_for(resolve_ref("Alu 1.5 Brut"))[-3:] == (1200, 1250, 1500)


@pytest.mark.parametrize(
    ("material", "dev", "bound"),
    [
        ("Zinc Naturel 0.7", 1150, 1100),
        ("Zinc Naturel 0.7", 95, 100),
        ("Zinc Perforée 1.0", 1150, 1200),
        ("Zinc Perforée 1.0", 1300, 1200),
        ("Alu 1.5 Brut", 1300, 1500),
        ("Alu 1.5 Brut", 1600, 1500),
        ("Alu 1.5 Brut", 1201, 1250),
        ("JD · ZN · 0.7 mm", 430, 430),
        ("JD · ZN · 0.7 mm", 530, 530),
        ("JD · ZN · 0.7 mm", 600, 600),
    ],
)
def test_matched_bound(material: str, dev: int, bound: int) -> None:
    assert matched_bound(resolve_ref(material), dev) == bound


@pytest.mark.parametrize("dev", [431, 450, 100, 700])
def test_matched_bound_jd_exact(dev: int) -> None:
    with pytest.raises(DevNotAllowedError) as err:
        matched_bound(resolve_ref("JD · ZN · 0.7 mm"), dev)
    assert str(err.value) == (
        f"JD : développé 430, 530 ou 600 seulement (reçu {dev}). Autre développé : choisissez un autre type."
    )


def test_lists_unchanged_by_refs() -> None:
    """Les listes D365 restent celles du brouillon (rien d'ajouté par les références)."""
    assert len(D365_FACONNAGE_MATIERES["JD"]) == 17


# --- Garde-fou : resolve_material_spec et métal d'une clé (B3) ------------------------------------

ALIASES = [
    "Zinc Noir ATZ 0.7", "Zinc Noir ATZ 0.8", "zinc noir 0.8", "Zinc Perforée 1", "Zinc Perforée 0.7",
    "Zinc Pigmento Rouge 0.7", "Alu 7016 gris bleu", "Alu 9005 Noir texturé 0.7", "Alu 9010 Blanc",
    "Alu Quartz", "alu", "brut", "Cuivre 0.60", "Plomb 1.25", "tôle bleue", "Zinc 0.70",
]


@pytest.mark.parametrize("text", [*OFFICIAL_MATERIALS, *ALIASES])
def test_resolve_material_spec_unchanged_without_key(text: str) -> None:
    """Les 13 noms et les alias actuels gardent leur fiche ; metal_name rend le même nom."""
    spec = resolve_material_spec(text)
    assert metal_name(text) == spec.name
    assert to_metal(text) == text  # texte hors clé : rendu tel quel, résolu ensuite comme avant
    if text in OFFICIAL_MATERIALS:
        assert spec.name == text


def test_resolve_material_spec_attached_key() -> None:
    assert resolve_material_spec("JD · ZN · 0.7 mm") == STANDARDIZED_MATERIALS["Zinc Naturel 0.7"]
    assert resolve_material_spec("FTO · ALU 7016 · 0.7 mm").name == "Alu RAL 7016 0.7"
    assert metal_name("JD · ZN · 0.7 mm") == "Zinc Naturel 0.7"
    assert to_metal("JD · ZN · 0.7 mm") == "Zinc Naturel 0.7"


@pytest.mark.parametrize("key", ["JD · ZORGLUB · 0.7 mm", "JD · ZN+"])
def test_resolve_material_spec_unknown_key_refused(key: str) -> None:
    """Plus de repli silencieux en Zinc Naturel pour une clé : ValueError."""
    with pytest.raises(ValueError):
        resolve_material_spec(key)
    with pytest.raises(ValueError):
        to_metal(key)


@pytest.mark.parametrize(
    ("key", "metal", "density", "widths"),
    [
        ("JD · ZN+ · 0.7 mm", "ZINC", 5.04, (600, 670, 750, 1000)),
        ("FSM · ZN · 1.0 mm", "ZINC", 7.2, (600, 670, 750, 1000)),
        ("FSMSPEC · AZENGAR + · 0.8 mm", "ZINC", 5.76, (600, 670, 750, 1000)),
        ("FSMALU · ALU 7037 · 0.7 mm", "ALUMINIUM", 1.89, (650, 1000)),
        ("FSMSPEC · CU · 0.6 mm", "CUIVRE", 5.38, (1000,)),
        ("FTO · GALVA · 1.0 mm", "ACIER", 7.85, (1000,)),
        ("FTO · INOX BRUT · 1.5 mm", "INOX", 11.85, (1000,)),
        ("FTO · BARDAGE · 1.0 mm", "INCONNU", 0, (1000,)),
        ("FTO · ALU LARME · 2.5/4 mm", "ALUMINIUM", 0, (650, 1000)),
    ],
)
def test_spec_of_material_without_article(key: str, metal: str, density: float, widths: tuple[int, ...]) -> None:
    """Matière sans code AR : sa propre fiche, sous sa clé. Métal ou épaisseur inconnus : poids nul au m²."""
    spec = resolve_material_spec(key)
    assert (spec.name, spec.metal_type, spec.surface_density_kg_m2) == (key, metal, density)
    assert spec.standard_mother_widths_mm == widths
    assert metal_name(key) == to_metal(key) == key
