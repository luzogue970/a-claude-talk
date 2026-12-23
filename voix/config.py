"""Resolved paths, credentials and vocabulary. Nothing here is hardcoded to a machine."""

import glob
import os
import shutil
from datetime import datetime
from pathlib import Path

import reglages

ROOT = Path(__file__).resolve().parent.parent
SECRETS = Path.home() / ".config" / "claude-talk" / "secrets.env"


def _load_secrets():
    """Secrets live outside the repo, so a clone can never carry a key.

    Le prefixe `export` est accepte, et ce n'est pas de la complaisance. Le fichier s'appelle
    `.env`, il ressemble a un script, et tous les exemples du web ecrivent `export CLE=...` :
    l'ajouter dans ce format est le geste naturel. Sans cette tolerance, `partition("=")`
    fabriquait une variable nommee « export ASSEMBLYAI_API_KEY » — la cle etait donc PRESENTE
    dans le fichier et le moteur affichait « pas de cle ». Une clef ignoree en silence est le
    pire des echecs : on la cherche partout sauf la ou elle est.

    Vecu exactement ainsi, et ma verification l'avait masque : j'avais teste en chargeant le
    fichier avec `source` en bash, qui comprend `export`, au lieu de passer par ce parseur.
    Verifier autrement que l'application ne verifie rien du tout.
    """
    if not SECRETS.is_file():
        return
    for line in SECRETS.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


_load_secrets()

# Les reglages generaux, poses APRES les secrets et AVANT la premiere lecture d'environnement
# de ce module — tout ce qui suit s'en sert. `setdefault` des deux cotes, donc une variable
# deja presente gagne : le fichier est un DEFAUT partage, pas une consigne.
reglages.appliquer()


def claude_binary():
    """The CLI is not on PATH on every machine: the VS Code extension ships its own,
    and the SDK wheel bundles one. Prefer PATH, then the newest extension build."""
    found = shutil.which("claude")
    if found:
        return found
    builds = sorted(glob.glob(str(
        Path.home() / ".vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude"
    )))
    return builds[-1] if builds else None


# --- audio -------------------------------------------------------------------
# The design assumes headphones: with them there is no echo, so the microphone can
# stay open and barge-in works. On speakers the agent hears itself and interrupts
# itself, which is exactly the failure the old gating tried to paper over.
# Pas de choix de peripherique ici, et c'est delibere : ces deux constantes existaient, etaient
# lues depuis l'environnement, et n'etaient utilisees NULLE PART. Le README les documentait
# pourtant comme reglables — poser VOIX_INPUT_DEVICE ne faisait donc rien du tout, en silence.
# Une option documentee qui n'agit pas est pire qu'une option absente : on croit avoir regle
# le probleme et on cherche ailleurs.
#
# Le mode console de LiveKit sait choisir un peripherique (set_microphone_enabled accepte un
# `device`), donc c'est cablable — mais ça demande d'aller dans ses internes, et l'entree audio
# est precisement le chemin qu'on a certifie : micro coupe, plus un octet ne part. On ne le
# fragilise pas pour une option qui n'a jamais ete demandee. En attendant, le peripherique est
# celui du systeme, qui se change dans les reglages du systeme.

# --- moteurs -----------------------------------------------------------------
# auto = la chaine complete : Azure, puis Deepgram, puis le moteur local. C'est le defaut
# depuis qu'Azure a rendu « 400 Quota exceeded » en pleine session sans qu'aucun filet
# existe.
#
# L'ordre n'est pas arbitraire. Azure et Deepgram sont deux pairs — les deux font du vrai
# streaming avec resultats intermediaires, autour de 300 ms — donc la bascule de l'un a
# l'autre ne se sent pas a l'oreille. Le moteur local est en dernier parce que lui se sent :
# 4 a 5 s par phrase. Il reste dans la chaine parce qu'un jour les deux services seront
# coupes en meme temps, et ce jour-la « lent » vaut infiniment mieux que « sourd ».
STT_ENGINE = os.environ.get("VOIX_STT", "auto")   # auto | azure | deepgram | local
# small : correct en francais, ~4 s pour 2 s d'audio sur ce CPU. base : ~1,7 s, moins fiable.
STT_LOCAL_MODELE = os.environ.get("VOIX_STT_LOCAL_MODELE", "small")
STT_LOCAL_THREADS = int(os.environ.get("VOIX_STT_LOCAL_THREADS", "8"))
TTS_ENGINE = os.environ.get("VOIX_TTS", "azure")      # azure | local
LANGUAGE = os.environ.get("VOIX_LANGUAGE", "fr-FR")
AZURE_KEY = os.environ.get("AZURE_SPEECH_KEY", "")
AZURE_REGION = os.environ.get("AZURE_SPEECH_REGION", "francecentral")
AZURE_VOICE = os.environ.get("AZURE_SPEECH_VOICE", "fr-FR-DeniseNeural")

