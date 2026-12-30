# ADR 0016 — Le site Green CO₂ commence par le foyer, l'épargne viendra à part

- **Statut** : proposé
- **Décideur** : Sébastien Gallet (choix du 2026-12-30 : « Les deux, foyer puis épargne »)
- **Date** : 2026-12-30

## Contexte

Seb voit quatre parties : FinancYou, divorce, indépendance financière et « green CO₂ ». Le
calcul du foyer et de ses projets existe (ADR 0011) ; aucune donnée d'émission par placement
n'existe.

## Décision

1. **Le site répond d'abord à « Combien de CO₂ vos projets évitent-ils, et à quel coût ? »**
   avec le calcul existant, sans facteur nouveau.
2. **Sa réponse commence par le carbone**, puis donne le patrimoine : la rubrique `result.first`
   (ADR 0015) accepte `carbon`. Même saisie, mêmes euros et mêmes tonnes que sur FinancYou.
3. **Le carbone de l'épargne viendra dans un compteur séparé** (ADR 0011, point 2), quand des
   facteurs par placement auront été trouvés, sourcés et validés par une personne.

## Conséquences et écarts déclarés

- La page « Énergie et transport », facultative sur FinancYou, est exigée ici.
- Le coût par tonne évitée n'est donné que pour les travaux d'énergie (ADR 0011, point 6).
- La vue partagée d'un proche reste sur FinancYou : aucun site spécialisé ne la propose.
