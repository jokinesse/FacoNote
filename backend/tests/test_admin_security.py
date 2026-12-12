"""
Tests unitaires et d'intégration des 5 piliers de sécurité Admin (Stress Lab).
"""

import os
from fastapi.testclient import TestClient
from app.core.admin_security import (
    ENV_VAR_NAME,
    HEAVY_ROUTE_LIMIT_PER_WINDOW,
    hash_admin_password,
    issue_admin_token,
    reset_security_state_for_tests,
    revoke_admin_token,
    verify_admin_password,
    verify_admin_token,
)
from app.main import app

client = TestClient(app)


def test_scrypt_hash_and_constant_time_verification() -> None:
    """Pilier 1 : Hachage scrypt salé irréversible et vérification en temps constant."""
    h1 = hash_admin_password("SuperSecretAtelier2026!")
    h2 = hash_admin_password("SuperSecretAtelier2026!")
    assert h1.startswith("scrypt$")
    # Deux sels aléatoires produisent deux empreintes distinctes
    assert h1 != h2
    assert verify_admin_password("SuperSecretAtelier2026!", h1) is True
    assert verify_admin_password("MauvaisMotDePasse", h1) is False


def test_ephemeral_token_and_revocation() -> None:
    """Pilier 2 : Jeton signé HMAC-SHA256 256 bits, expiration et révocation immédiate."""
    reset_security_state_for_tests()
    token, _ = issue_admin_token(ttl_sec=600)
    remaining = verify_admin_token(token)
    assert remaining is not None and remaining > 500

    # Falsification de la signature rejetée
    tampered = token[:-4] + "0000"
    assert verify_admin_token(tampered) is None

    # Révocation côté serveur
    assert revoke_admin_token(token) is True
    assert verify_admin_token(token) is None


def test_bruteforce_ip_lockout() -> None:
    """Pilier 3 : Blocage IP pendant 15 min après 5 tentatives échouées."""
    reset_security_state_for_tests()
    os.environ[ENV_VAR_NAME] = hash_admin_password("AtelierAdmin#2026")

    for attempt in range(1, 5):
        resp = client.post("/api/v1/admin/login", json={"password": "wrong-password"})
        assert resp.status_code == 401
        assert f"{5 - attempt} essai(s) restant(s)" in resp.json()["detail"]

    # 5e échec -> déclenche le verrouillage HTTP 429
    resp5 = client.post("/api/v1/admin/login", json={"password": "wrong-password"})
    assert resp5.status_code == 429

    # Même avec le bon mot de passe, l'IP bannie reste rejetée en 429
    resp_locked = client.post("/api/v1/admin/login", json={"password": "AtelierAdmin#2026"})
    assert resp_locked.status_code == 429
    reset_security_state_for_tests()


def test_load_firewall_blocks_unauthenticated_flood_and_allows_admin() -> None:
    """Pilier 4 : Pare-feu de charge bloque les rafales sans jeton et débloque l'Admin."""
    reset_security_state_for_tests()
    os.environ[ENV_VAR_NAME] = hash_admin_password("AtelierAdmin#2026")

    payload = {
        "client_name": "Test Firewall",
        "chantier_ref": "Chantier",
        "material": "Zinc Naturel 0.7",
        "pieces": [
            {
                "id": "p-1",
                "label": "Bavette",
                "dev": 250,
                "length": 2.0,
                "quantity": 2,
                "bends": 2,
                "material": "Zinc Naturel 0.7",
            }
        ],
        "available_mother_widths": [1000],
    }

    # Sans jeton : les 40 premières passent, la 41e est bloquée en HTTP 429
    for _ in range(HEAVY_ROUTE_LIMIT_PER_WINDOW):
        r = client.post("/api/v1/optimizer/calculate", json=payload)
        assert r.status_code == 200

    blocked = client.post("/api/v1/optimizer/calculate", json=payload)
    assert blocked.status_code == 429

    # Connexion Admin -> obtient X-Admin-Token -> le pare-feu laisse passer immédiatement
    login_resp = client.post("/api/v1/admin/login", json={"password": "AtelierAdmin#2026"})
    assert login_resp.status_code == 200
    token = login_resp.json()["token"]

    unlocked = client.post(
        "/api/v1/optimizer/calculate",
        json=payload,
        headers={"X-Admin-Token": token},
    )
    assert unlocked.status_code == 200
    reset_security_state_for_tests()


