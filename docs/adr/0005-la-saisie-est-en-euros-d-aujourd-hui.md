# ADR 0005 — La saisie est en euros d'aujourd'hui, le budget suit l'inflation

- **Statut** : proposé
- **Date** : 2026-12-07
- **Décideur** : Sébastien Gallet (choix du 2026-12-07 : la hausse saisie d'un
  revenu s'ajoute à l'inflation)
- **Complète** : l'ADR 0003, qui reste en vigueur.

## Contexte

Le générateur de scénarios simule l'inflation, et le patrimoine s'affiche en
euros d'aujourd'hui depuis la PR 128 : chaque scénario y est divisé par son
propre indice des prix. Mais le budget restait constant en euros courants : un
loyer de 900 € par mois valait encore 900 € dans vingt ans, et un salaire
« +1 % par an » perdait du pouvoir d'achat dès que l'inflation dépassait 1 %.
Exprimée en euros d'aujourd'hui, l'épargne du foyer fondait donc d'année en
année sans que rien ne le justifie.

## Décision

1. **Les montants saisis sont en euros d'aujourd'hui** : revenus, dépenses
   courantes, loyer, frais de garde, prix, apport, valeur et charges d'un bien
   loué.
2. **Le budget est calculé en euros de chaque année** : ces montants suivent
   l'inflation, et la hausse saisie d'un revenu ou d'un loyer **s'y ajoute**
   (0 % : le pouvoir d'achat reste le même). Une pension suit l'inflation
   après le départ à la retraite.
3. **Un crédit reste fixe en euros** : les annuités saisies, et celles d'un
   bien loué, calculées sur l'emprunt de son année d'achat, ne suivent pas
   l'inflation.
4. **Barème, seuils et plafonds du régime fiscal sont revalorisés comme les
   prix** : l'impôt de l'année t se calcule sur les montants ramenés en euros
   d'aujourd'hui, puis est remis en euros de l'année t. Le régime fiscal reste
   une donnée d'entrée inchangée (ADR 0001). C'est une hypothèse : la loi de
   finances revalorise le barème chaque année, d'un taux qu'elle choisit.
5. **Une seule inflation pour le budget** : la moyenne des hypothèses de
   marché (`inflation.mean` de `default-2026`), la même que celle du
   générateur. Le plan par tranches découpe **une** courbe de capital (ADR
   0003) ; un budget par scénario demanderait une courbe, des tranches et une
   optimisation par scénario.

Les plafonds de versement des enveloppes (PEA, livrets) restent fixes en
euros, comme dans la loi.

## Conséquences

- À inflation nulle, rien ne change (test `test_sans_inflation_rien_ne_change`).
  Sans crédit, le budget en euros de chaque année est exactement le budget à
  inflation nulle multiplié par l'indice des prix, impôt compris
  (`test_sans_credit_tout_le_budget_suit_les_prix`).
- Les chiffres changent. Exemple de l'application (1 000 scénarios, λ = 5),
  médiane à 60 ans : 200 724 → 249 649 € d'aujourd'hui (329 254 → 409 787 €
  de l'époque). Exemple « foyer complexe » : 677 146 → 870 412 € d'aujourd'hui,
  avec une hausse de loyer saisie ramenée de 2 % à 0 % en plus de l'inflation.
  L'exemple du dépôt (`complete_pipeline_with_files.py`) n'a pas de budget :
  inchangé.
- Le sens du champ « évolution annuelle » d'un revenu change : c'est
  désormais une hausse en plus de l'inflation. Une saisie enregistrée avant
  cette décision garde son taux, qui est relu comme un taux réel.
- Lacune déclarée : dans un scénario d'inflation forte, le budget monte moins
  vite que les prix simulés, et l'inverse ; l'écart de pouvoir d'achat entre
  scénarios est donc mal représenté pour l'épargne versée.
- Les montants des projets ne suivent pas encore l'inflation : prochaine PR,
  qui distinguera un projet payé comptant (indexé) d'un projet à crédit
  (annuités fixes).
