# claude-talk — conventions de travail


## Mobile first : l'écran de référence est un téléphone, pas un écran de bureau

Cette app se vit **à la voix, sur un iPhone**, une main sur le téléphone. L'écran de
bureau existe — c'est celui où on la développe — mais il n'est jamais celui qui décide.
Toute question de rendu se tranche d'abord à **390 px de large**, et seulement ensuite
au large.

Concrètement, pour toute interface nouvelle ou touchée :

- **Ce qui se presse fait au moins 40 px de haut.** Un bouton qu'on rate à la première
  tentative est un bouton qu'on ne réessaie pas.
- **Ce qui se lit fait au moins 13 px**, et le texte principal 14. Ce qui est confortable
  à soixante centimètres est étouffé dans la main.
- **Un panneau prend la largeur qu'on lui donne, pas celle que son contenu concède.**
  `width:max-content` est un piège : la largeur change à chaque ouverture, et au premier
  texte long elle s'effondre.
- **Les classes courtes se rencontrent.** Mesuré le 30 novembre 2026 : la ligne question
  du panneau des choses en attente portait la classe `q` — déjà prise par la pastille de
  quota de l'en-tête, avec son `display:inline-flex` et son `white-space:nowrap`. Le texte
  tombait à **70 px de large sur 13 lignes** pendant que la ligne voisine en faisait 404.
  Rien ne débordait, rien ne levait d'erreur : c'était juste illisible.

**Et ça se mesure, ça ne se regarde pas.** `voix/test_rendu.js` rend la page dans un vrai
Chrome, deux fois : au large, et à `rendre(390, 844)`. Ce qui ne s'ouvre qu'au doigt —
un panneau, un menu — ne se mesure dans aucune page au repos : il faut l'**ouvrir dans le
test**, rempli d'un contenu long, sinon l'assertion passe sur un panneau vide et ne
protège rien. Les tailles de police, le nombre de lignes qu'un texte occupe vraiment et
la hauteur des cibles s'y affirment comme le reste.

`rendre()` loge la page dans un cadre en dessous de 500 px : Chrome refuse une fenêtre plus
étroite, et jusqu'au 27 décembre 2026 « 390 px » en mesurait 500 sans le dire.


## Versions : une tâche finie monte le numéro, et la montée atteint l'app

Une carte du tableau de bord qui affiche « sans version » ne peut pas dire si l'app
qu'on tient dans la main est la dernière. C'est tout ce qu'on demande à un numéro.
Avant le 4 octobre 2026, trois projets sur sept n'en avaient aucun, et aucun des
sept n'avait jamais été étiqueté : Halo affichait 0.9.1 avec quatre-vingt-un commits
depuis, et le paquet servi au téléphone avait onze jours.

**À chaque tâche aboutie, après le commit :**

```
version-projet fix     # une correction : ce qui marchait marche mieux
version-projet min     # une nouveauté : quelque chose de neuf m'attend dans l'app
version-projet maj     # je dois refaire quelque chose (voir ~/.claude/CLAUDE.md)
git push --follow-tags
```

`version-projet` écrit `VERSION`, propage le numéro dans les `package.json` et
`app.json`, régénère le `CHANGELOG` quand le projet sait le faire, commite et pose
une **étiquette Git `vX.Y.Z`**. C'est l'étiquette qui fait foi : un fichier dit ce
qu'on a écrit, une étiquette dit *quand on l'a sorti*.

**Puis la montée atteint l'app toute seule — il n'y a rien à faire de plus.** Un
numéro qui monte sans que l'application change n'a rien réglé : c'était le défaut
d'origine, et le bouton « Mettre à jour » du tableau ne faisait que le déplacer d'un
cran, puisqu'il demandait un geste qu'on ne faisait pas. La veille du tableau regarde
les dépôts toutes les deux minutes ; dès qu'une étiquette `vX.Y.Z` apparaît sur HEAD
avec un arbre propre, elle reconstruit le paquet et redémarre le service qui le sert.

**Donc : ne termine jamais une tâche par « il ne reste plus qu'à mettre à jour
l'application ».** Pousser l'étiquette EST la mise à jour. Le dire laisse croire qu'un
geste manque, et fait aller regarder un tableau qui n'attend rien.