# Deepgram : le repli de meme calibre qu'Azure. nova-3 fait du francais en streaming avec
# resultats intermediaires, et accepte le « keyterm prompting » — l'equivalent exact de la
# phrase_list d'Azure, donc le vocabulaire du projet survit a la bascule.
DEEPGRAM_KEY = os.environ.get("DEEPGRAM_API_KEY", "")
DEEPGRAM_MODELE = os.environ.get("VOIX_DEEPGRAM_MODELE", "nova-3")
# Le biais de vocabulaire est officiellement documente en anglais chez Deepgram. Le plugin
# l'accepte en francais sans broncher, mais si le service le refusait un jour, ce drapeau
# permet de le couper sans toucher au code : le repli doit rester debout, meme diminue.
DEEPGRAM_KEYTERM = os.environ.get("VOIX_DEEPGRAM_KEYTERM", "1") not in ("0", "non", "false")

# --- Claude ------------------------------------------------------------------
def _plafond(nom: str, conversion):
    """Un plafond de travail, ou None s'il n'y en a pas.

    Vides par defaut, et c'est deliberе : le CLI n'impose AUCUNE limite de tours quand on ne
    lui en donne pas, donc en fixer une ici ne ferait qu'ajouter une coupure la ou il n'y en
    avait pas. Ils existent pour le cas inverse — quand on VEUT une borne, mieux vaut qu'elle
    soit connue, annoncee a voix haute quand elle tombe, et reglable, qu'un arret opaque.
    """
    brut = (os.environ.get(nom) or "").strip()
    if not brut:
        return None
    try:
        valeur = conversion(brut)
    except ValueError:
        return None
    return valeur if valeur > 0 else None


MAX_TOURS = _plafond("VOIX_MAX_TOURS", int)
MAX_DEPENSE = _plafond("VOIX_MAX_DEPENSE", float)

# La taille d'UN message du flux que le SDK accepte. Son défaut est d'un mégaoctet, et c'est
# ce chiffre-là qui coupait des conversations en plein travail :
#
#     Failed to decode JSON: JSON message exceeded maximum buffer size of 1048576 bytes
#
# Ce n'est pas une erreur de format, c'est un plafond. Le CLI écrit un message JSON par
# ligne, et le résultat d'un `Read` sur une image EST l'image — en base64, dans la ligne.
# Une photo de téléphone de 3 Mo en fait 4 une fois encodée : quatre fois le plafond, et le
# flux lève au milieu du tour. La liaison tombe, le tour est perdu, et rien dans le message
# ne laisse deviner qu'il s'agit d'une image trop grosse.
#
# 64 Mo n'est pas un chiffre rond pris au hasard : notre propre route d'envoi de photo
# plafonne à 25 Mo, et le base64 gonfle d'un tiers — soit 34 Mo pour la plus grosse image
# qu'on accepte, avec de la marge pour ce qui l'accompagne. La mémoire n'est prise que
# lorsqu'un tel message arrive vraiment ; le reste du temps, ce plafond ne coûte rien.
MAX_TAMPON = int(os.environ.get("VOIX_MAX_TAMPON") or 64 * 1024 * 1024)

# Switchable at runtime, by voice or from the page. Effort is fixed for the session (the SDK
# exposes set_model but no set_effort), so a lighter model is the lever for a quick answer.
# L'ordre de ce dictionnaire EST celui du menu deroulant de la page : le defaut n'est pas le
# premier de la liste mais WORKER_MODEL, publie a part comme « actuel ». Ajouter un modele ici
# suffit donc a le rendre choisissable a la voix comme a la souris, sans toucher au front.
MODELES = {
    "opus": ("claude-opus-5-6", "Opus 5.6 — le plus capable"),
    "fable": ("claude-fable-5-2", "Fable 5.2 — en crédits hors forfait"),
    "sonnet": ("claude-sonnet-5-6", "Sonnet 5.6 — le routinier"),
    "haiku": ("claude-haiku-5-5", "Haiku 5.5 — le plus rapide"),
}

