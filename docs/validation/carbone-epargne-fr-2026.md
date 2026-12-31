# Validation — Émissions financées fr-2026

- **Fichier** : `investment_calculator/financed_emissions/fr-2026.json`, statut `validated`
- **Rédigé par** : un agent (Claude), le 2026-12-30
- **Validé par** : Sébastien Gallet, le 2026-12-30, option « Valider tel quel », sur un
  tableau classé par émetteur

Un agent propose des valeurs et leurs sources ; il ne s'en porte pas garant
([ADR 0018](../adr/0018-l-epargne-se-compte-par-emetteur.md)).

## Valeurs, en kg de CO2e par an pour 1 000 €

| Émetteur | Directes | Avec scope 3 | Origine |
|---|---|---|---|
| États de la zone euro | 112 | sans objet | BCE, fin 2025 |
| Entreprises du monde | 36,8 | 360 | MSCI World, 31 mars 2026, converti en euros |
| Entreprises de la zone euro | 58,1 | 931,5 | Euronext Eurozone 300, 30 septembre 2026 |
| Entreprises financées par les assureurs | 32,4 | 457,6 | Médianes de cinq et de trois assureurs, fin 2025 |
| Immeubles des SCPI | 1,8 | non publié | Calcul sur trois SCPI de BNP Paribas REIM, fin 2025 |
| Caisse des Dépôts | 53,1 | non publié | Rapport de durabilité 2024 |

Médianes : 21, 27, 32,4, 37 et 57,6 pour les émissions directes (Sogécap, Suravenir, Predica,
CNP, Generali) ; 435, 457,6 et 494 avec le scope 3 (Sogécap, Generali, Suravenir).

## Calculs de FinancYou, non publiés tels quels

- **SCPI** : surface × émissions au m² ÷ valeur d'expertise. Le rapport ne précise pas les
  scopes.
- **Fonds en euros** : 57,3 % entreprises, 27,9 % États, 7 % immobilier, 7,8 % non calculé.
  Déduit du catalogue (72 % obligations et prêts, 17 % actions, 7 % immobilier) et des
  placements de l'assurance en 2024 (34,0 / 23,6 / 3,2 entre entreprises, États et prêts).

## Limites de la relecture

- Les rapports ont été lus en entier, sauf celui de la BCE et son cours de change, lus par un
  outil de lecture web. Le quotient des totaux de la BCE redonne bien 112.
- Pour Predica, les 145 et 444 kg publiés sur tout le portefeuille ne correspondent pas au
  quotient de ses propres totaux (136 et 278) : ils ne sont pas repris.
