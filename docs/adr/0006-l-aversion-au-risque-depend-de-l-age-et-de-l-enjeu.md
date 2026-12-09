# ADR 0006 — L'aversion au risque dépend de l'âge et de l'enjeu de chaque tranche

- **Statut** : accepté ; valeurs des fichiers de données validées par SebG le 2026-12-09
- **Décideur** : Sébastien Gallet (2026-12-09 : « un mix des deux », questionnaire en mode simple, curseur en mode expert ; brouillon accepté)
- **Date** : 2026-12-09
- **Complète** : l'ADR 0004 (pénalité λ × H × variance), qui reste en vigueur.

## Contexte

Aujourd'hui, un seul λ vaut pour toutes les tranches et pour toute la vie, réglé
par un curseur sans repère. Le 2026-12-09, seb a demandé que λ varie à la fois
avec l'âge et avec l'enjeu de chaque somme, et que son niveau comme sa
variation soient calibrés, sans valeur arbitraire.

## Décision

### 1. Une aversion par tranche

    λ_tranche = λ₀ × A(âge, durée de la tranche) × E(tranche)

A est un plancher tiré de la gestion pilotée du PER (section 3), E un
relèvement tiré de la probabilité de financement choisie (section 4).

La pénalité reste celle de l'ADR 0004 : λ_tranche × H × w'Σw.

### 2. λ₀ : questionnaire de loteries (mode simple), curseur (mode expert)

λ est lu comme l'aversion relative au risque d'une utilité à aversion
constante (CRRA), dont la fonction moyenne-variance est l'approximation du
second ordre. Le questionnaire est celui de Barsky, Juster, Kimball et Shapiro
(1997, *Quarterly Journal of Economics*), repris par l'enquête américaine HRS et
le panel PSID : un emploi qui a une chance sur deux de doubler le revenu et une
chance sur deux de le réduire d'une part x. Selon les réponses, x vaut 1/3,
puis 1/2 ou 1/5, puis 3/4 ou 1/10.

Les seuils d'indifférence se calculent sans hypothèse (0,5·u(2) + 0,5·u(1−x) =
u(1), en CRRA) :

| Réduction x | 1/10 | 1/5 | 1/3 | 1/2 | 3/4 |
|---|---|---|---|---|---|
| γ d'indifférence | 7,53 | 3,76 | 2,00 | 1,00 | 0,31 |

Chaque classe de réponses donne un intervalle de γ. La valeur retenue dans
l'intervalle est l'estimation publiée par Kimball, Sahm et Shapiro (PSID 1996),
de la classe la plus prudente à la moins prudente : 6,7 ; 4,2 ; 3,5 ; 2,8 ;
2,2 ; 1,4. Elle est dans `risk_preferences/lottery-bjks-1997.json`, validée par SebG le
2026-12-09. L'écran affiche λ₀ avec la part d'actions
de long terme qui en découle (Merton : (μ − r) / (λ σ²), hypothèses de marché
du moment).

### 3. A(âge) : calé sur la gestion pilotée du PER

L'arrêté du 7 août 2019 (article 1er, JO du 11 août 2019) fixe, pour trois
profils, la part minimale d'actifs à faible risque (indicateur de risque SRI ≤ 3)
selon le nombre d'années avant la liquidation :

| Années avant la retraite | > 10 | ≤ 10 | ≤ 5 | ≤ 2 |
|---|---|---|---|---|
| Prudent | 30 % | 60 % | 80 % | 90 % |
| Équilibré | 0 % | 20 % | 50 % | 70 % |
| Dynamique | 0 % | 0 % | 30 % | 50 % |

Ces valeurs sont réglementaires : elles sont dans
`risk_preferences/per-gestion-pilotee-2019.json`, daté et sourcé, refusé au
chargement tant que `validated_by` est vide (validé par SebG le 2026-12-09, grille
de 2019 ; les modifications ultérieures de l'arrêté restent une lacune déclarée).
Pour chaque profil et chaque palier, on cherche le plus petit λ dont la
répartition optimale, sur la frontière de l'app, place au moins cette part dans
les placements classés à faible risque (fonds euros, Livret A, obligations en
compte-titres ; pas les SCPI ni les actions).

Sans réallocation, les années avant la retraite d'une tranche d'épargne
retraite sont sa durée. A(âge) agit donc comme un **plancher** : pour une tranche
de durée d, λ_d = max(λ₀, plus petit λ dont la répartition à la durée d respecte
la part minimale du palier de d). Écrit ainsi, un utilisateur déjà prudent
(λ₀ élevé) n'est pas rendu plus prudent qu'il ne faut, et A(âge) = λ_d ÷ λ₀.
L'utilisateur choisit son profil : prudent, équilibré ou dynamique.

### 4. E(tranche) : probabilité de financement choisie

Chaque projet reçoit une probabilité d'être financé : indispensable, important
ou souhaitable, avec un niveau par défaut fixé par l'utilisateur (proposé : 95 %, 80 %,
50 %), modifiable en mode expert. Le λ de la tranche est le plus petit λ, au
moins λ₀ × A, pour lequel la tranche vaut, à son retrait et après impôt, au
moins son montant dans cette part des scénarios. Si aucun λ n'y parvient, la
lacune est affichée (« les études ne sont financées que dans 88 % des cas au
mieux »). L'épargne retraite garde E = 1.

### 5. Bornes

Sur chaque frontière, λ_max (au-delà, tout est au placement le moins risqué) et
λ_min (en deçà, tout est au rendement maximal). Le curseur expert est borné à
cet intervalle, et un λ calculé qui atteint une borne est signalé.

## Réallocation (hors de cette décision)

Le PER fait évoluer **les mêmes sommes** au fil du temps. Le moteur ne réalloue
pas : une tranche garde la répartition de sa mise en place. Sans réallocation,
A(âge) ne s'applique qu'à l'épargne nouvelle, et une tranche placée 15 ans avant
la retraite reste dynamique jusqu'au bout, ce qui s'écarte du PER. La
réallocation dans les enveloppes sans impôt (arbitrages d'assurance-vie, PEA)
corrigerait cet écart. Elle n'est pas décidée ici : la première version ne
réalloue pas, et le déclare comme lacune.

## Conséquences

- Réglages neutres (λ₀ inchangé, profil dynamique avant 5 ans, tout
  « important » sans probabilité) : aucun chiffre ne change.
- Écart volontaire avec le R, à déclarer comme pour l'ADR 0004.
- L'ancien mécanisme d'ajustement selon l'âge de user_profile.py, non utilisé,
  est retiré.
- Coût de calcul : une optimisation par couple (durée, λ). λ est arrondi au
  pas du curseur (0,5) pour limiter leur nombre.
