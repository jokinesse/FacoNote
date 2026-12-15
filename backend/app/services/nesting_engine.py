"""
Moteur d'Optimisation de Refente et Nesting 1D/2D (nesting_engine).
Spécification technique : Section 3.3 du Cahier des Charges.
Entièrement découplé du framework Web.
"""

import hashlib
import re
import time
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

from app.core.constants import (
    COHERENCE_SCRAP_TOLERANCE_RATIO,
    EXACT_SHEET_PLAN_MAX_CUTS,
    EXACT_SHEET_PLAN_MAX_DEVS,
    EXACT_SHEET_PLAN_MAX_NODES,
    EXACT_SHEET_PLAN_MAX_SECONDS,
    EXACT_SLIT_SEARCH_MAX_CUTS,
    RACK_SCRAP_WIDTHS,
    MaterialSpec,
    calculate_surface_m2,
    calculate_weight_kg,
    resolve_material_spec,
    round_meters,
)
from app.models.optimizer import (
    AppliedWorkshopScrapModel,
    CutPositionModel,
    OptimizationRequest,
    OptimizationResponse,
    ReusableScrapModel,
    ScrapKind,
    SlitNestResultModel,
    SlitStripModel,
    WorkshopScrapProposalModel,
)
from app.services.dedicated_sheet import dedicated_sheet_width
from app.services.sheet_lengths import split_to_max_sheet_length as split_to_max_sheet_length  # ré-export (tests)
from app.services.sheets_recap import build_cut_coils, build_sheets_cumul, build_sheets_recap


@dataclass(frozen=True)
class FlattenedCut:
    id: str
    piece_id: str
    label: str
    dev: int
    length: float
    material: str
    order: int = 0  # rang de la pièce dans la saisie (0 = première pièce saisie)
    dedicated: bool = False  # feuille seule (corniche) : sa propre feuille, jamais mêlée ni reprise


@dataclass
class BestSlitCombination:
    packed: list[FlattenedCut]
    used_width: int
    scrap_width: int
    min_scrap_width: int = 0  # plus petite chute possible sur cette largeur (repère de la tolérance)


def _find_best_slit_combination(
    cuts: list[FlattenedCut],
    mother_width: int,
) -> Optional[BestSlitCombination]:
    """
    Choisit les bandes d'une feuille (ou d'une chute réemployée) de largeur mother_width.

    1. Branch & Bound : plus petite chute possible (somme des dév la plus proche de la largeur).
    2. Parmi les combinaisons dont la chute reste sous chute minimale + tolérance
       (COHERENCE_SCRAP_TOLERANCE_RATIO × largeur), garde celle qui suit le mieux l'ordre de saisie :
       d'abord la plus petite étendue de rangs (pièces voisines), puis celle qui contient la première
       pièce restante, puis la plus petite chute.
    La somme des dév ne dépasse jamais mother_width.
    Au-delà de EXACT_SLIT_SEARCH_MAX_CUTS coupes, la recherche porte sur les premières dans l'ordre de saisie.
    """
    if not cuts:
        return None

    eligible = sorted((c for c in cuts if c.dev <= mother_width), key=lambda c: c.order)
    if not eligible:
        return None

    window = eligible[:EXACT_SLIT_SEARCH_MAX_CUTS]
    n = len(window)
    devs = [c.dev for c in window]
    orders = [c.order for c in window]
    # Coupes identiques voisines (même pièce) : une seule branche suffit
    same_as_prev = [
        i > 0 and window[i].piece_id == window[i - 1].piece_id and devs[i] == devs[i - 1] for i in range(n)
    ]
    suffix = [0] * (n + 1)
    for i in range(n - 1, -1, -1):
        suffix[i] = suffix[i + 1] + devs[i]

    # Passe 1 : plus grande largeur utilisable
    best_fill = 0

    def max_fill(idx: int, used: int) -> None:
        nonlocal best_fill
        if used > best_fill:
            best_fill = used
        for i in range(idx, n):
            if best_fill == mother_width:
                return
            if i > idx and same_as_prev[i]:
                continue
            if used + suffix[i] <= best_fill:
                return
            if used + devs[i] <= mother_width:
                max_fill(i + 1, used + devs[i])

    max_fill(0, 0)
    if best_fill == 0:
        return None
    min_scrap = mother_width - best_fill
    min_used = best_fill - COHERENCE_SCRAP_TOLERANCE_RATIO * mother_width

    # Passe 2 : combinaison la plus cohérente avec l'ordre de saisie, sous la tolérance de chute
    best_key: Optional[tuple[int, int, int]] = None
    best_sel: list[int] = []

    def coherent(idx: int, sel: list[int], used: int) -> None:
        nonlocal best_key, best_sel
        first_flag = 0 if sel[0] == 0 else 1
        if used >= min_used:
            key = (orders[sel[-1]] - orders[sel[0]], first_flag, mother_width - used)
            if best_key is None or key < best_key:
                best_key = key
                best_sel = list(sel)
        for i in range(idx, n):
            if i > idx and same_as_prev[i]:
                continue
            if used + suffix[i] < min_used:
                return
            if best_key is not None and orders[i] - orders[sel[0]] > best_key[0]:
                return  # rangs triés : les coupes suivantes élargissent encore l'étendue
            if used + devs[i] <= mother_width:
                sel.append(i)
                coherent(i + 1, sel, used + devs[i])
                sel.pop()

    for start in range(n):
        if start > 0 and same_as_prev[start]:
            continue
        if suffix[start] < min_used:
            break
        coherent(start + 1, [start], devs[start])

    packed = [window[i] for i in best_sel]
    used_width = sum(c.dev for c in packed)
    return BestSlitCombination(
        packed=packed,
        used_width=used_width,
        scrap_width=mother_width - used_width,
        min_scrap_width=min_scrap,
    )


def _group_strips(packed: list[FlattenedCut]) -> list[SlitStripModel]:
    """Regroupe les bandes identiques d'une feuille, rangées dans l'ordre de saisie."""
    strips_by_piece: dict[str, SlitStripModel] = {}
    for p in sorted(packed, key=lambda c: c.order):
        prev = strips_by_piece.get(p.piece_id)
        strips_by_piece[p.piece_id] = SlitStripModel(
            piece_id=p.piece_id,
            label=p.label,
            dev=p.dev,
            length=p.length,
            qty=prev.qty + 1 if prev else 1,
            material=p.material,
        )
    return list(strips_by_piece.values())


