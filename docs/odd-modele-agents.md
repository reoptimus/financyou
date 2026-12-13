# Le modèle d'agents FinancYou : description ODD

Description du modèle de foyers par catégorie socioprofessionnelle (CSP) selon
le protocole ODD (*Overview, Design concepts, Details*), dans sa deuxième mise
à jour : Grimm, V. et al. (2020), « The ODD Protocol for Describing Agent-Based
and Other Simulation Models: A Second Update to Improve Clarity, Replication,
and Structural Realism », *Journal of Artificial Societies and Social
Simulation* 23(2) 7, doi:10.18564/jasss.4259.

État du code décrit : branche `main` du 2026-12-13. Chaque élément renvoie au
module qui l'implémente ; les hypothèses non sourcées sont listées dans le
`KNOWN_GAPS` de ce module et reprises ici. Exemple exécutable :
`examples/draw_agents_minimal.py` (section 5). Licences des données :
`docs/licences-donnees.md`.

---

## 1. Objet et motifs

**Objet.** Fournir aux modèles économiques à agents un ménage « rationnel » au
sens de FinancYou : un foyer décrit par sa composition, ses revenus, sa
retraite, ses projets et sa fiscalité, qui épargne selon son budget et place
cette épargne de façon optimale après frais et après impôt. Le modèle
s'oppose au ménage monobloc des modèles à agents usuels, qui consomme selon une
règle unique (`C = a·Y + b·W`) ou une utilité de cycle de vie. Il sert à :

- tirer des populations de foyers représentatives de chaque CSP, avec une
  dispersion réaliste ;
- tester des politiques fiscales et d'épargne de long terme (plafond du PEA,
  abattement de l'assurance-vie) en mesurant la réponse de chaque foyer ;
- à terme, enchaîner les générations par la transmission du patrimoine.

**Motifs reproduits** (contrôles dans `examples/check_retirees.py` et
`examples/compare_benchmark_csp.py`) :

| Motif | Source | Où il est vérifié |
|---|---|---|
| Niveau de vie moyen des retraités | Insee, ERFS | `check_retirees.py` |
| Baisse du niveau de vie au passage à la retraite (−12,4 %) | Insee Première n° 1792, encadré 2 | `check_retirees.py` |
| Patrimoine des retraités par quartile de revenu | COR, séance du 16 décembre 2021, doc. 3, graphique 7 | `check_retirees.py` |
| Taux d'épargne par CSP et des 65 ans ou plus | Insee Focus n° 338 | `agent_household`, `household_budget` |

## 2. Entités, variables d'état et échelles

**Entité : le foyer.** Une instance de `AgentHousehold`
(`investment_calculator/modules/agent_household.py`).

| Variable | Sens | Origine |
|---|---|---|
| `csp` | CSP de la personne de référence (11 postes du patrimoine Insee) | choisie par l'utilisateur |
| `age` | âge de la personne de référence | tiré (recensement 2023, MEN5) |
| `household_type`, `adults` | seul, couple, famille monoparentale | tiré (MEN5) |
| `child_ages` | âge de chaque enfant | tiré (MEN1 pour la taille) |
| `consumption_units` | unités de consommation, échelle OCDE modifiée | calculé |
| `disposable_income` | revenu disponible annuel | tiré (ERFS 2024) × UC |
| `earners` | chaque adulte en emploi : revenu imposable, année de départ, taux de remplacement | calculé (régime fiscal, règles de retraite, DREES ER926) |
| `current_savings` | épargne de l'année 0 | taux IF338 × revenu disponible |
| `net_wealth` | patrimoine net | tiré (Patrimoine 2020-2021) |
| `holdings` | détention de 10 actifs (résidence principale, assurance-vie, valeurs mobilières...) | tiré (IP1899) |

Les retraités sont des `AgentHousehold` tirés par
`agent_retiree.draw_retiree`, comme anciens actifs de leur CSP.

**Entités non représentées.** Pas d'État, d'entreprise ni de marché
endogène : les prix (taux, actions, immobilier, inflation) sont des scénarios
exogènes. Les foyers n'interagissent pas.

**Échelles.** Pas de temps annuel. Horizon : jusqu'aux 100 ans de la personne
de référence. Montants en euros 2024 constants, sauf si une inflation est
fournie (ADR 0005). Territoire : France (métropolitaine pour la plupart des
tableaux ; voir le champ de chaque source).