# Les identifiants qu'on a ranges AVANT, et qui trainent encore dans
# `~/.config/claude-talk/reglages.json` ou dans un `VOIX_WORKER_MODEL` pose a la main. Sans
# cette table, une bascule de generation transforme un reglage valide en modele inconnu :
# `cle_du_modele` rendrait la chaine telle quelle, `changer_modele` ne la trouverait pas
# dans MODELES et renverrait "" — un selecteur qui ne fait rien, sans un mot pour le dire.
# On ne les PROPOSE plus, on se contente de les comprendre.
ANCIENS_MODELES = {
    "claude-opus-5": "opus", "claude-opus-5-5": "opus",
    "claude-fable-5": "fable", "claude-fable-5-1": "fable",
    "claude-sonnet-5": "sonnet", "claude-sonnet-5-5": "sonnet",
    "claude-haiku-4-5": "haiku", "claude-haiku-4-5-20251001": "haiku",
}

# Et on le traduit TOUT DE SUITE, une fois pour toutes. Comprendre l'ancien nom ne suffisait
# pas : le worker garde `_modele_base = WORKER_MODEL` et compare l'identifiant demande a cette
# chaine-la. Avec « claude-opus-5 » en base, redemander Opus posait un modele different de la
# base — donc un changement TEMPORAIRE, rendu a la fin du tour, pour un modele ou l'on etait
# deja. On range le nom d'aujourd'hui des l'import : plus rien en aval n'a a y penser.
def _modele_range(nom: str) -> str:
    return MODELES.get(ANCIENS_MODELES.get(nom, ""), (nom, ""))[0]


WORKER_MODEL = _modele_range(os.environ.get("VOIX_WORKER_MODEL", "claude-opus-5-6"))


def cle_de_effort(niveau: str) -> str:
    return niveau if niveau in EFFORTS else WORKER_EFFORT


def cle_du_modele(nom: str) -> str:
    for cle, (identifiant, _) in MODELES.items():
        if identifiant == nom:
            return cle
    return ANCIENS_MODELES.get(nom, nom)


# Le modele et l'effort COURANTS, sous la forme que la page et le tableau de bord lisent.
#
# Ils vivaient en deux copies : une liste construite a la main au demarrage dans agent.py, et
# rien du tout ensuite. Changer de modele en cours de route publiait un evenement « modele »
# que la page ecoutait au vol, mais qui n'etait pas un ETAT : il n'etait pas rejoue a la
# reconnexion. Une page rechargee au milieu d'une session affichait donc le modele du
# DEMARRAGE, et un superviseur exterieur n'avait aucun moyen de connaitre le vrai.
#
# D'ou ces deux fonctions : un seul endroit qui dit la forme, appele au demarrage comme a
# chaque changement.
# `defaut` : le reglage avec lequel la session a demarre, celui vers lequel elle revient
# d'elle-meme. Il est publie a cote de `actuel` pour que la page puisse dire « ce n'est pas
# le reglage habituel » SANS avoir a le deviner. Elle le devinait : elle retenait le premier
# modele qu'elle voyait — faux des qu'on rechargeait la page apres un changement, et c'est
# justement le moment ou l'ecart compte. Un champ qu'on ne publie pas devient un champ que
# quelqu'un d'autre reconstruit mal.
def etat_modeles(actuel: str) -> dict:
    return {"liste": [{"cle": k, "libelle": l} for k, (_, l) in MODELES.items()],
            "actuel": cle_du_modele(actuel), "defaut": cle_du_modele(WORKER_MODEL)}


def etat_efforts(actuel: str) -> dict:
    return {"liste": [{"cle": k, "libelle": l} for k, (_, l) in EFFORTS.items()],
            "actuel": actuel if actuel in EFFORTS else WORKER_EFFORT,
            "defaut": WORKER_EFFORT}
