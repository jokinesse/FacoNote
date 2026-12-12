"""Réglages communs des tests backend."""

from collections.abc import Iterator

import pytest

from app.core.admin_security import reset_security_state_for_tests
from app.core.constants import D365_COIL_ARTICLES_AUTRES


@pytest.fixture(autouse=True)
def _compteurs_de_securite_vides() -> Iterator[None]:
    """Chaque test part de compteurs vides : le pare-feu de charge ne dépend pas de l'ordre des tests."""
    reset_security_state_for_tests()
    yield
    reset_security_state_for_tests()


@pytest.fixture(autouse=True)
def _sans_autres_codes_ar(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Les tests partent des seuls codes AR par défaut : ajouter un code dans D365_COIL_ARTICLES_AUTRES ne
    change pas leurs résultats. Les vraies tables sont contrôlées par test_coil_articles.test_tables_are_valid.
    """
    for widths in D365_COIL_ARTICLES_AUTRES.values():
        for width in widths:
            monkeypatch.setitem(widths, width, ())
