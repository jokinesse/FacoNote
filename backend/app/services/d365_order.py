"""
Commande envoyée vers l'extension « Façonote → D365 ».
build_d365_order assemble, matière par matière, les longueurs DEV des pièces
(pieces-summary) et les bobines de la grille Nomenclature (coil-summary).
Il ne refait aucun calcul : il lit les tableaux de summarize_pieces et summarize_coils.
Fonction pure, sans dépendance web.

Règles :
- pièces seules : message version 1, identique à celui d'avant (groupes material,
  matiere, epaisseur, lengths) ;
- bobines ou chutes envoyées : version 2 (has_pieces, coils, all_articles, chute_m en plus) ;
- bobine sans code AR : pas envoyée, avertissement, le reste part ;
- chute sans bobine : envoyée (la matière a au moins un code AR pour reconnaître la grille) ;
- bobine ou chute qui vaut 0,00 m une fois arrondie : pas envoyée, avertissement ;
- bobine saisie en kilos dans D365 (D365_COIL_ARTICLES_KG) : quantity_kg = poids du
  tableau des bobines (summarize_coils), les mètres restent dans quantity_m ;
- bobines de la découpe (cut_coils) : additionnées aux bobines saisies par summarize_coils
  (même matière et même largeur = une ligne, un seul code AR) ; ses chutes s'ajoutent à chute_m ;
- pièce prise dans une chute de l'atelier (cut_chute_pieces) : sur la ligne CHUTE seulement,
  retirée des DEV.
"""

from app.core.constants import (
    D365_COIL_ARTICLES,
    D365_COIL_ARTICLES_KG,
    D365_MATIERE_LABELS,
    D365_MAX_QUANTITY_M,
    D365_SHEET_ARTICLES,
    DEV_PIECE_BOUNDS,
    d365_coil_article,
    d365_epaisseur_label,
    resolve_material_spec,
)
from app.models.coils import CoilSummaryEntry
from app.models.d365_order import (
    D365OrderCoil,
    D365OrderGroup,
    D365OrderIssue,
    D365OrderResponse,
)
from app.models.pieces_summary import PieceSummaryEntry
from app.services.coil_engine import d365_quantity_m, summarize_coils
from app.services.pieces_engine import summarize_pieces


def _official(material: str) -> str:
    """Nom officiel d'une matière (un alias rejoint sa matière)."""
    return resolve_material_spec(material).name


def _round2(length_m: float) -> float:
    """Arrondi des quantités saisies dans D365 : 2 décimales (même règle que coil-summary)."""
    return d365_quantity_m(length_m)


def _fr(length_m: float) -> str:
    """Longueur pour un message (virgule décimale, ex. 0,004)."""
    return f"{length_m:.3f}".rstrip("0").rstrip(".").replace(".", ",")


# Tolérance sur les mètres retirés des DEV : un demi-millimètre par pièce (longueurs arrondies au mm)
_CUT_TOLERANCE_M = 0.0005


def _remove_cut_chute_pieces(
    pieces: list[PieceSummaryEntry],
    chute_pieces: list[PieceSummaryEntry],
) -> tuple[list[PieceSummaryEntry], list[tuple[str, int]]]:
    """
    Retire des pièces de l'étape 1 celles que la découpe a prises dans les chutes de l'atelier :
    une chute part sur la ligne CHUTE, pas dans les DEV.
    Le retrait se fait en mètres, par matière officielle et développé (les DEV ne comptent que la
    longueur par borne, et la borne ne dépend que du développé). Une saisie entièrement prise
    disparaît ; une saisie entamée garde sa quantité si le reste tombe juste, sinon sa longueur
    unitaire est réduite. Tolérance : 0,5 mm par pièce.
    Rend (pièces restantes, (matière, dév) des chutes introuvables dans la saisie).
    Pièces de l'étape 1 gardées dans leur ordre ; sans chute, la liste est rendue telle quelle.
    """
    if not chute_pieces:
        return pieces, []
    left_m = [p.unit_length_m * p.quantity for p in pieces]
    by_key: dict[tuple[str, int], list[int]] = {}
    for i, p in enumerate(pieces):
        by_key.setdefault((_official(p.material), p.dev), []).append(i)
    missing: list[tuple[str, int]] = []
    for chute in chute_pieces:
        key = (_official(chute.material), chute.dev)
        need = chute.unit_length_m * chute.quantity
        tolerance = _CUT_TOLERANCE_M * chute.quantity
        # D'abord les saisies de même longueur unitaire, puis les autres
        order = sorted(
            by_key.get(key, []),
            key=lambda i: abs(pieces[i].unit_length_m - chute.unit_length_m) > _CUT_TOLERANCE_M,
        )
        for i in order:
            if need <= tolerance:
                break
            taken = min(left_m[i], need)
            left_m[i] -= taken
            need -= taken
        if need > tolerance and key not in missing:
            missing.append(key)

    remaining: list[PieceSummaryEntry] = []
    for p, left in zip(pieces, left_m):
        total = p.unit_length_m * p.quantity
        tolerance = _CUT_TOLERANCE_M * p.quantity
        if left <= tolerance:
            continue
        if abs(left - total) <= tolerance:
            remaining.append(p)
            continue
        count = round(left / p.unit_length_m)
        if count >= 1 and abs(count * p.unit_length_m - left) <= tolerance:
            remaining.append(p.model_copy(update={"quantity": count}))
        else:
            remaining.append(p.model_copy(update={"unit_length_m": left / p.quantity}))
    return remaining, missing


