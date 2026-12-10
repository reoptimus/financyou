# Indice des prix des logements anciens (INSEE)

`ipla_010567059_cvs.csv` : export BDM de la série idBank 010567059, « Indice des
prix des logements anciens - France métropolitaine - Ensemble - Base 100 en
moyenne annuelle 2015 - Série CVS », trimestrielle, 1996-T1 à 2026-T2 (dernière
valeur provisoire). Dernière mise à jour INSEE : 08/09/2026. Téléchargé le
2026-11-04 depuis https://www.insee.fr/fr/statistiques/serie/010567059, fichier
non modifié. Licence ouverte Etalab.

Série nominale (non déflatée), corrigée des variations saisonnières, prix seuls
(hors loyers). Lue par `examples/calibrate_real_estate_insee.py`.

# Indice des prix à la consommation (INSEE)

`ipc_001759970_annuel.csv` : moyenne annuelle (années complètes de 12 mois)
de la série idBank 001759970, « Indice des prix à la consommation - Base 2015
- Ensemble des ménages - France - Ensemble », mensuelle, 1990-01 à 2025-12.
Série arrêtée (remplacée par la base 2025) ; dernière mise à jour INSEE :
15/01/2026. Export BDM fourni le 2026-12-10 ; moyennes calculées par
`examples/extract_agent_data.py` (étape `consumer_prices`) à partir de
`valeurs_mensuelles.csv`. Licence ouverte Etalab. Sert à ramener un salaire
en euros 2012 pour lire les taux de remplacement de la DREES (ER926).
