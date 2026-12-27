# claude-talk

Agent conversationnel vocal pour développer, en français. Tu parles, Claude Code travaille
aussi longtemps qu'il faut, puis il te **raconte** ce qu'il a fait — pas en lisant son
markdown à voix haute, mais en te briefant comme un collègue.

> **Où regarder.** Tout le système vit dans **`voix/`** ; `outils/voix.fish` fournit les
> raccourcis de shell. C'est tout — il n'y a rien d'autre à lire.

## Architecture

```
     micro du PC
             │
   ┌─────────▼──────────────────────────────────────────────┐
   │  LiveKit Agents — console locale, aucun serveur        │
   │   • AEC WebRTC : soustrait la voix de l'agent du micro  │
   │   • Silero VAD + TurnDetector v1-mini (local, FR)      │
   │   • interruption adaptative, reprise sur faux positif  │
   │   • Azure STT fr-FR + phrase_list (vocabulaire dev)    │
   └─────────┬──────────────────────────────────────────────┘
             │  llm_node : route la phrase entendue
             │
   ┌─────────▼──────────┐        ┌──────────────────────────┐
   │  routage local     │        │  worker.py               │
   │  « stop »          │───────▶│  UNE session Claude Code │
   │  « t'en es où ? »  │  0 ms  │  (Agent SDK, persistante)│
   └────────────────────┘        │  journal des outils      │
                                 │  interrupt(), permissions│
                                 └──────────┬───────────────┘
                                            │ événements réels
                                 ┌──────────▼───────────────┐
                                 │  porte_parole.py         │
                                 │  Haiku chaud, sans outil │
                                 │  débrief oral en flux    │
                                 │  + vérif anti-invention  │
                                 └──────────┬───────────────┘
                                            ▼
                              Azure TTS → haut-parleurs
```

**Un seul contexte fait autorité** : la session Claude Code. Le porte-parole ne devine pas,
il lit le journal des outils réellement appelés. C'était la faille de la version
précédente : le résumé parlé ne voyait que le dernier paragraphe de texte.

## Prérequis

| | | |
|---|---|---|
| **Python** | 3.13 recommandé | testé sur 3.13 ; 3.11+ devrait convenir, les versions sont figées dans `requirements.txt` |
| **Claude Code** | la CLI, authentifiée | `claude` dans le `PATH`, ou l'extension VS Code (l'agent trouve la plus récente des deux). C'est ce binaire qui fait le travail. |
| **Un compte Claude** | siège Team, Max ou Pro | l'agent ne gère aucune clé API Anthropic : il réutilise l'authentification de la CLI (`~/.claude/.credentials.json`). Lance `claude` une fois et connecte-toi. |
| **Azure Speech** | une ressource, région au choix | reconnaissance **et** synthèse. Le palier gratuit F0 donne 5 h de transcription et 500 k caractères par mois. |
| **Linux + PipeWire/PulseAudio** | | développé sur Fedora/i3. Le mode console de LiveKit fournit l'annulation d'écho, donc micro et haut-parleurs du portable suffisent. |
| **fish** | facultatif | seulement pour les raccourcis `vv`. Tout marche sans, en lançant Python directement. |
| **Deepgram** | facultatif | second moteur de reconnaissance, en repli d'Azure. Sans clé, la chaîne est Azure → local. |

**Ce qui n'est pas nécessaire :** aucun compte LiveKit (le mode console est local), aucune clé
API Anthropic, aucun GPU.

## Installation

```sh
git clone <ce-dépôt> claude-talk && cd claude-talk
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt          # versions figées, voir l'avertissement
.venv/bin/python voix/agent.py download-files      # modèles locaux (VAD, détecteur de tour)
```

> **Les versions sont figées volontairement.** LiveKit annonce `console mode is deprecated
> and will be removed in a future release`, avec `lk agent console` (le CLI Go de LiveKit)
> comme remplaçant. Aujourd'hui `console` marche, en local, sans compte. Ne mets pas
> `livekit-agents` à jour à l'aveugle : le jour où tu le fais, c'est ce mode-là qu'il faut
> revérifier en premier.

Les secrets vivent **hors du dépôt**, dans `~/.config/claude-talk/secrets.env` :

```sh
mkdir -p ~/.config/claude-talk
cat > ~/.config/claude-talk/secrets.env <<'EOF'
AZURE_SPEECH_KEY=...
AZURE_SPEECH_REGION=francecentral
AZURE_SPEECH_VOICE=fr-FR-Marc:MAI-Voice-2-Flash
# facultatif — second moteur de reconnaissance, en repli d'Azure
DEEPGRAM_API_KEY=
EOF
chmod 600 ~/.config/claude-talk/secrets.env
```

