# ADR 0018 — Le carbone de l'épargne se compte par émetteur

- **Statut** : accepté le 2026-12-30 pour les chiffres et le classement par émetteur
- **Décideur** : Sébastien Gallet
- **Date** : 2026-12-30

## Contexte

L'ADR 0011 prévoit un second compteur, celui des émissions financées par l'épargne. Un
premier tableau donnait un chiffre par placement et laissait de côté les dettes d'État.
Sébastien Gallet a demandé de classer par émetteur, avec une valeur pour les États,
principaux émetteurs d'obligations, sans détail par pays.

## Décision

1. **Le facteur appartient à l'émetteur, pas au placement** : États, entreprises, immeubles,
   Caisse des Dépôts. Un placement est une répartition entre émetteurs. Les deux sont des
   données d'entrée, dans `investment_calculator/financed_emissions/*.json`, avec leur schéma,
   leurs sources et `validated_by`. Aucun facteur dans le code.
2. **États : une moyenne de la zone euro**, publiée par la BCE.
3. **Une ligne par groupe d'émetteurs, aucun total.** La BCE dit de lire séparément États et
   entreprises, et les émissions d'un pays contiennent celles de ses entreprises.
4. **Deux périmètres côte à côte** : émissions directes, puis avec fournisseurs et usage des
   produits. Ce que la source ne publie pas est dit « Non publié », jamais zéro.
5. **Le compteur porte sur l'épargne d'aujourd'hui** : première année du plan et épargne
   existante. Il ne lit que des résultats et n'en modifie aucun.

## Conséquences

- L'onglet Carbone n'apparaît toujours que si la page « Énergie et transport » est remplie.
- La part d'un placement sans facteur est affichée comme non calculée.
- L'évolution dans le temps n'est pas projetée : c'est une lacune déclarée.

## Alternatives écartées

**Un chiffre unique par placement.** Rejeté : il cache les États et mélange des mesures non
comparables.

**Une valeur par pays.** Rejeté à la demande de Sébastien Gallet : précision inutile ici.