def test_ai_quota_per_ip_and_per_day() -> None:
    """Quota IA : 20 appels par IP et par 10 min, plafond global par jour, refus non décomptés."""
    from app.core import admin_security as sec

    reset_security_state_for_tests()
    path = "/api/v1/ai/parse-document"
    for _ in range(sec.AI_LIMIT_PER_IP):
        assert sec.check_rate_limit("10.0.0.1", path, None)[0] is True
    allowed, retry_after = sec.check_rate_limit("10.0.0.1", path, None)
    assert allowed is False and retry_after > 0
    # Une autre IP n'est pas touchée par le blocage de la première
    assert sec.check_rate_limit("10.0.0.2", path, None)[0] is True

    reset_security_state_for_tests()
    original = sec.AI_LIMIT_PER_DAY
    sec.AI_LIMIT_PER_DAY = 3
    try:
        for i in range(3):
            assert sec.check_rate_limit(f"10.1.0.{i}", path, None)[0] is True
        assert sec.check_rate_limit("10.1.0.99", path, None)[0] is False
    finally:
        sec.AI_LIMIT_PER_DAY = original
        reset_security_state_for_tests()


def test_rate_buckets_are_pruned() -> None:
    """Les compteurs inactifs sont purgés quand ils deviennent trop nombreux."""
    from app.core import admin_security as sec

    reset_security_state_for_tests()
    original = sec.MAX_RATE_KEYS
    sec.MAX_RATE_KEYS = 5
    try:
        with sec._SECURITY_LOCK:
            for i in range(10):
                sec._RATE_BUCKETS[(f"10.2.0.{i}", "light")] = [0.0]
        sec.check_rate_limit("10.2.1.1", "/api/v1/optimizer/materials", None)
        assert len(sec._RATE_BUCKETS) <= 2
    finally:
        sec.MAX_RATE_KEYS = original
        reset_security_state_for_tests()


def test_calculate_rejects_too_many_pieces() -> None:
    """Le calcul refuse une liste de pièces au-delà du plafond (422)."""
    from app.models.optimizer import MAX_PIECES_PER_REQUEST

    reset_security_state_for_tests()
    piece = {"id": "p", "label": "Bavette", "dev": 250, "length": 2.0, "quantity": 1, "bends": 2}
    payload = {"pieces": [dict(piece, id=f"p-{i}") for i in range(MAX_PIECES_PER_REQUEST + 1)]}
    r = client.post("/api/v1/optimizer/calculate", json=payload)
    assert r.status_code == 422


def test_piece_lines_cap_is_200() -> None:
    """Plafond de lignes : 200 (une commande réelle en a au plus 50)."""
    from app.models.optimizer import MAX_PIECES_PER_REQUEST

    assert MAX_PIECES_PER_REQUEST == 200


def _quantity_payload(quantities: list[int]) -> dict[str, list[dict[str, object]]]:
    piece = {"label": "Bavette", "dev": 250, "length": 2.0, "bends": 2}
    return {"pieces": [dict(piece, id=f"p-{i}", quantity=q) for i, q in enumerate(quantities)]}


def test_calculate_rejects_total_quantity_above_cap() -> None:
    """Le calcul refuse une somme des quantités au-delà du plafond (422, message en français)."""
    from app.models.optimizer import MAX_TOTAL_QUANTITY_PER_REQUEST

    assert MAX_TOTAL_QUANTITY_PER_REQUEST == 5000
    reset_security_state_for_tests()
    r = client.post("/api/v1/optimizer/calculate", json=_quantity_payload([1000] * 5 + [1]))
    assert r.status_code == 422
    msg = r.json()["detail"][0]["msg"]
    assert msg == "Trop de pièces pour un seul calcul : 5001 (5000 au plus). Partagez la commande."


