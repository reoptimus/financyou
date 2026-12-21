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

## Avenant (2026-12-21) — date de décès fixe, Ehpad, reste à charge

Le même jour, après la fusion de la PR 223, Sébastien Gallet a d'abord demandé
que l'héritage tombe à une date différente dans chaque scénario, puis a jugé
cette approche trop complexe à expliquer aux utilisateurs. Il retient une date
fixe. Cet avenant remplace la décision 4 (montant prudent unique, 9 fois sur 10
à l'année médiane, `PRUDENT_SHARE` retiré de l'application) ; la prudence porte
désormais sur la date.

**Décision 4 remplacée : une date de décès fixe, prudente pour celui qui reçoit** (choix de
Sébastien Gallet). La projection qui produit une vue va jusqu'à l'âge
médian de décès plus un écart type (table de l'Insee, dernier survivant pour
un couple ; `DEATH_AGE_SIGMAS`, `longevity.death_age_window`) : 98 ans pour
un couple de 66 ans. C'est le même âge dans tous les scénarios. Un séjour en
maison de retraite court de son âge d'entrée jusqu'à cet âge
(`run_projection(care_home_until_end=True)`), puis vient la succession.
La vue donne, par scénario, le net reçu par chaque enfant et le reste à
charge du foyer (ce que ni les placements ni l'immobilier ne couvrent au
décès, `Transmission.shortfall`). L'écran présente l'un et l'autre en total
pour le couple, puis divisé entre les enfants, à parts égales.
Chez le proche, l'héritage arrive l'année de la transmission ; son montant
est celui de chaque scénario, revalorisé par son indice des prix puis placé
jusqu'à l'horizon (`plan_tranches(scenario_inflows=…)`). La courbe de
capital, commune à tous les scénarios, ne le voit pas : il ne finance aucun
projet et ne change pas les placements d'aujourd'hui. S'il arrive après la
fin de la projection du proche, il n'est pas compté et l'écran le dit. Le
compter reste un choix de l'utilisateur. Le montant prudent unique (9 fois
sur 10 à l'année médiane), d'abord retenu, est abandonné : la prudence porte
sur la date.

### Mesure

Mêmes saisies, parents avec un séjour en Ehpad de 2 000 € par mois dès 85 ans,
fils à la retraite à 67 ans, 1 000 scénarios. Décès fixé à 98 ans, transmission
dans 32 ans : 790 000 € d'aujourd'hui en tout dans le scénario médian, soit
395 000 € par enfant (264 000 € à 627 000 € dans 9 scénarios sur 10). Aucun
reste à charge. Le patrimoine médian du fils à 67 ans passe de 612 000 € à
1 019 000 € d'aujourd'hui ; sa courbe de capital et ses placements
d'aujourd'hui sont identiques avec ou sans héritage. À 3 000 € par mois, la
projection des parents est refusée (capital négatif) : aucune vue n'est
produite.

### Conséquences et écarts déclarés

- Le décès ne varie pas d'un scénario à l'autre : la vue ne dit rien d'un
  décès plus précoce (héritage plus tôt, Ehpad plus court) ni plus tardif.
- L'héritage suit les marchés de chaque scénario, mais les décisions du proche
  n'en tiennent pas compte : ni ses placements d'aujourd'hui ni le financement
  de ses projets ne dépendent de lui. L'effet mesuré par la PR 221 sur la
  prudence des placements de long terme n'est pas capté.
- Le reste à charge n'apparaît que dans les scénarios de marché défavorables.
  Une projection dont la courbe de capital ne finance pas la maison de
  retraite est refusée, sans vue : son reste à charge n'est pas montré.
- Le reste à charge se partage à parts égales entre les enfants à l'écran ; en
  droit, l'obligation alimentaire de chacun est fixée par un juge selon ses
  ressources. Il est montré au proche, pas retiré de sa projection.

## Avenant 2 (2026-12-21) — le reste à charge passe d'une génération à l'autre

Demande de Sébastien Gallet : dans une projection parent–enfant, le reste à
charge des parents passe à l'enfant, et inversement, clairement identifié ;
il est présenté en total, sans partage entre enfants.

- La vue porte le reste à charge de son auteur année par année et scénario
  par scénario (`FamilyView.shortfall_by_year`, `uncovered_by_year`) : la
  hausse sur l'année de ce que ni ses placements ni son immobilier ne
  couvrent, en euros d'aujourd'hui. Une projection sans enfant peut aussi
  partager sa vue : elle ne porte alors que ce reste à charge.
