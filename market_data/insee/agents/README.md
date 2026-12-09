# Données publiques pour les agents par catégorie socioprofessionnelle

Tableaux Insee et DREES qui calibrent les foyers représentatifs par catégorie
socioprofessionnelle (CSP). Les CSV sont produits par
`python examples/extract_agent_data.py DOSSIER_DES_SOURCES`, qui recopie
les cellules publiées sans les modifier. La seule chose ajoutée est une clé
`csp`. Les fichiers sources ne sont pas versionnés : on les télécharge aux
adresses ci-dessous, sous leur nom d'origine. Les sources ont été fournies
le 2026-12-09.

Licence : Licence ouverte Etalab 2.0 (Insee, DREES).

| CSV | Source | Fichier d'origine | Champ |
|---|---|---|---|
| `patrimoine_csp_2021.csv` | Insee Références, *Revenus et patrimoine des ménages*, éd. 2024, fiche 26 « Patrimoine », tableaux complémentaires 1 et 2 ([insee.fr/fr/statistiques/7941421](https://www.insee.fr/fr/statistiques/7941421)) | `RPM2024-F26.xlsx` | Ménages ordinaires, France hors Mayotte, début 2021 ; enquête Histoire de vie et Patrimoine 2020-2021. Patrimoine brut et net : moyenne, D1, médiane, D9, en euros, par CSP de la personne de référence. |
| `detention_actifs_csp_2021.csv` | Insee Première n° 1899 (mai 2022), figure 1 | `ip1899.xlsx` | Même enquête. Part des ménages détenant chaque actif, en %, par CSP. `share_households` = répartition des ménages (%). |
| `niveau_vie_csp_2024.csv` | Insee, *Niveau de vie selon la catégorie socioprofessionnelle* (séries 1996-2024), figures 1 et 2, colonne 2024 | `reve-niv-vie-csp.xlsx` | Individus actifs de 18 ans ou plus ayant déjà travaillé, France métropolitaine ; enquête Revenus fiscaux et sociaux (ERFS). Niveau de vie médian et moyen, euros 2024 par unité de consommation. Cinq groupes : agriculteurs, artisans et commerçants y sont réunis (`independant`). |
| `esperance_vie_35_csp.csv` | Insee Première n° 1584 (février 2016), figure 1 | `ip1584.xls` | France métropolitaine, Échantillon démographique permanent. Espérance de vie à 35 ans, par sexe, CSP et période (1976-1984 à 2009-2013). |
| `mortalite_triennale_2023_2025.csv` | Insee, Bilan démographique 2025, tableaux rétrospectifs, DEC6 « Table de mortalité en données triennales, France » ([insee.fr/fr/statistiques/8721189](https://www.insee.fr/fr/statistiques/8721189)), feuille « 2025 » | `6_FR_Table_mortalite_triennale.xlsx` | France, années 2023 à 2025. Survivants sur 100 000 naissances, quotient de mortalité **pour 100 000**, espérance de vie, par âge révolu (0 à 104 ans), ensemble, femmes, hommes. |
| `taux_remplacement_salaire_eir2012.csv` | DREES, Études et Résultats n° 926 (2015), graphique 3 | `er926.xls` | Retraités de droit direct nés en 1946, en emploi salarié après 49 ans (régime général, fonction publique civile, régimes spéciaux) ; EIR 2012 et panel Tous salariés. Taux de remplacement **médian**, en %, par tranche de salaire de référence et par sexe, toutes carrières et carrières complètes. |

## Limites à garder en tête

- **Catégories différentes selon les tableaux.**
  - Le patrimoine distingue 11 CSP, dont trois groupes de retraités.
  - La détention d'actifs en distingue 12, avec les ouvriers qualifiés et non qualifiés séparés.
  - Le niveau de vie n'a que 5 groupes d'actifs, sans les retraités.
  - L'espérance de vie a 7 groupes, et sa période la plus récente est 2009-2013.

  La correspondance entre ces nomenclatures est un choix de modélisation. Elle ne fait pas partie des données.
- **Pas de déciles de niveau de vie par CSP.** On a seulement la médiane et la moyenne. Toute dispersion qu'on en tire, par exemple une loi lognormale, est une hypothèse et doit être déclarée comme telle.
- **Tranches de salaire de l'ER926.** Les tranches sont recopiées telles que publiées. La définition du salaire de référence (mensuel, net ou brut, en euros de quelle année) est à vérifier dans le texte de l'ER926 avant tout usage. La génération 1946 ne reflète pas les réformes postérieures.
- **Écarts d'espérance de vie par CSP.** Ils datent de 2009-2013. Les appliquer à la table 2023-2025 suppose qu'ils sont restés stables.