**Et ça ne s'annonce pas non plus.** Une mise à jour réussie se voit en ouvrant
l'application — c'est précisément ce qu'elle produit. Une notification de plus par
tâche finie, sur huit dépôts, n'apprend rien et entraîne à balayer l'écran sans lire.
Seul l'échec sonne : lui ne se voit nulle part, puisque l'app répond parfaitement en
servant l'ancien paquet. Le bouton « Mettre à jour » de la carte reste pour rejouer
une tentative ratée.

La carte affiche la version, sa date, et le nombre de commits écrits depuis — en
orange quand il y en a. Zéro commit depuis, c'est que ce qui tourne est bien ce qui
est écrit.

## La commande unique des tests : `./tests.py`

La règle TU/TI/TF est posée globalement. Ici, elle se lance d'une seule façon :

```
./tests.py              # tout, y compris les suites lentes
./tests.py --rapide     # sans ce qui appelle Azure ou le réseau
./tests.py -k micro     # une suite ou un motif
./tests.py --liste      # ce qui existe, et ce que chaque suite protège
```

**Toute suite nouvelle s'inscrit dans la liste `SUITES` de `tests.py`.** Quatre suites ont
déjà vécu hors de cette liste : elles passaient, et ne protégeaient rien.

Le dernier champ du tuple dit si la suite est **lente** (réseau, API payante) — elle sort
alors du passage rapide, jamais du passage complet.

## Les réglages généraux : `reglages.json`, et l'environnement garde le dernier mot

Chaque réglage avait sa variable d'environnement, posée au lancement par un script
shell du dépôt *tableau*. Changer le modèle par défaut demandait d'éditer ce script,
puis de relancer chaque conversation.

`voix/reglages.py` lit `~/.config/claude-talk/reglages.json` au tout début de
`config.py`, juste après les secrets et avant la première lecture d'environnement.
Le tableau de bord l'écrit depuis son onglet Dev.

- **`os.environ.setdefault`**, même règle que les secrets : une variable posée à la
  main gagne. Une variable **vide** ne gagne pas — c'est un oubli, et `float("")`
  faisait tomber l'import sans nommer ni la variable ni le script fautif.
- Le fichier stocke **l'identifiant du modèle** (`claude-opus-5-6`), pas la clé courte,
  parce que c'est ce que `VOIX_WORKER_MODEL` attend. Embarquer la table des modèles
  dans `reglages.py` l'aurait mise en double de `config.MODELES` ;
  `config.cle_du_modele()` fait la traduction là où on en a besoin — et la commande
  `modele` accepte donc les deux formes.
- **`POST /commande`** sur le serveur de l'agent rejoue le chemin de la WebSocket,
  garde-fou de `_executer` compris. C'est par là que le tableau change le modèle ou
  l'effort d'une conversation déjà ouverte, sans qu'elle ait rien à relancer.

## Le micro du téléphone après un aller-retour : une famille de pannes, pas une

« Je dicte, je quitte l'application, je reviens, et le micro ne répond plus. » Signalé
encore le 19 octobre 2026, après les trois portes déjà posées (sortie propre sur
`visibilitychange`, garde-temps sur `stop()`, nettoyage au retour). La raison : ce n'était
pas **une** cause. Chacune de celles-ci suffisait seule à rendre le bouton inerte, et aucune
ne disait rien à l'écran.

- **Une ouverture encore en vol au départ.** `getUserMedia` résolvait après qu'on avait
  quitté la page : soit un enregistrement démarrait dans une page que personne n'avait
  sollicitée, soit le flux restait ouvert sans preneur — et iOS rend muets tous les micros
  suivants tant qu'un flux traîne. Chaque ouverture porte maintenant un **numéro de
  génération** ; partir l'incrémente, et ce qui se résout après coup rend son flux.
- **Une piste rendue `muted` à l'ouverture.** iOS coupe le micro une demi-seconde au retour,
  le temps de remettre sa session audio d'aplomb. C'était refusé sur-le-champ par
  « micro occupé par une autre application », à quelqu'un qui n'en avait ouvert aucune. On
  attend `DELAI_DEMUTE` (1,5 s) avant de juger.
