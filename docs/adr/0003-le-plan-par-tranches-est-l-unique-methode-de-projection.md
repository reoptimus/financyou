# ADR 0003 — Le plan par tranches est l'unique méthode de projection

- **Statut** : accepté (règle du surplus, point 4 : option recommandée, en attente de confirmation)
- **Date** : 2026-12-03
- **Décideur** : Sébastien Gallet
- **Complète** : l'ADR 0002, qui reste en vigueur.

## Contexte

L'application calculait le patrimoine de deux façons :

1. **À un seul horizon** (`placement_plan.plan_placements`, puis
   `wealth_simulation.simulate_wealth`). Chaque versement annuel est placé
   jusqu'à la retraite avec une seule répartition, optimale à cet horizon. Les
   projets et une épargne négative (un apport, un congé) y sont refusés, car
   ils demandent de retirer de l'argent en cours de route. C'est pourtant de
   ce calcul que venaient le patrimoine médian, ses centiles et la cascade.
2. **Par tranches** (`plan_tranches`). L'épargne est cumulée, les projets en
   sont retranchés, et la courbe obtenue est découpée horizontalement
   (`capital_tranches`). Chaque tranche reçoit la répartition optimale de sa
   durée (`optimize_by_horizon`), comme dans le R d'origine
   (`Reoptimus_striping.R`, `Assembl_investV3.R`). Ce calcul n'était pas
   projeté scénario par scénario : il ne rendait que des répartitions.

Les deux méthodes donnaient des chiffres incompatibles, et seule la seconde
reflète les projets du foyer.

## Décision

1. **La projection de l'application passe uniquement par le plan par
   tranches.** La courbe est construite avec ou sans projets, avec l'épargne du
   profil ou l'épargne libre du budget. Sans projet, elle ne fait que monter, et
   chaque versement reçoit la répartition de sa propre durée jusqu'à l'horizon.
2. **Chaque tranche est projetée scénario par scénario**
   (`tranche_simulation.simulate_tranche_plan`) : versée l'année où la courbe
   l'atteint, frais d'entrée déduits, puis suivie sur GSE+ jusqu'à son retrait.
3. **Un retrait est liquidé à sa date.** Les tranches retirées une même année
   sont liquidées ensemble, enveloppe par enveloppe. Leur valeur nette paie la
   baisse de la courbe.
4. **Le surplus est réinvesti, le déficit est prélevé.** L'écart entre la valeur
   nette retirée et le montant à payer est réinvesti la même année, avec la
   répartition de la durée restante jusqu'à l'horizon. S'il est négatif, il est
   pris sur le capital placé, avec cette même répartition. La part des
   scénarios où le retrait suffit est rendue pour chaque date de retrait.
5. **`plan_placements` reste une brique de la bibliothèque** (exemples,
   rapport), le temps de la migration de ces usages.

## Conséquences

- Les chiffres de l'application changent, même sans projet : le versement de
  l'année 15 d'un horizon de 20 ans est placé avec la répartition à 5 ans.
- Quand toutes les tranches restent placées jusqu'à l'horizon avec la même
  répartition, la projection redonne exactement celle de `simulate_wealth`.
  C'est le test de non-régression de la méthode.
- Les indicateurs propres à une seule répartition (dispersion à H ans, ratio
  de Sharpe, valeur des enveloppes, frontière efficiente) quittent l'écran
  principal.
- Lacunes déclarées (`tranche_simulation.KNOWN_GAPS`) : rachat partiel
  d'assurance-vie au prorata des gains du contrat, clôture du PEA en cas de
  retrait avant 5 ans, ancienneté des enveloppes comptée depuis l'année 0,
  surplus jamais placé en SCPI détenue en direct.
