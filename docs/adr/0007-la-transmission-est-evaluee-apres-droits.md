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

## Avenant du 2026-12-10 — financement de la retraite en euros d'aujourd'hui

Choix de seb (option 1) : quand la projection va jusqu'au décès, versements et
retraits sont comparés en euros d'aujourd'hui. La courbe de capital est
découpée après division de chaque flux par (1 + i)^année, où i est
l'inflation moyenne des hypothèses de marché (la même que pour le budget,
ADR 0005). Chaque tranche est placée pour son montant revalorisé à sa date
de placement, et doit rendre son montant revalorisé à sa date de retrait
(`capital_tranches.index_tranches`). Le rendement supposé pour juger du
financement est donc nul en termes réels, sans aucun taux inventé. Ce que
les placements rapportent au-delà reste dans le patrimoine, et ce qui
manque est pris sur les autres tranches (ADR 0003).

Sans âge de décès, rien ne change : la courbe reste en euros courants.

## Avenant du 2026-12-10 — ce que chaque enfant reçoit

Section `inheritance` de fr-2026 validée par SebG le 2026-12-10. Avec un âge
de fin de projection et au moins un enfant saisi, l'écran Projection dit ce
que chaque enfant recevrait (`modules/transmission.py`) :

- au dernier âge, le patrimoine des placements est transmis à sa valeur
  avant impôt de sortie : les plus-values latentes ne sont pas imposées au
  décès ;
- l'assurance-vie est partagée entre primes d'avant et d'après 70 ans au
  prorata des primes nettes versées dans chaque période (suivies année par
  année par la simulation des tranches, `premiums_by_year`) ;
- les droits se calculent en euros d'aujourd'hui, scénario par scénario,
  comme si les seuils suivaient les prix (convention de l'impôt sur le
  revenu, ADR 0005) ;
- pour un couple, chaque parent transmet la moitié : les droits se calculent
  sur chaque moitié, avec les abattements de chaque parent, les deux parents
  étant décédés à l'âge de fin. C'est l'hypothèse la plus favorable ;
  l'usufruit du conjoint survivant n'est pas modélisé (lacune déclarée).

Résidence principale et biens loués ne sont pas encore comptés : lacune
déclarée à l'écran.

## Avenant du 2026-12-11 — prélèvements sociaux dus au décès

`inheritance.social_contributions_at_death` décrit les enveloppes dont les
gains supportent les prélèvements sociaux au décès (assurance-vie, PEA clos
au décès), au taux des revenus du capital du régime. Ceux de l'assurance-vie
réduisent le capital versé aux bénéficiaires, avant l'abattement de
l'article 990 I ; ceux du PEA sont une dette de la succession. Le
compte-titres n'en supporte pas : ses plus-values sont purgées au décès.
La règle se valide à part : tant que `validated_by` est vide, les
prélèvements ne sont pas comptés, et l'écran le dit.

## Avenant du 2026-12-12 — les sommes transmises sont placées pour les enfants

Choix de seb (« Comparer puis optimiser », puis accord sur le plan) : avec
un âge de fin et des enfants, les tranches gardées jusqu'au décès ne sont
plus réparties sur leur valeur après impôt de sortie, qui n'est pas dû au
décès, mais sur ce que reçoivent les enfants (`modules/heir_returns.py`) :
valeur moins prélèvements sociaux dus au décès, moins droits au taux
marginal de l'enveloppe.

- Les taux marginaux viennent du plan sans cette optimisation : tranche du
  barème atteinte par la part de chaque enfant, tranche de l'article 990 I
  au-delà de l'abattement.
- Chaque support d'assurance-vie apparaît deux fois pour l'optimiseur :
  sous l'abattement (0 %) et au-delà. Les supports sous l'abattement sont
  bornés ensemble à la part des sommes transmises qui, à la croissance
  médiane du meilleur support, atteint abattement × enfants × parents.
- Les tranches gardées suivent cette répartition (clé `None` de
  `weights_by_withdrawal`) ; les sommes retirées pour les projets gardent la
  leur. Le plan est projeté de nouveau, et le plan sans l'optimisation est
  gardé pour dire à l'écran ce qu'elle fait gagner.