- **`getUserMedia` qui ne répond ni oui ni non.** Connu sur iOS après un changement
  d'application. Le bouton restait inerte, sans un mot, et chaque appui relançait une
  demande qui ne reviendrait pas. Borné à `DELAI_OUVERTURE_MICRO` (6 s).
- **`MediaRecorder.start()` qui jette.** Il était appelé **hors de tout `try`** : le flux
  restait ouvert, donc le micro pris, et l'appui suivant refaisait exactement la même chose.
- **Un contexte audio « interrupted ».** WebKit laisse le contexte de mesure arrêté après un
  passage en arrière-plan ; tous ses échantillons valent alors 128, le silence parfait. La
  page en concluait « rien n'a été capté » et **jetait un enregistrement parfaitement bon**.
  Ne pas savoir mesurer n'est pas un silence : la mesure ne compte plus, et on tente
  `resume()`.
- **Le contexte des sons, lui aussi.** `reveillerSons()` ne reprenait que l'état
  « suspended », jamais « interrupted » : le petit son qui confirme l'enregistrement ne
  partait plus — et c'est lui qu'on écoute au lieu de regarder l'écran. Le contexte est
  désormais **rendu au départ** et recréé neuf dans le geste suivant.
- **Une liaison qui revient.** Au retour, la socket se rebranche en un dixième de seconde, et
  l'appui arrive souvent avant. On attend `DELAI_ATTENTE_LIAISON` (3 s) en le disant, au lieu
  de refuser. Pendant qu'on parle, une coupure est tolérée `DELAI_TOLERANCE_LIAISON` (2 s) :
  l'audio part en HTTP de toute façon, et couper quelqu'un à sa troisième seconde pour une
  liaison déjà revenue est le pire service à lui rendre.
- **Un envoi qui ne revient jamais.** Le bouton restait sur « transcription en cours » pour
  toujours, et l'appui suivant **annulait** au lieu d'enregistrer. Borné à deux minutes ;
  au-delà c'est un échec de transport, donc la parole est gardée.

**Le dernier filet, et il compte.** Deux ouvertures ratées d'affilée — hors refus
d'autorisation, qui n'est pas une panne de la page — veulent dire que l'état de capture est
cassé et qu'aucun appel JavaScript ne le réparera. La page **se recharge alors toute seule**,
en l'annonçant. Jamais s'il y a quelque chose à perdre : un brouillon dans la barre, un vocal
qui attend, un envoi en vol. Dans ce cas elle dit de le faire à la main, et ce que ça
coûterait.

**Pourquoi on ne rouvre pas le micro au retour sur la page.** Ce serait la réponse évidente,
et elle est mauvaise : iOS redemande l'autorisation à chaque ouverture hors d'un geste, et
tenir un flux ouvert au repos est précisément ce qui produit les pistes muettes ci-dessus.
Le micro s'ouvre sur l'appui, et l'appui seul.

**La page raconte son micro.** Chaque étape part à l'agent par `{cmd: "trace"}` et atterrit
dans son journal, donc dans le filtre « log » de la page. Quand « le micro ne marche plus »
arrive sur un téléphone, personne n'est devant la console : sans ce récit, on ne sait ni si
le micro a été demandé, ni ce qu'il a rendu, ni où ça s'est arrêté. Ce n'est **pas** une
commande — l'agent ne la voit jamais passer. Une session lancée avant cette version ignore
le mot sans broncher.

Trois niveaux de tests, et le troisième a trouvé un défaut que les deux premiers ne
pouvaient pas voir : `test_front_cas.js` (les décisions de la page, micro et réseau doublés),
`voix/test_micro_retour.py` (le contrat trace/journal contre un vrai serveur), et
`voix/test_micro_navigateur.py` — le parcours entier dans Chrome, micro factice, `ffmpeg`
réel : je dicte, je quitte, je reviens, je redicte, et le PC reçoit les deux.

**Deux pièges du harnais, chacun coûte une demi-heure.** Chrome sans fenêtre attend le
trousseau du bureau avant sa **première navigation** : sur une machine sans session
graphique, il attend pour toujours, la requête n'atteint même pas le serveur, et ça ressemble
à une panne réseau. D'où `--password-store=basic --use-mock-keychain`. Et un
`visibilitychange` fabriqué sans `bubbles: true` ne quitte jamais le document : la page
écoute sur la fenêtre, donc elle ne le voit pas, et le test croit à tort qu'elle ne réagit
pas.

