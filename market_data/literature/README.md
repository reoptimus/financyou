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