def _cut_positions(strips: list[SlitStripModel]) -> list[CutPositionModel]:
    """
    Passes de refente d'une tôle, cotes depuis le bord 0 : une passe par exemplaire (qty),
    contiguës, dans l'ordre de strips (celui du plan à l'écran). x_end_mm de la dernière = used_width.
    """
    positions: list[CutPositionModel] = []
    x = 0
    for strip in strips:
        for _ in range(strip.qty):
            positions.append(CutPositionModel(
                pass_number=len(positions) + 1,
                piece_id=strip.piece_id,
                label=strip.label,
                dev=strip.dev,
                length=strip.length,
                x_start_mm=x,
                x_end_mm=x + strip.dev,
            ))
            x += strip.dev
    return positions


def _scrap_kind(slit: SlitNestResultModel) -> ScrapKind:
    """Nature de la chute d'une tôle, une fois le plan fini (reprises et rangement décidés)."""
    if slit.scrap_width <= 0:
        return "AUCUNE"
    if slit.scrap_reused_by_op_index is not None:
        return "REEMPLOYEE"
    if slit.is_scrap_reusable:
        return "RANGEE"
    return "PERTE"


_OP_REF_RE = re.compile(r"OP #(\d+)")


def _renumber_op_refs(text: Optional[str], mapping: dict[int, int]) -> Optional[str]:
    """Remplace chaque « OP #n » par son nouveau numéro après le tri des feuilles."""
    if text is None:
        return None
    return _OP_REF_RE.sub(lambda m: f"OP #{mapping.get(int(m.group(1)), int(m.group(1)))}", text)


def _sort_block_by_entry_order(
    slits: list[SlitNestResultModel],
    min_orders: list[int],
    start: int,
) -> None:
    """
    Trie les feuilles d'une matière (slits[start:]) par plus petit rang de saisie de leurs pièces,
    puis renumérote toutes les références « OP #n », source_op_index et scrap_reused_by_op_index
    (numéros 1-based globaux).
    Une reprise de chute reste toujours après la feuille dont elle vient.
    """
    count = len(slits) - start
    if count <= 1:
        return
    # Clé de tri : une reprise ne passe jamais avant sa feuille d'origine (créée avant elle)
    keys: list[int] = []
    for k in range(count):
        slit = slits[start + k]
        key = min_orders[start + k]
        if slit.source_type == "REUSED_OFFCUT" and slit.source_op_index:
            parent_k = slit.source_op_index - 1 - start
            if 0 <= parent_k < k:
                key = max(key, keys[parent_k])
        keys.append(key)
    new_positions = sorted(range(count), key=lambda k: (keys[k], k))
    mapping = {start + old + 1: start + new + 1 for new, old in enumerate(new_positions)}
    reordered = [slits[start + old] for old in new_positions]
    reordered_orders = [min_orders[start + old] for old in new_positions]
    for k, slit in enumerate(reordered):
        slits[start + k] = slit.model_copy(update={
            "source_op_index": mapping.get(slit.source_op_index, slit.source_op_index)
            if slit.source_op_index is not None
            else None,
            "scrap_reused_by_op_index": mapping.get(slit.scrap_reused_by_op_index, slit.scrap_reused_by_op_index)
            if slit.scrap_reused_by_op_index is not None
            else None,
            "source_label": _renumber_op_refs(slit.source_label, mapping),
            "suggested_scrap_ref": _renumber_op_refs(slit.suggested_scrap_ref, mapping),
        })
        min_orders[start + k] = reordered_orders[k]


@dataclass
class AvailableGeneratedOffcut:
    op_index: int  # 1-based index in slits_result
    material: str
    width: int
    length: float
    scrap_ref: Optional[str]
    parent_slit: SlitNestResultModel  # dernière tôle qui a laissé cette chute (la feuille, puis chaque reprise)
    remaining_width: int
    scrap_id: str  # identifiant du reste actuel (voir _scrap_id)
    last_op_index: int = 0  # 1-based : tôle d'où vient le reste actuel (chute de chute)
    current_length: float = 0.0  # longueur du reste actuel (celle de la dernière reprise) ; 0 = length


def _scrap_id(*parts: object) -> str:
    """
    Identifiant d'une chute du débit, tiré de ce qui la produit (matière, tôle, bandes, rang parmi les
    tôles identiques, ou chute d'avant et bandes de la reprise) : le même d'un calcul à l'autre tant
    que cette tôle ne change pas, alors que les numéros d'OP bougent.
    """
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


def _devs(packed: list[FlattenedCut]) -> str:
    return "+".join(str(dev) for dev in sorted(cut.dev for cut in packed))


def _rangeable_scrap_ref(spec: MaterialSpec, scrap_width: int, length_m: float) -> Optional[str]:
    """
    Référence d'une chute à ranger à l'atelier (au moins 100 mm de large et 1 m de long),
    gardée entière à sa largeur : ex. CHU-ZN-320-4.0M. None : la chute est de la perte.
    Même règle pour la chute d'une feuille neuve et pour le reste d'une reprise (chute de chute comprise).
    """
    if scrap_width < 100 or length_m < 1.0:
        return None
    mat_code = "ZN" if spec.metal_type == "ZINC" else ("ALU" if spec.metal_type == "ALUMINIUM" else "MET")
    return f"CHU-{mat_code}-{scrap_width}-{length_m:.1f}M"


@dataclass
class _ReusableScrap:
    """Chute à ranger : valeurs exactes pour les totaux, modèle arrondi pour la réponse."""
    model: ReusableScrapModel
    rack_widths_mm: tuple[int, ...]
    surface_m2_exact: float
    weight_kg_exact: float


def _reusable_scrap(
    ref: str,
    spec: MaterialSpec,
    width_mm: int,
    length_m: float,
    source_label: str,
    rack_cut: tuple[tuple[int, ...], int],
) -> _ReusableScrap:
    """Chute à ranger découpée en bandes du rack : surface et poids = bandes seulement (la perte n'est pas rangée)."""
    rack_widths, rack_loss = rack_cut
    surface = (sum(rack_widths) / 1000.0) * length_m
    weight = surface * spec.surface_density_kg_m2
    return _ReusableScrap(
        model=ReusableScrapModel(
            ref=ref,
            material=spec.name,
            width_mm=width_mm,
            length_m=length_m,
            source_label=source_label,
            rack_widths_mm=list(rack_widths),
            rack_loss_mm=rack_loss,
            surface_m2=round(surface, 2),
            weight_kg=round(weight, 2),
        ),
        rack_widths_mm=rack_widths,
        surface_m2_exact=surface,
        weight_kg_exact=weight,
    )