## L'historique de la page n'attend pas « claude » — et ce n'est pas le même historique

Deux choses portent le même nom, et les confondre coûte une journée. Le contexte de
**Claude** est rendu par la reprise de session : il est complet dès que le worker
démarre. L'historique de la **page** est un `deque` en mémoire du processus
(`MEMOIRE = 3000`) : un processus neuf part de rien, et la page affiche une
conversation vide même quand Claude se souvient de tout.

Mesure du 8 novembre 2026, à l'ouverture d'une conversation :

- ~7 s : la page de l'agent répond. C'est à cet instant que le tableau rend la main
  (`TALK_ATTENDRE=page`) et que le téléphone y arrive.
- ~13 s : le worker est debout.

Le rejeu de l'historique partait après le second. Six secondes devant une page
vide, puis des lignes vieilles de trois jours arrivant **en direct**, avec
l'animation du direct, après un `_bonjour` qui avait déjà annoncé « 0 ligne ».
C'était la moitié du « ça rouvre une nouvelle conversation comme si elle n'était
pas ouverte » — l'autre moitié étant le lanceur du tableau, qui tuait pour de bon
un agent lent à répondre.

Rien dans ce rejeu n'a besoin du worker : la session se lit dans l'index local,
l'historique dans un fichier. Il part donc juste après `tableau.demarrer()`.

- **`journal.session_a_reprendre` est le seul juge** de « quelle conversation ».
  `Worker._a_reprendre` lit le même index par la même fonction. Deux chemins qui
  décident séparément finissent par décider différemment, et ce jour-là la page
  montrerait l'historique d'une conversation pendant qu'on parle à une autre.
- **Le rejeu d'après le worker reste, en filet.** La devinette a parié sur l'index
  local ; « claude » peut avoir repris autre chose, ou rien si la reprise a échoué.
  Un garde-fou évite la double copie, et **vide le flux** si le pari était perdu —
  garder les deux conversations à l'écran est le pire des trois états.
- **Changer de conversation oublie ce qui a été rejoué.** Sans cette ligne, revenir
  sur une conversation qu'on vient de quitter laisse la page VIDE : le garde-fou la
  croit déjà affichée, et il a raison — mais le flux vient d'être vidé, donc plus
  personne ne la voit. Trouvé en relisant le correctif, pas en le subissant.

`voix/test_historique_tot.py` tient les trois, et vérifie dans la source que le
rejeu part bien **avant** `worker.start()` : c'est tout l'objet du correctif, et
c'est la première chose qu'un refactor remettrait au mauvais endroit.

### Un transcript n'a pas de taille bornée : on en lit la FIN, jamais le tout

Le 8 novembre 2026, rouvrir la conversation d'insnap prenait **deux minutes** et
laissait la page vide tout ce temps. Le transcript de la session pesait **334 Mo**,
et `get_session_messages` le chargeait **entier** — mesuré : **164 secondes** et
1,9 Go de RSS sur une machine qui en a 4,7 — pour en tirer les lignes affichées.

Or `rejouer_session` renvoie déjà `evenements[-limite:]` : **tout ce qui précède
était lu, parsé, puis jeté.** On se place donc à `taille - REJEU_OCTETS` (8 Mo) et
on lit la fin. Même résultat à l'écran, **164 s → 1,1 s**.

Quatre choses que le raccourci a coûtées, et qu'il ne faut pas redéfaire :

- **La première ligne du budget est jetée** : elle est coupée en deux par la
  position de départ. L'oublier ne lève rien — l'erreur est avalée ligne par
  ligne — ça mange juste le plus ancien message, en silence.
- **On filtre avant de parser** (`b'"message"' not in ligne`), la même leçon que
  `poids_contexte` : c'est elle qui fait la différence entre une seconde et une
  minute.
- **`isSidechain` est écarté.** Le travail intérieur d'un sous-agent n'est pas la
  conversation ; le rejouer ferait apparaître, sous le nom de l'utilisateur, des
  consignes qu'il n'a jamais écrites. Le SDK le faisait pour nous.
