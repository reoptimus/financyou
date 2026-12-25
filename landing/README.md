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

`http://localhost:8000/` tire une version au sort. `http://localhost:8000/b.html?apercu`
montre une version précise, sans tirage ni comptage.

## Chiffres

Aucun montant n'est écrit dans les modèles. Ils viennent de `figures.json`,
calculé par le moteur sur la saisie d'exemple « foyer à contraintes multiples ».
Après un changement voulu du moteur, `python -m landing.figures` les met à jour ;
`tests/test_landing.py` échoue tant que ce n'est pas fait, ou si une phrase écrite
autour des chiffres (« deux creux », « environ un tiers ») devient fausse.

## Test A/B

- Le tirage est à parts égales. Le navigateur retient la version tirée et le fait
  que la visite a été comptée (`localStorage`) : pas de cookie, pas d'identifiant.
- Un lien direct vers une version passe aussi par le tirage.
- Un navigateur qui refuse le stockage voit une version, hors du test.
- Avec `--endpoint`, la page envoie en `POST`, en JSON :
  - `{"event": "visit", "variant": "b"}`, une fois par navigateur ;
  - `{"event": "signup", "variant": "b", "email": "…", "preview": false}`.
- Résultat d'une version : inscriptions (`preview` faux) divisées par visites.
- Le service qui reçoit ces envois doit accepter les requêtes du site (CORS,
  en-tête `Content-Type`), dédoublonner les adresses et filtrer les robots.

**Ce que le test peut voir.** Avec les objectifs proposés dans le plan marketing
(5 000 visiteurs, 300 inscrits, soit 6 % et environ 1 670 visiteurs par version),
une version doit atteindre environ 9 % pour se détacher d'une autre à 6 %
(puissance 80 %, seuil 5 % corrigé pour trois comparaisons). Un écart plus petit
ne permet pas de conclure.

## Avant la mise en ligne

La construction sans `--endpoint` est un aperçu : pages cachées aux moteurs de
recherche, aucun envoi, formulaire qui dit que les inscriptions sont fermées.
Il reste à fournir :

- le service de collecte des adresses, et l'hébergement ;
- les mentions légales et la politique de confidentialité (exigées par
  `--endpoint`), qui doivent aussi décrire le stockage de la version tirée ;
- la confirmation de « Ouverture prévue en avril 2027 » et « Gratuit au lancement » ;
- la relecture par un avocat de « pas un conseil personnalisé ».

Les polices sont servies par le site (licence SIL OFL, voir `static/fonts`) : aucun
appel à un tiers.
