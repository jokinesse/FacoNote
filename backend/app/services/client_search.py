"""
Recherche d'un compte client malgré les fautes, les sons proches et les alias.

Mêmes règles de score que la commande `client` utilisée hors du site :
normalisation (accents, ponctuation, formes juridiques), phonétique française
approchée et comparaison mot à mot. La liste vient d'un fichier JSON hors du
dépôt (variable d'environnement FACONOTE_CLIENTS_PATH), relu quand il change.
"""

import json
import os
import re
import threading
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Optional

from app.models.admin import ClientSearchHit, ClientSearchResult

DEFAULT_CLIENTS_PATH = "/var/lib/faconote/clients.json"
MAX_RESULTS = 3
SEUIL_PROCHE = 0.6

FORMES = {"SRL", "SPRL", "SA", "SCS", "SC", "SPRLU", "ET", "LE", "LA", "LES", "DE", "DU"}

_PHONETIQUE = [
    ("PH", "F"), ("QU", "K"), ("CK", "K"), ("CH", "X"), ("SCH", "X"),
    ("GE", "JE"), ("GI", "JI"), ("CE", "SE"), ("CI", "SI"), ("C", "K"),
    ("EAU", "O"), ("AU", "O"), ("AI", "E"), ("EI", "E"), ("ET", "E"),
    ("EZ", "E"), ("ER", "E"), ("Y", "I"), ("W", "V"), ("Z", "S"), ("H", ""),
]


@dataclass(frozen=True)
class ClientEntry:
    alias: str
    nom: str
    noms: tuple[str, ...]


def normaliser(texte: str) -> list[str]:
    t = unicodedata.normalize("NFD", texte)
    t = "".join(c for c in t if unicodedata.category(c) != "Mn").upper()
    mots = re.sub(r"[^A-Z0-9]+", " ", t).split()
    utiles = [m for m in mots if m not in FORMES]
    return utiles or mots


def phonetique(mot: str) -> str:
    """Son approché en français : ph/f, c/k/qu, ai/è, lettres doubles, finales muettes."""
    m = mot
    for a, b in _PHONETIQUE:
        m = m.replace(a, b)
    m = re.sub(r"(.)\1+", r"\1", m)  # lettres doubles
    if len(m) > 3:
        m = re.sub(r"[TDSXE]+$", "", m)  # finales souvent muettes
    return m


def score(requete: str, candidat: str) -> float:
    q, c = normaliser(requete), normaliser(candidat)
    if not q or not c:
        return 0.0
    qj, cj = "".join(q), "".join(c)
    if qj == cj:
        return 1.0
    meilleur = SequenceMatcher(None, qj, cj).ratio()
    meilleur = max(meilleur, SequenceMatcher(None, phonetique(qj), phonetique(cj)).ratio() * 0.97)
    if len(qj) >= 3 and qj in cj:
        meilleur = max(meilleur, 0.9)
    # mot à mot : chaque mot de la requête contre le meilleur mot du candidat
    if len(qj) >= 3:
        par_mot = []
        for mq in q:
            par_mot.append(max(max(SequenceMatcher(None, mq, mc).ratio(),
                                   SequenceMatcher(None, phonetique(mq), phonetique(mc)).ratio() * 0.97)
                               for mc in c))
        meilleur = max(meilleur, sum(par_mot) / len(par_mot) * 0.95)
    return meilleur


def _parse(raw: bytes) -> list[ClientEntry]:
    """Lit le JSON {"clients": [{"alias", "autres", "nom"}]}. ValueError si la forme est fausse."""
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("clients"), list):
        raise ValueError("forme inattendue")
    entries: list[ClientEntry] = []
    for item in data["clients"]:
        if not isinstance(item, dict):
            raise ValueError("forme inattendue")
        alias = item.get("alias", "")
        nom = item.get("nom")
        autres = item.get("autres", [])
        if not isinstance(alias, str) or not isinstance(nom, str):
            raise ValueError("forme inattendue")
        if not isinstance(autres, list) or not all(isinstance(a, str) for a in autres):
            raise ValueError("forme inattendue")
        alias, nom = alias.strip(), nom.strip()
        if not nom:
            continue  # ligne sans nom officiel : ignorée, comme dans la commande `client`
        noms = [n for n in (alias, nom) if n] + [a.strip() for a in autres if a.strip()]
        entries.append(ClientEntry(alias=alias, nom=nom, noms=tuple(noms)))
    return entries


_lock = threading.Lock()
_cache_key: Optional[tuple[str, int, int]] = None
_cache_entries: Optional[list[ClientEntry]] = None


def _load() -> Optional[list[ClientEntry]]:
    """Clients du fichier, relus seulement si chemin, mtime ou taille ont changé. None si illisible."""
    global _cache_key, _cache_entries
    path = os.environ.get("FACONOTE_CLIENTS_PATH", DEFAULT_CLIENTS_PATH)
    with _lock:
        try:
            st = os.stat(path)
        except OSError:
            _cache_key, _cache_entries = None, None
            return None
        key = (path, st.st_mtime_ns, st.st_size)
        if key == _cache_key:
            return _cache_entries
        try:
            with open(path, "rb") as fh:
                entries: Optional[list[ClientEntry]] = _parse(fh.read())
        except (OSError, ValueError):
            entries = None
        _cache_key, _cache_entries = key, entries
        return entries


def search(query: str, limit: int = MAX_RESULTS) -> ClientSearchResult:
    """Les `limit` (3 au plus) clients les plus proches de `query`, triés comme la commande `client`."""
    entries = _load()
    if entries is None:
        return ClientSearchResult(available=False, proche=False, results=[])
    n = max(0, min(limit, MAX_RESULTS))
    classes = sorted(
        ((max(score(query, nom) for nom in e.noms), e.alias, e.nom) for e in entries),
        reverse=True,
    )[:n]
    return ClientSearchResult(
        available=True,
        proche=bool(classes) and classes[0][0] >= SEUIL_PROCHE,
        results=[ClientSearchHit(score=round(s * 100), nom=nom, alias=alias) for s, alias, nom in classes],
    )
