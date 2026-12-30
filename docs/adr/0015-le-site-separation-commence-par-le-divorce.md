# ADR 0015 — Le site Séparation commence par ce que change le divorce

- **Statut** : proposé
- **Décideur** : Sébastien Gallet (demande du 2026-12-30 : un deuxième site, en parallèle du pilote)
- **Date** : 2026-12-30

## Contexte

L'ADR 0014 décrit un site comme une donnée, et note qu'un sujet nouveau demande d'abord sa
page de résultat. Le divorce (ADR 0013) n'en a pas : il se saisit dans la page Projets et
s'affiche au milieu de la Projection.

## Décision

1. **Une page de saisie « Séparation »**, avec les questions déjà écrites pour la page
   Projets. Un site qui la montre ne les répète pas dans Projets.
2. **La Projection reste la page de résultat.** La description du site gagne une rubrique
   `result` : titre, chapeau et bloc placé en tête (`divorce`). Aucun calcul nouveau : même
   saisie, mêmes chiffres que sur FinancYou.
3. **Sans séparation saisie, pas de réponse** : la page renvoie vers la saisie.

## Conséquences et écarts déclarés

- Les limites de l'ADR 0013 valent ici : couple marié ou pacsé, biens loués refusés, frais
  d'avocat et de notaire non comptés. Un bien loué rechargé depuis FinancYou se retire dans
  la page Séparation, à la demande de l'utilisateur.
- La vue partagée d'un proche n'est pas proposée, car elle ne sait pas compter un divorce.
- La projection suit le premier adulte du budget. L'autre conjoint fait sa propre saisie.
