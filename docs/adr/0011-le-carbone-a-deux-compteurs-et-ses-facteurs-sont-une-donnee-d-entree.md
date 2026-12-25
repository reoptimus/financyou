# ADR 0011 — Le carbone a deux compteurs, et ses facteurs sont une donnée d'entrée

- **Statut** : proposé ; ordre des lots choisi par Sébastien Gallet le 2026-12-25
  (foyer et projets, puis placements)
- **Décideur** : Sébastien Gallet
- **Date** : 2026-12-25

## Contexte

FinancYou projette le patrimoine net d'impôt d'un foyer et de ses projets. On
veut projeter, à côté, le budget carbone des mêmes choix : chauffage, voiture,
voyages, travaux, et plus tard placements.

Deux difficultés. Les facteurs d'émission changent chaque année et aucun agent ne
peut s'en porter garant. Et les émissions financées par l'épargne recoupent
celles de la consommation : l'essence brûlée par le foyer figure aussi dans le
scope 3 du pétrolier dont il détient des actions.

## Décision

1. **Les facteurs d'émission sont une donnée d'entrée**, par pays et millésime,
   dans `investment_calculator/carbon_factors/*.json`, validée par un schéma. Un
   fichier `draft` est refusé au chargement, `validated_by` nomme une personne.
   Aucun facteur dans le code : un test de garde le vérifie.
2. **Deux compteurs, jamais additionnés** : l'empreinte du foyer et de ses
   projets d'une part, les émissions financées par l'épargne d'autre part.
3. **Le calcul carbone lit les résultats financiers sans les modifier.** Sans
   réponse carbone, les sorties de l'application sont identiques.
4. **La fabrication d'un véhicule neuf est comptée l'année de l'achat**, pas
   étalée. C'est l'année où la décision est prise ; un véhicule déjà possédé ou
   acheté d'occasion ne compte aucune fabrication.
5. **Ce que l'utilisateur n'a pas renseigné est une moyenne nationale, signalée
   comme telle.** Alimentation, achats, services et construction du logement
   sont des postes fixes par personne tant qu'aucune question ne les couvre.
6. **Le coût par tonne évitée n'est donné que si le coût net est connu.** Pour des
   travaux d'énergie, il l'est (coût moins économies). Pour une voiture, il
   manque le coût de la solution de rechange : le résultat dit pourquoi il est
   absent, plutôt que d'afficher un chiffre trompeur.
7. **Nos Gestes Climat (ADEME, licence MIT) est la référence de test.** On porte en
   Python les seules règles utiles, et on compare aux sorties du modèle d'origine.

## Conséquences

- Les facteurs restent constants dans le temps : une décarbonation future de
  l'électricité n'est pas simulée. C'est une lacune déclarée.
- Le repère national descend en ligne droite de l'empreinte 2025 vers la
  fourchette indicative 2050 de la SNBC 3. La ligne droite est notre hypothèse.
- L'écran carbone attend des facteurs validés par une personne.
- Les placements (lot 4) et un plafond carbone dans l'optimiseur (lot 5) feront
  l'objet de leurs propres décisions.

## Alternatives écartées

**Un seul total foyer + épargne.** Rejeté : il compte deux fois une partie des
émissions, et le scope 3 de l'épargne dominerait tout le reste.

**Exécuter le modèle Nos Gestes Climat dans l'application.** Rejeté : il est écrit
en Publicodes, pour JavaScript, et ne projette qu'une année.

**Appeler l'API Impact CO2.** Rejeté : une simulation archivée ne serait plus
rejouable, et une saisie de foyer partirait vers un tiers.
