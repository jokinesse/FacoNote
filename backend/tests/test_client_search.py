"""
Recherche client du mode admin : service (fautes, sons, alias) et route protégée.
Toutes les données sont inventées (aucun vrai client dans le dépôt).
"""

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.admin_security import issue_admin_token, reset_security_state_for_tests
from app.main import app
from app.services import client_search
from app.services.client_search import normaliser, score, search

CLIENTS = {
    "clients": [
        {"alias": "Dupond", "autres": ["Dupont toitures"], "nom": "Toitures Dupond SRL"},
        {"alias": "", "autres": ["Bardage Lemaire"], "nom": "Lemaire et Fils SA"},
        {"alias": "Kiki", "autres": [], "nom": "Couvertures Philippart SPRL"},
        {"alias": "", "autres": [], "nom": "Zinguerie Vanderbeke SC"},
        {"alias": "Atelier Nord", "autres": ["ANB"], "nom": "Atelier du Nord Bardages SRL"},
    ]
}

URL = "/api/v1/admin/clients/search"
http = TestClient(app)


@pytest.fixture
def clients_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "clients.json"
    path.write_text(json.dumps(CLIENTS), encoding="utf-8")
    monkeypatch.setenv("FACONOTE_CLIENTS_PATH", str(path))
    return path


def _noms(query: str) -> list[str]:
    return [r.nom for r in search(query).results]


def test_formes_juridiques_ignorees() -> None:
    assert normaliser("Toitures Dupond SRL") == ["TOITURES", "DUPOND"]
    assert score("Toitures Dupond SRL", "toitures dupond") == 1.0
    # Requête faite seulement de formes : gardée telle quelle
    assert normaliser("SRL") == ["SRL"]


def test_faute_et_phonetique(clients_file: Path) -> None:
    assert _noms("dupon")[0] == "Toitures Dupond SRL"
    assert _noms("filipar")[0] == "Couvertures Philippart SPRL"
    assert _noms("vanderbeek")[0] == "Zinguerie Vanderbeke SC"


def test_alias_et_autres_ecritures(clients_file: Path) -> None:
    res = search("kiki")
    assert res.results[0].nom == "Couvertures Philippart SPRL"
    assert res.results[0].alias == "Kiki"
    assert res.results[0].score == 100
    assert _noms("bardage lemer")[0] == "Lemaire et Fils SA"
    assert _noms("anb")[0] == "Atelier du Nord Bardages SRL"


def test_scores_identiques_au_script_client(clients_file: Path) -> None:
    """Valeurs relevées en lançant le script `client` d'origine sur ces mêmes données."""
    attendu = {
        "dupon": [(97, "Toitures Dupond SRL"), (25, "Atelier du Nord Bardages SRL"), (18, "Couvertures Philippart SPRL")],
        "filipar": [(92, "Couvertures Philippart SPRL"), (55, "Lemaire et Fils SA"), (41, "Atelier du Nord Bardages SRL")],
        "bardage lemer": [(97, "Lemaire et Fils SA"), (70, "Atelier du Nord Bardages SRL"), (27, "Couvertures Philippart SPRL")],
        "SRL": [(31, "Atelier du Nord Bardages SRL"), (31, "Lemaire et Fils SA"), (20, "Toitures Dupond SRL")],
        "xyzqw": [(23, "Lemaire et Fils SA"), (22, "Couvertures Philippart SPRL"), (22, "Toitures Dupond SRL")],
    }
    for query, lignes in attendu.items():
        assert [(r.score, r.nom) for r in search(query).results] == lignes, query


def test_proche_et_limite(clients_file: Path) -> None:
    loin = search("xyzqw")
    assert loin.available is True
    assert loin.proche is False
    assert len(loin.results) == 3
    assert search("dupon").proche is True
    assert len(search("dupon", limit=10).results) <= 3


def test_fichier_absent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACONOTE_CLIENTS_PATH", str(tmp_path / "absent.json"))
    res = search("dupon")
    assert res.available is False and res.results == [] and res.proche is False


