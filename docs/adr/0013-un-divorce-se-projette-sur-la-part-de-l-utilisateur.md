# ADR 0013 — Un divorce se projette sur la part de l'utilisateur

- Statut : proposé
- Date : 2026-12-30

## Contexte

La projection suppose un couple qui dure jusqu'au bout. Sébastien Gallet demande de
pouvoir simuler un divorce, pour que les projections collent aux situations de la vie.

Un divorce change tout à la fois : les revenus, l'impôt, les dépenses, le logement, la
résidence des enfants, et surtout le patrimoine, dont une partie s'en va. Or la valeur
de ce patrimoine au jour du divorce diffère d'un scénario à l'autre.

## Décision

**Un événement saisi, à une date choisie.** Rubrique `divorce` de la saisie, facultative.
Aucune probabilité de divorce n'est supposée ni affichée.

**La projection suit l'adulte 1**, celui dont l'âge est au Profil. À partir du divorce, le
budget est celui d'une personne seule : son revenu, ses parts fiscales de parent isolé, sa
pension alimentaire, son loyer ou son crédit, et des dépenses ramenées aux unités de
consommation de son nouveau foyer (échelle de l'OCDE modifiée, déjà utilisée).

**L'épargne d'avant est comptée à la part gardée.** Une fois la répartition des placements
fixée, la valeur atteinte est proportionnelle aux versements. Garder une part `s` de
l'épargne au divorce équivaut donc, pour toute la suite, à n'avoir versé que `s` de chaque
euro d'avant. Le plan est calculé ainsi, droit de partage déduit : dans chaque scénario,
l'utilisateur garde sa part de la valeur réellement atteinte, gains compris, sans hypothèse
de rendement. À l'écran, les montants d'avant sont ramenés à ceux du couple.

**Le logement suit le prix de chaque scénario.** Vendu ou gardé par l'autre, il rapporte à
l'utilisateur sa part de la valeur nette ; gardé, il lui coûte le rachat de l'autre part,
payé sur l'épargne ou par un nouveau crédit. La médiane entre dans la courbe de capital,
donc peut financer un projet ; l'écart de chaque scénario s'y ajoute.

**La fiscalité est une donnée**, section `divorce` du régime, validée à part : sans
`validated_by`, le calcul est refusé.

## Alternatives écartées

- *Retirer la moitié du patrimoine médian.* Faux dans tous les scénarios sauf un.
- *Vendre les placements au divorce.* Un partage n'oblige pas à tout vendre ; l'impôt
  serait compté à tort. Le cas où il faut vendre est une lacune déclarée.
- *Projeter les deux ex-conjoints.* Utile, mais c'est une seconde projection : inverser les
  deux adultes la donne déjà.

## Conséquences

- Sans divorce saisi, aucun chiffre ne change.
- Refusés avec un message : biens loués, dépenses qui suivent le patrimoine, vue partagée
  avec un proche.
- Lacunes affichées avec le résultat (`DIVORCE_GAPS`).
- Un héritage reçu avant le divorce reste à l'utilisateur ; la courbe montre alors sa seule
  part, du début à la fin.