@lru_cache(maxsize=None)
def rack_scrap_cut(width_mm: int) -> tuple[tuple[int, ...], int]:
    """
    Découpe une chute à ranger en bandes du rack (RACK_SCRAP_WIDTHS : 100, 120, 150, 200, 250).
    Choix : le moins de perte possible, puis le moins de bandes, puis les bandes les plus larges.
    Ex. 350 -> 250 + 100 ; 300 -> 200 + 100 (et non 250 + 50 de perte) ; 180 -> 150, 30 mm de perte.
    Renvoie (largeurs des bandes, de la plus large à la plus étroite ; perte en mm, toujours < 100).
    """
    rack = sorted(RACK_SCRAP_WIDTHS, reverse=True)
    best: tuple[int, ...] = ()
    best_key: tuple[int, int, tuple[int, ...]] = (width_mm, 0, ())

    def explore(start: int, remaining: int, chosen: list[int]) -> None:
        nonlocal best, best_key
        key = (remaining, len(chosen), tuple(-w for w in chosen))
        if key < best_key:
            best_key, best = key, tuple(chosen)
        for i in range(start, len(rack)):
            if rack[i] <= remaining:
                chosen.append(rack[i])
                explore(i, remaining - rack[i], chosen)
                chosen.pop()

    explore(0, width_mm, [])
    return best, best_key[0]


_SheetPlan = list[tuple[int, BestSlitCombination]]  # (largeur de la feuille neuve, bandes)


def _fallback_sheet(cut: FlattenedCut, widths: list[int]) -> tuple[int, BestSlitCombination]:
    """Pièce plus large que toutes les laizes autorisées : feuille à sa largeur, seule."""
    actual_width = max(max(widths), cut.dev)
    return actual_width, BestSlitCombination(
        packed=[cut], used_width=cut.dev, scrap_width=max(0, actual_width - cut.dev)
    )


def _greedy_sheet_plan(cuts: list[FlattenedCut], widths: list[int]) -> _SheetPlan:
    """
    Plan feuille par feuille (ancien calcul) : laize au rendement proche du meilleur possible
    (même tolérance que la chute), puis la plus petite étendue de rangs, la première pièce restante,
    le meilleur rendement.
    """
    remaining = list(cuts)
    plan: _SheetPlan = []
    while remaining:
        best_res: Optional[tuple[int, BestSlitCombination]] = None
        width_results: list[tuple[int, BestSlitCombination]] = []
        for m_width in widths:
            res = _find_best_slit_combination(remaining, m_width)
            if res:
                width_results.append((m_width, res))
        if width_results:
            first_order = min(c.order for c in remaining)
            best_possible = max((w - r.min_scrap_width) / w for w, r in width_results)
            best_rank: Optional[tuple[int, int, float, int]] = None
            for m_width, res in width_results:
                efficiency = res.used_width / m_width
                if efficiency < best_possible - COHERENCE_SCRAP_TOLERANCE_RATIO - 1e-9:
                    continue
                res_orders = [c.order for c in res.packed]
                rank = (
                    max(res_orders) - min(res_orders),
                    0 if min(res_orders) == first_order else 1,
                    -efficiency,
                    res.scrap_width,
                )
                if best_rank is None or rank < best_rank:
                    best_rank = rank
                    best_res = (m_width, res)
        if best_res is None:
            best_res = _fallback_sheet(remaining[0], widths)
        plan.append(best_res)
        packed_ids = {p.id for p in best_res[1].packed}
        remaining = [c for c in remaining if c.id not in packed_ids]
    return plan


class _NodeBudgetExceeded(Exception):
    """Recherche exacte trop longue : repli sur le plan feuille par feuille."""


@dataclass
class _ExactBudget:
    """Temps restant (s) pour toutes les recherches exactes d'une requête."""
    remaining_s: float = EXACT_SHEET_PLAN_MAX_SECONDS