# Les cinq niveaux d'effort du SDK, verifies dans le type de ClaudeAgentOptions :
# Literal['low', 'medium', 'high', 'xhigh', 'max']. Il n'y en a pas d'autre.
#
# « ultracode » est le sixieme d'ici, et il n'est PAS un niveau d'effort : c'est un mode, que
# le CLI definit lui-meme comme « xhigh + dynamic workflow orchestration ». D'ou la premiere
# colonne — elle porte ce qu'on envoie au SDK, et pour ultracode c'est xhigh. Elle existait
# deja, en doublon de la cle sur les cinq autres ; elle sert enfin a quelque chose.
#
# Le ranger parmi les niveaux d'effort n'est pas un raccourci : c'est ce que fait le CLI, dont
# le selecteur d'effort ajoute « ultracode » au bout de la liste. Le gain est concret — la voix,
# le menu de la page et VOIX_WORKER_EFFORT au lancement y accedent sans qu'une seule ligne soit
# ecrite pour ca, puisque tous les trois lisent ce dictionnaire.
#
# Piege a connaitre : le client n'expose PAS de set_effort (il n'a que set_model et
# set_permission_mode). Changer de niveau impose donc de reconstruire le client en reprenant
# la session — voir Worker.changer_effort.
EFFORTS = {
    "low": ("low", "minimal — réponse immédiate"),
    "medium": ("medium", "moyen — équilibré"),
    "high": ("high", "élevé"),
    "xhigh": ("xhigh", "très élevé — défaut"),
    "max": ("max", "maximum — le plus fouillé, le plus lent"),
    "ultracode": ("xhigh", "ultracode — xhigh et plusieurs agents en parallèle"),
}
# Jamais par defaut, et ce n'est pas de la prudence de principe : un tour ultracode lance des
# agents en parallele et peut couter dix fois un tour normal. Ça se demande.
ULTRACODE = "ultracode"
# « medium » au demarrage, et non plus « xhigh ». Un niveau fige haut pour toute une session
# depense sur « corrige la faute de frappe » les jetons qui manqueront a « diagnostique ce
# bug ». L'effort s'ajuste desormais a chaque demande (voir complexite.py) ; cette valeur
# n'est que le point de depart, celui du premier message.
WORKER_EFFORT = os.environ.get("VOIX_WORKER_EFFORT", "medium")

# Regler l'effort a la main et s'y tenir. L'ajustement automatique rend la main des qu'on
# choisit un niveau soi-meme — c'est un choix, il doit tenir — mais on peut aussi le couper
# une fois pour toutes.
EFFORT_AUTO = os.environ.get("VOIX_EFFORT_AUTO", "1") not in ("0", "non", "false")

# Au-dessus de ce poids de conversation, l'effort ne s'ajuste plus tout seul.
#
# Mesure directe du 8 octobre 2026, meme session reprise, conversation de 45 000 jetons :
# un tour ordinaire relit 45 365 jetons en cache et n'en reecrit que 57 ; le tour qui suit
# une bascule d'effort relit ZERO et en reecrit 45 822. Une bascule detruit donc le cache
# en entier — ce que le code affirmait pourtant preserver.
#
# L'arithmetique qui en decoule : l'ecriture de cache coute vingt fois sa lecture, donc une
# bascule equivaut a vingt allers-retours de relecture du contexte. Et ce que l'effort fait
# baisser — la sortie — ne pese que 5 % de la facture. Simule sur les vraies demandes de
# cette machine, 40 % des tours changeaient de niveau : une bascule tous les deux tours et
# demi, jamais amortie.
#
# 25 000 jetons : en dessous, une bascule coute quelques centimes et l'ajustement garde tout
# son sens — c'est le debut d'une conversation, la ou le choix du niveau compte le plus et ou
# il tient ensuite longtemps. Au-dessus, elle coute plus qu'elle ne rapportera.
EFFORT_AUTO_MAX_CONTEXTE = int(os.environ.get("VOIX_EFFORT_AUTO_MAX") or 25_000)


def effort_sdk(niveau: str) -> str:
    """Ce qu'on envoie au SDK pour ce niveau — « ultracode » n'existe pas de son cote.

    Le detour par cette fonction plutot que par la cle directement evite le piege inverse :
    stocker « xhigh » comme niveau courant ferait disparaitre l'information qu'on est en
    ultracode, et la page comme la voix afficheraient « très élevé » sur une session qui
    orchestre des agents."""
    return EFFORTS.get(niveau, (niveau, ""))[0]


def est_ultracode(niveau: str) -> bool:
    return niveau == ULTRACODE


# Les modeles qui ne se paient PAS dans la fenetre du forfait mais en credits achetes. Un
# pourcentage de fenetre qui ne bouge pas ne veut alors pas dire « ca ne coute rien » : ca
# veut dire que la depense est ailleurs, et que rien ne la plafonne.
MODELES_HORS_FORFAIT = ("fable",)


def refus_du_couple(cle_modele: str, niveau_effort: str) -> str:
    """Pourquoi ce modele et cet effort ne vont pas ensemble — "" quand ils vont.

    Un seul couple est refuse, et il l'est pour une raison arithmetique, pas par prudence :
    Fable se paie en credits hors forfait, ultracode lance plusieurs agents sur le MEME tour,
    et multiplier une depense que le forfait ne plafonne pas est le seul moyen connu de vider
    un compte en une poignee de tours. Aucune tache n'exige ce couple : xhigh donne le meme
    niveau d'effort au SDK, sans les agents en parallele.

    Fonction pure, donc la regle se teste sans session ni reseau — et elle vit ici plutot que
    dans chacune des trois portes (la voix, la page, le tableau de bord) qui la consultent.
    """
    if cle_de_modele_hors_forfait(cle_modele) and est_ultracode(niveau_effort):
        return ("Fable en ultracode, non : Fable se paie en crédits hors forfait et "
                "ultracode lance plusieurs agents sur le même tour. L'un ou l'autre.")
    return ""


