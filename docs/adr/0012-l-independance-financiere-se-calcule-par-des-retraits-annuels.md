# ADR 0012 — L'indépendance financière se calcule par des retraits annuels imposés

- **Statut** : proposé
- **Décideur** : Sébastien Gallet (demande du 2026-12-30)
- **Date** : 2026-12-30
- **Complète** : l'ADR 0003 (plan par tranches), qui reste la méthode de la projection.

## Contexte

Seb veut présenter les conditions de l'indépendance financière : à quel âge, avec
quel capital et pour quel niveau de dépenses un foyer peut vivre sans salaire.

Le plan par tranches ne répond pas à cette question. Il compare versements et
retraits sans rendement réel, donc il voit le capital épuisé dès les premières
années sans salaire. Ce qui manque est alors prélevé comme une position négative
dans une autre répartition, et le gain des sommes prélevées au-delà des versements
n'est pas imposé (`_liquidate_by_scenario`). C'est sans grande conséquence pour un
projet ; ce ne l'est plus pour quarante ans de retraits.

## Décision

1. **Définition.** Être indépendant à un âge, c'est cesser de travailler à cet âge
   et voir son capital payer, jusqu'à l'âge de fin choisi, ce que loyers et pensions
   ne paient pas, dans au moins 95 % des scénarios (90 % ou 80 % au choix).
2. **Mêmes données que la projection** : scénarios du GSE, rendements nets de frais,
   répartition optimale par durée, aversion au risque, budget et régime fiscal.
3. **Retraits annuels.** Chaque scénario vend chaque année la même part de tous les
   placements liquides et paie l'impôt sur la part de gain vendue. Un capital épuisé
   une seule année est un échec.
4. **Inflation du scénario.** Dépenses et pensions suivent les prix de chaque
   scénario, pas l'inflation moyenne. Les crédits restent fixes en euros.
5. **Répartition.** Un versement est réparti selon les durées qui le séparent des
   retraits futurs, pondérées par leurs montants.
6. **Pension réduite.** La pension saisie est multipliée par la part des années
   travaillées et ramenée au dernier salaire réel. Sans années travaillées saisies,
   aucune pension n'est comptée.
7. **Conditions.** Pour un âge visé, l'écran donne le capital nécessaire et trois
   baisses de dépenses, chacune suffisante seule : avant l'arrêt, après, ou toujours.
   L'épargne n'est jamais saisie : elle reste la conséquence du budget (2026-12-05).

## Conséquences et écarts déclarés

- La page et la projection ne donnent pas exactement le même patrimoine : les
  retraits n'y sont pas traités de la même façon. Sans retrait et à répartition
  égale, les deux calculs coïncident (test).
- Décote de la retraite de base, 25 meilleures années et cotisation subsidiaire
  maladie : non calculées, dites à l'écran. Les ajouter demande des valeurs
  réglementaires validées par une personne.
- Abattement annuel de l'assurance-vie non compté : impôt surestimé.
- Un foyer réel réduit ses dépenses quand les marchés baissent ; pas ici.
- Le calcul (`modules/financial_independence.py`) et l'écran
  (`web_ui/independence_page.py`) ne dépendent pas du reste de l'application : un
  site spécialisé peut les reprendre.