**CSP couvertes.** Actifs : agriculteur, artisan_commercant,
profession_liberale, cadre, profession_intermediaire, employe, ouvrier.
Retraités : retraite_independant, retraite_cadre, retraite_autre_salarie.
**Les inactifs ne sont pas tirés** (aucune source sur leur revenu) :
`draw_household` lève `NotImplementedError`.

## 3. Vue d'ensemble des processus et ordonnancement

Pour chaque foyer, dans l'ordre :

1. **Tirage de l'état initial** (`draw_household` ou `draw_retiree`), section 5.
2. **Budget annuel** (`household_budget.household_budget`), années 0 à
   l'horizon : salaires, pensions dès le départ de chaque adulte, impôt sur le
   revenu du régime (parts, avantages liés aux enfants), loyers, crédits,
   dépenses courantes, **épargne libre** = revenus − impôt − loyer − crédits −
   dépenses.
3. **Scénarios économiques** (GSE, `scenario_generator`) : taux Hull-White
   calés sur la courbe EIOPA, actions Black-Scholes, immobilier, inflation.
4. **Rendements nets par placement** (GSE++, `net_returns`) : chaque placement
   (CTO, PEA, assurance-vie, livrets, SCPI...) suivi après frais et impôt de
   sortie, par durée de détention.
5. **Allocation** (`placement_optimizer`) : moyenne-variance sur les
   rendements nets, sous les plafonds de versement des enveloppes ; un optimum
   par horizon.
6. **Expérience de politique** (`policy_experiment.reform_effect`), si
   demandée : même foyer, mêmes scénarios, régime contrefactuel ; la réponse
   est l'écart d'équivalent certain entre les deux optima.

Les foyers sont indépendants : l'ordre de traitement n'influe que sur la
suite de nombres aléatoires.

## 4. Concepts

- **Principes.** L'épargne vient du budget, pas d'une règle de consommation
  (décision de seb, 2026-12-09). Le placement suit Markowitz sur des
  rendements nets de frais et d'impôts (ADR 0002). La fiscalité est une donnée
  d'entrée validée, jamais du code (ADR 0001).
- **Émergence.** Distributions d'épargne, de patrimoine à la retraite et de
  réponses aux réformes par CSP ; elles naissent de l'hétérogénéité tirée
  (composition, revenu, âge) et des règles fiscales.
- **Adaptation et objectifs.** Le foyer choisit son allocation pour maximiser
  `E[R] − λ·Var[R]` à chaque horizon. Il ne choisit pas son montant
  d'épargne, fixé par le budget (`policy_experiment.KNOWN_GAPS`).
- **Apprentissage, prédiction.** Aucun apprentissage. Le foyer connaît la
  distribution des scénarios (anticipations rationnelles sur le générateur).
- **Perception, interaction, collectifs.** Aucune interaction entre foyers ;
  le couple est un seul agent.
- **Stochasticité.** Tirage de l'état initial (`numpy.random.Generator`,
  graine fournie) ; scénarios économiques (graine fixée à 42 dans les
  exemples).
- **Observation.** Par foyer : budget annuel, épargne libre, allocation,
  équivalent certain ; agrégats par CSP (médianes, quantiles).
- **Comparaisons.** Deux ménages monoblocs servent de référence
  (`benchmark_consumption`) : règle fixe `C = a·Y + b·W` (b par rang de
  patrimoine, Arrondel, Lamarche et Savignac 2015, tableau 4 A) et cycle de
  vie CRRA (β, γ par diplôme, Cagetti 2003, tableau 2, r = 3 %).

## 5. Initialisation

Un foyer actif de CSP `c` est tiré par `draw_household(c, rng, regime, scale,
income_growth=g, retirement=rules, reference_year=2026)` :

1. âge et type de foyer, dans les ménages MEN5 compatibles avec une personne
   de référence en emploi (25-64 ans), âge uniforme dans la tranche ;
2. taille du foyer selon la CSP (MEN1), enfants = taille − adultes ;
3. niveau de vie de la CSP (lognormale calée sur médiane et moyenne ERFS 2024)
   × unités de consommation ;
4. revenu imposable qui, après impôt du régime, redonne ce revenu disponible ;
   réparti à parts égales entre les adultes en emploi ;
5. pour chaque adulte : âge légal de départ selon sa génération
   (`retirement_rules/fr-2026.json`, validé par SebG le 2026-12-10), taux de
   remplacement médian de sa tranche de salaire (DREES ER926) ;
