"""
Rendement matière global (nesting_engine, 2026-12-11).
Les feuilles neuves d'une cohorte de longueur minimisent la somme des largeurs :
bloquer des largeurs ne donne jamais un meilleur résultat que les autoriser toutes.
"""

import itertools
import random
import time
from typing import Optional

from app.models.optimizer import OptimizationRequest, OptimizationResponse
from app.models.pieces import ShapedPieceModel
from app.services.nesting_engine import run_nesting_optimization

ZN8 = "Zinc Naturel 0.8"


def _run(
    pieces: list[tuple[int, float, int]],
    widths: Optional[list[int]] = None,
    material: str = ZN8,
    use_generated_scraps: bool = True,
) -> OptimizationResponse:
    """pieces : (dév mm, longueur m, quantité), dans l'ordre de saisie."""
    return run_nesting_optimization(
        OptimizationRequest(
            client_name="Atelier",
            chantier_ref="Rendement global",
            material=material,
            pieces=[
                ShapedPieceModel(
                    id=f"p{i}", label=f"Pièce {i}", dev=dev, length=length, quantity=qty, bends=2, material=material
                )
                for i, (dev, length, qty) in enumerate(pieces, start=1)
            ],
            mother_widths_by_material={material: widths} if widths else None,
            use_generated_scraps=use_generated_scraps,
            use_workshop_scraps=False,
        )
    )


def _gross_mm_m(resp: OptimizationResponse) -> float:
    """Surface des feuilles neuves (mm × m), sans arrondi."""
    return sum(s.mother_width * s.mother_length for s in resp.slits if s.source_type == "MOTHER_COIL")


def test_six_strips_of_120_fit_one_750_sheet() -> None:
    """Cas 1 d'Antoine : 6 × 120 × 1,6 m -> une seule feuille de 750 (et non 600 + 600)."""
    resp = _run([(120, 1.6, 6)])
    assert [(s.mother_width, s.used_width) for s in resp.slits] == [(750, 720)]


CASE_2 = [(370, 1.6, 1), (370, 1.2, 1), (330, 1.6, 3), (340, 1.6, 2), (340, 1.2, 1)]


def test_case_2_all_widths_reach_restricted_yield() -> None:
    """Cas 2 d'Antoine : toutes largeurs -> au moins 97,0 % (comme [600, 670, 750]), pas de 1000 inutile."""
    all_widths = _run(CASE_2)
    restricted = _run(CASE_2, widths=[600, 670, 750])
    assert all_widths.material_efficiency_rate >= 97.0
    assert all_widths.material_efficiency_rate >= restricted.material_efficiency_rate
    assert 1000 not in [s.mother_width for s in all_widths.slits]


def test_all_widths_never_worse_than_a_subset() -> None:
    """Propriété : 1 matière, 1 longueur, sans réemploi -> toutes largeurs ≤ tout sous-ensemble (surface)."""
    rng = random.Random(20261211)
    all_w = [600, 670, 750, 1000, 1100]
    subsets = [list(c) for k in range(1, len(all_w)) for c in itertools.combinations(all_w, k)]
    for _ in range(60):
        pieces = [
            (rng.choice([100, 120, 150, 200, 250, 280, 300, 330, 340, 370, 400, 450, 500]), 2.0, rng.randint(1, 3))
            for _ in range(rng.randint(1, 5))
        ]
        best_all = _gross_mm_m(_run(pieces, use_generated_scraps=False))
        for sub in subsets:
            sub_gross = _gross_mm_m(_run(pieces, widths=sub, use_generated_scraps=False))
            assert best_all <= sub_gross + 1e-6, f"{pieces} : toutes {best_all} > {sub} {sub_gross}"


def test_large_order_answers_within_one_second() -> None:
    """Pire cas : 60 pièces variées de même longueur (une cohorte, recherche exacte dépassée), 5 largeurs."""
    rng = random.Random(1)
    devs = [150, 175, 187, 200, 250, 285, 300, 333, 375, 400, 450, 500, 600]
    pieces = [(rng.choice(devs), 3.0, 1) for _ in range(60)]
    start = time.perf_counter()
    resp = _run(pieces)
    elapsed = time.perf_counter() - start
    assert resp.slits
    assert elapsed < 1.0, f"{elapsed:.2f} s"


# Grosses commandes (AUD-FN-001/002) : jamais d'erreur, temps ≤ max(1,5 s, 1,2 × 7278e38).
# Temps mesurés avec 7278e38 sur le VPS : 0,06 s ; 0,21 s ; 0,79 s ; 0,22 s -> limite 1,5 s.
_BIG = random.Random(5)
BIG_ORDERS: dict[str, tuple[list[tuple[int, float, int]], Optional[list[int]]]] = {
    "400 x 600 sur 600": ([(600, 3.0, 400)], [600]),
    "1000 x 333": ([(333, 3.0, 1000)], None),
    "150 dév distinctes": ([(d, 3.0, 1) for d in _BIG.sample(range(20, 301), 150)], None),
    "200 lignes x 5, 4 longueurs": (
        [(_BIG.randint(20, 1100), _BIG.choice([2.0, 3.0, 4.0, 6.0]), 5) for _ in range(200)],
        None,
    ),
}


def test_big_orders_no_error_and_fast() -> None:
    for name, (pieces, widths) in BIG_ORDERS.items():
        start = time.perf_counter()
        resp = _run(pieces, widths=widths)
        elapsed = time.perf_counter() - start
        assert resp.slits, name
        assert elapsed <= 1.5, f"{name} : {elapsed:.2f} s"