def build_d365_order(
    order_number: str,
    pieces: list[PieceSummaryEntry],
    coils: list[CoilSummaryEntry],
    cut_coils: list[CoilSummaryEntry] | None = None,
    cut_chute_pieces: list[PieceSummaryEntry] | None = None,
) -> D365OrderResponse:
    """
    Assemble la commande pour l'extension (groupes par matière, erreurs, avertissements).
    cut_coils : bobines et chutes de la découpe, additionnées aux bobines saisies (une ligne par
    matière et largeur, une CHUTE par matière). cut_chute_pieces : pièces de la découpe prises dans
    les chutes, retirées des DEV. Sans eux, résultat identique à avant.
    """
    errors: list[D365OrderIssue] = []
    warnings: list[D365OrderIssue] = []

    pieces, missing = _remove_cut_chute_pieces(pieces, cut_chute_pieces or [])
    if missing:
        where = ", ".join(f"{material} dév {dev}" for material, dev in missing)
        errors.append(
            D365OrderIssue(
                material=missing[0][0] if len(missing) == 1 else None,
                code="CUT_PIECES_MISMATCH",
                message=(
                    f"Envoi refusé : pièces passées en chute dans la découpe introuvables dans la saisie ({where}). "
                    "Refaites la découpe."
                ),
            )
        )
    coils = coils + (cut_coils or [])

    if not pieces and not coils:
        errors.append(D365OrderIssue(material=None, code="EMPTY", message="Rien à envoyer : ni pièce ni bobine."))
        return D365OrderResponse(
            order_number=order_number, version=1, groups=[], errors=errors, warnings=warnings
        )

    # --- Pièces : tableau des bornes du calculateur Pièce, par matière officielle
    normalized_pieces = [p.model_copy(update={"material": _official(p.material)}) for p in pieces]
    piece_summary = summarize_pieces(normalized_pieces) if normalized_pieces else None
    piece_materials = [m.material for m in piece_summary.materials] if piece_summary else []

    lengths_by_material: dict[str, dict[str, float]] = {}
    unknown_labels: list[str] = []
    for material in piece_materials:
        if D365_MATIERE_LABELS.get(material) is None:
            unknown_labels.append(material)
            continue
        assert piece_summary is not None
        lengths: dict[str, float] = {}
        for bound in DEV_PIECE_BOUNDS:
            bound_row = next(
                (
                    r for r in piece_summary.bound_rows
                    if r.bound == bound and r.material == material and not r.is_empty
                ),
                None,
            )
            # Longueur brute du tableau des bornes (pas d'arrondi : message v1 inchangé)
            lengths[str(bound)] = bound_row.length_m if bound_row else 0
        lengths_by_material[material] = lengths

    if unknown_labels:
        errors.append(
            D365OrderIssue(
                material=None,
                code="NO_MATIERE_LABEL",
                message=(
                    f"Envoi refusé : libellé D365 pas encore connu pour {', '.join(unknown_labels)}. "
                    "Retirez ces saisies ou demandez l'ajout du libellé."
                ),
            )
        )

    # --- Bobines et chutes : tableau du calculateur Bobine (déjà par matière officielle)
    coils_by_material: dict[str, list[D365OrderCoil]] = {}
    chute_by_material: dict[str, float] = {}
    if coils:
        coil_summary = summarize_coils(coils)
        skipped_widths: dict[str, list[int]] = {}
        for row in sorted((r for r in coil_summary.rows if not r.is_empty), key=lambda r: (r.material, r.width)):
            article = d365_coil_article(row.material, row.width)
            if article is None:
                skipped_widths.setdefault(row.material, []).append(row.width)
                continue
            quantity_m = _round2(row.length_m)
            if quantity_m <= 0:
                warnings.append(
                    D365OrderIssue(
                        material=row.material,
                        code="ROUNDS_TO_ZERO",
                        message=(
                            f"{row.material} : bobine {row.width} de {_fr(row.length_m)} m, "
                            "trop courte, non envoyée."
                        ),
                    )
                )
                continue
            if quantity_m > D365_MAX_QUANTITY_M:
                errors.append(
                    D365OrderIssue(
                        material=row.material,
                        code="QUANTITY_TOO_LARGE",
                        message=(
                            f"Envoi refusé : {row.material} : bobine {row.width} de {_fr(quantity_m)} m, "
                            f"trop longue ({_fr(D365_MAX_QUANTITY_M)} m au plus). Vérifiez la saisie."
                        ),
                    )
                )
            quantity_kg = row.weight_kg if article in D365_COIL_ARTICLES_KG else None
            coils_by_material.setdefault(row.material, []).append(
                D365OrderCoil(width_mm=row.width, article=article, quantity_m=quantity_m, quantity_kg=quantity_kg)
            )
        skipped_chutes: list[str] = []
        for chute in coil_summary.chutes:
            if chute.material in D365_COIL_ARTICLES:
                chute_m = _round2(chute.length_m)
                if chute_m <= 0:
                    warnings.append(
                        D365OrderIssue(
                            material=chute.material,
                            code="ROUNDS_TO_ZERO",
                            message=f"{chute.material} : chute de {_fr(chute.length_m)} m, trop courte, non envoyée.",
                        )
                    )
                    continue
                if chute_m > D365_MAX_QUANTITY_M:
                    errors.append(
                        D365OrderIssue(
                            material=chute.material,
                            code="QUANTITY_TOO_LARGE",
                            message=(
                                f"Envoi refusé : {chute.material} : chute de {_fr(chute_m)} m, "
                                f"trop longue ({_fr(D365_MAX_QUANTITY_M)} m au plus). Vérifiez la saisie."
                            ),
                        )
                    )
                chute_by_material[chute.material] = chute_m
            else:
                skipped_chutes.append(chute.material)

        for material in sorted(set(skipped_widths) | set(skipped_chutes)):
            widths = skipped_widths.get(material, [])
            has_chute = material in skipped_chutes
            if material in D365_SHEET_ARTICLES:
                warnings.append(
                    D365OrderIssue(
                        material=material,
                        code="SHEET_NOT_COIL",
                        message=(
                            f"{material} : comptée en feuilles dans D365 ({D365_SHEET_ARTICLES[material]}), "
                            "pas en bobine. Non envoyée : à saisir à la main."
                        ),
                    )
                )
            elif material not in D365_COIL_ARTICLES:
                what = "bobines et chutes" if widths and has_chute else "chutes" if has_chute else "bobines"
                warnings.append(
                    D365OrderIssue(
                        material=material,
                        code="NO_COIL_ARTICLE",
                        message=f"{material} : pas de bobine dans D365. {what.capitalize()} non envoyées.",
                    )
                )
            else:
                for width in widths:
                    warnings.append(
                        D365OrderIssue(
                            material=material,
                            code="NO_COIL_ARTICLE",
                            message=f"{material} : pas de bobine {width} dans D365. Non envoyée.",
                        )
                    )

    sends_coils = bool(coils_by_material) or bool(chute_by_material)
    version: int = 2 if sends_coils else 1

    # --- Groupes : une matière avec pièces (libellé connu) ou bobines / chutes envoyées
    group_materials = sorted(set(lengths_by_material) | set(coils_by_material) | set(chute_by_material))
    if not group_materials and not errors:
        errors.append(
            D365OrderIssue(
                material=None,
                code="EMPTY",
                message="Rien à envoyer : aucune pièce ni bobine avec un code D365.",
            )
        )

    groups: list[D365OrderGroup] = []
    for material in group_materials:
        has_pieces = material in lengths_by_material
        label = D365_MATIERE_LABELS.get(material)
        matiere = label
        epaisseur = d365_epaisseur_label(resolve_material_spec(material).thickness_mm) if label else None
        lengths = lengths_by_material.get(material) or {str(b): 0 for b in DEV_PIECE_BOUNDS}
        if version == 1:
            groups.append(D365OrderGroup(material=material, matiere=matiere, epaisseur=epaisseur, lengths=lengths))
            continue
        groups.append(
            D365OrderGroup(
                material=material,
                matiere=matiere,
                epaisseur=epaisseur,
                lengths=lengths,
                has_pieces=has_pieces,
                coils=sorted(coils_by_material.get(material, []), key=lambda c: c.width_mm),
                all_articles=sorted(D365_COIL_ARTICLES.get(material, {}).values()),
                chute_m=chute_by_material.get(material, 0.0),
            )
        )

    return D365OrderResponse(
        order_number=order_number,
        version=2 if version == 2 else 1,
        groups=groups,
        errors=errors,
        warnings=warnings,
    )
