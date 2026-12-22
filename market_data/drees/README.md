# Données DREES : établissements pour personnes âgées

Originaux dans `paper/donnees-agents/sources/` des fichiers du projet, fournis
par seb le 2026-12-22.

## `ehpad_reste_a_charge_2019.csv`

DREES, *Aides à l'autonomie des personnes âgées : qui paie quoi ? L'apport du
modèle Autonomix, résultats 2019*, Les Dossiers de la DREES n° 99, données
complémentaires (`drees_dd99_autonomix_2019.xlsx`).

- `out_of_pocket_before_ash` : graphique D, reste à charge mensuel moyen
  avant aide sociale à l'hébergement (ASH), par tranche de ressources
  mensuelles du résident (euros 2019).
- `out_of_pocket_after_ash`, `mean_resources` : graphique 10, même découpage.
  La dernière tranche n'a pas d'ASH : les deux restes à charge y sont égaux.
- Champ : personnes de 60 ans ou plus résidant en établissement (Ehpad, EHPA,
  USLD) ; source enquête CARE-Institutions 2016 appariée, modèle Autonomix.
- Ressources : celles du résident au sens de la DREES. Le modèle les assimile
  à sa pension.

## `ehpad_fin_de_vie_2019.csv`

DREES, *L'aide et l'action sociales aux personnes âgées ou handicapées*,
édition 2024, fiche 09 « Les établissements d'hébergement pour personnes
âgées » (`drees_asph2024_fiche09_etablissements.pdf`), enquête EHPA 2019.

- `permanent_resident_deaths`, `share_of_all_deaths`,
  `deaths_share_of_final_exits` : « un peu plus de 150 000 personnes
  accueillies en hébergement permanent en Ehpad sont décédées en 2019 [...]
  un quart des décès annuels en France et 80 % des sorties définitives
  d'Ehpad » (p. 69).
- `permanent_residents` : tableau 1, Ehpad, personnes en hébergement
  permanent au 31 décembre 2019.
- La durée moyenne de séjour n'est pas publiée dans la fiche. Le code la
  déduit en régime permanent : résidents / sorties définitives, soit
  569 200 / (150 000 / 0,80) ≈ 3,0 ans.
