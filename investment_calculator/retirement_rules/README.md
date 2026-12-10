# Règles de retraite

Âge légal d'ouverture des droits par date de naissance, une donnée
réglementaire traitée comme la fiscalité (ADR 0001) : un fichier par pays et
par millésime, lu par `modules/retirement.py`.

| Statut | Chargeable |
|---|---|
| `draft` | Non, sauf `allow_draft=True` (étude qui le déclare) : `DraftRetirementRulesError`. |
| `validated` | Oui. `validation.validated_by` nomme la personne qui a confronté chaque ligne au texte officiel. |

`fr-2026.json` est `draft` : le calendrier de la réforme 2023 et sa suspension
par la LFSS 2026 y sont repris de sources secondaires, qui divergent pour le
premier trimestre 1965. À valider contre info-retraite.fr ou Légifrance.
Une nouvelle loi donne un nouveau fichier ; un millésime existant ne se modifie
pas.