- **Seules les lignes `user` et `assistant` sont la conversation.** Le CLI range aussi dans
  le transcript une copie de ses envois à l'API (`api-request-blob`, sans identifiant ni
  date) : 148 transcripts sur 150 le 23 décembre 2026. Rejouées, elles affichaient chaque
  réponse recopiée une seconde fois, sous la question suivante.

Le repli par le SDK reste, pour le seul cas où le fichier n'est pas là où on
l'attend. `test_rejeu_gros` piège `get_session_messages` : s'il est appelé alors
que le fichier existe, le test tombe.

Et la conséquence qu'on ne voyait pas : pendant ces deux minutes, la page de
l'agent ne répondait pas, donc le lanceur du tableau le déclarait mort et **tuait
son groupe de processus**. Le poids du transcript ne ralentissait pas l'ouverture,
il l'empêchait.

## Une réponse a un identifiant, et c'est lui qui la suit partout

« Je ne peux écouter que la dernière réponse » (23 décembre 2026). Mesuré sur 25
conversations réelles : onze réponses sur 181 sans bouton, fondues dans une autre ou
collées à des étapes, et 74 étapes qui avaient l'allure d'une réponse sans son bouton. La
page rangeait le débrief « dans la dernière chose écrite », or un message en file part
**avant** le débrief du tour qu'il suit : l'ordre d'arrivée ment dès qu'on enchaîne.

- **`rid` est l'identifiant que l'API donne au message** (`msg_…`). C'est le seul qui soit le
  même en direct (`message_start`) et dans le transcript ; le `p{n}` d'un débrief repart de 1 à
  chaque processus. Le débrief porte `reponse=<rid>` : il dit à qui il appartient. Un délégué
  qui écrit en fond ne prête pas le sien.
- **« Jamais écoutée » n'est pas « pas de trace ».** `ecoutees.py` date la naissance de son
  fichier (`conversations/ecoutees.jsonl`) ; ce qui a été répondu avant reste neutre. Sans
  cette date, la mise en service allumait en vert des mois de réponses déjà entendues.
- **Écoutée veut dire entendue** : trois secondes de son, ou la fin. Pas l'appui — un doigt qui
  glisse rayerait une réponse qu'on n'a jamais entendue.
- **Un fichier d'ajout, jamais réécrit** : plusieurs agents partagent le dossier, et deux
  réécritures concurrentes s'effacent l'une l'autre.
- **La page redit tant qu'on n'a pas confirmé** (`ecoutees-a-dire` dans `localStorage`) : une
  écoute se finit souvent téléphone verrouillé, donc liaison coupée.

## Ce que Claude fait se range par tâche, en phrases entières

« Il y a marqué outils, des trucs illisibles, et trois petits points, donc je vois même pas la
tâche en entier » (27 décembre 2026). Mesuré sur trente conversations : 232 actions sur 242
s'appellent « Bash », et 78 % des lignes étaient coupées à 390 px, dont 23 % dès l'agent.

- **Une tâche, c'est la phrase que Claude écrit avant de se remettre au travail** (« étape »),
  puis ses actions jusqu'à la suivante, dans UN bloc : combien, de quelles sortes, quels
  fichiers, quels langages. Fini, le bloc se replie sur son bilan. `_CONSIGNES` demande cette
  phrase au modèle : 57 % des groupes d'actions seulement en avaient une.
- **`recit.decrire` est le seul à nommer une action**, pour le direct (`worker`), l'historique
  (`journal`) et le panneau des agents. Deux façons de la dire feraient croire à deux actions.
- **Dans le doute, « commande » et aucun fichier.** La sorte se devine sur le shell : un texte
  qui parle de `git push` n'est pas une livraison, écrire dans `/tmp` n'est pas modifier le
  projet. Un compte faux ment avec l'air d'une mesure.
- **Le travail d'un agent vit sous l'action qui l'a lancé.** Posé dans le flux, il coupait la
  tâche en deux et le compte ne voulait plus rien dire. En fond, c'est sa sortie de la liste des
  agents qui le dit fini, pas son résultat : celui-là n'est qu'un accusé de réception.
- **Remonter le fil, c'est lire : tout s'efface.** L'en-tête tient en une ligne
  (`header.relit`), et la tâche en cours n'est qu'une pastille ; un appui la déplie. La place
  rendue reste en marge sous l'en-tête (`poserEntete`), sinon le texte saute sous le doigt.

