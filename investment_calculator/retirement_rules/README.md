# Règles de retraite

Âge légal d'ouverture des droits par date de naissance, une donnée
réglementaire traitée comme la fiscalité (ADR 0001) : un fichier par pays et
par millésime, lu par `modules/retirement.py`.

| Statut | Chargeable |
|---|---|
| `draft` | Non, sauf `allow_draft=True` (étude qui le déclare) : `DraftRetirementRulesError`. |
| `validated` | Oui. `validation.validated_by` nomme la personne qui a confronté chaque ligne au texte officiel. |

`fr-2026.json` est `validated` (SebG, 2026-12-10). Le calendrier de la réforme
2023 et sa suspension par la LFSS 2026 y sont repris de sources secondaires,
qui divergeaient pour le premier trimestre 1965 : la ligne retenue a été
validée telle quelle. Une nouvelle loi donne un nouveau fichier ; un millésime
existant ne se modifie pas.
