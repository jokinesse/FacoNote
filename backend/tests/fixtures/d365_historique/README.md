# Anciennes références de l'envoi vers D365

Captures d'un comportement abandonné volontairement. Elles gardent la trace de l'ancien résultat ;
les tests reprennent leurs saisies pour vérifier le nouveau.

| Fichier | Avant | Maintenant |
|---|---|---|
| `04_pigmento_refuse.json` | Zinc Pigmento Rouge 0.8 sans libellé D365 : envoi refusé | refus levé par décision d'Antoine du 12/12/2026 : envoyé en version 3, type FSMSPEC, « PIGMENTO ROUGE », « 0.8 mm » |

Format des fichiers et méthode de capture : voir `../d365_v1/README.md`. Champ en plus :
`envoi_refuse: true` = aucun message n'est parti. Toutes les données sont fictives.