La comparaison « par l'assurance-vie » de la PR 5b quitte l'écran : elle
répondait à la même question, moins bien.

## Avenant du 2026-12-12 : réduction d'impôt pour frais d'Ehpad

Demandé par seb. La réduction pour frais de dépendance et d'hébergement (CGI
art. 199 quindecies) est une donnée du régime, `income_tax.care_home_reduction`,
validée à part comme les prélèvements sociaux au décès : sans `validated_by`,
elle n'est pas comptée et la lacune est déclarée dans les limites du budget.

- Chaque projet « Maison de retraite » est une personne hébergée : un plafond
  par projet. Le reste à charge saisi, en euros d'aujourd'hui, est la base,
  supposée déjà nette des aides (APA, aide au logement).
- La réduction diminue l'impôt du budget les années du séjour, dans la limite
  de l'impôt dû, après les avantages liés aux enfants ; l'épargne libre de ces
  années monte d'autant. La colonne `care_home_reduction` du budget dit ce
  qu'elle a effacé.

## Avenant du 2026-12-13 : résidence principale et biens loués dans la succession

Accord de seb le 2026-12-13. Jusqu'ici, seuls les placements entraient dans la
succession : un raccourci, pas une règle fiscale.

- La valeur nette, à l'âge de fin de projection, de la résidence principale
  (si le foyer en est propriétaire) et des biens loués entre dans la
  succession, scénario par scénario, au barème en ligne directe. Il s'agit de
  la valeur selon les scénarios immobiliers, comme sur la page Budget, moins
  le capital restant dû. Pour un couple, chaque parent en transmet la moitié.
- Au décès, il n'y a ni impôt de plus-value ni prélèvements sociaux, puisque
  la plus-value est purgée.
- L'abattement sur la résidence principale n'est pas compté : il suppose
  qu'elle soit occupée au décès par le conjoint ou un enfant mineur, ce qui
  n'est plus le cas au décès du dernier parent. Les frais de partage ne sont
  pas comptés non plus. Ces deux points sont des lacunes déclarées.
- L'immobilier grossit la succession. Le taux marginal des droits, qui sert à
  placer les sommes gardées pour les enfants, en tient compte.
- Sans bien saisi, rien ne change.

## Avenant du 2026-12-13 (2) : âge de décès tiré dans chaque scénario

Choix de seb le 2026-12-13 : « analyse d'abord, tirage ensuite », puis « jusqu'à
un âge de prudence ». Cette option est réservée au mode expert du Profil. Sans
elle, rien ne change.

- **Le plan finance les dépenses jusqu'à l'âge de prudence.** C'est l'âge qu'on
  n'atteint qu'une fois sur 10 dans la table de l'Insee 2023-2025 (pour un
  couple, il s'agit du dernier survivant). Pour un couple de 40 ans, cet âge
  est de 100 ans. C'est l'horizon du plan.
- **Les séjours en Ehpad sont prolongés jusqu'à cet âge.** Chaque séjour court
  de l'âge d'entrée saisi jusqu'à l'âge de prudence.
- **L'âge du décès est tiré dans chaque scénario.** Le tirage suit la même table,
  avec une graine fixe, indépendamment des scénarios économiques. La table
  s'arrête à 104 ans.
- **Les enfants reçoivent les enveloppes de l'année du décès.** Ces enveloppes
  comprennent leur valeur, leur prix de revient et les primes d'assurance-vie
  par date, auxquelles s'ajoute l'immobilier de cette année-là. Ce que le plan
  aurait dépensé après le décès revient donc aux enfants.
- **Une vie plus longue que le plan n'est pas comptée.** Quand le décès survient
  après l'âge de prudence, l'argent est épuisé avant le décès. Ces scénarios
  sont exclus de la distribution, et leur part est affichée.
- **Le gain de l'optimisation pour les enfants n'est pas affiché.** Il se
  mesure au dernier âge du plan, pas à l'âge tiré.
- **Le premier décès d'un couple n'est pas modélisé (lacune déclarée).**
  Pensions, dépenses et séjours des deux conjoints continuent jusqu'à l'âge de
  prudence.
