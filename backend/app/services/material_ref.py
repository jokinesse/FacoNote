"""
Référence d'une matière par type de façonnage D365 (FSM, FSMALU, FSMSPEC, FTO, JD).
Fonctions pures, sans dépendance web.

Deux notions :
- groupe D365 = (type, libellé « Matières », texte « Epaisseur ») : une page D365 à remplir ;
- matière de calcul (metal) : donne découpe, poids et bobines. C'est une des 13 matières actuelles (official),
  ou la clé elle-même pour une matière sans code AR (fiche faite par ref_spec : métal, épaisseur, largeurs).

Clé de groupe (la chaîne `material` des saisies) :
- type par défaut d'une matière actuelle (LEGACY_MATERIAL_FACONNAGE) : son nom officiel ;
- tout autre choix : « TYPE · MATIERE · EPAISSEUR » (ex. « JD · ZN · 0.7 mm »).
Seul ce module fabrique et vérifie la clé.
"""

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal

from app.core.constants import (
    D365_FACONNAGE_BOUNDS,
    D365_FACONNAGE_DEV_EXACT,
    D365_FACONNAGE_EPAISSEURS,
    D365_FACONNAGE_MATIERES,
    D365_MATIERE_LABELS,
    D365_MATIERE_METAL,
    D365_MATIERE_METAL_PREFIXES,
    FACONNAGES,
    LEGACY_MATERIAL_FACONNAGE,
    MATERIAL_KEY_SEP,
    OFFICIAL_MATERIALS,
    OPEN_COIL_WIDTHS_DEFAULT_MM,
    OPEN_COIL_WIDTHS_MM,
    STANDARDIZED_MATERIALS,
    UNKNOWN_METAL,
    VOLUMETRIC_DENSITIES,
    MaterialSpec,
    calculate_weight_kg,
    d365_epaisseur_label,
    find_material_spec,
    resolve_material_spec,
)

_EPAISSEUR_MAX_CHARS = 20
_EPAISSEUR_MAX_MM = Decimal(10)
_NUMBER_RE = re.compile(r"^\d+(?:\.\d+)?$")


class UnknownMaterialError(ValueError):
    """Texte ou clé qui ne vise aucune matière connue (clé illisible, matière retirée d'une liste)."""


class DevNotAllowedError(ValueError):
    """Développé interdit pour le type (JD : 430, 530 ou 600 seulement)."""


@dataclass(frozen=True)
class MaterialRef:
    key: str  # nom officiel ou « TYPE · MATIERE · EPAISSEUR »
    faconnage: str
    matiere: str  # libellé D365 exact
    epaisseur: str  # texte D365 exact
    official: str | None  # une des 13 matières actuelles ; None = aucune bobine connue dans D365

    @property
    def metal(self) -> str:
        """Matière de la découpe et des bobines : la matière actuelle rattachée, sinon la clé elle-même."""
        return self.official or self.key


def ref_spec(ref: MaterialRef) -> MaterialSpec:
    """
    Fiche de calcul d'une référence : celle de sa matière actuelle, sinon une fiche au nom de sa clé.
    Métal ou épaisseur inconnus (BARDAGE, « 2.5/4 mm ») : poids au m² nul = pas de poids, jamais un poids deviné.
    """
    if ref.official is not None:
        return STANDARDIZED_MATERIALS[ref.official]
    metal = next(
        (metal for prefix, metal in D365_MATIERE_METAL_PREFIXES if ref.matiere.startswith(prefix)), UNKNOWN_METAL
    )
    number = ref.epaisseur.removesuffix("mm").strip()
    thickness = float(number) if _NUMBER_RE.match(number) else 0.0
    density = VOLUMETRIC_DENSITIES.get(metal, 0.0)
    return MaterialSpec(
        name=ref.key,
        metal_type=metal,
        finish=ref.matiere,
        thickness_mm=thickness,
        volumetric_density_kg_m3=density,
        surface_density_kg_m2=round(density * thickness / 1000, 2),
        standard_mother_widths_mm=OPEN_COIL_WIDTHS_MM.get(metal, OPEN_COIL_WIDTHS_DEFAULT_MM),
    )


