"""
Moteur du tableau du calculateur Pièce.
- encode_pieces : valide un lot de pièces déjà décomposées (import IA, auto-métrage).
- summarize_pieces : vue par développement, grille des bornes, totaux par matière
  et par famille, parts en %, repères « même développement ».
Fonctions pures, sans dépendance web.

Règles de calcul (identiques à l'interface avant migration) :
- vue par développement et totaux par matière : au développement réel (net) ;
- grille des bornes : longueurs et surface à la largeur de la borne ; poids affiché par ligne
  (weight_net_kg) au développement réel (décision du 2026-12-02 ; weight_kg à la borne reste
  rendu mais n'est plus affiché) ;
- surface et poids affichés en haut / pied de tableau : nets, au développement réel
  (décision du 2026-11-17 ; totals.surface_bound_m2 reste rendu mais n'est plus affiché).

Matière par type de façonnage (2026-12-12) :
- une matière = une clé de groupe D365 (nom officiel ou « TYPE · MATIERE · EPAISSEUR ») ;
- bornes du type de la matière ; grille = union des bornes des types présents (les 19 si aucune
  saisie ou FSM/FSMALU seuls) ; JD à développé interdit : invalid_entries, hors grille et totaux ;
- poids et famille par le métal (official) ; sans métal : poids None, famille AUTRE, hors totaux
  de poids (totals.materials_without_weight).
"""

from app.core.constants import (
    D365_FACONNAGE_BOUNDS,
    calculate_surface_m2,
    round_meters,
)
from app.models.coils import MetalFamily
from app.models.pieces import FastEncoderEntryResponse
from app.models.pieces_summary import (
    PieceBoundRow,
    PieceCutDetail,
    PieceDevRow,
    PieceEncodeItem,
    PieceEntryBound,
    PieceFamilyTotals,
    PieceInvalidEntry,
    PieceMaterialSummary,
    PiecesSummaryResponse,
    PieceSummaryEntry,
    PieceTotals,
)
from app.services.material_ref import (
    DevNotAllowedError,
    MaterialRef,
    UnknownMaterialError,
    bounds_for,
    matched_bound,
    net_weight_kg,
    ref_from_text,
    ref_spec,
    weight_known,
)
from app.services.reference_service import spec_family


def _family(ref: MaterialRef) -> MetalFamily:
    return spec_family(ref_spec(ref))


def _round2(values: list[float | None]) -> float:
    return round(sum(v for v in values if v is not None), 2)


def _percent(length_m: float, total_m: float) -> float:
    return round(length_m / total_m * 100, 1) if total_m > 0 else 0.0


def encode_pieces(items: list[PieceEncodeItem]) -> list[FastEncoderEntryResponse]:
    """
    Valide et calcule un lot de pièces (même résultat qu'une saisie rapide), aux bornes du type
    de chaque matière. Développé interdit par le type (JD) : tout le lot est refusé, avec chaque ligne.
    """
    results: list[FastEncoderEntryResponse] = []
    refused: list[str] = []
    for item in items:
        name = item.label or "pièce"
        dev = round(item.dev)
        if dev <= 0:
            raise ValueError(f"Développé invalide ({item.dev} mm) pour '{name}'")
        unit_length_m = round_meters(item.unit_length_m)
        if unit_length_m <= 0:
            raise ValueError(f"Longueur invalide pour '{name}'")
        total_length_m = round_meters(unit_length_m * item.quantity)
        ref, _ = ref_from_text(item.material)
        try:
            bound = matched_bound(ref, dev)
        except DevNotAllowedError as exc:
            refused.append(f"'{name}' : {exc}")
            continue
        results.append(
            FastEncoderEntryResponse(
                raw_input=item.label or f"{dev}/{item.quantity}*{unit_length_m}",
                dev=dev,
                unit_length_m=unit_length_m,
                quantity=item.quantity,
                total_length_m=total_length_m,
                matched_bound=bound,
                is_chute=False,
                is_auto_breakdown=False,
                surface_net_m2=calculate_surface_m2(float(dev), total_length_m),
                weight_net_kg=net_weight_kg(ref, float(dev), total_length_m),
                material=ref.key,
            )
        )
    if refused:
        raise DevNotAllowedError(" ; ".join(refused))
    return results


