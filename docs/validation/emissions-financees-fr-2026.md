# Validation — Émissions financées par l'épargne, fr-2026

- **Fichier** : `investment_calculator/financed_emissions/fr-2026.json`, statut `draft`
- **Rédigé par** : un agent (Claude), le 2026-12-30
- **Validé par** : personne. Rien ne s'affiche dans l'application.

Tonnes de CO₂ équivalent par an et par million d'euros investi. Les PDF ont été
téléchargés et les pages citées relues, sauf le cours de la BCE, lu par extraction
automatique.

| Classe d'actifs | Sans scope 3 | Avec scope 3 | Portefeuille de référence | Source |
|---|---|---|---|---|
| Actions (compte-titres, unités de compte) | 36,8 | 359,9 | MSCI World, 31 mars 2026 | MSCI, p. 19 : 32 et 313 par million de dollars, × 1,1498 (BCE) |
| Actions européennes (PEA) | 76,6 | 798,4 | CAC 40, 30 septembre 2026 | Euronext, p. 2 : 61,8 + 14,8, puis 721,9 de scope 3 |
| Obligations | 57,6 | 457,6 | Entreprises détenues par Generali Vie, fin 2025 | Rapport 29 LEC 2025, p. 36 et 37 |
| SCPI | 6 | non calculé | Immobilier de Predica, fin 2025 | Rapport ESG 2025, p. 63 : 0,07 Mt pour 12,32 Md€ (entre 5,3 et 6,1) |
| Fonds en euros | 15,8 | 339,9 | Assureurs français, médiane 2023 | ACPR, février 2026, p. 16, données ISS ; voir le point 1 |
| Livret A | non calculé | non calculé | | Voir le point 2 |

## Points à trancher

1. **Fonds en euros.** L'étude de l'ACPR rapporte les émissions des seules
   entreprises à tous les investissements : les États comptent pour zéro, la valeur
   est donc un minimum. Elle comprend aussi les unités de compte et les assureurs
   non-vie. Avec tous les actifs identifiés, la médiane sans scope 3 est de 27,3
   (p. 13), mais l'ACPR ne publie pas son équivalent avec scope 3.
2. **Livret A.** Le fonds d'épargne publie 40 t par million pour ses actions et 18
   pour ses obligations d'entreprises (rapport 2025, p. 54 et 55), sans le scope 3
   ni les prêts au logement social, qui sont sa plus grande part.
3. **Obligations.** Generali mêle actions et obligations d'entreprises, et exclut
   le scope 3 du secteur financier. Suravenir donne 27 et 494 sur un périmètre
   voisin (déclaration 2025, p. 6) : l'écart entre assureurs est du simple au double
   sans scope 3, faible avec.
4. **Actions européennes.** Le CAC 40 est plus émetteur que l'indice mondial. Un
   fonds européen large peut s'en écarter.

## Pour valider

Relire les valeurs, puis renseigner `validated_by`, `validated_on` et passer
`status` à `validated`.