6. épargne de l'année 0 = taux IF338 de la CSP × revenu disponible ;
7. patrimoine net (interpolation log entre D1, médiane et D9, queue de Pareto
   au-delà de D9 qui redonne la moyenne) et détention de chaque actif
   (tirages indépendants aux taux IP1899).

`g` (croissance réelle du revenu) est une hypothèse de l'utilisateur ;
`examples/draw_agents_minimal.py` prend 0 par défaut (revenu constant en
euros 2024).

**Exemple minimal.**

```bash
pip install -e .
python examples/draw_agents_minimal.py --csp employe --n 100 --graine 42
```

Sortie (extrait, graine 42, 100 foyers employés) : âge médian 48 ans, revenu
disponible médian 35 064 €, épargne de l'année 0 médiane 702 €, patrimoine
net médian 27 274 €, 33 % de propriétaires de leur résidence principale.

## 6. Données d'entrée

Toutes versionnées dans le dépôt ; détail des champs et des sources dans
`market_data/insee/agents/README.md` et `market_data/literature/README.md`.

| Donnée | Fichier | Licence |
|---|---|---|
| Patrimoine par CSP 2021, détention d'actifs, niveau de vie 2024, espérance de vie à 35 ans, mortalité 2023-2025, taux d'épargne 2022, recensement 2023 | `market_data/insee/agents/*.csv` | Licence ouverte Etalab 2.0 |
| Taux de remplacement (ER926) | `market_data/insee/agents/taux_remplacement_salaire_eir2012.csv` | Licence ouverte Etalab 2.0 |
| Indice des prix (001759970), prix des logements (010567059) | `market_data/insee/*.csv` | Licence ouverte Etalab 2.0 |
| Paramètres tirés d'articles (Cagetti 2003, Arrondel et al. 2015, COR 2021) | `market_data/literature/` | quelques valeurs citées avec leur source |
| Régime fiscal, règles de retraite, catalogue de placements | `investment_calculator/{tax_regimes,retirement_rules,placement_catalogs}/` | rédigés pour le projet à partir de textes publics |
| Courbe des taux sans risque EIOPA (2026-09-30) | `investment_calculator/yield_curves/`, `market_data/eiopa/` | voir `docs/licences-donnees.md` |

## 7. Sous-modèles

| Sous-modèle | Module | Hypothèses déclarées |
|---|---|---|
| Profils par CSP (patrimoine, niveau de vie, détention, mortalité) | `agent_profiles` | `agent_profiles.KNOWN_GAPS` |
| Foyer actif | `agent_household` | `agent_household.KNOWN_GAPS` |
| Foyer retraité | `agent_retiree` | `agent_retiree.KNOWN_GAPS` |
| Retraite (âge légal, taux de remplacement) | `retirement` | `retirement.KNOWN_GAPS` |
| Budget du foyer | `household_budget` | `household_budget.KNOWN_GAPS` |
| Impôt sur le revenu | `household_tax` | régime `fr-2026` |
| Scénarios économiques | `scenario_generator`, `stochastic_models/` | `market_assumptions/default-2026.json` |
| Rendements nets | `net_returns`, `wrapper_tax` | régime `fr-2026`, catalogue `fr-2026` |
| Allocation | `placement_optimizer` | ADR 0002, 0004 |
| Réforme | `policy_experiment` | `policy_experiment.KNOWN_GAPS` |
| Ménages de comparaison | `benchmark_consumption` | `benchmark_consumption.KNOWN_GAPS` |
| Transmission (succession, assurance-vie au décès) | `estate_tax`, `transmission`, `heir_returns` | ADR 0007 ; enchaînement des générations non codé |

## Limites connues à la date de cette description

- **Inactifs** non tirés (pas de source de revenu).
- **Générations** : la transmission est calculée pour un foyer, mais les
  héritiers ne sont pas encore des agents tirés ; l'enchaînement est en cours.
- **Encours PEA** existants inconnus : le plafond mord moins que dans la réalité.
- **Hypothèses de marché** : les paramètres de `default-2026.json` marqués
  « AUCUNE » source (moyennes américaines reprises du code d'origine) ne sont
  pas vérifiés. Hull-White (`a = 0,0058`, `σ = 0,68 %`) est calibré sur 9
  cotations Bloomberg de 2018, non redistribuables (`docs/licences-donnees.md`).
- **Budget des familles** : dans l'exemple minimal (employés, graine 42),
  31 foyers sur 100 ont au moins une année d'épargne libre négative, tous
  parmi les 48 foyers avec enfants. La cause n'est pas encore diagnostiquée.
