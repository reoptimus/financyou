# ADR 0008 — Le GSE est risque-neutre, le monde réel vient d'un changement de mesure

- **Statut** : proposé ; porte de validation B3, en attente de Sébastien Gallet
- **Décideur** : Sébastien Gallet
- **Date** : 2026-12-17
- **Complète** : l'ADR 0001 (la fiscalité est une donnée d'entrée), l'ADR 0003 (plan par tranches).

## Contexte

Jusqu'ici, l'application tirait ses scénarios du mode simple de
`ScenarioGenerator` : des tirages normaux indépendants d'une année sur
l'autre, avec des pondérations écrites en dur (0,7 / 0,3, 0,8 / 0,2…), sans
courbe des taux et sans mesure risque-neutre. Le GSE stochastique (Hull-White,
Black-Scholes, immobilier selon le papier « risque neutre immobilier », RN-IMO)
n'était utilisé que par les scripts du papier.

Le chantier GSE (décisions de seb du 14 au 17 décembre 2026) a rendu ce GSE
cohérent et sourcé :

- A1 : garde de martingale en CI, filtre des taux retiré (PR #183).
- A4 : correction de martingale (PR #195).
- A2 : matrice de corrélation des chocs en données (PR #196).
- A5 : inflation persistante (PR #197).
- B1 : primes de risque et prime de terme (PR #199).
- B2 : bien loué valorisé par son bail (PR #200).

## Décision

1. **Le GSE de l'application est le GSE stochastique**, en euros, sur la
   courbe EIOPA d'avril 2018 et la volatilité Hull-White calée sur les
   swaptions de l'été 2018 (choix de seb du 2026-12-17 : « B3 sur 2018 »).
   `web_ui/pipeline.py` : `USE_STOCHASTIC_GSE = True`.
2. **Le socle est risque-neutre.** Chaque indice déflaté est une martingale
   (dérive RN-IMO, variance et covariance avec le déflateur), vérifiée en CI.
3. **Le monde réel vient d'un changement de mesure sur les mêmes chocs** : un
   vecteur λ de prix du risque. Pour les actions et l'immobilier, il équivaut
   aux primes de `risk_premia` (5 % et 1,5 %). Pour les taux, λ découle de la
   prime de terme à 10 ans (0,33 %, BIS WP 574) et ne porte que sur le fonds
   obligataire. Les taux courts ne sont pas décalés.
4. **Le mode simple quitte l'application.** Il reste dans la bibliothèque pour
   les tests rapides et les exemples, et deux tests de mécanisme de
   l'optimiseur le gardent explicitement.

## Conséquences

Tous les chiffres de l'application changent. Mesures sur 1 000 scénarios,
graine 42, avant et après :

- Saisie d'exemple, patrimoine médian à 20 ans : 278 000 → 215 000 €
  d'aujourd'hui.
- Foyer complexe, à 17 ans : 570 000 → 467 000 €.

La cause principale est la courbe de 2018 : le taux court moyen passe de
−0,4 % la première année à 3,0 % la vingtième. Le mode simple supposait 3 %
dès la première année. Tous les placements rapportent donc environ deux points
de moins.

L'optimiseur se tourne vers le fonds euros (de 0 à 85-95 %) au lieu du CTO
obligataire (77 %). Les actions passent de 22 % à 2-5 % : leur dispersion
cumulée est plus forte, car l'indice hérite de la variance intégrée des taux.

Un millésime de courbe et de swaptions récent (décision 6, phase D) changera
ces chiffres. Il se fera par un nouveau fichier et un recalage, sans toucher
au code.

## Hypothèses déclarées

- Courbe et volatilité de 2018, non représentatives des taux de 2026.
- Primes de risque constantes ; corrélation des chocs identique en
  risque-neutre et en monde réel.
- Les loyers d'un bien loué issus du scénario après son bail ne passent pas
  encore dans le budget (lacune de la PR #200).