def weight_known(ref: MaterialRef) -> bool:
    return ref_spec(ref).surface_density_kg_m2 > 0


def _compact(text: str) -> str:
    return "".join(text.split()).replace(",", ".").lower()


def normalize_epaisseur(text: str, boxes: tuple[str, ...] = ()) -> str:
    """
    Texte « Epaisseur » D365 d'une saisie libre (« 0,7 » -> « 0.7 mm », « 1 » -> « 1.0 mm »,
    « 0,75 » -> « 0.75 mm »). boxes : cases du type ; un texte non numérique n'est accepté
    que s'il est l'une d'elles (« 2.5/4 mm »). ValueError sinon.
    """
    raw = text.strip()
    if not raw:
        raise ValueError("Épaisseur vide : choisissez une case ou tapez l'épaisseur (ex. 0.7 mm).")
    if len(raw) > _EPAISSEUR_MAX_CHARS:
        raise ValueError(f"Épaisseur trop longue ({_EPAISSEUR_MAX_CHARS} caractères au plus).")
    if "·" in raw:
        raise ValueError("Épaisseur invalide : le caractère « · » est interdit.")
    if raw in boxes:
        return raw
    compact = _compact(raw)
    for box in boxes:
        if _compact(box) in (compact, compact + "mm"):
            return box
    number = compact[:-2] if compact.endswith("mm") else compact
    if not _NUMBER_RE.match(number):
        raise ValueError(f"Épaisseur invalide : « {raw} ». Exemple : 0.7 mm.")
    value = Decimal(number).normalize()
    if not Decimal(0) < value <= _EPAISSEUR_MAX_MM:
        raise ValueError(f"Épaisseur invalide : « {raw} » (entre 0 et {_EPAISSEUR_MAX_MM} mm).")
    exponent = value.as_tuple().exponent
    decimals = -exponent if isinstance(exponent, int) and exponent < 0 else 0
    if decimals > 2:
        raise ValueError(f"Épaisseur invalide : « {raw} » (2 décimales au plus).")
    return f"{value:.2f} mm" if decimals == 2 else f"{value:.1f} mm"


def _legacy_ref(official: str) -> MaterialRef:
    """Référence d'une matière actuelle dans son type par défaut."""
    return MaterialRef(
        key=official,
        faconnage=LEGACY_MATERIAL_FACONNAGE[official],
        matiere=D365_MATIERE_LABELS[official],
        epaisseur=d365_epaisseur_label(STANDARDIZED_MATERIALS[official].thickness_mm),
        official=official,
    )


def ref_from_choice(faconnage: str, matiere: str, epaisseur: str) -> MaterialRef:
    """
    Référence d'un choix (type, libellé D365, épaisseur). Le type par défaut d'une matière
    actuelle rend son nom officiel (clé canonique). ValueError si hors liste.
    """
    if faconnage not in FACONNAGES:
        raise ValueError(f"Type de façonnage inconnu : {faconnage}.")
    if matiere not in D365_FACONNAGE_MATIERES[faconnage]:
        raise ValueError(f"Matière « {matiere} » absente de la liste {faconnage}.")
    epaisseur = normalize_epaisseur(epaisseur, D365_FACONNAGE_EPAISSEURS[faconnage])
    official = D365_MATIERE_METAL.get((matiere, epaisseur))
    if official is not None:
        legacy = _legacy_ref(official)
        if (legacy.faconnage, legacy.matiere, legacy.epaisseur) == (faconnage, matiere, epaisseur):
            return legacy
    key = MATERIAL_KEY_SEP.join((faconnage, matiere, epaisseur))
    return MaterialRef(key=key, faconnage=faconnage, matiere=matiere, epaisseur=epaisseur, official=official)


