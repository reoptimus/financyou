# Paramètres tirés de la littérature

## `cagetti_2003_table2.csv`

Cagetti, M. (2003), « Wealth Accumulation Over the Life Cycle and Precautionary
Savings », *Journal of Business & Economic Statistics* 21(3), tableau 2 :
β (facteur d'actualisation) et γ (aversion relative au risque) estimés par la
méthode des moments simulés sur le **patrimoine net médian, PSID**, par diplôme
du chef de ménage. Écarts-types entre parenthèses dans l'article.

Hypothèses de l'estimation, à reprendre avec les valeurs : taux d'intérêt réel
après impôt de **3 %**, pas de legs volontaire, ménages en couple, données
américaines. Original : `paper/donnees-agents/sources/cagetti_2003_jbes.pdf`
des fichiers du projet.

Choix des colonnes (seb, 2026-12-10) : Cagetti par diplôme, plutôt que
Gourinchas & Parker (2002). Limite : l'estimation suppose une épargne de
précaution (revenus incertains) que le benchmark à revenus certains n'a pas.

## `preferences_csp_cagetti2003.json`

Correspondance CSP → groupe de diplôme de Cagetti. C'est une hypothèse, pas une
donnée. Validée par SebG le 2026-12-10, telle qu'écrite (inactifs non rattachés).

## `cor_2021_patrimoine_retraites.csv`

Conseil d'orientation des retraites, séance du 16 décembre 2021, document n° 3,
« Le patrimoine des retraités » (secrétariat général, à partir de statistiques
de l'Insee). Original : `paper/donnees-agents/sources/cor_2021-12_doc03_patrimoine_retraites.pdf`.

- `capital_income` : revenus du patrimoine moyens en 2018, par ménage, cités
  en introduction du document (4 707 € pour les retraités, soit près de 13 % de
  leurs revenus totaux ; 3 246 € pour les actifs). Le document ne cite pas la
  source de ces deux montants ; la définition est celle du niveau de vie
  (ERFS), sans loyer imputé.
- `net_wealth_excl_other` : patrimoine net hors reste moyen début 2018,
  tableau 1 (enquête Histoire de vie et Patrimoine 2017-2018).
- Ménage retraité : personne de référence retraitée, ou inactive de 60 ans
  ou plus.

Le rapport des deux colonnes donne un rendement courant du patrimoine net
(1,76 % pour les retraités) : revenus perçus seulement, sans loyer imputé ni
plus-value latente.

## `arrondel_2015_wealth_propensity.csv`

Arrondel, L., Lamarche, P. et Savignac, F. (2015), « Wealth effects on
consumption across the wealth distribution: empirical evidence », Banque de
France, document de travail n° 552 (révisé en décembre 2015), tableau 4,
spécification (A), p. 32. Original :
`paper/donnees-agents/sources/arrondel_lamarche_savignac_2015_bdf_wp552.pdf`.

Propension à consommer le patrimoine net (b de C/Y = a + b·W/Y) par groupe de
centile de patrimoine net : enquête Patrimoine 2010 de l'Insee, consommation
non durable, revenu hors revenus du patrimoine. Le dernier groupe de l'article
est p90-p99 ; il est appliqué ici jusqu'au 100e centile.

Choix de seb (2026-12-13) : b selon le rang de patrimoine, plutôt que la
valeur unique 0,006 du tableau 3a.

## `bdf_2024_pea_versements.csv`

Banque de France, *Stat Info – Les PEA et PEA-PME 2024* (2 avril 2025), enquête
annuelle sur les PEA, graphique « Ventilation par cumul des versements espèces
PEA », page 4 : répartition des **PEA** (hors PEA-PME) fin 2024 par tranche de
versements cumulés en espèces, en nombre de plans (`share_plans`) et en encours
(`share_outstanding`), en %. Original :
`paper/donnees-agents/sources/bdf_stat_info_pea_2024.pdf` des fichiers du projet.

Repères du même document (tableau p. 2) : 7 283 376 PEA fin 2024, encours titres
114 059 M€, encours titres moyen 15 660 € par plan.

La dernière tranche n'a pas de borne haute publiée (« > 142 500 € ») : le code
la ferme au plafond de versement du régime fiscal.

Choix (seb, 2026-12-13) : détention d'un PEA = détention de valeurs mobilières
(Insee, IP1899, par CSP), montant tiré dans cette répartition.