def cle_de_modele_hors_forfait(nom: str) -> bool:
    """Accepte la cle courte comme l'identifiant complet : les reglages generaux stockent
    « claude-fable-5-1 », la voix dit « fable », et les deux doivent buter sur la meme regle."""
    return cle_du_modele(str(nom or "")) in MODELES_HORS_FORFAIT

# Le couple refuse peut arriver par l'environnement ou par les reglages generaux, sans que
# personne l'ait choisi d'un seul geste — c'est meme le cas le plus probable : on pose Fable
# un jour, ultracode un autre. On redescend alors l'effort a xhigh plutot que de refuser de
# demarrer : une session qui ne s'ouvre pas coute plus cher qu'une session un cran moins
# ambitieuse, et xhigh est exactement ce qu'ultracode envoie au SDK.
if refus_du_couple(cle_du_modele(WORKER_MODEL), WORKER_EFFORT):
    WORKER_EFFORT = "xhigh"
SPEAKER_MODEL = os.environ.get("VOIX_SPEAKER_MODEL", "claude-haiku-5-5")
WORKDIR = os.environ.get("VOIX_WORKDIR", os.getcwd())

# Measured on this machine, writing a file in the project vs a shell command writing
# outside it:
#   default            demande tout
#   auto / dontAsk     REFUSENT l'ecriture — inutilisables ici
#   acceptEdits        ecrit dans le projet sans demander, bloque hors projet
#   bypassPermissions  tout passe, y compris un shell hors projet            <- defaut
# bypassPermissions means the spoken "je le fais ?" never happens: the dashboard is the only
# control point left, which is why the startup panel spells the mode out and the header
# carries a badge for it.
PERMISSION = os.environ.get("VOIX_PERMISSION", "bypassPermissions")

# Les cles des moteurs de reconnaissance ajoutes apres Azure et Deepgram. Elles vivent dans
# ~/.config/claude-talk/secrets.env, jamais dans le depot. Une cle absente n'est pas une
# erreur : moteurs_stt.chaine() retire simplement le moteur de la chaine.
SONIOX_KEY = os.environ.get("SONIOX_API_KEY", "")
# Google fait exception : ce n'est pas une cle mais le CHEMIN d'un fichier JSON de compte de
# service. C'est la variable standard du SDK Google, d'ou son nom conserve tel quel.
GOOGLE_CREDENTIALS = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "")

# --- ecoute et interruption --------------------------------------------------
# Read by agent.py and shown in the startup panel, so what the page displays is the value
# actually in force rather than a copy that drifts.
INTERRUPT_MIN_DUREE = float(os.environ.get("VOIX_INTERRUPT_DUREE", "0.6"))
INTERRUPT_MIN_MOTS = int(os.environ.get("VOIX_INTERRUPT_MOTS", "2"))
FAUX_INTERRUPT_S = float(os.environ.get("VOIX_FAUX_INTERRUPT", "2.0"))
DETECTEUR_TOUR = os.environ.get("VOIX_DETECTEUR", "v1-mini")

# Combien de silence il faut avant que la phrase soit consideree comme finie et envoyee.
#
# Le defaut de LiveKit est 0,3 s (mesure sur une AgentSession nue ; la doc annonce 0,5, le
# code applique 0,3 / 2,5), et c'est ce qui rendait la parole impossible a poser : une
# pause de deux secondes pour rassembler son idee comptait pour une fin de phrase, le tour
# partait, et la suite arrivait comme un SECOND message par-dessus le premier.
#
# Le mecanisme est binaire, verifie dans audio_recognition.py : le detecteur de fin de tour
# donne une probabilite, et si elle passe sous son seuil c'est ECOUTE_MAX qui s'applique au
# lieu d'ECOUTE_MIN. Autrement dit MIN est le plancher garanti, MAX le plafond quand le
# modele estime que la phrase n'est pas terminee.
#
# Le prix a payer est reel et assume : chaque phrase attend maintenant ECOUTE_MIN de silence
# avant de partir, y compris « stop ». Le bouton « envoyer » du tableau et le decompte
# existent pour ca — voir aussi le raccourci Entree.
ECOUTE_MIN = float(os.environ.get("VOIX_ECOUTE_MIN", "5.0"))
ECOUTE_MAX = float(os.environ.get("VOIX_ECOUTE_MAX", "0") or 0) or None

