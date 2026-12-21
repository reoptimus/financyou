# ADR 0009 — Les projections d'une famille s'associent par une vue partagée

- **Statut** : accepté ; lecture validée par Sébastien Gallet le 2026-12-21 (« résumé partagé, test d'abord »), puis l'héritage compté en montant prudent (« B : montant prudent ») le même jour, au vu de la mesure de la PR 221
- **Décideur** : Sébastien Gallet
- **Date** : 2026-12-21
- **Complète** : l'ADR 0003 (plan par tranches), l'ADR 0005 (euros d'aujourd'hui), l'ADR 0007 (transmission après droits).
- **Remplace** : le chantier « foyer à plusieurs, commun et privé » du plan du 2026-12-05.

## Contexte

Un utilisateur veut pouvoir, s'il le souhaite, associer sa projection à celle
d'un parent, d'un conjoint ou d'un enfant. Des parents voient ce que chaque
enfant recevrait ; un enfant anticipe un héritage ou les frais de maison de
retraite de ses parents. L'option est gratuite pour l'instant.

Deux constats du code ont orienté la décision :

1. Avec la même graine, deux projections de durées différentes n'ont pas les
   mêmes scénarios : le générateur tire les chocs de chaque scénario sur toute
   la durée demandée. Seuls les taux concordent ; actions, immobilier et
   inflation diffèrent.
2. Le plan par tranches découpe une seule courbe de capital, la même dans tous
   les scénarios (ADR 0003). Un héritage qui varie d'un scénario à l'autre ne
   façonne donc pas les tranches tel quel.

## Décision

1. **Chacun garde sa saisie ; une vue partagée circule.** La vue
   (`financyou-vue/1`, `modules/family_view.py`) donne, par scénario, le net
   reçu par chaque enfant après droits et l'année de la transmission, plus les
   scénarios épuisés. Elle ne contient ni la saisie, ni les revenus, ni les
   placements. Un couple reste une seule saisie.
2. **Scénarios communs.** Une projection qui produit ou reçoit une vue génère
   ses scénarios sur `FAMILY_SCENARIO_YEARS` = 110 − 18 = 92 ans, la plus
   longue projection que l'application accepte, puis les ramène à son horizon
   (`truncate_scenarios`). Le scénario k de l'un est le scénario k de l'autre.
   Sans vue, rien ne change.
3. **Compatibilité contrôlée.** Une vue est refusée si sa durée, son nombre de
   scénarios, sa graine, ses hypothèses de marché, sa courbe des taux ou son
   régime diffèrent, ou si elle a été créée une autre année : ses années se
   comptent depuis sa création.
4. **L'héritage est compté de façon prudente** (choix de Sébastien Gallet) :
   le montant reçu au moins 9 fois sur 10 (`PRUDENT_SHARE`), à l'année médiane
   de la transmission, entre dans la courbe de capital comme un apport en euros
   d'aujourd'hui. S'il tombe après la fin de la projection, il n'est pas compté
   et l'écran le dit. Le compter reste un choix de l'utilisateur.
5. **Échange par fichier d'abord.** Le code court à durée limitée viendra
   ensuite, avec un stockage chiffré et une relecture RGPD.

## Mesure (PR 221)

Parents fictifs de 66 ans, fils de 34 ans, 1 000 scénarios, aversion 5. Le
montant prudent (355 000 € à l'année 26) fait passer le patrimoine médian du
fils à 64 ans de 484 000 € à 865 000 € d'aujourd'hui, mais ne change presque
pas la répartition du jour (18,6 % puis 17,6 % d'actions). Compté scénario par
scénario, l'héritage est corrélé à 0,42 aux actions. Une optimisation qui en
tient compte réduit nettement la part d'actions de long terme : de 17,3 % à
0 %.

## Conséquences et écarts déclarés

- La façon retenue ne capte pas la corrélation entre l'héritage et les
  marchés. Elle sous-estime l'effet d'un héritage sur la prudence des
  placements de long terme. Le compter scénario par scénario demanderait
  d'étendre le moteur (`optimize_horizon_with_background` existe pour la
  mesure, il n'est pas branché).
- Les donations du vivant ne sont pas modélisées.
- Le reste à charge d'un parent n'est pas réparti entre ses enfants :
  l'obligation alimentaire de chacun est fixée par un juge.
- La vue partagée est calculée sur les scénarios communs. Elle peut différer
  de quelques pour cent des chiffres affichés à son auteur, calculés sur sa
  seule durée : +1,9 % et +3,8 % sur le patrimoine médian des deux saisies de
  `tests/test_family_link_app.py`, à 1 000 scénarios.
