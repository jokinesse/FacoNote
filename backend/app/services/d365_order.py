"""
Commande envoyée vers l'extension « Façonote → D365 ».
build_d365_order assemble, groupe par groupe (une page D365), les longueurs DEV des pièces
(pieces-summary) et les bobines de la grille Nomenclature (coil-summary).
Il ne refait aucun calcul : il lit les tableaux de summarize_pieces et summarize_coils.
Fonction pure, sans dépendance web.

Règles :
- pièces seules : message version 1, identique à celui d'avant (groupes material,
  matiere, epaisseur, lengths) ;
- bobines ou chutes envoyées : version 2 (has_pieces, coils, all_articles, chute_m en plus) ;
- au moins un groupe FSMSPEC, FTO ou JD : version 3 (forme de la version 2 + faconnage), bornes du type
  de chaque groupe, groupes triés par type puis par clé ;
- bobines et chutes : dans le groupe des pièces du même métal, pour une seule ligne pièces + bobines dans
  l'extension (_coil_groups) ; groupe du nom officiel créé sans pièce seulement si aucune pièce n'a ce métal.
  Un seul groupe par métal les porte : jamais le même code AR dans deux groupes ;
- clé de matière illisible ou hors liste, développé interdit (JD), trop de groupes : envoi refusé ;
- code AR choisi par l'opérateur (coil_articles) : celui du tableau des bobines ; choix inconnu ou
  contradictoire : envoi refusé, jamais le code par défaut à la place ;
- bobine sans code AR : pas envoyée, avertissement, le reste part ;
- chute sans bobine : envoyée (la matière a au moins un code AR pour reconnaître la grille) ;
- bobine ou chute qui vaut 0,00 m une fois arrondie : pas envoyée, avertissement ;
- bobine saisie en kilos dans D365 (D365_COIL_ARTICLES_KG) : quantity_kg = poids du
  tableau des bobines (summarize_coils), les mètres restent dans quantity_m ;
- bobines de la découpe (cut_coils) : additionnées aux bobines saisies par summarize_coils
  (même matière et même largeur = une ligne, un seul code AR) ; ses chutes s'ajoutent à chute_m ;
- pièce prise dans une chute de l'atelier (cut_chute_pieces) : sur la ligne CHUTE (cut_coils)
  et toujours dans les DEV ; cut_chute_pieces sert seulement à vérifier qu'elle est dans la saisie.
"""

from typing import Literal

from app.core.constants import (
    D365_COIL_ARTICLES,
    D365_COIL_ARTICLES_KG,
    D365_MAX_GROUPS,
    D365_MAX_QUANTITY_M,
    D365_SHEET_ARTICLES,
    FACONNAGES,
    d365_material_article_codes,
)
from app.models.coils import CoilArticleChoice, CoilSummaryEntry
from app.models.d365_order import (
    D365OrderCoil,
    D365OrderGroup,
    D365OrderIssue,
    D365OrderResponse,
)
from app.models.pieces_summary import PieceSummaryEntry
from app.services.coil_engine import d365_quantity_m, summarize_coils
from app.services.material_ref import (
    MaterialRef,
    NoMetalError,
    UnknownMaterialError,
    bounds_for,
    coil_metal,
    metal_name,
    ref_from_text,
    resolve_ref,
)
from app.services.pieces_engine import summarize_pieces

# Types dont la page a les 19 bornes d'origine : messages versions 1 et 2, sans faconnage
_V1_V2_FACONNAGES = frozenset({"FSM", "FSMALU"})


def _known_pieces(entries: list[PieceSummaryEntry], refused: dict[str, str]) -> list[PieceSummaryEntry]:
    """
    Pièces dont la matière est connue ; les autres vont dans refused (matière -> message).
    Texte libre sans alias : refusé, jamais un repli en ZN.
    """
    known: list[PieceSummaryEntry] = []
    for entry in entries:
        try:
            ref_from_text(entry.material)
        except UnknownMaterialError:
            refused[entry.material] = _unknown_message(entry.material)
            continue
        known.append(entry)
    return known


def _metal_coils[T: (CoilSummaryEntry, CoilArticleChoice)](entries: list[T], refused: dict[str, str]) -> list[T]:
    """Bobines (ou choix de code AR) ramenées à leur métal ; clé illisible ou sans métal : dans refused (matière -> message)."""
    coils: list[T] = []
    for entry in entries:
        try:
            metal = coil_metal(entry.material)
        except NoMetalError as exc:
            refused[entry.material] = f"Envoi refusé : {exc}"
            continue
        except UnknownMaterialError:
            refused[entry.material] = _unknown_message(entry.material)
            continue
        coils.append(entry.model_copy(update={"material": metal}))
    return coils