# Les delais proposes par le tableau. 3, 5 et 10 sont les reperes ; le reste est la pour
# pouvoir descendre plus court ou monter plus long sans toucher a la configuration.
ECOUTE_PALIERS = (2.0, 3.0, 5.0, 8.0, 10.0, 15.0, 20.0)

# Retenir automatiquement ce qui est dit PENDANT que Claude travaille.
#
# Sans ca, parler pendant une tache empile un second message : le worker l'accepte, repond
# « note, j'ajoute ca », et il part sans qu'on ait relu quoi que ce soit. Or c'est exactement
# le moment ou l'on parle pour reagir a ce qu'on voit passer — donc le moment ou une phrase
# mal transcrite ou mal formulee coute le plus cher.
#
# Ce qui continue de passer, delibérement : les ordres locaux (« arrete », « coupe le micro »)
# et les reponses a une demande de permission. Les parquer dans une boite serait absurde —
# ce sont des reactions, pas des taches a relire.
RETENIR_SI_OCCUPE = os.environ.get("VOIX_RETENIR_OCCUPE", "1") not in ("0", "non", "false")

# Qui decide qu'un tour est fini : nous, ou LiveKit.
#
# En automatique, LiveKit commet le tour quand son detecteur juge la phrase terminee, et la
# page affiche un compte a rebours *estime* a partir des memes reglages. Deux horloges pour
# une seule decision : quand elles divergent, on lit « encore 4 s » et le message est deja
# parti. C'est la cause de « la phase de retenir, des fois je ne peux pas la faire » — le
# bouton arrivait apres la decision, pas avant.
#
# En manuel, le VAD continue de signaler debut et fin de parole, mais LiveKit ne commet plus
# rien : l'agent arme une fenetre, publie sa fin exacte, et commet a l'echeance. Le decompte
# affiche EST celui qui decide. Et « retenir » n'a plus rien a rattraper — il suffit de ne
# pas commettre, ce qui est une non-action, donc infaillible.
#
# Ce qu'on perd : l'extension semantique du detecteur, qui allongeait l'attente quand la
# phrase sonnait inachevee. Le plancher genereux et la remise a zero des qu'on reparle
# couvrent le meme besoin, visiblement au lieu de silencieusement.
#
# Ce qu'on gagne en plus : un ordre local (« arrete », « coupe le micro ») part
# IMMEDIATEMENT au lieu d'attendre le silence complet. En automatique il patientait
# ECOUTE_MIN comme n'importe quelle phrase, ce qui est absurde pour un ordre d'arret.
TOUR_MANUEL = os.environ.get("VOIX_TOUR_MANUEL", "1") not in ("0", "non", "false")

# Couper le micro tout seul apres ce silence, en secondes. 0 desactive.
#
# Pourquoi ça existe : micro ouvert, l'audio part en CONTINU vers le moteur de
# reconnaissance. Verifie dans LiveKit — `AgentActivity.push_audio` transmet chaque trame sans
# aucun filtre, et le commentaire du code l'assume : le flux doit rester continu pour que la
# reconnaissance garde son contexte. Autrement dit on paie chaque seconde de micro ouvert,
# qu'on parle ou non. Une pause dejeuner micro ouvert coute une heure de quota.
#
# La veille ne se declenche que sur un silence REEL — aucune parole detectee, pas meme une
# video en fond. C'est precisement le cas « je me suis leve en oubliant de couper ». Elle ne
# coupera jamais pendant qu'on reflechit a voix haute, puisque parler la remet a zero.
#
# Cinq minutes : assez long pour ne jamais gener une pause de reflexion, assez court pour que
# l'oubli coute des minutes et non des heures.
MICRO_VEILLE_S = float(os.environ.get("VOIX_MICRO_VEILLE", "300"))

# Le plafond suit le plancher au lieu d'etre fixe. Sinon regler le plancher a 15 s le
# placerait au-dessus d'un plafond de 12 s, et la fenetre « phrase inachevee » deviendrait
# plus COURTE que la fenetre normale — un reglage qui se retourne contre celui qui le fait.
RAPPORT_ECOUTE_MAX = 2.5


def plafond_ecoute(plancher: float | None = None) -> float:
    """Le plafond correspondant a un plancher donne."""
    plancher = ECOUTE_MIN if plancher is None else plancher
    if ECOUTE_MAX:
        return max(ECOUTE_MAX, plancher + 2.0)   # valeur imposee, mais jamais incoherente
    return round(plancher * RAPPORT_ECOUTE_MAX, 1)