## Rien ne se téléporte : ce qui se déplace glisse

« Le bouton suivre fait tout se décaler de manière brute » (28 décembre 2026) : 36 px en une
image, y compris pour la pastille de gauche qu'il ne touchait pas.

- **On change la mise en page d'un coup, puis on rattrape l'écart à l'écran.** Le code qui
  mesure lit donc toujours la vérité. `glisserHauteur(el, changer)` pour ce qui se déplie,
  `glisserPile` pour les notes au-dessus de la barre (automatique), `allerEnBas()` pour le fil :
  **jamais de `scrollTo` vers le bas ailleurs**. Une seule courbe, `--doux` et `COURBE`.
- **Le meilleur décalage est celui qui n'a pas lieu** : une note ne monte que si le bouton la
  recouvrirait (`doitMonter`).
- **Le doigt l'emporte** : un geste arrête la poursuite du bas, net.
- **L'historique rejoué, l'onglet caché et « réduire les animations » sont immédiats.**
- `test_mouvement_navigateur.py` mesure le trajet image par image ; `test_rendu.js`, en temps
  virtuel, coupe les animations et ne mesure que l'arrivée.

## `/etat.json` date le TOUR, et c'est autre chose que l'âge de la session

Le 20 novembre 2026, le tableau de bord affichait « travaille · 26 h » sur un tour
commencé douze minutes plus tôt, et « prête · 20 min » sur une conversation dont le
dernier tour datait de la veille. Rien n'était faux chez nous : il n'avait que `depuis`
et `inactif` sous la main, et aucun des deux ne date un tour.

- **`depuis` est l'âge de l'AGENT** (`time.monotonic() - self._t0`), `inactif` le temps
  écoulé depuis le dernier événement hors `BRUIT` — que `micro`, `session`, `travail`,
  `etat`, `fond` ou `agents` remettent à zéro. Les deux servent la veille qui ferme les
  sessions oisives ; ni l'un ni l'autre ne dit quand un tour a commencé ou fini.
- **`fin` et `debut` le disent, en temps d'horloge**, et sont exclusifs : pendant un
  tour, `debut` est daté et `fin` vaut zéro ; le tour fini, l'inverse. Une date d'horloge
  se lit à n'importe quelle cadence, contrairement à un passage de booléen qu'un
  superviseur qui ne passe qu'aux quinze secondes manque.
- **`question.quand` double `question.depuis`** pour la même raison : `depuis` est un
  `HH:MM:SS` fait pour être lu, et une question posée avant minuit s'y lirait dans le
  futur. Une durée se calcule sur un nombre.

- **`activite` dit sur QUOI le tour travaille**, en clair : la cible du dernier outil
  appelé, c'est-à-dire la phrase que `_cible()` fabrique déjà (la `description` du CLI
  en premier). Elle est **bornée au tour courant** — on ne remonte pas l'historique
  au-delà de `travail.t` — et **vide dès que le tour est fini**. Sans cette borne, un
  superviseur afficherait pour toujours la dernière chose faite avant de s'endormir,
  ce qui est exactement le défaut du titre de session qu'elle remplace côté tableau.

Ce qui regarde une session de l'extérieur n'a que ce fichier. Un champ qu'on n'y publie
pas devient un champ que quelqu'un d'autre reconstruit mal.

**`file` est un contrat avec le tableau de bord.** Il met ses lots à la suite
(`/commande {"cmd":"texte","suite":true}`) et les y retrouve par le début de chaque message
(`textes`) ; `pleine` lui dit de ne pas envoyer, parce que `/commande` répond « reçu » même
quand le message est rendu à la barre. Renommer un champ lui ferait croire ses lots partis.

**`durable` y dit que la file survit à une fermeture**, et `claude-talk-redeployer` s'y fie :
vrai, la mise à jour passe **devant** la file ; faux ou absent, elle attend qu'elle soit vide.

## Ce qui est à la suite survit à une mise à jour

Le 23 décembre 2026, « mettre à jour » a coupé un tour et effacé la consigne mise à la
suite : la file ne vivait qu'en mémoire, et rien ne l'a dit.

- **La file est écrite à chaque changement**, dans `conversations/attente/<session>.json`
  (`journal.garder_file`), et repart seule à la réouverture de **cette** session. Un message
  n'en sort qu'une fois son tour **reçu** par `claude`, pas quand on l'envoie.