def _unknown_message(material: str) -> str:
    return f"Envoi refusé : matière inconnue : {material}. Choisissez le type, puis la matière."


def _round2(length_m: float) -> float:
    """Arrondi des quantités saisies dans D365 : 2 décimales (même règle que coil-summary)."""
    return d365_quantity_m(length_m)


def _fr(length_m: float) -> str:
    """Longueur pour un message (virgule décimale, ex. 0,004)."""
    return f"{length_m:.3f}".rstrip("0").rstrip(".").replace(".", ",")


# Tolérance sur les mètres retirés des DEV : un demi-millimètre par pièce (longueurs arrondies au mm)
_CUT_TOLERANCE_M = 0.0005


def _missing_cut_chute_pieces(
    pieces: list[PieceSummaryEntry],
    chute_pieces: list[PieceSummaryEntry],
) -> list[tuple[str, int]]:
    """
    Contrôle seulement : les pièces que la découpe a prises dans les chutes de l'atelier doivent
    exister dans la saisie de l'étape 1 (même métal et même développé, en mètres : une chute Zinc Naturel 0.7
    se retrouve dans des pièces JD ZN 0.7).
    Elles restent dans les DEV (décision d'Antoine du 2026-12-02 : les pièces partent toujours en DEV)
    et partent aussi sur la ligne CHUTE (cut_coils). Tolérance : 0,5 mm par pièce.
    Rend les (matière, dév) des chutes introuvables dans la saisie.
    """
    if not chute_pieces:
        return []
    left_m = [p.unit_length_m * p.quantity for p in pieces]
    by_key: dict[tuple[str, int], list[int]] = {}
    for i, p in enumerate(pieces):
        metal = metal_name(p.material)
        if metal is not None:  # matière sans métal : jamais découpée, hors contrôle
            by_key.setdefault((metal, p.dev), []).append(i)
    missing: list[tuple[str, int]] = []
    for chute in chute_pieces:
        key = (metal_name(chute.material) or chute.material, chute.dev)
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
    return missing


def _coil_groups(piece_keys: set[str], metals: set[str]) -> dict[str, str]:
    """
    Groupe qui porte les bobines et chutes de chaque métal : celui du nom officiel s'il a des pièces,
    sinon le premier groupe de pièces de ce métal (ordre des types, puis clé), sinon le nom officiel, sans pièce.
    """
    refs = sorted(
        (resolve_ref(key) for key in piece_keys), key=lambda ref: (FACONNAGES.index(ref.faconnage), ref.key)
    )
    groups: dict[str, str] = {}
    for metal in metals:
        same_metal = [ref.key for ref in refs if ref.official == metal]
        groups[metal] = metal if metal in same_metal or not same_metal else same_metal[0]
    return groups


