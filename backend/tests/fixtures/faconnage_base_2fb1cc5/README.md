# Référence avant « matière par type de façonnage »

Sorties des routes pour les 10 matières FSM / FSMALU, capturées avant tout changement du code.
Les tests de non-régression comparent les nouvelles sorties à ces fichiers, à l'identique.

## Capture

- Code du commit `2fb1cc5` (branche main, en production), sans modification.
- Appel des routes par le `TestClient` de FastAPI (aucun serveur, aucun service en ligne),
  depuis `backend/` :
  `env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python capture_b0.py tests/fixtures/faconnage_base_2fb1cc5`
  (petit script gardé hors du dépôt).
- Toutes les données sont fictives.

## Contenu

Un fichier par matière et par route : `<matière>__<route>.json`, avec `material`, `route`,
`commit` et `cases` (liste de `request` / `response`, réponses JSON telles que rendues par la route).

| Route | Saisies |
|---|---|
| `quick-encode` | dév 95, 100, 333, 450, 1000, 1100, 1150 ; saisie en 3 cases et saisie composée (`dév/qté*longueur`) |
| `pieces-summary` | les 7 mêmes pièces (id `e0` à `e6`) |
| `d365-order-v1` | les 7 pièces seules : message version 1 |
| `d365-order-v2` | les 7 pièces + une bobine par largeur ayant un code AR + une chute : message version 2 |

Matières : Zinc Naturel, Zinc ATZ, Zinc Quartz (0.7 et 0.8), Alu RAL 7016, 9005, 9010, 7039 (0.7).
