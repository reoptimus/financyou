# Licences des données versionnées

Inventaire, à la date du 2026-12-13, des données présentes dans le dépôt, en
vue de publier le modèle d'agents et ses profils simplifiés
(`docs/odd-modele-agents.md`). Ce document ne tranche rien : il classe chaque
donnée et liste ce que le titulaire du dépôt doit décider.

**Le dépôt `reoptimus/financyou` est public.** Tout ce qui est listé en
section 3 est donc déjà accessible à quiconque, historique Git compris.

Le code est sous licence MIT (`LICENSE`, `pyproject.toml`). La licence du code
ne couvre pas les données de tiers : chacune garde la sienne.

## 1. Redistribuables, avec mention de la source

| Données | Fichiers | Licence | Obligation |
|---|---|---|---|
| Insee : patrimoine 2021, détention d'actifs, niveau de vie 2024, espérance de vie, mortalité 2023-2025, épargne 2022, recensement 2023, indices de prix | `market_data/insee/**/*.csv` | Licence ouverte Etalab 2.0 | citer l'Insee et la date de dernière mise à jour (fait dans les README) |
| DREES : taux de remplacement, Études et Résultats n° 926 | `market_data/insee/agents/taux_remplacement_salaire_eir2012.csv` | Licence ouverte Etalab 2.0 | citer la DREES (fait) |
| Valeurs tirées d'articles : Cagetti (2003) tableau 2 ; Arrondel, Lamarche et Savignac (2015) tableau 4 ; COR (2021) | `market_data/literature/` | quelques estimations citées, pas le texte des articles | garder la référence complète (fait) ; les PDF des articles ne sont pas versionnés et ne doivent pas l'être |
| Textes réglementaires (barèmes, plafonds, âges légaux) | `investment_calculator/tax_regimes/`, `retirement_rules/` | textes publics, mise en forme propre au projet | aucune |

## 2. À vérifier avant publication

| Données | Fichiers | Point ouvert |
|---|---|---|
| Courbes des taux sans risque EIOPA (avril 2018, septembre 2026) | `investment_calculator/yield_curves/eiopa-fr-*.json`, `market_data/eiopa/EIOPA_RFR_20260930_spot_no_VA_FR.csv`, `legacy/excel_files/EIOPA_avril_2018_FRANCE.xlsx` | Les conditions de réutilisation affichées sur le site de l'EIOPA n'ont pas été lues pour ce document. Publication gratuite et largement reprise (paquet R `eiopaR`), mais la mention exacte reste à vérifier. |
| Catalogue de placements (frais moyens) | `investment_calculator/placement_catalogs/fr-2026.json` | Moyennes citées depuis le rapport OPEF 2026 (CCSF, Banque de France) et des articles de presse. Ce sont des chiffres cités avec leur source : *a priori* sans obstacle, à confirmer. |
| Émissions financées par l'épargne | `investment_calculator/financed_emissions/fr-2026.json` | Quelques valeurs citées depuis des rapports publics, dont deux chiffres de MSCI et deux d'Euronext (données ISS ESG). Aucun fichier de données n'est repris. Les conditions d'utilisation de MSCI et d'Euronext n'ont pas été lues : à vérifier. |
| Corrélations d'Ahlgrim | `legacy/excel_files/Corr_ResidAhlgrim_V2.xlsx` | Valeurs d'article, à citer ; aucune restriction attendue. |
| Rendements par note de crédit | `legacy/excel_files/Yields_CBond_20191216.xlsx` | Source non indiquée dans le fichier. |
| Répartition d'actifs des assureurs 2018 | `legacy/excel_files/Repartition_Actif_Ass_2018_20200106.xlsx` | Source non indiquée (peut-être une publication ACPR ou FFA). |

## 3. Non redistribuables : déjà publiés par le dépôt public

Ces fichiers contiennent des données de fournisseurs commerciaux, dont les
conditions d'utilisation interdisent en général la redistribution. Ils sont
dans le dépôt depuis le portage du code R.

| Données | Fichiers |
|---|---|
| Volatilités de swaptions EUR, Bloomberg, été 2018 | `investment_calculator/swaption_surfaces/eur-bloomberg-2018.json` ; `legacy/csv_files/Swaptions_V1.csv`, `Swaptions_V2.csv` ; `legacy/R_Financyou/GSE/2. Organisation scripts/R4 CALIBRAGE/R4 IN/Swaptions_V1.csv`, `Swaptions_V2.csv` ; `R4 OUT/Prix_swaptions_bloomberg.Rda` |
| Extractions Bloomberg (options sur Euro Stoxx 50, volatilité) | `legacy/excel_files/Extractions Bloomberg - Calibration ESG - ML 1.xlsx` ; `legacy/excel_files/Call_V1.xlsx`, `Call_V1 - Copie.xlsx` et leurs copies sous `R4 CALIBRAGE/R4 IN/` |
| Taux Euribor 6 mois et swaps au 31/12/2017 (tickers Bloomberg) | `legacy/R_Financyou/GSE/3. Donnees_calibrage/2017.12.31 euribor 6mois.xlsx` |
| Matrices de transition S&P | `legacy/csv_files/Bond S&P Matrice transition.csv`, `C-Bond S&P Matrice transition.csv` et leurs copies sous `GSE+/R2 CUBE+/R2 IN/` |

Le modèle d'agents n'utilise aucun de ces fichiers : `draw_household`,
`agent_retiree`, `household_budget` et l'exemple minimal ne lisent que les
données de la section 1. Le générateur de scénarios, lui, calibre Hull-White
sur la surface Bloomberg 2018 (`market_assumptions/default-2026.json`).

## Décisions attendues du titulaire du dépôt

1. **Données Bloomberg et S&P déjà publiques.** Les retirer de la branche
   principale suffit-il, ou faut-il aussi réécrire l'historique ? `legacy/` est
   en lecture seule selon `CLAUDE.md` : c'est une exception à décider.
2. **Calibration Hull-White sans Bloomberg.** Pour un package publié, il faut
   une source de volatilité redistribuable, ou publier `a` et `σ` comme
   paramètres choisis par l'utilisateur, sans la surface.
3. **Périmètre du package publié.** Le modèle d'agents seul (données de la
   section 1) peut sortir sans attendre les points 1 et 2.
4. **Titulaire du droit d'auteur.** `LICENSE` indique « Time Series Slicer
   Contributors », alors que le package s'appelle `financyou`.