def build_d365_order(
    order_number: str,
    pieces: list[PieceSummaryEntry],
    coils: list[CoilSummaryEntry],
    cut_coils: list[CoilSummaryEntry] | None = None,
    cut_chute_pieces: list[PieceSummaryEntry] | None = None,
    coil_articles: list[CoilArticleChoice] | None = None,
) -> D365OrderResponse:
    """
    Assemble la commande pour l'extension (un groupe par page D365, erreurs, avertissements).
    cut_coils : bobines et chutes de la découpe, additionnées aux bobines saisies (une ligne par
    matière et largeur, une CHUTE par matière). cut_chute_pieces : pièces de la découpe prises dans
    les chutes, contrôlées contre la saisie (les DEV ne changent pas). coil_articles : codes AR choisis, pour les bobines saisies et celles
    de la découpe ; sans bobine ni chute, ils ne sont pas lus. Sans ces champs, résultat identique à avant.
    """
    errors: list[D365OrderIssue] = []
    warnings: list[D365OrderIssue] = []

    has_entries = bool(pieces or coils or cut_coils)

    # --- Matières illisibles ou hors liste : envoi refusé avec leur nom, le reste est contrôlé quand même
    refused: dict[str, str] = {}
    pieces = _known_pieces(pieces, refused)
    coils = _metal_coils(coils + (cut_coils or []), refused)
    choices = _metal_coils(coil_articles or [], refused) if coils else []
    chute_pieces: list[PieceSummaryEntry] = []
    for chute_piece in cut_chute_pieces or []:
        try:
            metal_name(chute_piece.material)
        except UnknownMaterialError:
            refused[chute_piece.material] = _unknown_message(chute_piece.material)
            continue
        chute_pieces.append(chute_piece)
    for material, message in refused.items():
        errors.append(D365OrderIssue(material=material, code="UNKNOWN_MATERIAL", message=message))

    # Contrôle des chutes seulement si toutes les matières sont lues (sinon : faux écarts)
    missing = [] if refused else _missing_cut_chute_pieces(pieces, chute_pieces)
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

    if not has_entries:
        errors.append(D365OrderIssue(material=None, code="EMPTY", message="Rien à envoyer : ni pièce ni bobine."))
        return D365OrderResponse(
            order_number=order_number, version=1, groups=[], errors=errors, warnings=warnings
        )

    # --- Pièces : tableau des bornes du calculateur Pièce, par clé de groupe, aux bornes de son type
    piece_summary = summarize_pieces(pieces) if pieces else None
    lengths_by_material: dict[str, dict[str, float]] = {}
    if piece_summary is not None:
        # Développé interdit par le type (JD) : une erreur par matière et développé
        for material, message in dict.fromkeys((e.material, e.message) for e in piece_summary.invalid_entries):
            errors.append(
                D365OrderIssue(
                    material=material, code="DEV_NOT_ALLOWED", message=f"Envoi refusé : {material} : {message}"
                )
            )
        # Longueur brute du tableau des bornes (pas d'arrondi : message v1 inchangé)
        filled = {(r.material, r.bound): r.length_m for r in piece_summary.bound_rows if not r.is_empty}
        for m in piece_summary.materials:
            lengths_by_material[m.material] = {
                str(bound): filled.get((m.material, bound), 0) for bound in bounds_for(resolve_ref(m.material))
            }

    # --- Bobines et chutes : tableau du calculateur Bobine (déjà par matière officielle)
    coils_by_material: dict[str, list[D365OrderCoil]] = {}
    chute_by_material: dict[str, float] = {}
    if coils:
        coil_summary = summarize_coils(coils, choices)
        skipped_widths: dict[str, list[int]] = {}
        for row in sorted((r for r in coil_summary.rows if not r.is_empty), key=lambda r: (r.material, r.width)):
            if row.d365_article_error is not None:
                errors.append(
                    D365OrderIssue(
                        material=row.material,
                        code="UNKNOWN_COIL_ARTICLE",
                        message=f"Envoi refusé : {row.d365_article_error}",
                    )
                )
                continue
            article = row.d365_article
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

    # --- Groupes : une matière avec pièces (et les bobines de son métal), ou un métal avec bobines ou chutes seules
    coil_group = _coil_groups(set(lengths_by_material), set(coils_by_material) | set(chute_by_material))
    metal_by_group = {key: metal for metal, key in coil_group.items()}
    keys = set(lengths_by_material) | set(metal_by_group)
    refs: list[MaterialRef] = [resolve_ref(key) for key in sorted(keys)]
    if not refs and not errors:
        errors.append(
            D365OrderIssue(
                material=None,
                code="EMPTY",
                message="Rien à envoyer : aucune pièce ni bobine avec un code D365.",
            )
        )
    if len(refs) > D365_MAX_GROUPS:
        errors.append(
            D365OrderIssue(
                material=None,
                code="TOO_MANY_GROUPS",
                message=(
                    f"Envoi refusé : {len(refs)} matières différentes dans la commande "
                    f"({D365_MAX_GROUPS} au plus)."
                ),
            )
        )

    version: Literal[1, 2, 3]
    if any(ref.faconnage not in _V1_V2_FACONNAGES for ref in refs):
        version = 3
        refs.sort(key=lambda ref: FACONNAGES.index(ref.faconnage))  # tri stable : par type, puis par clé
    elif coils_by_material or chute_by_material:
        version = 2
    else:
        version = 1

    groups: list[D365OrderGroup] = []
    for ref in refs:
        group = D365OrderGroup(
            material=ref.key,
            matiere=ref.matiere,
            epaisseur=ref.epaisseur,
            lengths=lengths_by_material.get(ref.key) or {str(b): 0 for b in bounds_for(ref)},
        )
        # Champs posés seulement dans leur version : la route ne rend que les champs posés (exclude_unset)
        if version >= 2:
            group.has_pieces = ref.key in lengths_by_material
            # Sans bobine ni chute envoyée : codes AR du nom officiel seulement (une clé « · » n'en a pas)
            metal = metal_by_group.get(ref.key, ref.key)
            group.coils = sorted(coils_by_material.get(metal, []), key=lambda c: c.width_mm)
            group.all_articles = d365_material_article_codes(metal)
            group.chute_m = chute_by_material.get(metal, 0.0)
        if version == 3:
            group.faconnage = ref.faconnage
        groups.append(group)

    return D365OrderResponse(
        order_number=order_number,
        version=version,
        groups=groups,
        errors=errors,
        warnings=warnings,
    )