def resolve_ref(material: str) -> MaterialRef:
    """
    Référence d'une clé de saisie : clé « TYPE · MATIERE · EPAISSEUR » analysée et vérifiée,
    sinon nom officiel ou alias (ramené à sa matière actuelle, comme resolve_material_spec).
    UnknownMaterialError si la clé est illisible ou vise une matière hors liste, ou si le texte
    ne rejoint aucune des 13 matières (métaux historiques sans type).
    """
    if "·" in material:
        parts = material.split(MATERIAL_KEY_SEP)
        if len(parts) != 3:
            raise UnknownMaterialError(f"Matière inconnue : {material}.")
        try:
            return ref_from_choice(*parts)
        except ValueError as exc:
            raise UnknownMaterialError(f"Matière inconnue : {material}.") from exc
    official = resolve_material_spec(material).name
    if official not in LEGACY_MATERIAL_FACONNAGE:
        raise UnknownMaterialError(f"Matière inconnue : {material}.")
    return _legacy_ref(official)


def _words(text: str) -> str:
    """Texte comparable : majuscules sans accent, virgule décimale en point, séparateurs en une espace."""
    plain = unicodedata.normalize("NFD", text.upper().replace("’", "'"))
    plain = "".join(c for c in plain if not unicodedata.combining(c)).replace(",", ".")
    return " ".join(re.sub(r"[^A-Z0-9.+/']+", " ", plain).split())


def _labels_in(words: str) -> list[str]:
    """Libellés D365 écrits en entier dans un texte, sauf ceux contenus dans un libellé plus long du texte."""
    found = {
        label
        for labels in D365_FACONNAGE_MATIERES.values()
        for label in labels
        if re.search(rf"(?<![A-Z0-9+]){re.escape(_words(label))}(?![A-Z0-9+]| \+)", words)
    }
    return [a for a in found if not any(a != b and _words(a) in _words(b) for b in found)]


# Métal nommé dans un texte libre (début du metal_type attendu, mot cherché)
_METAL_WORDS = (
    ("ALU", r"\bALU"), ("ZINC", r"\bZINC"), ("CUIVRE", r"\bCUIVRE"), ("PLOMB", r"\bPLOMB"),
    ("INOX", r"\bINOX"), ("LAITON", r"\bLAITON"), ("ACIER", r"\bACIER"), ("GALVA", r"\bGALVA"),
)
_COLOURS = ("BLEU", "VERT", "BRUN", "ROUGE", "NOIR", "BLANC", "JAUNE")
# Couleurs que les alias connus ramènent à chaque matière (« gris bleu », « zinc noir », « alu blanc »…)
_ALIAS_COLOURS = {
    "Alu RAL 7016 0.7": ("BLEU",), "Alu RAL 9005 0.7": ("NOIR",), "Alu RAL 9010 0.7": ("BLANC",),
    "Zinc ATZ 0.7": ("NOIR",), "Zinc ATZ 0.8": ("NOIR",), "Zinc Pigmento Rouge 0.8": ("ROUGE",),
}


def alias_contradicts(material: str, spec: MaterialSpec) -> bool:
    """
    Vrai si le texte libre nomme autre chose que la matière où l'alias le ramène : autre libellé D365
    (« PIGMENTO BLEU » ramené à Pigmento Rouge), gamme « + », autre RAL ou autre épaisseur (« ALU 7016 1.5 »).
    """
    official = spec.name
    words = _words(material)
    if "+" in words:
        return True  # ZN+, QZ+, PIGMENTO + … : aucune des matières actuelles
    metal = spec.metal_type.upper()
    if any(re.search(pattern, words) and not metal.startswith(name) for name, pattern in _METAL_WORDS):
        return True
    if ("BLEU" in words and "GRIS BLEU" not in words) or "PREFA" in words and not _labels_in(words):
        return True  # seul « gris bleu » est connu ; une référence Prefa doit être un libellé complet
    if any(re.search(rf"\b{colour}E?S?\b", words) and colour not in _ALIAS_COLOURS.get(official, ()) for colour in _COLOURS):
        return True
    own = {matiere for (matiere, _), metal in D365_MATIERE_METAL.items() if metal == official}
    if any(label not in own for label in _labels_in(words)):
        return True
    own_words = " ".join(_words(text) for text in (*own, official))
    if any(code not in own_words for code in re.findall(r"(?<!\d)\d{4}(?!\d)", words)):
        return True
    thickness = spec.thickness_mm
    numbers = re.findall(r"(?<![\d.])(\d+\.\d+)(?![\d.])", words) + re.findall(r"(?<![\d.])(\d+) ?MM\b", words)
    return any(abs(float(number) - thickness) > 1e-9 for number in numbers)


