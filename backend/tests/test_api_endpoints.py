"""
Tests d'intégration de bout en bout pour les routes API FastAPI.
Spécification technique : Section 4 du Cahier des Charges.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.services.image_pipeline import encode_image_to_base64
from PIL import Image

client = TestClient(app)


def test_health_and_root() -> None:
    """Vérifie le point de santé et la page d'accueil."""
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "healthy"

    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert root_resp.json()["status"] == "online"


def test_api_auto_breakdown() -> None:
    """Test de la route /api/v1/optimizer/auto-breakdown."""
    payload = {
        "total_meters": 11.5,
        "current_pieces": [],
        "target_material": "Zinc Naturel 0.7",
    }
    resp = client.post("/api/v1/optimizer/auto-breakdown", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["requested_meters"] == 11.5
    assert len(data["alternatives"]) >= 1
    # Doit contenir l'option exacte de 2.3m
    assert any(alt["is_exact"] and alt["length"] == 2.3 for alt in data["alternatives"])


def test_api_calculate_nesting() -> None:
    """Test de la route /api/v1/optimizer/calculate."""
    payload = {
        "client_name": "Client Toiture SPRL",
        "chantier_ref": "Chantier Les Pins",
        "material": "Zinc Naturel 0.7",
        "pieces": [
            {
                "id": "p-1",
                "label": "Bavette d'égout",
                "dev": 250,
                "length": 2.0,
                "quantity": 4,
                "bends": 2,
                "material": "Zinc Naturel 0.7",
            }
        ],
        "available_mother_widths": [1000],
    }
    resp = client.post("/api/v1/optimizer/calculate", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["material_efficiency_rate"] == 100.0
    assert data["total_net_surface_m2"] == 2.00  # 4 * 0.25 * 2.0 = 2.00
    assert data["total_gross_surface_m2"] == 2.00  # 1 feuille de 1.00m * 2.0m = 2.00
    assert len(data["slits"]) == 1


def test_api_calculate_cut_positions_fields() -> None:
    """/calculate rend les cotes du plan imprimé (cut_positions, scrap_kind, scrap_reused_by_op_index)."""
    payload = {
        "material": "Zinc Naturel 0.7",
        "pieces": [
            {"id": "p-3", "label": "Bande", "dev": 333, "length": 3.0, "quantity": 2, "bends": 2,
             "material": "Zinc Naturel 0.7"},
        ],
        "available_mother_widths": [1000],
    }
    resp = client.post("/api/v1/optimizer/calculate", json=payload)
    assert resp.status_code == 200
    (slit,) = resp.json()["slits"]
    assert slit["cut_positions"] == [
        {"pass_number": 1, "piece_id": "p-3", "label": "Bande", "dev": 333, "length": 3.0,
         "x_start_mm": 0, "x_end_mm": 333},
        {"pass_number": 2, "piece_id": "p-3", "label": "Bande", "dev": 333, "length": 3.0,
         "x_start_mm": 333, "x_end_mm": 666},
    ]
    assert slit["cut_positions"][-1]["x_end_mm"] == slit["used_width"]
    assert slit["used_width"] + slit["scrap_width"] == slit["mother_width"]
    assert slit["scrap_kind"] == "RANGEE"
    assert slit["scrap_reused_by_op_index"] is None


# Réponses /calculate figées avec le code du commit 33ae929 (extrait par `git archive`, avant l'ajout
# des cotes du plan imprimé), sans order_id ni timestamp (heure du calcul).
# Rendement matière global (11/12/2026) : seuls ces 3 cas ont été régénérés ; leur rendement monte
# (ancien -> nouveau : 87,0 -> 90,9 ; 91,2 -> 91,7 ; 94,0 -> 95,7). Les 9 autres restent ceux de 33ae929.
REGENERATED_GLOBAL_YIELD = {"deux_matieres_alea_7": 87.0, "deux_matieres_alea_42": 91.2, "une_matiere_alea_3": 94.0}
NEW_SLIT_FIELDS = ("cut_positions", "scrap_kind", "scrap_reused_by_op_index", "reused_scrap_id", "kept_scrap_id")
FROZEN_CALCULATE: list[dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "calculate_33ae929.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("case", FROZEN_CALCULATE, ids=[c["name"] for c in FROZEN_CALCULATE])
def test_api_calculate_unchanged_except_new_fields(case: dict[str, Any]) -> None:
    """Non-régression pièces seules : hors champs ajoutés, la réponse est identique à l'octet près."""
    resp = client.post("/api/v1/optimizer/calculate", json=case["payload"])
    assert resp.status_code == 200
    data = resp.json()
    assert data.pop("lost_kept_scrap_ids") == []  # champ ajouté (chutes gardées)
    assert data.pop("manual_total_pieces") == 0  # champ ajouté (pièces hors découpe)
    data.pop("order_id")
    data.pop("timestamp")
    for slit in data["slits"]:
        for field in NEW_SLIT_FIELDS:
            slit.pop(field)
        assert slit.pop("dedicated_sheet") is False  # champ ajouté (feuille seule) : faux sans pièce marquée
    assert json.dumps(data, ensure_ascii=False) == json.dumps(case["response"], ensure_ascii=False)


def test_regenerated_cases_improve_yield() -> None:
    """Les 3 cas régénérés pour le rendement global font au moins aussi bien que l'ancien calcul."""
    yields = {c["name"]: c["response"]["material_efficiency_rate"] for c in FROZEN_CALCULATE}
    assert yields["deux_matieres_alea_7"] >= 90.9
    assert yields["deux_matieres_alea_42"] >= 91.7
    assert yields["une_matiere_alea_3"] >= 95.7
    for name, old_yield in REGENERATED_GLOBAL_YIELD.items():
        assert yields[name] >= old_yield


def test_frozen_calculate_covers_cases() -> None:
    """Le jeu figé couvre feuille neuve, reprise après tri, perte, chute rangée et tôle de 2000 mm."""
    slits = [s for c in FROZEN_CALCULATE for s in c["response"]["slits"]]
    assert len(FROZEN_CALCULATE) >= 12
    assert any(s["source_type"] == "REUSED_OFFCUT" and s["source_op_index"] == 3 for s in slits)
    assert any(s["mother_width"] == 2000 for s in slits)
    assert any(s["is_scrap_reusable"] for s in slits)
    assert any(s["scrap_width"] > 0 and not s["is_scrap_reusable"] for s in slits)


def test_api_calculate_empty_pieces_rejected() -> None:
    """Une liste de pièces vide doit être rejetée avec erreur 422 ou 400."""
    payload = {
        "client_name": "Client Comptoir",
        "chantier_ref": "Chantier Standard",
        "material": "Zinc Naturel 0.7",
        "pieces": [],
    }
    resp = client.post("/api/v1/optimizer/calculate", json=payload)
    assert resp.status_code in (400, 422)


def test_api_quick_encode() -> None:
    """Test de la route /api/v1/optimizer/quick-encode."""
    payload = {
        "raw_input": "175/8*3",
        "material": "Zinc Naturel 0.7",
        "length_unit": "m",
        "preset": "DEV_PIECE",
    }
    resp = client.post("/api/v1/optimizer/quick-encode", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["dev"] == 175
    assert data["quantity"] == 8
    assert data["unit_length_m"] == 3.0
    assert data["total_length_m"] == 24.0
    assert data["matched_bound"] == 175
    assert data["weight_net_kg"] == 21.17


def test_api_mobile_session_workflow() -> None:
    """Workflow complet de session mobile : création, upload, polling et reset."""
    # 1. Création de session
    create_resp = client.post("/api/v1/mobile/session")
    assert create_resp.status_code == 201
    s_data = create_resp.json()
    session_id = s_data["session_id"]
    assert session_id.startswith("FAC-")

    # 2. Polling initial : statut waiting
    status_resp = client.get(f"/api/v1/mobile/status/{session_id}")
    assert status_resp.status_code == 200
    assert status_resp.json()["status"] == "waiting"

    # 3. Upload smartphone
    upload_payload = {
        "session_id": session_id,
        "image_base64": "data:image/jpeg;base64,samplephoto123",
        "filename": "plan_toiture.jpg",
        "note": "Rive droite",
    }
    upload_resp = client.post("/api/v1/mobile/upload", json=upload_payload)
    assert upload_resp.status_code == 200

    # 4. Polling après upload : statut ready
    ready_resp = client.get(f"/api/v1/mobile/status/{session_id}")
    assert ready_resp.status_code == 200
    ready_data = ready_resp.json()
    assert ready_data["status"] == "ready"
    assert ready_data["filename"] == "plan_toiture.jpg"

    # 5. Reset de la session
    reset_resp = client.post(f"/api/v1/mobile/reset/{session_id}")
    assert reset_resp.status_code == 200
    assert client.get(f"/api/v1/mobile/status/{session_id}").json()["status"] == "waiting"


def test_api_ai_parse_document() -> None:
    """Test de la route /api/v1/ai/parse-document."""
    payload = {
        "file_base64": None,
        "manual_text": "8 bavettes de 3m",
        "standard_length": 2.0,
    }
    resp = client.post("/api/v1/ai/parse-document", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["pieces"]) >= 1
    assert data["pieces"][0]["quantity"] == 8
    assert data["pieces"][0]["length"] == 3.0


def test_api_ai_process_image() -> None:
    """Test du prétraitement d'image (rotation + contraste)."""
    img = Image.new("RGB", (100, 50), color=(150, 150, 150))
    b64 = encode_image_to_base64(img)

    payload = {
        "image_base64": b64,
        "rotation_deg": 90,
        "contrast_boost": 1.15,
    }
    resp = client.post("/api/v1/ai/process-image", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    # Rotation 90° : 100 x 50 devient 50 x 100
    assert data["width"] == 50
    assert data["height"] == 100
    assert data["data_uri"].startswith("data:image/jpeg;base64,")


# --- Matière par type de façonnage : routes du métal (découpe, bobines) -----------------------------

NO_METAL = "FTO · GALVA · 1.0 mm"


def _piece(id_: str, dev: int, length: float, qty: int, material: str) -> dict[str, Any]:
    return {"id": id_, "label": id_, "dev": dev, "length": length, "quantity": qty, "bends": 2, "material": material}


@pytest.mark.parametrize(
    ("path", "payload"),
    [
        ("/api/v1/optimizer/calculate", {"material": "Zinc Naturel 0.7", "pieces": [_piece("p", 250, 2.0, 1, NO_METAL)]}),
        ("/api/v1/optimizer/calculate", {"material": NO_METAL, "pieces": [_piece("p", 250, 2.0, 1, "Zinc Naturel 0.7")]}),
        (
            "/api/v1/optimizer/calculate",
            {"pieces": [_piece("p", 250, 2.0, 1, "Zinc Naturel 0.7")], "mother_widths_by_material": {NO_METAL: [1000]}},
        ),
        ("/api/v1/optimizer/coil-encode", {"width": "1000", "quantity": 1, "length": "2", "material": NO_METAL}),
        (
            "/api/v1/optimizer/coil-summary",
            {"entries": [{"id": "c", "width": 1000, "quantity": 1, "unit_length_m": 2.0, "material": NO_METAL}]},
        ),
        (
            "/api/v1/optimizer/coil-summary",
            {"cut_entries": [{"id": "c", "width": 1000, "quantity": 1, "unit_length_m": 2.0, "material": NO_METAL}]},
        ),
        ("/api/v1/optimizer/auto-breakdown", {"total_meters": 5.0, "target_material": NO_METAL}),
        (
            "/api/v1/optimizer/auto-breakdown",
            {"total_meters": 5.0, "current_pieces": [_piece("p", 250, 2.0, 1, NO_METAL)]},
        ),
    ],
)
def test_metal_routes_accept_material_without_article(path: str, payload: dict[str, Any]) -> None:
    """Matière sans code AR (GALVA) : découpe et bobines calculées sous sa propre clé, jamais en zinc."""
    resp = client.post(path, json=payload)
    assert resp.status_code == 200, resp.text


def test_calculate_unknown_key_refused() -> None:
    """Clé illisible ou hors liste : 422 avec un message, jamais 500 ni repli en zinc."""
    resp = client.post(
        "/api/v1/optimizer/calculate", json={"pieces": [_piece("p", 250, 2.0, 1, "JD · ZORGLUB · 0.7 mm")]}
    )
    assert resp.status_code == 422, resp.text
    assert isinstance(resp.json()["detail"], str)


def test_calculate_attached_key_shares_metal() -> None:
    """JD ZN 0.7 et Zinc Naturel 0.7 : un seul métal découpé, mêmes bobines."""
    payload = {
        "material": "Zinc Naturel 0.7",
        "pieces": [
            _piece("jd", 250, 2.0, 2, "JD · ZN · 0.7 mm"),
            _piece("fsm", 250, 2.0, 2, "Zinc Naturel 0.7"),
        ],
        "available_mother_widths": [1000],
    }
    resp = client.post("/api/v1/optimizer/calculate", json=payload)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert {s["material"] for s in data["slits"]} == {"Zinc Naturel 0.7"}
    assert [m["material"] for m in data["sheets_recap"]] == ["Zinc Naturel 0.7"]
    assert len(data["slits"]) == 1  # 4 bandes de 250 dans une seule feuille de 1000
    assert data["material_efficiency_rate"] == 100.0


def test_coil_routes_attached_key() -> None:
    resp = client.post(
        "/api/v1/optimizer/coil-encode",
        json={"width": "1000", "quantity": 1, "length": "2", "material": "JD · ZN · 0.7 mm"},
    )
    assert resp.status_code == 200 and resp.json()["material"] == "Zinc Naturel 0.7"
    resp = client.post(
        "/api/v1/optimizer/coil-summary",
        json={"entries": [{"id": "c", "width": 1000, "quantity": 1, "unit_length_m": 2.0, "material": "JD · ZN · 0.7 mm"}]},
    )
    assert resp.status_code == 200
    assert {r["material"] for r in resp.json()["rows"] if not r["is_empty"]} == {"Zinc Naturel 0.7"}
