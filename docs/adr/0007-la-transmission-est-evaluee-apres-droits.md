# ADR 0007 — La transmission est évaluée après droits, jusqu'au décès

- **Statut** : proposé ; plan validé par Sébastien Gallet le 2026-12-09 (« Oui ») ; valeurs de la section `inheritance` de fr-2026 à valider
- **Décideur** : Sébastien Gallet
- **Date** : 2026-12-09
- **Complète** : l'ADR 0001 (la fiscalité est une donnée d'entrée), l'ADR 0003 (plan par tranches), l'ADR 0006 (aversion par tranche).

## Contexte

La projection s'arrête aujourd'hui à l'âge de départ à la retraite. Le capital y
est entièrement liquidé. Trois questions restent donc hors du calcul : ce que
les enfants recevront, le financement d'une maison de retraite, et l'intérêt
de l'assurance-vie pour la transmission. C'est pourtant sur la transmission
qu'elle se distingue le plus des autres enveloppes. Exemple : un parent veuf
transmet 600 000 € à deux enfants. Tout hors assurance-vie, les droits
atteignent 76 389 €. Avec 300 000 € d'assurance-vie versés avant 70 ans, ils
tombent à 16 389 €.

## Décision

1. **Les droits sont une donnée du régime fiscal.** La section `inheritance`
   d'un régime porte le barème en ligne directe, l'abattement par enfant,
   l'exonération du conjoint et l'assurance-vie au décès : le prélèvement
   art. 990 I pour les primes versées avant l'âge limite, et l'art. 757 B pour
   celles versées après. Elle se valide à part (`inheritance.validation`) :
   sans `validated_by`, `load_inheritance_rules` refuse le calcul.
2. **Le calcul est isolé** dans `investment_calculator/modules/estate_tax.py`,
   ajouté au périmètre du test de garde (aucun paramètre fiscal en dur).
3. **La projection se prolonge jusqu'à un âge de décès** (PR suivante du
   chantier). Sans âge de décès saisi, l'horizon reste la retraite et aucun
   chiffre existant ne change.
4. **La tranche de transmission est évaluée après droits.** Le capital encore
   détenu au décès est jugé sur ce que les enfants reçoivent nets. C'est ce
   qui fait ressortir l'assurance-vie, sans règle ad hoc.
5. **La maison de retraite est un projet périodique** (âge de début, durée,
   coût mensuel saisi en euros d'aujourd'hui), financé comme les autres projets
   et soumis au même enjeu (ADR 0006).

## Hypothèses déclarées

Elles sont listées dans `estate_tax.KNOWN_GAPS`, et dans les `known_gaps` du
régime pour ce qu'il ne porte pas :

- héritiers = enfants à parts égales, aussi bénéficiaires de l'assurance-vie ;
- un seul parent décédé, sans conjoint survivant (le couple suit dans une PR à part) ;
- aucune donation de moins de quinze ans ;
- succession saisie nette de dettes et de frais.

## Conséquences

- Ajouter la transmission d'un autre pays est une opération de données.
- Tant que seb n'a pas validé la section, aucun chiffre de succession
  n'atteint l'écran.
- Les prélèvements sociaux dus au décès sur les unités de compte, et le
  suivi des primes versées avant et après 70 ans, viennent avec la revue de
  l'assurance-vie (PR 5 du chantier).
