# ADR 0004 — L'aversion au risque porte sur la variance du rendement cumulé

- **Statut** : accepté
- **Date** : 2026-12-05
- **Décideur** : Sébastien Gallet
- **Complète** : l'ADR 0003, qui reste en vigueur.

## Contexte

Chaque durée H du plan par tranches reçoit la répartition qui maximise
`w·μ − (λ/2) w'Σw`, où μ et Σ sont l'espérance et la covariance du rendement
net **annualisé** à l'horizon H (`net_return_moments`). C'est la formule du R
d'origine (`Boot_Michaud`, `Script_Bootstrap_V5_quick.R`, sur
`GSE_plac_taxes_an`).

La volatilité d'un rendement annualisé baisse avec la durée, à peu près en
1/√H : sur la saisie d'exemple de l'application, celle des actions en
compte-titres passe de 12,5 % à 1 an à 3,1 % à 19 ans. La pénalité λ·w'Σw
baisse donc en 1/H. À λ = 5, la répartition glissait vers le coin de
rendement maximal de la frontière dès une dizaine d'années (part d'actions de
39 % à 1 an, 100 % à 18 ans) : c'était la durée, et non l'appétence au
risque, qui fixait la position sur la frontière.

La frontière elle-même change bien avec la durée, puisque les rendements et
volatilités après impôt changent ; c'est la position sur chaque frontière qui
doit traduire l'appétence au risque.

## Décision

La pénalité porte sur la variance du rendement **cumulé** sur H années :

    maximiser  w·μ − (λ·H / 2) w'Σw

`H·w'Σw` approche la variance du rendement cumulé. L'équivalent certain
utilisé par `envelope_value` prend la même pénalité.

## Conséquences

- Une même aversion donne une position comparable sur chaque frontière. Sur la
  saisie d'exemple de l'application (1 000 scénarios, λ = 5), la part
  d'actions reste entre 31 et 39 % à toutes les durées.
- Les chiffres changent. Exemple de l'application : médiane 361 353 € →
  329 254 €, 5 % des scénarios sous 207 732 € → 233 131 €, 95 % sous
  678 677 € → 548 241 €. Exemple du dépôt (`complete_pipeline_with_files.py`) :
  médiane 1 533 071 € → 1 212 600 €, centile 5 805 007 € → 853 146 €.
- Le calcul s'écarte volontairement du R sur ce seul point. Le test de
  conformité au R retrouve ses poids avec λ/H à chaque durée.
- Le sens du réglage « Aversion au risque » change : à valeur égale, les
  longues durées sont moins exposées qu'avant.
