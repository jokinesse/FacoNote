"""Réglages communs des tests backend."""

from collections.abc import Iterator

import pytest

from app.core.admin_security import reset_security_state_for_tests


@pytest.fixture(autouse=True)
def _compteurs_de_securite_vides() -> Iterator[None]:
    """Chaque test part de compteurs vides : le pare-feu de charge ne dépend pas de l'ordre des tests."""
    reset_security_state_for_tests()
    yield
    reset_security_state_for_tests()