Pour la clé Azure : portail Azure → *Create a resource* → **Speech** → une fois créée,
*Keys and Endpoint*. Le palier **F0** est gratuit et suffit pour essayer ; il plafonne à 5 h
de transcription et 500 k caractères de synthèse par mois. Voir
*[Quand Azure lâche](#quand-azure-lâche)* pour ce qui se passe ensuite, et la variable
`VOIX_TARIF_STT` pour le suivi des coûts.

Pour Deepgram, facultatif : [console.deepgram.com](https://console.deepgram.com) → *API Keys*.

### Les raccourcis fish

Le dépôt les fournit ; ils ne sont pas installés d'office parce qu'ils touchent à ta
configuration de shell.

```fish
ln -s (pwd)/outils/voix.fish ~/.config/fish/conf.d/voix.fish
exec fish
voix          # l'aide : toutes les commandes et ce qu'elles font
```

`VOIX_RACINE` est déduit de l'emplacement du fichier, symlink compris — rien à régler. Sans
fish, chaque raccourci a son équivalent direct : voir *Lancer* juste en dessous.

### Vérifier que tout est en place

```sh
.venv/bin/python voix/agent.py console --list-devices   # les périphériques sont vus
cd voix && ../.venv/bin/python test_noyau.py            # la boucle tourne, sans micro
node test_front.js                                      # le tableau de bord
```

Au premier lancement, le **panneau de configuration** en haut du tableau dit ce qui est
réellement en vigueur — dont `binaire claude`, qui vaut `INTROUVABLE` si la CLI n'est pas
trouvée. C'est le premier endroit à regarder si quelque chose ne démarre pas.

### Ajoute ton vocabulaire

`config.PHRASE_LIST` contient une base générique. **Complète-la avec ton jargon** : sigles
maison, noms de services, bibliothèques. C'est ce qui décide entre ton sigle et « kubedka ». Le
nom du projet et la branche git courante sont ajoutés automatiquement ; le reste est à toi.

## Lancer

```sh
# lister les périphériques
.venv/bin/python voix/agent.py console --list-devices

# en conversation, dans le projet courant
VOIX_WORKDIR="$PWD" .venv/bin/python voix/agent.py console

# en tapant au clavier, pour mettre au point sans micro
VOIX_WORKDIR="$PWD" .venv/bin/python voix/agent.py console --text
```

### Micro et haut-parleurs du PC, sans casque

Ça fonctionne : le mode console applique l'annulation d'écho WebRTC (`echo_cancellation`,
`noise_suppression`, `high_pass_filter`, `auto_gain_control`) et lui donne la lecture en
flux inverse, avec un délai recalculé à chaque tampon d'entrée. C'est ce que l'ancien
système mesurait à la main avant de simplement couper le micro pendant 28 secondes.

Deux réglages pratiques quand on n'a pas de casque :

- **Garde un volume modéré.** L'AEC soustrait la voix de l'agent, il ne fait pas de miracle
  à plein volume avec le micro à 30 cm de l'enceinte.
- **Les 3 premières secondes** de chaque prise de parole ne sont pas interruptibles : c'est
  le temps de chauffe de l'AEC, volontaire, pour que l'agent ne se coupe pas lui-même.

Si de l'écho passe malgré tout (l'agent se coupe seul, ou tu vois ta propre synthèse
transcrite comme si tu avais parlé), il reste deux leviers, dans cet ordre : monter
`min_interruption_words` à 3 dans `agent.py`, puis charger l'AEC de PipeWire en amont
(`pactl load-module module-echo-cancel`) pour empiler une seconde passe.

## Réglages

| Variable | Défaut | Rôle |
|---|---|---|
| `VOIX_WORKDIR` | `$PWD` | le projet sur lequel Claude Code travaille |
| `VOIX_WORKER_MODEL` | `claude-opus-5` | le modèle qui fait le travail — Opus reste le défaut ; `fable`, `sonnet` et `haiku` se choisissent en cours de session, à la voix ou dans le menu du tableau |
| `VOIX_WORKER_EFFORT` | `xhigh` | `low` \| `medium` \| `high` \| `xhigh` \| `max` \| `ultracode` — réglable en cours de session depuis le tableau |
| `VOIX_MAX_TOURS` | vide | plafond d'allers-retours par tour. **Vide = aucune limite**, ce que fait le CLI par défaut |
| `VOIX_MAX_DEPENSE` | vide | plafond de dépense par tour, en dollars. Vide = aucune limite |
| `VOIX_SPEAKER_MODEL` | `claude-haiku-4-5` | le porte-parole |
| `VOIX_LANGUAGE` | `fr-FR` | STT et TTS |
| `VOIX_STT` | `auto` | `auto`, ou une liste ordonnée : `speechmatics,gladia,local` |
| `DEEPGRAM_API_KEY` | vide | active le repli Deepgram ; sans elle la chaîne est Azure → local |
| `VOIX_DEEPGRAM_MODELE` | `nova-3` | seul `nova-3` accepte le biais de vocabulaire (`keyterm`) |
| `VOIX_DEEPGRAM_KEYTERM` | `1` | `0` coupe le biais si Deepgram le refusait en français |
| `VOIX_RETENIR_OCCUPE` | `1` | retenir ce qui est dit pendant que Claude travaille ; `0` rétablit l'envoi immédiat |
| `VOIX_ECOUTE_MIN` | `5.0` | silence (s) avant envoi du tour — réglable depuis le tableau ; le défaut LiveKit est 0,3 s |
| `VOIX_TOUR_MANUEL` | `1` | l'agent décide de l'envoi, donc le décompte affiché est celui qui décide ; `0` rend la main à LiveKit |
| `SONIOX_API_KEY` | — | Soniox : crédits gratuits à l'inscription, temps réel |
| `GOOGLE_APPLICATION_CREDENTIALS` | — | Google Cloud : le **chemin** d'un fichier JSON de compte de service, pas une clé |
| `VOIX_CONSO` | `~/.config/claude-talk/consommation.json` | où est tenu le compteur de temps par moteur |
| `VOIX_JOURNAL` | `<projet>/conversations` | où sont écrits les transcripts et l'index |
| `VOIX_ECOUTE_MAX` | *(déduit)* | plafond « phrase inachevée » — vide, il suit le plancher (× 2,5) |
| `VOIX_STT_LOCAL_MODELE` | `small` | `small` (~4 s pour 2 s d'audio, correct) \| `base` (~1,7 s, moins fiable) |
| `VOIX_TTS` | `azure` | `azure` \| `local` (Piper, pas encore branché) |

Le vocabulaire biaisé pour la reconnaissance est dans `config.PHRASE_LIST` ; le nom du
projet et la branche git y sont ajoutés automatiquement. **Ajoute-y ton jargon** : sans ça
Azure transformait un sigle maison de trois lettres en « kubedka », et « un fichier point MD »
en « un point MD ».

## Tableau de bord

Au lancement, une page s'ouvre sur `http://127.0.0.1:7788` (loopback uniquement — ce flux
transporte le contenu de ton code).

### Les fenêtres de quota

Deux pastilles dans l'en-tête : `session 47 % · 1 h 08` et `semaine 78 % · 11 h 49`.

Le libellé disait avant `5h`, ce qui laissait croire qu'il restait cinq heures. C'est la
**largeur** du seau glissant, pas le temps restant : mesuré, la fenêtre affichée « 5h » se
réinitialisait dans 1 h 08. Le nom dit maintenant sa fonction, et le temps restant est affiché
à côté ; l'infobulle rappelle la taille réelle et l'heure exacte de réinitialisation.

**Le décompte avance sans une seule requête de plus.** Le serveur envoie l'échéance
*absolue* (`resets_at`), et la page décompte localement, une fois par 30 s — une échéance
connue n'a pas besoin d'être redemandée pour être affichée en temps réel. Le pourcentage, lui,
n'est relu qu'aux moments utiles : à la fin de chaque tour et toutes les cinq minutes.

**Elles s'affichent dès le début.** Si la première lecture échoue — 429, jeton en cours de
rafraîchissement, réseau — la boucle réessaie toutes les 15 s jusqu'à la première réussite,
au lieu d'attendre son cycle de cinq minutes. C'est ce délai qui donnait l'impression qu'elles
ne s'affichaient « pas tout le temps ». Et tant qu'aucune lecture n'est arrivée, une pastille
en pointillés dit `quota…` : une en-tête vide laisse croire à une panne.

**L'état n'est pas un événement.** `config`, `modeles`, `efforts`, `delais` et `moteurs_stt`
sont gardés hors du flux et renvoyés à chaque connexion, avant l'historique. Sans cette
séparation, ils étaient les *premiers* publiés donc les *premiers* évincés d'une file bornée :
sur une conversation longue, une page ouverte ensuite se retrouvait sans panneau de
configuration et avec des **sélecteurs vides**. Les conversations courtes n'étaient pas
touchées, ce qui rendait le défaut incompréhensible.

Elle commence par un **panneau de configuration** : projet, modèle et effort, porte-parole,
mode de permission, compte Claude qui paie, moteur de reconnaissance et nombre de termes
biaisés, voix de synthèse, détecteur de fin de tour, seuils d'interruption, état de
l'annulation d'écho, binaire `claude` utilisé. Les valeurs affichées sont **celles en
vigueur**, lues depuis `config.py`, pas une copie qui dérive.

Puis, en temps réel :

| Piste | Contenu |
|---|---|
| **toi** | ce que la reconnaissance a compris (final), et l'interim en grisé |
| **claude** | tout ce que la voix dit, y compris les accusés de réception |
| **réflexion** | la pensée du modèle, en flux |
| **écrit** | sa réponse écrite, en flux |
| **actions** | ce qu'il fait, rangé par tâche : combien, de quelles sortes, sur quels fichiers — chaque action se touche pour sa commande et son résultat |
| **résultat** | la sortie de chaque action, ouverte d'office sous elle |
| **permission** | la demande et ta décision |
| **tour** | actions, durée, **jetons** consommés |
| **quota** | une ligne quand une fenêtre franchit 50, 75 ou 90 % |
| **micro** | chaque coupure et réouverture du micro |
| **arrêt** | quand tu arrêtes le travail depuis la page |
| **log** | les lignes de LiveKit et du reste |

En en-tête, à droite : le nombre d'actions, les jetons cumulés, et surtout
**le pourcentage des fenêtres de rate limit** — `5h 1 %` et `semaine 4 %`, avec l'heure de
réinitialisation au survol, et la pastille qui passe à l'ambre à 70 % puis au rouge à 90 %.
Pas de montant en dollars : sur un siège entreprise il ne veut rien dire, ce qui contraint
le travail c'est la fenêtre.

Ces pourcentages viennent de `/api/oauth/usage`, l'endpoint que le CLI utilise pour son
`/usage`. Il est **interne et non documenté** : il peut changer ou disparaître, donc en cas
d'échec l'affichage disparaît sans casser la session. À noter, sur un siège Team,
`seven_day_opus` est `null` — il n'y a pas de fenêtre Opus séparée, la fenêtre hebdomadaire
couvre tous les modèles. Elle s'affichera si le compte se met à la remonter.

### Un tour qui s'arrête dit pourquoi

Le message de résultat du SDK porte la raison de la fin d'un tour, et elle était jetée : on ne
lisait que le coût, la durée et les jetons. Conséquence exacte — un tour coupé à la limite de
tours, arrêté par une erreur d'API, ou dont la réponse a été tronquée à la limite de jetons
rendait **la même ligne** qu'un tour terminé normalement. C'est ce qui donnait l'impression
d'un travail « arrêté sans raison ».

Le bilan d'un tour publie maintenant `fin`, `tours`, `stop` et les erreurs du CLI. Quand la
fin n'est pas propre, la raison est **dite à voix haute** — en dur, après le débrief, sans
passer par le porte-parole qui l'aurait reformulée ou écartée — et **affichée en ambre** sous
la ligne du tour, le détail technique en infobulle. Le porte-parole, lui, est prévenu qu'il ne
doit pas présenter le travail comme achevé.

Les cinq fins possibles : `success`, `error_max_turns`, `error_max_budget_usd`,
`error_max_structured_output_retries`, `error_during_execution`. Les deux plafonds sont
**vides par défaut**, délibérément : sans eux le CLI ne borne rien, donc en fixer un ici
n'ajouterait qu'une coupure là où il n'y en avait pas. Ils existent pour le cas inverse — un
plafond choisi, annoncé quand il tombe, vaut mieux qu'un arrêt opaque.

Côté modèle, le prompt système demande de **rendre la parole** quand un travail est long
plutôt que de continuer en silence : la conversation est orale, quelqu'un écoute, et un
silence de dix minutes ne se distingue pas d'une panne. Un tour qui rend la parole se relance
d'un mot ; un tour qui tourne sans fin finit coupé, et c'est la coupure qui perd le contexte.

### La liaison : une veille du téléphone n'est pas une panne

Trois défauts vivaient ensemble ici, et se voyaient surtout sur mobile.

**Revenir sur l'onglet.** Le système gèle la page et tue la socket. Au retour, la page
découvrait la coupure, la comptait comme un échec, et affichait « déconnecté » — alors que le
réseau n'avait jamais bronché. Une coupure subie en arrière-plan ne compte plus, et le retour
rebranche **tout de suite** au lieu d'attendre le réveil d'une minuterie elle-même gelée.

**La socket zombie.** Un réseau mobile qui bascule laisse une socket *ouverte* dont plus rien
ne sort : aucune fermeture, donc aucune reconnexion, donc une page morte qui a l'air vivante.
Le serveur envoie donc un **pouls toutes les 25 s** — sous les 30 s à partir desquelles un
proxy coupe une liaison qu'il croit morte, et du trafic applicatif *visible*, pas seulement un
ping de protocole. Passé 70 s sans rien, la page rebranche même si le navigateur n'a rien dit.

**La connexion qui n'aboutit jamais.** C'était le plus coûteux, et le plus invisible : la page
restait sur « reconnexion… » indéfiniment, et rien ne la réveillait tant qu'on ne quittait pas
l'application pour y revenir. Une socket peut rester en `CONNECTING` sans fin — le handshake
est parti, les paquets tombent dans le vide (bascule wifi/4G, passerelle qui avale la
connexion) — et le navigateur n'émet **ni `open` ni `close`**. Or tout le rebranchement de
cette page était accroché à `onclose` : sans fermeture, rien ne reprogrammait rien. Seul le
retour sur l'application sauvait la mise, parce qu'il déclenche `visibilitychange`, qui force
une socket neuve — c'est très exactement le symptôme vécu. Une tentative a maintenant un
**garde-temps de 8 s** : passé ce délai elle est jetée, comptée comme un échec, et une autre
part. Le constructeur `WebSocket` qui *jette* (contexte mixte, trop de sockets) est rattrapé de
la même façon — l'exception traversait `brancher()` et tuait toute reprise future.

**Rien ne surveillait la liaison tant qu'on restait sur la page.** `perimee()` existait, mais
la seule sonde partait de `visibilitychange` : une socket zombie restait donc invisible
exactement dans le cas où l'on fixe l'écran en attendant une réponse. Une veille tourne
désormais toutes les 15 s tant que la page est visible, et remplace la socket dès qu'elle est
muette, bloquée en connexion, ou fermée sans reprise programmée.

**« Reconnexion… » ne dit pas si quelqu'un écoute encore.** La question qu'on se pose vraiment
devant un compte à rebours qui dure est : *l'agent est-il mort, ou est-ce mon réseau ?* — et
les deux demandent des gestes opposés. Après trois échecs, la page interroge `/etat.json` en
HTTP, qui répond même quand la WebSocket ne s'établit pas. Trois états au lieu de deux :
« reconnexion… », « déconnecté » (la machine répond, c'est le flux qui ne passe pas), et
**« agent arrêté »** — là, la barre nomme le geste qui répare, relancer `vv`, au lieu de
promettre un retour qui ne viendra pas. Les commandes passées dans cet état le disent
pareillement, plutôt que d'annoncer un départ « dès que la connexion revient ».

**Un appui sur l'état réessaie.** C'est le geste qu'on fait devant un compte à rebours en se
demandant s'il sert à quelque chose ; attendre vingt secondes de plus était la pire réponse
possible. L'appui affiche le détail *et* relance une tentative immédiatement.

**« déconnecté » tout court.** Ni pourquoi, ni depuis quand, ni si quelque chose est tenté.
L'état porte maintenant la tentative en cours et son compte à rebours ; l'infobulle porte le
code de fermeture traduit et ce que le serveur disait de lui-même en dernier (agent prêt ou
non, tour en cours, âge, nombre d'événements, pages branchées). Les tentatives s'espacent de
0,8 s à 20 s — réessayer toutes les 1,2 s hors couverture ne reconnecte rien et vide la
batterie. Et à la fin d'une reprise, le serveur dit **sur quoi on retombe** : combien de
lignes viennent d'être rejouées, et si un tour est en cours.

**Ce qui tourne à l'écran correspond à ce qui tourne vraiment.** Trois indicateurs
pouvaient rester allumés sur une page où plus rien ne se passait, et le troisième se
déclenchait à **chaque** reconnexion — donc souvent, sur un téléphone.

Le rejeu de l'historique renvoie les lignes telles qu'elles ont été publiées : une vieille
ligne « voix » rallumait la pastille *parole*, et rien derrière ne l'éteignait — l'état de
l'agent est envoyé **avant** l'historique, donc il était déjà passé quand la ligne le
rallumait. Le bandeau de cogitation, qui ne regarde que le nombre d'actions en cours, se
mettait alors à dérouler ses mots sur une session au repos. Le mot de fin de reprise porte
maintenant l'état de l'agent : s'il ne travaille ni ne parle, rien ne peut être en cours, et
tout ce que le rejeu a rallumé est éteint. S'il travaille vraiment, on n'y touche pas.
L'indicateur *parole* n'avait par ailleurs **aucun** garde-fou, contrairement à la
transcription et à la réflexion : il en a un.

Pendant une coupure, enfin, la page cesse d'affirmer. Le compteur « travaille 14 min » se
mesurait depuis l'horloge locale : il montait aussi sur un agent mort. Il se fige et le dit,
le bandeau se referme — il ne sert qu'à montrer que la machine est vivante, ce qu'on ne sait
justement plus — et le bouton « couper la lecture » disparaît au lieu de clignoter sur une
page où plus personne ne parle.

Le contraire existait aussi, et depuis plus longtemps : la pastille **« travaille 3 min »**
n'est jamais apparue, sur aucun tour. Le code la révélait avec `style.display = ""`, ce qui ne
montre rien — ça rend la main à la feuille de style, qui porte `display:none`. Le défaut se lit
exactement comme son contraire, d'où sa longévité. Elle s'affiche maintenant, dans le rang des
mesures : à sa vraie taille, la zone « ce qui se passe » passait sur un troisième rang, et
l'en-tête volait trente-cinq pixels au flux pendant chaque tour.

**Une socket ouverte ne prouve rien.** C'est le défaut le plus coûteux du lot : un système
mobile tue la connexion sans prévenir le JavaScript, `readyState` reste à `OPEN`, `send()` ne
lève rien — et le message part dans le vide. On croyait la page branchée, il fallait quitter
la conversation et y revenir pour que quoi que ce soit reparte. Regarder l'état de la socket
ne pouvait pas trouver ça : il ment. Au retour sur la page, on **pose donc la question** —
une sonde `ping`, une réponse attendue en 2,5 s — et sans réponse on rebranche. Et comme le
mot de fin de reprise arrive **après** le rejeu, un message encore en vol à cet instant n'a
pas seulement perdu son accusé : il n'est jamais arrivé. Il est renvoyé, une seule fois, et
on le dit.

**Parler depuis le téléphone : il enregistre, le PC transcrit.** Le bouton micro de la barre
du bas, sur un appareil qui n'est pas le PC, enregistre — appuie, parle, appuie — puis envoie
le fichier à `/audio`. Le PC le décode avec ffmpeg (Opus dans WebM pour Chrome, AAC dans MP4
pour Safari, tout ressort en 16 kHz mono) et le passe **dans la même chaîne que son propre
micro** : Azure, Deepgram, le vocabulaire biaisé du projet. Le texte entre ensuite dans la
conversation **comme une phrase entendue**, pas comme du texte tapé : décompte avant envoi,
« retenir », retenue d'office pendant que Claude travaille — tout le système de retenue
s'applique. La réponse HTTP ne porte le texte que pour information ; c'est le flux
d'événements qui remplit la barre, par le chemin de la dictée, sinon deux sources écriraient
le même texte deux fois.

C'est la seconde version de cette fonction. La première s'appuyait sur la reconnaissance
vocale du navigateur : sur Android ça marche, sur iPhone ça s'allume, ne demande aucune
autorisation, n'entend rien et ne dit rien — tout ce qui a été tenté a échoué en silence.
Un fichier audio ne peut pas mentir. Deux pièges à connaître : Azure **ne sait pas**
transcrire un fichier (il lève `NotImplementedError`), et le passer par le repli automatique
le marquerait en panne pour le micro du PC aussi — les moteurs sont donc essayés à la main,
sans toucher l'état de la chaîne. Et l'AAC d'iOS écrit son index en **fin** de fichier :
ffmpeg lit un fichier sur disque, jamais un tube. Enfin, sans HTTPS Safari refuse le micro,
en silence ; la page le dit avant d'essayer. Sur un tailnet, `tailscale serve` fournit le
certificat.

Deux conditions matérielles, dites clairement quand elles manquent. Il faut **une clé
Deepgram ou Gladia** : ce sont les seuls moteurs de la chaîne qui lisent un fichier (Azure,
Speechmatics et Soniox ne font que du direct, et le local n'est pas installé partout) — sans
eux, le vocal répond « aucun moteur ne sait transcrire un fichier » plutôt que « rien
compris », qui ferait chercher un problème de micro là où il manque une clé. Et la
transcription tourne **dans le contexte du job LiveKit**, capturé au démarrage : les moteurs
y prennent leur session HTTP, et une requête arrivant par la route web n'en hérite pas
forcément. Vérifié contre Deepgram dans le pire cas — serveur démarré depuis un contexte
vide — le piège est réel hors contexte et disparaît dedans.

**Le micro qui enregistre du silence, et comment on l'apprend maintenant.** C'était le défaut
le plus coûteux du relais vocal : on appuie, on parle trente secondes, et le PC répond « rien
compris ». La cause est une particularité d'iOS — **une seule session audio par page**. Tant
qu'un élément `<audio>` tient cette session en lecture, le micro ouvert par-dessus rend un
flux parfaitement valide et parfaitement **muet**. Rien n'est signalé : l'enregistrement se
déroule, le fichier a la bonne taille. Autrement dit, écouter une réponse puis dicter —
l'enchaînement le plus naturel de l'application — suffisait à perdre la phrase suivante.

Trois corrections, et elles se complètent :

- **La lecture rend la session audio AVANT qu'on demande le micro.** L'intention était déjà
  écrite, mais la coupure venait *après* `getUserMedia`, donc après le moment où elle servait.
  On vide aussi la source de l'élément : une simple pause garde la session en catégorie
  lecture. Puis une image de répit, parce qu'iOS la rend de façon asynchrone.
- **On écoute ce qu'on enregistre, pendant qu'on l'enregistre.** Un micro mort rend exactement
  le point milieu, échantillon après échantillon : une mesure d'amplitude toutes les 100 ms
  suffit à le voir. Passé trois secondes sans rien, la page le dit **et vibre** — on est en
  train de parler, donc on ne regarde pas l'écran. Un enregistrement muet d'un bout à l'autre
  ne part même pas : le PC répondrait « rien compris » sans dire quoi faire. Mais rien n'est
  jeté sur une présomption : sans au moins une demi-seconde d'observation, on envoie quand
  même. Et un micro rendu **déjà muet** par le système — une autre application le tient — est
  refusé tout de suite, avant de laisser parler pour rien.
- **Un refus du serveur n'est plus traité comme une coupure réseau.** « Rien compris »,
  « trop court », « illisible » sont des verdicts : le renvoyer donnerait exactement le même.
  La page gardait pourtant l'enregistrement en promettant qu'« il repartira à la
  reconnexion » — un mensonge, et pire, le bouton micro passait en mode *renvoyer* : l'appui
  suivant relançait le vieux vocal au lieu d'en commencer un neuf. On croyait enregistrer, et
  rien ne partait. Les codes 400, 413, 415 et 422 sont donc définitifs : rien n'est gardé, le
  micro reste libre, et la barre nomme le geste suivant. Une vraie coupure de transport, elle,
  garde tout — quelqu'un vient de parler.

**Une action dit ce qu'elle fait, pas par quel mot elle commence.** Le flux affichait
« Bash cd », « Grep def », « Bash cd » : on voyait que ça travaillait, jamais sur quoi — et le
bilan parlé du tour disait la même chose à voix haute. Deux causes, et la seconde explique la
première. Le CLI **fournit** une description en clair pour les commandes shell et les
délégations ; elle était essayée en dernier, donc jamais atteinte, la commande répondant
toujours avant elle. Et le résumé d'une commande gardait son premier mot, or une commande
commence presque toujours par un changement de dossier.

L'ordre va maintenant du plus parlant au plus brut : la phrase écrite par Claude, puis ce que
l'outil vise, puis un repli. `cd /un/dossier && npm test` se lit « npm test » — le prélude
emporte son argument, sans quoi on résumerait par le nom du dossier, ce qui est pire encore :
on croit lire une action, on lit un chemin. Un tube est gardé entier, parce que
`grep -rn X voix/ | head -20` dit son intention complète. Une recherche annonce où elle
cherche, et un fichier relu partiellement annonce ses lignes.

**Et la phrase se lit en entier.** Elle a tenu sur une seule ligne, tronquée par une ellipse,
jusqu'au 27 décembre 2026 : 78 % des actions étaient alors coupées à la largeur d'un téléphone,
et 23 % arrivaient déjà coupées de l'agent. Elle passe maintenant à la ligne. La place se
regagne ailleurs : les actions sont rangées sous la phrase qui annonce la tâche, trois au plus
restent visibles, et la tâche finie se replie sur son bilan — « 9 actions · 3 modifications,
2 vérifications · Fichiers modifiés : tableau.py, worker.py (Python) ».

**Le vocal depuis le téléphone, enquête et verdict.** Le téléphone n'atteint pas
claude-talk en direct : il passe par le **socle** — le tableau de bord de la maison, un
serveur Fastify sur le tailnet — qui proxifie `/talk/<projet>/` vers le port de l'agent, avec
une authentification par cookie d'un mois. Ce chemin a été rejoué de bout en bout, en
production, avec un fichier au format exact d'un iPhone (AAC dans un MP4 fragmenté, généré
par la voix Azure puis transcodé) : proxy, cookie, décodage, Deepgram — la phrase revient mot
pour mot. Un envoi de 1,4 Mo traverse, la synthèse revient en MP3 intact. **Le serveur est
hors de cause.** Ce que l'enquête a établi, et ce qu'elle a corrigé :

- Sans cookie, le socle redirige vers sa page de connexion ; `fetch` **suit** la redirection
  et rend un 200 avec du HTML. La page prenait ça pour un succès : un vocal qui partait dans
  le vide sans un mot. Elle vérifie maintenant le type de la réponse et dit « la session du
  socle a expiré ».
- Le journal de l'agent ne disait pas si un vocal était **arrivé** — la première question à
  poser quand ça ne marche pas. Chaque arrivée est maintenant journalisée : type, taille,
  durée.
- Le bouton disparaissait sans explication quand l'appareil ne pouvait pas enregistrer. Il
  reste visible, en pointillés, et l'appui dit pourquoi : page servie en http (Safari retire
  alors `mediaDevices` tout entier), navigateur sans `MediaRecorder`.
- Un succès se dit — « transcrit par deepgram, 3,9 s de parole » — parce qu'un vocal qui
  réussit en silence ressemble à un vocal perdu. L'enregistrement annonce son format, coupe
  une lecture Azure en cours (iOS ne partage pas sa session audio), et se découpe par
  tranches d'une seconde, iOS ayant eu des versions qui rendaient un fichier vide en un bloc.

L'enquête a aussi levé un défaut sans rapport : la **dictée retenue** était rejouée comme un
événement de l'historique, donc chaque vieille dictée — même envoyée depuis des heures —
revenait remplir la barre à la reconnexion. C'est un *état* : seule la dernière compte, et
elle est vide une fois consommée.

**« Suivre » se décide sur la distance au bas, pas sur le geste.** Le bouton qui ramène en
bas de la conversation ne se recalculait qu'à l'événement `scroll`. C'était le prendre par le
mauvais bout : ce qui le rend nécessaire n'est pas qu'on ait fait défiler, c'est qu'on soit
**loin du bas** — et on peut s'en éloigner sans bouger le petit doigt, simplement parce que la
page grandit sous soi. C'est exactement ce qui se passe en ouvrant une longue conversation :
l'historique arrive par paquets de deux cents lignes, le document gagne des milliers de
pixels, aucun `scroll` n'est émis, et le bouton reste caché alors qu'on est à des écrans du
bas. Même chose au retour sur l'onglet, ou après une rotation de téléphone.

La distance est donc mesurée chaque fois qu'elle peut avoir changé : défilement,
redimensionnement, retour sur l'onglet, chargement, et surtout un `ResizeObserver` sur le
flux — le seul qui voie la page grandir. Les rafales sont groupées par image, sinon le rejeu
déclencherait deux cents mesures de mise en page pour un seul résultat. Vérifié dans un vrai
navigateur : cent vingt messages rejoués, remonté en haut, le bouton est là.

**Le texte qui s'accumule vit dans son propre élément.** C'était `corps.textContent +=
texte`, et cette ligne faisait deux dégâts à chaque morceau reçu. Elle réécrit tout le
contenu en texte pur, donc elle **détruit** les éléments déjà posés — le bouton « écouter » en
premier. Et elle relit le `textContent` courant, qui contient le libellé de ces boutons : le
mot « écouter » se recollait dans le message. Une réponse arrivée en un seul morceau y
survivait ; une réponse arrivée en plusieurs — c'est-à-dire tous les débriefs — perdait son
bouton dès le deuxième. D'où des messages verts sans aucun moyen de les écouter, sans règle
apparente.

Le texte a maintenant son enveloppe, les boutons vivent à côté d'elle, et allonger l'un
n'efface plus l'autre. Le talon de `test_front.js` ne parse pas le contenu initial d'une
balise : il ne *pouvait* pas voir ce défaut, et c'est cette lacune qui l'a laissé passer. La
garantie est donc posée dans `test_rendu.js`, qui tourne dans un vrai navigateur — bouton
présent et texte entier, en un morceau comme en trois.

**Écouter n'importe quelle réponse, sans exception.** Le bouton n'apparaissait que sur
certaines : il était posé sur les lignes rejouées, et on comptait sur « relire » — qui arrive
avec `parole_fin` — pour les lignes en direct. Or `parole_fin` ne suit que les **débriefs**,
ceux qui portent un identifiant : les phrases courtes que l'agent dit lui-même (« d'accord,
j'y vais ») n'en ont pas, donc n'avaient aucun bouton. D'où « il apparaît sur le premier
message et pas sur le second », selon lequel des deux était une interjection. Toute ligne
produite par Claude porte maintenant « écouter ». En contrepartie, « couper » et « relire »
— qui pilotent les haut-parleurs du PC — ne s'affichent plus **que sur la machine** : sur un
téléphone, c'étaient trois boutons de treize pixels côte à côte dont deux commandaient une
autre pièce.

**La barre du bas, sur téléphone : ce qui sert, et rien d'autre.** Mesure à 390 px : 384 px
de contrôles pour 366 disponibles, et 432 dès qu'une lecture jouait — deux rangées de boutons
sous le champ, sur un écran où la conversation se joue déjà les vingt pour cent qui restent.
Deux retraits, et seulement ceux-là : « couper la lecture », qui pilote les haut-parleurs du
PC alors que le haut-parleur de la barre coupe déjà ce qui joue ici ; et le **délai**, qui
règle au bout de combien de silence la dictée du PC part toute seule — en dictant depuis le
téléphone, c'est le doigt qui décide, ce réglage ne s'applique à rien. Il reste sur grand
écran, où il a tout son sens. Résultat mesuré : **315 px**, dans tous les cas, lecture en
cours comprise.

**L'effort s'ajuste à chaque demande.** Il était figé à `xhigh` pour toute une session. Or
une session alterne « corrige la faute de frappe » et « diagnostique ce bug qui ne se
reproduit qu'au troisième essai » : le premier n'a aucun besoin de quinze mille jetons de
réflexion, et ce sont les mêmes jetons qui manqueront au second en fin de semaine. Le défaut
passe donc à `medium`, et chaque demande est classée avant d'être transmise.

Le classement est **local**, dans `complexite.py`. Pas un petit modèle qui classerait : ce
tri s'intercale entre la parole et la réponse, donc chaque milliseconde s'y voit ; il serait
absurde de dépenser des jetons pour décider d'en dépenser moins ; et un classificateur
distant est une chose de plus qui peut tomber, sur le chemin qui doit le moins tomber. Le
prix est assumé — des heuristiques se trompent — donc elles se trompent dans le sens le moins
coûteux : **le doute rend « moyen »**. Un classement trop bas se rattrape en redemandant, un
classement trop haut se paie.

Les signaux retenus décrivent une **propriété** de la tâche, jamais son domaine : son
étendue (plusieurs endroits, refonte), le fait qu'il faille chercher avant de savoir
(« pourquoi », « ne marche plus »), une profondeur demandée explicitement, et surtout le
**nombre de demandes distinctes** — quatre choses dans un message sont difficiles à tenir
ensemble quel qu'en soit le sujet, et ça se compte sans vocabulaire. `ultracode` n'est jamais
choisi automatiquement : il lance des agents en parallèle et coûte dix fois un tour normal,
il se demande. Un niveau réglé à la main suspend l'ajustement — une décision qui ne tient pas
jusqu'au message suivant n'en est pas une. `VOIX_EFFORT_AUTO=0` le coupe pour de bon.

**Ce qui rend la chose possible, et qui était noté faux dans le code.** Changer d'effort
reconstruit le client, le SDK n'exposant pas de `set_effort` — et un commentaire affirmait
que cela « invalide le cache de prompt, le tour suivant relit la conversation au tarif
plein ». Mesuré : c'est l'inverse. Sur une conversation de 26 000 jetons, le tour qui suit
une reconstruction en relit 26 366 **en cache** et n'en crée que 451, contre 162 sans
reconstruction. Ce qui se paie est la latence, et elle seule : une demi-seconde, avant que
Claude ne commence. Si la reconstruction avait coûté le contexte, il aurait fallu s'abstenir.

**Le voir sans l'avoir dans les jambes.** Une bascule produit une ligne dans le flux —
« moyen → élevé · il faut chercher avant de savoir » — et seulement quand elle change quelque
chose ; le reste du temps cette ligne n'existe pas. La raison compte autant que le niveau :
« élevé » seul passe pour un caprice. Pendant le travail, le bandeau au-dessus de la barre
porte le niveau en tête — « élevé · 12 s · 26,0 k jetons » — parce que c'est lui qui explique
un tour plus long que le précédent.

**Annuler un vocal pendant son envoi.** On vient de parler, on s'entend dire une bêtise, on
se ravise — il faut pouvoir revenir en arrière tout de suite, sans attendre la fin de la
transcription puis effacer le texte à la main. Pendant l'envoi, le bouton micro pulse en
ambre : **appuyer dessus annule**. Pas de bouton supplémentaire dans une barre déjà pleine,
et appuyer sur ce qui bouge pour l'arrêter est le geste qu'on fait sans y penser.

L'annulation abandonne la requête, vide la barre **des deux côtés** — ici et chez l'agent, qui
garde sa propre dictée retenue — et surtout **refuse le résultat même s'il arrive**. Le
serveur a pu finir de transcrire avant de voir la coupure, et son texte remonte alors par le
flux d'événements, pas par la réponse HTTP : abandonner la requête ne suffit donc pas à
l'arrêter. Une transcription venue du téléphone dans les dix secondes suivant une annulation
est écartée ; au-delà, c'est forcément autre chose, on a reparlé depuis.

**Le titre ne porte que le projet.** Il a porté le sujet un temps — « claude-talk · bouton
suivre » — et l'usage a tranché : ce qu'on cherche en levant les yeux, c'est *dans quelle
conversation on se trouve*, pas de quoi elle parle. Ça, on le lit dans le flux juste en
dessous. Le sujet prenait la place d'une information qu'on ne demandait pas, sur un écran de
téléphone. Il reste dans l'infobulle et dans la liste des conversations, où il sert à choisir
entre plusieurs.

**Une pulsation qui délave n'est pas une pulsation.** `pulse` fait varier l'opacité de 35 à
100 %. Sur un état dont toute l'information tient dans sa **couleur**, ça la rend
méconnaissable : l'ambre virait au gris bleuté, et l'on revenait exactement au défaut qu'on
voulait corriger. Les états de liaison pulsent donc un **halo** — l'œil est attiré, la teinte
intacte. *Réserve :* vérifié pour la reprise, qui est bien ambre ; l'état « déconnecté » reste
bleu au banc de rendu sans que la cause soit identifiée, alors que sa règle est en tout point
semblable à celle qui fonctionne.

**Le titre s'affiche en entier, quoi qu'il arrive.** C'est lui qu'on doit pouvoir lire :
tronqué, « claude-talk · enr… » ne dit plus rien. Il ne rétrécit donc plus, et c'est l'état de
la liaison qui cède la place — jusqu'à n'être plus que son point coloré, qui reste
identifiable. Le plafond du titre lui interdit seulement de manger ces vingt-deux pixels.
Mesuré à largeur de téléphone sur trois longueurs de sujet : titre entier dans les trois cas,
même ligne, en-tête à 170 px.

Les libellés de liaison sont raccourcis en conséquence — « reconnexion · 3 s » plutôt que
« reconnexion dans 3 s… », « déconnecté · 12 s » plutôt que le numéro d'essai — parce que
chaque caractère de la pastille est pris au titre. Le détail complet (cause, numéro d'essai,
ce qui va se passer) vit dans la barre de saisie juste en dessous, vide à ce moment-là, et
dans l'infobulle.

Chaque situation de liaison porte aussi sa **classe** distincte : `e-reprise` pour une reprise
en cours, `e-perdu` pour une liaison tombée ou un appareil sans réseau, au lieu du `e-listening`
unique qu'elles partageaient toutes. *Réserve honnête :* les couleurs associées ne se
confirment pas dans le banc de rendu — la même règle fonctionne en isolation, le sélecteur
correspond bien à l'élément, le CSS est valide et sans bloc conditionnel englobant, mais la
pastille reste de la couleur d'origine. La cause n'est pas identifiée ; seules les classes
sont donc garanties, par les tests.

**Le titre dit où l'on est, en une ligne.** Sur téléphone, il répond à deux questions d'un
coup — *où* suis-je et *sur quoi* — et il s'écrit `claude-talk · bouton suivre`. Le projet
seul ne distingue pas deux conversations ouvertes au même endroit ; le sujet seul ne dit pas
de quel projet il s'agit quand on en tient trois.

Le sujet est donc tenu court à la source : le modèle qui le génère reçoit une consigne de
**deux mots, trois au maximum**, et c'est une contrainte de place, pas de style — un titre de
six mots était tronqué au milieu (« refonte du parcours d'ins… »), ce qui ne dit rien. Mieux
vaut deux mots entiers. Le nettoyage distingue deux familles de bavardage : un **préambule**
se retire, parce que « Voici : quota Azure » contient un titre parfait ; un **accusé de
réception** ne laisse rien, parce que « Compris. Je vais titrer les conversations » n'en
contient aucun — et pas de titre du tout vaut mieux qu'un faux, la liste retombant sur le nom
du projet. La coupe se fait sur les mots, jamais au milieu de l'un d'eux.

**L'état de la liaison partage la ligne du titre.** Il avait la sienne, et une ligne
d'en-tête sur un téléphone se paie en conversation visible — trente pixels. Le titre est le
seul des deux qui puisse rétrécir, il a une ellipse pour ça : c'est donc lui qui cède la
place, jamais l'état, qu'on doit pouvoir lire en entier. Le détail qui fait marcher la chose :
`flex: 1 1 0` et non `auto`. Avec une base automatique, le titre *demande* la largeur de son
texte, et un en-tête qui se replie préfère passer à la ligne plutôt que de raboter — l'état
se retrouvait dessous dès que le sujet s'allongeait. Une base nulle ne demande rien.

**Ne jamais laisser parler dans le vide.** Le cas vécu : micro ouvert, on parle trente
secondes, et on apprend à l'arrêt que la liaison était tombée depuis longtemps. La parole est
perdue, le temps et l'énergie avec. L'enregistrement ne surveillait rien — il découvrait
l'échec au moment d'envoyer, c'est-à-dire trop tard. Trois protections, dans cet ordre :

- **Avant** : si la liaison est déjà coupée, le micro ne s'ouvre même pas, et on le dit
  plutôt que de laisser parler pour rien.
- **Pendant** : la liaison est surveillée deux fois par seconde. Si elle tombe,
  l'enregistrement s'arrête de lui-même en moins d'une seconde, avec une vibration — on est
  en train de parler, donc on ne regarde pas l'écran.
- **Après** : ce qui a été dit n'est **jamais** jeté. L'enregistrement est gardé, le bouton
  le porte en ambre pour qu'on ne l'oublie pas, et il repart tout seul dès que la liaison
  revient — avant les messages écrits, puisqu'il a été dit avant eux.

Le message d'interruption et celui de l'échec d'envoi sont **fusionnés** : l'envoi qui suit
une interruption échoue forcément, et son message écrasait le seul qui compte — « arrête de
parler ». Les deux sont dits ensemble, une fois.

**Les jetons : ce que la conversation pèse, pas la somme des relectures.** Le compteur
affichait 294 k sur une conversation qui en pesait 98. L'entrée de chaque aller-retour était
**additionnée**, alors qu'elle est le *contexte relu* — la même conversation, servie
largement par le cache, que le modèle relit à chaque échange sans la consommer trois fois. On
montrait un cumul de relectures en le présentant comme une consommation.

Deux mesures distinctes désormais, parce qu'elles ne se comportent pas pareil : le
**contexte**, qui est remplacé à chaque échange — c'est le poids courant — et la **sortie**,
seule vraiment cumulative, puisque chaque échange produit du texte nouveau. Affichées à part,
jamais mélangées : « 12 s · 38,0 k jetons · +601 · 2 échanges ». Vérifié sur un tour réel où
le contexte passe de 24 k à 38 k à mesure que Claude lit des fichiers — là où l'ancien calcul
aurait annoncé 62 k.

**« Est-ce que mon message est parti ? »** Entre l'envoi et la première pensée affichée, il
peut s'écouler plusieurs secondes de silence complet — et rien n'y distinguait « ça monte »
de « c'est perdu ». Le bandeau au-dessus de la barre répond maintenant, et il le fait avec
des chiffres mesurés : « envoyé · 3 s » tant que l'API n'a pas répondu, puis « 12 s · 58,8 k
jetons · 3 échanges » dès qu'elle répond. Le basculement n'est pas cosmétique : il vient de
`message_start`, le premier événement que l'API émet sur un tour, donc la **preuve** que le
message est arrivé. Mesuré en session réelle, il tombe moins d'une seconde après l'envoi.

Les jetons sont cumulés sur le tour — `message_delta` clôt chaque réponse du modèle et porte
sa consommation réelle, un tour avec des outils en enchaîne plusieurs — et jamais estimés. Le
nombre d'allers-retours est dit aussi : c'est lui qui explique un tour long et muet, où Claude
lit, appelle un outil, relit.

Ce bandeau affichait jusqu'ici « Synaptisage », « Tergiversation », « Décorticage » : des mots
tirés au sort toutes les deux secondes et demie, sans le moindre rapport avec ce qui se
passait. Ils avaient l'**apparence** d'une information — on les lisait comme un état — et
c'est pire que rien, puisqu'on croit savoir. Le mot reste, minuscule et en retrait, parce
qu'il fait une preuve de vie animée ; il ne tient plus la place de ce qui informe, et
disparaît complètement sur écran étroit.

**Le micro qui écoute est bleu, pas rouge.** Il l'a été, et c'étaient deux fautes en une :
le rouge est la couleur de l'erreur dans cette page, et un micro qui écoute n'est pas un
incident — c'est l'état qu'on vient de demander. Il porte maintenant le bleu de tout ce qui
vient de *toi*, celui que le micro du PC juste à côté arbore déjà quand il est ouvert : deux
boutons qui font la même chose ne peuvent pas se peindre différemment. Le halo et la
pulsation disent la présence, qui est la vraie information. L'ambre reste pour la
transcription en cours, où l'on attend vraiment quelque chose.

**Depuis le téléphone : l'adresse compte.** Le micro n'existe qu'en HTTPS — en HTTP, Safari
retire `mediaDevices` tout entier, sans erreur, et rien de ce qui précède ne peut marcher.
L'adresse à ouvrir, et à mettre sur l'écran d'accueil, est celle du socle **par son nom
Tailscale** : `https://socle.<tailnet>.ts.net/talk/` ramène à la dernière session ouverte,
`https://socle.<tailnet>.ts.net/talk/<projet>/` à un projet précis. Pas l'adresse IP en http.
La connexion au socle est un cookie **par origine** : passer de l'IP au nom demande de se
reconnecter une fois. La page le dit désormais en clair quand elle est ouverte au mauvais
endroit.

**Une réponse longue se lit aussi, sur iPhone.** Safari n'autorise le son que dans la foulée
d'un appui, et tolère quelques secondes ; au-delà, `play()` est refusé sans bruit. La
première version créait un élément audio *après* avoir demandé le MP3 : une réponse courte
était synthétisée vite et passait, une vraie réponse prenait plus longtemps chez Azure,
l'autorisation expirait pendant l'attente, et la lecture échouait — « la petite réponse se
lit, la grande non ». La parade : **un seul élément audio, débloqué dans l'appui lui-même**
avec un silence d'un vingtième de seconde, puis nourri avec l'*adresse* du son quand elle
arrive (`POST /parler/preparer` rend une clé, `GET /parler/<clé>` sert le MP3). Un élément
déjà joué dans un geste accepte ensuite un nouveau `src` sans geste. Et l'élément audio
d'iOS exige les **plages d'octets** — il sonde `bytes=0-1` et attend un 206 — donc la route
les sert. Le repli vers la voix du navigateur est amorcé dans le même appui.

**Deux réponses d'affilée, deux lignes.** Chaque débrief dit « suite » dès son premier
morceau ; la page fusionnait donc deux réponses consécutives — la courte, puis la vraie — en
une seule ligne, avec un seul jeu de boutons, pour la première. La seconde n'avait ni
existence propre ni moyen d'être réécoutée seule. Un identifiant nouveau ouvre maintenant
une ligne, et « la dernière réponse » ne retient que les réponses identifiées : une
interjection sans identifiant — « d'accord, j'y vais » — a sa propre ligne et ne vient pas
se coller au dernier débrief.

**La version, toujours visible, jamais écrite à la main.** Un petit badge dans le rang des
mesures — `v21 · 2026-09-29` — dit la version que le serveur sert, dérivée de git à chaque
fois qu'elle peut avoir changé : compte de commits, date, hash, et « +modifs » si le dépôt
n'est pas propre. Un numéro qu'on doit penser à incrémenter finit toujours par mentir. Le
badge passe en ambre quand la page chargée est en retard sur le serveur, le bouton « nouvelle
version » nomme celle qui attend, et un appui sur le badge donne le détail des deux.

**La voix du téléphone est celle du PC.** La synthèse intégrée au navigateur était gratuite
et déjà là, mais ce n'était pas la même voix : sur le PC Claude parle avec une voix neurale
française, sur le téléphone il prenait celle du système, et l'écart s'entend immédiatement —
c'est la même conversation, ce devrait être la même voix. Le serveur expose donc `/parler`,
qui synthétise avec **Azure** et rend du MP3, que tout navigateur joue nativement et qui pèse
dix fois moins qu'un WAV sur un réseau mobile. L'API REST plutôt que le plugin LiveKit :
celui-ci prend sa session HTTP dans le contexte du job — il refuse net en dehors — et rend des
trames PCM qu'il faudrait emballer. La synthèse du navigateur reste en **repli** : pas de clé,
Azure injoignable, quota épuisé — une voix passable vaut mieux qu'un bouton qui ne fait rien.

Deux détails qui comptent. Le SSML est du XML, donc une réponse contenant `a < b && c` casse
le document et rend la page muette, silencieusement : le texte est échappé. Et les
enregistrements sont **mis en cache** en mémoire, bornés à quarante : relire une réponse est
un geste qu'on refait, et chaque relecture coûte du crédit Azure.

**Réécouter l'historique, pas seulement le dernier message.** Reprendre une conversation
rejoue ce que Claude a **écrit** — le débrief parlé n'est pas gardé par Claude Code, seul son
texte l'est. Ces lignes n'ont donc pas de `parole_fin` derrière elles, et rien ne les
outillait : on pouvait écouter le dernier message, pas ceux d'avant, ce qui est précisément
l'inverse du besoin quand on revient sur une conversation qu'on n'a pas fini de lire. Chaque
ligne produite par Claude porte maintenant un bouton **« écouter »**. Le texte lu est celui
qui est *arrivé*, tenu à part du DOM : le relire à l'écran obligerait à retrancher les
libellés des boutons, et un libellé qui change casserait la lecture en silence.

**« Reconnexion » tout seul se lit comme une panne.** En haut à gauche, sans autre mot, ça
ressemble à « quelque chose s'est cassé côté serveur et j'ai perdu l'état ». Neuf fois sur dix
c'est le téléphone qui a mis la page en veille, l'agent n'a rien vu, et rien n'est perdu. La
barre de saisie — vide à ce moment-là, et sous les yeux — porte maintenant la cause, le numéro
d'essai et ce qui va se passer : « reconnexion dans 3 s — coupure réseau · essai 2 — rien
n'est perdu, ce que tu écris partira dès le retour ». Sur téléphone, où l'infobulle n'existe
pas, un appui sur l'état affiche le même détail.

**Partir trop tôt ne perd plus le message.** iOS tue un onglet en arrière-plan sans prévenir :
la page qui revient est neuve, et une liste de messages en vol tenue en mémoire n'existe
plus. C'était exactement « j'ai envoyé, je suis parti, et au retour il fallait tout renvoyer
comme si de rien n'était ». Les messages en vol sont écrits sur l'appareil à chaque
changement ; la page neuve les retrouve, les montre comme « envoyé avant de quitter la
page », laisse le rejeu de l'historique accuser ceux qui sont arrivés, et renvoie le reste une
seule fois à la fin de la reprise — en le disant. Passé un quart d'heure, on ne ressuscite
rien : le message a été revu, ou il est perdu pour de bon.

**Le sélecteur de modèle** dans l'en-tête change le modèle de travail. Depuis la page le
choix est **durable** ; à la voix il est **temporaire** — « pour cette tâche » veut dire cette
tâche, et le modèle de base revient tout seul à la fin du tour (le sélecteur passe en ambre
pendant ce temps). Une bascule **invalide le cache de prompt**, donc le tour suivant relit la
conversation au tarif plein : c'est acceptable pour un choix explicite, et c'est la raison
pour laquelle ce n'est pas automatique par tâche.

L'effort (`xhigh`) reste fixe pour la session — le SDK expose `set_model` mais pas
d'équivalent pour l'effort. Le modèle plus léger est donc le levier pour une réponse rapide.

**Le bouton `⏹ arrêter`** (ou la touche **`s`**) interrompt le travail en cours. Il n'est
actif que quand il y a quelque chose à arrêter. Il existe pour une raison précise : micro
coupé, tu ne peux plus dire « stop » — la page doit donc porter l'arrêt.

À côté, une pastille **`⟳ travaille 42 s`** apparaît pendant le travail et compte. Elle
remplace la narration parlée : il n'annonce plus « toujours dessus, je viens de lancer
cat ». On ne survole pas du son, alors qu'un compteur se lit d'un coup d'œil et ne te coupe
pas la parole. Pour savoir où il en est sans regarder l'écran, « t'en es où ? » marche
toujours, à la demande.

Pour masquer la réflexion, un clic sur la pastille **réflexion** de la barre de filtres
suffit — comme pour n'importe quelle autre piste.

**Le bouton `🎤 micro`** coupe l'entrée audio, ou la touche **`m`**. Il devient rouge
(`🔇 micro coupé`) et l'agent ne t'entend plus du tout. Couper interrompt aussi ce qu'il est
en train de dire — sinon tu écouterais un débrief que tu ne peux plus interrompre. C'est le
bouton d'arrêt le plus rapide dont tu disposes, et il compte d'autant plus que rien ne
demande d'autorisation.

L'état appartient au serveur : le bouton *demande*, il n'agit pas. La page ne peut donc pas
afficher « coupé » alors que le flux tourne encore, et deux onglets restent synchronisés.

Les pistes se filtrent d'un clic ; `log`, `toi…` et `résultat` sont masquées par défaut.
L'historique est rejoué si tu ouvres la page en cours de session. Ça se coupe avec
`VOIX_UI_OUVRIR=0` (le serveur tourne quand même) ou se déplace avec `VOIX_UI_PORT`.

### Ce que le tableau montre en direct

Une action qui commence doit bouger, une action finie doit rendre un verdict. Sans ça les
lignes apparaissaient sans qu'on sache si elles tournaient encore, avaient abouti, ou
étaient mortes en silence.

- **En-tête** : les activités en cours, non filtrables — `transcription`, `réflexion`,
  `N actions`, `parole`, chacune avec un cercle qui tourne. C'est la réponse à « est-ce que
  quelque chose se passe, là, tout de suite ».
- **Par ligne** : `⟳` en cours, `✓` abouti, `✗` échoué, `–` interrompu. Le verdict des outils
  vient du SDK (`ToolUseBlock.id` ↔ `ToolResultBlock.tool_use_id` + `is_error`), pas d'une
  supposition.
- **En bas** : le bandeau de cogitation, un mot absurde qui tourne parmi quarante
  (*Emberlificotage*, *Déverminage*, *Chauffe-méninges*…). Aucun ne décrit ce qui se passe :
  le vrai avancement est dans le flux juste au-dessus, ce bandeau dit seulement que la
  machine n'est pas morte. Tirage par sac mélangé, donc les quarante passent avant qu'un
  seul revienne. Le mot s'efface à la première action : le nombre d'actions du tour le
  remplace, et la tâche en cours s'y ajoute quand on a remonté le fil.

### Deux réponses, deux métiers : celle qu'on lit, celle qu'on écoute

Chaque tour produit **deux** lignes, et c'est délibéré : `écrit` est la réponse de Claude Code,
`claude` est la version parlée qu'en tire le porte-parole. Elles n'ont pas le même travail à
faire, et c'est la confusion entre les deux qui gâchait la lecture.

La réponse écrite était contrainte à la **prose continue** — pas de markdown, pas de liste,
pas de bloc de code — pour que la synthèse vocale sonne juste. Sauf que la synthèse ne lit
jamais ce texte : un second modèle le relit et en fabrique la version orale. On payait donc le
prix d'une contrainte orale sur le seul contenu qui se lit **avec les yeux** — un bloc gris
sans relief, dans un flux, sur un téléphone. Chacun son métier : l'écrit se met en forme, le
porte-parole parle.

La page rend donc le markdown de la ligne `écrit` : gras, italique, listes à puces et
numérotées, titres, citations, code en ligne et blocs de code, liens. Une cinquantaine de
lignes plutôt qu'une bibliothèque — la page est servie en local, et tirer 40 ko pour du gras
serait payer cher une chose simple.

Trois choix qui se voient à l'usage :

- **On échappe d'abord, on balise ensuite.** Rien de ce que le modèle produit ne peut devenir
  une balise ; seules les balises posées par ce code existent. Les liens sont filtrés sur leur
  schéma — un `javascript:` redevient du texte, parce qu'un lien dans la conversation se tape
  au doigt sans réfléchir.
- **Les titres sont toujours des `h4`.** Ces lignes vivent dans un flux, pas dans un document :
  un `h1` du modèle y ferait une bannière plus grosse que l'en-tête de la page.
- **Le texte brut est conservé, et re-rendu en entier.** Une réponse arrive en centaines de
  morceaux, et une liste à moitié arrivée n'est pas du markdown valide. Le rendu est groupé par
  image — le refaire à chaque morceau se sentirait tout de suite sur un téléphone.

Un retour à la ligne simple reste une coupe, contrairement au markdown strict : sur un écran
étroit, la coupe voulue par l'auteur porte du sens.

### L'en-tête, en zones

Une seule rangée en `flex-wrap` se repliait n'importe comment : la pastille « parole » sautait
à la ligne suivante et atterrissait **à gauche des filtres**. La position d'un élément
changeait selon la largeur de la fenêtre, et on ne savait plus quoi lire où.

Trois zones qui ne se coupent pas en deux — ce que tu **pilotes** (micro, arrêt, modèle,
effort), ce qui se **passe** (décompte, activité), et les **mesures** (actions, jetons,
quotas) — sur deux rangs : contrôles en haut, filtres et mesures en bas.

Les sélecteurs affichent un libellé court : `Opus 5` plutôt que `Opus 5 — le plus capable`.
Un `select` montre le libellé complet de l'option choisie, et 250 px pour dire
« très élevé — défaut » écrasait tout l'en-tête. La nuance reste, en infobulle.

La barre de saisie respire : **18 px** sous le champ plutôt que le bord de l'écran. Collée en
bas, elle donnait l'impression d'une fenêtre coupée — et sur un portable, la zone la plus
basse est celle qu'on atteint le moins bien.

### Les filtres, par famille

Dix-huit boutons alignés ne disaient ni ce qu'ils montraient ni pourquoi on voudrait les
couper : il fallait les avoir écrits pour s'en souvenir. Ils sont regroupés en quatre familles,
chacune une liste déroulante :

| Famille | Ce qu'on y trouve |
|---|---|
| **Conversation** | ce qui a été dit, d'un côté comme de l'autre |
| **Travail** | ce que Claude fait pendant qu'il travaille |
| **Commandes** | ce que tu pilotes, à la voix ou depuis la page |
| **Système** | l'état de la machinerie — utile quand quelque chose cloche |

Quatre genres sont masqués par défaut, parce qu'ils sont bruyants sans être informatifs :
`log` (journal technique), `partiel` (la transcription en cours), `resultat` (la sortie des
actions) et `micro` (son état change souvent et ne raconte rien de la conversation).

Chaque ligne porte **une phrase qui dit à quoi elle sert** (« la sortie de chaque action —
souvent longue »), donc le choix se fait sans documentation. Le compteur de la pastille (`4/5`) et son
style disent l'état de la famille sans l'ouvrir : pleine, partielle, ou entièrement coupée.
`tout` / `rien` évitent cinq clics pour couper une famille de cinq lignes.

**Une seule source de vérité.** Le libellé du badge, l'explication et le défaut sont déclarés
au même endroit. Une deuxième liste aurait dérivé de la première — et c'était déjà arrivé : le
genre `session` arrivait dans le flux sans figurer dans les libellés, donc sa ligne était créée
avec `display:none` et **aucun filtre ne pouvait la montrer**. Un test lit maintenant les deux
côtés dans la source (ce qui est publié, ce qui est déclaré) et refuse tout écart ; recopier la
liste dans le test n'aurait jamais vu l'oubli.

### La marque, et pourquoi elle ne bouge pas

Le logo est une **gerbe radiale à douze rayons effilés**, aux longueurs alternées. Même famille
visuelle que l'éclat de Claude, sans en être une copie — et les rayons inégaux donnent la
lecture « une voix qui rayonne », qui appartient à cette application. Elle sert dans l'en-tête
et comme favicon, en SVG inline, sans fichier à charger.

**Elle est immobile.** Une identité n'a pas de raison de tourner : le mouvement veut dire
« quelque chose se passe », et le dire en permanence, c'est ne plus rien dire. Faire tourner le
logo en continu le transformait en indicateur de chargement perpétuel, ce qui vidait de son
sens le seul endroit où le mouvement compte.

L'état du travail est donc porté par un élément **distinct** : un simple arc qui tourne, dans
le bandeau du bas, et par lui seul. Marque et état sont deux choses différentes ; les
confondre rendait les deux illisibles.

Le dessin a été jugé sur rendu, pas sur intention : une première version à huit traits
d'épaisseur constante s'effondrait en croix à grande taille et disparaissait à 17 px. Les
rayons effilés, plus nombreux et moins contrastés, tiennent sur fond sombre comme clair.

**Tout ce qui s'allume a un chemin garanti pour s'éteindre** : l'événement de résolution, la
fin de tour, une interruption, la perte de connexion, ou un garde-fou temporel. Un indicateur
bloqué mentirait dans le sens le plus coûteux — « ça travaille » alors que rien ne tourne.

La colonne de gauche donne l'**heure de l'horloge**, pas des secondes depuis le lancement :
`14:23:07` se recoupe avec un commit ou un souvenir, `812.4` ne se recoupe avec rien.
L'écoulé reste en infobulle, parce qu'il sert à mesurer une latence entre deux lignes.

### Ce qu'un tour a coûté

La ligne de bilan d'un tour porte les actions, la durée, les jetons, puis — une seconde plus
tard, quand la mesure arrive — de combien les fenêtres de quota ont bougé :

```
tour   3 actions · 42 s · 12.4 k jetons · 5h +1 pt (31 %) · semaine ±0 pt (11 %)
```

Deux choses à savoir, et l'affichage les assume au lieu de les masquer :

- **L'API renvoie des points entiers** (mesuré : `30.0`, `11.0`, jamais `30.4`). Un tour court
  affichera donc souvent `±0` : ce n'est pas une panne de mesure, c'est que le tour a coûté
  moins d'un point. Le zéro est affiché en gris plutôt que caché — savoir qu'un tour n'a rien
  coûté est une information.
- **La fenêtre est partagée.** Une autre session Claude Code ou l'extension VS Code consomme
  la même. Ce qui est mesuré est donc « de combien la fenêtre a bougé pendant ce tour », pas
  « ce que ce tour a coûté ». Le libellé dit `fenêtre`, et c'est délibéré.

La lecture n'est reprise que si la précédente a plus de 20 s, et toujours à travers le
garde-fou anti-429 : mieux vaut un écart non mesuré qu'un endpoint qui nous ferme la porte et
une en-tête vide pour le reste de la session.

### Écrire au lieu de parler

Une barre de saisie en bas de page. `/` met le focus, Entrée envoie, Échap rend le clavier
aux raccourcis.

Le message n'emprunte **pas** un second chemin : la commande appelle
`session.generate_reply(user_input=…, input_modality="text")`, ce qui l'injecte comme un tour
utilisateur et déclenche `llm_node`. Il traverse donc exactement la même suite qu'une phrase
entendue — réponse à une permission en attente, ordre local, envoi au worker, débrief parlé,
journalisation. Un chemin parallèle aurait fini par dériver de l'autre.

**Le champ suit son contenu.** C'est un `textarea`, pas un `input` : sur une seule ligne, une
longue dictée sortait du champ et on ne voyait plus ce qui était en train d'être reconnu —
donc plus moyen de le corriger, ce qui vide la fonction de son sens. Il grandit jusqu'à 40 %
de la hauteur de fenêtre, puis défile à l'intérieur : un champ qui mange l'écran cacherait le
flux qu'on est venu lire. Il redescend dès que le texte part.

Trois détails qui se remarquent seulement quand ils manquent :

- la barre est en `position:fixed`, donc **le flux recule** quand elle grandit — sinon elle
  recouvrirait précisément les dernières lignes qu'on veut voir en dictant ;
- la dictée écrit sans passer par `oninput`, donc l'ajustement est appelé explicitement, sinon
  le champ ne grandirait qu'en tapant, c'est-à-dire jamais pendant qu'on parle ;
- `height:auto` avant chaque mesure, sinon `scrollHeight` reste bloqué sur la hauteur
  précédente et le champ ne redescend jamais.

Entrée envoie, **Maj+Entrée** passe à la ligne : un `textarea` insère un retour par défaut et
ne déclenche pas le `submit` du formulaire, donc sans cela la touche la plus naturelle ne
ferait plus rien.

C'est **indépendant de l'état du micro** : micro coupé plus clavier donne un mode de travail
entièrement silencieux. La page n'affiche pas le message elle-même — c'est le serveur qui
republie `toi`, sinon un envoi refusé laisserait à l'écran un message jamais reçu.

### Le message posté cinq fois

Un message encore « en vol » est renvoyé à la reconnexion. Le critère était : *si son écho
n'est pas revenu dans le rejeu, c'est qu'il n'est jamais arrivé*. Il est faux — l'écho `toi`
n'est publié qu'au moment où l'agent **consomme** le message, ce qui peut arriver plusieurs
minutes plus tard s'il travaille. Un message écrit pendant un tour long repartait donc une
fois par réveil du téléphone, et la même phrase arrivait cinq fois.

« Est-ce que le serveur l'a reçu » et « est-ce que l'agent l'a traité » sont deux questions
différentes ; on posait la seconde en croyant poser la première. Chaque message porte
maintenant un **jeton** : le serveur accuse réception dès qu'il le tient, et la page le retire
de sa file sur cet accusé plutôt que sur l'écho.

Le renvoi reste, parce qu'il protège un vrai cas — un message tapé juste avant une mise en
veille. Mais il repart **sous le même jeton**, et le serveur garde les trois cents derniers :
un doublon est ignoré, et **quand même accusé**. Cette seconde moitié compte autant que la
première — un doublon ignoré en silence laisserait la page croire que rien n'est arrivé, donc
le renvoyer encore : on aurait déplacé la boucle au lieu de la casser. Le jeton part aussi sur
le disque de l'appareil avec le message, sans quoi un onglet tué par iOS reviendrait avec un
jeton neuf et le doublon rentrerait par la porte qu'on vient de fermer.

### Joindre une photo, et ce qui arrive quand elle ne part pas

Le bouton trombone dépose la photo sur la machine et n'envoie que son **chemin** : Claude Code
sait lire une image à partir d'un chemin, et le flux d'événements reste du texte. Les fichiers
vont dans `~/.cache/claude-talk/images/`, volontairement hors de l'arborescence du projet.

Trois défauts se tenaient par la main, et le résultat était une conversation gelée sans un mot.

**Un dépôt qui ne revient jamais.** Un `fetch` sans limite n'échoue pas de lui-même quand la
liaison meurt en cours de téléversement : il attend le délai du système, qui se compte en
minutes. Pendant ce temps la vignette reste « en envoi », donc le bouton refuse de partir —
et rien ne dit pourquoi. La requête a maintenant un budget, et il **suit le poids du
fichier** : 30 s de base, 10 s de plus par mégaoctet, jamais plus de trois minutes. Un
plafond unique serait soit trop court pour les grosses photos — on abandonnerait un envoi qui
marchait — soit trop long pour les petites. Passé ce délai, l'envoi devient une **erreur**, et
une erreur se retire d'un clic.

**Une vignette en échec sans croix.** Elle ne pouvait plus être retirée : elle restait collée
au composeur. La croix est désormais sur *toutes* les vignettes — d'autant plus nécessaire que
l'envoi est maintenant refusé tant qu'une pièce a échoué, sans quoi il n'y aurait plus aucune
sortie.

**Un message qui prétend montrer ce qu'il ne montre pas.** Quand la pièce échouait, le message
partait quand même, sans elle et sans un mot. Claude recevait « regarde cette capture » sans
capture, répondait qu'il ne voyait rien — et on cherchait le défaut chez lui. L'envoi est
maintenant refusé, en nommant la sortie : retirer la vignette par sa croix, ou joindre la photo
de nouveau. Ce qui était écrit reste intact : c'est un refus, pas un échec.

**Une photo qui ne partait qu'avec un message tapé.** C'était le plus coûteux des quatre, et
le plus invisible. Les chemins étaient collés au texte **par la page**, dans le `submit` du
composeur : joindre une capture puis **parler** — le geste naturel sur un téléphone — envoyait
la phrase seule, la vignette restait là, et Claude répondait qu'il ne voyait rien. On croyait
l'envoi cassé alors que la photo n'avait jamais été citée. La page ne colle plus rien : elle
**déclare** ce qu'elle tient (`cmd: "jointes"`), et c'est l'agent qui accole les chemins au
moment où un énoncé part vraiment — clavier, micro du PC, micro du téléphone, un seul endroit.
Les pièces sont consommées à l'envoi, jamais par une dictée retenue ni par un ordre local.

**Deux fichiers pour une seule photo.** Le nom venait de l'horodatage et d'un compteur, donc
joindre deux fois la même image — après un échec, après avoir rouvert la page — déposait deux
jumeaux, et le message citait deux chemins pour une seule photo : lue deux fois, payée deux
fois, transcript doublé. Le nom porte maintenant l'**empreinte du contenu** : même contenu,
même chemin, et la page retire le doublon au lieu de l'empiler.

**Une image citée mais jamais ouverte.** Un chemin posé dans le texte n'oblige à rien, et il
arrivait que la réponse soit écrite sans que l'image ait été lue. Le message nomme désormais
l'outil et le moment — ouvrir chaque fichier avec `Read` *avant* de répondre — et l'existence
du fichier est vérifiée à l'envoi : un chemin mort est dit, au lieu de partir en silence.

### La dictée s'écrit dans la barre

Le texte reconnu s'écrit dans la barre de saisie à mesure qu'il arrive, en italique bleu tant
qu'il est provisoire. Un bouton `retenir` (touche `r`) décide de la suite :

| | |
|---|---|
| **retenir éteint** (défaut) | la dictée part chez Claude dès la fin de la fenêtre de silence |
| **retenir allumé** | la dictée reste dans la barre : tu relis, tu corriges une transcription ratée, tu envoies |

Le décompte change de libellé avec le mode — « envoi dans 2,7 s » ou « fin de dictée dans
2,7 s », et le bouton devient `terminer`. Annoncer un envoi qui n'aura pas lieu ferait douter
de tout l'affichage.

**Rien n'est jamais écrasé.** Le contenu de la barre est mémorisé au début de l'énoncé et le
texte reconnu s'ajoute à cette base : barre vide, la dictée la remplit ; correction déjà tapée,
la dictée s'ajoute à la suite. Taper reprend la main — l'événement `input` ne se déclenche que
pour une vraie frappe, donc ce que tu écris devient la nouvelle base. Et si un brouillon était
là avant que tu parles, il survit à l'envoi de la dictée.

La retenue est placée **après** les permissions et les ordres locaux, délibérément : « oui » à
une demande de permission et « coupe le micro » ne sont pas des tâches à relire, et les parquer
dans une boîte pour ensuite appuyer sur Entrée n'aurait aucun sens.

### Le décompte avant envoi

Le défaut de LiveKit committait le tour après **0,3 s** de silence : une pause pour rassembler
son idée comptait comme une fin de phrase, et la suite arrivait comme un second message
par-dessus le premier. C'est réglé à 4 s de plancher, 12 s de plafond.

**C'est l'agent qui commet le tour, pas LiveKit** — et c'est ce qui rend le décompte
honnête. `turn_detection` est en mode `manual` : le VAD continue de signaler début et fin de
parole, mais rien ne part sans que l'agent le décide. Il arme une fenêtre, publie son échéance
*absolue*, et commet à l'échéance. La page **lit** cette échéance au lieu de recompter.

La version précédente laissait LiveKit décider et faisait estimer la page à partir des mêmes
réglages : deux horloges pour une seule décision. Quand elles divergeaient on lisait « encore
4 s » alors que le message était déjà parti — donc « retenir » arrivait après la décision. Il
n'y a plus qu'une horloge, et c'est celle qui décide.

```
envoi dans 2.7 s │ retenir │ envoyer
```

Quatre issues, un seul endroit qui tranche (`Voix.ouvrir_fenetre`), dans cet ordre :

| Situation | Ce qui se passe |
|---|---|
| rien de transcrit | on n'arme rien — un décompte sur un tour vide n'annonce rien |
| réponse à une permission, ou **ordre local court** | ça part **tout de suite** |
| une raison de retenir | on ne commet pas, le tour en attente est jeté |
| le cas courant | on arme la fenêtre et on publie son échéance |

L'envoi immédiat des ordres locaux est un gain net du mode manuel : « arrête » et « coupe le
micro » attendaient cinq secondes de silence comme n'importe quelle phrase, ce qui est absurde
pour un ordre d'arrêt.

Il est limité aux énoncés de **cinq mots au plus**, et ce n'est pas cosmétique : la détection
considère « arrêter » + « ça » comme un ordre, donc *« explique-moi pourquoi il faut arrêter de
faire ça »* est détectée comme un arrêt. Ce faux positif existait déjà, mais tant qu'il passait
par la fenêtre on pouvait le rattraper avec « retenir ». Un raccourci sans limite lui aurait
retiré ce filet. Au pire un « stop » bavard patiente cinq secondes ; jamais une question ne
devient un ordre irrattrapable.

**Couper le micro vaut « j'ai fini de parler ».** En manuel la fin de tour vient du VAD ; si le
micro se coupe *pendant* la parole, ce signal peut ne jamais arriver, et le texte déjà
transcrit resterait dans la barre sans décompte et sans envoi. La coupure tranche donc
elle-même, en passant par le même décideur.

`VOIX_TOUR_MANUEL=0` rend la main à LiveKit. La page le détecte — sans échéance publiée elle
retombe sur une estimation avec plafond, et réaffiche « phrase inachevée » : là où LiveKit
décide, la page ne *peut* que deviner, et le dire est plus honnête.

### La retenue est collante

Une fois qu'un texte attend une relecture, **plus rien ne part par-dessus**. Le défaut que ça
corrige : on dicte, c'est retenu (la barre garde la phrase), on reparle, ce second tour part,
et la page vide la barre — la première phrase disparaît sans avoir jamais été envoyée ni
signalée. C'était la version exacte du « texte déjà envoyé qui réapparaît, et parfois
seulement une partie ».

La page dit **pourquoi** un texte est retenu, dans le flux et contre la barre :

| Raison | Ce qui s'affiche |
|---|---|
| `attente` | ajouté à ce qui attend déjà — relis, puis Entrée |
| `occupe` | retenu pendant que Claude travaille — relis, puis Entrée |
| `mode` | mode « retenir » armé — relis, puis Entrée |
| `tour` | rattrapé — relis, puis Entrée |

« retenu » tout court laissait chercher laquelle des quatre s'appliquait. La note s'efface dès
que la situation change — reparler, envoyer : une explication qui survit à son objet devient
fausse.

Vider la barre à la main libère la retenue. Sans ce signal l'agent croirait qu'un texte attend
encore et retiendrait tout indéfiniment : une amélioration qui se transforme en blocage
silencieux est pire que le défaut qu'elle corrige.

### Régler le délai, et rattraper un message

Un sélecteur à côté de la barre de saisie fixe **au bout de combien de silence le message
part** : 3, 5 et 10 s sont les repères, avec 2, 8, 15 et 20 s pour descendre plus court ou
monter plus long. Le changement est immédiat, par l'API publique `update_options()` — rien
n'est reconstruit.

Le **plafond suit le plancher** (× 2,5) au lieu d'être fixe. Sinon régler le plancher à 15 s
le placerait au-dessus d'un plafond de 12 s, et la fenêtre « phrase inachevée » deviendrait
plus *courte* que la fenêtre normale : un réglage qui se retourne contre celui qui le fait.
`VOIX_ECOUTE_MAX` permet d'imposer une valeur, jamais incohérente pour autant.

Une valeur venue de la configuration et absente des paliers reste proposée dans la liste :
le sélecteur doit afficher ce qui est réellement en vigueur, pas le palier le plus proche.

**Retenu d'office pendant une tâche.** Parler pendant que Claude travaille ne l'envoie plus :
le message se dépose dans la barre. Sans ça, le worker acceptait le second message, répondait
« noté, j'ajoute ça », et il partait sans qu'on ait rien relu — or c'est précisément le moment
où l'on parle pour *réagir* à ce qu'on voit passer, donc celui où une phrase mal transcrite
coûte le plus cher.

Ce qui continue de passer, délibérément : **les ordres locaux** (« arrête », « coupe le
micro ») et **les réponses à une demande de permission**. Ce sont des réactions, pas des
tâches à relire — et un « arrête » parqué dans une boîte serait dangereux. Trois tests
verrouillent ces exemptions.

Le bouton `retenir` passe en **pointillés orange** dès qu'une tâche démarre, avant que tu
parles : découvrir après coup que son message n'est pas parti est la pire façon de l'apprendre.
La ligne `retenu` du flux dit laquelle des deux raisons s'applique — ton réglage, ou le travail
en cours. `VOIX_RETENIR_OCCUPE=0` rétablit l'ancien comportement.

**Comprendre « retenir » sans documentation.** Un `ⓘ` à côté de la bascule ouvre une
explication de quatre paragraphes : ce que le mode fait, quand il sert, que les ordres
immédiats passent quand même, et que le décompte a son propre bouton. Il est **à côté** du
bouton, pas dedans : mis dedans, il aurait volé les clics destinés à la bascule, et
`retenir` est fait pour être basculé, pas pour être lu. Au survol elle apparaît, au clic elle
s'épingle, Échap ou un clic ailleurs la referme.

**Rattraper un message en vol.** Le décompte porte un bouton `retenir` : cliqué pendant la
fenêtre, il garde **ce** message dans la barre au lieu de l'envoyer. Il n'arme pas le mode —
sinon le tour suivant serait retenu sans qu'on l'ait demandé, une surprise dans le sens où
l'on croit avoir envoyé. Sans ça il faudrait armer `retenir` *avant* de parler, donc savoir à
l'avance qu'on allait se tromper.

Le libellé du décompte dit ce qui va réellement se passer — `envoi dans 2.7 s` ou
`retenu dans 2.7 s` — parce qu'annoncer un envoi qui n'aura pas lieu est le genre de faux qui
fait douter de tout l'affichage.

Le bouton `envoyer` (ou Entrée) appelle `commit_user_turn()`. Il ne raccourcit pas la fenêtre
pour les tours suivants : fenêtre longue par défaut pour réfléchir à voix haute, échappatoire
immédiate quand on n'en a pas besoin. Le prix à connaître : **chaque phrase attend 4 s, y
compris « stop »** — la parole de Claude s'interrompt toujours instantanément (le barge-in est
un mécanisme séparé), mais l'arrêt du travail met 4 s.

### Lancer en ultracode

`VOIX_WORKER_EFFORT=ultracode`, ou le sélecteur d'effort en cours de session. **Jamais par
défaut** : un tour ultracode lance des agents en parallèle et peut coûter dix fois un tour
normal — ça se demande.

Ce n'est pas un sixième niveau d'effort, et le SDK n'en connaît pas : son `effort` est un
`Literal` de cinq valeurs. Le CLI le définit lui-même comme « xhigh + dynamic workflow
orchestration », donc deux choses, dont une seule est un effort. La table des efforts portait
déjà une colonne « ce qu'on envoie au SDK », jusque-là en doublon de la clé sur les cinq
niveaux ; elle sert enfin à quelque chose, et `ultracode` y vaut `xhigh`. Le niveau courant
reste `ultracode` de notre côté — le stocker comme `xhigh` ferait afficher « très élevé » à la
page sur une session qui orchestre des agents.

Le ranger parmi les niveaux d'effort n'est pas un raccourci : c'est ce que fait le CLI, dont le
sélecteur d'effort ajoute `ultracode` au bout de la liste. Le gain est concret — le menu de la
page, la voix et la variable d'environnement y accèdent sans une ligne écrite pour ça, puisque
tous les trois lisent la même table.

La seconde moitié demandait une vérification. Dans une session Claude Code, le mot-clé
`ultracode` tapé dans un message ouvre l'outil `Workflow` pour ce tour, via un system-reminder
que le CLI injecte. **Il ne l'injecte pas en mode SDK** : vérifié, le mot-clé placé dans le
message n'y déclenche rien. L'outil `Workflow`, lui, est bien présent dans la session. Ce qui
manquait n'était donc pas la capacité mais l'autorisation, et c'est un bloc ajouté au prompt
système qui la donne. Il ne desserre que la profondeur du travail : la consigne orale tient
toujours, quel que soit le nombre d'agents lancés la réponse dite reste de deux à quatre
phrases.

### Claude peut poser une question

Il le faisait déjà — l'outil `AskUserQuestion` est dans la session. Il n'obtenait simplement
jamais de réponse : le tour rendait « The user did not answer the questions », et Claude
enchaînait en expliquant poliment que la session était non-interactive. Devant quelqu'un qui
l'écoutait.

Deux choses manquaient. D'abord le chemin : `can_use_tool` était posé à `None` en
`bypassPermissions`, au motif que les permissions n'y passent pas. C'est exact pour les
permissions — et faux pour `AskUserQuestion`, qui déclare `requiresUserInteraction` et y passe
**quand même**, n'ayant personne d'autre à qui demander. Le rappel est donc toujours fourni.

Ensuite le format de la réponse. Elle repart dans `updated_input["response"]`, en **texte
libre** : c'est le champ que le CLI lit pour fabriquer « The user responded: … ». Les trois
autres formes essayées contre le vrai binaire rendent « did not answer » ou cassent la
validation du schéma. Le texte libre est aussi ce qu'il faut à l'oral — on répond « la
deuxième, mais garde l'ancien » bien plus souvent qu'on ne récite un intitulé. Les options
proposées sont malgré tout dites et affichées : savoir entre quoi et quoi Claude hésite change
la réponse qu'on donne.

Côté conversation, une question en attente **capte la phrase entière**, avant les permissions
et avant les ordres locaux — « arrête » peut être une réponse. Et comme pour une permission,
elle part sans attendre le silence de fin de tour : Claude attend, la page le montre, faire
mijoter la réponse cinq secondes de plus n'améliore rien.

### Choisir le modèle et l'effort

Deux sélecteurs. Le modèle change à chaud (`set_model`). L'effort, non : le SDK n'expose
**pas** de `set_effort`, le niveau est figé à la construction du client. Le changer impose
d'en reconstruire un, en reprenant la session — Claude Code écrit ses sessions sur disque,
donc le contexte revient complet. D'où deux conséquences visibles :

- le sélecteur d'effort est **grisé pendant une tâche** : reconstruire en pleine tâche tuerait
  le travail en cours ;
- comme un changement de modèle, ça **invalide le cache de prompt**.

## Conversations : historique et reprise

À la reprise, **la page recharge la conversation**. Le tableau vit en mémoire du processus,
donc un nouveau processus partait de zéro : le contexte de Claude était complet, mais l'écran
était vide. On relit maintenant ce que Claude Code a écrit sur disque et on le republie.

**Tout ce qui a du contenu est rejoué**, ligne par ligne comme en direct : ce que tu as dit,
ce qu'il a écrit, **chaque appel d'outil avec son résultat**, et le bilan de chaque tour. Les
filtres du tableau décident ensuite de ce qui s'affiche — c'est leur rôle, et ça évite de
choisir à ta place.

Le passé **n'est pas grisé** : c'est la même conversation, on la reprend. Ce qui sépare l'avant
du maintenant est une frontière explicite, pleine largeur :

```
↑ historique rechargé — 1 242 lignes
   …
↓ ici commence le direct
```

Deux exceptions, mesurées sur une session de soixante tours et non supposées :

- **La réflexion est écartée** parce qu'elle est **vide sur disque** : 349 blocs `thinking`
  pour 0 Ko de contenu. Les rejouer ajouterait 349 lignes blanches.
- **Les sorties d'outils sont tronquées** à 400 caractères. Complètes, elles pesaient
  **4,76 Mo** — 85 % du volume — pour des sorties de `cat` vieilles de trois semaines. La
  troncature est signalée, et la trace intégrale vit dans la session Claude Code, intacte.

Le rejeu passe de 5,6 Mo à **299 Ko pour 1 242 lignes**, envoyées par lots : tout pousser d'un
trait remplirait la file du client jusqu'à ce qu'elle jette ses plus anciens messages, et on
perdrait le début de la conversation qu'on vient de recharger.

Une différence à connaître : ce que Claude a dit **à voix haute** n'est pas rejoué. C'est une
réécriture produite par le porte-parole, qui ne vit pas dans la session Claude Code. Le texte
écrit porte la même substance, et le transcript Markdown garde la version parlée.

**Le titre de la fenêtre porte le projet** — `claude-talk — insnap`. Avec trois conversations
ouvertes, trois onglets nommés `claude-talk` sont indiscernables, et c'est le titre qu'on lit
dans la barre des tâches, pas le contenu de la page.

Les lignes du passé sont grisées et ne portent pas d'indicateur : un outil rejoué a fini il y
a des heures, et le compteur d'actions de la session en cours ne doit pas gonfler du passé.
Le rejeu tourne en tâche de fond — lire huit cents messages ne doit pas retarder le premier
mot — et il est plafonné à 400 lignes, en gardant les plus récentes et en disant combien ont
été écartées.

**La reprise dépend du répertoire.** Claude Code range ses sessions PAR dossier de travail :
reprendre depuis le mauvais dossier ne donne pas une erreur, ça donne une session introuvable,
donc une conversation qui repart de zéro en silence. `vvreprendre` résout donc le dossier
d'origine dans le fichier de session lui-même (champ `cwd`), et annonce le nombre de messages
rechargés avant de lancer :

```
  reprise de 89c0690c-… — 763 message(s) rechargés
```



Chaque conversation laisse deux choses, qui ne servent pas à la même chose :

- **un fichier Markdown** dans `conversations/`, pour la relire — c'est pour toi ;
- **l'identifiant de session Claude Code**, pour la reprendre — c'est pour la machine, et
  c'est ce qui rend le contexte complet plutôt qu'un résumé approximatif.

L'écriture est incrémentale : une coupure de courant ne perd que le tour en cours.

```fish
vv                  # REPREND la dernière conversation de ce dossier
vvneuf              # en ouvre une neuve à la place
vvconv              # les conversations d'ici (une ligne par conversation, pas par lancement)
vvconv --tout       # tout, où que ce soit
vvreprendre 1       # reprendre une autre (rang, identifiant de session, ou bout de nom)
vvlire 1            # relire le transcript
```

### Une conversation n'est pas un lancement

**`vv` reprend, il n'ouvre plus.** C'est le comportement qu'on veut par défaut : on revient
dans un projet pour *continuer*. Avant, chaque lancement ouvrait une session Claude neuve — même
projet, même sujet, contexte reparti de zéro — et il fallait penser à `vvreprendre` à chaque
fois. Oublier n'affichait aucun avertissement.

La reprise ne se fait que sur une conversation **du même dossier**, ayant **au moins un tour**,
qu'**aucun autre agent ne tient ouverte**. Chacune de ces trois conditions évite un dégât
précis : une session que Claude Code ne connaît pas repartirait à blanc en silence, et deux
agents sur la même session s'écriraient par-dessus.

**La liste compte les conversations, plus les lancements.** C'est la correction qui change le
plus la lecture : rouvrir l'agent six fois en reprenant la même session écrivait six lignes
pour *une* conversation. Sur cette machine, 23 lignes pour 5 conversations réelles — d'où
l'impression que les conversations se multiplient et qu'on perd le contexte, alors que le
contexte était intact. `vvconv` affiche maintenant « 59 tours, repris 7 fois ».

Un piège qui ressemblait exactement au même symptôme : `vvconv` numérotait une liste restreinte
au sous-arbre, et `vvreprendre` résolvait le rang sur la liste complète. « vvreprendre 3 »
pouvait donc reprendre autre chose que la troisième affichée. Les deux passent désormais par la
même liste ; un identifiant, lui, se résout toujours depuis n'importe quel dossier.

### Le sélecteur sur la page

Le bouton **💬 conversations** ouvre la liste du dossier. On y reconnaît une conversation à la
**dernière phrase qu'on y a dite** — entre quatre conversations ouvertes sur le même projet,
« 22:49 » et « 22:55 » ne distinguent rien, une phrase si. Cliquer bascule à chaud : le client
est reconstruit avec `resume`, la conversation en cours n'est pas perdue, et on reste dans la
même application.

Deux entrées ne sont volontairement pas cliquables, et le panneau dit pourquoi : une
conversation sans identifiant de session (rien à reprendre) et une conversation tenue par un
autre agent (deux agents sur la même session s'écriraient par-dessus).

### Regrouper les transcripts éparpillés

Chaque lancement écrit son propre fichier. La liste sait les regrouper, mais les fichiers
restent séparés — relire une conversation demandait d'en ouvrir sept dans le bon ordre.

```fish
../.venv/bin/python voix/fusionner.py             # montre ce qu'il ferait
../.venv/bin/python voix/fusionner.py --vraiment  # le fait
```

Il ne touche **pas** aux sessions de Claude Code : le contexte n'a jamais dépendu de ces
fichiers, qui ne servent qu'à relire. Il ne fusionne que des lancements partageant un
`session_id` — sans identifiant commun, rien ne prouve leur lien. Les sources partent dans
`conversations/avant-fusion/` plutôt qu'à la poubelle, et le fichier écrit est relu avant tout
déplacement : écrire n'est pas avoir écrit, et un disque plein ne doit pas coûter une archive.

### La reprise recharge tout, et le vérifie

Claude Code écrit **l'intégralité** de ses sessions sur disque : une conversation de 59 tours
pèse 763 messages, et `resume=<session-id>` les rend tous. La reprise n'est donc pas un résumé
approximatif, c'est le contexte complet.

Un piège s'y cachait : **Claude Code range ses sessions par répertoire de travail.** Reprendre
depuis un autre dossier ne donne pas une erreur, ça donne une session introuvable — donc une
conversation qui repart de zéro en silence, ce qu'on croyait précisément avoir réparé.
`vvreprendre` résout maintenant le dossier d'origine en lisant le champ `cwd` du fichier de
session lui-même (la source d'autorité, et elle marche aussi pour les conversations antérieures
à l'enregistrement du chemin dans notre index), puis annonce ce qu'il recharge :

```
  reprise de 89c0690c-… — 763 message(s) rechargés
  projet  /home/…/dev/insnap
```

Si le compte est à zéro, il le dit avant de lancer : mieux vaut le savoir que de parler dix
minutes à une session amnésique. Le dossier reste forçable : `vvreprendre 1 /chemin/du/projet`.

**Et on attend que la précédente ait fini d'écrire.** Relancer dans la seconde qui suit un
`Ctrl-C` — ce qu'on fait sans y penser — tombait parfois sur un transcript encore en cours
d'écriture. Claude Code ne râle pas dans ce cas : il ouvre une conversation **neuve**, et tout
le contexte est perdu en silence. Le démarrage attend donc que le fichier de session ne bouge
plus (quatre secondes au maximum, puis il tente quand même : mieux vaut essayer que refuser sur
une heuristique). Quand la reprise échoue malgré tout, le message ne se contente plus de le
constater — il donne l'identifiant complet à passer à `vvreprendre`, parce que la conversation
d'origine est toujours sur le disque et qu'elle se rattrape.

**L'avertissement de session parallèle n'est plus une erreur.** Travailler sur deux projets à
la fois est un usage normal : le micro a son bail, personne ne s'écrase, rien n'a échoué — seul
le quota est partagé. En rouge, cette ligne n'apprenait qu'une chose, à ignorer le rouge, et
une vraie erreur s'y serait perdue.

`vvconv` ne montre que **ce qui a été lancé depuis le dossier courant ou l'un de ses
descendants** : depuis la racine tu vois tout, depuis un projet tu ne vois que lui. La question
qu'on se pose en tapant la commande est « qu'est-ce que j'ai fait dans CE projet », et une
liste globale les noie sous celles de tous les autres.

Un descendant affiche son **sous-chemin relatif** (`./bridge`), parce que depuis la racine d'un
projet ce qu'on veut savoir est dans quel sous-dossier, pas le chemin complet.

Le nombre de conversations masquées est **toujours annoncé**, avec `vvconv --tout` pour les
voir : une liste qui raccourcit sans le dire se lit comme une perte de données.

Deux choses ne sont **pas** filtrées, et c'est délibéré : `actives()` arbitre le micro entre
toutes les conversations vivantes où qu'elles soient, et `vvreprendre <identifiant>` doit
marcher depuis n'importe quel dossier — sinon reprendre une conversation demanderait de savoir
d'où elle a été lancée, ce qui est justement l'information qu'on vient chercher.

```
  ── ce dossier : /home/…/dev/claude-talk ──

   1. claude-talk              ● en cours
      début     21/08 18:36      activité  à l'instant  (pid 2455949)
      12 tour(s) · claude-opus-5
      /home/…/dev/claude-talk
      99999999-8888-7777-6666-555555555555
```

Trois états, et le troisième n'est pas un détail :

| | signification |
|---|---|
| `● en cours` | le processus de l'agent tourne encore |
| `○ fermée` | arrêtée proprement, avec l'heure de fermeture |
| `◍ interrompue` | tuée sans laisser de marqueur — sa dernière activité connue est la meilleure réponse disponible |

**L'autorité sur « est-elle ouverte » est le PID, pas un marqueur de fermeture** : un agent tué
par un `kill -9` n'écrit rien, et les deux jours de panne silencieuse étaient précisément deux
processus zombies. La vérification est double — le processus existe *et* sa ligne de commande
est bien celle d'un agent — parce qu'un PID libéré est réattribué : sans ce second test, une
conversation morte réapparaîtrait comme active dès qu'un navigateur hérite du numéro, et
l'avertissement deviendrait du bruit qu'on apprend à ignorer.

### Plusieurs conversations en parallèle

Trois sujets ouverts en même temps est un usage normal : `vv` dans trois projets, trois
tableaux sur trois ports. Ce qui ne se partage pas, c'est le **micro** et les **haut-parleurs**
— deux agents qui écoutent transcrivent la même phrase et l'envoient chacun à son Claude, et
deux voix sur les mêmes haut-parleurs ne s'additionnent pas, elles s'annulent.

Deux baux, dans `~/.config/claude-talk/` :

| | |
|---|---|
| **micro** | une seule conversation écoute. Le bail se **prend**, il ne se demande pas : lancer une conversation, c'est vouloir lui parler. |
| **parole** | une seule lit à la fois. Celle qui arrive en second attend son tour, et le dit dans son flux. |

**Ce qui n'est pas coupé chez les autres : leur travail.** Claude continue sa tâche, son
tableau continue de la montrer. Seule l'écoute s'arrête, parce que c'est la seule ressource
réellement exclusive.

L'en-tête de chaque tableau liste les conversations ouvertes — celle qu'on regarde en plein,
celles qui écoutent avec un point vert, celle qui lit avec un chevron — et les autres sont des
**liens vers leur propre tableau**. Un bouton `écouter ici` prend le micro ; les autres se
taisent d'elles-mêmes en une seconde.

```fish
vvsessions   # qui est ouvert, qui écoute, sur quel port
```

**Écouter = vouloir ET avoir le bail.** Deux états séparés, un seul endroit qui calcule
l'effectif : couper le micro à la main n'abandonne pas le bail, et reprendre le bail ne
rouvre pas un micro qu'on avait coupé. Les quatre combinaisons sont testées — parce que le
pire symptôme possible serait de croire qu'on est écouté alors qu'on ne l'est pas.

**Les cas dégradés sont ceux qui comptent.** L'autorité est le PID, vérifié avec sa ligne de
commande. Un détenteur tué par un `kill -9` libère le bail au premier qui regarde ; un bail de
parole de plus de trois minutes est périmé ; un fichier tronqué est traité comme vacant ; un
PID réattribué à un autre programme ne détient rien. Sans ces quatre garde-fous, un agent tué
au mauvais moment rendait tous les autres sourds ou muets pour toujours.

### Couper et relire une réponse

Chaque réponse parlée porte ses propres commandes, dans le flux :

- **couper** — n'apparaît que sur la lecture qui joue vraiment ; « couper la parole » ne dit
  pas laquelle.
- **relire** — sur n'importe quelle réponse, y compris ancienne. Le texte est conservé (les
  quarante dernières), donc une deuxième synthèse ne coûte que des caractères, là où refaire
  le tour coûterait tout le travail.

C'est ce qui rattrape une lecture coupée par un bruit, par un barge-in involontaire, ou par
une autre conversation qui a pris la parole.

Les conversations antérieures à l'enregistrement du chemin sont rapprochées du dossier courant
par le nom du projet, et l'affichage le dit — une déduction n'est pas présentée comme un fait.

## Secrets : rien de sensible dans le dépôt

Aucune clé n'est dans le dépôt, ni dans les fichiers suivis ni dans l'historique. Tout est lu
depuis l'environnement, chargé par `config.py` depuis un fichier **hors du dépôt** :

```
~/.config/claude-talk/secrets.env
```

```sh
AZURE_SPEECH_KEY=...
AZURE_SPEECH_REGION=francecentral
AZURE_SPEECH_VOICE=fr-FR-DeniseNeural
DEEPGRAM_API_KEY=...
```

Claude Code n'a **pas** de clé à gérer : il s'authentifie avec le jeton OAuth que la CLI écrit
dans `~/.claude/.credentials.json`, relu à chaque appel plutôt que mis en cache (il est
rafraîchi régulièrement).

Le `.gitignore` exclut par ailleurs `*.conf`, `.env`, `secrets.env`, `*.7z` et
**`conversations/`** — les transcripts citent le contenu des projets, ils n'ont rien à faire
sur GitHub.

Vérifier avant un push :

```fish
git ls-files -z | xargs -0 grep -nEi '(api[_-]?key|secret|token)[" ]*[:=]'
```

Point ouvert : les clés Azure et ElevenLabs ont vécu en clair dans `tts.7z`. L'archive est
exclue de git, mais elle est toujours sur le disque — **ces deux clés restent à faire tourner**.

## Permissions

Mesuré sur cette machine, en écrivant un fichier **dans** le projet, puis en lançant un
shell qui écrit **hors** du projet :

| `VOIX_PERMISSION` | dans le projet | hors du projet |
|---|---|---|
| `default` | demande | demande |
| `auto`, `dontAsk` | **refuse** — inutilisables ici | refuse |
| `acceptEdits` | passe en silence | demande à la voix |
| **`bypassPermissions`** (défaut) | passe | **exécute sans rien demander** |

Le défaut est `bypassPermissions` : autonomie totale, aucune question. Ça veut dire que la
demande vocale « je le fais ? » **n'arrive jamais**, et que le tableau de bord est le seul
point de contrôle qui reste — d'où le panneau de configuration en tête de page et le badge
rouge dans l'en-tête, qui le rappellent à chaque session.

Souviens-toi que les instructions arrivent par **transcription vocale** : une phrase mal
comprise devient un shell arbitraire. Si tu veux récupérer une frontière au bord du projet
sans revenir aux questions incessantes : `set -x VOIX_PERMISSION acceptEdits`.

## Ordres locaux (latence nulle, jamais transmis à Claude)

| Intention | Ce que ça fait | Exemples reconnus |
|---|---|---|
| `micro` | coupe l'entrée audio et te le confirme | « coupe le micro », « tu peux couper le micro s'il te plaît », « éteins le microphone », « arrête d'écouter », « mute » |
| `silence` | se taire **sans** arrêter le travail | « chut », « tais-toi », « arrête de parler », « coupe ta voix » |
| `arret` | interrompt le travail en cours | « stop », « arrête tout », « laisse tomber », « oublie ça » |
| `statut` | résume le journal, sans modèle | « t'en es où ? », « ça avance ? », « il reste combien » |
| `repete` | redit le dernier débrief, sans le régénérer | « répète », « pardon ? », « j'ai pas compris » |
| `quota` | dit les fenêtres à voix haute | « quota », « j'ai consommé combien de tokens », « où en est la fenêtre » |
| `modele` | bascule de modèle **pour ce tour seulement** | « utilise un modèle plus rapide pour cette tâche », « passe en haiku », « passe sur fable », « reviens au modèle normal » |

Les quatre modèles choisissables — **Opus 5** (le défaut), **Fable 5.1**, **Sonnet 5**,
**Haiku 4.5** — sont déclarés en un seul endroit, `MODELES` dans
[`config.py`](voix/config.py) : la liste du menu déroulant du tableau en est la copie
publiée, il n'y a rien à ajouter côté page. Fable fait exception à la détection vocale : son
nom étant aussi un mot français courant, il ne se demande qu'avec le verbe de bascule collé
(« passe sur fable », « utilise fable »), sinon « prends la fable du corbeau » changerait de
modèle au lieu de partir chez Claude.

**Ce n'est pas une liste de formulations à apprendre.** La détection ([`intentions.py`](voix/intentions.py))
cherche la **co-occurrence d'un verbe et d'un objet** de la même intention, dans n'importe
quel ordre et n'importe quelle conjugaison — donc « coupe le micro », « couper le micro »,
« le micro, coupe-le » marchent tous. Une regex de séquence ne couvrait que les phrases
prévues : c'est pour ça qu'elle ratait « tu peux couper le micro s'il te plaît ».

Deux garde-fous, parce que le piège est réel et pas théorique. **« ajoute un bouton pour
couper le micro dans le front »** est une phrase réellement dite à ce projet, et elle
contient les mots de l'ordre. Un ordre doit donc aussi *ressembler* à un ordre :

- **au plus 12 mots** — au-delà, c'est une tâche qu'on décrit, pas un ordre qu'on donne ;
- **aucun vocabulaire de tâche** (`ajoute`, `crée`, `corrige`, `fichier`, `fonction`,
  `bouton`, `code`, `front`…).

Tout ce qui est plus long ou qui parle de code part chez Claude, ce qui est le défaut sûr.
Chaque détection est publiée sur la piste **ordre local** avec sa raison (`« coupe » +
« micro »`), pour qu'un détournement erroné se voie comme tel au lieu de passer pour un
comportement bizarre de Claude.

Couverture testée : `python voix/test_intentions.py` — **49 formulations reconnues, 10
instructions de code préservées**.

> ⚠️ **Micro coupé, tu ne peux plus le rouvrir à la voix** — il ne t'entend plus. La
> confirmation te le rappelle : bouton, ou touche `m`.

## Tests

Une commande, à passer **avant chaque fusion** :

```fish
vtest                # tout
vtest --rapide       # sans ce qui coûte du quota ni n'exige Chrome
vtest -k tableau     # une seule suite
vtest --liste        # ce qui existe, et ce que ça couvre
```

Le tableau final dit ce qui est couvert **par domaine**, pas seulement combien de tests
passent : un compte global rassure sans informer, alors qu'un domaine à zéro test se voit.

| Domaine | Ce qu'il protège |
|---|---|
| `intentions` | les ordres locaux sur toute formulation, **et ce qui n'en est pas un** |
| `journal` | historique : portée par dossier, états, reprise |
| `pupitre` | conversations parallèles : baux micro et parole |
| `tableau` | serveur : état, commandes, rejeu, retenue |
| `front` | interface sans navigateur : dictée, filtres, indicateurs |
| `rendu` | mise en page réelle, mesurée dans Chrome |
| `noyau` · `boucle` | worker, porte-parole, boucle complète — avec le vrai Claude |
| `conversation` | assistant « Hey Claude » (désactivé) |

Une suite qui **s'abstient** — Chrome absent, pas de clé — est signalée `IGNORÉE`, jamais
confondue avec une suite verte : la confusion donnerait une couverture imaginaire. Une suite
`ABSENTE` fait échouer le lot, parce qu'un fichier de test disparu ne doit pas passer pour un
succès.

`test_rendu.js` rend la page dans Chrome et mesure la géométrie réelle. Il existe parce que
`test_front.js` stube le DOM et ne mesure donc aucune mise en page : il a laissé passer un
bug où le corps des messages tombait dans une colonne de 14 px. Sans Chrome installé, il
s'abstient au lieu d'échouer.

`test_front.js` extrait le `<script>` de `tableau.py`, lui donne un DOM minimal et vérifie les
invariants qui, quand ils cassent, **mentent à l'utilisateur** : un indicateur qui tourne
alors que rien ne tourne, un mot figé qui fait croire à un blocage, un décompte qui affiche
un zéro coincé, une dictée qui écrase une correction tapée à la main.

Il existe parce que `node --check` ne suffit pas : il valide la syntaxe, pas l'exécution. Il
n'avait pas vu qu'un `addEventListener` placé avant la déclaration de sa variable tuait tout
le script au chargement — page blanche, sans rien dans le flux pour l'expliquer. Ce harnais a
trouvé quatre bugs réels que la relecture n'avait pas vus.

### Trois lignes « toi » pour un message, puis trois copies de la session

Deux causes distinctes, souvent confondues parce que le symptôme se ressemble.

**Le message dupliqué dans le flux** venait de la publication depuis l'événement de
transcription : les transcriptions finales tombent plusieurs fois par tour dès qu'on marque
une pause — avec une fenêtre de 4 s, c'est la règle. La ligne est maintenant publiée par
`llm_node`, seul endroit qui connaisse le texte consolidé du tour.

**La session entière dupliquée** — panneau de configuration compris — venait du rejeu
d'historique : à chaque reconnexion, le serveur renvoie toute l'histoire, et la page
l'ajoutait à ce qu'elle affichait déjà. Trois reconnexions, trois copies. Chaque événement
porte désormais un **numéro croissant**, et la page ignore ce qu'elle a déjà rendu. Ça couvre
aussi le cas de deux sockets vivantes en même temps — et `brancher()` ferme l'ancienne avant
d'en ouvrir une nouvelle, en ignorant le `onclose` d'une socket périmée.

### « toi » signifie « pris en compte », et rien d'autre

En mode *retenu*, la ligne `toi` était publiée **avant** le test du mode : le flux affichait
donc un message parti alors qu'il attendait dans la barre. En relisant les logs, impossible de
savoir ce qui avait réellement été envoyé.

La ligne est maintenant publiée par chaque branche qui **consomme** l'énoncé — réponse à une
permission, ordre local, envoi au worker — et jamais en amont. Une dictée retenue ne produit
qu'une ligne `dictée`.

### « Un caractère par ligne » — display:none dans une grille

L'historique rejoué était illisible : chaque message s'affichait sur une colonne d'un
caractère de large, sur des lignes de 7 400 px de haut.

La cause tient en une ligne de CSS : `.ev.passe .pip{display:none}`, ajoutée pour masquer
l'indicateur des lignes du passé. Dans une grille, **`display:none` ne masque pas — il retire
l'élément du flux**. Le corps du message glissait donc dans la colonne de 14 px prévue pour
l'indicateur, et 563 caractères dans 14 px donnent exactement ce qui était décrit.

La règle était inutile : un indicateur sans état n'a ni bordure ni contenu, il est déjà
invisible. Il suffit de le laisser occuper sa cellule.

Deux leçons appliquées :

- **Le stub ne voit pas la mise en page.** `test_rendu.js` mesure maintenant dans Chrome, et
  vérifie que la colonne de texte fait plus de 400 px et qu'aucune ligne ne dépasse 300 px de
  haut. Le bug a été réintroduit pour confirmer que le test le rattrape : il le rattrape.
- **L'opacité du passé était trop basse.** À 0,55 le texte de Claude tombait à 3,8:1 de
  contraste, sous le minimum lisible ; à 0,7 il est à 5,4:1.

### Le clic avalé — la vraie cause du « bouton qui ne marche pas du premier coup »

Le symptôme a survécu aux corrections serveur, parce que la cause était côté page :

```js
if (socket && socket.readyState === WebSocket.OPEN) { socket.send(...) }   // sinon : rien
```

Une socket morte — après une veille du portable, un onglet longtemps en arrière-plan, un
redémarrage de l'agent — faisait **disparaître le clic en silence**. La page ne découvrait la
coupure qu'à ce moment, affichait `reconnexion…`, et le clic suivant passait.

Ce qui a été fait :

- **Une file.** Une commande qui ne peut pas partir attend la reconnexion au lieu d'être
  perdue. Le dernier état voulu gagne : trois clics hors ligne ne rejouent pas trois bascules
  (ce qui ramènerait à l'état de départ) — sauf pour `texte`, où deux messages écrits sont
  deux messages et non un état à écraser.
- **Un retour immédiat.** Le bouton micro pulse en attente. C'est une attente affichée, pas
  une vérité affirmée : l'état réel reste celui du serveur, et l'attente se lève à sa réponse.
- **Une détection en amont.** La page se rebranche sur `visibilitychange` et `online`, au lieu
  de laisser le prochain clic faire la découverte.

Toutes les commandes de la page passent par cette file — micro, arrêt, modèle, effort,
retenir, envoi immédiat, message écrit.

**Comment la cause a été trouvée.** Trois hypothèses ont été éliminées par mesure, pas par
raisonnement : l'exception dans une commande (le harnais montre qu'elle est désormais isolée),
le détachement audio du mode console (`on_detached()` ne pose qu'un drapeau, il ne bloque
rien), et un état d'agent non traduit (`idle` n'est jamais émis par LiveKit). Puis l'agent en
cours a été observé en direct sur sa WebSocket : socket stable 40 s, aucune erreur publiée, et
six événements `micro` alternant correctement. Le serveur était donc innocent, et il ne
restait que la page.

### Le texte déjà envoyé qui revenait dans la barre

Deux défauts d'un même modèle trop pauvre, tous deux **reproduits avant correction**.

Une seule variable portait à la fois le brouillon tapé et la dictée en cours. Conséquences :

- **Une transcription arrivant après l'envoi du tour** — LiveKit le fait, il le journalise
  même — remettait dans la barre un texte déjà envoyé, qui repartait au message suivant.
- **Une phrase coupée par une pause** produit deux transcriptions finales, chacune ne
  contenant que son propre segment. En se remplaçant au lieu de se cumuler, le début
  disparaissait de la barre.

Trois états distincts, désormais : le **brouillon** que tu avais tapé — il survit à l'envoi de
la dictée, c'est ton texte — les **segments** déjà finalisés de l'énoncé en cours, et le
drapeau **dictée ouverte**, posé quand tu commences à parler et retiré quand l'énoncé est
consommé. Une transcription hors dictée est ignorée.

Sept scénarios verrouillent le cycle, dont ceux-là et : taper pendant une dictée reprend la
main, et le texte consolidé du serveur fait autorité en mode retenu.

### Le bug du « micro coupé qui ne coupe pas »

Symptôme : cliquer *micro coupé* ne coupait parfois rien, l'état passait en `déconnecté`, et
il fallait recliquer.

Trois défauts empilés, tous corrigés et tous couverts par `test_tableau.py` :

1. **`await self.on_commande(...)` n'était pas protégé.** Une exception dans une commande
   sortait de la boucle `async for` du WebSocket, passait par le `finally` qui retire le
   client, et tuait la connexion. N'importe quel bouton pouvait donc déconnecter la page.
2. **Ce qui levait** : `Agent.session` passe par `_get_activity_or_raise()`, qui lève dès que
   l'activité est momentanément absente. Or le tableau appelle `couper_micro()` depuis
   l'*extérieur* d'un tour de parole. D'où l'échec intermittent — et d'où le fait que seul
   *couper* échouait, puisque *rouvrir* passait par l'objet session capturé dans l'entrypoint.
   `Voix.sess` garde une référence directe, avec repli sur le comportement d'origine.
3. **L'état restait faux après l'échec.** Le bouton gardant l'ancienne valeur, le clic suivant
   renvoyait la même demande — que `set_audio_enabled` traite comme un non-événement, puisqu'il
   commence par « si c'est déjà cet état, ne rien faire ». L'état réel est maintenant republié
   même en cas d'échec.

Au passage : la page affiche `reconnexion…` pendant qu'elle se rebranche, et ne dit
`déconnecté` qu'après trois échecs d'affilée. Une coupure d'une seconde n'est pas une panne,
et l'annoncer comme telle donnait l'impression d'un bug là où il n'y avait qu'un aller-retour.



```sh
.venv/bin/python voix/test_noyau.py    # worker + porte-parole, sans audio ni LiveKit
.venv/bin/python voix/test_boucle.py   # boucle complète via AgentSession.run(), sans micro
```

## « Hey Claude » — désactivé

**La fonctionnalité est arrêtée**, et rien ne peut plus la lancer :

- l'unité systemd est renommée `hey-claude.service.desactive` — `systemctl` ne la trouve plus ;
- les raccourcis i3 (`$mod+Shift+s` et `Pause`) sont commentés ;
- aucune entrée d'autostart, aucun processus en cours.

Pourquoi elle *semblait* encore active : `toggle-claude.sh` ne démarre rien, il ne fait que
basculer un fichier drapeau et afficher une notification. Heurter **`Pause`** — une touche
facile à toucher par accident — affichait donc « écoute Claude RÉACTIVÉE » alors que le
service était mort depuis des jours. La notification mentait sur un état qu'elle ne vérifiait
pas.

Les fonctions fish `vhey*` existent toujours : elles demandent une frappe volontaire, ce qui
n'est pas le problème. Pour réactiver : renommer l'unité, `systemctl --user enable --now
hey-claude.service`, décommenter les deux lignes i3.

La documentation qui suit décrit ce que la fonctionnalité faisait, et reste valable si tu la
rallumes un jour.

## « Hey Claude » — ce que l'assistant d'arrière-plan faisait

Processus séparé, session Claude séparée, modèle léger. Il ne touche pas à ce que fait `vv`.

**C'est une conversation, pas une question isolée.** « Hey Claude » l'ouvre ; ensuite le mot
de réveil n'est plus nécessaire, chaque phrase est un tour, et **le contexte est conservé** —
« et son volume ? » juste après une question sur la Terre répond bien sur la Terre.

Trois façons de la fermer :

| | |
|---|---|
| **à la voix** | « fin », « fin de conversation », « termine », « c'est bon », « c'est tout », « merci », « au revoir », « à plus », « stop » |
| **au clic** | la notification « Conversation en cours » reste affichée tant que la conversation est ouverte ; **n'importe quel clic dessus** la ferme |
| **au silence** | 90 s sans rien dire (`VOIX_EVEIL_INACTIVITE`) — sinon chaque phrase d'ambiance deviendrait un tour facturé |

Les formulations de sortie ne sont reconnues que **courtes et quasi seules** dans la phrase :
« à la fin du fichier il y a une erreur » ne raccroche pas, « termine la fonction » non plus.

À la fermeture, le contexte est remis à zéro (nouveau client construit, puis bascule, puis
abandon de l'ancien — pour qu'aucun tour n'arrive sur une session morte). Les questions
d'aujourd'hui ne traîneront pas dans celles de demain.

> **Le plafond limite la longueur des conversations.** Un tour coûte ~1 centime, dont 90 % de
> synthèse vocale. À 10 centimes/jour, ça fait **une dizaine de tours**. Avec tes voix Piper
> locales, la synthèse devient gratuite et on passe à ~120 tours pour le même plafond.

**Il tourne déjà** : service systemd utilisateur `hey-claude.service`, activé au démarrage.

```fish
vheystatus              # service, plafond du jour, état de l'écoute
vheylog                 # suivre le journal en direct
vheytoggle              # couper / rouvrir l'écoute  (= $mod + touche micro, ou Pause)
vheydiag                # régler le seuil du verrou haut-parleurs
vheytest question.wav   # rejouer un WAV 16 kHz mono dans toute la chaîne
```

Mesures au repos : **320 Mo de RAM, 4,5 % d'un cœur**. L'essentiel de la RAM est le
sous-processus `claude` maintenu chaud pour que la première question ne paie pas les ~3 s de
démarrage. Le connecter à la demande rendrait ~200 Mo, au prix d'une première question plus
lente — dis-le si la RAM compte plus que ces trois secondes.

### Couper l'écoute — uniquement celle de Claude

**`$mod` + la touche micro du clavier**, ou **`Pause`**, ou `vheytoggle`.

Le choix n'est pas arbitraire : la touche micro **seule** était déjà liée au mute système
(`pactl set-source-mute`), et ça arrête Claude par ricochet puisque c'est son premier verrou.
La même touche **avec `$mod`** ne coupe que Claude. Une paire cohérente sur une seule touche
physique.

(`$mod+Shift+m` était mon premier choix et c'était une erreur : i3 l'utilise pour
`move right`, il refusait le doublon et gardait le sien.) Ça pose `~/.config/claude-talk/ecoute-coupee` et affiche
une notification **persistante** « écoute Claude COUPÉE ». Le **micro système reste actif** :
tes visios et tes enregistrements continuent normalement, c'est bien Claude qu'on coupe. Un
fichier plutôt qu'un signal, pour que l'état survive à un redémarrage du service.

### La notification d'écoute

À chaque segment envoyé à Azure, une notification courte apparaît : « écoute en cours —
2,3 s envoyées ». Si ce n'était pas un appel, elle est remplacée par « ignoré : « … » » avec
le texte transcrit. Tu sais donc **quand** du son quitte la machine et **ce** qui en a été
compris, même quand le contenu n'a aucune importance.

Sous i3 avec dunst et aucun `dunstrc` personnel, les notifications s'affichent **en haut à
droite** — c'est un réglage de dunst (`origin`), pas de l'application.

### Ce qui protège la facture

Azure STT coûte **1 $ par heure d'audio** : écouter en continu ferait ~240 $/mois. Un segment
n'atteint Azure que s'il franchit cinq verrous, tous gratuits :

1. le **micro système** n'est pas coupé (`pactl`) ;
2. les **haut-parleurs ne jouent rien** — sinon on transcrirait les vidéos et les visios,
   la plus grosse et la plus inutile part de la facture. Lu sur le monitor du sink, avec
   1,5 s de rémanence pour la fin d'une vidéo ;
3. le **VAD local** (Silero) y a entendu de la parole ;
4. la **durée est plausible** (0,6 s à 15 s — au-delà c'est une conversation) ;
5. le **plafond quotidien** n'est pas atteint (20 min par défaut, soit ~0,33 $ au pire).

Le mot de réveil est cherché **après** la transcription, sur le mot « Claude » dans les trois
premiers mots. Azure francise l'anglais — « Hey Claude » revient en « Aie Claude », « Et
Claude », parfois « Dix Claude » — donc chercher l'interjection est perdu d'avance. Une phrase
qui mentionne Claude plus loin (« j'ai vu que Claude avait sorti un modèle ») ne déclenche pas.

### La notification

Impossible d'être surpris : dès la détection, une notification **d'urgence critique** s'affiche
et **reste** — « détecté, je transcris… », puis ta question et « je cherche la réponse… ». Elle
n'est remplacée par la réponse, avec un délai d'effacement, qu'une fois celle-ci prête.

### Réglages

| Variable | Défaut | Rôle |
|---|---|---|
| `VOIX_EVEIL_MODELE` | `claude-haiku-4-5` | mesuré à **3,2 s** du segment à la réponse |
| `VOIX_EVEIL_PLAFOND` | `6` | minutes/jour envoyées à Azure — **6 min = 10 centimes/jour** au pire. 1 min = 1,7 ct, 3 min = 5 ct, 20 min = 33 ct |
| `VOIX_EVEIL_SEUIL` | `400` | RMS du monitor au-delà duquel on se tait — **règle-le avec `vheydiag`** |
| `VOIX_EVEIL_MAX` | `15` | durée max d'un segment, en secondes |

### Savoir ce que ça coûte

```fish
vheycout
```

Cumuls sur le jour, 7 jours, 30 jours et depuis le début. Les jours écoulés sont **archivés**
dans `~/.config/claude-talk/assistant.json` au lieu d'être écrasés, donc l'historique se
construit à partir de maintenant.

> **C'est une estimation, pas un relevé.** Elle multiplie l'usage mesuré localement par les
> tarifs de `TARIF_STT_H` et `TARIF_TTS_M`, dont j'ai pris le second volontairement haut.
> La clé Speech authentifie l'**usage**, pas la **facturation** : les coûts réels vivent sur
> `management.azure.com` et exigent un jeton de compte Azure, pas la clé du service.
>
> Le chiffre qui fait foi : **portal.azure.com → Cost Management → Cost analysis**, filtré sur
> la ressource Speech. En ligne de commande, `az login` puis
> `az consumption usage list --start-date … --end-date …`.

> ⚠️ **Au bureau, réfléchis avant.** Même avec les verrous, tout ce qui est reconnu comme de
> la parole part chez Microsoft. Dans une boîte qui fait de l'analyse de binaires, ça se
> discute — et le plafond limite la facture, pas l'exposition.

## Choisir son moteur de reconnaissance

Neuf moteurs déclarés au même endroit (`voix/moteurs_stt.py`), tous avec un **palier gratuit
réel**. Les chiffres datent d'août 2026 et viennent des pages de tarif des fournisseurs — ce
sont des indications pour choisir, pas des garanties.

| Moteur | Gratuit | Type | Direct | Mesuré ici | Clé |
|---|---|---|---|---|---|
| **AssemblyAI** | 50 $ de crédits (~330 h) | crédit | oui | **3,0 % en 2,9 s** | `ASSEMBLYAI_API_KEY` |
| **Deepgram** | 200 $ de crédits (~430 h) | crédit | oui | **3,0 % en 5,4 s** | `DEEPGRAM_API_KEY` |
| **local** (faster-whisper) | illimité, hors ligne | — | **non** | 6,1 %, 4 à 7 s | aucune |
| **Speechmatics** | 8 h/mois, renouvelé, sans carte | mensuel | oui | tronque ou muet | `SPEECHMATICS_API_KEY` |
| **Gladia** | 4 h/mois de temps réel, renouvelé | mensuel | oui | coupe à la 1re proposition | `GLADIA_API_KEY` |
| **Soniox** | crédits à l'inscription | crédit | oui | « 402 balance exhausted » | `SONIOX_API_KEY` |
| **Azure** | 5 h/mois au palier F0 | mensuel | oui | palier épuisé | `AZURE_SPEECH_KEY` |
| **Google Cloud** | 60 min/mois à vie | mensuel | oui | non essayé (carte requise) | `GOOGLE_APPLICATION_CREDENTIALS` |
| **Groq** | palier gratuit, limites journalières | mensuel | **non** | non essayé | `GROQ_API_KEY` |

La colonne « mesuré ici » vient de `voix/banc_stt.py` sur trois phrases techniques françaises,
en août 2026. Elle ne dit pas quel moteur est le meilleur en général — les bancs publics
placent Speechmatics devant Deepgram — elle dit lequel a **rendu une phrase complète sur cette
machine, avec cette configuration**. C'est la seule question qui compte pour choisir un ordre
de repli, et les deux réponses ne coïncident pas.

« Direct » veut dire que le texte s'écrit **pendant** qu'on parle. C'est ce qui rend la
relecture avant envoi possible : un moteur sans résultats intermédiaires ne rend son texte
qu'à la fin, donc « retenir » devient inutilisable et le texte semble apparaître sans raison.
C'est pour ça que les moteurs non directs passent derrière tous les autres, même excellents.

**La preuve passe avant le palier.** Un moteur dont on n'a pas vu une phrase complète passe
derrière tous ceux qui l'ont prouvé, même s'il est gratuit et renouvelable. La raison : un quota
mensuel ne vaut rien si le moteur rend la moitié de la phrase. Et une transcription tronquée est
le pire des résultats — elle ne ressemble pas à une panne, elle ressemble à une instruction,
donc on agit dessus. Ces moteurs restent dans la chaîne, en position de se rattraper sans qu'un
tour en paie le prix ; relancer `banc_stt.py` est ce qui doit faire évoluer le champ `demontre`.

**Ensuite l'ordre est recalculé d'après ce qu'il reste**, en quatre classes :

1. les **quotas mensuels** — c'est le seul palier qui se **perd** : les heures d'août non
   consommées ne reviennent pas, elles disparaissent. Ne pas les dépenser, c'est les jeter ;
2. un **crédit encore abondant** — au-dessus de sa réserve. Le relais naturel, et il attend
   sans rien perdre ;
3. un crédit passé **sous sa réserve** — il se garde pour les mois où les mensuels seront
   épuisés tôt, c'est précisément à ça qu'il sert ;
4. les moteurs **sans texte en direct**, et le local.

Un moteur **constaté épuisé** part à la fin, quelle que soit sa qualité. À classe égale, le
rang de qualité tranche. Chaîne réelle sur cette machine :
`AssemblyAI → Deepgram → Speechmatics → Gladia → local → Soniox → Azure`.

Le local ferme toujours la marche : c'est le seul qui ne peut pas manquer de crédit, donc le
seul qui garantit qu'on ne devienne jamais sourd.

### Micro coupé : plus un octet ne part

La question se pose vraiment, parce qu'on paie à la seconde d'audio : **quand le micro est
coupé, le son ne part-il vraiment plus ?** La réponse est oui, et elle est *vérifiée* plutôt
qu'affirmée — `voix/test_micro_coupe.py` pousse dix secondes d'audio micro coupé et compte zéro
trame sortie.

La chaîne compte cinq maillons, et un seul suffirait à tout laisser passer : `appliquer_micro` →
`set_audio_enabled(False)` → `on_detached()` → `ConsoleAudioInput._attached = False` →
`push_frame` jette la trame. Le test vérifie aussi que la coupure n'est pas un **héritage
vide** : `TcpAudioInput`, l'autre mode console (celui de `lk agent`), n'implémente ni
`on_attached` ni `on_detached` — la méthode de base est alors sans effet et couper le micro ne
couperait plus rien. Si ce test devient rouge après une mise à jour de LiveKit, c'est que
couper le micro ne coupe plus la dépense.

**Micro ouvert, en revanche, tout part — en continu.** `AgentActivity.push_audio` transmet
chaque trame sans aucun filtre VAD ; le seul remplacement prévu est du silence pendant l'écho
du haut-parleur. C'est la conception du streaming, pas un défaut : la reconnaissance a besoin
d'un flux continu pour garder son contexte. Mais la conséquence se paie — **chaque seconde de
micro ouvert est facturée, qu'on parle ou non**, et une vidéo qui parle en fond est transcrite.

C'est pourquoi le compteur mesure le *temps micro ouvert* : c'est exactement ce qui coûte.

**La veille** (`VOIX_MICRO_VEILLE`, 300 s) coupe le micro après cinq minutes sans **aucune**
parole détectée, l'annonce, et nomme le chemin du retour. Parler remet le compteur à zéro, donc
réfléchir à voix haute avec des pauses de trente secondes ne déclenche rien. Elle vise le seul
cas où l'on perd vraiment des heures : s'être levé en oubliant de couper.

### Combien il reste, sur chaque palier

Aucun fournisseur ne dit combien il reste sans aller voir sa console. Le jour où le quota
Azure s'est vidé, la transcription est devenue muette et rien ne disait pourquoi : vingt
minutes de diagnostic pour un compteur arrivé à zéro.

La pastille du moteur affiche donc au survol ce qu'il reste, et le panneau montre une jauge
par moteur. On compte le **temps micro ouvert** — c'est ce que facturent les fournisseurs de
temps réel — imputé au moteur actif, redécoupé à chaque bascule pour que le temps consommé par
Azure avant sa chute ne soit pas facturé à celui qui prend le relais. Le local n'est jamais
compté : il ne coûte rien.

**Deux natures d'information, et la page les distingue.** « il reste ~7 h 12 » est une
**estimation locale** : elle ignore ce qui a été consommé depuis une autre machine, un autre
outil, ou avant l'installation du compteur. « épuisé — constaté » est un **fait** : le
fournisseur a refusé pour cause de quota, et le motif du refus est affiché. Le constat prime
toujours sur l'estimation, il est daté, et un quota mensuel redevient crédible le mois suivant
tout seul.

C'est délibéré : un compteur parti de zéro annonçait « 5 h restantes » sur un palier vide
depuis des semaines. Un chiffre faux et rassurant est pire qu'aucun chiffre.

Un moteur sans clé est retiré de la chaîne, pas une cause d'échec. Ajoute une clé, il entre
à sa place ; enlève-la, il sort.

**Le vocabulaire du projet survit à chaque bascule.** Chaque fournisseur a son propre nom pour
le biais lexical — `additional_vocab`, `custom_vocabulary`, `keyterms_prompt`, `keyterm`,
`phrase_list`, `prompt` — et `moteurs_stt.construire()` est le seul endroit qui connaît cette
diversité. Sans ce biais, un sigle maison redevient « kubedka » au pire moment.

### Le voir, et le changer

L'en-tête porte une pastille qui nomme **le moteur qui transcrit en ce moment** — la première
question qu'on se pose quand une transcription est mauvaise. Elle passe en orange quand la
chaîne s'est replié sur un moteur de secours, et son infobulle dit pourquoi.

Un clic ouvre la liste : chaque moteur avec son palier gratuit, son rang dans la chaîne, et
s'il lui manque une clé. `Speechmatics en tête` le place devant **sans jeter les autres**, qui
gardent leur ordre derrière.

Le choix est **enregistré** dans `~/.config/claude-talk/stt.json` et vaut **au prochain
lancement** : `AgentSession.stt` est en lecture seule, le moteur ne peut pas changer en cours
de session. Le panneau le dit, plutôt que de laisser croire à un effet immédiat. `VOIX_STT`
posé dans l'environnement gagne sur ce choix, et le panneau le signale aussi.

### Texte en direct, ou texte à la fin

Tous les moteurs ne se valent pas sur ce point, et c'est **le** critère de confort :

| | |
|---|---|
| **avec direct** | Speechmatics, Gladia, Azure, AssemblyAI, Deepgram — le texte s'écrit pendant que tu parles |
| **sans direct** | Groq, local — le texte n'arrive **qu'à la fin** de la phrase |

Sans direct, trois symptômes apparaissent, et ils ont tous la même cause :

- rien ne s'écrit pendant que tu parles ;
- le texte apparaît quatre à sept secondes plus tard, sans que rien n'ait bougé entre-temps ;
- **`retenir` n'a rien à relire** au moment de décider, puisque le texte n'est pas encore là.

Le local *est* un flux (`streaming=True`) mais **sans résultats intermédiaires**
(`interim_results=False`) — c'est cette nuance qui rendait le comportement incompréhensible.

Trois choses le rendent maintenant lisible : la pastille du moteur affiche **`· sans direct`**
avec la conséquence en infobulle, une pastille **`transcription (fin de phrase)`** s'allume
pendant l'attente — sinon la page semble figée puis du texte apparaît sans raison — et le
lancement publie un avertissement qui dit quoi faire : une clé Speechmatics ou Gladia,
gratuites et renouvelées, rétablit l'écriture en direct.

### Le banc d'essai

Les éditeurs publient tous des bancs où ils gagnent. Ce qui décide ici n'est pas un taux
d'erreur moyen sur de l'anglais lu, c'est la performance **sur ton français technique** :

```sh
../.venv/bin/python voix/banc_stt.py                   # trois phrases de référence
../.venv/bin/python voix/banc_stt.py ma-voix.wav        # ta voix — ce qui compte vraiment
../.venv/bin/python voix/banc_stt.py --moteurs gladia,speechmatics
```

Il mesure le texte rendu mot pour mot, le **WER** (distance de Levenshtein sur les mots) et la
latence, puis propose la ligne `VOIX_STT` correspondant au classement.

Deux détails qui font la différence entre un banc utile et un banc trompeur :

- **Une seconde de silence est ajoutée à la fin.** Sans elle le VAD ne voit jamais de fin de
  parole, aucun segment ne se ferme, et le moteur rend une chaîne vide en 0,2 s — ce qui se lit
  comme « il n'a rien compris » alors qu'on ne lui avait rien demandé.
- **Un moteur qui ne répond pas est déclaré inutilisable, pas mauvais.** Un quota épuisé ferme
  le flux sans transcription et sans exception ; noter 100 % d'erreur accuserait la qualité
  pour un problème de crédit. Mesuré sur Azure, dont le palier F0 était épuisé.

## Quand Azure lâche

Le palier gratuit F0 donne **5 h de transcription par mois**, et une fois épuisées Azure
répond `400 Quota exceeded` sur **chaque** requête. C'est arrivé en pleine session : une
erreur toutes les quinze secondes dans le tableau, plus rien d'entendu, et aucun filet.

La chaîne est maintenant à trois niveaux, assemblée par `config.chaine_stt()` — une seule
fonction décide, et l'agent comme le panneau de démarrage la lisent, pour que le tableau ne
puisse pas afficher une configuration pendant que l'agent tourne sur une autre :

```
azure → deepgram → local
```

L'ordre n'est pas arbitraire. **Azure et Deepgram sont deux pairs** : les deux font du vrai
streaming avec résultats intermédiaires, autour de 300 ms, donc la bascule de l'un à l'autre
ne s'entend pas. Deepgram `nova-3` accepte le `keyterm prompting`, l'équivalent exact de la
`phrase_list` d'Azure — le vocabulaire du projet survit donc à la bascule, et ton sigle ne
redevient pas « kubedka » juste parce qu'Azure a manqué de crédit.

**Le moteur local est en dernier**, parce que lui s'entend : 4 à 5 s par phrase. Il reste
dans la chaîne pour le jour où les deux services sont coupés ensemble — lent vaut
infiniment mieux que sourd. Une clé absente retire simplement son moteur de la chaîne au
lieu de la faire échouer au premier mot.

Deux autres corrections :

- **Les bascules s'annoncent.** `FallbackAdapter` émet `stt_availability_changed` : le
  tableau dit quel moteur est tombé et lequel prend le relais. Il retente aussi en arrière-
  plan, donc au renouvellement du quota mensuel Azure reprend sa place tout seul.
- **Les erreurs sont résumées une fois.** Le vrai message ne se perd plus dans la répétition,
  et il nomme le suivant réel dans la chaîne, pas un repli supposé.

Le modèle local est **préchargé en tâche de fond** au démarrage, sinon la première phrase
après la bascule paierait aussi les 3 à 5 s de chargement.

Ce que le local vaut, mesuré sur ce portable (i5-1335U, sans GPU, int8) :

| modèle | 2 s d'audio | qualité |
|---|---|---|
| `base` | 1,5-1,9 s | moyenne — perd des mots |
| **`small`** (défaut) | 4,2-4,9 s | correcte, garde `config.py` et les sigles du projet |

C'est plus lent qu'Azure et il faut l'assumer. En échange : aucun quota, aucune facture, et
**l'audio ne quitte pas la machine** — ce qui pour du code d'entreprise n'est pas un détail.
Le vocabulaire de `config.PHRASE_LIST` est passé au modèle en `initial_prompt`, l'équivalent
de la phrase list d'Azure.

Note : les quotas STT et TTS sont **séparés**. Azure a continué à parler alors qu'il
n'entendait plus rien.

### La panne qui ne se signale pas : l'oreille qui s'arrête en silence

Le repli ci-dessus rattrape les moteurs qui **échouent**. Il ne rattrape pas ceux qui
s'arrêtent **proprement** — et c'est la panne qu'on vivait réellement : jamais au démarrage,
toujours en milieu de session, après être parti et revenu. Le micro est ouvert, la page dit
« j'écoute », on parle une minute, et rien n'arrive. Il faut relancer l'application.

La cause est dans la boucle de reconnaissance de LiveKit (`_STTPipeline._stt_pump`), et elle
est silencieuse par construction :

```python
except APIError:
    ...   # recréer le flux après une pause
# node ended without error (audio input closed): stop
return
```

Une panne qui se signale est rattrapée ; une fin propre arrête la pompe **pour toujours**. Or
une fin propre arrive sans que rien ne soit cassé : un fournisseur ferme sa WebSocket après
une période sans audio — c'est-à-dire exactement pendant qu'on code en silence, micro coupé
par la veille — et le `FallbackAdapter` lui-même sort de `_run` par un `return` dès que son
flux principal se termine sans exception. Aucune erreur, aucun événement, une session en
parfaite santé apparente : la pompe est morte, les trames continuent d'être poussées dans un
canal que plus personne ne lit.

`sentinelle.py` veille donc sur l'oreille elle-même, avec **deux contrôles**, parce qu'aucun
des deux seul ne suffit :

- **L'état de la pompe**, lu directement, toutes les 2 s. C'est le contrôle préventif : il
  voit la panne *avant* qu'on ait parlé pour rien. Il touche à des attributs privés de
  LiveKit — assumé, et c'est pourquoi une structure interne illisible vaut « pas de panne
  constatée » plutôt qu'une exception.
- **La parole sans transcription.** Le détecteur d'activité vocale tourne **en local** : il
  ne dépend d'aucun réseau, d'aucun quota, d'aucune clé. Quand il dit « quelqu'un a parlé » et
  qu'aucun texte n'arrive en 20 s — le double de ce que met le moteur le plus lent de la
  chaîne — le constat est sans appel, quelle qu'en soit la cause. C'est le filet qui rattrape
  les pannes qu'on n'a pas prévues.

Réparer veut dire recréer la reconnaissance sur la session vivante : le repli rouvre un flux
en réessayant **tous** les moteurs, y compris ceux qu'il avait marqués tombés. C'est
l'équivalent exact de relancer l'application, sans la relancer.

Et ça se **dit**, à l'écran et à voix haute — au moment où ça arrive, on parle, donc on ne
regarde pas l'écran. Une réparation muette ferait croire qu'il n'y avait rien à corriger ; la
seule chose pire que de parler dans le vide, c'est de ne pas savoir qu'on vient de le faire.
Deux réparations ne se suivent pas à moins de 15 s : si la première n'a pas suffi, marteler
n'empilerait que des flux à moitié ouverts chez le fournisseur. Et si la réparation échoue,
c'est dit aussi — c'est le seul cas où relancer l'application reste nécessaire, et le savoir
vaut mieux que d'insister au micro.

`test_sentinelle.py` commence par **lire la source de LiveKit installée** pour prouver que la
ligne fautive est bien là. Si une version future la corrige, le test devient rouge — et ce
sera une bonne nouvelle : il faudra alors se demander si la sentinelle sert encore, plutôt que
de la garder par habitude.

### La socket qui dit « ouverte » en étant morte

Même histoire côté page, par l'autre bout. Les trois protections du vocal — refuser d'ouvrir
le micro sans liaison, interrompre si elle tombe pendant qu'on parle, garder ce qui a été dit
— s'appuyaient toutes sur `socket.readyState`. Or **`readyState` ment** : un téléphone qui se
verrouille, un portable en veille, un réseau qui bascule, et la socket est morte pendant que
le navigateur affiche toujours `OPEN`, parfois des minutes. On ouvrait donc le micro dans
exactement la situation que ces protections devaient couvrir.

Deux corrections, et aucune ne demande de faire confiance au navigateur :

- `perimee()` — plus de pouls depuis 70 s — entre dans la définition de « liaison vivante ».
  Le pouls vient du serveur toutes les 25 s : son absence est un **fait**, pas une croyance.
- On **pose la question** au serveur à l'ouverture du micro, puis toutes les 5 s pendant
  qu'on parle. Une réponse ne ment pas. Une socket qui meurt en cours d'enregistrement est
  donc vue en secondes — et non après coup, l'enregistrement fini et la phrase perdue.

## Ce qui reste à faire

- **Chemin 100 % local** (`VOIX_STT=local`, `VOIX_TTS=local`) : `faster-whisper` pour le
  français, et des voix Piper `fr_FR-*` pour la synthèse — à télécharger depuis
  [le dépôt de Piper](https://github.com/rhasspy/piper/blob/master/VOICES.md), elles ne sont
  pas dans ce dépôt (268 Mo). Nécessaire dès qu'on parle d'un code qui ne doit pas partir
  chez un tiers.
- **Jamais testé avec un vrai micro** : tout ce qui précède est validé en texte et en
  headless. La première session au micro reste à faire, et c'est là que se jugera la
  qualité réelle de l'AEC sur les haut-parleurs de ce portable.
- **Rotation des clés Azure et ElevenLabs** : elles ont vécu en clair dans `tts.7z`. L'archive
  est exclue de git, mais elle est toujours sur le disque.
- **Azure S0** : le palier F0 plafonne la transcription à 5 h/mois. Passer en S0 lève le mur
  (~2,50 $/mois à cet usage) mais fait aussi payer le TTS, gratuit jusqu'à 500 k caractères en
  F0 — soit une dizaine de dollars par mois, plus que le STT. D'où la priorité de Piper.
- **Fichiers non suivis par git** : `voix/journal.py`, `voix/intentions.py`,
  `voix/stt_local.py`, `voix/assistant.py` et les tests. Le dépôt est incomplet sans eux.

- Suivre la dépréciation du mode console de LiveKit (migration vers `lk agent console`).
