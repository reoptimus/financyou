# Validation — Facteurs d'émission fr-2026

- **Fichier** : `investment_calculator/carbon_factors/fr-2026.json`, statut `validated`
- **Rédigé par** : un agent (Claude), le 2026-12-25
- **Validé par** : Sébastien Gallet, le 2026-12-25, sur la base de ce tableau, avec
  les quatre points ci-dessous retenus tels que proposés.

Un agent propose des valeurs et leurs sources ; il ne s'en porte pas garant
([ADR 0011](../adr/0011-le-carbone-a-deux-compteurs-et-ses-facteurs-sont-une-donnee-d-entree.md)).
Un fichier `draft` ne peut pas être affiché par l'application.

**Limite de la recherche.** Les facteurs viennent du modèle public Nos Gestes
Climat 5.5.0 (ADEME), qui cite la Base Empreinte. La Base Empreinte elle-même
n'a pas été consultée ligne à ligne.

## Valeurs à relire

| Donnée | Valeur | Origine citée par le modèle |
|---|---|---|
| Gaz naturel | 0,215 kg/kWh PCS | Base Empreinte, 2022, mix moyen |
| Fioul | 0,323 kg/kWh PCI | Base Empreinte |
| Électricité | 0,0461 kg/kWh | Base Empreinte, 2025, mix moyen de consommation |
| Propane en citerne | 0,2438 kg/kWh PCS | Dérivé : 3,46 kg/kg et 14,19 kWh/kg |
| Bois bûches, granulés | 0,039 et 0,0295 kg/kWh | Moyenne poêle et chaudière, facteurs E+/C- |
| Réseau de chaleur | 0,113 kg/kWh | Enquête FEDENE 2024 |
| Essence, gazole | 3,12 et 3,49 kg/l | Base Empreinte, usage routier |
| Fabrication d'une voiture | 5,53 kg/kg thermique ; 6,6 kg/kg électrique + 176,5 kg par kWh de batterie | BAFU ; étude ADEME sur les batteries |
| Avion | 0,30 kg/km en court courrier ; 0,18 au-delà | Le modèle ne cite pas la source dans la règle |
| Train, bus, métro | 0,00924 ; 0,110 ; 0,0074 kg/km | Base Empreinte, moyennes pondérées |
| Alimentation, achats, services, construction du logement | 2 159, 1 199, 1 398 et 766 kg par personne | Moyennes du modèle, sans réponse de l'utilisateur |
| Repère 2025 | 8 300 kg par personne | SDES, donnée provisoire |
| Repère 2050 | 2 300 à 3 100 kg par personne | Résumé de la SNBC 3, fourchette indicative |

## Points tranchés

1. **DPE et électricité : écart volontaire avec Nos Gestes Climat.** Le modèle
   5.5.0 multiplie l'énergie primaire du DPE par 1,9 pour obtenir l'énergie
   finale. Or 1 kWh final vaut 1,9 kWh primaire, comme l'écrit la note de ce même
   modèle : il faut diviser. FinancYou divise. Pour 100 m² en classe D chauffés à
   l'électricité, chauffage et eau chaude donnent environ 520 kg par an ici,
   contre environ 1 850 kg dans le modèle d'origine.
2. **Fabrication d'une voiture neuve comptée l'année d'achat.** Une compacte
   électrique ajoute environ 23 t la première année, une thermique 10 t. Nos
   Gestes Climat étale ce montant sur 240 000 km.
3. **Batterie de 112 kWh pour une grande berline.** C'est la valeur du modèle ;
   elle pèse 20 t sur 34 t de fabrication. À confirmer.
4. **Coût par tonne sans actualisation.** Les économies futures comptent autant que
   celles d'aujourd'hui.

## Écart mesuré avec Nos Gestes Climat

| Cas | Écart maximal admis par les tests |
|---|---|
| Logement moyen de 100 m², six énergies | 0,2 % |
| Gaz et électricité mesurés | 0,2 % |
| Neuf voitures, usage et fabrication | 0,2 % |
| Avion, train, postes moyens | 0,2 % |
| Classe D, trois combustibles | 5 % (cuisson traitée à part dans le modèle) |

Le bois n'est pas comparé : le modèle distingue quatre appareils, nous deux
combustibles.