def summarize_pieces(entries: list[PieceSummaryEntry]) -> PiecesSummaryResponse:
    """
    Calcule le tableau du calculateur Pièce (saisies de la plus ancienne à la plus récente).
    Matière inconnue (clé illisible, hors liste, texte libre sans alias) : saisie dans invalid_entries.
    """
    refs: dict[str, MaterialRef] = {}
    unknown: dict[str, str] = {}
    for e in entries:
        if e.material not in refs and e.material not in unknown:
            try:
                refs[e.material], _ = ref_from_text(e.material)
            except UnknownMaterialError as exc:
                unknown[e.material] = str(exc)
    ref_of = {ref.key: ref for ref in refs.values()}

    # Saisies valides (matière = clé de groupe) et leur borne ; JD à développé interdit à part
    valid: list[PieceSummaryEntry] = []
    valid_bounds: list[int] = []
    invalid_entries: list[PieceInvalidEntry] = []
    for e in entries:
        if e.material in unknown:
            invalid_entries.append(
                PieceInvalidEntry(id=e.id, material=e.material, dev=e.dev, message=unknown[e.material])
            )
            continue
        ref = refs[e.material]
        try:
            bound = matched_bound(ref, e.dev)
        except DevNotAllowedError as exc:
            invalid_entries.append(PieceInvalidEntry(id=e.id, material=ref.key, dev=e.dev, message=str(exc)))
            continue
        valid.append(e if e.material == ref.key else e.model_copy(update={"material": ref.key}))
        valid_bounds.append(bound)
    entries = valid

    total_length = round_meters(sum(e.unit_length_m * e.quantity for e in entries))

    # Développements présents dans plusieurs matières
    materials_by_dev: dict[int, list[str]] = {}
    for e in entries:
        mats = materials_by_dev.setdefault(e.dev, [])
        if e.material not in mats:
            mats.append(e.material)

    def cut(e: PieceSummaryEntry) -> PieceCutDetail:
        return PieceCutDetail(
            id=e.id,
            dev=e.dev,
            quantity=e.quantity,
            unit_length_m=e.unit_length_m,
            is_shared_dev=len(materials_by_dev[e.dev]) > 1,
        )

    def length_of(group: list[PieceSummaryEntry]) -> float:
        return round_meters(sum(e.unit_length_m * e.quantity for e in group))

    # --- Vue par développement réel
    dev_groups: dict[tuple[int, str], list[PieceSummaryEntry]] = {}
    for e in entries:
        dev_groups.setdefault((e.dev, e.material), []).append(e)

    dev_rows: list[PieceDevRow] = []
    for (dev, material), group in sorted(dev_groups.items()):
        ref = ref_of[material]
        length_m = length_of(group)
        others = [m for m in materials_by_dev[dev] if m != material]
        dev_rows.append(
            PieceDevRow(
                dev=dev,
                bound=matched_bound(ref, dev),
                material=material,
                family=_family(ref),
                quantity=sum(e.quantity for e in group),
                length_m=length_m,
                surface_m2=calculate_surface_m2(float(dev), length_m),
                weight_kg=net_weight_kg(ref, float(dev), length_m),
                percent=_percent(length_m, total_length),
                is_shared_dev=len(others) > 0,
                shared_with_materials=others,
                cuts=[cut(e) for e in group],
            )
        )

    # --- Grille des bornes (union des bornes des types présents ; une ligne par borne et par matière,
    # bornes vides comprises ; une matière n'a de lignes qu'à ses propres bornes)
    grid = sorted({b for ref in ref_of.values() for b in bounds_for(ref)}) or list(D365_FACONNAGE_BOUNDS["FSM"])
    bound_groups: dict[int, dict[str, list[PieceSummaryEntry]]] = {b: {} for b in grid}
    for e, bound in zip(entries, valid_bounds):
        bound_groups[bound].setdefault(e.material, []).append(e)

    bound_rows: list[PieceBoundRow] = []
    for bound in grid:
        by_material = bound_groups[bound]
        if not by_material:
            bound_rows.append(
                PieceBoundRow(
                    bound=bound, material="", family="AUTRE", is_empty=True, quantity=0,
                    length_m=0.0, surface_m2=0.0, weight_kg=0.0, weight_net_kg=0.0, percent=0.0,
                    is_multi_material_bound=False, has_shared_dev=False, cuts=[],
                )
            )
            continue
        for material, group in sorted(by_material.items()):
            ref = ref_of[material]
            length_m = length_of(group)
            cuts = [cut(e) for e in group]
            bound_rows.append(
                PieceBoundRow(
                    bound=bound,
                    material=material,
                    family=_family(ref),
                    is_empty=False,
                    quantity=sum(e.quantity for e in group),
                    length_m=length_m,
                    surface_m2=calculate_surface_m2(float(bound), length_m),
                    weight_kg=net_weight_kg(ref, float(bound), length_m),
                    # Poids affiché : somme des lignes « par développement » de cette borne et matière
                    # (dév réel, mêmes arrondis que totals.weight_net_kg : les lignes font le total)
                    weight_net_kg=_round2(
                        [r.weight_kg for r in dev_rows if r.bound == bound and r.material == material]
                    ) if weight_known(ref) else None,
                    percent=_percent(length_m, total_length),
                    is_multi_material_bound=len(by_material) > 1,
                    has_shared_dev=any(c.is_shared_dev for c in cuts),
                    cuts=cuts,
                )
            )

    # --- Totaux par matière et par famille (nets ; poids des matières avec métal seulement)
    materials: list[PieceMaterialSummary] = []
    for material in sorted({e.material for e in entries}):
        ref = ref_of[material]
        rows = [r for r in dev_rows if r.material == material]
        length_m = round_meters(sum(r.length_m for r in rows))
        materials.append(
            PieceMaterialSummary(
                material=material,
                family=_family(ref),
                quantity=sum(r.quantity for r in rows),
                length_m=length_m,
                surface_m2=round(sum(r.surface_m2 for r in rows), 2),
                weight_kg=_round2([r.weight_kg for r in rows]) if weight_known(ref) else None,
                percent=_percent(length_m, total_length),
                faconnage=ref.faconnage,
                matiere_d365=ref.matiere,
                epaisseur_d365=ref.epaisseur,
                official=ref.official,
                cut_available=True,
                metal=ref.metal,
                coil_widths_mm=list(ref_spec(ref).standard_mother_widths_mm),
            )
        )

    def family_totals(family: MetalFamily) -> PieceFamilyTotals:
        rows = [m for m in materials if m.family == family]
        return PieceFamilyTotals(
            quantity=sum(m.quantity for m in rows),
            length_m=round_meters(sum(m.length_m for m in rows)),
            surface_m2=round(sum(m.surface_m2 for m in rows), 2),
            weight_kg=_round2([m.weight_kg for m in rows]),
        )

    filled_bounds = [r for r in bound_rows if not r.is_empty]
    totals = PieceTotals(
        quantity=sum(e.quantity for e in entries),
        length_m=total_length,
        surface_bound_m2=round(sum(r.surface_m2 for r in filled_bounds), 2),
        surface_net_m2=round(sum(r.surface_m2 for r in dev_rows), 2),
        weight_net_kg=_round2([r.weight_kg for r in dev_rows]),
        materials_without_weight=[m.material for m in materials if m.weight_kg is None],
    )

    return PiecesSummaryResponse(
        dev_rows=dev_rows,
        bound_rows=bound_rows,
        materials=materials,
        alu=family_totals("ALU"),
        zinc=family_totals("ZINC"),
        totals=totals,
        entry_bounds=[PieceEntryBound(id=e.id, bound=bound) for e, bound in zip(entries, valid_bounds)],
        invalid_entries=invalid_entries,
    )
