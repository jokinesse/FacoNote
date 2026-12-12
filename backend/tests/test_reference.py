"""
Tests des données de référence : largeurs de bobines par matière (liste atelier
validée le 30/10/2026) et route /api/v1/optimizer/reference.
"""

from fastapi.testclient import TestClient

from app.core.constants import (
    D365_FACONNAGE_BOUNDS,
    D365_FACONNAGE_EPAISSEURS,
    D365_FACONNAGE_MATIERES,
    DEV_PIECE_BOUNDS,
    FACONNAGES,
    LEGACY_MATERIAL_FACONNAGE,
    OFFICIAL_MATERIALS,
    STANDARDIZED_MATERIALS,
    resolve_material_spec,
)
from app.main import app
from app.services.reference_service import build_reference, known_epaisseurs, official_materials_for_width

client = TestClient(app)

ZINC_WIDTHS = (600, 670, 750, 1000)
# 1100 : seulement en Zinc Naturel 0.8 (seule bobine 1100 dans D365, atelier 19/11/2026)
ZINC_NATUREL_08_WIDTHS = (600, 670, 750, 1000, 1100)

# Liste atelier validée : largeurs de bobines disponibles par matière
EXPECTED_WIDTHS: dict[str, tuple[int, ...]] = {
    "Zinc Naturel 0.7": ZINC_WIDTHS,
    "Zinc Naturel 0.8": ZINC_NATUREL_08_WIDTHS,
    "Zinc ATZ 0.7": ZINC_WIDTHS,
    "Zinc ATZ 0.8": ZINC_WIDTHS,
    "Zinc Quartz 0.7": ZINC_WIDTHS,
    "Zinc Quartz 0.8": ZINC_WIDTHS,
    "Zinc Pigmento Rouge 0.8": (670, 1000),
    "Zinc Perforée 1.0": (1000,),
    "Alu RAL 9005 0.7": (650, 1000),
    "Alu RAL 9010 0.7": (1000,),
    "Alu RAL 7016 0.7": (1000,),
    "Alu RAL 7039 0.7": (650, 1000),
    "Alu 1.5 Brut": (1000,),
}


def test_official_materials_have_validated_widths() -> None:
    assert set(EXPECTED_WIDTHS) == set(OFFICIAL_MATERIALS)
    for name, widths in EXPECTED_WIDTHS.items():
        assert STANDARDIZED_MATERIALS[name].standard_mother_widths_mm == widths, name


def test_aliases_follow_their_base_material() -> None:
    for alias, spec in STANDARDIZED_MATERIALS.items():
        if spec.name in EXPECTED_WIDTHS:
            assert spec.standard_mother_widths_mm == EXPECTED_WIDTHS[spec.name], alias
    assert resolve_material_spec("Alu 9010 Blanc").standard_mother_widths_mm == (1000,)


def test_materials_for_width() -> None:
    assert official_materials_for_width(650) == ["Alu RAL 9005 0.7", "Alu RAL 7039 0.7"]
    assert official_materials_for_width(1100) == ["Zinc Naturel 0.8"]
    assert official_materials_for_width(1200) == []


def test_build_reference() -> None:
    ref = build_reference()
    assert [m.name for m in ref.materials] == list(OFFICIAL_MATERIALS)
    assert ref.coil_widths_mm == [600, 650, 670, 750, 1000, 1100]
    brut = next(m for m in ref.materials if m.name == "Alu 1.5 Brut")
    assert brut.family == "ALU"
    assert brut.group == "Alu épaisseur 1.5"
    assert brut.surface_density_kg_m2 == 4.05
    quartz = next(m for m in ref.materials if m.name == "Zinc Quartz 0.7")
    assert quartz.group == "Zinc épaisseur 0.7"
    assert quartz.coil_widths_mm == list(ZINC_WIDTHS)


def test_api_reference() -> None:
    resp = client.get("/api/v1/optimizer/reference")
    assert resp.status_code == 200
    data = resp.json()
    assert data["coil_widths_mm"] == [600, 650, 670, 750, 1000, 1100]
    assert len(data["materials"]) == len(OFFICIAL_MATERIALS)
    assert len(data["piece_bounds_mm"]) == 19


def test_d365_labels() -> None:
    """Libellés D365 du type par défaut de chaque matière (atelier, puis Antoine le 2026-12-12)."""
    ref = {m.name: m for m in build_reference().materials}
    assert ref["Zinc Naturel 0.7"].d365_matiere == "ZN"
    assert ref["Zinc Naturel 0.8"].d365_matiere == "ZN"
    assert ref["Zinc ATZ 0.7"].d365_matiere == "ATZ"
    assert ref["Zinc Quartz 0.8"].d365_matiere == "QZ"
    assert ref["Alu RAL 7016 0.7"].d365_matiere == "ALU 7016"
    assert ref["Alu RAL 9010 0.7"].d365_matiere == "ALU 9010"
    assert ref["Alu RAL 9005 0.7"].d365_matiere == "ALU PREFA 03 NOIR P10"
    assert ref["Alu RAL 7039 0.7"].d365_matiere == "ALU PREFA 47 PATINA GRAU"
    assert ref["Alu 1.5 Brut"].d365_matiere == "ALU BRUT 1.5"
    assert ref["Zinc Pigmento Rouge 0.8"].d365_matiere == "PIGMENTO ROUGE"
    assert ref["Zinc Perforée 1.0"].d365_matiere == "ZN PERFORE"
    assert ref["Zinc ATZ 0.7"].d365_epaisseur == "0.7 mm"
    assert ref["Zinc Perforée 1.0"].d365_epaisseur == "1.0 mm"
    assert ref["Alu 1.5 Brut"].d365_epaisseur == "1.5 mm"


def test_reference_faconnages() -> None:
    """Types de façonnage dans l'ordre des boutons, valeurs = constantes."""
    data = client.get("/api/v1/optimizer/reference").json()
    assert [f["code"] for f in data["faconnages"]] == list(FACONNAGES)
    for f in data["faconnages"]:
        code = f["code"]
        assert f == {
            "code": code,
            "matieres": list(D365_FACONNAGE_MATIERES[code]),
            "epaisseurs": list(D365_FACONNAGE_EPAISSEURS[code]),
            "matiere_epaisseurs": known_epaisseurs(code),
            "bounds_mm": list(D365_FACONNAGE_BOUNDS[code]),
            "dev_exact": code == "JD",
        }


def test_reference_material_faconnage_and_existing_fields() -> None:
    data = client.get("/api/v1/optimizer/reference").json()
    assert set(data) == {"materials", "piece_bounds_mm", "coil_widths_mm", "scrap_widths_mm", "faconnages"}
    assert data["piece_bounds_mm"] == list(DEV_PIECE_BOUNDS)  # inchangé (19, FSM)
    for m in data["materials"]:
        assert m["faconnage"] == LEGACY_MATERIAL_FACONNAGE[m["name"]]
    assert set(data["materials"][0]) == {
        "name", "group", "finish", "family", "thickness_mm", "surface_density_kg_m2", "coil_widths_mm",
        "d365_matiere", "d365_epaisseur", "d365_coil_articles", "faconnage",
    }