- Celui qui associe la vue dit de qui elle vient. La vue de ses parents lui
  apporte leur héritage et leur reste à charge ; celle de son enfant,
  seulement le reste à charge. Il paie ce reste à charge en entier, l'année où
  il apparaît, prélevé sur ses placements dans chaque scénario
  (`plan_tranches(scenario_inflows=…)` avec des montants négatifs), sous la
  ligne « Reste à charge d'un proche payé » de la cascade et un texte « Reste
  à charge de vos parents » ou « de votre enfant ».
- Le partage entre frères et sœurs selon les moyens de chacun demande de
  calculer tous les enfants ensemble : reporté.

Limite trouvée à la mesure : le contrôle « capital négatif » de la projection
ignore l'épargne déjà placée. Pour les parents d'exemple (180 000 €
d'assurance-vie, maison de 380 000 €), il refuse la projection dès 2 200 € par
mois d'Ehpad, alors que leur patrimoine couvre ce séjour dans tous les
scénarios (à 2 100 € par mois : 389 000 € par enfant en médiane, aucun reste à
charge). Tant que ce contrôle n'est pas corrigé, un reste à charge réel des
parents n'atteint presque jamais une vue : il n'apparaît que dans des
scénarios de marché défavorables.

## Avenant 3 (2026-12-21) — l'épargne déjà placée finance d'abord, le déficit devient un reste à charge

Choix de Sébastien Gallet (« Oui, puis déficit en reste à charge »).

- Le contrôle « capital négatif » compte désormais l'épargne déjà placée. Ce
  que la courbe de capital ne finance pas (projets, Ehpad, années d'épargne
  négative) est pris sur cette épargne, l'année où il manque, dans tous les
  scénarios (`pipeline.savings_draws`, `plan_tranches(savings_draws=…)`). La
  comparaison se fait sans autre rendement que l'inflation, et le prélèvement
  suit la répartition du plan, pas les placements détenus (lacune déclarée).
  Au-delà de cette épargne, la projection est refusée comme avant.
- Pour une vue partagée, elle n'est pas refusée : le déficit qui dépasse
  l'épargne placée rend les placements négatifs dans les scénarios concernés,
  et ce que l'immobilier ne couvre pas devient le reste à charge de la vue.
- Un patrimoine entier (assurance-vie et immobilier compris) déficitaire au
  décès ne transmet rien, assurance-vie comprise : elle aurait servi à payer
  les dépenses (`transmission`).

Mesure (parents d'exemple, 1 000 scénarios) : à 3 000 € par mois d'Ehpad,
refusé avant, 138 000 € pris sur l'épargne placée, 301 000 € par enfant en
médiane, aucun reste à charge. À 6 000 € par mois : reste à charge dans 48 %
des scénarios, 112 000 € d'aujourd'hui en tout en médiane, dès les 65 ans du
fils ; 71 000 € par enfant en médiane. `optimal_portfolio.json` identique.

## Avenant 4 (2026-12-21) — seule l'épargne liquide paie, la maison revient aux enfants

Remarque de Sébastien Gallet : un flux négatif ne peut être pris que sur une
épargne liquide (PEA, assurance-vie par rachat partiel), pas sur un bien
immobilier, un crédit ou un compte à terme. Choix « Non : seule l'épargne
liquide ».

- Le catalogue des placements porte un champ obligatoire `liquid`. Seule
  l'épargne liquide déjà placée finance ce que la courbe de capital ne finance
  pas (`pipeline.savings_draws`) ; une épargne illiquide ne l'évite pas.
  À confirmer : `av_scpi` est marquée liquide (rachat partiel du contrat),
  `scpi_direct` ne l'est pas.
- Le reste à charge d'une vue partagée commence dès que l'épargne liquide est
  épuisée, l'année où elle l'est (`uncovered_by_year` sur les seules
  enveloppes liquides), même si une maison ou une épargne illiquide reste.
  Elles ne sont pas vendues pour payer.
- Le proche paie ce reste à charge (`transmission(shortfall_paid=True)`) : là
  où les placements sont épuisés, la succession est la seule maison (et les
  biens loués), sans assurance-vie ni prélèvements au décès, et elle revient
  aux enfants. Cela remplace, pour une vue partagée, la règle de l'avenant 3
  selon laquelle un patrimoine entier déficitaire ne transmet rien.

Mesure (parents d'exemple, 1 000 scénarios, Ehpad à 6 000 € par mois) : reste
à charge dans 95 % des scénarios (48 % quand la maison comptait), 334 000 €
d'aujourd'hui en tout en médiane, dès les 61 ans du fils ; la maison transmise
donne 190 000 € par enfant en médiane. `optimal_portfolio.json` identique.