def test_json_invalide(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "clients.json"
    for contenu in ("{pas du json", '{"clients": 3}', '{"clients": [{"nom": 5}]}', "[]"):
        path.write_text(contenu, encoding="utf-8")
        os.utime(path, (1_000_000 + len(contenu), 1_000_000 + len(contenu)))
        monkeypatch.setenv("FACONOTE_CLIENTS_PATH", str(path))
        res = search("dupon")
        assert res.available is False and res.results == [], contenu


def test_rechargement_apres_modification(clients_file: Path) -> None:
    assert _noms("dupon")[0] == "Toitures Dupond SRL"
    nouveau = {"clients": [{"alias": "", "autres": [], "nom": "Menuiserie Duponcel SA"}]}
    clients_file.write_text(json.dumps(nouveau), encoding="utf-8")
    stat = clients_file.stat()
    os.utime(clients_file, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    assert _noms("dupon") == ["Menuiserie Duponcel SA"]


def test_cache_garde_le_fichier_si_mtime_inchange(clients_file: Path) -> None:
    assert _noms("dupon")[0] == "Toitures Dupond SRL"
    calls = 0
    original = client_search._parse

    def compte(raw: bytes) -> list[client_search.ClientEntry]:
        nonlocal calls
        calls += 1
        return original(raw)

    client_search._parse = compte
    try:
        search("kiki")
        search("anb")
    finally:
        client_search._parse = original
    assert calls == 0


def test_route_sans_jeton_401(clients_file: Path) -> None:
    assert http.post(URL, json={"q": "dupon"}).status_code == 401


def test_route_jeton_faux_401(clients_file: Path) -> None:
    r = http.post(URL, json={"q": "dupon"}, headers={"X-Admin-Token": "123.abc.def"})
    assert r.status_code == 401


def test_route_q_trop_court_ou_long_422(clients_file: Path) -> None:
    reset_security_state_for_tests()
    token, _ = issue_admin_token(ttl_sec=600)
    headers = {"X-Admin-Token": token}
    assert http.post(URL, json={"q": "d"}, headers=headers).status_code == 422
    assert http.post(URL, json={"q": "d" * 81}, headers=headers).status_code == 422
    assert http.post(URL, json={}, headers=headers).status_code == 422
    assert http.post(URL, json={"q": "dupon", "x": 1}, headers=headers).status_code == 422
    # La recherche ne passe jamais dans l'URL : GET n'existe pas
    assert http.get(URL, params={"q": "dupon"}, headers=headers).status_code == 405


def test_route_ok_no_store(clients_file: Path) -> None:
    reset_security_state_for_tests()
    token, _ = issue_admin_token(ttl_sec=600)
    r = http.post(URL, json={"q": "dupon"}, headers={"X-Admin-Token": token})
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["available"] is True and body["proche"] is True
    assert body["results"][0] == {"score": 97, "nom": "Toitures Dupond SRL", "alias": "Dupond"}
    assert len(body["results"]) == 3


def test_route_fichier_absent_200(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACONOTE_CLIENTS_PATH", str(tmp_path / "absent.json"))
    reset_security_state_for_tests()
    token, _ = issue_admin_token(ttl_sec=600)
    r = http.post(URL, json={"q": "dupon"}, headers={"X-Admin-Token": token})
    assert r.status_code == 200
    assert r.json() == {"available": False, "proche": False, "results": []}


def test_aucune_route_ne_liste_les_clients() -> None:
    chemins = [p for p in app.openapi()["paths"] if "clients" in p]
    assert chemins == [URL]


def test_route_sans_jeton_401_avant_validation_de_q(clients_file: Path) -> None:
    """Sans session, rien ne renseigne sur le format attendu : 401 même si q est invalide."""
    assert http.post(URL, json={"q": "d"}).status_code == 401
    assert http.post(URL, json={}).status_code == 401