# --- assistant « Hey Claude » (processus separe) ------------------------------
# Un modele leger : ce sont des questions de culture generale, et l'objectif est une reponse
# en quelques secondes, pas une analyse.
EVEIL_MODELE = os.environ.get("VOIX_EVEIL_MODELE", "claude-haiku-4-5")
# Plafond quotidien en CENTIMES de depense Azure reelle, transcription ET synthese vocale.
# Un plafond en minutes ne couvrait que la transcription : les reponses lues a voix haute
# passaient a cote du compteur. Le plafond compte maintenant les deux.
# 27 centimes/jour = 100 EUR etales sur 365 jours. Le credit etudiant expire au bout de
# 12 mois et le solde non consomme est perdu : depenser MOINS que ca, c'est laisser bruler
# de l'argent. VOIX_EVEIL_PLAFOND_CENTIMES pour changer.
EVEIL_PLAFOND_CENTIMES = float(os.environ.get("VOIX_EVEIL_PLAFOND_CENTIMES", "27"))
# Tarifs Azure, en dollars. A verifier dans ton portail : le tarif synthese depend du type de
# voix (neurale standard vs HD/MAI), et je prends volontairement une valeur haute pour que le
# plafond protege plutot qu'il rassure.
TARIF_STT_H = float(os.environ.get("VOIX_TARIF_STT", "1.0"))        # $ / heure d'audio
# 16 $/M pour les voix neurales classiques, 22 $/M pour les Neural HD (baisse depuis 30 en
# mars 2026). fr-FR-Marc:MAI-Voice-2-Flash est d'une generation recente : on prend 22.
TARIF_TTS_M = float(os.environ.get("VOIX_TARIF_TTS", "22.0"))      # $ / million de caracteres

# --- credit Azure ------------------------------------------------------------
# Le credit etudiant expire 12 mois apres l'ouverture, solde non consomme perdu. La depense
# quotidienne optimale n'est donc pas « le moins possible » mais « le credit divise par les
# jours restants ». Renseigne la date de fin pour que vheycout calcule juste.
AZURE_CREDIT_EUR = float(os.environ.get("VOIX_CREDIT_EUR", "100"))
AZURE_CREDIT_FIN = os.environ.get("VOIX_CREDIT_FIN", "")           # AAAA-MM-JJ, optionnel
# RMS du monitor du sink au-dela duquel on considere que les haut-parleurs jouent. A regler
# avec `assistant.py --diag` : le silence n'est pas a zero sur toutes les machines.
EVEIL_SEUIL = float(os.environ.get("VOIX_EVEIL_SEUIL", "400"))
# Au-dela, ce n'est plus une phrase : on ne l'envoie pas.
EVEIL_MAX_S = float(os.environ.get("VOIX_EVEIL_MAX", "15"))
# Une conversation ouverte facture chaque tour. Sans silence prolonge, elle se ferme seule.
EVEIL_INACTIVITE_S = float(os.environ.get("VOIX_EVEIL_INACTIVITE", "90"))

# --- journal des conversations ------------------------------------------------
# Centralise ici, pas dans le projet travaille : une conversation parle souvent de plusieurs
# projets, et personne ne veut voir ces fichiers apparaitre dans son git.
JOURNAL_DIR = os.environ.get("VOIX_JOURNAL", str(ROOT / "conversations"))
# Identifiant de session Claude Code a reprendre, s'il y en a un.
REPRENDRE = os.environ.get("VOIX_REPRENDRE", "")

# Reprendre la derniere conversation de CE dossier, au lieu d'en ouvrir une nouvelle.
#
# Le defaut inverse coutait cher, et de façon invisible. Chaque lancement de `vv` ouvrait une
# session Claude Code neuve : meme projet, meme sujet, mais contexte reparti de zero. Sur
# cette machine, 23 lancements pour 5 conversations reelles — et il fallait penser a taper
# `vvreprendre <rang>` a chaque fois pour ne pas repartir a blanc. Oublier n'affichait aucun
# avertissement : la conversation demarrait simplement sans rien savoir de la precedente.
#
# Reprendre est le comportement qu'on veut par defaut : on revient dans un projet pour
# CONTINUER. Ouvrir une conversation neuve reste possible et explicite (VOIX_NOUVELLE=1, ou
# `vvneuf`), parce que c'est le cas rare — changer de sujet dans le meme dossier.
#
# La reprise ne se fait que sur une conversation du MEME dossier, qui a au moins un tour, et
# qu'aucun autre agent ne tient ouverte. Voir journal.derniere_conversation : chacune de ces
# trois conditions evite un degat precis.
REPRISE_AUTO = os.environ.get("VOIX_NOUVELLE", "") not in ("1", "oui", "true")

