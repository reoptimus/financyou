# ADR 0014 — Un site spécialisé est une description, pas une copie

- **Statut** : proposé
- **Décideur** : Sébastien Gallet (choix du 2026-12-30 : un pilote en sous-domaine)
- **Date** : 2026-12-30

## Contexte

Seb veut présenter des sujets précis (indépendance financière, séparation,
transmission) sur des sites spécialisés, tous fondés sur le même moteur. Il a choisi
de commencer par un pilote, l'indépendance financière, en sous-domaine de FinancYou.
FinancYou reste le site principal et garde toutes ses pages.

## Décision

1. **Un fichier par site** dans `web_ui/sites/`, contrôlé par `schema.json` : pages
   montrées, ordre, page de résultat, textes d'accueil, exemples. Aucun taux, montant
   ni hypothèse : le schéma les refuse. Même saisie, mêmes chiffres partout.
2. **Une seule application et un seul programme.** Le site se reconnaît à la première
   partie de l'adresse (`independance.…`) ; toute autre adresse ouvre FinancYou.
   `FINANCYOU_SITE` impose un site, pour l'essayer sur son ordinateur.
3. **Le même format de saisie.** Une rubrique remplie ailleurs et non montrée ici reste
   dans la saisie, et l'écran le dit.
4. **Une page d'accueil publique par site**, sans test A/B, comptée à part.
5. **Un seul calcul de scénarios à la fois** (`generate_scenarios`). Les tirages
   passent par le générateur global de numpy : deux visiteurs simultanés recevaient
   des chiffres différents pour la même saisie, malgré la graine.

## Conséquences et écarts déclarés

- Ajouter un site dont les pages existent est une opération de données. Un sujet
  nouveau demande d'abord sa page de résultat.
- Le serveur placé devant l'application doit transmettre l'en-tête `Host` d'origine.
- La génération des scénarios est mise en file entre visiteurs d'un même programme.
  Tirer les nombres dans un générateur propre à chaque calcul lèverait cette attente,
  mais demande de modifier tous les modèles stochastiques.
- Le divorce ne se saisit pas sur le pilote, dont la page de résultat le refuse ;
  s'il est déjà dans la saisie, il s'affiche pour être retiré.
- `app_enhanced.py` n'est pas découpé : les pages se choisissent sans cela.
- Aucun site n'est ouvert au public avant la porte 1.