def test_calculate_accepts_total_quantity_at_cap() -> None:
    """Exactement 5000 pièces : accepté."""
    reset_security_state_for_tests()
    r = client.post("/api/v1/optimizer/calculate", json=_quantity_payload([1000] * 5))
    assert r.status_code == 200


def test_calculate_accepts_one_line_above_1000() -> None:
    """Une ligne peut dépasser 1000 pièces : seul le total de 5000 compte."""
    reset_security_state_for_tests()
    r = client.post("/api/v1/optimizer/calculate", json=_quantity_payload([5000]))
    assert r.status_code == 200


def test_calculate_rejects_one_line_above_total_cap_in_french() -> None:
    """Une ligne de 6000 (permise en ①) : refus par le plafond total, message en français."""
    reset_security_state_for_tests()
    r = client.post("/api/v1/optimizer/calculate", json=_quantity_payload([6000]))
    assert r.status_code == 422
    assert r.json()["detail"][0]["msg"].startswith("Trop de pièces pour un seul calcul : 6000")


def test_auto_breakdown_has_no_total_cap() -> None:
    """L'auto-métrage de ① reçoit les bornes de toute la commande : pas de plafond total."""
    reset_security_state_for_tests()
    entries = _quantity_payload([3000] * 4)["pieces"]
    r = client.post(
        "/api/v1/optimizer/auto-breakdown",
        json={"total_meters": 10.0, "current_pieces": entries},
    )
    assert r.status_code == 200


def test_rate_limit_covers_every_api_route() -> None:
    """Pare-feu unifié : toute route /api/ est limitée par IP sans jeton, et levée avec un jeton valide."""
    from app.core import admin_security as sec

    reset_security_state_for_tests()
    os.environ[ENV_VAR_NAME] = hash_admin_password("AtelierAdmin#2026")
    try:
        for path, limit in (
            ("/api/health", sec.LIGHT_ROUTE_LIMIT_PER_WINDOW),
            ("/api/v1/admin/status", sec.LIGHT_ROUTE_LIMIT_PER_WINDOW),
            ("/api/v1/mobile/upload", sec.HEAVY_ROUTE_LIMIT_PER_WINDOW),
            ("/api/v1/optimizer/calculate", sec.HEAVY_ROUTE_LIMIT_PER_WINDOW),
        ):
            reset_security_state_for_tests()
            for _ in range(limit):
                assert sec.check_rate_limit("10.3.0.1", path, None)[0] is True, path
            assert sec.check_rate_limit("10.3.0.1", path, None)[0] is False, path
            assert sec.check_rate_limit("10.3.0.1", path, "faux-jeton")[0] is False, path
            token, _ = issue_admin_token()
            assert sec.check_rate_limit("10.3.0.1", path, token)[0] is True, path
        # Hors de /api/ : pas de limite côté backend
        reset_security_state_for_tests()
        for _ in range(sec.LIGHT_ROUTE_LIMIT_PER_WINDOW + 1):
            assert sec.check_rate_limit("10.3.0.1", "/docs", None)[0] is True
    finally:
        reset_security_state_for_tests()


def test_health_flood_blocked_without_token_and_open_with_token() -> None:
    """Bout en bout : /api/health répond 429 après la rafale, puis 200 avec le jeton admin."""
    from app.core import admin_security as sec

    reset_security_state_for_tests()
    os.environ[ENV_VAR_NAME] = hash_admin_password("AtelierAdmin#2026")
    try:
        for _ in range(sec.LIGHT_ROUTE_LIMIT_PER_WINDOW):
            assert client.get("/api/health").status_code == 200
        assert client.get("/api/health").status_code == 429
        token, _ = issue_admin_token()
        assert client.get("/api/health", headers={"X-Admin-Token": token}).status_code == 200
    finally:
        reset_security_state_for_tests()
