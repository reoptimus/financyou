# ADR 0010 — Une vue se partage par un code court, chiffré et à durée limitée

- **Statut** : proposé ; hébergeur choisi par Sébastien Gallet le 2026-12-22 (OVHcloud)
- **Décideur** : Sébastien Gallet
- **Date** : 2026-12-22
- **Complète** : l'ADR 0009 (décision 5, échange par fichier d'abord).

## Contexte

La vue partagée (ADR 0009) circule par fichier : l'un le télécharge et l'envoie,
l'autre l'importe. Un code dicté au téléphone est plus simple. Il demande de
garder la vue sur un serveur pendant sa durée de vie, alors qu'une vue porte des
montants de patrimoine et, avec un reste à charge de maison de retraite, une
information proche d'une donnée de santé.

## Décision

1. **Le code** s'écrit FY-XXXX-XXXX : 8 caractères au hasard parmi 32, sans I, L,
   O ni U. Durée au choix : 24 heures, 7 jours ou 30 jours.
2. **Le stockage ne peut pas lire la vue.** `scrypt(code, secret du site)` donne
   le nom du dépôt et la clé AES-256-GCM. Ni le code ni la clé ne sont
   enregistrés. La date d'expiration est en clair mais authentifiée : la modifier
   rend la vue illisible.
3. **Stockage de fichiers compatible S3**, chez OVHcloud, plutôt qu'une base : une
   vue pèse environ 50 ko, et une base managée garde des sauvegardes où un code
   révoqué survivrait. Le versioning du conteneur doit rester désactivé pour la
   même raison.
4. **Expiration en trois temps** : l'application refuse un code expiré à la
   seconde près et l'efface ; chaque création efface les dépôts expirés ; une règle
   du stockage, posée par l'application, efface le reste même si le site ne sert
   plus.
5. **Révocation** par le code lui-même : depuis la session qui l'a créé, ou plus
   tard en le saisissant. Le proche qui connaît le code peut donc aussi l'effacer.
6. **Essais limités** : 5 codes refusés par quart d'heure et par session, 100 par
   heure pour tout le site.
7. **Accord séparé** : l'écran dit où la vue est enregistrée, pour combien de
   temps et ce qu'elle peut révéler, puis demande un accord propre au code.
8. **Facultatif** : sans les variables `FINANCYOU_CODES_*`, seul le fichier est
   proposé. Le fichier reste disponible dans tous les cas.

## Conséquences et écarts déclarés

- La limite du site vit dans la mémoire du processus : un redémarrage la remet à
  zéro. Avec 1 000 codes actifs, 100 essais par heure donnent environ une chance
  sur dix millions par heure de tomber sur l'un d'eux.
- Un visiteur malveillant peut épuiser cette limite et bloquer la saisie des codes
  pendant une heure. Le partage par fichier n'est pas touché.
- Changer le secret du site rend illisibles tous les codes en cours.
- L'application déchiffre la vue en mémoire : le lieu d'hébergement de
  l'application compte autant que celui du stockage. Streamlit Community Cloud
  héberge aux États-Unis.
- Un proche qui a déjà associé la vue la garde jusqu'à la fin de sa session.
- La conformité au RGPD n'est pas validée : relecture par une personne nommée
  avant toute ouverture publique.