def ref_from_text(material: str) -> tuple[MaterialRef, str | None]:
    """
    Référence d'un texte reçu (sauvegarde, ligne existante, « + Autre nuance... ») et texte d'origine
    quand il a été ramené par un alias (ni clé ni nom officiel), sinon None.
    UnknownMaterialError si le texte n'atteint aucune des 13 matières ou nomme autre chose (alias_contradicts) :
    jamais de repli en Zinc Naturel ni de matière voisine.
    """
    unknown = UnknownMaterialError(f"Matière inconnue : {material}. Choisissez le type, puis la matière.")
    if "·" in material:
        try:
            return resolve_ref(material), None
        except UnknownMaterialError as exc:
            raise unknown from exc
    if material in OFFICIAL_MATERIALS:
        return _legacy_ref(material), None
    spec = find_material_spec(material)
    if spec is None or spec.name not in LEGACY_MATERIAL_FACONNAGE or alias_contradicts(material, spec):
        raise unknown
    return _legacy_ref(spec.name), material


def metal_name(material: str) -> str:
    """
    Matière de calcul d'une saisie : clé « · » -> matière actuelle rattachée, sinon la clé (UnknownMaterialError
    si illisible) ; autre texte -> nom de sa fiche, comme avant (resolve_material_spec, alias et repli inchangés).
    """
    if "·" in material:
        return resolve_ref(material).metal
    return resolve_material_spec(material).name


def to_metal(material: str) -> str:
    """
    Matière à l'entrée de la découpe et des bobines : clé « · » -> matière actuelle rattachée, sinon la clé ;
    autre texte rendu tel quel (résolu ensuite comme avant).
    """
    return resolve_ref(material).metal if "·" in material else material


def coil_metal(material: str) -> str:
    """
    Métal d'une bobine à envoyer : comme to_metal, mais un texte libre inconnu ou contradictoire est refusé
    (UnknownMaterialError). Cuivre et Plomb (sans type de façonnage) restent acceptés ici.
    """
    if "·" in material or material in STANDARDIZED_MATERIALS:
        return to_metal(material)
    spec = find_material_spec(material)
    if spec is None or alias_contradicts(material, spec):
        raise UnknownMaterialError(f"Matière inconnue : {material}.")
    return spec.name


def bounds_for(ref: MaterialRef) -> tuple[int, ...]:
    """Bornes « Longueur » de la page D365 du type de la référence."""
    return D365_FACONNAGE_BOUNDS[ref.faconnage]


def net_weight_kg(ref: MaterialRef, dev_mm: float, length_m: float) -> float | None:
    """Poids net d'après la fiche de la référence ; None si son métal ou son épaisseur est inconnu (jamais 0)."""
    if not weight_known(ref):
        return None
    return calculate_weight_kg(dev_mm, length_m, ref_spec(ref).surface_density_kg_m2)


def matched_bound(ref: MaterialRef, dev: int) -> int:
    """
    Borne d'un développé aux bornes du type : première borne >= dév, au-delà de la dernière -> la dernière.
    Type à développé exact (JD) : le dév doit valoir une borne, DevNotAllowedError sinon.
    """
    bounds = bounds_for(ref)
    if ref.faconnage in D365_FACONNAGE_DEV_EXACT:
        if dev not in bounds:
            allowed = ", ".join(str(b) for b in bounds[:-1]) + f" ou {bounds[-1]}"
            raise DevNotAllowedError(
                f"{ref.faconnage} : développé {allowed} seulement (reçu {dev}). "
                "Autre développé : choisissez un autre type."
            )
        return dev
    return next((b for b in bounds if b >= dev), bounds[-1])
