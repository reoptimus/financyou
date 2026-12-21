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
| `taux_epargne_2022.csv` | Insee Focus n° 338, « Consommation et épargne par catégories de ménages en 2022 », figure 3 | `if338.xlsx` | France, secteur des ménages (S14), comptes nationaux distribués 2022, base 2020. Taux d'épargne nette moyen, en %, par groupe de niveau de vie, configuration familiale, diplôme, âge, unité urbaine et CSP (5 groupes) de la personne de référence. |
| `epargne_quintiles_2022.csv` | Insee Focus n° 338, figure 2 | `if338.xlsx` | Même champ. Taux d'épargne nette (%), revenu disponible net et consommation finale, en euros par unité de consommation, par cinquième de niveau de vie. |
| `menages_taille_csp_2023.csv` | Insee, recensement 2023, exploitation complémentaire, tableau détaillé MEN1 | `td_rp_men1.csv` | France métropolitaine. Nombre de ménages par taille (1 à 6 personnes ou plus) et par CSP détaillée, actuelle ou antérieure, de la personne de référence. La colonne `csp` regroupe les 29 postes en clés du générateur ; les retraités et inactifs forment un seul poste. |
| `menages_type_age_2023.csv` | Insee, recensement 2023, exploitation complémentaire, tableau détaillé MEN5 (type détaillé) | `td_rp_men5.csv` | France métropolitaine. Nombre de ménages par type détaillé et par tranche d'âge de la personne de référence. |
| `enfants_efl2011.csv` | Insee, *France, portrait social*, éd. 2013, dossier « Avez-vous eu des enfants ? Si oui, combien ? », annexes 1 et 3 (fourni par seb le 2026-12-14) | `FPORSOC13g_D1_fecondite.pdf` | France métropolitaine, personnes en ménage ordinaire ; enquête Famille et logements 2011. Répartition (%) selon le nombre d'enfants (0, 1, 2, 3, 4 ou plus) et nombre moyen d'enfants (ensemble, et parmi les parents). Annexe 1 : par sexe et génération quinquennale, 1931-1935 à 1961-1965. Annexe 3 : par sexe et catégorie sociale, génération 1961-1965 seulement. **Recopié à la main** depuis le PDF (pas de fichier tableur publié) ; `tests/test_agent_bequest.py` vérifie les sommes et la cohérence des moyennes. |
| `age_parents_naissance_if25.csv` | Insee Focus n° 25 (avril 2015), « 2,1 enfants par femme pour les générations nées entre 1947 et 1963 », figures 1 et 2 ([insee.fr/fr/statistiques/1379743](https://www.insee.fr/fr/statistiques/1379743)), fourni par seb le 2026-12-14 | `if25_1.xls` | France métropolitaine ; état civil et estimations de population. Par génération (1900-1963) : âge moyen des mères et des pères à la naissance de leurs enfants (pères jusqu'à 1953), descendance finale des femmes et des hommes. |
| `destinees_sociales_2024.csv` | Insee, *France, portrait social*, éd. 2025, fiche 11 « Mobilité sociale », figures 3a et 3b (fourni par seb le 2026-12-21) | `FPORSOC25-F11.xlsx` | France métropolitaine, personnes de nationalité française de 35 à 59 ans, en emploi ou ayant travaillé ; enquête Emploi 2024. Destinées sociales des femmes selon le groupe de la mère et des hommes selon le groupe du père, en %, six groupes socioprofessionnels (employés et ouvriers découpés en qualifiés et peu qualifiés). |

## Limites à garder en tête

- **Catégories différentes selon les tableaux.**
  - Le patrimoine distingue 11 CSP, dont trois groupes de retraités.
  - La détention d'actifs en distingue 12, avec les ouvriers qualifiés et non qualifiés séparés.
  - Le niveau de vie n'a que 5 groupes d'actifs, sans les retraités.
  - L'espérance de vie a 7 groupes, et sa période la plus récente est 2009-2013.

  La correspondance entre ces nomenclatures est un choix de modélisation. Elle ne fait pas partie des données.
- **Pas de déciles de niveau de vie par CSP.** On a seulement la médiane et la moyenne. Toute dispersion qu'on en tire, par exemple une loi lognormale, est une hypothèse et doit être déclarée comme telle.
- **Tranches de salaire de l'ER926.** Définition lue dans l'encadré 1 de l'ER926 : salaire net mensuel (dans le privé, net fiscal moins CSG non déductible et CRDS ; primes comprises dans la fonction publique), moyenne des dernières années avant la liquidation (cinq au plus, la dernière exclue), en euros 2012 ; graphique 3 sur les salaires à temps plein. Le taux rapporte la pension nette de droit direct, tous régimes, à ce salaire. La génération 1946 ne reflète pas les réformes postérieures.
- **Le taux d'épargne de l'IF338 est au sens de la comptabilité nationale.** Le revenu et la consommation incluent les loyers imputés des propriétaires, et le remboursement du capital d'un emprunt compte comme de l'épargne. Ce n'est pas l'épargne libre de FinancYou : il faut traduire une définition dans l'autre avant de caler un agent. Ce sont aussi des moyennes (épargne totale sur revenu total), pas des distributions.
- **Aucun tableau ne croise CSP, âge et type de ménage.** MEN1 croise CSP et taille, MEN5 croise type et âge.
- **Écarts d'espérance de vie par CSP.** Ils datent de 2009-2013. Les appliquer à la table 2023-2025 suppose qu'ils sont restés stables.
