# ADR 0017 — Le carbone de l'épargne montre deux mesures, sans et avec le scope 3

- **Statut** : remplacé par l'[ADR 0018](0018-l-epargne-se-compte-par-emetteur.md) le 2026-12-31, au choix de Sébastien Gallet
- **Décideur** : Sébastien Gallet (« Ajoute le scope 3 », 2026-12-30)
- **Date** : 2026-12-30

## Contexte

L'ADR 0011 réserve à l'épargne un compteur séparé, avec ses propres décisions.
Selon qu'on compte ou non le scope 3 (fournisseurs, usage des produits vendus),
le même portefeuille émet environ dix fois plus.

## Décision

1. **Les deux mesures s'affichent toujours ensemble** : scopes 1 et 2, puis
   scopes 1, 2 et 3. Aucune n'est mise en avant seule.
2. **Les deux valeurs d'une ligne viennent du même portefeuille de référence**, à
   la même date. Croiser deux sources ferait passer un écart de périmètre pour
   du scope 3.
3. **La valeur dépend de la classe d'actifs, pas de l'enveloppe.** Les mêmes
   actions émettent autant en compte-titres qu'en assurance-vie.
4. **Une donnée d'entrée par pays et millésime**, dans
   `investment_calculator/financed_emissions/`, avec le contrat de l'ADR 0011 :
   `draft` refusé au chargement, `validated_by` nomme une personne. L'écran
   n'affiche rien tant que le fichier n'est pas validé.
5. **Une valeur introuvable reste `null` et s'explique** (`missing_reason`), même
   dans un fichier validé. L'écran écrit « Non calculé », la sort du total et dit
   sur quel montant celui-ci porte.
6. **Le compteur porte sur l'épargne existante d'aujourd'hui.** Il n'est pas
   projeté : l'intensité par euro baisse avec le temps et avec le cours des
   actions, et aucune hypothèse n'est validée pour cela.

## Conséquences

- Les deux compteurs, foyer et épargne, ne s'additionnent jamais.
- L'épargne disponible à placer et la répartition conseillée ne sont pas comptées.
- Le carbone n'entre pas dans le choix des placements (ADR 0011, lot 5).
