# Page d'accueil publique, en trois versions

Trois versions d'une même page d'accueil, comparées par un test A/B. Le but de
la page est l'inscription à la liste d'attente.

| Version | Angle |
|---|---|
| `a` | L'éventail : une fourchette plutôt qu'un chiffre unique |
| `b` | Le chemin du foyer : les projets d'une famille jusqu'à la retraite |
| `c` | Le relevé : ce que prennent les frais et l'impôt |

## Construire et regarder

```bash
python -m landing.build                                  # écrit outputs/landing
python -m http.server --directory outputs/landing 8000
```

`http://localhost:8000/` tire une version au sort. `http://localhost:8000/b.html`
montre une version précise, sans tirage ni comptage.

## Chiffres

Aucun montant n'est écrit dans les modèles. Ils viennent de `figures.json`,
calculé par le moteur sur la saisie d'exemple « foyer à contraintes multiples ».
Après un changement voulu du moteur, `python -m landing.figures` les met à jour ;
`tests/test_landing.py` échoue tant que ce n'est pas fait, ou si une phrase écrite
autour des chiffres (« deux creux », « environ un tiers ») devient fausse.

## Test A/B

- L'accueil tire une version à parts égales, à chaque arrivée. Rien n'est enregistré
  dans le navigateur (ni cookie, ni `localStorage`) : un visiteur qui revient peut
  voir une autre version et compte comme une nouvelle visite.
- Un lien direct vers une version, ou une page rechargée, reste hors du test.
- Chaque arrivée par le tirage envoie une visite à `collecte.php`, qui ajoute 1 à un
  compteur par jour et par version. Une inscription part chez Brevo avec sa version.
- Résultat d'une version : contacts confirmés dans Brevo (`PAGE_VERSION`, avec
  `PAGE_TIRAGE` = `oui`) divisés par visites. Les compteurs `signup` de la base
  donnent les demandes, avant confirmation.

```sql
SELECT variant, event, SUM(total) FROM landing_counts GROUP BY variant, event;
```

Rien ne filtre les robots qui exécutent JavaScript : ils gonflent les visites des
trois versions de la même façon.

**Ce que le test peut voir.** Avec les objectifs proposés dans le plan marketing
(5 000 visiteurs, 300 inscrits, soit 6 % et environ 1 670 visiteurs par version),
une version doit atteindre environ 9 % pour se détacher d'une autre à 6 %
(puissance 80 %, seuil 5 % corrigé pour trois comparaisons). Un écart plus petit
ne permet pas de conclure.

## Site spécialisé : Indépendance financière

```bash
python -m landing.build --site independance      # écrit outputs/landing-independance
python -m landing.independence_figures           # après un changement voulu du moteur
```

Une seule page, sans tirage : chaque arrivée compte une visite, y compris une page
rechargée. Dans les compteurs et chez Brevo, sa version est `i`. Elle va dans le
dossier de son sous-domaine, avec son propre `financyou-config.php` à côté de ce
dossier : `collecte.php` n'accepte que l'adresse écrite dans ses réglages.

## Site spécialisé : Séparation

```bash
python -m landing.build --site separation        # écrit outputs/landing-separation
python -m landing.separation_figures             # après un changement voulu du moteur
```

Même fonctionnement que la page Indépendance financière ; sa version est `s`.

## Site spécialisé : Green CO₂

```bash
python -m landing.build --site green             # écrit outputs/landing-green
python -m landing.green_figures                  # après un changement voulu du moteur
```

Même fonctionnement ; sa version est `g`.

## Mise en ligne : OVHcloud et Brevo

Sans `--site-url`, la construction donne un aperçu : pages cachées aux moteurs de
recherche, aucun envoi, formulaire qui dit que les inscriptions sont fermées.

Il faut d'abord :

- le nom vérifié, puis le domaine et l'hébergement OVHcloud Starter, en choisissant
  un centre de données en France (Gravelines) ;
- les mentions légales et la page de confidentialité, qui cite OVHcloud et Brevo ;
- la confirmation de « Ouverture prévue en avril 2027 » et « Gratuit au lancement » ;
- la relecture par un avocat de « pas un conseil personnalisé ».

**Dans Brevo**

1. Créer une liste « Liste d'attente » et noter son numéro.
2. Créer deux attributs de contact, de type texte : `PAGE_VERSION` et `PAGE_TIRAGE`.
3. Créer un modèle d'e-mail de confirmation, étiquette `optin`, dont le bouton est un
   lien « Double opt-in ». L'activer et noter son numéro.
4. Créer une clé d'API.

**Chez OVHcloud**

1. Créer la base de données. La table se crée seule à la première visite.
2. Copier `server/financyou-config.exemple.php` sous le nom `financyou-config.php`, à
   côté du dossier `www` et jamais dedans, puis le remplir. Il contient des secrets :
   il ne va pas dans le dépôt.
3. Construire le site et envoyer le contenu de `outputs/landing` dans `www`, fichier
   caché `.ovhconfig` compris (il choisit PHP 8.3) :

   ```bash
   python -m landing.build --site-url https://exemple.fr \
     --legal-url mentions.html --privacy-url confidentialite.html
   ```

4. S'inscrire avec sa propre adresse, cliquer sur le lien reçu et vérifier que le
   contact arrive dans la liste avec sa version.

`daily_signups` plafonne les inscriptions du jour, pour qu'un robot n'épuise pas les
300 e-mails quotidiens de l'offre gratuite de Brevo. L'adresse n'est gardée que chez
Brevo : ni dans la base, ni dans un journal.

Les polices sont servies par le site (licence SIL OFL, voir `static/fonts`) : aucun
appel à un tiers.