- **Après six heures de fermeture, elle ne part plus seule** (`FILE_FRAICHE_S`) : le message
  s'affiche « gardé », avec un bouton. Une consigne d'avant-hier exécutée au réveil surprend.
- **Pendant une pause de quota, la tâche coupée passe d'abord.** `occupe` y est faux : c'est
  `worker.en_pause` qui retient la file, et `_programmer` qui le pose. La pause s'écrit avec la
  file ; une conversation rouverte reprend la tâche coupée avant ce qui la suit. Un message
  envoyé « maintenant » relance la tâche coupée avec ce mot en plus, il ne la remplace pas.
- **Repartir seul au retour du quota se coupe** (`relance.py`, 30 décembre 2026 : « que ça ne
  soit pas utilisé à outrance malgré moi »). Deux interrupteurs, un seul « non » suffit : le
  bouton de la conversation (par projet, survit à la fermeture) et `reprise_auto` dans les
  réglages du tableau, relu **au moment d'agir** et jamais figé dans l'environnement
  (`reglages.VIVANTS`). Coupé, ni la tâche ni la file ne partent, et le bilan se dit tout de
  suite. L'heure passée coupée est **perdue** : rallumer après ne relance rien, c'est mon
  prochain message qui le fait. Une liaison qui lâche n'est pas un quota : elle repart.
- **« Mettre à jour » attend la fin du tour** et retient la file entre-temps : sans cela le
  message suivant ouvrirait un tour neuf, et la mise à jour n'arriverait jamais.
- **Le fichier de port n'appartient qu'à l'agent dont c'est le port** : ce qu'une conversation
  lance hérite de `VOIX_UI_PORTFILE`, et ses tests y écrivaient le leur.

## La page raconte la mise à jour, parce que l'agent meurt au milieu

« Semble ne pas marcher, être longue, zéro info » (28 décembre 2026). Trois causes : la
minuterie systemd a une précision d'une minute (29 s d'attente pour un délai de 3 s, sur dix
secondes de vrai travail) ; rien ne disait ce qu'on attendait ; et surtout la page restée
ouverte n'entendait plus rien du nouvel agent.

- **Les numéros d'événements repartent de 1 à chaque agent.** La page les prenait pour du
  déjà-vu et se taisait jusqu'au rechargement. `_etat` et `_histoire` portent donc `serie`,
  l'identité du processus : elle change, la page repart d'un flux vide (`suivreSerie`), sans
  toucher au brouillon.
- **`maj` publie `voulue`, `attend` (`tour`, `fond`, `quota`, vide), `quoi`, `echec`,
  `depuis`.** Un agent d'avant ne publie pas `attend` : la page le devine et ne propose pas
  « Annuler », qu'il ne connaît pas.
- **L'agent neuf se reconnaît à `deploiement.depuis`**, pas au retour de la liaison : un
  simple hoquet réseau n'est pas une mise à jour faite.
- **À la fin, la page se relit elle-même** si elle est l'ancienne — jamais avec un brouillon,
  un vocal ou une photo en attente.

## Changer de modèle ou d'effort peut être REFUSÉ, et un refus se dit

Les deux bascules parlent à l'autre bout, et l'autre bout peut dire non :
`set_model` a rendu `429 Usage credits are required for this model · model not changed`
(compte sans crédits, 19 décembre 2026), et la reconstruction de liaison de
`changer_effort` a rendu `No conversation found with session ID` **en plein tour** —
l'exception remontait jusqu'au nœud de réponse et tuait la demande avec elle.

- **Rien ne remonte brut.** Les deux passent par `try/except` : l'ancien état reste en
  place, la raison part au journal de la page (`_refuser_le_couple` pour le modèle), et le
  chemin vocal la dit — `agent.py` lit `refus_credits` quand aucun libellé ne revient.
- **Un refus de crédits se nomme comme tel** (`_SIGNE_CREDITS`), les autres pannes portent
  ce que l'autre bout a répondu. « Modèle inconnu » et « compte à sec » ne se confondent
  pas : on répète le même ordre indéfiniment en croyant avoir mal prononcé.
- Le tableau montre l'autre moitié du fait : `extra_usage` sur la carte de consommation.
