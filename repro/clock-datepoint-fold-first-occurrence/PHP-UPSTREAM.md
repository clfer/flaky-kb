# Peut-on corriger PHP pour l'heure répétée en Irlande et au Maroc ?

Note d'analyse écrite avec une IA, le 2026-12-16. **Rien ici n'est à copier dans un ticket, un commentaire ou une PR de
timelib** : ce projet l'interdit (voir « Ce que tu peux faire »).

## Réponse courte

- **Oui, c'est corrigible**, dans timelib (la bibliothèque de dates copiée dans PHP, `ext/date/lib`).
- **C'est un vrai bug, plus large que `DatePoint`.** À Dublin, pendant la première des deux heures répétées,
  `setTimestamp($t)->getTimestamp()` ne rend pas `$t` : il rend une heure de plus. Le même bug à Londres a été accepté et
  corrigé dans PHP 8.1.7 ([GH-7959](https://github.com/php/php-src/issues/7959)).
- **Pour `DatePoint`, une seule chose est à corriger : la chaîne avec zone** (`2026-10-25 01:30:00 Europe/Dublin`). Dans un
  essai local, les instants faux passent de 123 à 12 sur 35376, et aucun test de `ext/date` n'échoue.
- **La PR ouverte [24738](https://github.com/php/php-src/pull/24738) n'aide pas `DatePoint`** : elle ne corrige que
  `setTime()` et `modify()`.
- **Frein principal : la règle anti-IA de timelib**, pas la technique. La correction doit être écrite par une personne.
- **Conseil** : ne pas attendre PHP pour la PR Symfony, et signaler toi-même `setTimestamp()` à Dublin, avec tes mots.

## Le bug en un script

```php
<?php
// 2026-10-25 00:30 UTC = 01:30 +01:00 : première des deux 01:30 du jour
$t = 1792888200;
foreach (['Europe/Dublin', 'Europe/London'] as $id) {
    $tz = new DateTimeZone($id);
    $d = (new DateTimeImmutable("@$t"))->setTimezone($tz);
    echo "$id, attendu : ", $d->format('H:i P'), "\n";
    foreach ([
        'setTimestamp()'       => (new DateTimeImmutable('now', $tz))->setTimestamp($t),
        'setTime()'            => $d->setTime(1, 30),
        'chaîne avec zone'     => new DateTimeImmutable("2026-10-25 01:30:00 $id"),
        'décalage puis zone'   => new DateTimeImmutable("2026-10-25T01:30:00.0+01:00 $id"),
        'chaîne + objet zone'  => new DateTimeImmutable('2026-10-25 01:30:00', $tz),
        'unserialize()'        => unserialize(serialize($d)),
    ] as $nom => $r) {
        printf("  %+5d s  %s  %s\n", $r->getTimestamp() - $t, $r->format('H:i P'), $nom);
    }
}
```

Sortie, PHP 8.4.28, tzdata 2026.6 :

```
Europe/Dublin, attendu : 01:30 +01:00
  +3600 s  01:30 +00:00  setTimestamp()
  +3600 s  01:30 +00:00  setTime()
  +3600 s  01:30 +00:00  chaîne avec zone
  +3600 s  01:30 +00:00  décalage puis zone
  +3600 s  01:30 +00:00  chaîne + objet zone
  +3600 s  01:30 +00:00  unserialize()
Europe/London, attendu : 01:30 +01:00
     +0 s  01:30 +01:00  setTimestamp()
     +0 s  01:30 +01:00  setTime()
     +0 s  01:30 +01:00  chaîne avec zone
  +3600 s  01:30 +00:00  décalage puis zone
  +3600 s  01:30 +00:00  chaîne + objet zone
  +3600 s  01:30 +00:00  unserialize()
```

Dublin et Londres ont ce jour-là les mêmes décalages et reculent au même instant. Les trois dernières lignes sont fausses
aussi à Londres : c'est une autre limite, voir les options b et c.

Dublin se trompe aussi avec `setDate()`, `setISODate()` et `modify('+0 sec')`. Restent justes : `setTimezone()`,
`createFromInterface()`, `clone`, `setMicrosecond()` et `add()` avec une durée nulle. On peut donc obtenir la bonne date,
mais par un **nouvel objet** ; le constructeur de `DatePoint` doit remplir `$this` et ne peut pas s'en servir.

## La cause, confirmée

Vérifiée avec un PHP 8.4.28 compilé avec une trace. Lignes de la branche `PHP-8.4`. Le fichier `tm2unixtime.c` est identique
dans PHP 8.4, 8.5, 8.6, `master` et timelib `master`.

Dans la base des fuseaux, l'heure d'hiver irlandaise (GMT) est marquée « heure d'été » (`isdst` 1), et l'heure d'été (IST) est
marquée « normale » (`isdst` 0). C'est voulu : un ancien ticket à ce sujet est classé
[« Not a bug »](https://bugs.php.net/bug.php?id=76983).

`do_adjust_timezone()` (`ext/date/lib/tm2unixtime.c:341`) choisit entre les deux heures possibles. Après un premier calcul,
elle peut vérifier l'autre côté du changement, dans deux cas seulement :

| Ligne | Elle regarde | Si |
|---|---|---|
| 383 | 2 h avant | décalage ≥ 0, `dst` demandé, et le premier calcul tombe hors « été » |
| 393 | 2 h après | décalage ≤ 0, `dst` non demandé, et le premier calcul tombe en « été » |

Les deux cas supposent que « été » veut dire « la première des deux heures ». En Irlande, c'est l'inverse :

- **`setTime()`, `setTimestamp()`, etc.** : l'objet sait qu'il est en IST (`dst` = 0, décalage 3600). Le premier calcul tombe
  sur GMT, décalage 0, « été ». C'est donc le cas 393 qui s'applique : PHP cherche 2 h **après**, alors que la bonne heure
  est **avant**. Il ne trouve rien et garde la seconde.
- **Windhoek avant 2018** : le décalage vaut 3600 et le premier calcul tombe en « été ». Aucun des deux cas ne s'applique.
- **Chaîne avec zone** : le parseur ne remplit jamais `dst`. Il garde la valeur « non renseigné », -9999999
  (`parse_date.re:2075`), qui n'est pas zéro et compte donc comme « été ». À Paris ou à New York, cela donne la première
  heure, **par chance**. À Dublin, le cas 383 ne s'applique pas, et on reste sur la seconde.
- **`unserialize()` et chaîne + objet zone** : `have_zone` vaut 0, le bloc est sauté (ligne 381). Seul compte le premier
  calcul, d'où la seconde heure à Paris et la première à New York.

**Correction à l'hypothèse de départ** : remettre le test de `dst` à l'endroit ne suffirait pas. Cela réparerait
`setTime()`, mais pas la chaîne avec zone, qui n'a pas de `dst`. Et des zones changent de décalage sans changer `isdst`. Il
faut comparer des **décalages**, et décider quoi faire quand aucun n'est demandé.

### Combien de cas

Retours en arrière de 2015 à 2030, zones de `listIdentifiers()` :

| Sens de `isdst` | Retours | Zones | Première heure par une chaîne | Seconde heure par une chaîne |
|---|---|---|---|---|
| été → normal (Paris, New York) | 2136 | 155 | toujours | toujours |
| normal → été (Dublin, Casablanca, El_Aaiun, Windhoek) | 35 | 4 | **jamais** | toujours |
| sans changement de `isdst` | 22 | 16 | toujours | sauf 3 fois |

Les 123 instants faux se partagent en 105 pour ces quatre zones (Dublin 48, Casablanca 24, El_Aaiun 24, Windhoek 9) et
18 pour des changements de décalage sans lien avec l'heure d'été (Metlakatla 8, Casey 6, Ciudad_Juarez 4).

## Ce qu'on peut corriger

| | Où | Effet sur le code existant | Pour `DatePoint` |
|---|---|---|---|
| **0. `setTimestamp()`, `setTime()`, `setDate()`…** | timelib | Surtout des dates aujourd'hui fausses | Aucun |
| **a. Chaîne avec zone** | timelib | À Dublin et au Maroc, l'heure ambiguë passe de la seconde à la première, comme ailleurs | **Presque tout** |
| **b. Décalage ignoré devant la zone** | timelib, parseur | Plus large : le décalage écrit serait enfin lu | Tout, en principe |
| **c. `unserialize()`** | `php_date.c`, plus le format | Risqué : format des données | Tout, mais lourd |

**0. Méthodes `set…()`.** L'objet connaît déjà son décalage : il suffit de le garder s'il reste valable. Le manuel dit que
[`setTime()`](https://www.php.net/manual/fr/datetimeimmutable.settime.php) prend la première heure depuis PHP 8.1 ; Dublin
ne le respecte donc pas.

**a. Chaîne avec zone.** Règle proposée : sans décalage demandé, prendre la première heure dans toutes les zones. Essai local,
jeté ensuite : 35 retours sur 35 réparés, 12 instants faux au lieu de 123, tests de `ext/date` tous verts (693). Je n'ai
trouvé aucun test qui fixe le comportement actuel à Dublin. Pas de changement à faire dans `DatePoint` : il essaie déjà
cette forme.

**b. Décalage puis zone.** Dans `2026-10-25T01:30:00.0+01:00 Europe/Dublin`, le parseur lit `+01:00`, puis l'écrase en lisant la
zone (`timelib_parse_zone()`, `parse_date.re:962`). Aucun avertissement : même `+07:00` est accepté. Sans fraction, PHP garde
le décalage, perd la zone et avertit « Double timezone specification ». Je n'ai trouvé ni test ni documentation de la
forme avec fraction. Il faudrait décider quoi faire d'un décalage impossible pour la zone : c'est un choix de conception.
Attention, la PR Symfony utilise cette forme pour obtenir la **seconde** heure à New York. Si PHP lisait le décalage, elle
continuerait de marcher.

**c. `unserialize()`.** Les données contiennent l'heure locale et le nom de la zone, sans décalage : l'information est perdue
dès `serialize()`. Il faudrait ajouter un champ. Un PHP actuel qui lit des données avec un champ `offset` en fait une
propriété dynamique et affiche « Deprecated » (vérifié). Cela mérite une discussion publique, sans doute une RFC.

**Changer aussi « chaîne + objet zone » : à éviter.** Le test
[`DateTime_construct-dst-overlap.phpt`](https://github.com/php/php-src/blob/master/ext/date/tests/DateTime_construct-dst-overlap.phpt)
fixe exprès la seconde heure à Londres et à Amsterdam, avec le commentaire « Ensure consistency in future ». C'est la forme la
plus courante. En la changeant, ce test échoue.

**Tout faire dans `ext/date/php_date.c` ?** Possible techniquement, mais le mainteneur a déjà refusé cette voie : un bug de
timelib se corrige dans timelib, pas par un contournement dans PHP
([timelib 120](https://github.com/derickr/timelib/issues/120)).

## La PR 24738

Compilée et essayée sur PHP 8.4.28 :

- `setTime()` devient juste sur les 2193 retours mesurés, `modify()` dans les quatre zones essayées (Dublin, Casablanca,
  Londres, New York), et les tests de `ext/date` passent.
- Rien ne change pour les chaînes, l'objet zone et `unserialize()` : toujours **123** instants faux.
- `setTimestamp()`, `setDate()` et `setISODate()` restent faux à Dublin. Elle est donc incomplète même pour son sujet.

**Une seule correction peut-elle couvrir `setTime()` et le constructeur ?** Oui, l'idée est bonne : essayer les décalages de la
zone et garder ceux qui sont valables. Mais on ne peut pas appeler la fonction de la PR telle quelle depuis le constructeur.
Elle y prend pour « décalage voulu » une valeur qui n'en est pas une : 0 pour une chaîne avec zone, le décalage
**d'aujourd'hui** avec un objet zone (d'après le code, le résultat dépendrait donc de la saison). Essai : 1947 instants faux et 5 tests en
échec. Il faut pouvoir dire « aucun décalage voulu ».

État au 2026-12-16 : ouverte, sans revue. Son auteur attendait timelib, où la même correction a été
[fermée](https://github.com/derickr/timelib/pull/191) uniquement parce qu'elle était faite avec une IA.

## Ce que tu peux faire

**Les règles**

- **timelib** ([README](https://github.com/derickr/timelib/blob/master/README.rst#use-of-generative-ai)) : aucun contenu
  généré par une IA, ni code, ni documentation, ni ticket. Seule exception : traduire en anglais un texte écrit par toi, en
  joignant l'original.
- **php-src** ([CONTRIBUTING](https://github.com/php/php-src/blob/master/CONTRIBUTING.md#llm-usage-in-github-comments)) :
  pas d'interdiction trouvée. Les passages de commentaires écrits par une IA (hors traduction) sont à signaler en citation
  markdown. Rien n'est dit sur le code ; tu certifies avoir le droit de le soumettre. S'il existe déjà une PR, il faut
  l'aider plutôt qu'en ouvrir une autre.
- `ext/date` a pour responsable `derickr`, aussi mainteneur de timelib. Une correction faite avec une IA dans
  `php_date.c` a donc peu de chances, même si php-src ne l'interdit pas.

**Ce que je conseille, dans l'ordre**

1. **Envoyer la PR Symfony sans attendre**, en disant que Dublin et le Maroc restent faux à cause de PHP. Même si PHP est
   corrigé, les anciennes versions garderont le bug.
2. **Commenter [GH-24735](https://github.com/php/php-src/issues/24735) toi-même.** Vérifie d'abord le cas
   `setTimestamp()` avec ton propre script, puis décris-le avec tes mots. C'est le meilleur argument : un timestamp qui
   change n'a pas d'autre lecture, et GH-7959 sert de précédent. Parle aussi de la chaîne avec zone, sinon elle sera oubliée.
3. **Si tu veux écrire la correction** : dans timelib, à la main, en commençant par 0 puis a. La correction de
   [timelib 121](https://github.com/derickr/timelib/pull/121) a introduit les deux cas, et ses tests
   (`tests/c/issues.cpp`, `ISSUE120_TESTS`) n'ont aucune zone comme Dublin : c'est là que regarder. Tu as lu cette analyse
   faite avec une IA : dis-le au mainteneur et demande-lui si ta contribution est acceptable **avant** d'y passer du temps.
4. **Laisser b et c de côté** : ce sont des choix de conception, pas des corrections simples.

Versions : PHP 8.4 ne reçoit plus de corrections ordinaires après le 2026-12-31. Il faut viser PHP 8.5, qui utilise la branche
`v2022` de timelib ; 8.6 et `master` utilisent la version 2026.

## Autres liens

- [timelib 115](https://github.com/derickr/timelib/issues/115) : « comment choisir entre les deux heures ? ». Réponse du
  mainteneur en 2021 : timelib ne sait pas le faire pour l'instant.
- [php-src 21669](https://github.com/php/php-src/pull/21669), ouverte : `modify()` près des changements d'heure. Elle touche la
  même fonction que la PR 24738.
- [bug 68549](https://bugs.php.net/bug.php?id=68549) : l'ancien ticket corrigé par timelib 121.

## Ce qui n'a pas été vérifié

- Les essais sont faits sur PHP 8.4.28 seulement. Pour 8.5, 8.6 et `master`, je sais que `tm2unixtime.c` est identique, mais
  je n'ai rien exécuté.
- Les tests propres à timelib (`tests/c`) n'ont pas été lancés, ni les tests de PHP hors `ext/date`.
- L'option b n'a pas été essayée : son effet est déduit de la lecture. Aucune mesure de vitesse.
- `DatePoint` n'a pas été relancé sur le PHP modifié : le compte de 12 vient des trois mêmes formes, essayées directement.
- Les noms de zone hors de `listIdentifiers()` (`Eire`, `US/Eastern`…) n'ont pas été mesurés ici.
- La recherche de doublons a porté sur php-src, timelib et quelques tickets de bugs.php.net, pas sur les listes de diffusion.