# --- tableau de bord ---------------------------------------------------------
UI_PORT = int(os.environ.get("VOIX_UI_PORT", "7788"))
UI_OUVRIR = os.environ.get("VOIX_UI_OUVRIR", "1") not in ("0", "", "non")


def _compte_claude() -> str:
    """Which Claude account pays for this: read from the credentials, secrets untouched."""
    chemin = Path.home() / ".claude" / ".credentials.json"
    if not chemin.is_file():
        return "inconnu"
    try:
        import json

        oauth = json.loads(chemin.read_text(encoding="utf-8")).get("claudeAiOauth", {})
        genre = oauth.get("subscriptionType", "?")
        palier = oauth.get("rateLimitTier", "")
        return f"{genre} ({palier})" if palier else str(genre)
    except Exception:
        return "illisible"


def resume() -> dict:
    """The effective configuration, for the dashboard's startup panel."""
    risque = PERMISSION == "bypassPermissions"
    return {
        # resume() n'est appelee qu'au demarrage : cette heure est donc bien celle du
        # lancement, et elle donne le point de depart auquel rapporter les heures du flux.
        "démarrage": datetime.now().strftime("%H:%M:%S le %d/%m"),
        "projet": WORKDIR,
        "travail": f"{WORKER_MODEL} · effort {WORKER_EFFORT}",
        "porte-parole": SPEAKER_MODEL,
        "permissions": PERMISSION + (
            " — rien ne sera demandé, y compris hors du projet" if risque else ""
        ),
        "compte Claude": _compte_claude(),
        # Rempli par l'agent : la chaine est decidee par moteurs_stt, qui importe ce module —
        # l'appeler ici creerait un cycle. Une valeur par defaut plutot qu'une ligne absente,
        # pour que le panneau reste complet meme si l'agent oubliait de la poser.
        "reconnaissance": f"{LANGUAGE} · {len(phrase_list())} termes biaisés",
        "synthèse": f"{TTS_ENGINE} · {AZURE_VOICE if TTS_ENGINE == 'azure' else 'piper'}",
        "dictée": (
            ("retenue dans la barre pendant que Claude travaille"
             if RETENIR_SI_OCCUPE else "envoyée même pendant une tâche")
            + " · le bouton « retenir » la retient tout le temps"
        ),
        "fin de tour": (
            f"{DETECTEUR_TOUR} (local) · envoi après {ECOUTE_MIN:g} s de silence, "
            f"jusqu'à {plafond_ecoute():g} s si la phrase semble inachevée "
            f"(réglable depuis le tableau)"
        ),
        "interruption": (
            f"vad · {INTERRUPT_MIN_DUREE}s et {INTERRUPT_MIN_MOTS} mots minimum · "
            f"reprise après {FAUX_INTERRUPT_S}s de faux positif"
        ),
        "écho": "AEC WebRTC du mode console (annulation + réduction de bruit)",
        "binaire claude": claude_binary() or "INTROUVABLE",
        "tableau": f"http://127.0.0.1:{UI_PORT}",
        "_alerte": "permissions désactivées" if risque else "",
    }

# --- vocabulaire -------------------------------------------------------------
# Azure fr-FR alone turns "un fichier point MD" into "un point MD" and a three-letter
# in-house acronym into
# "kubedka". A phrase list biases the acoustic layer; the project name and branch
# are appended at runtime, the way the native /voice does it.
# Le vocabulaire de base, volontairement generique. AJOUTE LE TIEN : c'est ce qui fait la
# difference entre ton sigle maison et « kubedka ». Le nom du projet et la branche git
# courante sont
# ajoutes automatiquement, mais les sigles maison, les noms de services et le jargon d'equipe
# doivent etre listes ici a la main.
PHRASE_LIST = [
    "Claude Code", "LiveKit", "Pipecat",
    "markdown", "gitignore", "commit", "rebase", "pull request", "merge request",
    "refactor", "linter", "pytest", "venv", "async", "await", "JSON", "YAML",
    "TypeScript", "Python", "Docker", "Kubernetes", "CI", "pipeline",
    "point py", "point md", "point json", "point sh", "point ts",
]


def phrase_list(extra=()):
    """Project name and git branch as recognition hints, plus anything caller adds."""
    hints = list(PHRASE_LIST)
    hints.append(Path(WORKDIR).name)
    head = Path(WORKDIR) / ".git" / "HEAD"
    if head.is_file():
        ref = head.read_text(encoding="utf-8", errors="replace").strip()
        if ref.startswith("ref: refs/heads/"):
            hints.append(ref.rsplit("/", 1)[-1])
    hints.extend(extra)
    return [h for h in dict.fromkeys(hints) if h]