def _exact_sheet_plan(
    cuts: list[FlattenedCut], widths: list[int], budget: _ExactBudget
) -> Optional[_SheetPlan]:
    """
    Jeu de feuilles neuves de plus petite somme des largeurs (même longueur : plus petite surface),
    puis le moins de feuilles, puis la plus grande chute. Recherche exacte mémoïsée sur le nombre de
    coupes restantes par dév ; chaque feuille prend la plus grande dév restante et n'est essayée que
    pleine (aucune coupe restante ne tient dans sa chute). Les coupes de même dév sont ensuite
    réparties en suivant l'ordre de saisie.
    None (repli) : cohorte trop grande (plus de EXACT_SHEET_PLAN_MAX_CUTS coupes ou
    EXACT_SHEET_PLAN_MAX_DEVS dév), plus de EXACT_SHEET_PLAN_MAX_NODES nœuds, ou budget de temps épuisé.
    Profondeur d'appel bornée : chaque niveau de solve retire au moins une coupe (≤ MAX_CUTS niveaux),
    et chaque niveau ajoute au plus dév + 1 appels de explore.
    """
    max_w = max(widths)
    sorted_widths = sorted(set(widths))
    fit = [c for c in cuts if c.dev <= max_w]
    devs = sorted({c.dev for c in fit}, reverse=True)
    n = len(devs)
    if len(fit) > EXACT_SHEET_PLAN_MAX_CUTS or n > EXACT_SHEET_PLAN_MAX_DEVS or budget.remaining_s <= 0:
        return None
    start = time.perf_counter()
    deadline = start + budget.remaining_s
    Key = tuple[int, int, int]
    memo: dict[tuple[int, ...], tuple[Key, list[tuple[int, tuple[int, ...]]]]] = {}
    nodes = 0

    def solve(state: tuple[int, ...]) -> tuple[Key, list[tuple[int, tuple[int, ...]]]]:
        nonlocal nodes
        if state in memo:
            return memo[state]
        first = next((i for i, k in enumerate(state) if k), None)
        if first is None:
            return (0, 0, 0), []
        best: Optional[tuple[Key, list[tuple[int, tuple[int, ...]]]]] = None
        take = [0] * n
        take[first] = 1

        def explore(j: int, used: int) -> None:
            nonlocal nodes, best
            nodes += 1  # chaque appel compte, feuille de l'arbre ou non
            if nodes > EXACT_SHEET_PLAN_MAX_NODES or (nodes % 256 == 0 and time.perf_counter() > deadline):
                raise _NodeBudgetExceeded
            if j == n:
                width = next(w for w in sorted_widths if w >= used)
                rest = tuple(state[i] - take[i] for i in range(n))
                if any(rest[i] and devs[i] <= width - used for i in range(n)):
                    return  # feuille pas pleine : jamais meilleure qu'une feuille pleine
                (rest_w, rest_n, rest_scrap), rest_bins = solve(rest)
                key = (width + rest_w, 1 + rest_n, min(used - width, rest_scrap))
                if best is None or key < best[0]:
                    best = (key, [(width, tuple(take))] + rest_bins)
                return
            base = take[j]
            for k in range(min(state[j] - base, (max_w - used) // devs[j]), -1, -1):
                take[j] = base + k
                explore(j + 1, used + k * devs[j])
            take[j] = base

        explore(0, devs[first])
        assert best is not None
        memo[state] = best
        return best

    try:
        _, bins = solve(tuple(sum(1 for c in fit if c.dev == d) for d in devs))
    except _NodeBudgetExceeded:
        return None
    finally:
        budget.remaining_s -= time.perf_counter() - start

    # Coupes réelles : dans l'ordre de saisie, chacune va dans la feuille entamée le plus récemment
    # qui attend sa dév, sinon dans la première feuille pas encore entamée.
    need = [{devs[i]: k for i, k in enumerate(take) if k} for _, take in bins]
    members: list[list[FlattenedCut]] = [[] for _ in bins]
    last = [-1] * len(bins)
    for c in sorted(fit, key=lambda c: c.order):
        b = max((b for b in range(len(bins)) if need[b].get(c.dev, 0) > 0), key=lambda b: (last[b], -b))
        need[b][c.dev] -= 1
        members[b].append(c)
        last[b] = c.order
    plan: _SheetPlan = []
    for (width, _), packed in sorted(zip(bins, members), key=lambda x: min(c.order for c in x[1])):
        used = sum(c.dev for c in packed)
        plan.append((width, BestSlitCombination(packed=packed, used_width=used, scrap_width=width - used)))
    plan.extend(_fallback_sheet(c, widths) for c in cuts if c.dev > max_w)
    return plan


def _plan_cost(plan: _SheetPlan) -> tuple[int, int]:
    return sum(w for w, _ in plan), len(plan)


def _plan_new_sheets(cuts: list[FlattenedCut], widths: list[int], budget: _ExactBudget) -> _SheetPlan:
    """
    Feuilles neuves d'une cohorte de longueur : la plus petite somme des largeurs, puis le moins de
    feuilles. À égalité, le plan feuille par feuille (cohérent avec l'ordre de saisie) est gardé.
    Pas de recherche exacte (cohorte trop grande, temps épuisé) : plan feuille par feuille seul.
    """
    if not cuts:
        return []
    candidates = [_greedy_sheet_plan(cuts, widths)]
    exact = _exact_sheet_plan(cuts, widths, budget)
    if exact is not None:
        candidates.append(exact)
    return min(candidates, key=_plan_cost)


def _dedicated_slit(cut: FlattenedCut, spec: MaterialSpec) -> SlitNestResultModel:
    """
    Feuille seule d'une coupe marquée : largeur de dedicated_sheet_width, la coupe seule en bande.
    Chute qualifiée comme celle d'une feuille neuve (rangeable dès 100 mm × 1 m).
    """
    mother_width = dedicated_sheet_width(spec.name, cut.dev)
    scrap_width = mother_width - cut.dev
    scrap_ref = _rangeable_scrap_ref(spec, scrap_width, round_meters(cut.length))
    return SlitNestResultModel(
        mother_width=mother_width,
        mother_length=round_meters(cut.length),
        material=spec.name,
        strips=_group_strips([cut]),
        used_width=cut.dev,
        scrap_width=scrap_width,
        is_scrap_reusable=scrap_ref is not None,
        suggested_scrap_ref=scrap_ref,
        source_type="MOTHER_COIL",
        source_label=None,
        source_op_index=None,
        original_offcut_length=None,
        offcut_cut_length=None,
        parent_scrap_ref=None,
        dedicated_sheet=True,
    )


def _pack_cuts_into_mother_coils(
    cuts_to_pack: list[FlattenedCut],
    requested_mother_widths: Optional[list[int]],
    use_generated_scraps: bool = True,
    widths_by_material: Optional[dict[str, list[int]]] = None,
    exact_budget: Optional[_ExactBudget] = None,
    kept_scrap_ids: frozenset[str] = frozenset(),
) -> list[SlitNestResultModel]:
    """
    Imbrique une liste de coupes sur les laizes mères en respectant :
    - Étape 1 : Ségrégation stricte par matière
    - Étape 2 : Partitionnement par cohortes de longueur unitaire
    - Étape 3 : Réemploi intelligent de chutes inter-longueurs (ex: 3.5m dans chute de 4m) si activé
    - Étape 4 : Combinaison transversale sur laizes mères
    - Étape 5 : Qualification des chutes réutilisables d'atelier (>=100mm et >=1.0m),
      pour une feuille neuve comme pour le reste d'une reprise de chute
    Une chute de kept_scrap_ids n'est pas reprise : elle suit le sort d'une chute finale.
    """
    budget = exact_budget if exact_budget is not None else _ExactBudget()
    # 1. Regroupement strict par nuance de matière
    material_groups: dict[str, list[FlattenedCut]] = {}
    for cut in cuts_to_pack:
        material_groups.setdefault(cut.material, []).append(cut)

    slits_result: list[SlitNestResultModel] = []
    slit_min_orders: list[int] = []  # plus petit rang de saisie de chaque feuille (aligné sur slits_result)

    # Laizes choisies matière par matière, indexées par nom de matière normalisé
    per_material: dict[str, list[int]] = {}
    for raw_name, widths in (widths_by_material or {}).items():
        per_material[resolve_material_spec(raw_name).name] = list(widths)

    for mat_name, mat_cuts in material_groups.items():
        spec = resolve_material_spec(mat_name)
        block_start = len(slits_result)

        # Détermination des laizes mères candidates pour cette matière
        if spec.name in per_material:
            # Choix propre à la matière ; si rien de compatible, toutes ses laizes
            candidate_widths = [w for w in per_material[spec.name] if w in spec.standard_mother_widths_mm]
            if not candidate_widths:
                candidate_widths = list(spec.standard_mother_widths_mm)
        elif requested_mother_widths:
            # Filtrer les laizes demandées compatibles avec la matière
            candidate_widths = [w for w in requested_mother_widths if w in spec.standard_mother_widths_mm]
            if not candidate_widths:
                candidate_widths = list(spec.standard_mother_widths_mm)
        else:
            candidate_widths = list(spec.standard_mother_widths_mm)

        # 2. Partitionnement en cohortes de longueur unitaire L
        cohorts: dict[float, list[FlattenedCut]] = {}
        for c in mat_cuts:
            rounded_len = round_meters(c.length)
            cohorts.setdefault(rounded_len, []).append(c)

        # Découpe des cohortes par longueur décroissante
        sorted_lengths = sorted(cohorts.keys(), reverse=True)

        # Chutes générées par les débits plus longs réutilisables pour les longueurs plus courtes
        available_offcuts: list[AvailableGeneratedOffcut] = []
        same_sheets: Counter[tuple[float, int, str]] = Counter()  # tôles identiques déjà sorties

        for length_m in sorted_lengths:
            # Feuilles seules d'abord (ordre de saisie) ; leur reste est offert au réemploi qui suit
            remaining_cuts = [c for c in cohorts[length_m] if not c.dedicated]
            for cut in sorted((c for c in cohorts[length_m] if c.dedicated), key=lambda c: c.order):
                ded_slit = _dedicated_slit(cut, spec)
                slits_result.append(ded_slit)
                slit_min_orders.append(cut.order)
                if ded_slit.is_scrap_reusable and use_generated_scraps:
                    ded_sheet = (length_m, ded_slit.mother_width, "F" + _devs([cut]))
                    same_sheets[ded_sheet] += 1
                    ded_scrap_id = _scrap_id(spec.name, *ded_sheet, same_sheets[ded_sheet])
                    if ded_scrap_id in kept_scrap_ids:
                        ded_slit.kept_scrap_id = ded_scrap_id
                    available_offcuts.append(
                        AvailableGeneratedOffcut(
                            op_index=len(slits_result),
                            material=spec.name,
                            width=ded_slit.scrap_width,
                            length=length_m,
                            scrap_ref=ded_slit.suggested_scrap_ref,
                            parent_slit=ded_slit,
                            remaining_width=ded_slit.scrap_width,
                            scrap_id=ded_scrap_id,
                        )
                    )

            # Étape 3 : Réemploi de chutes générées par des cohortes plus longues (et des feuilles seules
            # de cette cohorte : même longueur, rien à tronçonner)
            if use_generated_scraps and available_offcuts:
                for offcut in list(available_offcuts):
                    if not remaining_cuts:
                        break
                    # Longueur du reste actuel : la chute entière, puis la longueur utile de la dernière reprise
                    # (l'atelier tronçonne d'abord la longueur de la pièce en tête, puis refend)
                    offcut_len = offcut.current_length or offcut.length
                    if offcut.scrap_id in kept_scrap_ids or offcut.remaining_width < 50 or offcut_len < length_m:
                        continue

                    comb = _find_best_slit_combination(remaining_cuts, offcut.remaining_width)
                    if comb and comb.packed:
                        # Retrait des pièces imbriquées dans cette chute
                        packed_ids = {p.id for p in comb.packed}
                        remaining_cuts = [c for c in remaining_cuts if c.id not in packed_ids]

                        # Bout tronçonné en tête (largeur reprise × offcut_cut_len) : jamais repris par une
                        # autre pièce ; rangé au rack s'il fait au moins 100 mm × 1 m (voir les totaux)
                        offcut_cut_len = round_meters(offcut_len - length_m)
                        reused_op_num = len(slits_result) + 1
                        # Chute de chute : on repart du reste laissé par la tôle précédente
                        parent_op_idx = offcut.last_op_index or offcut.op_index
                        available_width = offcut.remaining_width

                        residual_scrap = available_width - comb.used_width
                        offcut.remaining_width = residual_scrap
                        # Reste de la reprise (largeur restante × longueur utile) : rangé comme la chute
                        # d'une feuille neuve s'il fait au moins 100 mm × 1 m. S'il est repris plus tard
                        # (chute de chute), il passe en « Réemployée » comme la chute d'une feuille neuve.
                        rest_ref = _rangeable_scrap_ref(spec, residual_scrap, length_m)

                        # Mise à jour de la chute parente : elle est réemployée dans l'atelier
                        offcut.parent_slit.suggested_scrap_ref = (
                            f"{offcut.scrap_ref} (Réemployée dans OP #{reused_op_num})"
                            if offcut.scrap_ref
                            else f"Chute OP #{parent_op_idx} (Réemployée)"
                        )
                        # La chute de l'OP parente est désormais façonnée : elle ne compte plus comme chute libre
                        offcut.parent_slit.is_scrap_reusable = False
                        offcut.parent_slit.scrap_reused_by_op_index = reused_op_num
                        reused_scrap_id = offcut.scrap_id
                        # Trop petite pour le rack, une chute ne peut pas être gardée : elle serait perdue
                        can_keep = _rangeable_scrap_ref(spec, available_width, offcut_len) is not None
                        offcut.scrap_id = _scrap_id(reused_scrap_id, length_m, _devs(comb.packed))

                        reused_slit = SlitNestResultModel(
                                mother_width=available_width,
                                mother_length=length_m,
                                material=spec.name,
                                strips=_group_strips(comb.packed),
                                used_width=comb.used_width,
                                scrap_width=residual_scrap,
                                is_scrap_reusable=rest_ref is not None,
                                suggested_scrap_ref=rest_ref,
                                source_type="REUSED_OFFCUT",
                                source_label=f"Chute {available_width} mm × {offcut_len:.2f} m (Issue de OP #{parent_op_idx})",
                                source_op_index=parent_op_idx,
                                original_offcut_length=offcut_len,
                                offcut_cut_length=offcut_cut_len,
                                parent_scrap_ref=offcut.scrap_ref,
                                reused_scrap_id=reused_scrap_id if can_keep else None,
                                kept_scrap_id=offcut.scrap_id if rest_ref and offcut.scrap_id in kept_scrap_ids else None,
                            )
                        slits_result.append(reused_slit)
                        slit_min_orders.append(min(c.order for c in comb.packed))
                        # La prochaine reprise de cette chute partira du reste de celle-ci
                        offcut.parent_slit = reused_slit
                        offcut.last_op_index = reused_op_num
                        offcut.current_length = length_m

            for chosen_mother_width, combination in _plan_new_sheets(remaining_cuts, candidate_widths, budget):
                # Étape 4 : Qualification des chutes réutilisables d'atelier (>= 100mm et >= 1.0m)
                scrap_ref = _rangeable_scrap_ref(spec, combination.scrap_width, length_m)
                is_reusable = scrap_ref is not None

                new_slit = SlitNestResultModel(
                    mother_width=chosen_mother_width,
                    mother_length=length_m,
                    material=spec.name,
                    strips=_group_strips(combination.packed),
                    used_width=combination.used_width,
                    scrap_width=combination.scrap_width,
                    is_scrap_reusable=is_reusable,
                    suggested_scrap_ref=scrap_ref,
                    source_type="MOTHER_COIL",
                    source_label=None,
                    source_op_index=None,
                    original_offcut_length=None,
                    offcut_cut_length=None,
                    parent_scrap_ref=None,
                )
                slits_result.append(new_slit)
                slit_min_orders.append(min(c.order for c in combination.packed))

                # Si cette opération génère une chute réutilisable, on la rend disponible pour les longueurs suivantes
                if is_reusable and use_generated_scraps:
                    sheet = (length_m, chosen_mother_width, _devs(combination.packed))
                    same_sheets[sheet] += 1
                    scrap_id = _scrap_id(spec.name, *sheet, same_sheets[sheet])
                    if scrap_id in kept_scrap_ids:
                        new_slit.kept_scrap_id = scrap_id
                    available_offcuts.append(
                        AvailableGeneratedOffcut(
                            op_index=len(slits_result),
                            material=spec.name,
                            width=combination.scrap_width,
                            length=length_m,
                            scrap_ref=scrap_ref,
                            parent_slit=new_slit,
                            remaining_width=combination.scrap_width,
                            scrap_id=scrap_id,
                        )
                    )

        # Feuilles de la matière dans l'ordre de saisie, références OP renumérotées
        _sort_block_by_entry_order(slits_result, slit_min_orders, block_start)

    return slits_result


def _slit_yield_percents(slits: list[SlitNestResultModel]) -> list[float]:
    """
    Rendement de chaque tôle du plan de coupe (%), dans l'ordre de slits.

    Une chute reprise n'est pas de la perte : les pièces coupées dans les reprises d'une tôle
    (chute de chute comprise) comptent pour la tôle d'où vient la chute.
    Rendement = (largeur utilisée × longueur + surface des pièces des reprises qui en descendent)
                / (largeur × longueur de la tôle).
    Pour une reprise, la tôle est la chute reprise (largeur reprise × longueur utile).
    Sans reprise : largeur utilisée / largeur, exactement comme avant.
    Jamais plus de 100 % : une reprise est plus courte que la tôle d'où elle vient et ne prend
    que la largeur de chute que celle-ci laisse.
    """
    # Surface (mm × m) des pièces coupées dans les reprises qui descendent de chaque tôle.
    # Une reprise vient toujours après la tôle dont elle reprend le reste : on remonte la liste.
    reprises_area = [0.0] * len(slits)
    for k in range(len(slits) - 1, -1, -1):
        slit = slits[k]
        parent = (slit.source_op_index or 0) - 1
        if slit.source_type == "REUSED_OFFCUT" and 0 <= parent < k:
            reprises_area[parent] += slit.used_width * slit.mother_length + reprises_area[k]

    yields: list[float] = []
    for slit, area in zip(slits, reprises_area):
        if slit.mother_width <= 0 or slit.mother_length <= 0:
            yields.append(0.0)
            continue
        # Largeur équivalente : bandes de la tôle + pièces des reprises ramenées à sa longueur
        used_equivalent = slit.used_width + area / slit.mother_length
        yields.append(round(used_equivalent / slit.mother_width * 100, 1))
    return yields


def run_nesting_optimization(request: OptimizationRequest) -> OptimizationResponse:
    """
    Exécute l'optimisation complète de refente et calepinage selon Section 3.3.
    """
    timestamp = time.time()
    order_id = f"OPT-{int(timestamp)}"

    # Pièces hors découpe (bobine saisie à la main) : absentes du plan, des bobines et de tous les totaux
    pieces = [p for p in request.pieces if p.source_type != "MANUEL"]
    manual_total_pieces = sum(p.quantity for p in request.pieces if p.source_type == "MANUEL")

    # Aplatissement des pièces : séparation bobine mère vs chute de rack directe
    manual_rack_scraps: list[AppliedWorkshopScrapModel] = []
    all_cuts: list[FlattenedCut] = []
    cut_counter = 1

    # Les pièces arrivent dans l'ordre de saisie : son rang suit chaque coupe
    for entry_order, p in enumerate(pieces):
        p_mat_spec = resolve_material_spec(p.material if p.material else request.material)
        if p.source_type == "RACK_SCRAP":
            matching_rack_scrap = next(
                (w for w in RACK_SCRAP_WIDTHS if w >= p.dev),
                max(250, p.dev),
            )
            for _ in range(p.quantity):
                manual_rack_scraps.append(
                    AppliedWorkshopScrapModel(
                        piece_id=p.id,
                        piece_label=p.label,
                        piece_dev=p.dev,
                        piece_length=round_meters(p.length),
                        scrap_dev=matching_rack_scrap,
                        material=p_mat_spec.name,
                    )
                )
        else:
            # Feuilles de 6 m maximum : une pièce plus longue est coupée en parts égales
            segments = split_to_max_sheet_length(p.length)
            # Feuille seule : seulement pour une pièce de bobine (drapeau ignoré ailleurs)
            dedicated = p.dedicated_sheet and p.source_type in (None, "BOBINE")
            for _ in range(p.quantity):
                for seg_len in segments:
                    all_cuts.append(
                        FlattenedCut(
                            id=f"cut-{cut_counter}",
                            piece_id=p.id,
                            label=p.label,
                            dev=p.dev,
                            length=seg_len,
                            material=p_mat_spec.name,
                            order=entry_order,
                            dedicated=dedicated,
                        )
                    )
                    cut_counter += 1

    exact_budget = _ExactBudget()  # recherche exacte : temps cumulé borné pour toute la requête
    kept_scrap_ids = frozenset(request.kept_scrap_ids)
    # 1. Calcul de base ("baseline" sur tôles mères pour les pièces non passées en chute)
    if all_cuts:
        baseline_slits = _pack_cuts_into_mother_coils(
            cuts_to_pack=all_cuts,
            requested_mother_widths=request.available_mother_widths,
            use_generated_scraps=request.use_generated_scraps,
            widths_by_material=request.mother_widths_by_material,
            exact_budget=exact_budget,
            kept_scrap_ids=kept_scrap_ids,
        )
    else:
        baseline_slits = []

    # 2. Étape 5 : Détection des opportunités de substitution par chutes de rack
    # Si une tôle mère entière est débitée pour une seule bande isolée, si perte >= 35%,
    # ou si toutes les bandes sont de largeur <= 250 mm avec chute
    proposals: list[WorkshopScrapProposalModel] = []

    for idx, slit in enumerate(baseline_slits):
        if slit.dedicated_sheet:
            continue  # feuille seule : jamais remplacée par une chute de rack
        total_strips_count = sum(s.qty for s in slit.strips)
        is_single_strip = total_strips_count == 1
        is_high_waste = slit.scrap_width >= (slit.mother_width * 0.35)
        all_strips_small = all(s.dev <= 250 for s in slit.strips) and slit.scrap_width > 0

        if is_single_strip or is_high_waste or all_strips_small:
            for strip in slit.strips:
                if strip.dev <= 250:
                    matching_rack_scrap = next(
                        (w for w in RACK_SCRAP_WIDTHS if w >= strip.dev),
                        250,
                    )
                    spec = resolve_material_spec(strip.material)
                    area_saved = calculate_surface_m2(float(slit.mother_width), slit.mother_length)
                    weight_saved = calculate_weight_kg(
                        float(slit.mother_width), slit.mother_length, spec.surface_density_kg_m2
                    )

                    for q in range(strip.qty):
                        prop_label = f"{strip.label} (#{q+1})" if strip.qty > 1 else strip.label
                        proposals.append(
                            WorkshopScrapProposalModel(
                                id=f"prop-{strip.piece_id}-{idx}-{q}",
                                piece_id=strip.piece_id,
                                piece_label=prop_label,
                                piece_dev=strip.dev,
                                piece_length=strip.length,
                                recommended_scrap_dev=matching_rack_scrap,
                                material=strip.material,
                                reason=(
                                    f"Évite de débiter une feuille mère complète de {slit.mother_width} mm × "
                                    f"{slit.mother_length} m ({strip.material}) pour cette pièce "
                                    f"(perte évitée de {slit.scrap_width} mm)."
                                ),
                                mother_width_saved=slit.mother_width,
                                mother_length_saved=slit.mother_length,
                                area_saved_m2=area_saved,
                                weight_saved_kg=weight_saved,
                            )
                        )

    # 3. Application des substitutions de chutes de rack si activée
    applied_scraps: list[AppliedWorkshopScrapModel] = list(manual_rack_scraps)
    final_slits = baseline_slits
    accepted_ids = set(request.accepted_proposal_ids or [])

    cuts_fulfilled_by_rack: set[str] = set()
    if request.use_workshop_scraps and proposals:
        # Seules les propositions acceptées par l'opérateur sont appliquées (aucune acceptée = aucune) :
        # elles partent ensuite en CHUTE vers D365, comme les pièces passées à la main en chute.
        for prop in proposals:
            if prop.id in accepted_ids:
                # Chercher une coupe correspondante non encore affectée
                match_cut = next(
                    (c for c in all_cuts if c.piece_id == prop.piece_id and c.id not in cuts_fulfilled_by_rack),
                    None,
                )
                if match_cut:
                    cuts_fulfilled_by_rack.add(match_cut.id)
                    applied_scraps.append(
                        AppliedWorkshopScrapModel(
                            piece_id=prop.piece_id,
                            piece_label=prop.piece_label,
                            piece_dev=prop.piece_dev,
                            piece_length=prop.piece_length,
                            scrap_dev=prop.recommended_scrap_dev,
                            material=prop.material,
                        )
                    )

        if cuts_fulfilled_by_rack:
            remaining_cuts = [c for c in all_cuts if c.id not in cuts_fulfilled_by_rack]
            final_slits = _pack_cuts_into_mother_coils(
                cuts_to_pack=remaining_cuts,
                requested_mother_widths=request.available_mother_widths,
                use_generated_scraps=request.use_generated_scraps,
                widths_by_material=request.mother_widths_by_material,
                exact_budget=exact_budget,
                kept_scrap_ids=kept_scrap_ids,
            )

    # Déterminer la liste des propositions à renvoyer à l'opérateur
    # (aucune appliquée : les propositions du calcul de base, dont les ids peuvent être acceptés)
    if not request.use_workshop_scraps or not cuts_fulfilled_by_rack:
        returned_proposals = proposals
    else:
        # Vérifier si des pièces résiduelles <= 250 mm sont encore seules sur une tôle mère
        returned_proposals = []
        for f_idx, f_slit in enumerate(final_slits):
            if f_slit.dedicated_sheet:
                continue  # feuille seule : jamais remplacée par une chute de rack
            f_total_strips = sum(s.qty for s in f_slit.strips)
            f_is_single = f_total_strips == 1
            f_is_high_waste = f_slit.scrap_width >= (f_slit.mother_width * 0.35)
            f_all_small = all(s.dev <= 250 for s in f_slit.strips) and f_slit.scrap_width > 0

            if f_is_single or f_is_high_waste or f_all_small:
                for strip in f_slit.strips:
                    if strip.dev <= 250:
                        matching_rack_scrap = next(
                            (w for w in RACK_SCRAP_WIDTHS if w >= strip.dev),
                            250,
                        )
                        spec = resolve_material_spec(strip.material)
                        area_saved = calculate_surface_m2(float(f_slit.mother_width), f_slit.mother_length)
                        weight_saved = calculate_weight_kg(
                            float(f_slit.mother_width), f_slit.mother_length, spec.surface_density_kg_m2
                        )
                        for q in range(strip.qty):
                            prop_label = f"{strip.label} (#{q+1})" if strip.qty > 1 else strip.label
                            returned_proposals.append(
                                WorkshopScrapProposalModel(
                                    id=f"prop-res-{strip.piece_id}-{f_idx}-{q}",
                                    piece_id=strip.piece_id,
                                    piece_label=prop_label,
                                    piece_dev=strip.dev,
                                    piece_length=strip.length,
                                    recommended_scrap_dev=matching_rack_scrap,
                                    material=strip.material,
                                    reason=(
                                        f"Pièce résiduelle de {strip.dev} mm : peut être prélevée en chute de rack de "
                                        f"{matching_rack_scrap} mm pour éviter de débiter une tôle mère entière de "
                                        f"{f_slit.mother_width} mm (perte résiduelle de {f_slit.scrap_width} mm)."
                                    ),
                                    mother_width_saved=f_slit.mother_width,
                                    mother_length_saved=f_slit.mother_length,
                                    area_saved_m2=area_saved,
                                    weight_saved_kg=weight_saved,
                                )
                            )

    # 4. Calculs des métriques de synthèse avec déterminisme numérique
    total_net_surface = 0.0
    net_weight_acc = 0.0

    for p in pieces:
        p_spec = resolve_material_spec(p.material if p.material else request.material)
        p_surf = (p.dev / 1000.0) * p.length * p.quantity
        total_net_surface += p_surf
        net_weight_acc += p_surf * p_spec.surface_density_kg_m2

    total_gross_surface = 0.0
    gross_weight_acc = 0.0
    reused_offcuts_count = 0

    for slit in final_slits:
        if slit.source_type == "REUSED_OFFCUT":
            reused_offcuts_count += 1
            continue  # Ne pas recompter la surface brute : issue d'une tôle mère déjà comptée
        s_spec = resolve_material_spec(slit.material)
        slit_surf = (slit.mother_width / 1000.0) * slit.mother_length
        total_gross_surface += slit_surf
        gross_weight_acc += slit_surf * s_spec.surface_density_kg_m2

    # Feuilles neuves seulement : la matière sortie de la machine, décomptée du stock à l'encodage
    new_sheet_surface = total_gross_surface
    stock_scrap_pieces_surface = 0.0

    for scrap in applied_scraps:
        stock_scrap_pieces_surface += (scrap.piece_dev / 1000.0) * scrap.piece_length
        scrap_spec = resolve_material_spec(scrap.material)
        sc_surf = (scrap.scrap_dev / 1000.0) * scrap.piece_length
        total_gross_surface += sc_surf
        gross_weight_acc += sc_surf * scrap_spec.surface_density_kg_m2

    # Chutes à ranger : chute d'une feuille neuve ou reste d'une reprise, chacune une seule fois
    # (une chute reprise passe en « Réemployée » et n'est plus à ranger : seul le dernier reste compte),
    # plus le bout tronçonné en tête de chaque reprise (largeur reprise × longueur coupée), jamais repris.
    # Chaque chute est rangée en bandes du rack ; la part sous 100 mm qui reste est de la perte.
    # Poids d'une chute = surface des bandes × poids au m² de la matière (épaisseur × densité).
    empty_cut: tuple[tuple[int, ...], int] = ((), 0)
    slit_rack_cuts = [rack_scrap_cut(s.scrap_width) if s.is_scrap_reusable else empty_cut for s in final_slits]
    reusable_scraps: list[_ReusableScrap] = []
    for op_num, (slit, (rack_widths, rack_loss)) in enumerate(zip(final_slits, slit_rack_cuts), start=1):
        slit_spec = resolve_material_spec(slit.material)
        if slit.source_type == "REUSED_OFFCUT" and slit.offcut_cut_length:
            head_ref = _rangeable_scrap_ref(slit_spec, slit.mother_width, slit.offcut_cut_length)
            if head_ref is not None:
                reusable_scraps.append(_reusable_scrap(
                    head_ref, slit_spec, slit.mother_width, slit.offcut_cut_length,
                    f"Bout tronçonné en tête de OP #{op_num}", rack_scrap_cut(slit.mother_width),
                ))
        if rack_widths and slit.suggested_scrap_ref:
            reusable_scraps.append(_reusable_scrap(
                slit.suggested_scrap_ref, slit_spec, slit.scrap_width, slit.mother_length,
                f"Reste de OP #{op_num}", (rack_widths, rack_loss),
            ))
    reusable_scrap_surface = sum(sc.surface_m2_exact for sc in reusable_scraps)
    reusable_scrap_bands = sum(len(sc.rack_widths_mm) for sc in reusable_scraps)  # total « Chutes à ranger »
    reusable_scrap_weight = sum(sc.weight_kg_exact for sc in reusable_scraps)

    net_loss_surface = max(0.0, total_gross_surface - total_net_surface - reusable_scrap_surface)

    # Taux de rendement matière (%) : m² de pièces faites dans les feuilles neuves / m² de feuilles neuves sorties.
    # Les pièces faites dans une reprise de chute de ce plan (chute de chute comprise) comptent comme utilisées :
    # elles sont coupées dans une feuille neuve. Seul le reste non repris d'une chute créée (même rangé) compte
    # comme de la perte. Les pièces faites dans une chute du stock (rack) sont hors calcul (ni au-dessus ni en
    # dessous) : le taux reste entre 0 et 100 %.
    new_sheet_pieces_surface = max(0.0, total_net_surface - stock_scrap_pieces_surface)
    if new_sheet_surface > 0:
        efficiency_rate = round(
            (new_sheet_pieces_surface / new_sheet_surface) * 100.0,
            1,
        )
    else:
        efficiency_rate = 100.0

    reused_note = (
        f" · {reused_offcuts_count} pièce(s) façonnée(s) directement dans les chutes de débits plus longs."
        if reused_offcuts_count > 0
        else ""
    )
    summary_msg = (
        f"Optimisation terminée : {len(pieces)} repères usinés. "
        f"Rendement matière de {efficiency_rate}% "
        f"({round(total_net_surface, 2)} m² nets sur {round(total_gross_surface, 2)} m² bruts). "
        f"Poids total de débit : {round(gross_weight_acc, 2)} kg.{reused_note}"
    )

    # Rendement et surface de chaque tôle, pour le plan de découpe (reprises de chute comptées),
    # découpage de sa chute à ranger en bandes du rack, cotes des passes et nature de la chute (plan imprimé)
    still_kept = {slit.kept_scrap_id for slit in final_slits}
    lost_kept_scrap_ids = (
        [scrap_id for scrap_id in dict.fromkeys(request.kept_scrap_ids) if scrap_id not in still_kept]
        if request.use_generated_scraps
        else []
    )

    slit_yields = _slit_yield_percents(final_slits)
    final_slits = [
        s.model_copy(update={
            "yield_percent": slit_yield,
            "mother_surface_m2": calculate_surface_m2(float(s.mother_width), s.mother_length),
            "scrap_rack_widths_mm": list(rack_widths),
            "scrap_rack_loss_mm": rack_loss,
            "cut_positions": _cut_positions(s.strips),
            "scrap_kind": _scrap_kind(s),
        })
        for s, slit_yield, (rack_widths, rack_loss) in zip(final_slits, slit_yields, slit_rack_cuts)
    ]
    sheets_recap, sheets_recap_totals = build_sheets_recap(final_slits)
    cut_coils, cut_chute_pieces = build_cut_coils(sheets_recap, applied_scraps)

    # Totaux des pièces demandées (liste de l'Optimiseur, fiche d'atelier)
    input_total_pieces = sum(p.quantity for p in pieces)
    input_total_length_m = round_meters(sum(p.length * p.quantity for p in pieces))
    input_total_surface_m2 = round(sum(p.dev / 1000 * p.length * p.quantity for p in pieces), 2)

    return OptimizationResponse(
        order_id=order_id,
        timestamp=timestamp,
        material_efficiency_rate=efficiency_rate,
        total_net_surface_m2=round(total_net_surface, 2),
        total_gross_surface_m2=round(total_gross_surface, 2),
        new_sheet_surface_m2=round(new_sheet_surface, 2),
        new_sheet_pieces_surface_m2=round(new_sheet_pieces_surface, 2),
        reusable_scrap_surface_m2=round(reusable_scrap_surface, 2),
        reusable_scrap_bands_count=reusable_scrap_bands,
        reusable_scrap_weight_kg=round(reusable_scrap_weight, 2),
        reusable_scraps=[sc.model for sc in reusable_scraps],
        net_loss_surface_m2=round(net_loss_surface, 2),
        net_weight_kg=round(net_weight_acc, 2),
        gross_weight_kg=round(gross_weight_acc, 2),
        slits=final_slits,
        workshop_scrap_proposals=returned_proposals,
        applied_workshop_scraps=applied_scraps,
        summary_message=summary_msg,
        sheets_recap=sheets_recap,
        input_total_pieces=input_total_pieces,
        manual_total_pieces=manual_total_pieces,
        input_total_length_m=input_total_length_m,
        input_total_surface_m2=input_total_surface_m2,
        sheets_recap_totals=sheets_recap_totals,
        sheets_cumul=build_sheets_cumul(sheets_recap),
        cut_coils=cut_coils,
        cut_chute_pieces=cut_chute_pieces,
        lost_kept_scrap_ids=lost_kept_scrap_ids,
    )
