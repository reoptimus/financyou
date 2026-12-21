# ADR 0009 — Les projections d'une famille s'associent par une vue partagée

- **Statut** : accepté ; lecture validée par Sébastien Gallet le 2026-12-21 (« résumé partagé, test d'abord »), puis l'héritage compté en montant prudent (« B : montant prudent ») le même jour, au vu de la mesure de la PR 221 ; le même jour encore, Sébastien Gallet demande que l'héritage tombe à une date différente dans chaque scénario, l'âge de décès tiré entre la médiane et la médiane plus deux écarts types (décision 4, qui remplace le montant prudent unique)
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
4. **L'héritage arrive à sa propre date dans chaque scénario** (demande de
   Sébastien Gallet). Pour produire une vue, l'âge de décès de son auteur est
   tiré dans chaque scénario dans la table de l'Insee (dernier survivant pour
   un couple), restreinte à la fenêtre allant de l'âge médian à l'âge médian
   plus deux écarts types (`INHERITANCE_SPREAD_SIGMAS`,
   `longevity.death_age_window`), jamais avant la médiane : c'est la prudence
   pour celui qui reçoit. La projection de l'auteur va jusqu'au bout de cette
   fenêtre. Chez le proche, chaque scénario reçoit son propre montant, l'année
   tirée pour ce scénario, revalorisé par son indice des prix puis placé
   jusqu'à l'horizon selon la répartition de la durée restante
   (`plan_tranches(scenario_inflows=…)`). La courbe de capital, commune à tous
   les scénarios, ne le voit pas : il ne finance aucun projet et ne change pas
   les placements d'aujourd'hui. Un héritage qui arrive après la fin de la
   projection n'est pas compté dans ce scénario ; l'écran dit dans quelle part
   des scénarios. Le compter reste un choix de l'utilisateur. Le montant prudent
   unique (9 fois sur 10 à l'année médiane), d'abord retenu, est abandonné :
   la prudence porte désormais sur la date.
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

## Mesure (héritage daté par scénario)

Mêmes saisies, 1 000 scénarios. Décès des parents (couple de 66 ans) tiré
entre 92 et 104 ans : transmission dans 26 ans au plus tôt, 29 ans en médiane,
38 ans au plus tard ; 523 000 € d'aujourd'hui par enfant en médiane. Le fils
(retraite à 64 ans, dans 30 ans) le reçoit avant sa retraite dans 61 % des
scénarios. Son patrimoine médian à 64 ans passe de 507 000 € à 870 000 €
d'aujourd'hui ; dans 39 % des scénarios, rien ne change. Sa courbe de capital
et ses placements d'aujourd'hui sont identiques avec ou sans héritage.

## Conséquences et écarts déclarés

- L'héritage suit les marchés de chaque scénario, mais les décisions n'en
  tiennent pas compte : ni les placements d'aujourd'hui ni le financement des
  projets ne dépendent de lui. L'effet d'un héritage sur la prudence des
  placements de long terme (mesure de la PR 221) n'est pas capté ; il
  demanderait d'étendre le moteur (`optimize_horizon_with_background` existe
  pour la mesure, il n'est pas branché).
- Les frais de maison de retraite de l'auteur courent de l'âge d'entrée saisi
  jusqu'au bout de la fenêtre dans tous les scénarios ; ce qui n'est pas
  dépensé au décès tiré revient aux enfants. Le séjour n'est pas encore ancré
  sur la date du décès de chaque scénario.
- Les donations du vivant ne sont pas modélisées.
- Le reste à charge d'un parent n'est pas réparti entre ses enfants :
  l'obligation alimentaire de chacun est fixée par un juge.
- La vue partagée est calculée sur les scénarios communs. Elle peut différer
  de quelques pour cent des chiffres affichés à son auteur, calculés sur sa
  seule durée : +1,9 % et +3,8 % sur le patrimoine médian des deux saisies de
  `tests/test_family_link_app.py`, à 1 000 scénarios.
