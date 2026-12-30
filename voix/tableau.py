"""Live dashboard: everything the agent hears, thinks, does and says, in a browser.

The point is not decoration. Once permissions are on `auto`, nothing stops a tool call any
more, so the only thing standing between "it works" and "what did it just do" is visibility.
The terminal is a poor place for that — no navigable history, no diffs, log lines interleaved
with speech. A page holds the whole session, filterable, and stays readable while the voice
keeps going.

One HTML file served from this process over aiohttp (already a LiveKit dependency), one
WebSocket carrying a JSON event stream. No build step, no CDN, nothing leaves the machine.
"""

import asyncio
import contextlib
import json
import logging
import hashlib
import pathlib
import os
import re
import shutil
import tempfile
import time
import webbrowser
from collections import OrderedDict, deque
from xml.sax.saxutils import escape as xml_escape
from pathlib import Path
from datetime import datetime

import aiohttp
from aiohttp import WSMsgType, web

import deploiement
import ecoutees
import propositions
import recit

# La voix d'Azure se lit dans la configuration, comme partout ailleurs. Aucun cycle : config
# ne connait pas ce module, et c'est lui qui tient la cle, la region et le nom de la voix —
# les recopier ici les ferait diverger au premier reglage.
import config

log = logging.getLogger("voix.tableau")

# Assez pour contenir un historique rejoue (jusqu'a 400 lignes) SANS chasser la session en
# cours : une page ouverte en cours de route doit montrer les deux.
MEMOIRE = 3000
# Le tampon de « relis » : la derniere question et la derniere reponse, telles quelles.
#
# Il valait 12 000 parce que le champ de saisie etait borne a 4 000 caracteres. Cette borne
# a saute — on colle une trace d'erreur entiere, un fichier, une sortie de test — donc le
# tampon devait sauter avec elle, sinon il devenait la nouvelle limite en silence. 400 000
# caracteres : assez pour tout ce qu'on colle a la main, et toujours borne, parce que ce
# tampon est garde en memoire pour chaque conversation ouverte.
ECHANGE_MAX = 400_000

# Les genres qui decrivent un ETAT plutot qu'un instant. Ils survivent a l'eviction du flux et
# sont renvoyes a chaque nouvelle connexion, avant l'historique.
ETATS = frozenset({
    "config", "modeles", "efforts", "delais", "moteurs_stt", "moteur_actif",
    "consommation", "conversations",
    "micro", "quota", "pupitre", "retenir", "session", "travail", "etat",
    # Les taches lancees en arriere-plan. Un ETAT, et c'est capital : si la page se
    # recharge pendant qu'une tache tourne, elle doit la retrouver — sinon la conversation
    # a de nouveau l'air finie, ce qui est tout le defaut qu'on corrige.
    "fond",
    # Les delegues en cours. Meme raison que « fond », et la meme mesure : une page
    # rechargee pendant qu'un agent travaille doit le retrouver, sinon elle affirme que
    # rien ne tourne au moment precis ou l'on vient verifier que quelque chose tourne.
    "agents",
    # Le rendez-vous pris avec une fenetre de quota qui s'est fermee. Un ETAT : l'attente
    # dure des heures, la page sera rechargee entre-temps, et une conversation qui attend
    # sa reouverture ne doit pas avoir l'air arretee — c'est la seule chose qui distingue
    # « ca repart a 18 h 47 » de « c'est mort ».
    "attente_quota",
    # Les deux interrupteurs de la reprise automatique. Un ETAT : c'est un reglage, il doit
    # se lire en ouvrant la page.
    "reprise_choix",
    # Les messages mis « a la suite », qui partiront a la fin du tour. Un ETAT pour la
    # raison qui a fait mettre cette file cote agent : le telephone se verrouille pendant
    # les vingt minutes du tour, la page se recharge, et elle doit retrouver ce qui attend.
    # Rejouee en simple evenement, chaque version successive de la file reviendrait
    # s'empiler a la reconnexion — on verrait trois fois le meme message.
    "file",
    # Une mise a jour demandee, qui attend la fin du tour. Un ETAT : le tour peut durer
    # vingt minutes, et la page rechargee entre-temps doit dire que c'est pris en compte —
    # sinon on rappuie.
    "maj",
    # La dictee retenue : ce qui attend dans la barre. Un ETAT, parce qu'une seule compte —
    # la derniere — et qu'elle doit etre vide une fois consommee. Rejouee comme un simple
    # evenement, chaque vieille dictee de l'historique revenait remplir la barre a la
    # reconnexion, y compris celles envoyees depuis longtemps.
    "dictee",
    # Une question de Claude qui attend sa réponse. Un ETAT, et c'est tout l'objet : une
    # question posée et jamais répondue doit revenir à la reconnexion, après un retour de
    # veille, sur un téléphone rouvert deux heures plus tard. Rejouée comme un simple
    # événement, elle se perdait dans l'historique — on ne savait plus qu'on devait répondre,
    # et la conversation restait arrêtée sans que rien ne dise pourquoi.
    "attente_reponse",
})


# Combien de taches et de delegues /etat.json nomme. Au-dela, on les compte sans les
# nommer : ce fichier est relu toutes les cinq secondes, pour chaque conversation ouverte,
# et il existe precisement pour ne pas couter une page entiere.
FOND_DETAIL_MAX = 6
# Ce qu'on garde d'un libelle. « cible » est le premier argument de l'outil — un chemin, mais
# aussi le resume d'un workflow — et un paragraphe n'a rien a faire dans une sonde.
FOND_TEXTE_MAX = 160

# Combien de CLES de taches de fond le pouls peut porter. Le pouls part toutes les 25 s : une
# poignee d'identifiants courts ne se voit pas, une liste sans fin si. Au-dela, on n'envoie
# PAS une liste tronquee — la page s'en sert pour fermer ce qui n'y est plus, et une liste
# amputee fermerait des taches bien vivantes. On omet le champ, et la page retombe sur le
# compte seul : moins precis, jamais faux.
FOND_CLES_MAX = 40


def resume_du_fond(etat: dict) -> dict | None:
    """Ce qui tourne encore en arriere-plan, en quelques centaines d'octets — None si rien.

    Lu dans les deux ETATS que le worker publie deja pour la page : « fond » (les taches
    lancees en arriere-plan, et pour un workflow ses agents un par un) et « agents » (les
    delegues du tour en cours). Aucun des deux ne sortait d'ici — donc rien, hors de la page
    elle-meme, ne pouvait distinguer « le tour est fini » de « le tour a rendu la main en
    laissant six agents derriere lui ». La carte du tableau affichait « prete », la
    notification annonçait « c'est fini », et la veille des sessions oisives comptait le
    silence d'un workflow comme de l'oisivete.

    Deux comptes separes parce que ce ne sont pas deux fois la meme chose : une tache de
    fond SURVIT au tour, un delegue du premier plan ne vit que pendant. « quoi » dit ce qui
    tourne, « qui » dit qui travaille — c'etaient les deux questions qu'on ne pouvait pas
    poser de l'exterieur.
    """
    def nombre(x) -> float:
        try:
            return round(float(x or 0.0), 1)
        except (TypeError, ValueError):
            return 0.0

    def bout(x) -> str:
        return " ".join(str(x or "").split())[:FOND_TEXTE_MAX]

    taches = [t for t in ((etat.get("fond") or {}).get("taches") or [])
              if isinstance(t, dict)]
    delegues = [a for a in ((etat.get("agents") or {}).get("liste") or [])
                if isinstance(a, dict)]
    # Rien ne tourne : on rend None, pas un objet rempli de zeros. Un lecteur qui teste la
    # PRESENCE du champ — et c'est la facon naturelle de lire ce fichier — prenait l'objet
    # vide pour « il y a quelque chose », puis devait redescendre compter les taches pour
    # s'apercevoir que non. Le piege a ete rencontre : insnap publiait cet objet vide, et
    # seul le fait que le lecteur comptait les taches plutot que l'objet l'a sauve.
    if not taches and not delegues:
        return None

    def ses_agents(t: dict) -> list:
        return [a for a in (t.get("agents") or []) if isinstance(a, dict)]

    agents = [a for t in taches for a in ses_agents(t)]
    debuts = [d for d in (nombre(x.get("depuis")) for x in taches + delegues) if d > 0]
    return {
        "taches": len(taches),
        "delegues": len(delegues),
        "agents": len(agents),
        "actifs": sum(1 for a in agents if a.get("etat") == "en cours"),
        # Le plus ancien des deux, en temps d'horloge : « en arriere-plan · 12 min » se
        # calcule dessus. Zero quand rien ne tourne, comme « fin » et « debut ».
        "depuis": min(debuts) if debuts else 0.0,
        "quoi": [
            {"nom": bout(t.get("nom")) or "tâche", "cible": bout(t.get("cible")),
             "depuis": nombre(t.get("depuis")), "agents": len(ses_agents(t)),
             "actifs": sum(1 for a in ses_agents(t) if a.get("etat") == "en cours"),
             # Ou en est l'orchestration. « Verify » apres « Review » dit que la moitie du
             # travail est derriere ; aucun compte d'agents ne le dit, et c'est la seule
             # chose qui distingue un workflow qui avance d'un workflow qui tourne en rond
             # depuis vingt minutes. Les phases OUVERTES, pas « la » phase : un pipeline
             # verifie le premier angle pendant que le deuxieme cherche encore.
             "phase": " + ".join(dict.fromkeys(
                 bout(a.get("phase")) for a in ses_agents(t)
                 if a.get("etat") == "en cours" and a.get("phase")))[:FOND_TEXTE_MAX]}
            for t in taches[:FOND_DETAIL_MAX]
        ],
        "qui": [
            {"nom": bout(a.get("nom")) or "agent", "sorte": bout(a.get("sorte")),
             "fait": bout(a.get("fait")), "depuis": nombre(a.get("depuis")),
             "fond": bool(a.get("fond"))}
            for a in delegues[:FOND_DETAIL_MAX]
        ],
    }


def _cles_du_fond(etat: dict) -> dict:
    """Les identifiants des taches de fond ouvertes, ou rien du tout.

    Rien du tout plutot qu'une liste approximative : la page FERME ce qui n'est pas dedans.
    Une fiche sans identifiant ne peut pas se retrouver dans la liste, donc une liste qui en
    contiendrait une fermerait une tache bien vivante — meme regle que `_fond_perime` devant
    une fiche sans date : on ne ferme jamais sur une ignorance.
    """
    taches = (etat.get("fond") or {}).get("taches") or []
    cles = [str(t.get("id") or "") if isinstance(t, dict) else "" for t in taches]
    # Une fiche illisible compte comme une fiche sans identifiant, et pour la meme raison :
    # la SAUTER laisserait une liste plus courte que le compte publie a cote, donc la page
    # fermerait une tache qu'on a juste mal lue. Tout ou rien.
    if len(cles) > FOND_CLES_MAX or any(not c for c in cles):
        return {}
    return {"fond_cles": cles}


async def _decoder_pcm(chemin: pathlib.Path) -> bytes | None:
    """Ce que le telephone envoie, converti en ce que la chaine de reconnaissance mange.

    Un seul format en sortie — 16 kHz, mono, entiers signes 16 bits — quel que soit ce qui
    entre : Opus dans du WebM (Chrome, Firefox), AAC dans du MP4 (Safari, iOS), et le reste.
    ffmpeg fait ça pour tous ; le reimplementer par format serait s'inventer du travail."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        log.warning("ffmpeg introuvable : les vocaux du telephone ne peuvent pas etre decodes")
        return None
    proc = await asyncio.create_subprocess_exec(
        ffmpeg, "-v", "error", "-nostdin", "-i", str(chemin),
        "-f", "s16le", "-ac", "1", "-ar", "16000", "-",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        sortie, erreurs = await asyncio.wait_for(proc.communicate(), timeout=30)
    except asyncio.TimeoutError:
        proc.kill()
        log.warning("ffmpeg n'a pas fini en 30 s")
        return None
    if proc.returncode != 0 or not sortie:
        log.warning("ffmpeg a refuse l'audio : %s", (erreurs or b"").decode("utf-8", "replace")[:300])
        return None
    return sortie


# Les caracteres que XML 1.0 interdit, et que `escape` laisse pourtant passer : une reponse
# qui cite une sortie de terminal embarque des sequences ANSI, Azure rend alors 400 sur tout
# le SSML, et la page retombe sur la voix du navigateur sans que rien ne l'explique.
_INTERDITS_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_FINS_DE_PHRASE = (". ", "! ", "? ", ".\n", "!\n", "?\n", "\n")
# `escape` n'echappe pas le guillemet : les valeurs posees DANS un attribut SSML en ont
# besoin, sinon un nom de voix mal configure casserait le document entier.
_GUILLEMET = {'"': "&quot;"}


def _texte_a_dire(brut: str, maximum: int) -> "tuple[str, bool]":
    """Le texte tel qu'on l'envoie a Azure, et s'il a fallu l'ecourter.

    Deux soucis a la fois. Les caracteres de controle font refuser le SSML entier. Et la
    coupe a `maximum` tombait au milieu d'un mot : la lecture s'arretait net, ce qui
    s'entend comme une coupure reseau alors que c'est nous qui avons coupe.

    Les blancs sont compactes parce que la cle du cache est le hachage du texte : « lire
    ici » envoie le flux brut, « ecouter » envoie le texte relu depuis la page, et sans ca
    le meme propos etait synthetise — donc facture — deux fois."""
    texte = _INTERDITS_XML.sub("", str(brut or ""))
    texte = re.sub(r"[ \t]+", " ", texte)
    texte = re.sub(r"\n{3,}", "\n\n", texte).strip()
    if len(texte) <= maximum:
        return texte, False
    coupe = texte[:maximum]
    fin = max(coupe.rfind(m) for m in _FINS_DE_PHRASE)
    # A moitie du budget : en deça, c'est qu'il n'y a pas de phrase du tout (un pave de
    # code, une URL) et mieux vaut tout garder que n'en dire que le debut.
    return (coupe[:fin + 1].strip() if fin > maximum // 2 else coupe), True


def _bornes_demandees(plage: str, total: int):
    """Les octets reclames par un en-tete Range : (debut, fin), None (tout), ou "refus" (416).

    Safari demande « bytes=0-1 » avant tout le reste et attend un 206 ; un serveur qui rend
    200 passe pour ne pas savoir servir du son. Mais l'inverse coute aussi cher : un en-tete
    qu'on ne sait pas lire DOIT etre ignore (RFC 9110 §14.2). On rendait 416 — un en-tete
    inoffensif, « bytes=0-1,100-200 » par exemple, qui est parfaitement legal, suffisait
    donc a faire declarer l'element audio en erreur et a perdre la lecture."""
    if not plage.startswith("bytes="):
        return None
    premiere = plage[6:].split(",")[0].strip()
    debut_s, tiret, fin_s = premiere.partition("-")
    if not tiret:
        return None
    try:
        if debut_s:
            debut = int(debut_s)
            fin = int(fin_s) if fin_s else total - 1
        else:
            # Un suffixe : les N derniers octets. « bytes=-0 » ne demande rien, et se refuse.
            debut, fin = max(0, total - int(fin_s)), total - 1
    except ValueError:
        return None
    fin = min(fin, total - 1)
    if debut > fin or debut >= total:
        return "refus"
    return debut, fin


class Tableau:
    def __init__(self, port: int = 7788, ouvrir: bool = True, on_commande=None):
        self.port = port
        self.ouvrir = ouvrir
        # Awaited coroutine (nom, donnees). The page is a control surface, not just a log:
        # cutting the microphone from there is the fastest stop button available, which
        # matters more now that nothing asks permission.
        # Les commandes recues AVANT que l'agent branche son gestionnaire. Le serveur
        # ecoute plusieurs secondes avant que la session soit prete, et la page — donc
        # l'utilisateur — arrive dans cette fenetre : un message tape la etait jete sans
        # un mot. On le garde, et on le rejoue des que le gestionnaire est la.
        self._commandes_en_attente: list[tuple[str, dict]] = []
        self._on_commande = on_commande
        self.histoire: deque = deque(maxlen=MEMOIRE)
        # Le dernier echange, tenu A PART du flux. Quoi qu'il arrive au flux — fenetre
        # glissante, conversation compactee, page rouverte trois jours plus tard — on doit
        # toujours pouvoir relire DEUX choses : la derniere question posee et la derniere
        # reponse recue. C'est le minimum pour savoir ou l'on en est, et c'est precisement
        # ce qu'on perdait : un flux tronque peut rendre une page qui ne dit plus de quoi
        # on parlait.
        self.dernier_echange: dict = {"question": "", "reponse": "",
                                      "hq": "", "hr": "", "rid": "", "ancienne": False,
                                      "a_la_suite": False}
        # Une file bornee par client, servie par un seul ecrivain. La version precedente
        # creait une tache asyncio PAR evenement et PAR client, sans jamais les attendre :
        # sur une session de deux jours avec des deltas de reflexion, ca faisait des dizaines
        # de milliers de taches orphelines et 1,5 Go de RSS.
        self.clients: dict[web.WebSocketResponse, asyncio.Queue] = {}
        self._runner: web.AppRunner | None = None
        self._t0 = time.monotonic()
        # Un numero par evenement, croissant. C'est ce qui rend le rejeu d'historique
        # idempotent : une page qui se rebranche recoit toute l'histoire, et doit pouvoir
        # ignorer ce qu'elle affiche deja. Sans ca, trois reconnexions donnaient trois copies
        # de la session — panneau de configuration compris.
        self._n = 0
        self._images = 0
        # Les jetons des commandes deja traitees, du plus vieux au plus recent.
        #
        # Pourquoi cette memoire existe : la page renvoie, a chaque reconnexion, les messages
        # qu'elle croit perdus. Son critere etait « l'echo n'est pas revenu dans le rejeu »,
        # et il est faux — l'echo « toi » n'est publie qu'au moment ou l'agent CONSOMME le
        # message, ce qui peut arriver plusieurs minutes plus tard s'il travaille. Un message
        # envoye pendant un tour long etait donc reposte a chaque reveil du telephone, et la
        # meme phrase arrivait cinq fois. Avec un jeton, la question se tranche : « est-ce que
        # je l'ai deja ? » — pas « est-ce que l'agent l'a deja fini ? ».
        #
        # Trois cents : largement plus qu'une rafale de reconnexions, et assez peu pour que la
        # memoire reste negligeable. Au-dela, un jeton si vieux ne sera plus jamais renvoye.
        self._jetons_vus: "OrderedDict[str, bool]" = OrderedDict()
        # Les enregistrements deja synthetises, du plus vieux au plus recent. Relire une
        # reponse est un geste qu'on refait, et chaque relecture coute du credit Azure.
        self._voix_cache: "OrderedDict[str, tuple[bytes, bool]]" = OrderedDict()
        # Les syntheses deja parties chez Azure, par cle. Deux appuis coup sur coup — ou deux
        # appareils sur la meme conversation — payaient deux fois le meme MP3 et attendaient
        # deux fois : le second appelant attend desormais le premier.
        self._voix_envol: "dict[str, asyncio.Future]" = {}
        # L'ETAT, garde a part du flux. Un etat n'est pas un evenement : « quels modeles
        # existent » reste vrai tant que personne ne le change, alors qu'« un outil a demarre »
        # appartient a un instant. Les melanger avait une consequence precise et mesuree : ces
        # lignes sont les PREMIERES publiees, donc les premieres evincees d'une file bornee.
        # Sur une conversation longue, une page ouverte ensuite se retrouvait sans panneau de
        # configuration et avec des selecteurs VIDES.
        self.etat: dict[str, str] = {}
        # De quel PROCESSUS viennent ces numeros. Ils repartent de 1 a chaque agent : une page
        # restee ouverte pendant une mise a jour prenait tout ce que disait le nouveau pour du
        # deja-vu, et restait muette jusqu'a ce qu'on la recharge (28 decembre 2026).
        self.serie = os.urandom(6).hex()

    # --- publication ---------------------------------------------------------
    def vider(self):
        """Oublier tout le flux garde en memoire.

        Appele au changement de conversation. Sans ça, une reconnexion republierait
        l'historique de la conversation PRECEDENTE par-dessus la nouvelle, et on ne saurait
        plus laquelle on lit — ni a quelle conversation appartient un message qu'on relit.
        """
        self.histoire.clear()
        # L'echange retenu part avec : il appartient a la conversation qu'on quitte, et le
        # rappeler au-dessus de la nouvelle ferait croire qu'on y a deja parle.
        self.dernier_echange = {"question": "", "reponse": "", "hq": "", "hr": "",
                                "rid": "", "ancienne": False,
                                "a_la_suite": False}

    def _noter_echange(self, e: dict):
        """Retenir la question posee et la reponse ecrite depuis.

        La reponse arrive en fragments — un evenement par poignee de caracteres — et on les
        recolle ici : ce qu'on veut relire est une reponse, pas un morceau de reponse. Elle
        se referme sur la question SUIVANTE et sur rien d'autre : un outil au milieu d'une
        reponse ne la coupe pas en deux, puisqu'au retour on la lit d'un seul tenant.
        """
        genre, texte = e.get("genre"), (e.get("texte") or "")
        if genre == "toi":
            self.dernier_echange = {"question": texte[:ECHANGE_MAX], "reponse": "",
                                    "hq": e.get("h", ""), "hr": "",
                                    "rid": "", "ancienne": False,
                                    "a_la_suite": bool(e.get("a_la_suite"))}
        elif genre == "texte" and texte:
            deja = self.dernier_echange["reponse"]
            if deja and not e.get("suite"):
                deja += "\n\n"
            self.dernier_echange["reponse"] = (deja + texte)[:ECHANGE_MAX]
            self.dernier_echange["hr"] = e.get("h", "")
            # La derniere ecrite est LA reponse du tour : c'est elle qu'on ecoute, donc son
            # identifiant qui dit si elle l'a ete.
            self.dernier_echange["rid"] = e.get("rid") or ""
            self.dernier_echange["ancienne"] = bool(e.get("ancienne"))

    def _rappels(self, passe: list[dict]) -> list[dict]:
        """Ce qu'il faut remettre en tete du rejeu pour que la page sache de quoi on parle.

        Rien n'est ajoute quand le flux contient deja l'echange — le cas normal. Ces lignes
        ne sont donc pas une redite : elles n'apparaissent que la ou il y avait un trou.
        """
        q = (self.dernier_echange.get("question") or "").strip()
        r = (self.dernier_echange.get("reponse") or "").strip()
        rappels: list[dict] = []
        place = -1
        for i, e in enumerate(passe):
            if e.get("genre") == "toi" and (e.get("texte") or "").strip() == q:
                place = i
        # SANS numero, et c'est le coeur de l'affaire. La page jette tout evenement dont le
        # numero est deja vu, et son compteur part de zero : « n: 0 » etait donc filtre meme
        # sur une page toute neuve. Ces rappels n'atteignaient JAMAIS le navigateur — on
        # rouvrait une longue conversation et le dernier echange, celui qu'on venait
        # reecouter, n'etait nulle part. Sans numero, la page les laisse passer, et ils ne
        # font pas avancer son compteur : ils sont synthetiques, ils ne reperent rien.
        if q and place < 0:
            rappels.append({"genre": "toi", "texte": q, "t": 0.0,
                            "h": self.dernier_echange.get("hq", ""),
                            "tape": True, "rappel": True,
                            "a_la_suite": self.dernier_echange.get("a_la_suite", False)})
        apres = passe[place + 1:] if place >= 0 else passe
        if r and not any(e.get("genre") == "texte" for e in apres):
            rappels.append({"genre": "texte", "texte": r, "t": 0.0,
                            "h": self.dernier_echange.get("hr", ""), "rappel": True,
                            "rid": self.dernier_echange.get("rid", ""),
                            "vue": ecoutees.est_ecoutee(self.dernier_echange.get("rid")),
                            "ancienne": self.dernier_echange.get("ancienne", False)})
        return rappels

    def publier(self, genre: str, **donnees):
        """Never awaited by callers: the voice path must not block on the UI."""
        # Deux horodatages, et ce n'est pas une redondance. « h » est l'heure de l'horloge,
        # la seule qui permette de recouper un événement avec un souvenir, un commit ou un
        # message reçu ailleurs. « t » reste les secondes depuis le lancement : illisible en
        # colonne, mais c'est ce qui donne une latence quand on compare deux lignes. La page
        # affiche l'heure et garde t en infobulle.
        self._n += 1
        evenement = {
            "genre": genre,
            "n": self._n,
            "t": round(time.monotonic() - self._t0, 2),
            "h": datetime.now().strftime("%H:%M:%S"),
            **donnees,
        }
        self.histoire.append(evenement)
        self._noter_echange(evenement)
        charge = json.dumps(evenement, ensure_ascii=False, default=str)
        if genre in ETATS:
            # AVANT le retour « aucun client » : l'etat de demarrage est publie alors que le
            # navigateur n'est pas encore connecte, et c'est precisement celui qu'on doit
            # retenir. Le placer apres ne l'enregistrait jamais.
            self.etat[genre] = charge
        if not self.clients:
            return
        for file in list(self.clients.values()):
            try:
                file.put_nowait(charge)
            except asyncio.QueueFull:
                # Un client lent ne doit pas faire grossir la memoire : on jette le plus
                # ancien pour garder le plus recent, qui est ce qui interesse.
                try:
                    file.get_nowait()
                    file.put_nowait(charge)
                except Exception:
                    pass

    def journal_handler(self) -> logging.Handler:
        """Forwards Python logging into the page, so LiveKit's own lines land there too."""
        tableau = self

        class _H(logging.Handler):
            def emit(self, record):
                try:
                    tableau.publier(
                        "log",
                        niveau=record.levelname,
                        source=record.name,
                        texte=record.getMessage()[:2000],
                    )
                except Exception:
                    pass

        h = _H()
        h.setLevel(logging.INFO)
        return h

    # --- serveur -------------------------------------------------------------
    @property
    def on_commande(self):
        return self._on_commande

    @on_commande.setter
    def on_commande(self, gestionnaire):
        self._on_commande = gestionnaire
        if gestionnaire and self._commandes_en_attente:
            asyncio.create_task(self._rejouer_commandes())

    async def _rejouer_commandes(self):
        file, self._commandes_en_attente = self._commandes_en_attente, []
        for nom, ordre in file:
            await self._executer(nom, ordre)

    async def _executer(self, nom: str, ordre: dict):
        # Chaque commande est isolee. Sans ce garde-fou, UNE exception dans UNE commande
        # sortait de la boucle de lecture, passait par le finally qui retire le client, et
        # tuait la WebSocket : la page affichait « deconnecte », la commande n'avait pas eu
        # lieu, et il fallait recliquer une fois la reconnexion faite.
        try:
            await self._on_commande(nom, ordre)
        except Exception:
            log.exception("commande « %s » en echec", nom)
            # Un message qui echoue est NOMME : la page peut alors le rendre a son auteur
            # au lieu de le laisser retaper. Les autres commandes disent seulement laquelle.
            supplement = {"message": ordre.get("texte")} if nom == "texte" and ordre.get("texte") else {}
            self.publier("erreur", commande=nom,
                         texte=f"la commande « {nom} » a echoue — details dans les logs",
                         **supplement)

    async def _page(self, _req):
        return web.Response(text=_page_html(), content_type="text/html")

    async def _commande(self, requete):
        """Executer un ordre venu d'ailleurs que de la page — meme chemin, sans WebSocket.

        Le tableau de bord doit pouvoir changer le modele ou l'effort de TOUTES les
        conversations d'un coup, depuis sa page de configuration. Il parle a chaque agent en
        HTTP comme il le fait deja pour `/etat.json` ; lui faire ouvrir une WebSocket par
        session pour un seul message aurait demande une dependance de plus cote serveur, et
        une liaison a surveiller pour rien.

        On passe par `_executer`, donc par le meme garde-fou que la page : une commande qui
        leve est nommee dans les logs et publiee en « erreur », elle n'emporte rien avec elle.

        Pas de jeton de deduplication ici, volontairement : c'est une requete HTTP, elle a
        une reponse. L'appelant sait si elle est passee, ce qui est precisement ce que le
        jeton fabriquait a la main au-dessus d'une socket sans accuse.
        """
        try:
            ordre = await requete.json()
        except (ValueError, TypeError):
            return web.json_response({"erreur": "JSON attendu"}, status=400)
        if not isinstance(ordre, dict):
            return web.json_response({"erreur": "objet JSON attendu"}, status=400)
        nom = ordre.pop("cmd", None)
        if not nom or not isinstance(nom, str):
            return web.json_response({"erreur": "champ « cmd » attendu"}, status=400)
        ordre.pop("jeton", None)
        if not self._on_commande:
            # L'agent finit de demarrer. On garde l'ordre pour lui — et on le DIT, parce que
            # « recu » tout court laisserait croire a un effet deja obtenu.
            self._commandes_en_attente.append((nom, ordre))
            return web.json_response({"recu": True, "differee": True})
        await self._executer(nom, ordre)
        return web.json_response({"recu": True, "differee": False})

    def _dossier_images(self) -> Path:
        return Path(os.environ.get("VOIX_IMAGES")
                    or Path.home() / ".cache" / "claude-talk" / "images")

    async def _jointe(self, requete):
        """Rendre une photo deja jointe, pour sa vignette dans le flux.

        La page ne garde ses propres vignettes que le temps du composeur : apres l'envoi
        elles sont liberees, et un rejeu d'historique n'en a jamais eu. Sans cette route,
        une ligne « toi » rejouee ne pourrait afficher qu'un compte.

        Le chemin vient du flux, donc du serveur — mais il transite par le navigateur, donc
        il ne vaut rien. On le resout et on exige qu'il tombe DANS le dossier des photos :
        sans ca, `?c=/etc/shadow` servirait ce fichier a qui atteint la page.
        """
        brut = (requete.query.get("c") or "").strip()
        if not brut:
            return web.Response(status=400, text="chemin manquant")
        dossier = self._dossier_images().resolve()
        try:
            chemin = Path(brut).resolve()
        except (OSError, ValueError, RuntimeError):
            return web.Response(status=400, text="chemin illisible")
        if not chemin.is_relative_to(dossier) or not chemin.is_file():
            return web.Response(status=404, text="photo inconnue")
        return web.FileResponse(chemin, headers={"Cache-Control": "private, max-age=86400"})

    async def _image(self, requete):
        """Recevoir une photo, et rendre son chemin.

        Une maquette griffonnee, une erreur a l'ecran, un bout de partition : le decrire
        au clavier prend plus de temps que de le montrer, et la description perd ce qu'on
        n'a pas pense a dire. Le fichier est ecrit sur la machine, et c'est son CHEMIN qui
        part dans le message — Claude Code sait lire une image depuis un chemin, et rien
        ne transite en base64 dans le flux d'evenements.

        Hors de l'arborescence du projet, volontairement : une photo prise depuis un
        telephone n'a rien a faire dans un depot, et `git status` le dirait a chaque fois.
        """
        TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp",
                 "image/gif": ".gif", "image/heic": ".heic", "image/heif": ".heif"}
        PLAFOND = 25 * 1024 * 1024   # une photo de telephone en fait trois ou quatre

        if not (requete.content_type or "").startswith("multipart/"):
            return web.json_response({"erreur": "envoi multipart attendu"}, status=400)
        lecteur = await requete.multipart()
        piece = await lecteur.next()
        while piece is not None and piece.name != "image":
            piece = await lecteur.next()
        if piece is None:
            return web.json_response({"erreur": "aucune image dans l'envoi"}, status=400)

        mime = (piece.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if mime not in TYPES:
            return web.json_response(
                {"erreur": f"type refuse : {mime or 'inconnu'}"}, status=415)

        dossier = self._dossier_images()
        dossier.mkdir(parents=True, exist_ok=True)
        self._images += 1
        # Le nom vient de nous, jamais du client : un « ../ » dans le nom d'origine
        # ecrirait ou il veut, et deux photos prises a la meme seconde se marcheraient
        # dessus sans le compteur.
        #
        # On ecrit d'abord a cote, puis on renomme avec l'empreinte du contenu. La raison est
        # concrete : joindre la meme photo deux fois — parce qu'on a retente apres un echec,
        # parce qu'on a rouvert la page — deposait deux fichiers identiques sous deux noms, et
        # le message partait alors avec deux chemins pour une seule image. Claude lisait deux
        # fois la meme chose, et le transcript pesait le double pour rien. Meme contenu, meme
        # chemin : la deuxieme jointure retrouve la premiere au lieu d'en creer une jumelle.
        provisoire = dossier / f".part-{os.getpid()}-{self._images:03d}{TYPES[mime]}"

        octets = 0
        empreinte = hashlib.sha256()
        try:
            with provisoire.open("wb") as sortie:
                while True:
                    bloc = await piece.read_chunk()
                    if not bloc:
                        break
                    octets += len(bloc)
                    if octets > PLAFOND:
                        sortie.close()
                        provisoire.unlink(missing_ok=True)
                        return web.json_response(
                            {"erreur": f"image trop lourde (plus de {PLAFOND // 1024 // 1024} Mo)"},
                            status=413)
                    empreinte.update(bloc)
                    sortie.write(bloc)
        except OSError as exc:
            provisoire.unlink(missing_ok=True)
            log.warning("photo non ecrite dans %s", dossier, exc_info=True)
            return web.json_response({"erreur": f"image non ecrite sur le disque : {exc}"},
                                     status=500)
        if not octets:
            provisoire.unlink(missing_ok=True)
            return web.json_response({"erreur": "image vide"}, status=400)

        court = empreinte.hexdigest()[:12]
        deja = next(iter(sorted(dossier.glob(f"*-{court}{TYPES[mime]}"))), None)
        if deja is not None and deja.stat().st_size == octets:
            provisoire.unlink(missing_ok=True)
            return web.json_response({"chemin": str(deja), "octets": octets, "deja": True})
        chemin = dossier / (time.strftime("%Y%m%d-%H%M%S") + f"-{court}{TYPES[mime]}")
        provisoire.replace(chemin)
        return web.json_response({"chemin": str(chemin), "octets": octets})

    async def attendre_branchement(self, delai: float = 25.0, pas: float = 0.1) -> bool:
        """Attendre que l'agent ait branche ses commandes. Rend False s'il n'arrive pas.

        On entre maintenant dans la conversation AVANT que l'agent soit pret : le tableau de
        bord redirige des que cette page repond — sept secondes au lieu de treize, mesure le
        30 octobre 2026. Les commandes ecrites dans cet intervalle sont mises de cote et
        rejouees ; un enregistrement du micro, lui, etait refuse net, et le son etait perdu.
        Attendre quelques secondes vaut mieux que jeter ce qui vient d'etre dit.
        """
        fin = time.monotonic() + delai
        while not self._on_commande:
            if time.monotonic() >= fin:
                return False
            await asyncio.sleep(pas)
        return True

    async def _audio(self, requete):
        """Recevoir un enregistrement du micro d'un AUTRE appareil, et le faire transcrire.

        C'est ce qui fait du telephone une vraie voix, et pas seulement un ecran. Le son est
        capte la-bas, transcrit ICI — par la meme chaine que le micro du PC, avec le meme
        vocabulaire biaise — et le texte entre ensuite dans la conversation exactement comme
        une phrase entendue : decompte, retenue, envoi, tout pareil.

        Pourquoi pas la reconnaissance du navigateur : sur iPhone elle ne marche pas. Elle
        s'allume, ne demande rien, n'entend rien, et ne dit rien. Tout ce qui a ete tente
        de ce cote a echoue en silence, ce qui est pire qu'une erreur. Un fichier audio, lui,
        ne ment pas.

        Le fichier passe par le disque et non par un tube : l'AAC d'iOS ecrit son index a la
        FIN du fichier, et un decodeur qui lit un tube ne peut pas y revenir.
        """
        TYPES = {"audio/webm", "video/webm", "audio/mp4", "audio/x-m4a", "audio/aac",
                 "audio/ogg", "audio/wav", "audio/x-wav", "audio/wave", "audio/mpeg",
                 "audio/3gpp", "application/octet-stream"}
        PLAFOND = 12 * 1024 * 1024   # une minute et demie de voix compressee en fait moins d'un

        if not await self.attendre_branchement():
            return web.json_response({"erreur": "l'agent n'est pas encore branché"}, status=503)
        if not (requete.content_type or "").startswith("multipart/"):
            return web.json_response({"erreur": "envoi multipart attendu"}, status=400)
        lecteur = await requete.multipart()
        piece = await lecteur.next()
        while piece is not None and piece.name != "audio":
            piece = await lecteur.next()
        if piece is None:
            return web.json_response({"erreur": "aucun audio dans l'envoi"}, status=400)
        mime = (piece.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if mime and mime not in TYPES:
            return web.json_response({"erreur": f"type refuse : {mime}"}, status=415)

        octets = 0
        with tempfile.NamedTemporaryFile(prefix="voix-vocal-", suffix=".bin", delete=False) as tmp:
            chemin = pathlib.Path(tmp.name)
            while True:
                bloc = await piece.read_chunk()
                if not bloc:
                    break
                octets += len(bloc)
                if octets > PLAFOND:
                    tmp.close()
                    chemin.unlink(missing_ok=True)
                    return web.json_response({"erreur": "enregistrement trop lourd"}, status=413)
                tmp.write(bloc)
        try:
            if not octets:
                return web.json_response({"erreur": "enregistrement vide"}, status=400)
            pcm = await _decoder_pcm(chemin)
        finally:
            chemin.unlink(missing_ok=True)
        if pcm is None:
            return web.json_response(
                {"erreur": "audio illisible — ffmpeg absent, ou format inconnu"}, status=415)
        secondes = len(pcm) / 2 / 16000
        # Au journal, a chaque fois : quand un vocal ne marche pas, la premiere question est
        # « est-il seulement arrive ? », et sans cette ligne le journal ne pouvait pas y
        # repondre — ce qui a coute une enquete entiere.
        log.info("vocal reçu : %s, %d octets, %.1f s de parole", mime or "type inconnu",
                 octets, secondes)
        if secondes < 0.3:
            return web.json_response({"erreur": "enregistrement trop court"}, status=400)
        try:
            resultat = await self._on_commande(
                "vocal", {"pcm": pcm, "taux": 16000, "secondes": secondes, "mime": mime})
        except Exception:
            log.exception("transcription d'un vocal")
            return web.json_response(
                {"erreur": "la transcription a échoué — détails dans les logs"}, status=500)
        if isinstance(resultat, dict):
            return web.json_response(resultat, status=422 if resultat.get("erreur") else 200)
        return web.json_response({"texte": str(resultat or ""), "secondes": round(secondes, 1)})

    async def _parler(self, requete):
        """Synthetiser un texte avec la voix d'Azure, et le rendre en MP3.

        Pourquoi pas la synthese du navigateur, qui etait gratuite et deja la : parce qu'elle
        n'est pas la meme voix. Sur le PC, Claude parle avec une voix neurale francaise ;
        sur le telephone il prenait celle du systeme, et l'ecart s'entend immediatement —
        c'est la meme conversation, ce devrait etre la meme voix.
        Elle reste en repli quand Azure ne repond pas : une voix passable vaut mieux qu'un
        bouton qui ne fait rien.

        L'API REST plutot que le plugin LiveKit, pour deux raisons. Le plugin prend sa session
        HTTP dans le contexte du job — verifie, il refuse net en dehors — et il rend des trames
        PCM qu'il faudrait emballer. L'API REST rend du MP3, que tout navigateur joue nativement
        et qui pese dix fois moins sur un reseau mobile.
        """
        cle, erreur, _ = await self._synthetiser(requete)
        if erreur is not None:
            return erreur
        mp3, en_cache = self._voix_cache[cle]
        return web.Response(body=mp3, content_type="audio/mpeg",
                            headers={"X-Voix": "azure", "X-Cache": "oui" if en_cache else "non"})

    async def _preparer_voix(self, requete):
        """Synthetiser sans rendre le son : rendre une CLE, que l'element audio ira chercher.

        C'est le detour qui fait marcher la lecture sur iPhone, et il vaut d'etre explique.
        Safari n'autorise le son que dans la foulee d'un appui, et tolere quelques secondes
        de delai ; au-dela, `play()` est refuse sans bruit. Une reponse courte est synthetisee
        vite et passe ; une vraie reponse prend plus longtemps chez Azure, l'autorisation
        expire pendant l'attente, et la lecture echoue — c'est exactement « la petite reponse
        se lit, la grande non ». La parade connue : un element audio DEBLOQUE dans l'appui
        lui-meme, puis nourri plus tard avec une adresse. Cette route fournit l'adresse.
        """
        cle, erreur, tronque = await self._synthetiser(requete)
        if erreur is not None:
            return erreur
        mp3, en_cache = self._voix_cache[cle]
        return web.json_response({"cle": cle, "octets": len(mp3), "cache": en_cache,
                                  "tronque": tronque})

    async def _servir_voix(self, requete):
        """Le MP3 d'une cle, avec les plages d'octets : iOS les exige d'un element audio.

        Safari demande d'abord « bytes=0-1 » et attend un 206 ; un serveur qui repond 200 avec
        tout le fichier passe pour ne pas savoir servir du son, et l'element se declare en
        erreur. Un cache evince rend 404 : la page redemande alors UNE fois la synthese, puis
        se rabat sur la voix du navigateur. Elle se contentait de se rabattre — la docstring
        decrivait une reprise que personne n'ecrivait."""
        cle = requete.match_info.get("cle", "")
        entree = self._voix_cache.get(cle)
        if entree is None:
            return web.json_response({"erreur": "enregistrement expiré"}, status=404)
        self._voix_cache.move_to_end(cle)
        mp3, _ = entree
        total = len(mp3)
        entetes = {"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=600",
                   "X-Voix": "azure"}
        bornes = _bornes_demandees(requete.headers.get("Range", ""), total)
        if bornes == "refus":
            return web.Response(status=416, headers={"Content-Range": f"bytes */{total}"})
        if bornes is not None:
            debut, fin = bornes
            entetes["Content-Range"] = f"bytes {debut}-{fin}/{total}"
            return web.Response(status=206, body=mp3[debut:fin + 1], content_type="audio/mpeg",
                                headers=entetes)
        return web.Response(body=mp3, content_type="audio/mpeg", headers=entetes)

    async def _synthetiser(self, requete):
        """Le coeur commun : lit le texte, synthetise si besoin, met en cache.

        Rend (cle, None, tronque), ou (None, reponse d'erreur, False)."""
        MAX = 6000        # une reponse parlee fait quelques centaines de caracteres
        if not config.AZURE_KEY:
            return None, web.json_response(
                {"erreur": "pas de clé Azure : la voix du navigateur prend le relais"}, status=503), False
        try:
            donnees = await requete.json()
        except Exception:
            return None, web.json_response({"erreur": "JSON attendu"}, status=400), False
        texte, tronque = _texte_a_dire((donnees or {}).get("texte"), MAX)
        if not texte:
            return None, web.json_response({"erreur": "rien à dire"}, status=400), False

        # Relire deux fois la meme reponse ne doit pas la facturer deux fois. Le cache est
        # borne et tenu en memoire : ces enregistrements ne survivent pas a la session, et
        # les ecrire sur le disque ferait tenir une conversation entiere en clair dans un
        # cache qu'on oublierait de vider.
        cle = hashlib.sha256(f"{config.AZURE_VOICE}\n{texte}".encode("utf-8")).hexdigest()
        if cle in self._voix_cache:
            self._voix_cache.move_to_end(cle)
            self._voix_cache[cle] = (self._voix_cache[cle][0], True)
            return cle, None, tronque

        # Deja partie chez Azure : on attend celle-la plutot que d'en lancer une seconde.
        envol = self._voix_envol.get(cle)
        if envol is not None:
            with contextlib.suppress(Exception):
                await envol
            if cle in self._voix_cache:
                self._voix_cache.move_to_end(cle)
                return cle, None, tronque
            return None, web.json_response({"erreur": "Azure a refusé la synthèse"}, status=502), False
        attente = asyncio.get_running_loop().create_future()
        self._voix_envol[cle] = attente
        try:
            return await self._synthetiser_vraiment(cle, texte, tronque)
        finally:
            self._voix_envol.pop(cle, None)
            if not attente.done():
                attente.set_result(None)

    async def _synthetiser_vraiment(self, cle: str, texte: str, tronque: bool):
        """L'appel a Azure lui-meme, une fois qu'on sait qu'il faut vraiment le faire."""
        # Un MP3 de moins d'un kilooctet n'est pas du son : a 48 kbit/s cela fait un sixieme
        # de seconde. Azure rend parfois 200 avec un corps vide ; mis en cache tel quel, il
        # EMPOISONNAIT ce texte-la — la meme reponse restait muette a chaque essai, jusqu'a
        # ce que quarante autres syntheses l'evincent ou que le service redemarre.
        MIN_SON = 1000
        # Quarante enregistrements, mais au plus vingt megaoctets : une reponse de six mille
        # caracteres fait sept minutes d'audio, et quarante de celles-la tiendraient cent
        # megaoctets en memoire — le socle ferme les sessions bien avant d'en arriver la.
        PLAFOND = 20 * 1024 * 1024

        url = f"https://{config.AZURE_REGION}.tts.speech.microsoft.com/cognitiveservices/v1"
        # `escape` et pas une simple concatenation : une reponse contient des esperluettes et
        # des chevrons — « a < b && c » suffit a casser le SSML, donc a rendre la page muette.
        ssml = (f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
                f'xml:lang="{xml_escape(config.LANGUAGE, _GUILLEMET)}">'
                f'<voice name="{xml_escape(config.AZURE_VOICE, _GUILLEMET)}">{xml_escape(texte)}</voice>'
                f'</speak>')
        entetes = {"Ocp-Apim-Subscription-Key": config.AZURE_KEY,
                   "Content-Type": "application/ssml+xml",
                   # 24 kHz mono : la difference avec du 48 ne s'entend pas sur un telephone,
                   # et pese le double sur un reseau mobile.
                   "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3",
                   "User-Agent": "claude-talk"}
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, data=ssml.encode("utf-8"), headers=entetes,
                                        timeout=aiohttp.ClientTimeout(total=30)) as r:
                    corps = await r.read()
                    if r.status != 200:
                        detail = corps[:200].decode("utf-8", "replace")
                        log.warning("Azure a refuse la synthese (%s) : %s", r.status, detail)
                        return None, web.json_response(
                            {"erreur": f"Azure a refusé la synthèse ({r.status})"}, status=502), False
        except asyncio.TimeoutError:
            return None, web.json_response({"erreur": "Azure n'a pas répondu à temps"}, status=504), False
        except Exception as exc:
            log.warning("synthese Azure indisponible : %s", exc)
            return None, web.json_response({"erreur": "Azure injoignable"}, status=502), False

        if len(corps) < MIN_SON:
            log.warning("Azure a rendu 200 avec %d octets : ce n'est pas du son", len(corps))
            return None, web.json_response({"erreur": "Azure a rendu un enregistrement vide"},
                                           status=502), False
        self._voix_cache[cle] = (corps, False)
        while len(self._voix_cache) > 1 and (
                len(self._voix_cache) > 40
                or sum(len(m) for m, _ in self._voix_cache.values()) > PLAFOND):
            self._voix_cache.popitem(last=False)
        return cle, None, tronque

    def session_courante(self) -> str:
        """Quelle conversation cette page regarde EN CE MOMENT.

        Le registre des propositions est commun — une proposition se solde depuis
        n'importe ou, des jours plus tard — mais ce qu'on MONTRE est ce qui a été proposé
        ici. « J'ai ouvert deux conversations différentes et la liste était la même » :
        une liste qui mélange quatre projets ne se traite pas, on ne sait pas de quoi
        chaque ligne parle, donc on n'en tranche aucune.

        Deux sources, et la seconde compte autant que la première. Le worker publie la
        session dès qu'il la connaît — à treize secondes. La page, elle, demande sa liste
        à sept. Sans le repli, toute ouverture de conversation montrerait six secondes de
        liste vide, puis la bonne : exactement le défaut qu'on a déjà corrigé pour
        l'historique. `session_a_reprendre` est le SEUL juge de « quelle conversation »,
        et c'est le même que celui du rejeu : deux chemins qui décident séparément
        finissent par décider différemment.
        """
        try:
            sid = (json.loads(self.etat.get("session") or "{}") or {}).get("id") or ""
        except (ValueError, AttributeError):
            sid = ""
        if sid:
            return sid
        try:
            import journal
            return journal.session_a_reprendre() or ""
        except Exception:
            log.debug("session à reprendre inconnue", exc_info=True)
            return ""

    async def _propositions(self, _req):
        """Ce qui a été proposé DANS CETTE CONVERSATION et n'a pas été tranché.

        Servi par HTTP plutôt que poussé dans le flux : la liste survit au processus, donc
        une page qui s'ouvre doit pouvoir la demander, et non espérer avoir été là quand la
        proposition est passée.
        """
        try:
            sid = self.session_courante()
            if not sid:
                # Conversation dont on ne connait pas encore l'identifiant — une neuve,
                # typiquement. Rendre TOUT serait le defaut de depart : « j'ai ouvert deux
                # conversations differentes et la liste etait la meme ». Une conversation
                # qui n'a pas d'identite n'a rien propose : sa liste est vide.
                return web.json_response({"liste": [], "traitees": [], "session": ""})
            return web.json_response({"liste": propositions.ouvertes(session=sid),
                                      "traitees": propositions.tranchees(session=sid),
                                      "session": sid})
        except Exception:
            log.debug("propositions illisibles", exc_info=True)
            return web.json_response({"liste": [], "traitees": [], "session": ""})

    async def _proposition(self, requete):
        """Trancher : faite, ou ecartee. Les deux la sortent de la liste."""
        try:
            ordre = await requete.json()
        except Exception:
            ordre = {}
        cle = (ordre or {}).get("cle") or ""
        etat = (ordre or {}).get("etat") or ""
        if not cle or etat not in ("faite", "ecartee", "ouverte"):
            return web.json_response({"erreur": "cle ou etat manquant"}, status=400)
        touche = propositions.marquer(cle, etat)
        reste = propositions.compter(session=self.session_courante())
        # Republie pour toutes les pages ouvertes : trancher sur le telephone doit
        # decrementer la pastille de l'onglet reste ouvert sur l'ordinateur.
        self.publier("propositions", total=reste, tranchee=cle, etat=etat)
        return web.json_response({"ok": touche, "total": reste})

    async def _etat(self, _req):
        """« Qui travaille encore ? », en un appel et sans devenir un client de plus.

        Un superviseur qui montre plusieurs sessions cote a cote devait sinon ouvrir un
        WebSocket par session, et recevoir tout leur historique, pour lire deux booleens.
        """
        etat = {}
        for genre, charge in self.etat.items():
            try:
                etat[genre] = json.loads(charge)
            except ValueError:
                continue
        valeurs = (etat.get("config") or {}).get("valeurs") or {}
        session = etat.get("session") or {}
        # Le dernier signe de vie — mais de VIE, pas d'entretien. La consommation des
        # moteurs se republie toutes les vingt secondes, le quota a chaque tour : une
        # session oubliee ouverte depuis ce matin paraissait donc active en permanence,
        # et un superviseur qui ferme les sessions inactives ne fermait jamais rien.
        BRUIT = {"consommation", "quota", "moteurs_stt", "moteur_actif", "pupitre",
                 "conversations", "modeles", "efforts", "delais", "config", "log"}
        dernier = 0.0
        for evenement in reversed(self.histoire):
            if evenement.get("genre") not in BRUIT:
                dernier = evenement.get("t") or 0.0
                break
        for genre, e in etat.items():
            if genre not in BRUIT:
                dernier = max(dernier, e.get("t") or 0.0)
        travail = etat.get("travail") or {}
        # La fin du dernier tour, en temps d'horloge : un superviseur qui ne passe que
        # toutes les quinze secondes manquait les tours plus courts que ca — il n'avait
        # jamais vu « travail » vrai, donc jamais vu sa fin. Une date qui change, elle, se
        # voit a n'importe quelle cadence. Zero tant qu'un tour est en cours.
        def horloge(t: float) -> float:
            return round(time.time() - (time.monotonic() - self._t0) + float(t), 1)
        fin = 0.0
        debut = 0.0
        if travail.get("t") is not None:
            if travail.get("actif"):
                debut = horloge(travail["t"])
            else:
                fin = horloge(travail["t"])
        # Sur QUOI elle travaille en ce moment, en clair. Le dernier outil du tour en
        # cours porte deja la phrase ecrite par le CLI lui-meme (« Lancer la suite
        # complete », « Chercher le titre cote claude-talk ») : c'est ce qui se lit sans
        # ouvrir la conversation, et c'etait la seule raison d'ouvrir la conversation.
        # Borne au tour courant, sinon la ligne afficherait pour toujours la derniere
        # chose faite il y a six mois — exactement le defaut du titre de session.
        activite = {"quoi": "", "outil": "", "quand": 0.0}
        if travail.get("actif"):
            depart = float(travail.get("t") or 0.0)
            for evenement in reversed(self.histoire):
                if float(evenement.get("t") or 0.0) < depart:
                    break
                if evenement.get("genre") != "outil":
                    continue
                activite = {
                    "quoi": recit.court(evenement.get("dit") or evenement.get("cible"), 120),
                    "outil": str(evenement.get("nom") or ""),
                    "quand": horloge(evenement.get("t") or 0.0),
                }
                break
        return web.json_response({
            "projet": valeurs.get("projet", ""),
            "port": self.port,
            "etat": (etat.get("etat") or {}).get("vers", ""),
            "travail": bool(travail.get("actif")),
            "fin": fin,
            # Le DEBUT du tour en cours, en temps d'horloge, symetrique de « fin » et zero
            # tant qu'aucun tour ne tourne. Sans lui, ce qui regarde la session de
            # l'exterieur n'avait que « depuis » sous la main pour dire depuis combien de
            # temps ca travaille — or « depuis » est l'age de l'AGENT, pas celui du tour :
            # le tableau affichait « travaille · 26 h » sur un tour commence a l'instant,
            # parce que la session etait ouverte depuis la veille. Mesure le 20 novembre 2026.
            "debut": debut,
            "reponse": str(travail.get("reponse") or "")[:200],
            "micro": bool((etat.get("micro") or {}).get("actif")),
            "session": {"id": session.get("id", ""), "titre": session.get("titre") or ""},
            # Ce que l'agent est en train de faire, tant qu'un tour tourne. Vide des qu'il
            # est fini : « rien » est la reponse honnete, et une ligne vide vaut mieux
            # qu'une vieille phrase qu'on croit fraiche.
            "activite": activite,
            # Sur quoi cette conversation tourne EN CE MOMENT. Publie ici parce que c'est la
            # seule facon de le savoir sans ouvrir la conversation — et qu'on ouvrait la
            # conversation uniquement pour ca : « j'espere que je ne suis pas resté en
            # ultracode ». L'effort s'ajuste tout seul a chaque demande et le modele peut
            # etre emprunte le temps d'un tour, donc c'est bien l'etat courant qu'on lit,
            # jamais le reglage de depart.
            "modele": (etat.get("modeles") or {}).get("actuel") or "",
            "effort": (etat.get("efforts") or {}).get("actuel") or "",
            # Une question posée et pas encore répondue. Publié ici parce que c'est ce que
            # lit ce qui regarde la session de l'extérieur : sans ça, une conversation en
            # attente d'une réponse est indiscernable d'une conversation oisive — même
            # silence, même absence d'événements — et un superviseur qui ferme les sessions
            # inactives fermerait précisément celle qui attend quelque chose de toi.
            "question": {
                "attend": bool((etat.get("attente_reponse") or {}).get("actif")),
                "texte": (etat.get("attente_reponse") or {}).get("texte") or "",
                "depuis": (etat.get("attente_reponse") or {}).get("depuis") or "",
                # L'heure de la question en temps d'horloge. « depuis » est un « HH:MM:SS »
                # fait pour etre lu ; une duree se calcule sur un nombre, et un nombre ne
                # change pas de sens a minuit.
                "quand": float((etat.get("attente_reponse") or {}).get("quand") or 0.0),
            },
            # Ce qui attend la fin du tour pour partir tout seul. Publié ici pour la même
            # raison que « question » : de l'extérieur, une conversation qui tient trois
            # messages en attente ressemble trait pour trait à une conversation oisive, et
            # un superviseur qui ferme les sessions inactives emporterait le travail qu'on
            # venait justement de mettre à la suite.
            "file": {
                "n": int((etat.get("file") or {}).get("total") or 0),
                # Le premier seulement : c'est le prochain à partir, donc le seul qui dise
                # quelque chose d'utile à qui regarde de loin.
                "texte": (((etat.get("file") or {}).get("messages") or [{}])[0]
                          .get("texte") or "")[:200],
                # Le debut de CHACUN, dans l'ordre. Le tableau de bord y reconnait le lot
                # qu'il a mis a la suite : sans ca, un message parti AVANT le sien passait
                # pour lui, et le lot etait annonce fini sans avoir commence (mesure le
                # 23 decembre 2026 sur piano, ou un message dicte attendait deja).
                "textes": [str(m.get("texte") or "")[:80]
                           for m in ((etat.get("file") or {}).get("messages") or [])],
                # Un message de plus serait rendu a la barre de la page, pas mis en file :
                # qui envoie du dehors doit le savoir AVANT, il ne verrait pas la barre.
                "pleine": bool((etat.get("file") or {}).get("pleine")),
                # Ecrite sur le disque, donc retrouvee en rouvrant : qui ferme cette session
                # pour la mettre a jour peut passer DEVANT la file. Le script du tableau s'y
                # fie ; absent ou faux, il attend qu'elle se vide.
                "durable": bool((etat.get("file") or {}).get("durable", True)),
                # Vide quand rien ne la retient. Non vide, c'est une file qui ne partira
                # PAS toute seule — une question de Claude, un mur de quota — et c'est
                # l'information qui manquerait le plus de l'extérieur.
                "blocage": str((etat.get("file") or {}).get("blocage") or ""),
            },
            # Le rendez-vous pris avec une fenêtre de quota pleine. Publié ici pour la
            # même raison que « question » : une conversation qui attend la réouverture de
            # sa fenêtre ne produit aucun événement pendant des heures, donc un superviseur
            # qui ferme les sessions oisives fermerait précisément celle qui a un
            # rendez-vous — et le travail commencé partirait avec elle, à quelques minutes
            # du moment où il pouvait enfin reprendre.
            "attente": {
                "quota": bool((etat.get("attente_quota") or {}).get("actif")),
                # L'heure de la reprise, en temps d'horloge. Une durée serait fausse dès la
                # minute suivante ; une date se lit à n'importe quelle cadence.
                "quand": float((etat.get("attente_quota") or {}).get("quand") or 0.0),
                # L'heure est passee, reprise coupee : ce rendez-vous-la ne vaut plus.
                "manquee": bool((etat.get("attente_quota") or {}).get("manquee")),
            },
            # A-t-on le droit de repartir tout seul au retour du quota ? Le tableau de bord
            # relance lui aussi, y compris une conversation fermee : il doit respecter le
            # choix fait ici.
            "reprise": {
                cle: bool((etat.get("reprise_choix") or {}).get(cle, True))
                for cle in ("active", "ici", "generale")
            },
            # Le travail qui continue APRES le tour. Sans ce champ, « travail: false » se
            # lisait « prête » — alors que le dernier message dit « je lance ça, je te
            # préviens » et qu'un workflow de six agents tourne encore. Mesure du
            # 13 octobre 2026 : vingt minutes d'orchestration sur insnap, donnees pour
            # finies d'un bout a l'autre. La page de la conversation le montre depuis
            # novembre ; ce qui la regarde du dehors n'avait rien, donc se trompait.
            "fond": resume_du_fond(etat),
            # Quelle version du code cet agent fait-il tourner, et combien de commits ont
            # ete ecrits depuis. Publie ICI, et plus seulement dans le pouls : le pouls ne
            # va qu'aux pages ouvertes, alors que ce qui regarde la session du dehors —
            # le tableau — ne lit que /etat.json. Il ne pouvait donc pas savoir qu'une
            # conversation tourne sur le code d'avant-hier, et proposait « remettre sur le
            # code ecrit » sur les neuf, y compris celles qui etaient deja a jour : un
            # bouton toujours offert ne dit plus rien, et on cessait de le regarder.
            "deploiement": deploiement.etat(),
            # « pret » : l'agent a branche ses commandes. Avant, la page repond mais un
            # message n'a personne pour le recevoir — c'est ce qu'un lanceur doit attendre.
            "pret": self._on_commande is not None,
            "en_attente": len(self._commandes_en_attente),
            # Combien de pages regardent. Un superviseur qui ferme les sessions oisives
            # ne peut pas distinguer, sans cela, une session oubliee d'une session qu'on
            # est en train de LIRE : les deux ne publient aucun evenement.
            "clients": len(self.clients),
            "depuis": round(time.monotonic() - self._t0, 1),
            "inactif": round(max(0.0, time.monotonic() - self._t0 - dernier), 1),
            "evenements": self._n,
        })

    # Toutes les 25 s. Sous les 30 s d'inactivite a partir desquelles un proxy, un reseau
    # mobile ou un navigateur en arriere-plan coupe une liaison qu'il croit morte — et c'est
    # exactement ce qui se passait : une session silencieuse pendant que Claude reflechit ne
    # produit AUCUN evenement, donc rien ne traversait la socket pendant des minutes.
    POULS = 25

    def _pouls(self) -> dict:
        """Ce que le serveur sait de lui-meme, envoye regulierement.

        Deux roles pour une seule trame. Cote reseau, elle tient la liaison ouverte : du
        trafic applicatif visible, pas seulement un ping de protocole que ni le navigateur ni
        les intermediaires ne montrent. Cote page, elle repond a « est-ce que ca vit encore ? »
        sans avoir a deviner : tant que le pouls arrive, la liaison est bonne, et son absence
        se mesure en secondes affichables."""
        etat = {}
        for genre, charge in self.etat.items():
            try:
                etat[genre] = json.loads(charge)
            except ValueError:
                continue
        return {
            "genre": "_pouls",
            # La version de la page servie. Tant qu'on developpe l'application DEPUIS
            # l'application, c'est l'information la plus utile du lot : sans elle on regarde
            # une page figee au demarrage en croyant tester la derniere version, et on conclut
            # que le correctif ne marche pas alors qu'il n'est simplement pas la.
            "version": _version_page(),
            "libelle": _libelle_version(),
            # La version du CODE, qui n'est pas celle de la page : la page se recharge d'un
            # F5, l'agent non — il a charge son code au demarrage et ne le relira jamais. Les
            # deux ensemble repondent a la seule question qui compte apres une correction :
            # « est-ce que ce que je tiens contient ma correction ? »
            "deploiement": deploiement.etat(),
            # L'etat de l'agent voyage avec le pouls : c'est lui qui permet a la page de
            # decider, en fin de reprise, si quelque chose peut ENCORE etre en cours.
            "etat": (etat.get("etat") or {}).get("vers", ""),
            "depuis": round(time.monotonic() - self._t0, 1),
            "clients": len(self.clients),
            "travail": bool((etat.get("travail") or {}).get("actif")),
            # Avec le pouls, et pas seulement dans /etat.json : une page qui revient de veille
            # doit retrouver la question en attente sans avoir à demander, sinon on reprend le
            # téléphone et rien ne dit qu'on bloque la conversation depuis une heure.
            "attend_reponse": bool((etat.get("attente_reponse") or {}).get("actif")),
            # Ce qui tourne en arriere-plan, compte par le SERVEUR. La page tient sa propre
            # liste, volontairement hors de la cloture de fin de tour — et c'est elle qui
            # derive : une entree ne se referme que sur la notification de fin, donc une
            # tache morte avec son processus reste affichee pour toujours. Mesure du
            # 7 decembre 2026 : « 1 en arrière-plan » depuis sept heures sur une
            # conversation au repos, pendant que l'agent, lui, ne tenait plus rien.
            #
            # Deux nombres suffisent a trancher, et ils arrivent toutes les 25 s : la page
            # se recale dessus au lieu de ne croire que les evenements. L'etat est juste,
            # c'est l'affichage qui derivait.
            "fond": len((etat.get("fond") or {}).get("taches") or []),
            # Et leurs IDENTIFIANTS, pas seulement leur nombre. Le compte seul ne sait fermer
            # que le cas tout-ou-rien : serveur a zero, page vide sa liste. Il ne dit rien du
            # cas qui reste — le serveur en a ferme DEUX sur trois et l'evenement s'est perdu
            # (page en arriere-plan, liaison qui hoquete, trame tombee). La page gardait alors
            # ses trois lignes pour toujours, en nommant deux taches finies depuis des heures.
            # Avec les cles, elle ferme exactement celles qui ne sont plus la, a n'importe
            # quel compte. Toujours vers le bas : on ne fabrique rien qu'on ne sache nommer.
            **_cles_du_fond(etat),
            "delegues": len((etat.get("agents") or {}).get("liste") or []),
            "pret": self._on_commande is not None,
            "en_attente": len(self._commandes_en_attente),
            "evenements": self._n,
        }

    async def _ecrivain(self, ws, file: asyncio.Queue, rejeu_fini: asyncio.Event, plume):
        # Attendre la fin du rejeu AVANT d'ecrire quoi que ce soit. Deux coroutines qui
        # appellent send_str sur la meme WebSocket entrelacent leurs trames des que l'une
        # cede la main sur un drain — et une trame entrelacee est un flux corrompu, que le
        # navigateur sanctionne par une fermeture 1006 sans la moindre explication. Comme le
        # rejeu est d'autant plus long que la conversation est vieille, le defaut se
        # manifestait exactement la ou on le rapportait : en revenant sur une conversation
        # deja longue, avec une reconnexion qui n'aboutit jamais.
        await rejeu_fini.wait()
        while True:
            try:
                charge = await asyncio.wait_for(file.get(), timeout=self.POULS)
            except asyncio.TimeoutError:
                # Rien a dire depuis 25 s : on le dit quand meme. Le pouls passe par le meme
                # ecrivain que les evenements, donc il ne peut pas doubler un envoi en cours
                # ni creer une tache de plus par client.
                charge = json.dumps(self._pouls(), ensure_ascii=False)
            try:
                async with plume:
                    await ws.send_str(charge)
            except Exception:
                return

    async def _rejouer(self, ws, rejeu_fini: asyncio.Event, plume):
        """Tout ce que la page doit savoir pour repartir — etat, histoire, mot de la fin.

        Dans sa propre tache, parce que la boucle de lecture doit tourner PENDANT. Avant, le
        rejeu precedait `async for message in ws` : tant qu'il durait, le serveur n'entendait
        rien. Or la premiere chose qu'une page fait en revenant de veille est de sonder la
        liaison, et elle jette la socket si la sonde reste sans reponse 2,5 s. Sur une longue
        conversation, le rejeu depasse ce delai : la page jetait une socket parfaitement
        saine, en rouvrait une, qui relancait un rejeu, qu'elle jetait encore. La boucle de
        reconnexion sans fin etait la, et elle ne pouvait pas converger — plus la
        conversation etait longue, plus elle etait certaine.
        """
        try:
            # Par lots de 200 : une reprise complete fait plus de mille evenements, et une
            # trame WebSocket unique de plusieurs centaines de kilo-octets se heurte aux
            # limites du navigateur comme d'aiohttp. Le client les traite dans l'ordre.
            # L'etat d'abord : c'est ce qui rend la page utilisable. Le flux ensuite, et il
            # peut manquer sans que rien ne casse.
            # Les etats d'un seul tenant : ils decrivent une photographie coherente, et un
            # evenement glisse au milieu en montrerait une moitie.
            async with plume:
                for charge in list(self.etat.values()):
                    await ws.send_str(f'{{"genre": "_etat", "serie": "{self.serie}", "evenement": {charge}}}')

            passe = list(self.histoire)
            # Le filet : si le flux garde en memoire a perdu l'echange en cours — fenetre
            # glissante, reprise, conversation compactee — on le remet en tete plutot que
            # de rendre une page qui ne dit plus de quoi on parlait.
            passe = self._rappels(passe) + passe
            for i in range(0, len(passe) or 1, 200):
                # Le verrou est repris A CHAQUE LOT, pas garde pour tout le rejeu : entre
                # deux lots, une reponse de liaison peut passer. C'est ce qui permet a une
                # page qui revient de veille d'obtenir sa preuve de vie sans attendre la fin
                # d'un rejeu de trois mille lignes — l'attente qui la faisait jeter la socket.
                async with plume:
                    await ws.send_str(json.dumps(
                        {"genre": "_histoire", "serie": self.serie,
                         "evenements": passe[i:i + 200]},
                        ensure_ascii=False, default=str,
                    ))
            # Le mot de la fin de la reprise. La page savait qu'elle etait rebranchee, elle ne
            # savait pas SUR QUOI : agent pret ou non, tour en cours ou non, combien de lignes
            # viennent d'etre rejouees. Rebrancher sur une session morte et rebrancher sur une
            # session qui travaille depuis dix minutes se ressemblaient trait pour trait.
            async with plume:
                await ws.send_str(json.dumps(
                    {**self._pouls(), "genre": "_bonjour", "rejoue": len(passe)},
                    ensure_ascii=False, default=str,
                ))
        except Exception as erreur:
            # Un rejeu qui echoue en silence laissait une socket ouverte et muette : la page
            # attend un « bonjour » qui ne viendra pas. On ferme, ce qui la fait rebrancher.
            log.warning("rejeu interrompu : %s", erreur)
            with contextlib.suppress(Exception):
                await ws.close(code=1011, message=b"rejeu interrompu")
        finally:
            # Dans tous les cas : sans ca, l'ecrivain attendrait pour toujours et la page
            # n'aurait plus un seul pouls.
            rejeu_fini.set()

    async def _flux(self, requete):
        # max_msg_size explicite : aiohttp borne les trames entrantes a 4 Mio par defaut, et
        # une trame au-dessus ne rend pas une erreur — elle FERME la socket. Coller une
        # sortie de test de quelques megaoctets aurait donc coupe la liaison au moment de
        # l'envoi, sans un mot, et la page aurait seulement vu une reconnexion.
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=64 * 1024 * 1024)
        await ws.prepare(requete)
        file: asyncio.Queue = asyncio.Queue(maxsize=500)
        self.clients[ws] = file
        # Trois taches, et la separation compte : le rejeu ecrit, l'ecrivain ecrit APRES lui,
        # et la lecture tourne tout du long. Les deux ecrivains sont sequentiels parce qu'on
        # ne peut pas ecrire a deux sur une WebSocket ; la lecture, elle, ne doit jamais
        # attendre, sinon une page qui sonde la liaison conclut qu'elle est morte.
        rejeu_fini = asyncio.Event()
        # Une seule plume pour cette socket. Deux coroutines qui appellent send_str dessus
        # entrelacent leurs trames des qu'une cede la main sur un drain, et une trame
        # entrelacee est un flux corrompu — que le navigateur sanctionne par une fermeture
        # 1006 sans un mot d'explication, puis une reconnexion, puis la meme corruption.
        plume = asyncio.Lock()
        rejeu = asyncio.create_task(self._rejouer(ws, rejeu_fini, plume))
        ecrivain = asyncio.create_task(self._ecrivain(ws, file, rejeu_fini, plume))

        async def repondre(charge: str):
            """Une reponse de LIAISON : elle double la file et le rejeu, et c'est voulu.

            Un accuse ou une preuve de vie n'a de valeur que tout de suite. La faire
            attendre la fin d'un rejeu, c'est repondre apres que la page a conclu que la
            liaison etait morte.
            """
            try:
                async with plume:
                    await ws.send_str(charge)
            except Exception:
                pass
        try:
            async for message in ws:
                if message.type in (WSMsgType.ERROR, WSMsgType.CLOSE):
                    break
                if message.type is WSMsgType.TEXT:
                    try:
                        ordre = json.loads(message.data)
                    except (ValueError, TypeError):
                        continue
                    nom = ordre.pop("cmd", None)
                    if not nom:
                        continue
                    # Le jeton n'appartient pas a la commande : il appartient a la LIAISON.
                    # On le retire avant de passer l'ordre a l'agent, qui n'a pas a le
                    # connaitre.
                    jeton = ordre.pop("jeton", None)
                    if jeton:
                        # Accuser AVANT d'executer, et toujours — y compris pour un doublon.
                        # C'est l'accuse qui retire le message de la file « en vol » de la
                        # page ; le refuser a un doublon laisserait la page le renvoyer
                        # indefiniment, ce qui est exactement le defaut qu'on corrige.
                        await repondre(json.dumps({"genre": "_recu", "jeton": jeton}))
                        if jeton in self._jetons_vus:
                            log.info("commande « %s » deja traitee (jeton %s), ignoree",
                                     nom, jeton)
                            continue
                        self._jetons_vus[jeton] = True
                        while len(self._jetons_vus) > 300:
                            self._jetons_vus.popitem(last=False)
                    if nom == "ping":
                        # Pas une commande : une question sur la liaison elle-meme. Une page
                        # qui revient d'une mise en veille ne peut PAS se fier a l'etat que
                        # lui montre le navigateur — une socket tuee par le systeme reste
                        # « ouverte » cote JavaScript, et tout ce qu'on y ecrit part dans le
                        # vide sans la moindre erreur. Seule une reponse prouve la liaison.
                        await repondre(json.dumps(self._pouls(), ensure_ascii=False))
                        continue
                    if nom == "trace":
                        # La page raconte son micro : chaque etape de l'ouverture, de
                        # l'enregistrement, de l'envoi. Quand « le micro ne marche plus »
                        # arrive sur un telephone, personne n'est devant la console : ce
                        # recit, dans le journal de l'agent — donc le filtre « log » de la
                        # page — est le seul temoin. Pas une commande : rien ne part a l'agent.
                        texte = ordre.get("texte") if isinstance(ordre, dict) else None
                        if isinstance(texte, str) and texte.strip():
                            log.info("page · %s", texte[:300])
                        continue
                    if nom == "ecoutee":
                        # Une reponse vient d'etre entendue. Ni un ordre a l'agent, ni un
                        # secret de la page : retenu sur le disque, et dit aux AUTRES pages
                        # — par le flux, donc une page qui se branche plus tard le sait
                        # aussi. L'accuse part toujours, meme pour un doublon : c'est lui qui
                        # permet a la page d'arreter de le redire.
                        ids = ordre.get("ids") if isinstance(ordre, dict) else None
                        neufs = ecoutees.noter(ids)
                        if neufs:
                            self.publier("ecoutee", ids=neufs)
                        await repondre(json.dumps(
                            {"genre": "ecoutee", "accuse": True,
                             "ids": [i for i in ids if isinstance(i, str)]
                             if isinstance(ids, list) else []}, ensure_ascii=False))
                        continue
                    if not self._on_commande:
                        # L'agent finit de demarrer : on garde la commande pour lui.
                        self._commandes_en_attente.append((nom, ordre))
                        continue
                    await self._executer(nom, ordre)
        finally:
            rejeu.cancel()
            ecrivain.cancel()
            self.clients.pop(ws, None)
        return ws

    async def demarrer(self):
        app = web.Application()
        app.router.add_get("/", self._page)
        app.router.add_get("/flux", self._flux)
        app.router.add_get("/etat.json", self._etat)
        app.router.add_get("/propositions.json", self._propositions)
        app.router.add_post("/proposition", self._proposition)
        app.router.add_post("/commande", self._commande)
        app.router.add_post("/image", self._image)
        app.router.add_get("/jointe", self._jointe)
        app.router.add_post("/audio", self._audio)
        app.router.add_post("/parler", self._parler)
        app.router.add_post("/parler/preparer", self._preparer_voix)
        app.router.add_get("/parler/{cle}", self._servir_voix)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        # Loopback only: this stream carries the content of your code.
        # Un agent laisse tourne garde le port : on le dit et on prend un autre, plutot
        # que de faire echouer toute la session sur un « address already in use ».
        #
        # Le repli saute CENT ports, et ce n'est pas un detail : les projets recoivent des
        # ports consecutifs a partir de 7800. Prendre « le suivant » revenait a prendre celui
        # du projet d'a cote — /talk/echec/ affichait alors la conversation de claude-talk,
        # travaillant dans le dossier de claude-talk, sous le nom d'echec, et le superviseur
        # y croyait. Cent plus loin, il n'y a personne.
        demande = self.port
        essais = [demande] + [demande + 100 + n for n in range(10)]
        for essai in essais:
            try:
                await web.TCPSite(self._runner, os.environ.get("VOIX_UI_HOTE", "127.0.0.1"), essai).start()
                self.port = essai
                break
            except OSError:
                continue
        else:
            raise RuntimeError(
                f"aucun port libre parmi {essais} — un agent est-il resté "
                f"lancé ? `pkill -f voix/agent.py`")
        # Le port REELLEMENT retenu, ecrit par celui qui le connait. Le lanceur ecrivait
        # celui qu'il avait demande : au moindre repli, le superviseur proxyfiait a cote.
        # Mais seulement pour l'agent a qui ce fichier appartient : tout ce qu'une
        # conversation lance herite de la variable. Le 23 decembre 2026, une suite de tests
        # lancee depuis une conversation y ecrivait le port de ses tableaux d'essai.
        fichier_port = os.environ.get("VOIX_UI_PORTFILE")
        if fichier_port and os.environ.get("VOIX_UI_PORT", str(demande)) == str(demande):
            try:
                pathlib.Path(fichier_port).write_text(f"{self.port}\n", encoding="utf-8")
            except OSError as erreur:
                print(f"  port non ecrit dans {fichier_port} : {erreur}")
        if self.port != demande:
            log_defaut = f"port {demande} occupé, tableau de bord sur {self.port}"
            print(f"  ATTENTION : {log_defaut}")
        url = f"http://127.0.0.1:{self.port}"
        if self.ouvrir:
            try:
                webbrowser.open(url)
            except Exception:
                pass
        return url

    async def arreter(self):
        for ws in list(self.clients):
            try:
                await ws.close()
            except Exception:
                pass
        self.clients.clear()
        if self._runner:
            await self._runner.cleanup()


PAGE = r"""<!doctype html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<title>claude-talk</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg%20xmlns%3D%27http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%27%20viewBox%3D%270%200%2032%2032%27%3E%3Cpath%20d%3D%27M15.13%2011.89Q15.38%207.50%2016.00%202.20Q16.62%207.50%2016.87%2011.89Z%20M17.30%2012.01Q19.12%209.54%2021.40%206.65Q20.03%2010.07%2018.81%2012.88Z%20M19.12%2013.19Q23.05%2011.21%2027.95%209.10Q23.67%2012.29%2019.99%2014.70Z%20M20.11%2015.13Q23.15%2015.47%2026.80%2016.00Q23.15%2016.53%2020.11%2016.87Z%20M19.99%2017.30Q23.67%2019.71%2027.95%2022.90Q23.05%2020.79%2019.12%2018.81Z%20M18.81%2019.12Q20.03%2021.93%2021.40%2025.35Q19.12%2022.46%2017.30%2019.99Z%20M16.87%2020.11Q16.62%2024.50%2016.00%2029.80Q15.38%2024.50%2015.13%2020.11Z%20M14.70%2019.99Q12.88%2022.46%2010.60%2025.35Q11.97%2021.93%2013.19%2019.12Z%20M12.88%2018.81Q8.95%2020.79%204.05%2022.90Q8.33%2019.71%2012.01%2017.30Z%20M11.89%2016.87Q8.85%2016.53%205.20%2016.00Q8.85%2015.47%2011.89%2015.13Z%20M12.01%2014.70Q8.33%2012.29%204.05%209.10Q8.95%2011.21%2012.88%2013.19Z%20M13.19%2012.88Q11.97%2010.07%2010.60%206.65Q12.88%209.54%2014.70%2012.01Z%27%20fill%3D%27%233aa8b8%27%2F%3E%3C%2Fsvg%3E">
<style>
:root{
  color-scheme:dark;
  --fond:#0e1116; --carte:#161b22; --bord:#272e37; --texte:#d7dde5; --faible:#8b949e;
  --toi:#3aa8b8; --voix:#3fb950; --pensee:#a371f7; --outil:#d29922; --erreur:#f85149;
  --permission:#ff7b72; --tour:#7f8da3;
  /* « ce qui est vif en ce moment » : le micro qui entend, la conversation courante, une
     jauge qui se remplit. Distinct de --toi (ce que TU dis) et de --voix (ce qu'il répond) :
     ici c'est l'état de l'application, pas un locuteur.
     Elle a manqué pendant six utilisations : var(--accent) n'était définie nulle part, donc
     les barres du micro devenaient TRANSPARENTES dès qu'on parlait — le rond paraissait vide
     au moment précis où il devait montrer quelque chose. Une variable CSS absente ne lève
     rien : elle rend la valeur initiale, et pour une couleur de fond c'est « invisible ». */
  --accent:#4fc3d4;
  /* La hauteur de la barre de saisie, declaree UNE fois. Trois elements reservent de la
     place au-dessus d'elle — le bas du flux, le bouton « suivre », la pile de notes — et
     chacun portait sa propre constante. Quand la barre est passee a deux lignes, les trois
     se sont retrouvees fausses en meme temps, et « suivre » a fini derriere la barre.
     14 haut + 52 (le champ) + 8 (l'interligne) + 48 (les boutons) + 20 bas = 142. */
  --barre:142px;
  /* La place que « suivre » prend au-dessus de la barre, quand il est affiche — zero
     sinon. Ecrite par le gestionnaire de defilement, qui mesure le bouton une fois
     visible plutot que de parier sur sa hauteur. Declaree ici parce qu'une variable
     absente ne leve rien : elle rend la valeur initiale, et le decalage serait mort. */
  --bouton-bas:0px;
  /* LA courbe de la page : elle part vite et se pose. Les scripts ont la meme (`COURBE`). */
  --doux:.22s cubic-bezier(.22,1,.36,1);
  /* « ça attend ta relecture » : la note contre la barre quand une dictée est retenue.
     L'ambre plutôt que le rouge — rien n'est cassé, quelque chose demande un geste. */
  --retenu:#d8a657;
  /* « ta reponse manque ». Le meme ambre que --retenu, et pour la meme raison : rien n'est
     casse, quelque chose attend un geste de ta part. Variable distincte parce que les deux
     marquent des objets differents — la barre de saisie d'un cote, une reponse de Claude de
     l'autre — et qu'on voudra peut-etre un jour en changer une sans l'autre. */
  --attend:#e3b341;

  /* ── L'echelle typographique ──────────────────────────────────────────────────────
     Il y avait DIX tailles dans cette feuille, de 10,5 a 15 px, posees une par une au
     fil des besoins : 10.5, 11, 11.5, 12, 12.5, 13, 13.5, 14, 14.5, 15. Dix tailles ne
     font pas une hierarchie, elles font un degrade — rien ne se detache parce que tout
     se ressemble a un demi-pixel pres.
     Cinq crans, et ils veulent dire quelque chose :
       --t-mot  ce qui se lit sans etre lu : heures, compteurs, etiquettes
       --t-cote ce qui accompagne : libelles, machinerie, details
       --t-lit  CE QU'ON VIENT LIRE — la reponse, la question, le message
       --t-fort un titre dans une reponse
     Le cran de lecture est le seul qui grandit sur telephone : c'est le seul qu'on lit
     vraiment, et c'est la que l'ecran est le plus petit. */
  --t-mot:11px; --t-cote:12.5px; --t-lit:14.5px; --t-fort:16px;
  /* L'interligne de lecture. 1,62 plutot que 1,55 : sur fond sombre les lettres claires
     « bavent » legerement (halation), et les lignes se collent. Un cran d'air repare ça
     sans etaler la page. */
  --lh:1.62;
  /* La MESURE : combien de caracteres par ligne avant que l'oeil perde le debut de la
     suivante. L'optimum connu est 60-75 ; la page n'en avait aucune, donc sur un ecran
     large une reponse s'etalait sur 140 caracteres — deux fois trop. Sans effet sur
     telephone, ou la largeur decide avant cette borne. */
  --mesure:72ch;
}
*{box-sizing:border-box}

/* Les barres de defilement natives cassaient l'ensemble : une gouttiere claire avec des
   fleches, au milieu d'une interface sombre. Fines, sans fleches, et de la couleur des
   bordures — elles se voient quand on les cherche et disparaissent sinon. */
*{scrollbar-width:thin;scrollbar-color:#39414d transparent}
::-webkit-scrollbar{width:10px;height:10px}
::-webkit-scrollbar-track{background:transparent}
::-webkit-scrollbar-thumb{background:#2f3641;border-radius:99px;
  border:3px solid transparent;background-clip:content-box}
::-webkit-scrollbar-thumb:hover{background:#454f5d;background-clip:content-box}
::-webkit-scrollbar-corner{background:transparent}
::-webkit-scrollbar-button{display:none}

/* Une interface qui bouge doit bouger doucement. Un seul reglage plutot qu'une transition
   recopiee sur chaque element — et 120 ms, assez pour etre percu, trop court pour attendre. */
button,select,summary,input,textarea,.q,.act,.pip,#etat,#travail{
  transition:background-color .12s ease,border-color .12s ease,color .12s ease,opacity .12s ease}
:focus-visible{outline:2px solid var(--toi);outline-offset:1px}
body{margin:0;background:var(--fond);color:var(--texte);
  font:14px/1.55 ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif}
header{position:sticky;top:0;z-index:5;background:#0e1116ee;backdrop-filter:blur(8px);
  border-bottom:1px solid var(--bord);padding:9px 16px;display:flex;gap:10px 14px;
  align-items:center;flex-wrap:wrap}
/* Le chemin du retour. La page est servie comme une destination parmi d'autres : sans lui,
   revenir a la liste des sessions demandait le bouton « precedent » du navigateur — qui
   n'existe pas quand la page tourne en plein ecran sur un telephone. */
#joindre{cursor:pointer;font-size:17px}
#jointes{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:6px}
#jointes[hidden]{display:none}
#jointes .jointe{position:relative;width:52px;height:52px;border-radius:9px;overflow:hidden;
  border:1px solid var(--bord);background:var(--carte)}
#jointes .jointe img{width:100%;height:100%;object-fit:cover;display:block}
#jointes .jointe.envoi{opacity:.45}
#jointes .jointe button{position:absolute;top:1px;right:1px;width:18px;height:18px;padding:0;
  border:0;border-radius:50%;background:#000000b0;color:#fff;font-size:11px;line-height:18px;
  cursor:pointer}
/* padding-right : la croix est posee en absolu dans le coin, et sans cette reserve elle se
   couche sur les derniers mots du message d'erreur — justement ceux qui disent quoi faire. */
#jointes .rate{border-color:var(--erreur);color:var(--erreur);font-size:9.5px;padding:3px;
  padding-right:21px;width:auto;max-width:150px;height:auto;line-height:1.3}
#retour{display:none;align-items:center;justify-content:center;width:30px;height:30px;
  border:1px solid var(--bord);border-radius:9px;color:var(--faible);text-decoration:none;
  font-size:16px;line-height:1;flex:none}
#retour[href]{display:inline-flex}
#retour:hover{border-color:#4b5563;color:var(--texte)}
/* Une zone ne se coupe pas en deux : ses elements se replient ensemble ou pas du tout. */
.zone{display:inline-flex;gap:8px;align-items:center;flex-wrap:nowrap}
.zone-direct{margin-left:auto}

/* Les conversations en parallele. Une seule ecoute a la fois : le micro est la seule
   ressource vraiment exclusive, et deux agents qui ecoutent transcrivent la meme phrase
   deux fois, chacun pour son Claude. */
#pupitre{display:inline-flex;gap:5px;align-items:center}
#pupitre:empty{display:none}
#pupitre a,#pupitre span.sess{border:1px solid var(--bord);border-radius:999px;
  padding:2px 9px;font-size:11.5px;color:var(--faible);text-decoration:none;
  white-space:nowrap;display:inline-flex;gap:5px;align-items:center}
#pupitre a:hover{border-color:#4b5563;color:var(--texte)}
/* Celle qu'on regarde : pleine. Celle qui ecoute : un point vert. Les deux se distinguent,
   parce qu'on peut regarder une conversation sans lui parler. */
#pupitre .moi{color:var(--texte);border-color:#4b5563;background:#1f242c;font-weight:650}
#pupitre .ecoute::before{content:"";width:6px;height:6px;border-radius:50%;
  background:var(--voix)}
#pupitre .muette::before{content:"";width:6px;height:6px;border-radius:50%;
  background:#3a424d}
#pupitre .parle::after{content:"◗";color:var(--voix);font-size:9px}
#pupitre button{background:transparent;border:1px solid var(--toi);border-radius:999px;
  color:#8fd6de;padding:2px 9px;font:inherit;font-size:11.5px;cursor:pointer;white-space:nowrap}
#pupitre button:hover{background:#0f2930}

/* Qui transcrit, en ce moment. C'est la premiere question qu'on se pose quand une
   transcription est mauvaise, et la reponse n'etait nulle part. */
#moteur{border:1px solid var(--bord);border-radius:999px;padding:2px 10px;font-size:11.5px;
  color:var(--faible);cursor:pointer;white-space:nowrap;display:none;
  gap:5px;align-items:center}
#moteur.montre{display:inline-flex}
#moteur:hover{border-color:#4b5563;color:var(--texte)}
#moteur.replie{border-color:var(--outil);color:#e3b341}

/* La version EN SERVICE. Deux caracteres au repos — « v0.5.1 » en gris, qu'on ne regarde
   pas — et c'est voulu : une information qui ne sert qu'en cas d'ecart ne doit rien couter
   a l'ecran le reste du temps. Des qu'un commit est ecrit sans etre en service, la pastille
   passe en orange et porte le nombre : c'est le seul moment ou elle demande a etre vue.
   Sur telephone le numero disparait et il ne reste que la puce coloree. */
#deploie{border:1px solid var(--bord);border-radius:999px;padding:2px 9px;font-size:11.5px;
  color:var(--faible);cursor:pointer;white-space:nowrap;display:inline-flex;
  gap:5px;align-items:center;font-variant-numeric:tabular-nums}
#deploie:hover{border-color:#4b5563;color:var(--texte)}
#deploie.vieux{border-color:var(--outil);color:#e3b341}
#deploie .pt{width:6px;height:6px;border-radius:999px;background:var(--faible);flex:none}
#deploie.vieux .pt{background:#e3b341}
/* La date se lit APRES le numero, et plus discretement que lui : on cherche d'abord
   « quelle version », et la date ne sert qu'a trancher entre deux numeros identiques. */
#deploie .quand{color:#6b7684;font-size:10.5px;font-weight:400}
#deploie.vieux .quand{color:#b08c3e}
#deploie:hover .quand{color:var(--faible)}
#deploie .quand:empty{display:none}
/* Poussee au bord droit du rang : entre elle et le nom de la conversation, tout l'espace
   disponible. Deux choses qu'on lit a des moments differents ne se mettent pas cote a cote. */
#coin-version{flex:0 0 auto;margin-left:auto}
#choix-deploie{left:auto;right:0}
/* Une largeur DONNEE, pas concedee par le contenu : `width:max-content` rendait un
   panneau different a chaque ouverture — large quand il n'y avait rien a dire, etrangle
   des que le numero de version s'allongeait. */
#choix-deploie{position:absolute;top:calc(100% + 8px);right:0;z-index:30;
  width:min(300px, calc(100vw - 24px));box-sizing:border-box;
  background:var(--carte);border:1px solid var(--bord);border-radius:10px;padding:11px 13px;
  box-shadow:0 12px 32px #00000080;font-size:11.5px;color:var(--faible);line-height:1.5}
#choix-deploie[hidden]{display:none}
#choix-deploie b{color:var(--texte)}
#choix-deploie .maj{margin-top:10px;width:100%;padding:8px 10px;border-radius:7px;
  border:1px solid var(--outil);background:#e3b34118;color:#e3b341;font-weight:600;
  font-size:13px;min-height:40px;cursor:pointer}
#choix-deploie .maj:hover{background:#e3b34130}
#choix-deploie .maj[disabled]{opacity:.5;cursor:default}

/* Repartir tout seul au retour du quota. Gris quand c'est permis — l'ordinaire ne se
   signale pas —, ambre et barre quand c'est coupe : c'est la l'etat qu'on oublierait. */
#reprise{border:1px solid var(--bord);border-radius:999px;padding:2px 10px;background:none;
  color:var(--faible);cursor:pointer;display:inline-flex;align-items:center;
  min-height:22px;box-sizing:border-box}
#reprise:hover{border-color:#4b5563;color:var(--texte)}
#reprise.coupee{border-color:#d8a65755;background:#d8a6571a;color:var(--attend)}
#reprise svg{width:14px;height:14px;display:block;fill:none;stroke:currentColor;
  stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
#choix-reprise{position:absolute;top:calc(100% + 8px);right:0;z-index:30;
  width:min(320px, calc(100vw - 24px));box-sizing:border-box;
  background:var(--carte);border:1px solid var(--bord);border-radius:10px;padding:8px 13px 12px;
  box-shadow:0 12px 32px #00000080;font-size:12px;color:var(--faible);line-height:1.5}
#choix-reprise[hidden]{display:none}
#choix-reprise .inter{display:flex;align-items:center;gap:12px;width:100%;min-height:44px;
  padding:4px 0;background:none;border:0;color:var(--texte);font-size:13px;font-weight:600;
  text-align:left;cursor:pointer}
#choix-reprise .inter .lib{flex:1 1 auto}
#choix-reprise .rail{flex:0 0 auto;width:42px;height:24px;border-radius:999px;
  background:#ffffff1c;position:relative;transition:background var(--doux)}
#choix-reprise .rail::after{content:"";position:absolute;top:3px;left:3px;width:18px;height:18px;
  border-radius:999px;background:#cfd6de;transition:transform var(--doux)}
#choix-reprise [aria-checked="true"] .rail{background:#3f7d58}
#choix-reprise [aria-checked="true"] .rail::after{transform:translateX(18px)}
#choix-reprise .gen{margin-top:8px;color:var(--attend)}

/* Le bouton des conversations n'avait AUCUN style propre : il héritait du bouton générique et
   détonnait à côté des pastilles de l'en-tête, plus grand et plus dur. Même forme que
   #moteur — c'est la forme de référence ici, et deux éléments voisins qui font la même chose
   (ouvrir un panneau) doivent se ressembler.
   Le chiffre est mis en avant dans le libellé plutôt que le mot : c'est lui qu'on lit. */
#convs{border:1px solid var(--bord);border-radius:999px;padding:2px 10px 2px 8px;
  font-size:11.5px;color:var(--faible);cursor:pointer;white-space:nowrap;
  display:inline-flex;gap:5px;align-items:center;background:none;font-family:inherit;
  transition:border-color .15s,color .15s,background .15s}
#convs:hover{border-color:#4b5563;color:var(--texte);background:#1a1f27}
/* Borne + ellipse : le titre est genere par un modele, donc sa longueur ne se controle pas
   depuis ici. Sans borne, un titre bavard elargissait l'en-tete et poussait les pastilles de
   quota hors de vue. */
#convs b{color:var(--texte);font-weight:650;max-width:230px;overflow:hidden;
  text-overflow:ellipsis;white-space:nowrap}
#convs .rond{width:7px;height:7px;border-radius:50%;background:var(--accent);flex:none}
#moteur::before{content:"";width:6px;height:6px;border-radius:50%;background:var(--voix)}
#moteur.replie::before{background:var(--outil)}

/* Le choix du moteur : une liste avec ce que donne chaque palier gratuit. Sans cette
   information, choisir revient a tirer au sort. */
.avec-choix{position:relative;display:inline-flex}
/* Ancré à DROITE et borné à la fenêtre. Ancré à gauche avec une largeur minimale de 430 px,
   il dépassait de 124 px — mesuré — et élargissait la page entière : on se retrouvait à
   défiler latéralement sans raison, avec une partie du contenu cachée. Un panneau flottant ne
   doit jamais pouvoir agrandir la page qui le porte.
   `max-height` + défilement interne : le même raisonnement en vertical, neuf moteurs sur un
   petit écran sortaient par le bas sans qu'on puisse les atteindre. */
#choix-moteur{position:absolute;top:calc(100% + 8px);right:0;z-index:30;
  width:max-content;max-width:min(430px, calc(100vw - 32px));
  max-height:min(70vh, 620px);overflow-y:auto;
  background:var(--carte);border:1px solid var(--bord);border-radius:10px;padding:11px 13px;
  box-shadow:0 12px 32px #00000080;font-size:11.5px;color:var(--faible)}
#choix-moteur[hidden]{display:none}
#choix-moteur .m{display:grid;grid-template-columns:22px minmax(0,1fr) auto;gap:8px;
  align-items:baseline;padding:4px 3px;border-radius:5px}
#choix-moteur .m:hover{background:#1f242c}
#choix-moteur .nom{color:var(--texte);font-weight:650}
#choix-moteur .quoi{color:var(--faible)}
#choix-moteur .rang{color:#5a636e;font-variant-numeric:tabular-nums}
#choix-moteur .absent{opacity:.5}
#choix-moteur .jauge{height:3px;border-radius:2px;background:#252b34;margin-top:5px;
  overflow:hidden}
#choix-moteur .jauge i{display:block;height:100%;background:var(--accent);
  transition:width .4s ease}
#choix-moteur .jauge.tendu i{background:#d8a657}
#choix-moteur .jauge.vide i{background:#c9605e}
#choix-moteur .reste{color:var(--faible);font-variant-numeric:tabular-nums;
  white-space:nowrap;text-align:right}
#choix-moteur .reste b{color:var(--texte);font-weight:650}
#choix-moteur .reste .vide{color:#c9605e;font-weight:650}
/* « en cours » : ce moteur est en train de consommer, là, maintenant. Sans ce repère, un
   chiffre qui monte tout seul ressemble à une erreur d'affichage. */
#choix-moteur .reste .vif{color:var(--accent);font-weight:650}

/* Le sélecteur de conversations. Volontairement proche d'une liste de messagerie plutôt que
   d'un tableau : on choisit une conversation en la RECONNAISSANT, pas en lisant sa fiche
   technique. D'où la dernière phrase dite en évidence, et l'horodatage en retrait. */
#choix-conv{position:absolute;top:calc(100% + 8px);right:0;z-index:30;
  width:min(560px, calc(100vw - 32px));max-height:min(64vh, 560px);overflow-y:auto;
  background:var(--carte);border:1px solid var(--bord);border-radius:12px;
  padding:8px;font-size:12.5px;box-shadow:0 14px 40px #0009}
#choix-conv[hidden]{display:none}
#choix-conv .c{display:block;width:100%;text-align:left;background:none;border:0;
  border-radius:9px;padding:9px 11px;cursor:pointer;color:inherit;font:inherit;
  border-left:2px solid transparent}
#choix-conv .c:hover{background:#1f242c}
#choix-conv .c.active{border-left-color:var(--accent);background:#1b2027}
#choix-conv .c.morte{opacity:.45}
#choix-conv .haut{display:flex;justify-content:space-between;gap:10px;align-items:baseline}
/* Une pastille d'état à gauche du nom. La FORME porte l'information autant que la couleur —
   pleine, creuse, barrée — pour que ça reste lisible sans distinguer les teintes. */
#choix-conv .etat{display:inline-block;width:9px;height:9px;border-radius:50%;
  margin-right:7px;flex:none;vertical-align:baseline;border:1.5px solid var(--faible)}
#choix-conv .etat.vit{background:var(--accent);border-color:var(--accent);
  box-shadow:0 0 0 3px #4fc3d426}
#choix-conv .etat.close{background:transparent;border-color:#4a525e}
#choix-conv .etat.coupee{background:transparent;border-color:#d8a657;
  border-style:dashed}
#choix-conv .etat.prise{background:#6b7480;border-color:#6b7480}
#choix-conv .c{position:relative}
/* Le nombre de reprises est une information de densité, pas une phrase : une puce compacte
   se lit d'un coup, « repris 7 fois » noyé dans une ligne de métadonnées non. */
#choix-conv .repr{display:inline-block;background:#252b34;border-radius:5px;
  padding:1px 6px;margin-left:6px;color:var(--faible);font-size:11px}
#choix-conv .nom{color:var(--texte);font-weight:650}
#choix-conv .quand{color:var(--faible);white-space:nowrap;font-variant-numeric:tabular-nums}
#choix-conv .dit{color:var(--faible);margin-top:3px;line-height:1.45;
  display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
#choix-conv .meta{color:#5a636e;margin-top:3px}
#choix-conv .ici{color:var(--accent)}
/* « elle attend ta reponse ». Le bord ambre plutot qu'une pastille de plus : la pastille
   d'etat dit deja si la conversation est vivante, et empiler deux ronds a lire ferait
   deviner lequel veut dire quoi. `.active` garde la priorite sur le bord — savoir ou l'on
   EST passe avant savoir ou l'on doit retourner. */
#choix-conv .c.attend{border-left-color:var(--attend)}
#choix-conv .c.attend.active{border-left-color:var(--accent)}
#choix-conv .att{color:var(--attend);font-weight:650}
/* Le compteur dans le bouton du haut : discret, mais il ne disparait pas. */
#convs .att{color:var(--attend);font-weight:700}
#choix-conv .titre{color:#5a636e;padding:8px 11px 4px;letter-spacing:.02em}
/* L'action est distincte des entrées de liste : bordée en pointillé, sans pastille d'état.
   La mêler aux conversations existantes ferait cliquer dessus par erreur. */
#choix-conv .c.neuve{border:1px dashed #3a4250;border-left-width:1px;margin-bottom:4px}
#choix-conv .c.neuve .nom{color:var(--accent)}
#choix-conv .c.neuve .plus{display:inline-block;width:15px;text-align:center;font-weight:700}
#choix-conv .pied{border-top:1px solid var(--bord);margin-top:8px;padding:9px 11px 4px;
  color:var(--faible);line-height:1.5}
#choix-moteur .pied{border-top:1px solid var(--bord);margin-top:8px;padding-top:8px;
  line-height:1.5}
#choix-moteur .pied b{color:var(--texte)}
/* Le nom de la conversation dans le titre : cache sur grand ecran, ou la pastille des
   conversations le porte deja a quelques centimetres. L'afficher deux fois ne dirait rien de
   plus et prendrait la place ou tiennent le modele et l'effort. */
#ou{display:none}
/* Une rangee qui ne se coupe pas : c'est elle qui garantit que le titre et l'etat restent
   cote a cote. Sur grand ecran elle ne change rien — ils y tenaient deja. */
.rang-titre{display:flex;align-items:center;gap:10px;min-width:0;flex:1 1 auto;
  flex-wrap:nowrap}
h1{font-size:14px;margin:0;font-weight:650;letter-spacing:.02em;
  display:flex;gap:8px;align-items:center}

/* La marque de l'application : une gerbe radiale aux rayons inégaux. Même famille visuelle
   que l'éclat de Claude, sans en être une copie — et les longueurs alternées donnent la
   lecture « une voix qui rayonne », qui appartient à cette application.
   Elle ne bouge pas. Une identité n'a pas de raison de tourner : le mouvement veut dire
   « quelque chose se passe », et le dire en permanence, c'est ne plus rien dire. L'état du
   travail est porté par .spin, en bas, et par lui seul. */
.marque{width:17px;height:17px;flex:none;color:var(--toi)}
.marque path{fill:currentColor}
#cogitation .marque{color:var(--pensee)}

/* L'indicateur d'activité, distinct de la marque : un simple arc qui tourne. Il ne
   ressemble pas au logo, justement parce qu'il ne dit pas la même chose. */
.spin{width:11px;height:11px;flex:none;border:1.7px solid #ffffff26;
  border-top-color:currentColor;border-radius:50%;
  animation:tourne .75s linear infinite}

/* Le bandeau de cogitation, posé juste au-dessus de la barre de saisie. En position absolue
   pour qu'il apparaisse et disparaisse sans jamais pousser le contenu du flux.

   « suivre » visait le meme creux : les notes partent de la gauche, le bouton est colle a
   droite, et sur un telephone une note un peu longue — « rebranché — 3 messages renvoyés »
   — traversait toute la largeur et passait SOUS le bouton, qui la recouvrait. On empile
   donc verticalement des que le bouton est la. Sa hauteur est mesuree au moment ou il
   s'affiche, pas ecrite ici : une constante de plus aurait vieilli comme les trois
   precedentes. */
#pile-barre{position:absolute;bottom:100%;left:16px;right:16px;
  margin-bottom:calc(8px + var(--bouton-bas, 0px));
  display:flex;flex-direction:column;align-items:flex-start;gap:6px;pointer-events:none}
#pile-barre > *{pointer-events:auto;max-width:100%}
/* L'etat a gauche et la fleche a droite tiennent sur UNE ligne, contre la barre : trois
   pastilles de trois styles, en escalier, couvraient trois lignes de conversation. L'etat est
   toujours le dernier (`order`), une erreur s'empile au-dessus, et aucune des deux ne va
   jusqu'a la fleche (52 px). */
#cogitation,#note-barre{display:flex;gap:8px;align-items:center;min-height:36px;
  background:var(--carte);border:1px solid var(--bord);font-size:13px;line-height:1.35}
#cogitation{order:1;border-radius:18px;padding:5px 14px 5px 11px;color:var(--pensee)}
#pile-barre > :is(#cogitation,#note-barre){max-width:calc(100% - 52px)}
#cogitation[hidden]{display:none}
/* Une seule pastille a gauche a la fois : une note passagere (« relis, puis envoie ») prend la
   place de l'etat le temps qu'elle vit, au lieu de s'empiler dessus. Une erreur, elle, reste
   a l'ecran : elle ne doit pas cacher l'etat pour autant. */
#pile-barre:has(#note-barre:not([hidden],.collante)) #cogitation{display:none}
/* La tache en cours, sous la mesure, quand on a remonte le fil ET qu'on touche la pastille.
   Affichee d'office, elle couvrait trois lignes de ce qu'on etait remonte lire. Une phrase se
   lit en entier : elle passe a la ligne, elle ne se coupe pas. */
#cogitation.touchable{position:relative;cursor:pointer}
#cogitation.touchable::before{content:"";position:absolute;inset:-7px 0}
#cogitation:has(#cogite-tache:not([hidden])){flex-wrap:wrap;padding-block:8px}
#cogite-tache{flex:1 0 100%;min-width:0;font-size:13px;line-height:1.4;color:#aeb8c4}
#cogite-tache[hidden]{display:none}
#cogite-tache b{display:block;font-weight:600;color:var(--texte)}

/* La note de la barre : pourquoi ce texte est là et ce qu'on en attend. Placée contre la
   barre, du côté opposé à l'indicateur d'activité pour qu'ils puissent coexister. Elle
   s'efface d'elle-même : une explication qui reste affichée alors que la situation a changé
   devient un mensonge. */
/* Les propositions. La pastille emprunte la forme de #convs — c'est une entree du meme
   rang, elle doit s'y lire comme les autres — et sa couleur a celle de l'attente : ce qui
   attend une reponse de moi porte deja cette teinte dans la liste des conversations. */
#props{border:1px solid #d8a65755;border-radius:999px;padding:2px 10px;background:#d8a6571a;
  color:var(--attend);font-weight:650;cursor:pointer;display:inline-flex;align-items:center;
  gap:5px;font-size:11.5px;line-height:1.6;
  /* Rien en attente, le bouton ne porte qu'une icone de 13 px : sans plancher il se
     tassait a 19 px de haut, sous la cible mesuree par test_rendu. Le texte le tenait
     debout avant qu'on remplace le caractere par un dessin. */
  min-height:22px;box-sizing:border-box}
#props:hover{border-color:var(--attend);background:#d8a65728}
#props[hidden]{display:none}
#props .nb{font-variant-numeric:tabular-nums;margin-left:5px}
/* L'icone. Premiere version : un losange « ◇ », verdict a l'usage le 30 novembre 2026 —
   « je ne le trouve pas tres joli ». Il avait raison, et la raison tient en un mot : un
   losange ne represente rien. Il fallait deviner, et une fois devine il ne rappelait rien.
   Ce qui est dans ce panneau est une LISTE de choses a traiter, dont certaines se cochent :
   le dessin le dit maintenant, a la taille ou on le voit. En trait, pas en plein — le
   bouton est deja cercle et colore, une icone pleine ferait une seconde tache. */
#props .ico-prop{width:13px;height:13px;display:block;flex:0 0 auto}
#props .ico-prop path{stroke:currentColor;fill:none;stroke-width:1.7;
  stroke-linecap:round;stroke-linejoin:round}
/* Rien en attente : le bouton RESTE, mais il se tait. Il reprend la grammaire grise de
   #deploie plutot que de disparaitre — un bouton qui n'est pas au meme endroit d'une fois
   sur l'autre ne devient jamais un reflexe, et la question « qu'est-ce que j'ai laisse en
   plan ? » se pose justement les jours ou la reponse est « rien, je crois ». */
#props.calme{border-color:var(--bord);background:none;color:var(--faible);font-weight:500}
#props.calme:hover{border-color:#4b5563;color:var(--texte)}
/* Ancre a GAUCHE du bouton, parce que le bouton a change de rangee : dans la zone des
   controles il se tient dans le tiers gauche de l'en-tete, et un panneau de 460 px aligne
   sur son bord droit partirait hors de l'ecran par la gauche. Sur telephone la rangee
   s'aligne a droite, et l'ancre repasse a droite (voir le bloc <= 760px). */
#choix-prop{position:absolute;top:calc(100% + 8px);left:0;z-index:30;
  /* Largeur POSEE, pas deduite du contenu. En max-content elle dependait de la plus longue
     ligne du moment : le panneau changeait de largeur a chaque ouverture, et sur telephone
     il se calait sur ce que le contenu acceptait de ceder. box-sizing parce que le padding
     de 12 px ferait sinon deborder la fenetre de 24 px exactement. */
  width:min(460px, calc(100vw - 20px));box-sizing:border-box;
  max-height:min(70vh, 620px);overflow-y:auto;
  background:var(--carte);border:1px solid var(--bord);border-radius:10px;padding:10px 12px;
  box-shadow:0 12px 32px #00000080;font-size:11.5px;color:var(--faible)}
#choix-prop[hidden]{display:none}
#choix-prop .p{border-left:2px solid #d8a65766;padding:7px 9px;border-radius:0 6px 6px 0}
#choix-prop .p+.p{margin-top:6px;border-top:1px solid #ffffff10}
#choix-prop .quoi{color:var(--texte);line-height:1.5;white-space:pre-wrap}
/* « att » et pas « q » : .q est deja la pastille de quota de l'en-tete, et elle porte
   display:inline-flex + white-space:nowrap. Une ligne de ce panneau qui s'appelait « q »
   devenait donc une boite inline dont les enfants se serraient a leur largeur minimale —
   mesure du 30 novembre 2026 sur un telephone : le texte tombait a 70 px de large sur
   13 lignes, pendant que la ligne voisine, elle, en faisait 404. Deux classes d'une lettre
   dans deux coins de la page finissent toujours par se rencontrer. */
#choix-prop .p.att{border-left-color:#7aa2d8aa}
#choix-prop .p.cr{border-left-color:#7aa2d8aa}
#choix-prop .p.nf{border-left-color:#6fbf8aaa}
/* De quoi il s'agit, AU-DESSUS de la ligne et pas dedans. Une pastille lue avant le titre
   dit en un mot s'il s'agit d'ajouter ou de reparer — « j'ai l'impression que c'est pas
   clairement des fonctionnalites proposees ou des corrections proposees ». Le bord gauche
   de la carte porte la meme couleur : sur telephone, on balaie la colonne des bords bien
   avant de lire les mots. */
#choix-prop .tete{display:flex;gap:7px;align-items:baseline;flex-wrap:wrap;margin-bottom:3px}
#choix-prop .g{font-size:10px;letter-spacing:.05em;text-transform:uppercase;font-weight:700;
  padding:2px 6px;border-radius:4px;white-space:nowrap}
#choix-prop .g.nf{color:#9fe0ad;background:#6fbf8a1f;border:1px solid #6fbf8a3d}
#choix-prop .g.cr{color:#9cc3f0;background:#7aa2d81f;border:1px solid #7aa2d83d}
#choix-prop .g.qu{color:#e0c48a;background:#d8a6571f;border:1px solid #d8a6573d}
#choix-prop .ou{color:#5a636e}
/* Pourquoi, puis ce que ça change. Les deux phrases qui manquaient : sans elles une ligne
   relue trois semaines apres ne dit ni si elle vaut encore quelque chose, ni ce qu'on
   gagne a l'envoyer. Elles sont plus petites que le titre et plus grandes que la meta :
   on les lit en second, jamais en premier, mais on les lit. */
#choix-prop .pq{color:#8a949f;line-height:1.5;margin-top:4px}
#choix-prop .ef{color:#9fb8a6;line-height:1.5;margin-top:3px}
#choix-prop .meta{color:#5a636e;margin-top:4px;display:flex;gap:8px;align-items:center;
  flex-wrap:wrap}
/* Le passage d'ou la ligne vient. Replie par defaut : la liste se lit d'un coup d'oeil, et
   quatre paragraphes deplies d'office en feraient un mur. Mais il est LA, a un doigt — « des
   fois je n'arrive pas a comprendre de quoi ca parle », et il n'y avait alors nulle part ou
   aller le chercher que la conversation d'origine. */
#choix-prop .ctxb{background:none;border:0;padding:2px 4px;margin:0;cursor:pointer;
  color:#7f8a96;font-size:11px;font-family:inherit;text-decoration:underline;
  text-decoration-color:#7f8a9655;text-underline-offset:3px}
#choix-prop .ctxb:hover{color:var(--texte)}
#choix-prop .ctx{margin-top:6px;padding:7px 9px;border-radius:6px;background:#00000033;
  border:1px solid #ffffff0f;color:var(--faible);line-height:1.55;white-space:pre-wrap;
  font-size:11px;max-height:220px;overflow-y:auto}
/* Ce qui est deja tranche. Visible, mais clairement en-dessous : on vient ici pour ce qui
   attend, et on descend seulement quand on cherche « le truc que j'ai ecarte trop vite ».
   Ecarter est le geste le plus rapide des trois, donc celui qu'on rate. */
#choix-prop .deja{margin-top:10px;padding-top:8px;border-top:1px solid var(--bord)}
/* Replie derriere un bouton. « C'est vraiment un truc d'archives, au cas ou j'aurais
   clique sans faire expres — ce n'est pas un cas nominal. » Deplie d'office, il poussait
   vers le bas ce qui attend vraiment, et c'est ca qu'on vient voir. */
#choix-prop .arch{margin-top:9px;padding-top:8px;border-top:1px solid var(--bord)}
#choix-prop .arch > button{background:none;border:0;padding:4px 2px;cursor:pointer;
  color:#5a636e;font-size:11px;font-family:inherit}
#choix-prop .arch > button:hover{color:var(--texte)}
#choix-prop .titre-deja{color:#5a636e;font-size:10.5px;letter-spacing:.06em;margin-bottom:5px}
#choix-prop .p.fini{border-left-color:#3a434e;opacity:.78}
#choix-prop .p.fini:hover{opacity:1}
#choix-prop .p.fini.ok{border-left-color:#3f7d58}
#choix-prop .p.fini .quoi{color:var(--faible)}
/* Trois cibles de 40 px, cote a cote : c'est un panneau qu'on ouvre au doigt, et une
   action qu'on rate la premiere fois est une action qu'on ne refait pas. */
#choix-prop .actes{display:flex;gap:6px;margin-top:7px}
#choix-prop .actes button{flex:1;min-height:40px;border:1px solid var(--bord);border-radius:7px;
  background:#1b2027;color:var(--texte);font-size:11.5px;cursor:pointer;padding:0 6px}
#choix-prop .actes button:hover{background:#222932;border-color:#4b5563}
#choix-prop .actes .faire{border-color:#3e7a4e;color:#9fe0ad}
#choix-prop .actes .ecarter{color:var(--faible)}
/* Une seule action sur une ligne deja tranchee : elle ne prend pas toute la largeur, sinon
   elle a l'air aussi importante que les trois du haut — elle ne sert qu'a reparer. */
#choix-prop .p.fini .actes button{flex:0 0 auto;min-height:34px;padding:0 12px;
  color:var(--faible);font-size:11px}
#choix-prop .vide{padding:10px 4px;text-align:center}
#choix-prop .pied{border-top:1px solid var(--bord);margin-top:8px;padding:8px 2px 2px;
  color:#5a636e;line-height:1.5}
/* Dans le flux, la phrase qui PROPOSE. Premiere version : un fond ambre et un pointille
   dessous. Verdict a l'usage, le 22 novembre 2026 — « je trouve ça assez moche ». Il avait
   raison, et la raison est connue : un surlignage pose DEUX marques (une surface et un
   trait) la ou une suffit, et le pointille est la texture du correcteur orthographique —
   l'oeil y lit « erreur », pas « regarde ».
   Il reste donc une seule marque : un trait continu, fin, sous la phrase, qui evite les
   jambages. C'est la marque d'un lecteur au crayon, et elle accroche l'oeil de quelqu'un
   qui fait defiler sans lire — ce qui est tout ce qu'on lui demande. */
.prop{text-decoration:underline;text-decoration-color:#d8a657b0;
  text-decoration-thickness:1.5px;text-underline-offset:3px;
  text-decoration-skip-ink:auto}

/* Le panneau de liaison. Pleine largeur au-dessus de la barre, parce qu'une panne de
   liaison concerne toute la page et pas un coin de celle-ci. Deux teintes seulement :
   ambre tant que ça se repare tout seul, rouge quand le geste revient a l'utilisateur. */
#liaison{align-self:stretch;display:flex;flex-direction:column;gap:5px;
  background:var(--carte);border:1px solid var(--retenu);border-left:3px solid var(--retenu);
  border-radius:10px;padding:9px 12px;font-size:13px;color:var(--texte)}
#liaison[hidden]{display:none}
#liaison.perdu{border-color:var(--erreur);border-left-color:var(--erreur)}
#liaison .l-tete{display:flex;gap:8px;align-items:center}
#liaison .l-point{width:8px;height:8px;border-radius:50%;background:var(--retenu);flex:none;
  animation:battre 1.6s ease-in-out infinite}
#liaison.perdu .l-point{background:var(--erreur);animation:none}
#liaison strong{font-size:13.5px}
#l-dit{color:var(--faible);line-height:1.45}
/* La cause technique : presente, mais a sa place — on la lit si on la cherche, elle ne
   mange pas la phrase qui dit quoi faire. */
#l-cause{font:11.5px/1.4 ui-monospace,monospace;color:#6b7684;
  white-space:pre-wrap;word-break:break-word}
#l-cause:empty{display:none}
#l-actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:2px}
#l-actions:empty{display:none}
/* 9 px de haut de padding : la cible tactile fait alors ~35 px, et ~41 px sur telephone
   (voir la feuille etroite). Un bouton de panne qu'on rate deux fois sur trois ne repare
   rien — c'est le moment ou l'on est le moins patient. */
#l-actions button{font:600 12.5px system-ui,sans-serif;padding:9px 14px;border-radius:999px;
  border:1px solid var(--bord);background:var(--fond);color:var(--texte);cursor:pointer}
#l-actions button.premier{border-color:var(--voix);color:var(--voix)}
#l-actions button[disabled]{opacity:.55;cursor:default}
@keyframes battre{0%,100%{opacity:1}50%{opacity:.35}}

/* La mise a jour, suivie de l'appui jusqu'au retour. Elle ne se disait qu'au fond d'un
   panneau ferme : « en cours », sans etape, sans duree, sans raison d'attendre. */
#maj-bande{align-self:stretch;box-sizing:border-box;display:flex;flex-direction:column;gap:7px;
  background:var(--carte);border:1px solid var(--bord);border-left:3px solid var(--voix);
  border-radius:10px;padding:10px 12px;font-size:13px;line-height:1.45;color:var(--texte)}
#maj-bande[hidden]{display:none}
#maj-bande.majb-finie{border-left-color:var(--accent)}
#maj-bande.majb-echec{border-color:var(--erreur);border-left-color:var(--erreur)}
.majb-tete{display:flex;gap:10px;align-items:baseline;justify-content:space-between}
.majb-tete strong{font-size:14px;min-width:0;overflow-wrap:anywhere}
#majb-duree{flex:none;color:var(--faible);font-variant-numeric:tabular-nums}
#majb-etapes{display:flex;gap:6px}
#majb-etapes[hidden]{display:none}
#majb-etapes span{flex:1 1 auto;padding-top:5px;border-top:3px solid var(--bord);
  color:var(--faible);white-space:nowrap}
#majb-etapes span.majb-faite{border-top-color:var(--accent)}
#majb-etapes span.majb-ici{border-top-color:var(--voix);color:var(--texte);font-weight:600;
  animation:battre 1.6s ease-in-out infinite}
#majb-dit{color:var(--faible);overflow-wrap:anywhere}
#majb-actions{display:flex;flex-wrap:wrap;gap:8px}
#majb-actions:empty{display:none}
#majb-actions button{font:600 13px system-ui,sans-serif;min-height:40px;padding:0 16px;
  border-radius:999px;border:1px solid var(--bord);background:var(--fond);
  color:var(--texte);cursor:pointer}
#majb-actions button.premier{border-color:var(--voix);color:var(--voix)}
#majb-actions button[disabled]{opacity:.55;cursor:default}

#note-barre{border-radius:18px;padding:5px 14px;color:var(--retenu);
  opacity:0;transition:opacity .25s ease;pointer-events:none}
#note-barre.montre{opacity:1}
#note-barre[hidden]{display:none}

/* Le message qui attend la fin de la lecture. Il PART bien — LiveKit le met en file derrière
   la parole en cours — mais la barre se vidait aussitôt et aucune ligne n'apparaissait avant
   plusieurs secondes : le texte semblait s'être évaporé. Le montrer en grisé dit les deux
   choses qui manquaient, qu'il existe encore et pourquoi il ne part pas tout de suite. */
/* La file : ce qui partira tout seul a la fin du tour. Meme grammaire que « en vol » —
   une pile de lignes, chacune avec ce qu'on peut en faire — parce que c'est la meme
   question posee a l'ecran : « ce texte existe encore, et voila ou il en est ». */
#file{align-self:stretch;display:flex;flex-direction:column;gap:6px;
  background:var(--carte);border:1px solid var(--bord);border-left:2px solid var(--voix);
  border-radius:10px;padding:9px 13px;font-size:12.5px;color:var(--faible);max-width:1100px;
  /* Une pause de quota se remplit de taches : sans borne, la pile chassait la barre de
     saisie et la conversation hors de l'ecran. */
  max-height:34vh;overflow-y:auto;overscroll-behavior:contain}
#file[hidden]{display:none}
#file .f{flex:none;display:flex;gap:9px;align-items:center;flex-wrap:wrap}
#file .quoi{flex:none;color:var(--voix);white-space:nowrap}
/* 13 px, pas les 12,5 du bandeau voisin : c'est la TACHE qu'on vient de poser, et on la
   relit pour decider si on la corrige ou si on la laisse partir. Le plancher du projet est
   13 px pour ce qui se lit, et ici il se lit vraiment. */
#file .dit{color:#9aa4b0;flex:1;min-width:0;font-size:13px;line-height:1.45;
  display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
/* 40 px de haut, pas 24 : ce sont des cibles tactiles, et on les presse pour corriger une
   phrase qu'on vient de dicter — c'est-a-dire en marchant. */
#file button{background:transparent;color:var(--texte);border:1px solid var(--bord);
  border-radius:999px;padding:4px 11px;font:inherit;font-size:13px;cursor:pointer;
  min-height:40px}
#file button:hover{border-color:var(--toi);color:#8fd6de}
/* Ce qui RETIENT la file, quand quelque chose la retient. En orange et sur sa propre
   ligne : c'est la seule chose a lire quand on se demande pourquoi rien ne part. */
#file .bloque{color:var(--outil);flex:none;font-size:13px;line-height:1.4}
#en-attente,#en-vol{align-self:stretch;
  display:flex;gap:9px;align-items:flex-start;background:var(--carte);
  border:1px solid var(--bord);border-left:2px solid var(--voix);border-radius:10px;
  padding:9px 13px;font-size:12.5px;color:var(--faible);max-width:1100px}
#en-attente[hidden],#en-vol[hidden]{display:none}
#en-vol{flex-direction:column;gap:6px;border-left-color:var(--toi)}
#en-vol .vol{display:flex;gap:9px;align-items:center;flex-wrap:wrap}
#en-vol .vol .quoi{flex:none;color:var(--toi)}
#en-vol .vol.tarde .quoi{color:var(--erreur)}
#en-vol .vol button{background:transparent;color:var(--texte);border:1px solid var(--bord);
  border-radius:999px;padding:4px 11px;font:inherit;font-size:12px;cursor:pointer;min-height:32px}
#note-barre.collante{border-color:var(--erreur);color:#ffb3ad;cursor:pointer}
#en-attente .dit,#en-vol .dit{color:#9aa4b0;flex:1;min-width:0;
  display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
#en-attente .quoi{color:var(--voix);white-space:nowrap;flex:none}
#cogitation .marque{color:var(--pensee)}
/* La mesure devant, le mot derriere. La hierarchie visuelle DIT lequel des deux informe. */
#cogite-mesure{font-weight:600;font-variant-numeric:tabular-nums;white-space:nowrap;
  color:var(--texte)}
#cogite-mesure.attente{color:var(--faible)}
#cogite-mesure.recu{color:var(--texte)}
#mot{font-weight:400;letter-spacing:.01em;font-size:10.5px;color:#5a636e;opacity:.75;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}
@media (max-width: 420px){ #mot,.points{display:none} }
.points i{font-style:normal;animation:clignote 1.4s ease-in-out infinite}
.points i:nth-child(2){animation-delay:.18s}
.points i:nth-child(3){animation-delay:.36s}
@keyframes clignote{0%,100%{opacity:.18}45%{opacity:1}}
#etat{font-weight:600;padding:2px 11px;border-radius:999px;border:1px solid var(--bord);
  font-size:12px;display:inline-flex;gap:6px;align-items:center}
/* Un point de la couleur de l'etat : on le lit avant d'avoir lu le mot. */
#etat::before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor}
/* Prefixees par #etat, et ce n'est pas de la coquetterie : la pastille est ciblee par son
   identifiant partout ailleurs — taille, repli mobile, animation — et une classe seule perd
   contre un identifiant des qu'une de ces regles touche la meme propriete. Les etats
   portaient donc tous la meme couleur, celle qui restait. Mettre les deux au meme niveau
   rend la question sans objet. */
#etat.e-listening{color:var(--toi);border-color:var(--toi)}
#etat.e-initializing{color:var(--faible);border-color:var(--bord)}
#etat.e-thinking{color:var(--pensee);border-color:var(--pensee)}
#etat.e-speaking{color:var(--voix);border-color:var(--voix)}
/* Les etats de la LIAISON. Ils portaient tous le bleu de « j'écoute » : passer de l'écoute a
   la reconnexion ne changeait rien a l'oeil, et c'est precisement le moment ou l'on veut
   etre accroche. Trois couleurs, trois significations, dans l'ordre de gravite.
   L'ambre pour une reprise en cours — ça se repare tout seul, on n'a rien a faire. Le rouge
   pour une liaison perdue, ou pour un appareil sans reseau : la, il y a quelque chose a
   faire, ou au moins a savoir. Le fond teinte fait le reste : une pastille qui change de
   couleur ET de fond se repere du coin de l'oeil. */
#etat.e-reprise{color:var(--outil);border-color:var(--outil);background:#1c1710}
#etat.e-perdu{color:#ff7b72;border-color:#ff7b72;background:#2a1517}
.mesures{display:flex;gap:10px;align-items:center;min-width:0}
#compteurs{display:flex;gap:8px;align-items:center;
  color:var(--faible);font-size:12px;font-variant-numeric:tabular-nums}
.q{border:1px solid var(--bord);border-radius:999px;padding:2px 9px;white-space:nowrap;
  display:inline-flex;gap:5px;align-items:baseline}
.q b{font-weight:650;color:var(--texte)}
/* Le temps restant : present, mais secondaire au pourcentage. */
.q i{font-style:normal;color:#6e7681;font-size:11px}
.q.chaud i{color:#d99f9a}
.q.vide{border-style:dashed;color:#5a636e}
.q.tiede{border-color:#8a6d1f} .q.tiede b{color:#e3b341}
.q.chaud{border-color:var(--erreur)} .q.chaud b{color:#ffb3ad}
/* Icone + libelle : la forme carree dit « arreter » avant que le mot soit lu, et elle le dit
   encore en plein soleil, la ou une difference de teinte ne passe plus.
   15 px, pas 17 : mesure par test_rendu, l'en-tete passait de 110 a 124 px — donc d'un rang
   a l'autre. Deux pixels d'icone en valent quatorze en hauteur de page, et cette hauteur-la
   est prise sur le flux a chaque defilement. */
#arreter .ico,#couper-lecture svg{width:15px;height:15px;fill:none;
  stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round;flex:none}
#couper-lecture svg{width:17px;height:17px}
#arreter .ico rect{fill:currentColor;stroke:none}
#arreter{display:inline-flex;align-items:center;gap:6px;
  background:transparent;color:var(--faible);border:1px solid var(--bord);
  border-radius:999px;padding:2px 10px;font-size:12px;cursor:pointer;font-family:inherit;
  white-space:nowrap}
#arreter:not(:disabled):hover{border-color:#4b5563;color:var(--texte)}
#arreter:not(:disabled){border-color:#8a6d1f;color:#e3b341}
#arreter:disabled{opacity:.35;cursor:default}
#modele,#effort{background:var(--carte);color:var(--texte);border:1px solid var(--bord);
  border-radius:999px;padding:3px 8px;font-size:12px;font-family:inherit;cursor:pointer}
/* La surbrillance remplace la ligne dans le flux. Un réglage qui s'écarte de celui de la
   session doit se VOIR sans rien lire : le sélecteur s'allume et le dit dans son infobulle.
   Deux degrés, parce que les deux écarts ne coûtent pas la même chose — `ecart` tient tant
   qu'on ne le change pas, `temporaire` se rend tout seul à la fin du tour. */
#modele.ecart,#effort.ecart{border-color:#2f6f4f;color:#4ade80}
#modele.temporaire,#effort.temporaire{border-color:#8a6d1f;color:#e3b341}
/* Grisé pendant une tâche : le niveau d'effort est figé à la construction de la session, donc
   le changer impose de reconstruire le client — impossible sans tuer le travail en cours. */
#effort:disabled{opacity:.4;cursor:not-allowed}
#travail{border:1px solid var(--pensee);color:#c3a6f5;border-radius:999px;padding:2px 10px;
  font-size:12px;font-variant-numeric:tabular-nums;display:none;white-space:nowrap}
/* Les filtres, par famille. Dix-huit boutons alignes ne disaient ni ce qu'ils montraient ni
   pourquoi on voudrait les couper. Une liste deroulante par famille, avec une phrase par
   ligne, se lit sans documentation. */
/* Le second rang : les filtres a gauche, les mesures a droite. */
.rang-bas{flex:1 0 100%;display:flex;gap:14px;align-items:center;justify-content:space-between;
  padding-top:8px;border-top:1px solid #171c23;margin-top:2px}
#filtres{display:flex;gap:6px;flex-wrap:wrap;min-width:0}
.famille{position:relative}
.famille summary{list-style:none;cursor:pointer;user-select:none;
  background:transparent;color:var(--faible);border:1px solid var(--bord);
  border-radius:999px;padding:2px 11px;font-size:12px;white-space:nowrap;
  display:inline-flex;gap:5px;align-items:center}
.famille summary::-webkit-details-marker{display:none}
.famille summary::after{content:"▾";font-size:9px;opacity:.6}
.famille summary:hover{border-color:#4b5563;color:var(--texte)}
.famille summary b{font-weight:650;font-variant-numeric:tabular-nums;font-size:11px}
/* L'etat de la famille se lit sans l'ouvrir : tout affiche, rien affiche, ou partiel. */
.famille summary.pleine{color:var(--texte);border-color:#4b5563;background:#1f242c}
.famille summary.vide{color:#5a636e;border-style:dashed}
.famille[open] summary{border-color:var(--toi);color:#8fd6de}

.famille .panneau{position:absolute;top:calc(100% + 6px);left:0;z-index:20;min-width:340px;
  background:var(--carte);border:1px solid var(--bord);border-radius:10px;padding:10px 12px;
  box-shadow:0 12px 32px #00000073}
.famille .aide{margin:0 0 8px;font-size:11.5px;color:var(--faible);line-height:1.4}
.famille label{display:grid;grid-template-columns:auto 78px 1fr;gap:8px;align-items:baseline;
  padding:4px 2px;cursor:pointer;border-radius:5px}
.famille label:hover{background:#1f242c}
.famille label input{margin:0;accent-color:var(--toi);cursor:pointer}
.famille .nom{font-size:12px;font-weight:650;color:var(--texte);
  text-transform:uppercase;letter-spacing:.03em}
.famille .quoi{font-size:11.5px;color:var(--faible);line-height:1.4}
.famille .tout-rien{display:flex;gap:6px;margin-top:9px;padding-top:8px;
  border-top:1px solid var(--bord)}
.famille .tout-rien button{background:transparent;color:var(--faible);
  border:1px solid var(--bord);border-radius:999px;padding:2px 12px;font-size:11.5px;
  cursor:pointer;font-family:inherit}
.famille .tout-rien button:hover{border-color:#4b5563;color:var(--texte)}
/* La place reservee a la barre de saisie est portee par le BODY, pas par le flux : le
   panneau des taches de fond vient APRES le flux, et une reserve posee sur le flux le
   laissait sous la barre — c'est-a-dire invisible a l'endroit precis ou l'on arrive. */
/* Le bas garde la place de la pastille « ce qu'il fait », des le chargement. `reserverPlace` ne
   passe qu'une fois la barre touchee : sur une page qu'on regarde sans rien ecrire, elle
   recouvrait 23 px de la derniere action, et le fil ne defilait pas plus bas. */
main{padding:14px 16px 44px;max-width:1100px;margin:0 auto}

/* Écrire au lieu de parler. Utile quand le micro est coupé, quand le mot est trop
   technique pour être dicté proprement, ou quand quelqu'un dort à côté. */
/* La barre respire : 18 px sous le champ plutot que le bord de l'ecran. Collee en bas, elle
   donnait l'impression d'une fenetre coupee — et sur un portable, la zone la plus basse est
   celle qu'on atteint le moins bien. */
body{overflow-x:hidden;padding-bottom:calc(var(--barre) + 30px)}
/* Le bandeau de lecture. Pose juste au-dessus de la barre de saisie, assez haut pour se
   toucher sans viser : des cibles de 48 px, c'est la taille d'un pouce, et c'est la mesure
   qui compte ici — on appuie en marchant, en reunion, une main occupee.
   Bleu canard, et pas le vert de la voix : --accent est documente plus haut comme « ce qui
   est VIF en ce moment, une jauge qui se remplit ». C'est exactement cet objet. Le vert
   disait « une reponse » la ou il fallait dire « ça joue, et tu peux t'y deplacer ». */
#pile-bas{position:fixed;bottom:var(--barre);left:0;right:0;z-index:7;
  display:flex;flex-direction:column}
#lecture-barre{
  background:#10171fef;backdrop-filter:blur(10px);border-top:1px solid #2a4751;
  border-bottom:1px solid var(--bord);padding:7px 12px 10px}
#lecture-barre[hidden]{display:none}

/* Le rail, et il se TOUCHE : la piste visible fait 5 px, la zone sensible 24. On ne vise
   pas un trait de trois pixels avec un pouce — c'est ce qui rendait cette jauge purement
   decorative, et c'est pour ça que rater une phrase obligeait a tout reecouter. */
#lecture-piste{display:flex;align-items:center;gap:11px;max-width:520px;margin:0 auto 7px}
#lecture-piste[hidden]{display:none}
#lecture-jauge{flex:1;min-width:0;height:24px;position:relative;cursor:pointer;
  touch-action:none;display:flex;align-items:center}
#lecture-jauge::before{content:"";position:absolute;left:0;right:0;height:5px;
  border-radius:3px;background:#ffffff1c}
/* Le trait et la poignee ont la largeur du rail et GLISSENT (`transform`) : une largeur ou un
   `left` s'arrondissent au pixel, et sur une longue reponse la barre avancait cran par cran. */
#lecture-jauge i{position:absolute;left:0;right:0;height:5px;border-radius:3px;overflow:hidden}
#lecture-jauge u{position:absolute;top:0;bottom:0;left:-100%;width:100%;
  background:var(--accent);will-change:transform}
#lecture-jauge b{position:absolute;left:0;width:100%;height:13px;pointer-events:none;
  will-change:transform}
#lecture-jauge b::before{content:"";position:absolute;left:-6.5px;width:13px;height:13px;
  border-radius:50%;background:var(--accent);box-shadow:0 0 0 3px #4fc3d42e;
  transition:transform .12s ease-out}
#lecture-jauge.tire b::before{transform:scale(1.4)}
/* La voix du navigateur ne se compte qu'en phrases : on glisse d'une phrase a l'autre. */
#lecture-jauge.phrases:not(.tire) :is(u,b){transition:transform .4s ease-out}
#lecture-jauge:focus-visible{outline:2px solid var(--toi);outline-offset:4px;border-radius:5px}
/* Ou l'on en est, en clair. C'est ce qui dit ce que les fleches font : des secondes quand
   la duree est connue, des phrases quand elle ne l'est pas. */
#lecture-temps{flex:none;font-size:11.5px;color:var(--faible);letter-spacing:.2px;
  font-variant-numeric:tabular-nums;white-space:nowrap}
#lecture-temps b{color:var(--accent);font-weight:600}

#lecture-cmds{display:flex;gap:7px;justify-content:center;max-width:520px;margin:0 auto}
#lecture-cmds button{flex:1;min-height:48px;border-radius:14px;border:1px solid var(--bord);
  background:#141b23;color:#a7b2bf;display:inline-flex;align-items:center;
  justify-content:center;cursor:pointer;font-family:inherit;font-size:14px;font-weight:600;
  letter-spacing:.2px;transition:border-color .15s,color .15s,background .15s}
#lecture-cmds button:hover{border-color:#3d4854;color:var(--texte);background:#1a222b}
#lecture-cmds button:active{transform:scale(.97)}
#lecture-cmds svg{width:21px;height:21px;fill:none;stroke:currentColor;stroke-width:1.75;
  stroke-linecap:round;stroke-linejoin:round;pointer-events:none}
/* Les formes pleines — triangle de lecture, barres de pause, carre d'arret — portent un
   trait de leur propre couleur : c'est lui qui arrondit les angles. Un triangle a angles
   vifs a 21 px jure a cote de six icones au trait rond. */
#lecture-cmds svg .plein{fill:currentColor;stroke:currentColor;stroke-width:2.6}
/* Le bouton qu'on cherche du pouce sans regarder : plus large, et le seul colore.
   `#lecture-cmds` devant chaque regle, et ce n'est pas une coquetterie : `#lecture-cmds
   button` pese un id ET un type, donc il bat `#lec-pause` tout seul. Ecrites sans le
   prefixe, ces trois largeurs ne s'appliquaient PAS — les six boutons sortaient tous a la
   meme taille, et c'est test_rendu qui l'a vu, pas l'oeil. */
#lecture-cmds #lec-pause{border-color:var(--toi);color:#9fdde6;background:#0e2329;flex:1.6}
#lecture-cmds #lec-pause:hover{border-color:var(--accent);color:#cfeff4;background:#133038}
/* Les deux barres de la pause portaient le trait commun des formes pleines — 2,6 px, donc
   1,3 de chaque cote. Dessinees a 1,6 px d'ecart, elles se TOUCHAIENT une fois peintes : la
   pause se lisait comme un bloc sombre, pas comme une pause, et c'est le bouton qu'on vise
   du pouce sans regarder. Ici le trait ne sert a rien — `rx` arrondit deja les angles d'un
   rectangle — donc on le retire, et l'ecart dessine devient l'ecart vu. */
#lecture-cmds #lec-pause .si-pause rect{stroke:none}
#lec-pause .si-jouer{display:none}
#lec-pause.reprendre .si-pause{display:none}
#lec-pause.reprendre .si-jouer{display:block}
/* Plus etroit : c'est un reglage, pas une commande de lecture. Mais pas moins haut — il se
   touche du pouce comme les autres. */
#lecture-cmds #lec-vitesse{flex:.8;font-variant-numeric:tabular-nums}
#lecture-cmds #lec-vitesse.vite{border-color:var(--toi);color:#92d2dc}
#lecture-cmds #lec-couper{flex:.85;color:#c58787}
#lecture-cmds #lec-couper:hover{border-color:#8a4a4a;color:#f0b4b4;background:#241619}
#lecture-cmds button[hidden]{display:none}
@media (max-width: 520px) {
  #lecture-cmds{gap:6px}
  #lecture-cmds button{min-height:46px;border-radius:12px;font-size:13px}
  #lecture-cmds svg{width:20px;height:20px}
}

/* Le questionnaire. Mêmes mesures que le bandeau de lecture — 52 px par cible, pleine
   largeur — parce que c'est la même main dans la même situation : on répond en marchant.
   La liste défile si elle dépasse : quatre options avec descriptions ne doivent pas
   repousser la barre de saisie hors de l'écran. */
#questionnaire{background:#131a24f2;backdrop-filter:blur(10px);
  border-top:1px solid #3a4a63;padding:10px 12px 12px}
#questionnaire[hidden]{display:none}
#q-tete{display:flex;justify-content:space-between;align-items:baseline;
  font-size:11px;text-transform:uppercase;letter-spacing:.6px;color:var(--permission)}
#q-rang{color:#7b8696;letter-spacing:.2px}
#q-libelle{font-size:15px;line-height:1.4;margin:6px 0 10px;color:#ffd9a8}
#q-options{display:flex;flex-direction:column;gap:8px;max-height:44vh;overflow-y:auto;
  max-width:620px;margin:0 auto}
#q-options button{width:100%;min-height:52px;text-align:left;padding:9px 14px;
  border-radius:12px;border:1px solid var(--bord);background:#161e28;color:var(--texte);
  font:inherit;cursor:pointer;display:flex;flex-direction:column;gap:3px}
#q-options button:hover{background:#1d2735}
/* Coché : la bordure ET une pastille. La couleur seule ne suffit pas au soleil, sur un
   téléphone tenu de biais. */
#q-options button.coche{border-color:var(--toi);background:#18242f;
  box-shadow:0 0 0 2px #4fc3d422}
#q-options .q-titre{font-size:14.5px;font-weight:600}
#q-options .q-detail{font-size:12.5px;line-height:1.35;color:#9aa5b3}
#q-pied{display:flex;gap:8px;max-width:620px;margin:10px auto 0}
#q-pied button{flex:1;min-height:46px;border-radius:12px;border:1px solid var(--bord);
  background:#161e28;color:#9aa5b3;font:inherit;font-size:14px;cursor:pointer}
#q-pied button[hidden]{display:none}
#q-valider{border-color:var(--toi);color:#92d2dc;background:#17222e;font-weight:600}
/* Replié : le questionnaire ne garde qu'une ligne, pour laisser voir le flux et la barre
   pendant qu'on écrit une réponse libre — sans perdre le chemin du retour aux propositions. */
#q-rouvrir{width:100%;min-height:40px;border-radius:10px;border:1px dashed var(--bord);
  background:transparent;color:#8d97a5;font:inherit;font-size:13px;cursor:pointer}
#q-rouvrir[hidden]{display:none}
#saisie-barre{position:fixed;bottom:0;left:0;right:0;z-index:6;
  background:linear-gradient(to top,#0e1116 62%,#0e1116e0);backdrop-filter:blur(10px);
  border-top:1px solid var(--bord);
  padding:14px 16px 20px;display:flex;justify-content:center}
/* Deux lignes, toujours : le champ occupe SA ligne, les boutons viennent dessous. Sur une
   seule ligne, sept controles et un textarea se disputaient la largeur — le champ finissait
   a une poignee de pixels, les libelles se chevauchaient, et c'est la zone ou l'on passe
   tout son temps qui reculait. Separes, le champ garde toute la largeur quelle que soit la
   taille de l'ecran, et les boutons gardent la leur. */
#saisie-barre form{display:flex;flex-wrap:wrap;gap:8px 10px;width:100%;max-width:1100px;
  align-items:center}

/* Un textarea, pas un input : une longue dictee doit rester ENTIEREMENT visible. Sur une
   seule ligne, le texte defilait hors du champ et on ne voyait plus ce qu'on dictait.
   La hauteur est calculee en JS (scrollHeight) ; le CSS ne fait que l'animer. */
/* La zone principale de l'interface, et elle doit le paraître. Elle faisait 36 px de haut en
   13 px de texte : on la cherchait. C'est pourtant là qu'on passe tout son temps — on y dicte,
   on y relit, on y corrige, on y envoie.
   Plus haute (52 px), plus grande en texte (14,5 px), et un fond légèrement détaché du reste
   pour qu'elle se trouve d'un coup d'œil. Elle grandit toujours avec le contenu et redescend
   quand on efface : plus visible, pas plus envahissante. */
#saisie{flex:1 0 100%;min-width:0;background:#161b22;color:var(--texte);
  border:1px solid #303845;border-radius:24px;padding:14px 18px;font:inherit;
  font-size:14.5px;line-height:1.55;outline:none;resize:none;
  display:block;height:52px;max-height:55vh;overflow-y:hidden;
  transition:border-radius .12s ease-out,border-color .12s,box-shadow .15s}
/* Une seule ligne : la pastille arrondie du reste de l'interface. Plusieurs lignes : un coin
   plus sobre, sinon la boite ressemble a une gelule etiree. */
#saisie.une-ligne{border-radius:999px}
/* Au focus, la zone s'affirme franchement : un halo, pas un simple filet de 1 px qui se
   confond avec le reste dans une interface sombre. */
#saisie:focus{border-color:var(--toi);box-shadow:0 0 0 3px #4fc3d422;background:#1a212b}
#saisie::placeholder{color:#5a636e}

/* Une gouttiere discrete plutot que celle du systeme, qui arrivait comme une barre grise
   large au milieu d'une interface sombre. */
#saisie::-webkit-scrollbar{width:8px}
#saisie::-webkit-scrollbar-thumb{background:#39414c;border-radius:4px}
#saisie::-webkit-scrollbar-track{background:transparent}

/* --- le micro du bas -------------------------------------------------------------------
   Rond et assez grand pour etre atteint sans viser (40 px : la cible confortable au pouce
   comme a la souris). Les cinq ondes bougent quand la parole est DETECTEE — pas un
   volume : on ne mesure pas le niveau audio ici, et animer au hasard donnerait une fausse
   confirmation d'etre entendu, ce qui est pire que pas d'indicateur du tout. */
.micro-rond{flex:none;width:48px;height:48px;border-radius:50%;
  display:flex;align-items:center;justify-content:center;
  background:var(--carte);border:1px solid var(--bord);cursor:pointer;
  transition:background .15s,border-color .15s,box-shadow .15s}
.micro-rond:hover{background:#1f242c}
.micro-rond.ouvert{border-color:var(--toi)}
.micro-rond.parle{border-color:var(--accent);box-shadow:0 0 0 3px #4fc3d41f}
.micro-rond.coupe{border-color:#5a3a3a;background:#22181a}
/* Cinq barres, et elles doivent SE VOIR. La première version faisait 2,5 x 5 px dans un rond
   de 48 : mesuré, et à cette taille le bouton paraît vide. Un indicateur qu'on ne remarque pas
   ne remplit pas son office — il fait juste croire que rien ne marche.
   3,5 px de large, et un profil d'égaliseur AU REPOS (6-11-14-11-6) plutôt que cinq traits
   identiques : la forme dit « micro » avant même qu'on ait bougé. */
.ondes{display:flex;align-items:center;justify-content:center;gap:3px;height:24px}
.ondes i{display:block;width:3.5px;border-radius:2px;background:#8b95a3;
  transition:height .14s ease-out,background .15s,opacity .15s}
.ondes i:nth-child(1),.ondes i:nth-child(5){height:6px}
.ondes i:nth-child(2),.ondes i:nth-child(4){height:11px}
.ondes i:nth-child(3){height:14px}
.micro-rond.ouvert .ondes i{background:#aab4c0}

/* Parole détectée : elles montent, décalées, pour que ça ondule au lieu de clignoter en bloc.
   Les hauteurs de fin diffèrent par barre — une animation où tout monte à la même hauteur
   ressemble à un chargement, pas à une voix. */
.micro-rond.parle .ondes i{background:var(--accent);
  animation:onde .85s ease-in-out infinite}
@keyframes onde{0%,100%{height:7px}50%{height:22px}}
@keyframes onde-b{0%,100%{height:11px}50%{height:18px}}
.micro-rond.parle .ondes i:nth-child(1){animation-delay:0s;animation-name:onde-b}
.micro-rond.parle .ondes i:nth-child(2){animation-delay:.1s}
.micro-rond.parle .ondes i:nth-child(3){animation-delay:.2s}
.micro-rond.parle .ondes i:nth-child(4){animation-delay:.3s}
.micro-rond.parle .ondes i:nth-child(5){animation-delay:.15s;animation-name:onde-b}

/* Coupé : tout s'aplatit à la même hauteur. La FORME porte l'état autant que la couleur,
   donc ça reste lisible sans distinguer le rouge du bleu. */
.micro-rond.coupe .ondes i{height:4px !important;background:#b07575;opacity:.6;
  animation:none}

/* Le bouton de coupure de lecture : même forme et même taille que le micro, parce que c'est
   le même genre de geste — « tais-toi » à côté de « ne m'écoute plus ». Il pulse doucement
   pour dire qu'une lecture est en cours ; sans ça, un carré immobile ne se distingue pas
   d'un bouton décoratif. */
/* L'emoji appareil photo rendait un pave colore, different sur chaque plateforme et jamais
   accorde au reste de la barre — tous les autres ronds sont des traits fins. Un dessin au
   trait, de la meme epaisseur et de la meme couleur que les ondes du micro, prend sa place :
   il change de teinte au survol comme n'importe quel bouton, ce que l'emoji ne savait pas
   faire. */
#joindre{color:#8b95a3}
#joindre:hover{color:var(--texte)}
#joindre svg{width:21px;height:21px;fill:none;stroke:currentColor;stroke-width:1.5;
  stroke-linecap:round;stroke-linejoin:round;pointer-events:none}
#dicter-ici svg{width:24px;height:24px;fill:none;stroke:currentColor;stroke-width:1.6;
  stroke-linecap:round;stroke-linejoin:round}
/* Plus gros que les autres ronds, et c'est mesurable, pas decoratif : la loi de Fitts dit que
   le temps pour atteindre une cible depend de sa taille ET de sa distance. Dicter est le
   geste qu'on fait le plus souvent sur cette page — c'est donc la plus grande cible, et la
   plus proche du pouce. Les autres restent a 48 px : assez pour ne pas se rater, assez peu
   pour que celui-la se distingue sans qu'on ait a lire son icone. */
#dicter-ici{color:#8b95a3;width:56px;height:56px}
/* Bleu, comme tout ce qui vient de TOI dans cette page — et comme le micro du PC juste a
   cote, qui porte deja cette couleur quand il est ouvert. Il etait rouge, et c'etait deux
   fautes en une : le rouge est la couleur de l'erreur ici, et un micro qui ecoute n'est pas
   un incident mais l'etat qu'on vient de demander. Deux boutons faisant la meme chose ne
   peuvent pas se peindre differemment.
   Le halo et la pulsation disent la presence, qui est la vraie information a donner. */
#dicter-ici[aria-pressed="true"]{color:var(--toi);border-color:var(--toi);background:#0d2429;
  box-shadow:0 0 0 3px #3aa8b826;animation:lit 1.2s ease-in-out infinite}
#dicter-ici.envoi{color:var(--outil);border-color:var(--outil);background:#1c1710;animation:none}
#dicter-ici.envoi svg{animation:pulse 1s ease-in-out infinite}
/* Le micro s'ouvre : entre l'appui et l'enregistrement il y a l'autorisation, le flux et
   l'enregistreur. Un bouton qui ne change pas pendant ce temps a l'air de ne pas repondre. */
#dicter-ici.ouverture{color:var(--outil);border-color:var(--outil);border-style:dashed}
#dicter-ici[hidden]{display:none}
#dicter-ici.indisponible{opacity:.45;border-style:dashed}
/* Un enregistrement garde attend la liaison. L'ambre dit « quelque chose est en suspens »,
   et la pulsation qu'il n'est pas perdu — c'est la seule chose qu'on veut savoir. */
#dicter-ici.garde{color:var(--outil);border-color:var(--outil);background:#1c1710;
  animation:lit 2s ease-in-out infinite}
@media (prefers-reduced-motion: reduce){
  #dicter-ici[aria-pressed="true"], #dicter-ici.envoi svg{animation:none} }
#lire-ici svg{width:21px;height:21px;fill:none;stroke:currentColor;stroke-width:1.6;
  stroke-linecap:round;stroke-linejoin:round}
#lire-ici{color:#8b95a3}
/* Eteint, les ondes n'existent pas : le bouton montre un haut-parleur muet, pas un
   haut-parleur grise. La difference se lit d'un coup d'oeil, sans comparer a rien. */
#lire-ici[aria-pressed="false"] .onde1,
#lire-ici[aria-pressed="false"] .onde2{display:none}
#lire-ici[aria-pressed="true"]{color:var(--voix);border-color:#2f4a37;background:#161e18}
#lire-ici[hidden]{display:none}
.micro-rond.coupe-son{font-size:15px;color:var(--voix);border-color:#2f4a37}
.micro-rond.coupe-son:hover{background:#1b2a20;border-color:var(--voix)}
.micro-rond.coupe-son[hidden]{display:none}
@keyframes lit{0%,100%{box-shadow:0 0 0 0 #3fb95000}50%{box-shadow:0 0 0 4px #3fb95024}}
.micro-rond.coupe-son{animation:lit 1.8s ease-in-out infinite}
@media (prefers-reduced-motion: reduce){ .micro-rond.coupe-son{animation:none} }
@media (prefers-reduced-motion: reduce){
  /* Pas d'animation, mais un profil plus haut : l'état « on t'entend » doit rester visible
     sans mouvement, sinon on prive d'information ceux qui coupent les animations. */
  .micro-rond.parle .ondes i{animation:none}
  .micro-rond.parle .ondes i:nth-child(1),
  .micro-rond.parle .ondes i:nth-child(5){height:12px}
  .micro-rond.parle .ondes i:nth-child(2),
  .micro-rond.parle .ondes i:nth-child(4){height:18px}
  .micro-rond.parle .ondes i:nth-child(3){height:22px}
}
/* Au bout de combien de silence le message part. Sous la barre, parce que c'est un
   réglage de la dictée, pas de la session. */
/* La marge auto coupe la seconde ligne en deux, et la coupure suit le POUCE, pas la logique
   du code. Un telephone se tient d'une main : l'arc confortable du pouce droit est le coin
   bas-droit, et le bas-GAUCHE est presque aussi loin que le haut de l'ecran. Tout ce qui se
   presse a chaque tour vit donc a droite — lire, dicter, envoyer — et ce qui ne sert qu'a
   l'occasion reste a gauche : joindre une photo, et le micro du PC qu'un telephone n'ouvre
   jamais. C'est la seule raison de l'ordre, et elle vaut pour la main droite comme pour la
   gauche : la cible la plus grande est au centre-droit, pas dans le coin.
   « couper la lecture » reste a gauche malgre son urgence, parce qu'il apparait et disparait :
   place a droite, il decalerait le micro sous le pouce en pleine phrase. Un bouton qui bouge
   se rate plus surement qu'un bouton un peu loin. Sur telephone il est masque de toute façon. */
#depart{margin-left:auto;display:flex;gap:8px;align-items:center;flex:0 0 auto}
/* Pendant qu'on dicte, la barre montre que ce texte n'est pas encore le tien. */
#saisie.dictee{border-color:var(--toi);color:#8fd6de;font-style:italic}
#envoyer{background:transparent;color:var(--faible);border:1px solid var(--bord);
  min-height:38px;
  border-radius:999px;padding:8px 16px;font:inherit;font-size:13px;cursor:pointer;
  white-space:nowrap}
#envoyer:not(:disabled):hover{border-color:var(--toi);color:#8fd6de}
#envoyer:disabled{opacity:.3;cursor:default}
/* Pendant un tour, le bouton principal ne dit plus « envoyer » mais « a la suite », et il
   se colore : le geste n'a pas le meme effet, donc il n'a pas la meme tete. Un bouton qui
   change d'action sans changer d'apparence est un piege. */
#envoyer.suite{border-color:var(--voix);color:#8ee29b}
/* Le geste secondaire. Plus petit et plus sobre que le principal — c'est tout ce qu'on lui
   demande de dire : il existe, il n'est pas le defaut. */
#maintenant{background:transparent;color:#7d8794;border:1px solid var(--bord);
  min-height:38px;border-radius:999px;padding:8px 13px;font:inherit;font-size:12.5px;
  cursor:pointer;white-space:nowrap}
#maintenant:hover{border-color:var(--toi);color:#8fd6de}
#maintenant[hidden]{display:none}

/* --- vider la barre, revenir en arriere -------------------------------------------------
   DANS le champ, pas dans la rangee du pouce. Mesure a 390 px : la rangee tient deja
   joindre, lire, dicter et le bouton d'envoi, et elle gagne « maintenant » pendant un tour.
   Trois ronds de plus la faisaient passer a une seconde ligne de boutons — c'est-a-dire une
   barre de saisie sur trois lignes, sur l'ecran ou la conversation n'a deja que le cinquieme
   de la hauteur. Poses en absolu dans le coin du champ, ils ne coutent RIEN a ce budget.
   En haut et non au milieu : le champ grandit vers le bas quand on dicte, et une cible qui
   descend avec le texte finit sous le pouce au moment ou l'on ne veut pas la toucher. */
#composer{position:relative}
.geste{position:absolute;top:5px;width:34px;height:40px;border-radius:9px;
  background:transparent;border:0;padding:0;cursor:pointer;z-index:2;
  display:flex;align-items:center;justify-content:center}
.geste[hidden]{display:none}
.geste svg{width:19px;height:19px;fill:none;stroke:#79838f;stroke-width:1.9;
  stroke-linecap:round;stroke-linejoin:round}
.geste:hover svg{stroke:#c3ccd6}
/* DEUX EMPLACEMENTS FIXES, et c'est tout l'interet du montage. Ranger les boutons de
   droite a gauche selon ceux qui sont visibles les ferait GLISSER sous le doigt : on touche
   « revenir », la croix disparait, et le bouton suivant vient prendre la place qu'on vient
   de toucher — le second appui tombe alors sur autre chose que le premier. Chacun garde
   donc sa place, et deux se partagent la premiere parce qu'ils ne coexistent jamais :
   la croix quand on ecrit, « revenir au brouillon » quand on remonte l'historique. */
#vider-barre, #histo-suiv{right:8px}
#histo-prec{right:46px}
/* De la place pour eux : sans ca une longue phrase passe DESSOUS, et on lit la croix par
   transparence au milieu de son propre texte. */
#saisie.a-gestes{padding-right:48px}
#saisie.a-gestes-2{padding-right:86px}
.g-toi .tape{color:var(--faible);font-size:11px;margin-right:5px}
/* Sous le message, comme le « distribué » d'une messagerie : il se lit quand on le cherche. */
.g-toi .parti-suite{display:block;margin-top:6px;color:var(--faible);font-size:13px;
  line-height:1.35;text-align:right}
/* ── La forme d'un message ────────────────────────────────────────────────────────────
   C'etait une grille a quatre colonnes fixes — heure, GENRE EN CAPITALES, pastille,
   texte — avec un trait sous chaque ligne. C'est la grammaire d'un fichier de log, et
   elle etait appliquee aussi bien a une commande interne qu'a la reponse qu'on vient
   lire. Verdict a l'usage : « c'est bien en termes de developpeurs, on pourrait rendre
   quelque chose de plus beau a lire ».
   Deux grammaires, donc, parce qu'il y a deux populations de lignes :
   — ce qui SE DIT (toi, claude, ce qu'il ecrit, sa reflexion) prend la forme d'un
     message : une en-tete legere, puis le texte sur toute la largeur ;
   — ce qui SE FAIT (outils, journal, bilans) reste une ligne de journal, compacte et
     grise, parce que c'est ce qu'elle est et qu'on ne la lit qu'en cas de doute.
   Les traits disparaissent : dans une conversation, c'est l'espace qui separe. Un trait
   sous chaque message dessine un tableau, et l'oeil compte des lignes au lieu de lire. */
.ev{display:grid;grid-template-columns:auto auto 1fr;gap:1px 7px;
  padding:4px 9px;align-items:baseline;border-radius:10px}
.ev > .badge{grid-column:1}
.ev > .pip{grid-column:2}
.ev > .t{grid-column:3;justify-self:end}
.ev > .corps{grid-column:1 / -1}
/* L'heure est posee la premiere, en derniere colonne : sans rangee imposee, le nom et la
   pastille passaient dessous, et chaque message payait une ligne vide sur un telephone. */
.ev > :is(.badge,.pip,.t){grid-row:1}
/* Seules les lignes qui arrivent VRAIMENT en direct s'animent. Animer le rejeu d'historique
   lancerait cinq cents animations d'un coup, ce qui fait exactement l'effet inverse. */
@keyframes pose{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}
.ev.neuve{animation:pose var(--doux)}
/* L'heure : elle ne se lit pas, elle se retrouve. Elle s'efface donc jusqu'a ce qu'on
   la cherche — ou qu'on survole la ligne. */
.t{color:#49515c;font-size:var(--t-mot);font-variant-numeric:tabular-nums;
  text-align:right;opacity:.65}
.ev:hover > .t{opacity:1}
/* Le nom de qui parle. Les CAPITALES etaient le dernier reste du log : elles crient le
   mot « VOIX » deux fois plus fort que la phrase en dessous, qui est ce qu'on vient
   lire. Les libelles sont deja ecrits en minuscules a la source (« toi », « claude »,
   « ecrit ») — il suffisait d'arreter de les transformer. */
.badge{font-size:var(--t-cote);font-weight:600;letter-spacing:.01em}
/* `anywhere` coupait les mots francais n'importe ou, au milieu d'une syllabe, des que la
   ligne etait serree — « conver / sation ». `break-word` ne coupe que ce qui ne tient
   vraiment pas, et la cesure s'en charge proprement (l'element racine porte lang="fr",
   donc le navigateur connait les regles). Le code, lui, garde `anywhere` : un chemin de
   fichier sans espace DOIT pouvoir se couper. */
.corps{min-width:0;overflow-wrap:break-word;hyphens:auto;white-space:pre-wrap}
/* L'enveloppe du texte qui s'accumule. Elle n'a pas d'allure propre — elle sert a ce que le
   texte et les boutons soient deux choses distinctes, et qu'allonger l'un n'efface pas
   l'autre. */
.propos{white-space:pre-wrap}
/* Survol : la ligne se detache. Dans un flux de deux cents lignes, suivre une ligne du
   regard sans repere est fatigant. */
.ev{margin-left:-9px;margin-right:-9px}
.ev:hover{background:#141a22}
/* ── Qui parle ────────────────────────────────────────────────────────────────────────
   Le texte LUI-MEME etait colore : cyan pale pour toi, vert pale pour Claude, violet
   pour la reflexion. C'est ce qui faisait « terminal », et c'est le defaut le plus
   couteux de l'ancienne page : un paragraphe de deux mille signes en vert pastel se lit
   mal, et la couleur n'y apprend rien que le nom juste au-dessus ne dise deja.
   Desormais la couleur tient dans le NOM et dans un filet — trois mots teintes au lieu
   de trois cents — et le texte reprend la couleur de lecture, la plus contrastee de la
   page. L'identite reste lisible d'un coup d'oeil, sans la payer a chaque phrase. */
.ev:is(.g-toi,.g-voix,.g-texte) .corps{color:#e6edf3;font-size:var(--t-lit);
  line-height:var(--lh);text-wrap:pretty}
/* La mesure borne la LIGNE, pas seulement le texte dedans. Posee sur le seul corps, elle
   laissait le bloc d'un message s'etendre sur toute la page avec quatre cents pixels de
   vide a droite — on bornait le texte et on gardait le cadre trop grand. */
.ev:is(.g-toi,.g-voix,.g-texte,.g-pensee){max-width:calc(var(--mesure) + 26px)}
/* ── Deux cotes, parce que c'est une conversation ─────────────────────────────────────
   Demande le 23 novembre 2026 : « vu qu'on est dans une conversation, fais en sorte que
   moi je parle a droite et toi tu reponds a gauche ».

   Ce qui etait ecrit ici avant — « pas de bulle alignee a droite, elle rogne la mesure de
   vingt pour cent pour ne rien dire de plus qu'un filet » — supposait que la bulle soit
   etroite. Elle ne l'est pas : la largeur reste celle de la mesure, et c'est seulement le
   RESTE qui pousse la bulle a droite quand le message est court. Un message long occupe la
   meme place qu'avant. On gagne le cote sans rien payer sur la lecture.

   Et le cote fait ce qu'aucun filet ne fait : il se voit sans etre lu. En faisant defiler
   vite, on retrouve ses propres questions au bord droit sans avoir a lire les badges. */
/* `margin-right:0` n'est pas un detail : `.ev` remonte de 9 px dans la marge des deux
   cotes, ce qui convenait a une ligne de journal pleine largeur et colle une BULLE au bord
   de l'ecran — a 420 px de large elle en sortait d'un pixel. Une bulle a besoin de son
   fond ET de l'air autour, sinon ce n'est plus une bulle, c'est une bande. */
.ev.g-toi{background:#17222e;border:1px solid #243244;border-right:2px solid var(--toi);
  border-radius:15px 15px 5px 15px;padding:10px 13px;
  margin-left:auto;margin-right:0;width:fit-content;
  max-width:min(92%,calc(var(--mesure) + 26px))}
.ev.g-toi:hover{background:#1b2735}
/* L'heure et le nom suivent le cote : sur une bulle a droite, un badge colle a gauche
   pointe dans le vide. */
.ev.g-toi > .t{grid-column:1;justify-self:start}
.ev.g-toi > .badge{grid-column:3;justify-self:end}
/* Et ce que CLAUDE repond : meme traitement, a gauche, avec sa couleur. Une reponse posee
   a plat sur le fond, face a une bulle, ne se lisait plus comme l'autre moitie de
   l'echange — juste comme du texte qui passe. */
.ev:is(.g-texte,.g-voix){background:#141b22;border:1px solid #1f2731;
  border-left:2px solid var(--voix);border-radius:15px 15px 15px 5px;
  padding:10px 13px;margin-left:0;margin-right:auto;
  max-width:min(94%,calc(var(--mesure) + 26px))}
.ev:is(.g-texte,.g-voix):hover{background:#171f27}
/* Une etape n'est PAS une reponse, et elle ne doit pas en avoir l'air. Le message
   intermediaire ecrit au milieu du travail garde sa place dans le fil, mais perd la bulle :
   un filet pointille, du texte plus petit, et aucun bouton « écouter » — « le seul message
   que j'ai vraiment envie d'ecouter, c'est celui de la conclusion ». */
.ev.g-texte.etape{background:none;border:0;border-left:2px dashed #39424d;
  border-radius:0;padding:4px 0 4px 11px;margin-left:6px;margin-right:0;
  max-width:calc(var(--mesure) + 26px)}
.ev.g-texte.etape:hover{background:#111720}
/* Les photos parties avec le message. En petit, cliquables en grand. */
.jointes-vues{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-top:8px}
.jointes-vues .vue{display:block;width:60px;height:60px;border-radius:9px;overflow:hidden;
  border:1px solid var(--bord);background:#0c1016}
.jointes-vues .vue img{width:100%;height:100%;object-fit:cover;display:block}
.jointes-vues .combien{font-size:11px;color:var(--faible);white-space:nowrap}
.g-toi .badge{color:var(--toi)}
/* ── Le rythme vertical ─────────────────────────────────────────────────
   Trois distances, et pas une de plus. Il n'y en avait que deux — « ma question » et « la
   suite d'une reponse » — donc tout le reste heritait de ZERO : une etape se collait a la
   bulle du dessus comme si les deux n'en faisaient qu'une, et c'est ce qu'on voyait sur le
   telephone le 23 novembre 2026 (« des choses que j'ai dites et des reponses qui se font
   un peu collees »).
   — `--colle`  : deux morceaux d'un MEME message, coupe par le hasard du flux ;
   — `--repond` : on se repond — c'est l'autre moitie de l'echange ;
   — `--tour`   : un tour commence, et la respiration doit se voir en defilant vite.
   L'espace est le seul separateur de cette page : des traits dessineraient un tableau. */
:root{--colle:4px;--repond:12px;--tour:28px}
.ev{margin-top:var(--colle)}
.ev:is(.g-texte,.g-voix){margin-top:var(--repond)}
.ev.g-toi{margin-top:var(--tour)}
#flux > .ev.g-toi:first-child{margin-top:0}
.g-partiel .badge{color:var(--toi);opacity:.5} .g-partiel .corps{color:var(--faible);font-style:italic}
.g-voix .badge{color:var(--voix)}
/* Deux lignes du meme locuteur a la suite : la seconde n'a pas besoin de redire qui
   parle ni a quelle seconde. Une reponse arrive souvent en trois ou quatre morceaux, et
   l'ancienne page en faisait quatre en-tetes empilees — c'est-a-dire quatre fois plus de
   gris que de texte. */
/* ... et « de meme nature » compte. Une etape suivie de la CONCLUSION, ce n'est pas la
   suite d'un meme message : c'est le passage du travail a la reponse. Les coller a quatre
   pixels, badge masque, effacait la frontiere qu'on venait justement de dessiner. */
.ev.g-voix + .ev.g-voix > :is(.badge,.t),
.ev.g-texte.etape + .ev.g-texte.etape > :is(.badge,.t),
.ev.g-texte:not(.etape) + .ev.g-texte:not(.etape) > :is(.badge,.t){display:none}
.ev.g-voix + .ev.g-voix,
.ev.g-texte.etape + .ev.g-texte.etape,
.ev.g-texte:not(.etape) + .ev.g-texte:not(.etape){margin-top:var(--colle)}
/* Une reponse qui ATTEND une reponse. Le defaut : « c'est fait » et « il me faut ton avis
   sur trois points » arrivaient dans la meme ligne, de la meme couleur, et se lisaient a
   voix haute de la meme facon — donc il fallait ecouter la reponse ENTIERE a chaque fois
   pour decouvrir a la fin si elle se terminait par une question.
   Volontairement LEGER : un filet ambre a gauche et un fond a peine tiede. Une ligne qui
   crie detournerait le regard de ce qu'elle dit, et c'est le texte qu'on vient lire. */
.ev.attend{background:#1b1711;box-shadow:inset 2px 0 0 var(--attend)}
.ev.attend:hover{background:#211c13}
.ev.attend .corps{color:#f0e2c2}
/* La pastille. Elle nomme la chose en toutes lettres — une teinte seule se devine, et
   quelque chose qui se devine ne vaut pas mieux que rien sur un ecran de telephone. */
.quest{display:inline-block;margin-left:6px;padding:0 6px;border-radius:999px;
  background:var(--attend);color:#161b22;font-size:10.5px;font-weight:700;
  text-transform:uppercase;letter-spacing:.03em;vertical-align:1px}
/* La reflexion : presente, jamais au premier plan. Elle s'intercale au milieu d'une
   reponse, et si elle a le meme poids que la reponse on lit les deux en alternance. */
.g-pensee .badge{color:var(--pensee)}
.g-pensee .corps{color:#a396bd;font-size:var(--t-cote);line-height:1.55;
  max-width:var(--mesure)}
/* ── La machinerie ────────────────────────────────────────────────────────────────────
   Ce que Claude FAIT, par opposition a ce qu'il dit : les outils, leurs sorties, les
   bilans, le journal technique. Ces lignes-la gardent la forme d'un journal — nom,
   pastille, texte sur la meme ligne, petit et gris — parce que c'est ce qu'elles sont et
   qu'on ne les lit qu'en cas de doute. Les confondre avec la conversation etait tout le
   probleme : un appel de grep et une reponse de six paragraphes avaient le meme poids a
   l'ecran. */
.ev:is(.g-outil,.g-resultat,.g-tour,.g-ordre,.g-micro,.g-log,.g-session,.g-effort,
       .g-modele,.g-attente,.g-contexte,.g-quota_seuil,.g-arret,.g-reprise_auto,
       .g-attente_fond,.g-systeme){
  grid-template-columns:auto auto minmax(0,1fr) auto;gap:0 7px;padding:2px 9px;
  font-size:var(--t-cote)}
.ev:is(.g-outil,.g-resultat,.g-tour,.g-ordre,.g-micro,.g-log,.g-session,.g-effort,
       .g-modele,.g-attente,.g-contexte,.g-quota_seuil,.g-arret,.g-reprise_auto,
       .g-attente_fond,.g-systeme) > .corps{grid-column:3;font-size:var(--t-cote)}
.ev:is(.g-outil,.g-resultat,.g-tour,.g-ordre,.g-micro,.g-log,.g-session,.g-effort,
       .g-modele,.g-attente,.g-contexte,.g-quota_seuil,.g-arret,.g-reprise_auto,
       .g-attente_fond,.g-systeme) > .t{grid-column:4}
.g-texte .badge{color:#7d8590}
/* La reponse ECRITE : c'est elle qu'on lit, donc elle a le contraste et la mise en forme
   d'une reponse de modele, pas la grisaille d'une ligne technique. `white-space:normal`
   parce que le markdown est desormais rendu en HTML : garder `pre-wrap` doublerait chaque
   saut de ligne du source avec la marge des paragraphes. */
/* Ce que Claude a ecrit puis DEPASSE : il a ecrit, relance un outil, et repris. Ce n'est
   pas la reponse du tour, c'est une etape de son travail. Elle reste lisible pour qui veut
   suivre, mais elle ne se presente plus comme la reponse — ni le meme blanc, ni un bouton
   pour l'ecouter. Un tour n'a qu'une reponse : la derniere chose qu'il ecrit. */
.g-texte.etape .badge{color:#6b7580}
/* C'est aussi le TITRE des actions rangees dessous : a 13 px gris sur gris, on lisait la liste
   sans voir de quelle tache elle parlait. */
.g-texte.etape .corps{color:#c3ccd6;font-size:14px}
.g-texte.etape .corps strong{color:#dbe2ea}
.g-texte.etape .corps h4{color:#aab4c0;font-size:13.5px}
/* ── Le rythme vertical de ce qu'on lit ───────────────────────────────────────────────
   Un seul ecart entre deux blocs (.72em), un titre qui prend son air AU-DESSUS et pas
   en dessous — c'est ce qui le rattache a ce qu'il annonce plutot qu'a ce qui precede.
   Les marges etaient reglees une par une (.55, .7/.3, .2/.6, .3, .6) et aucune ne
   s'accordait avec l'autre : les paragraphes se touchaient presque, les titres
   flottaient au milieu. */
.g-texte .corps{color:var(--texte);white-space:normal;line-height:var(--lh)}
.g-texte .corps > :first-child{margin-top:0}
.g-texte .corps > :last-child{margin-bottom:0}
.g-texte .corps p{margin:0 0 .72em}
.g-texte .corps h4{margin:1.25em 0 .35em;font-size:var(--t-fort);color:#f0f6fc;
  font-weight:600;line-height:1.3;letter-spacing:-.01em;text-wrap:balance}
/* Le gras sert a retrouver une phrase en diagonale : il doit se voir sans se crier.
   Du blanc pur sur un corps a #e6edf3 n'ouvrait qu'un cran — on le prenait pour un
   defaut de rendu. Un demi-cran de graisse en plus fait le travail que la couleur ne
   faisait pas. */
.g-texte .corps strong{color:#fff;font-weight:680}
.g-texte .corps em{color:#dbe3ec}
/* Les listes gardent leurs puces mais pas le retrait par defaut du navigateur : quarante
   pixels de marge sur un ecran de telephone, c'est un cinquieme de la largeur utile. */
.g-texte .corps ul,.g-texte .corps ol{margin:0 0 .72em;padding-left:1.2em}
.g-texte .corps li{margin:0 0 .28em}
.g-texte .corps li:last-child{margin-bottom:0}
/* La puce prend la couleur du locuteur plutot que celle du texte : elle cesse d'etre un
   caractere de plus a lire et redevient un repere. */
.g-texte .corps li::marker{color:#5c6673}
.g-texte .corps code{background:#1d2430;border:1px solid var(--bord);border-radius:4px;
  padding:0 4px;font-size:12.5px;color:#c9d6e4}
.g-texte .corps pre{background:#11161d;border:1px solid var(--bord);border-radius:6px;
  padding:8px 10px;margin:.4em 0 .6em;overflow-x:auto}
.g-texte .corps pre code{background:none;border:0;padding:0;font-size:12.5px;line-height:1.45}
/* Un bloc de code n'est pas du texte a lire, c'est un objet qu'on PREND. Il a donc un cadre,
   une etiquette qui dit la langue, et un bouton de copie. Sur un telephone, le selectionner
   a la main veut dire viser le premier caractere, tenir, et faire glisser jusqu'au bout sans
   que la page defile — personne ne le fait deux fois. */
.g-texte .corps .bloc{margin:.55em 0 .72em;border:1px solid var(--bord);border-radius:8px;
  overflow:hidden;background:#11161d}
.g-texte .corps .bloc figcaption{display:flex;align-items:center;gap:10px;
  justify-content:space-between;padding:2px 4px 2px 11px;background:#161c25;
  border-bottom:1px solid var(--bord)}
.g-texte .corps .bloc .langue{font-size:var(--t-mot);color:#6e7a88;letter-spacing:.05em;
  font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
/* 32 px de haut : la plus petite cible qu'un pouce atteint sans viser. */
.g-texte .corps .bloc .copier{border:0;background:none;color:#8b96a3;font:inherit;
  font-size:var(--t-mot);padding:7px 10px;min-height:32px;border-radius:6px;cursor:pointer}
.g-texte .corps .bloc .copier:hover{background:#1d2430;color:var(--texte)}
.g-texte .corps .bloc .copier.fait{color:#7bd88f}
.g-texte .corps .bloc .copier.rate{color:#e0756a}
/* Le cadre est porte par la figure : le pre n'en pose pas un deuxieme par-dessus. */
.g-texte .corps .bloc pre{margin:0;border:0;border-radius:0;background:none}
.g-texte .corps blockquote{margin:0 0 .72em;padding:.1em 0 .1em .8em;
  border-left:2px solid #2f3945;color:#a9b4c0;font-style:italic}
.g-texte .corps hr{border:0;border-top:1px solid var(--bord);margin:1.1em 0}
/* Un lien doit se voir sans etre souligne de bout en bout : le soulignement decale, fin,
   se lit comme une invitation et pas comme une rature. */
.g-texte .corps a{color:#79cfdc;text-decoration-color:#79cfdc66;
  text-underline-offset:2px}
.g-texte .corps a:hover{text-decoration-color:#79cfdc}
/* ── Ce que Claude FAIT, range par tache ───────────────────────────────────────────────
   Un seul bloc sous la phrase qui annonce la tache : le bilan d'abord (combien, de quelles
   sortes, sur quels fichiers), puis les actions en phrases ENTIERES. Rien ne se coupe d'un
   « … » : la fin d'une phrase est souvent la seule partie qui dise ce qui change. */
.ev.g-outil.bloc{display:block;margin:2px 0 0 9px;padding:0 0 0 10px;border-radius:0;
  border-left:2px solid #d2992255}
/* Le travail d'un delegue vit sous l'action qui l'a lance : pose a part dans le flux, il
   coupait la tache en deux et le compte ne voulait plus rien dire. Violet, comme tout ce
   qui tourne a cote — le rouge des autorisations annoncait un echec. */
.ev.g-outil.bloc.delegue{border-left-color:#8957e5;padding:4px 8px 4px 10px;
  border-radius:0 10px 10px 0}
.bloc-action > .ev.g-outil.bloc.delegue{margin:2px 0 6px 8px}
.g-outil > .badge{display:none}
.ev.g-outil > .corps{white-space:normal;font-size:13.5px;line-height:1.45}
.g-outil :is(.bloc-tete,.bloc-action > button){display:flex;width:100%;margin:0;border:0;
  background:none;font:inherit;text-align:left;cursor:pointer;border-radius:8px}
.g-outil :is(.bloc-tete,.bloc-action,.bloc-detail)[hidden]{display:none}
.g-outil .bloc-tete{flex-direction:column;gap:1px;padding:3px 26px 3px 4px;position:relative;
  color:#9aa5b1}
.g-outil .bloc-tete:disabled{cursor:default}
.g-outil .bloc-tete b{color:var(--texte);font-weight:600}
.g-outil .bloc-titre{color:#d2b7ff;font-weight:600}
.g-outil .bloc-rate{color:#ff8f87;font-weight:600;white-space:nowrap}
.g-outil .bloc-fichiers{overflow-wrap:anywhere}
.g-outil .puce-fond{flex:none;font-size:13px;border-color:#8957e5}
/* Le chevron n'existe que s'il y a quelque chose a deplier : une fleche sans effet se
   represse trois fois. */
.g-outil .bloc-tete:not(:disabled)::after{content:"";position:absolute;right:9px;top:11px;
  width:7px;height:7px;border:solid #8b96a3;border-width:0 1.8px 1.8px 0;
  transform:rotate(45deg);transition:transform .15s}
.g-outil .bloc-tete[aria-expanded="true"]:not(:disabled)::after{transform:rotate(-135deg);top:15px}
.g-outil .bloc-action > button{gap:9px;align-items:baseline;padding:3px 4px;color:#b6c0cb}
.g-outil .bloc-action > button > .pip{flex:none}
.g-outil .bloc-phrase{flex:1 1 auto;min-width:0;overflow-wrap:anywhere}
.g-outil :is(.bloc-tete:not(:disabled),.bloc-action > button):hover{background:#1a1f27}
.g-outil .bloc-detail{margin:2px 0 8px 24px}
.g-outil .bloc-note{color:var(--faible);font-size:13px;margin:4px 0 2px}
.g-outil .bloc-detail pre{margin:0;padding:8px 10px;max-height:46vh;overflow:auto;
  font-size:13px;line-height:1.45;white-space:pre-wrap;overflow-wrap:anywhere;
  background:#0f1319;border:1px solid var(--bord);border-radius:8px}
.g-resultat .badge{color:#7d8590} .g-resultat .corps{color:var(--faible);font-size:13px}
.g-ordre .badge{color:var(--tour)} .g-ordre .corps{color:#aab6c6;font-size:13px}
/* La bascule d'effort. Discrete par construction : elle n'arrive que quand elle change
   quelque chose, et le reste du temps cette ligne n'existe pas. */
.g-effort .corps{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}
.bascule{font-weight:600;color:var(--outil);white-space:nowrap}
.bascule i{font-style:normal;opacity:.6;margin:0 2px}
.motif{color:var(--faible);font-size:12px;min-width:0;overflow:hidden;text-overflow:ellipsis;
  white-space:nowrap}
.g-permission .badge{color:var(--permission)} .g-permission .corps{color:#ffc9c4}
/* Une question attend quelqu'un : elle emprunte la couleur des permissions, qui est deja
   celle de « rien n'avance tant que tu n'as pas repondu ». */
.g-question .badge{color:var(--permission)} .g-question .corps{color:#ffd9a8}
.opts{display:inline-flex;gap:6px;flex-wrap:wrap;margin-left:6px;vertical-align:middle}
.opt{border:1px solid var(--bord);border-radius:999px;padding:1px 9px;font-size:12px;
  color:var(--faible);white-space:nowrap}
.g-tour .badge{color:var(--tour)} .g-tour .corps{color:#aab6c6}
/* Un tour interrompu porte la couleur de l'alerte, pas celle du tour : il faut pouvoir le
   repérer en faisant défiler, sans lire. */
.apres.coupe{color:var(--outil);display:block;margin-top:2px}
/* L'écart de fenêtre arrive après la ligne du tour : on le distingue pour qu'on voie qu'il
   s'agit d'une mesure rapportée, pas d'un chiffre connu au moment du bilan. */
/* Les commandes de lecture, accrochees a LA reponse concernee : couper « la parole en
   general » ne dit pas laquelle, et relire la derniere n'est pas relire celle-ci. */
.lecture{display:inline-flex;gap:5px;margin-left:9px;vertical-align:1px}
/* « Fais en sorte que le bouton écouter soit un peu plus visible. » Il etait gris, en
   10,5 px, sans fond : le seul geste qu'on fait vraiment sur une reponse avait l'allure
   d'une mention legale. Il porte maintenant la couleur de la parole, un fond, et un
   triangle de lecture pose en CSS — pas dans le textContent, que la lecture relit. */
.lecture button{background:transparent;border:1px solid var(--bord);border-radius:999px;
  color:var(--faible);padding:2px 9px;font:inherit;font-size:11px;cursor:pointer;
  white-space:nowrap}
.lecture button.ecouter{background:#14241a;border-color:#2f6b3c;color:#8ee39d;
  padding:3px 12px;font-size:11.5px;font-weight:600}
.lecture button:hover{border-color:#4b5563;color:var(--texte)}
.lecture button.ecouter:hover{background:#1a3022;border-color:#3f8d50;color:#a8efb5}
.lecture button.ecouter::before{content:"\25B6\FE0E";font-size:9px;margin-right:5px;
  vertical-align:1px;opacity:.9}
.lecture button.vif{border-color:var(--voix);color:#7ee08d}
/* Jamais ecoutee : la seule chose verte et PLEINE du fil. On la cherche en faisant defiler,
   sans lire — donc le bord de la bulle, le bouton et un point la disent ensemble. Une fois
   ecoutee, elle s'eteint et son bouton change de mot. */
.ev:is(.g-texte,.g-voix).jamais{border-left:3px solid #4ade80;background:#13201a}
.ev:is(.g-texte,.g-voix).jamais:hover{background:#16261e}
.ev:is(.g-texte,.g-voix).deja{border-left-color:#2d3743}
.ev.jamais .lecture{align-items:center}
.ev.jamais .lecture::after{content:"";width:9px;height:9px;border-radius:50%;
  background:#4ade80;flex:none}
.ev.jamais .lecture button.ecouter{background:#4ade80;border-color:#4ade80;color:#06210f}
.ev.jamais .lecture button.ecouter:hover{background:#6ee7a0;border-color:#6ee7a0;color:#06210f}
.ev.deja .lecture button.ecouter{background:transparent;border-color:#2d3743;color:#8b98a7;
  font-weight:500}
.fenetre{color:#e3b341;margin-left:2px}
.fenetre.nul{color:#7d8590}
.g-erreur .badge{color:var(--erreur)} .g-erreur .corps{color:#ffb3ad}
/* Le passe rejoue est lisible mais visiblement passe : sans ca, relire soixante tours
   d'historique donne l'impression que tout vient de se produire. */
/* Le passé rejoué n'est PAS grisé : c'est la même conversation, on la reprend. Un
   affaiblissement visuel donnait l'impression de lire une archive alors qu'on relit son
   propre travail. La classe reste, mais pour le COMPORTEMENT — aucun indicateur ne
   s'allume, le compteur d'actions ne gonfle pas — jamais pour l'apparence.
   Ce qui sépare l'avant du maintenant est une frontière explicite, pas une nuance de gris. */
/* PAS de display:none sur le pip d'une ligne passée. Dans une grille, display:none retire
   l'element du flux : le corps glissait alors dans la colonne de 14 px prévue pour
   l'indicateur, et 563 caracteres dans 14 px donnent UN CARACTERE PAR LIGNE — des lignes
   de 7 400 px de haut. Un pip sans etat n'a ni bordure ni contenu : il est deja invisible,
   il suffit de le laisser occuper sa cellule. */
.g-attente .badge{color:var(--faible)} .g-attente .corps{color:#8b949e;font-size:12px}
.g-dictee .badge{color:var(--outil)} .g-dictee .corps{color:#e8d9a8}
/* « Voilà l'historique, voilà maintenant. » Une ligne pleine largeur, pas une ligne de flux
   parmi les autres : c'est un repère, il doit se voir sans être cherché. */
/* La couture entre ce qui a ete rejoue et ce qui arrive en direct. C'etait un bandeau
   plein, encadre de deux traits : le seul objet de la page qui criait plus fort que les
   messages. Un trait fin qui traverse, avec le texte pose dessus — la forme universelle
   du « a partir d'ici, autre chose ». */
.ev.g-reprise{grid-template-columns:1fr;padding:6px 0;margin:20px 0 14px;
  background:none;border:0;text-align:center;position:relative}
.ev.g-reprise::before{content:"";position:absolute;left:0;right:0;top:50%;
  border-top:1px solid #232b35}
.g-reprise .badge,.g-reprise .pip,.g-reprise .t{display:none}
.g-reprise .corps{position:relative;display:inline-block;background:var(--fond);
  padding:0 12px;color:#6e7a88;font-size:var(--t-mot);letter-spacing:.06em;
  text-transform:uppercase;font-weight:650}
.apres{color:#5a636e;margin-left:9px;font-size:11px}
.g-log .badge{color:#4d5560} .g-log .corps{color:#6e7681;font-size:12px;
  font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;background:#1b212a;
  border:1px solid var(--bord);border-radius:4px;padding:1px 5px;font-size:12.5px}
details summary{cursor:pointer;color:var(--faible);font-size:12px;outline:none}
details pre{margin:6px 0 0;background:#11161d;border:1px solid var(--bord);border-radius:6px;
  padding:8px 10px;overflow-x:auto;font-size:12px;color:#b6bec8}
.alerte{background:#3d1518;border:1px solid var(--erreur);color:#ffb3ad;border-radius:999px;
  padding:1px 9px;font-size:10.5px;letter-spacing:.03em}
/* Une action en cours doit bouger, une action finie doit rendre un verdict. Avant ca les
   lignes apparaissaient sans qu'on sache si elles tournaient encore, avaient abouti, ou
   etaient mortes en silence — le defaut qui a fait chercher une panne pendant deux jours. */
@keyframes tourne{to{transform:rotate(360deg)}}
@keyframes pulse{0%,100%{opacity:.35}50%{opacity:1}}
.pip{display:inline-block;width:11px;height:11px;line-height:11px;font-size:12px;
  font-weight:700;text-align:center}
.pip.encours{border:1.6px solid #39414d;border-top-color:var(--tour);border-radius:50%;
  animation:tourne .7s linear infinite}
.pip.ok::before{content:"✓";color:var(--voix)}
.pip.echec::before{content:"✗";color:var(--erreur)}
.pip.coupe::before{content:"–";color:var(--faible)}

/* L'en-tete dit ce qui se passe MAINTENANT, et ne peut pas etre masque par un filtre :
   c'est la reponse a « est-ce que quelque chose tourne, la, tout de suite ». */
#activite{display:flex;gap:6px;align-items:center;flex-wrap:wrap}
.act{display:inline-flex;gap:6px;align-items:center;border:1px solid var(--bord);
  border-radius:999px;padding:2px 10px;font-size:12px;color:var(--texte);white-space:nowrap}
.act::before{content:"";width:9px;height:9px;border:1.5px solid #ffffff26;
  border-top-color:currentColor;border-radius:50%;animation:tourne .7s linear infinite}
.act.stt{border-color:var(--toi);color:#8fd6de}
.act.pensee{border-color:var(--pensee);color:#c3a6f5}
.act.outil{border-color:var(--outil);color:#e3b341}
.act.voix{border-color:var(--voix);color:#7ee08d}
/* Le travail de FOND ne s'arrete pas avec le tour : c'est la seule pastille qui doit
   survivre a la fin de la reponse, et c'est tout son interet. Sans elle, « je lance ca,
   je te dis quand c'est bon » ressemble exactement a une conversation terminee — on
   repond, et le message part au milieu d'autre chose. Pleine, pas en contour : elle doit
   se voir du coin de l'oeil sans qu'on la cherche. */
.act.fond{border-color:var(--permission);background:#8957e520;color:#d2b7ff;font-weight:600}
.act.fond::before{border-top-color:#d2b7ff}
.puce-fond{margin-left:6px;padding:0 5px;border-radius:4px;font-size:.72em;
  background:#8957e530;color:#d2b7ff;border:1px solid var(--permission);white-space:nowrap}
/* La pastille se touche : au survol le detail est dans l'infobulle, mais un telephone n'a
   pas de survol, et c'est la qu'on regarde le plus souvent ce qui tourne. */
.act.fond{cursor:pointer}
/* 13,5 px, pas « .86em ». C'est le panneau qu'on vient lire quand on se demande ce qui
   tourne, et il se lit dans la main : la regle du projet dit 13 px au minimum pour ce qui
   se lit, et une taille relative le faisait descendre a 11 sans que personne le mesure. */
/* Borne en hauteur : au bas du flux, un workflow de douze agents aux chemins deplies
   pousserait le dernier message hors de l'ecran — le panneau mangerait precisement ce
   qu'il est venu accompagner. Au-dela, il defile dans lui-meme. */
#fond-detail{margin:6px 10px 0;padding:7px 10px;border:1px solid var(--permission);
  border-radius:8px;background:#8957e514;font-size:13.5px;line-height:1.5;
  max-height:42vh;overflow-y:auto;overscroll-behavior:contain}
#fond-detail small{font-size:12px}
/* Ce que le workflow FAIT, sur sa propre ligne et en pleine largeur. A cote du nom, un
   sommaire de cent soixante caracteres tombait en colonne sur un telephone — le defaut
   mesure le 30 novembre, et il se reproduit partout ou un texte long partage une ligne. */
#fond-detail .cible{display:block;opacity:.92;margin-top:1px}
#fond-detail .tache+.tache{margin-top:6px;padding-top:6px;border-top:1px solid #ffffff14}
#fond-detail .signe.muette{color:#e0a33e}
#fond-detail ul{margin:2px 0 0;padding-left:16px}
#fond-detail li.encours{color:#d2b7ff}
#fond-detail li.fini{opacity:.55}
#fond-detail li.echoue{color:#f08080}
#fond-detail small{opacity:.7;margin-left:4px}
/* Un delegue : une ligne, et une seule, qui dit ce qu'il fait MAINTENANT. Le reste se
   deplie au toucher — c'est ce qu'on vient chercher quand la ligne ne suffit plus. */
#fond-detail .agent{display:block;width:100%;text-align:left;background:none;border:0;
  padding:4px 0;color:inherit;font:inherit;cursor:pointer}
#fond-detail .agent+.agent,#fond-detail .agent+.tache,#fond-detail .tache+.agent{
  margin-top:6px;padding-top:6px;border-top:1px solid #ffffff14}
#fond-detail .fait{display:block;color:#d2b7ff;overflow-wrap:anywhere}
#fond-detail .fait::before{content:"↳ ";opacity:.6}
/* L'avancement d'un workflow, en une barre de 4 px. Six agents dont trois ont fini, ca se
   lit d'un coup d'oeil ; la meme chose ecrite « 3/6 » demande de s'arreter dessus. Elle
   tient a 390 px parce qu'elle prend la largeur qu'on lui donne, pas celle de son contenu. */
#fond-detail .avance{height:4px;border-radius:2px;background:#ffffff1a;margin:5px 0 3px;
  overflow:hidden}
#fond-detail .avance i{display:block;height:100%;background:var(--permission);
  transition:width .4s ease}
#fond-detail .compte{opacity:.85}
/* La phase en cours. C'est elle qui dit OU EN EST l'orchestration — « Verify » apres
   « Review » veut dire que la moitie du travail est derriere, et aucun compte d'agents ne
   le dit. */
#fond-detail .compte .phase{color:#d2b7ff;font-weight:600}
#fond-detail li{margin-top:3px}
#fond-detail li b{font-weight:600}
#fond-detail .agent .plie{float:right;opacity:.5;margin-left:8px}
#fond-detail .chemin{margin:4px 0 0;padding-left:16px;opacity:.75}
#fond-detail .chemin li{list-style:"· ";overflow-wrap:anywhere}
/* Une action d'un delegue, dans le flux. Sans cette marque elle est identique a une action
   du tour principal : on lisait le travail de l'agent comme si Claude le faisait lui-meme,
   ce qui est exactement ce qui rendait un run incomprehensible. */
.ev.delegue{border-left:2px solid var(--permission);background:#8957e50a}
.ev.delegue .badge::after{content:" délégué";color:#d2b7ff;opacity:.8}
#travail::before{content:"⟳ ";display:inline-block;animation:tourne 1.1s linear infinite}
/* Un indicateur qui tourne AFFIRME qu'il se passe quelque chose. Liaison coupee, on ne sait
   plus : il s'arrete, et perd sa couleur, plutot que de continuer a jouer l'activite. */
#travail.fige{border-color:var(--bord);color:var(--faible)}
#travail.fige::before{animation:none;opacity:.5}
#etat.vif{animation:pulse 1.4s ease-in-out infinite}
/* Les etats de liaison pulsent AUTREMENT. « pulse » fait varier l'opacite de 35 a 100 % : sur
   un etat dont toute l'information tient dans sa couleur, ça la delave au point de la rendre
   meconnaissable — l'ambre et le rouge viraient au gris bleute, et l'on revenait au defaut
   qu'on voulait corriger. Le halo, lui, attire l'oeil sans toucher a la teinte. */
#etat.e-reprise.vif, #etat.e-perdu.vif{animation:halo 1.6s ease-in-out infinite;opacity:1}
@keyframes halo{0%,100%{box-shadow:0 0 0 0 currentColor}
                50%{box-shadow:0 0 0 3px color-mix(in srgb, currentColor 22%, transparent)}}
/* Ni rouge ni alarmant : ce n'est pas un probleme, c'est une proposition. Assez visible
   pour qu'on le remarque en developpant, assez discret pour qu'on l'ignore sans effort. */
#version{color:#6b7684;font-size:11px;white-space:nowrap;cursor:pointer;
  font-variant-numeric:tabular-nums}
#version:hover{color:var(--texte)}
#version.perimee{color:#e3b341}
#maj-page{border:1px solid var(--outil);background:#1c1710;color:#e3b341;border-radius:999px;
  padding:3px 11px;font:inherit;font-size:12px;cursor:pointer;white-space:nowrap}
#maj-page:hover{background:#241d12}
#maj-page[hidden]{display:none}

#bas{position:absolute;bottom:100%;margin-bottom:8px;right:16px;z-index:5;background:var(--carte);border:1px solid var(--bord);
  color:var(--texte);border-radius:50%;width:36px;height:36px;padding:0;display:grid;place-items:center;cursor:pointer;
  opacity:0;visibility:hidden;transform:translateY(10px) scale(.94);
  transition:opacity var(--doux),transform var(--doux),visibility 0s .22s}
#bas::before{content:"";position:absolute;inset:-7px}   /* la cible du pouce : 48 px */
#bas svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:2;
  stroke-linecap:round;stroke-linejoin:round}
/* `visibility`, pas `display` : il s'efface en fondu, et sa taille se mesure meme cache. */
#bas.vu{opacity:1;visibility:visible;transform:none;
  transition:opacity var(--doux),transform var(--doux),visibility 0s}

/* Un menu eclot depuis le bouton qui l'ouvre au lieu de surgir. */
@keyframes eclore{from{opacity:0;transform:translateY(-6px) scale(.97)}to{opacity:1;transform:none}}
:is(#choix-prop,#choix-deploie,#choix-reprise,#choix-moteur,#choix-conv):not([hidden]){
  animation:eclore var(--doux);transform-origin:top right}
.bloc-action.neuve{animation:pose var(--doux)}
@media (prefers-reduced-motion: reduce){
  #bas,#bas.vu{transition:none}
  :is(#choix-prop,#choix-deploie,#choix-reprise,#choix-moteur,#choix-conv):not([hidden]),
  .ev.neuve,.bloc-action.neuve{animation:none}
}

/* ── Telephone ─────────────────────────────────────────────────────────────
   Regles mesurees, pas devinees : chaque bloc corrige un defaut constate en
   rendant la page dans WebKit a la taille d un iPhone (inspect-tableau).
   Rien ne change au-dessus de 760 px. */
@media (max-width: 760px) {

  html, body { overflow-x: clip; max-width: 100vw; }
  body { font-size: 15px; }

  /* --- En-tete ------------------------------------------------------------
     Mesure : .rang-bas faisait 856 px dans 390. Ses deux enfants (filtres et
     compteurs) ne se repliaient pas. Chacun devient une rangee qui defile. */
  header { padding: calc(8px + env(safe-area-inset-top)) 12px 8px; gap: 6px 8px;
    background: #0e1116; backdrop-filter: none; -webkit-backdrop-filter: none; }
  /* Le titre et l'etat partagent la PREMIERE ligne. L'etat avait la sienne, et une ligne
     d'en-tete sur un telephone se paie en conversation visible. Le titre est le seul des
     deux qui puisse retrecir — il a une ellipse pour ça — donc c'est lui qui cede la place,
     jamais l'etat, qui est court et qu'on doit pouvoir lire en entier. */
  /* Qui cede la place, et dans quel ordre. Le titre est ce qu'on veut lire EN ENTIER : il
     nomme le projet et le sujet, et tronque il ne dit plus rien — « claude-talk · enr… ».
     L'etat, lui, reste identifiable meme ampute : sa COULEUR porte deja le sens, ambre pour
     une reprise, rouge pour une liaison perdue, et sa pastille garde son point colore.
     C'est donc lui qui retrecit d'abord, trois fois plus vite que le titre.
     Base nulle des deux cotes : avec une base automatique, chacun DEMANDE la largeur de son
     texte, et un en-tete qui se replie prefere passer a la ligne plutot que de raboter. */
  /* Le titre ne retrecit PAS. C'est ce qu'on veut lire en entier — il nomme le projet et le
     sujet, et tronque il ne dit plus rien. Le plafond lui interdit seulement de manger la
     place du point colore de l'etat, qui reste lisible a lui seul : ambre, ça se reconnecte ;
     rouge, c'est perdu. Un titre demesure finit donc par s'elider, mais apres avoir pris
     tout ce qui pouvait l'etre — et les titres sont tenus a deux mots a la source. */
  /* La fleche de retour reste sur la ligne du titre. En base automatique, le rang demandait
     la largeur de son texte : des que la version portait « ↑2 » il passait DESSOUS, et la
     fleche gardait une ligne pour elle seule — 161 px d'en-tete repliee (28 decembre 2026).
     Base nulle : c'est le nom de la conversation qui cede, jamais la hauteur. */
  .rang-titre { flex: 1 1 0; gap: 8px; }
  header h1 { font-size: 15px; gap: 6px; min-width: 0; flex: 0 1 auto; order: 0; }
  header h1 .marque { width: 19px; height: 19px; }
  /* La marque dessinee suffit a dire quelle application c'est. Le mot, lui, occupait la
     place du seul texte qui change d'un onglet a l'autre. */
  header h1 .marque-nom { display: none; }
  #ou { display: block; min-width: 0; overflow: hidden; text-overflow: ellipsis;
    white-space: nowrap; font-weight: 600; }
  #retour { width: 40px; height: 40px; font-size: 18px; }
  /* L'etat cede toute la place, jusqu'a n'etre plus que son point : c'est lui qui porte le
     sens depuis qu'il a une couleur par situation. Le detail complet vit dans la barre de
     saisie, juste en dessous, et dans l'infobulle. */
  #etat { order: 1; font-size: 11.5px; flex: 0 9999 auto; min-width: 22px;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap; padding: 2px 8px; }
  /* Reduit a rien, il reste son point colore : une pastille de huit pixels qui dit encore
     « ça se reconnecte » ou « c'est perdu ». Mieux qu'un mot coupe en deux. */
  #etat::before { flex: none; }
  /* La version passe APRES l'etat, donc tout au bord droit. Sans cette ligne elle
     s'arretait a 130 px du bord : sur telephone #etat porte « order: 1 » et passait
     donc derriere elle, et une marge automatique ne rattrape pas un ordre. Mesure du
     30 novembre 2026 : bord droit a 130 px avant, 16 px apres. */
  #coin-version { order: 1; }
  /* Alignes a DROITE, et seulement sur petit ecran : c'est le cote ou se trouve le pouce
     d'une main qui tient le telephone, et le haut de l'ecran est deja la zone la plus
     penible a atteindre — autant ne pas y ajouter la traversee complete de la largeur.
     Sur grand ecran la souris ne connait pas cette peine, et le bord gauche reste le bon
     bord pour LIRE une rangee. On ne deplace donc que ce qui se presse. */
  .zone-controles { order: 2; margin-left: 0; flex: 1 1 100%; flex-wrap: wrap; gap: 6px;
    justify-content: flex-end; }
  .zone-controles button { min-height: 40px; padding: 6px 11px; font-size: 13px; }
  /* Le panneau des propositions suit son bouton : ici la rangee des controles s'aligne a
     droite, donc le bouton touche le bord droit et son panneau s'ouvre vers la gauche. */
  #choix-prop { left: auto; right: 0; }
  /* Et le bouton lui-meme se presse au doigt comme les autres de la rangee. */
  #props { min-height: 40px; padding: 4px 12px; }
  /* La pastille de version se presse au doigt comme ses voisines, mais elle ne grossit
     pas avec elles : c'est un reperage, pas une commande. Elle garde donc sa cible de
     40 px et son corps de 11,5 — « en petit, en haut a droite ». */
  #deploie { min-height: 40px; font-size: 11.5px; padding: 4px 10px; }
  #choix-deploie { left: auto; right: 0; font-size: 13px; line-height: 1.55;
    padding: 12px 13px; }
  #choix-deploie .maj { min-height: 44px; font-size: 13.5px; }
  #reprise { min-height: 40px; min-width: 40px; padding: 4px 11px; justify-content: center; }
  #choix-reprise { font-size: 13px; }
  #choix-reprise .inter { font-size: 14px; }
  /* Le panneau se lit sur un telephone, donc il prend la largeur et le texte grandit.
     11,5 px tenaient sur un ecran de bureau a 60 cm ; dans la main, la phrase qui propose
     etait « etouffee » — c'est le mot — et le passage d'ou elle vient encore plus petit
     qu'elle. Ici le contenu passe avant la compacite : c'est la seule chose qu'on vient
     lire. */
  #choix-prop { width: calc(100vw - 16px); max-height: min(72vh, 620px); padding: 11px 12px; }
  #choix-prop .quoi { font-size: 14px; line-height: 1.5; }
  /* 13 px, le plancher de ce qui se lit dans la main. Le titre reste a 14 : c'est lui
     qu'on balaie, les deux autres se lisent quand on s'arrete sur une ligne. */
  #choix-prop .pq, #choix-prop .ef { font-size: 13px; line-height: 1.55; }
  #choix-prop .g { font-size: 11px; padding: 3px 7px; }
  #choix-prop .ou { font-size: 12.5px; }
  #choix-prop .ctx { font-size: 13px; line-height: 1.6; max-height: 46vh; padding: 9px 11px; }
  #choix-prop .meta, #choix-prop .ctxb { font-size: 12.5px; }
  #choix-prop .actes button { font-size: 13px; min-height: 44px; }
  #choix-prop .arch > button { font-size: 12.5px; min-height: 40px; }
  #choix-prop .p.fini .actes button { font-size: 12.5px; min-height: 38px; }
  #choix-prop .pied { font-size: 12px; }
  .zone-direct { order: 3; margin-left: 0; flex: 1 1 100%; flex-wrap: wrap; gap: 6px 8px;
    justify-content: flex-end; }
  #alerte-entete { order: 1; flex: 0 1 auto; min-width: 0; max-width: 100%;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  #pupitre { order: 4; width: 100%; font-size: 12px; justify-content: flex-end; }
  #activite { order: 5; width: 100%; gap: 5px; justify-content: flex-end; }
  .act { font-size: 11px; padding: 2px 8px; }
  .rang-bas { order: 9; flex-wrap: wrap; gap: 6px; justify-content: flex-start; }
  #filtres, #compteurs {
    flex: 1 1 100%; min-width: 0; flex-wrap: nowrap; overflow-x: auto;
    scrollbar-width: none; -webkit-overflow-scrolling: touch; padding-bottom: 2px;
  }
  #filtres::-webkit-scrollbar, #compteurs::-webkit-scrollbar { display: none; }
  #filtres button { flex: 0 0 auto; min-height: 34px; padding: 5px 11px; font-size: 12px; }
  #compteurs { font-size: 11px; gap: 6px; }
  #compteurs > * { flex: 0 0 auto; white-space: nowrap; }
  #travail { white-space: nowrap; }
  /* `display`, et plus `max-height:0` : une rangee repliee a zero gardait l'espace entre les
     rangees, douze pixels de vide sous l'en-tete. Et la hauteur se mesure dans la foulee
     (voir `poserEntete`) : une transition la donnerait fausse. */
  header.compact #pupitre, header.compact .zone-direct, header.compact .rang-bas,
  header.compact #alerte-entete { display: none; }
  header.compact { padding-top: calc(5px + env(safe-area-inset-top)); padding-bottom: 5px; }
  /* `relit` et pas `lecture` : ce mot-la porte deja une marge, et la conversation sautait de
     six pixels sous le doigt.
     On relit la conversation : il ne reste que la ligne du titre. Arreter, modele et effort
     reviennent des qu'on redescend. */
  /* La ligne du titre respire. Serree, avec trois contours cote a cote, elle etait illisible
     et laide (« trop serre, c'est moche », 28 decembre 2026). La place vient des contours et
     de la marque, jamais des espaces. L'etat n'est plus que son point ; il redevient une
     pastille quand la liaison flanche, parce que la il faut le voir. */
  header.compact .rang-titre { gap: 12px; }
  header.compact h1 .marque { display: none; }
  header.compact #retour { border-color: transparent; justify-content: flex-start; margin-right: -8px; }
  header.compact #deploie { border-color: transparent; background: none; padding-left: 0; padding-right: 0; }
  header.compact #etat:not(.e-reprise):not(.e-perdu) { font-size: 0; gap: 0; padding: 0; border: 0;
    background: none; min-width: 8px; }
  header.compact #etat:not(.e-reprise):not(.e-perdu)::before { width: 8px; height: 8px; }
  header.compact .zone-controles { gap: 8px; }
  header.relit > :not(#retour):not(.rang-titre) { display: none; }

  /* --- Selects --------------------------------------------------------------
     Mesure : appearance « auto » → WebKit peint le controle natif en blanc,
     quel que soit le fond declare. On dessine nous-memes. */
  select {
    -webkit-appearance: none; appearance: none;
    background-color: var(--carte); color: var(--texte);
    border: 1px solid var(--bord); border-radius: 999px;
    padding: 6px 26px 6px 10px; font: inherit; font-size: 13px; min-height: 40px;
    background-image: url("data:image/svg+xml;charset=utf-8,%3Csvg xmlns%3D%27http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%27 width%3D%2710%27 height%3D%276%27%3E%3Cpath d%3D%27M1 1l4 4 4-4%27 fill%3D%27none%27 stroke%3D%27%239aa1b1%27 stroke-width%3D%271.6%27%2F%3E%3C%2Fsvg%3E");
    min-width: 64px; text-overflow: ellipsis;
    background-repeat: no-repeat; background-position: right 9px center; background-size: 10px 6px;
  }

  /* --- Flux ------------------------------------------------------------------
     La mise en page du flux ne se dedouble plus : « en-tete legere puis corps sur
     toute la largeur » etait la forme reservee au telephone, et c'est la bonne
     partout — la grille de bureau a quatre colonnes laissait ~200 px de texte sur
     390 et, meme au large, elle rangeait une conversation comme un tableau.
     Il ne reste ici que ce qui tient vraiment au telephone : le cran de lecture
     grandit, parce que c'est le seul texte qu'on lit et le plus petit ecran. */
  /* 8 haut + 48 (le champ) + 8 + 46 (les boutons) + 8 bas = 118, plus la barre du systeme. */
  :root { --barre: calc(118px + env(safe-area-inset-bottom)); --t-lit: 16px; }
  /* Les bulles remontent de 9 px dans la marge (voir `.ev`), heritage des lignes de
     journal pleine largeur. A 10 px de gouttiere il restait donc UN pixel entre une bulle
     et le bord de l'ecran, et zero en dessous de 420 px : le texte semblait sortir de la
     page. Les bulles ne remontent plus, et la gouttiere a de quoi respirer. */
  #flux { padding: 10px 14px 52px; }
  body { padding-bottom: calc(var(--barre) + 24px); }
  .ev .corps pre, .ev .corps code { font-size: 12px; max-width: 100%; overflow-x: auto;
                                    white-space: pre-wrap; overflow-wrap: anywhere; }
  .lecture button { min-height: 32px; padding: 4px 12px; }
  /* Chaque action se touche pour son detail : 40 px, comme tout ce qui se presse. */
  .ev.g-outil > .corps { font-size: 14px; }
  .g-outil .bloc-action > button { min-height: 40px; padding: 9px 4px; }
  .g-outil .bloc-tete:not(:disabled) { min-height: 44px; padding: 10px 28px 10px 4px; }
  .g-outil .bloc-tete:not(:disabled)::after { top: 16px; }
  .g-outil .bloc-tete[aria-expanded="true"]:not(:disabled)::after { top: 20px; }
  .g-outil .bloc-detail { margin-left: 4px; }
  .ev.g-outil .bloc-detail pre { font-size: 13px; }
  .g-texte.etape .corps { font-size: 14.5px; }

  /* --- Barre de saisie ---------------------------------------------------------
     Le decoupage en deux lignes vaut maintenant a toutes les tailles : il ne reste ici
     que les mesures propres au pouce — cibles a 44 px minimum, et un champ a 16 px sans
     quoi iOS zoome dessus a la mise au point et desaxe toute la page. */
  #saisie-barre { padding: 8px 12px calc(8px + env(safe-area-inset-bottom)); }
  /* 44 px, et c'est un plancher, pas un choix de gout : les regles d'accessibilite d'Apple
     comme celles de Google posent 44 px (44 pt / 48 dp) comme la plus petite cible qu'un
     doigt atteint sans viser. Cette barre etait a 40 — en dessous des deux — et ça se
     sentait exactement comme « le bouton est un peu petit ».
     Elle y etait pour une bonne raison, qui a disparu : il fallait loger trois ronds, un
     selecteur de delai et deux boutons sur UNE rangee, et a 44 px ça debordait. Le selecteur
     de delai et « retenir » n'existent plus, et sur un telephone le micro du PC est masque :
     il reste trois ronds et « envoyer ». La place est revenue, on rend les pixels au doigt. */
  #micro-bas, #couper-lecture, #joindre, #lire-ici, #dicter-ici { width: 44px; height: 44px; }
  #dicter-ici { width: 52px; height: 52px; }
  /* Quand CET appareil sait ecouter, le micro du PC n'a rien a faire ici : on n'est pas
     dans la piece ou il se trouve. Sans ce retrait, la rangee de boutons passait a deux
     lignes — et une barre de saisie qui occupe trois lignes sur un telephone ne laisse plus
     voir la conversation.
     Consequence assumee, depuis que l'en-tete n'a plus son bouton : depuis un telephone, il
     n'existe aucun moyen TACTILE de couper le micro du PC. L'ordre vocal « coupe le micro »
     le fait toujours, et c'est le geste qu'on a quand on parle. Un bouton qui pilote une
     machine qu'on ne voit pas ne valait pas la place qu'il prenait. */
  #composer.dictee-locale #micro-bas { display: none; }
  /* Mesure a 390 px : 384 px de contrôles pour 366 disponibles — et 432 dès qu'une lecture
     joue. Deux rangées de boutons sous le champ, sur un écran où la conversation se joue
     déjà les vingt pour cent d'écran qui restent.
     Ce qu'on retire est ce qui ne sert pas ICI, et seulement ça :
     — « couper la lecture » pilote les haut-parleurs du PC, dans une autre pièce. Le
       haut-parleur de cette barre coupe déjà ce qui joue sur CET appareil.
     — le délai règle au bout de combien de silence la dictée du PC part toute seule. En
       dictant depuis le téléphone, c'est le doigt qui décide : ce réglage ne s'applique à
       rien. Il reste sur grand écran, où il a tout son sens. */
  #composer.dictee-locale #couper-lecture { display: none; }
  #saisie-barre form { gap: 8px; }
  #depart { gap: 5px; }
  #saisie {
    font-size: 16px;
    padding: 12px 14px; height: 48px; max-height: 36vh; border-radius: 22px;
  }
  #envoyer { min-height: 40px; padding: 0 12px; font-size: 13.5px; }
  #composer { gap: 8px 7px; }

  #pile-barre { left: 12px; right: 12px; }
  #en-attente { font-size: 12px; max-width: 100%; }
  #liaison { font-size: 12.5px; }
  #l-actions button { padding: 12px 16px; font-size: 13px; }
  /* 10,5 px et 1 px de marge interne : lisible a la souris, invisible et intouchable au
     doigt. C'est pour ça qu'ils semblaient absents — ils etaient la, trop petits pour
     qu'on les voie. La cible tactile recommandee ne descend pas sous 32 px. */
  .lecture { gap: 8px; margin-left: 0; display: flex; margin-top: 6px; }
  .lecture button { font-size: 13px; padding: 6px 14px; min-height: 34px; }
  /* Le geste le plus frequent sur une reponse, au pouce et souvent sans regarder. */
  .lecture button.ecouter { font-size: 14px; padding: 8px 16px; min-height: 40px; }
  #bas { right: 12px; }

  /* --- Panneaux flottants -------------------------------------------------------- */
  #choix-moteur, #choix-conv {
    left: 10px !important; right: 10px !important; width: auto !important;
    max-width: calc(100vw - 20px) !important; max-height: 65vh; overflow-y: auto;
  }
  #choix-conv button, #choix-moteur .m { min-height: 42px; }
}

@media (max-width: 420px) {
  /* Le numero NE disparait PAS. Il tombait ici a sa seule puce coloree, « pour defendre
     la hauteur de la conversation » — sauf que c'est sur cet ecran-la, et seulement sur
     celui-la, qu'on se demande quelle version on tient. Une information qu'on cache
     exactement sur l'appareil qui la reclame n'est pas une information discrete, c'est
     une information absente : 30 novembre 2026, « je n'arrive pas a savoir si je suis
     sur la derniere version ». La hauteur se prend ailleurs. */
  #deploie .num { display: inline; }
  /* Le libelle se raccourcit, le bouton reste : c'est lui qui compte. */
  #deploie { padding: 2px 6px; gap: 0 4px; }
  /* La date SOUS le numero : le bouton fait 40 px de haut de toute façon, et les soixante
     pixels rendus en largeur sont ceux du nom de la conversation. */
  #deploie { display: inline-grid; grid-template-columns: auto auto; align-content: center;
    justify-content: start; line-height: 1.3; }
  #deploie .quand { grid-column: 2; }

  /* Recalibre : la rangee porte un rond de plus depuis que cet appareil peut lire et
     dicter lui-meme. Mesure a 390 px — 360 px de contenu pour 366 disponibles, plus les
     espaces, donc quinze de trop, et « envoyer » repartait sur une troisieme ligne.
     Une barre de saisie qui occupe trois lignes sur un telephone ne laisse plus voir la
     conversation : c'est la hauteur qu'on defend ici, pas l'esthetique.
     On reprend sur les marges internes, jamais sous les 44 px de cible tactile. */
  #micro-bas, #couper-lecture, #joindre, #lire-ici, #dicter-ici { width: 44px; height: 44px; }
  /* 50 et non 52 : au cas, rare, ou CET appareil ne sait pas enregistrer, les cinq ronds
     restent sur la rangee jusqu'a 360 px de large — la plus etroite qu'on rencontre. */
  #dicter-ici { width: 50px; height: 50px; }
  #composer { gap: 8px 6px; }
  #depart { gap: 4px; }
  #envoyer { padding: 0 11px; font-size: 13px; }
  header { padding-left: 12px; padding-right: 12px; }
  header h1 { font-size: 14px; }
  #flux { padding-left: 11px; padding-right: 11px; }
  .zone-controles button { padding: 6px 9px; font-size: 12.5px; }
}

@media (max-width: 900px) and (orientation: landscape) {
  header { padding-top: 5px; padding-bottom: 5px; }
  header #activite, header #pupitre { display: none; }
  /* Sauf celle-la. Masquer « il reste du travail en fond » est precisement le defaut
     qu'on corrige : on la laisse, seule, et sans son libelle. */
  header #activite:has(.fond) { display: flex; }
  header #activite .act:not(.fond) { display: none; }
  body { padding-bottom: calc(var(--barre) + 16px); }
  #saisie { max-height: 28vh; }
}
</style></head><body>
<header>
  <!--RETOUR-->
  <!-- Le titre et l'etat, ensemble et INSECABLES. Separes, l'en-tete qui se replie envoyait
       l'etat a la ligne des que le sujet s'allongeait — une ligne de plus prise a la
       conversation. Enfermes ici, ils partagent la leur quoi qu'il arrive : le titre reste
       entier, et l'etat se reduit jusqu'a son point colore, qui dit encore l'essentiel. -->
  <div class="rang-titre">
  <h1>
    <svg class="marque" viewBox="0 0 32 32" aria-hidden="true">
      <path d="M15.13 11.89Q15.38 7.50 16.00 2.20Q16.62 7.50 16.87 11.89Z M17.30 12.01Q19.12 9.54 21.40 6.65Q20.03 10.07 18.81 12.88Z M19.12 13.19Q23.05 11.21 27.95 9.10Q23.67 12.29 19.99 14.70Z M20.11 15.13Q23.15 15.47 26.80 16.00Q23.15 16.53 20.11 16.87Z M19.99 17.30Q23.67 19.71 27.95 22.90Q23.05 20.79 19.12 18.81Z M18.81 19.12Q20.03 21.93 21.40 25.35Q19.12 22.46 17.30 19.99Z M16.87 20.11Q16.62 24.50 16.00 29.80Q15.38 24.50 15.13 20.11Z M14.70 19.99Q12.88 22.46 10.60 25.35Q11.97 21.93 13.19 19.12Z M12.88 18.81Q8.95 20.79 4.05 22.90Q8.33 19.71 12.01 17.30Z M11.89 16.87Q8.85 16.53 5.20 16.00Q8.85 15.47 11.89 15.13Z M12.01 14.70Q8.33 12.29 4.05 9.10Q8.95 11.21 12.88 13.19Z M13.19 12.88Q11.97 10.07 10.60 6.65Q12.88 9.54 14.70 12.01Z"/>
    </svg>
    <span class="marque-nom">claude-talk</span>
    <!-- Sur telephone, c'est CE nom qu'on lit, pas celui de l'application. Le nom de la
         conversation vivait dans la troisieme rangee de l'en-tete, celle qui se replie des
         qu'on fait defiler le flux : deux conversations ouvertes cote a cote etaient alors
         indiscernables, et rien a l'ecran ne disait laquelle on tenait. Le titre de la
         fenetre le porte, mais un telephone ne montre aucun titre d'onglet. Ici il reste,
         parce que le h1 survit au repli. -->
    <span id="ou" hidden></span>
  </h1>
  <span id="etat" class="e-listening">connexion…</span>
  <!-- La version EN SERVICE, et le jour et l'heure de sa mise en service. Elle a vecu dans
       la zone « ce qui se passe », et elle y etait introuvable sur un telephone : cette
       zone se replie a `max-height:0` des 160 px de defilement, et sous 420 px le numero
       lui-meme etait masque — il ne restait qu'une puce de six pixels. « Quand j'ouvre des
       conversations, je n'arrive pas a savoir si je suis sur la derniere version. »
       Ici, dans le rang du titre : c'est la seule rangee qui survit au repli, celle que le
       h1 habite pour la meme raison. A droite, loin du nom de la conversation, parce qu'on
       ne la lit pas en lisant — on la cherche, une fois, apres avoir corrige quelque chose. -->
  <span class="avec-choix" id="coin-version">
    <button type="button" id="deploie" title="version en service"></button>
    <div id="choix-deploie" hidden></div>
  </span>
  </div>
  <span id="alerte-entete" class="alerte" style="display:none"></span>
  <!-- Apparait UNIQUEMENT quand le serveur sert une page plus recente que celle-ci. Le reste
       du temps il n'existe pas : un bouton « actualiser » permanent serait du bruit, et
       surtout il n'apprendrait rien — on ne sait pas, en le regardant, s'il y a quelque
       chose a actualiser. Celui-ci ne s'affiche que lorsque la reponse est oui. -->
  <button id="maj-page" type="button" hidden
          title="le serveur a une version plus récente de cette page">↻ nouvelle version</button>

  <!-- Trois zones plutôt qu'une rangée qui se replie n'importe comment : ce que tu PILOTES,
       ce qui se PASSE, et les mesures. Sans elles, la pastille « parole » sautait à la ligne
       suivante et atterrissait à gauche des filtres — la position d'un élément changeait
       selon la largeur de la fenêtre, et on ne savait plus quoi lire où. -->
  <span id="pupitre" class="zone"></span>
  <span class="zone zone-controles">
    <!-- Le micro du PC n'a plus de bouton ICI. Il en avait un depuis le debut, et il ne
         servait a rien : le seul micro qu'on ouvre depuis un telephone est celui du
         telephone, et il s'ouvre en bas, dans la barre. Le rond de la barre (#micro-bas)
         reste, pour qui travaille devant la machine. -->
    <button id="arreter" title="arrêter le travail en cours (touche s)" disabled><svg class="ico"
        viewBox="0 0 24 24" aria-hidden="true"><rect x="6.4" y="6.4" width="11.2" height="11.2"
        rx="2.6"/></svg><span class="lib">arrêter</span></button>
    <select id="modele" title="modèle utilisé pour le travail"></select>
    <select id="effort" title="niveau d'effort de réflexion"></select>
    <span class="avec-choix">
      <button type="button" id="reprise" title="reprise automatique au retour du quota"></button>
      <div id="choix-reprise" hidden></div>
    </span>
    <!-- Ce qui a ete propose un jour et qu'on n'a jamais tranche. Il a vecu deux versions
         dans la zone « ce qui se passe », a cote des conversations et de la version : c'est
         bien la son rang, et pourtant il n'a jamais ete trouve une seule fois. Mesure du
         23 novembre 2026 : sur telephone, `header.compact` replie cette zone entiere a
         `max-height:0` des 160 px de defilement — c'est-a-dire des qu'on entre dans une
         conversation. Le bouton etait donc present, permanent, et invisible exactement
         pendant les seuls moments ou on le cherche.
         Il vit maintenant avec ce qu'on PILOTE, la seule rangee qui survit au repli, et en
         dernier : sur telephone cette rangee s'aligne a droite, c'est-a-dire sous le pouce
         de la main qui tient l'appareil. -->
    <span class="avec-choix">
      <button type="button" id="props"
              title="les propositions qui attendent encore une réponse"></button>
      <div id="choix-prop" hidden></div>
    </span>
  </span>

  <span class="zone zone-direct">
  <span class="avec-choix">
    <span id="moteur" title="moteur de reconnaissance vocale"></span>
    <div id="choix-moteur" hidden></div>
  </span>
  <span class="avec-choix">
    <button type="button" id="convs" title="les conversations de ce dossier"></button>
    <div id="choix-conv" hidden></div>
  </span>
  <div id="activite"></div>
  </span>

  <!-- Filtres et mesures partagent le second rang : les mesures seules occupaient un rang
       entier pour deux pastilles. -->
  <!-- La durée du tour en cours est une MESURE, et elle vit donc avec les mesures. Elle a
       d'abord été posée dans la zone « ce qui se passe », à côté des pastilles d'activité :
       à sa taille réelle, elle poussait toute cette zone sur un troisième rang, et l'en-tête
       volait trente-cinq pixels au flux pendant chaque tour — c'est-à-dire pendant tout le
       temps où l'on regarde la page. Ici, le rang était à moitié vide. -->
  <div class="rang-bas">
    <div id="filtres"></div>
    <span class="mesures">
      <span id="travail"></span>
      <span id="compteurs"></span>
      <!-- La version servie par le serveur, en permanence. Derivee de git, jamais ecrite a la
           main : un numero qu'on doit penser a incrementer finit par mentir. Ambre quand la
           page chargee est en retard sur elle. -->
      <span id="version" title="version du serveur — appuie pour le détail"></span>
    </span>
  </div>
</header>
<main id="flux"></main>
<!-- Ce que chaque tache de fond fait, et pour un workflow, ses agents un par un. Sur un
     telephone le survol n'existe pas : c'est le toucher sur la pastille qui ouvre ce
     panneau, et il se referme seul quand plus rien ne tourne.
     APRES le flux, et c'est tout l'objet du correctif du 7 decembre 2026. Pose sous
     l'en-tete, il vivait en haut du DOCUMENT : des qu'on lisait autre chose que le debut
     de la conversation il etait hors de l'ecran, derriere l'historique — c'est-a-dire
     tout le temps, puisqu'on vit en bas, sur le dernier message. Ici il est la ou le
     regard est deja quand on arrive au plus recent. -->
<div id="fond-detail" hidden></div>
<!-- Pendant une lecture, c'est la seule chose qu'on cherche. Le bandeau se pose AU-DESSUS
     de la barre de saisie et couvre le flux : couvrir du texte est le prix, et il est
     volontairement payé — on ne lit pas la conversation pendant qu'on l'écoute. -->
<!-- Une pile, parce que deux bandeaux peuvent valoir en même temps : Claude lit sa question
     à voix haute PENDANT qu'elle attend une réponse. Fixés chacun à « bottom:var(--barre) »,
     ils se recouvraient — et c'est le questionnaire, celui qui attend un geste, qui
     disparaissait sous l'autre. -->
<div id="pile-bas">
  <!-- Répondre en TOUCHANT, pas en écrivant. Une question à choix multiples arrivait ici
       sous forme de phrase : il fallait retaper l'intitulé d'une option, à une lettre près
       ou pas, sans savoir ce que la page en ferait. Les choix sont maintenant des cibles de
       52 px, la description de chacun est lisible sous son intitulé, et « autre réponse »
       reste là pour ce que l'oral fait de mieux — répondre à côté de la liste. -->
  <div id="questionnaire" hidden>
    <div id="q-tete">
      <span id="q-entete"></span><span id="q-rang"></span>
    </div>
    <div id="q-libelle"></div>
    <div id="q-options"></div>
    <div id="q-pied">
      <button id="q-autre" type="button" title="répondre librement, en écrivant ou à la voix">✎ autre réponse…</button>
      <button id="q-valider" type="button" hidden>valider</button>
    </div>
    <button id="q-rouvrir" type="button" hidden>▸ revoir les propositions</button>
  </div>
  <div id="lecture-barre" hidden>
    <!-- Le rail. On s'y DEPLACE : on tape dessus, ou on glisse. Il existait déjà, haut de
         trois pixels et sans le moindre écouteur — une décoration. Le prix se payait à
         chaque écoute : rater une phrase, ou vouloir réentendre le chiffre qui vient de
         passer, obligeait à tout reprendre depuis le début. C'est la chose qui manquait
         le plus ici, et c'est pour ça qu'on l'écoutait mal.
         `role=slider` et `tabindex` ne sont pas décoratifs non plus : sans eux, au clavier
         comme au lecteur d'écran, ce rail n'existe pas. Les flèches s'y déplacent. -->
    <div id="lecture-piste">
      <div id="lecture-jauge" role="slider" tabindex="0" aria-valuemin="0" aria-valuemax="100"
           aria-valuenow="0" aria-label="position dans la lecture"><i><u></u></i><b></b></div>
      <span id="lecture-temps"></span>
    </div>
    <div id="lecture-cmds">
      <!-- « au début » ne sert plus que pour la lecture du PC : ici, le rail le fait mieux,
           et d'un seul geste. Là-bas il n'y a pas de rail — le son joue dans une autre
           pièce, on ne connaît ni sa durée ni où il en est. -->
      <button id="lec-debut" type="button" hidden
              title="reprendre cette lecture depuis le début" aria-label="revenir au début">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6.8 5.6v12.8"/>
          <path class="plein" d="M18.4 6.6v10.8L10 12Z"/></svg></button>
      <!-- Reculer et avancer. Le libellé est dans l'infobulle, pas sur le bouton : à cinq
           cibles sur une rangée de téléphone, un mot par bouton les rend tous illisibles.
           Le double chevron se lit « un cran en arrière » partout, et c'est le compteur
           juste au-dessus qui dit de combien — des secondes, ou des phrases. -->
      <button id="lec-recul" type="button">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M11.4 7.4 6.8 12l4.6 4.6"/>
          <path d="M17.6 7.4 13 12l4.6 4.6"/></svg></button>
      <button id="lec-pause" type="button" title="mettre la lecture en pause">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <g class="si-pause"><rect class="plein" x="7.5" y="5.6" width="3.1" height="12.8"
             rx="1.1"/><rect class="plein" x="13.4" y="5.6" width="3.1" height="12.8" rx="1.1"/></g>
          <g class="si-jouer"><path class="plein" d="M9.2 6.3 18.2 12l-9 5.7Z"/></g>
        </svg></button>
      <button id="lec-avance" type="button">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12.6 7.4 17.2 12l-4.6 4.6"/>
          <path d="M6.4 7.4 11 12l-4.6 4.6"/></svg></button>
      <!-- Écouter plus vite. Une réponse de deux minutes tient en une à deux fois la
           vitesse, et c'est le geste qu'on fait sur tous les podcasts : on comprend très
           bien, on perd juste l'attente. Le réglage est gardé d'une lecture à l'autre —
           personne ne veut le reposer à chaque réponse. -->
      <button id="lec-vitesse" type="button" title="lire plus vite (le réglage est gardé)"></button>
      <button id="lec-couper" type="button" title="arrêter cette lecture"
              aria-label="arrêter cette lecture">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <rect class="plein" x="6.9" y="6.9" width="10.2" height="10.2" rx="2.4"/></svg></button>
    </div>
  </div>
</div>
<div id="saisie-barre">
  <!-- Une PILE, et pas trois éléments flottants au même endroit. Ils étaient tous ancrés à
       « bottom:100% » : la note d'historique se dessinait par-dessus l'extrémité droite de la
       zone d'attente, et l'indicateur de cogitation par-dessus sa gauche. Ça ne se voyait
       qu'avec des textes assez longs — donc au pire moment. Empilés, ils ne peuvent plus se
       recouvrir quelle que soit leur taille. -->
  <div id="pile-barre">
    <!-- Ce bandeau disait « Synaptisage », « Tergiversation », « Décorticage » : des mots
         tirés au sort toutes les deux secondes et demie, sans le moindre rapport avec ce qui
         se passait. Ils avaient l'apparence d'une information — on les lisait comme un état
         — et c'est pire que rien : on croit savoir. Ce qui compte tient désormais la
         première place, et c'est mesuré : le message est-il ARRIVÉ chez Claude, depuis
         combien de temps travaille-t-il. Le mot reste,
         minuscule et en retrait, parce qu'il fait une jolie preuve de vie animée — mais il
         ne prétend plus rien dire. -->
    <!-- L'etat de la liaison quand elle va mal. Il etait dit dans le PLACEHOLDER du champ
         de saisie : gris pale, sur une seule ligne, tronque des le deuxieme tiers de la
         phrase sur un telephone, et efface des qu'on tape une lettre. Autrement dit,
         l'information la plus importante du moment etait celle qu'on lisait le moins bien.
         Elle a maintenant sa place, sa couleur, et surtout des BOUTONS : devant une panne,
         ce qu'on veut n'est pas une description, c'est le geste qui repare. -->
    <div id="liaison" hidden>
      <div class="l-tete"><span class="l-point"></span><strong id="l-titre"></strong></div>
      <div id="l-dit"></div>
      <div id="l-cause"></div>
      <div id="l-actions"></div>
    </div>
    <div id="maj-bande" role="status" hidden>
      <div class="majb-tete"><strong id="majb-titre"></strong><span id="majb-duree"></span></div>
      <div id="majb-etapes"></div>
      <div id="majb-dit"></div>
      <div id="majb-actions"></div>
    </div>
    <div id="cogitation" hidden>
      <span class="spin"></span>
      <span id="cogite-mesure">envoyé…</span>
      <span id="mot"></span><span class="points"><i>.</i><i>.</i><i>.</i></span>
      <div id="cogite-tache" hidden></div>
    </div>
    <div id="en-attente" hidden></div>
    <!-- Ce qui attend la fin du tour pour partir tout seul, dans un tour NEUF. -->
    <div id="file" hidden></div>
    <div id="en-vol" hidden></div>
    <div id="note-barre" hidden></div>
    <div id="jointes" hidden></div>
  </div>
  <button id="bas" type="button" aria-label="revenir en bas et suivre" title="revenir en bas et suivre"><svg
  viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M6 13l6 6 6-6"/></svg></button>
  <form id="composer" autocomplete="off">
    <!-- Le champ D'ABORD, parce qu'il se dessine en premier : il occupe seul la premiere
         ligne de la barre. Le placer apres les boutons et le remonter en CSS aurait donne
         une tabulation qui traverse trois ronds avant d'atteindre la zone qu'on regarde. -->
    <textarea id="saisie" rows="1" class="une-ligne"
              placeholder="écrire au lieu de parler"
              aria-label="message à envoyer"></textarea>
    <!-- Vider la barre, et revenir en arriere. Deux gestes qui n'existaient qu'au CLAVIER :
         tout selectionner pour effacer, et les fleches haut/bas pour remonter l'historique
         des messages envoyes. Un telephone n'a ni l'un ni l'autre — il fallait poser le
         curseur dans le champ, selectionner a la main, effacer.

         « Je ne veux pas appuyer dessus sans faire expres. » Deux choses s'en chargent, et
         aucune n'est une confirmation. D'abord le PLACEMENT : dans le coin HAUT du champ,
         pendant que le pouce vit en bas de l'ecran, sur le micro et sur « envoyer » — le
         champ, on n'y monte que pour poser un curseur. Ensuite, et c'est la vraie
         protection : la croix ne DETRUIT pas, elle range. Ce qu'elle efface part dans le
         meme historique que la fleche remonte, donc une fausse manoeuvre se rattrape d'un
         appui. Une confirmation, elle, couterait un geste a CHAQUE fois pour parer un
         accident rare — et on finit par la valider sans la lire.

         Aucun n'apparait pour rien : la croix avec du texte, « revenir » avec un
         historique, « revenir au brouillon » une fois qu'on remonte. -->
    <button id="vider-barre" type="button" class="geste" hidden
            title="vider la barre — récupérable par la flèche">
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M7 7l10 10M17 7L7 17"/></svg></button>
    <button id="histo-prec" type="button" class="geste" hidden
            title="remonter d'un message (flèche haut)">
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M9 14.5 4.5 10 9 5.5"/><path d="M4.5 10h9.2a5.8 5.8 0 0 1 0 11.6H8"/></svg>
    </button>
    <button id="histo-suiv" type="button" class="geste" hidden
            title="redescendre d'un message (flèche bas)">
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M15 14.5 19.5 10 15 5.5"/><path d="M19.5 10h-9.2a5.8 5.8 0 0 0 0 11.6H16"/></svg>
    </button>
    <!-- Le micro du PC, et il n'a plus que ce bouton-ci : celui de l'en-tete a ete retire,
         il ne servait a rien. C'est au bas de la page que le regard est quand on dicte — le
         texte s'y ecrit, et la relecture s'y fait. A gauche, parce que depuis un telephone on
         n'est pas dans la piece ou ce micro se trouve : il est masque la-bas, et ici il ne
         prend pas la place du pouce. -->
    <button id="micro-bas" type="button" class="micro-rond"
            title="couper ou rouvrir le micro (touche m)">
      <span class="ondes"><i></i><i></i><i></i><i></i><i></i></span>
    </button>
    <!-- Couper la lecture depuis ICI. Le bouton existait déjà, mais collé à la réponse
         concernée, dans le flux : il fallait remonter la retrouver pour s'en servir, alors
         qu'on veut couper au moment où l'on décide de reprendre la parole — et à ce
         moment-là on est en bas. Il n'apparaît que pendant une lecture : un bouton grisé en
         permanence occuperait la place sans jamais servir. -->
    <button id="couper-lecture" type="button" class="micro-rond coupe-son" hidden
            title="couper la lecture en cours (ou dis « chut »)">
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <rect x="6.4" y="6.4" width="11.2" height="11.2" rx="2.6"/></svg></button>
    <!-- Joindre une image. A gauche, volontairement : c'est un geste de circonstance, pas un
         geste de chaque tour. Lui donner la place du pouce la prendrait a ce qui sert dix
         fois plus souvent. -->
    <label id="joindre" class="micro-rond" title="joindre une photo ou une capture">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path
        d="M3.75 8.75h2.9l1.4-2.5h7.9l1.4 2.5h2.9a1 1 0 0 1 1 1v8.5a1 1 0 0 1-1 1H3.75a1 1 0
           0 1-1-1v-8.5a1 1 0 0 1 1-1Z"/><circle cx="12" cy="14" r="3.4"/></svg>
      <input type="file" accept="image/*" multiple hidden>
    </label>
    <!-- La zone du pouce : lire, dicter, envoyer, dans l'ordre ou la main les rencontre.
         Rien ne part sans l'appui sur « envoyer » — « quand partir » et « retenir » reglaient
         un envoi automatique qui n'existe plus.
         « envoyer » reste le dernier, a l'extremite : c'est la place qu'il occupe dans toutes
         les messageries, et une habitude de dix ans vaut mieux qu'un rangement plus logique.
         Il est de surcroit DESACTIVE tant que la barre est vide — donc pendant toute la
         dictee, la seule cible vivante sous le pouce est le micro. On ne peut pas se tromper
         de bouton quand un seul repond. -->
    <div id="depart">
      <!-- Lire les reponses SUR CET APPAREIL. Rien a voir avec le bouton precedent : celui-la
           coupe la voix qui sort du PC, celui-ci fait parler le telephone qu'on tient.
           Eteint au chargement, toujours, et ce n'est pas un reglage prudent — c'est une
           contrainte de WebKit. iOS refuse toute synthese qui ne descend pas d'un geste de
           l'utilisateur : une page qui tenterait de parler toute seule a l'ouverture resterait
           muette pour le reste de la session, sans erreur. Le premier appui sert donc de clef,
           et c'est exactement le geste demande. -->
      <button id="lire-ici" type="button" class="micro-rond" hidden
              aria-pressed="false" title="lire les réponses sur cet appareil">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path
          d="M4 9.5h3.2L12 5.6v12.8L7.2 14.5H4a1 1 0 0 1-1-1v-3a1 1 0 0 1 1-1Z"/>
          <path class="onde1" d="M15.6 9.2a4 4 0 0 1 0 5.6"/>
          <path class="onde2" d="M18.1 6.8a7.5 7.5 0 0 1 0 10.4"/></svg>
      </button>
      <!-- Dicter AVEC CET APPAREIL. Le micro rond, a gauche, pilote le micro du PC — celui
           qui tient la session et la chaine de reconnaissance. Vu du telephone, il est donc
           inutilisable : on n'est pas dans la piece. Celui-ci fait ecouter le telephone qu'on
           tient, et ecrit dans la barre comme le ferait la dictee du PC. -->
      <button id="dicter-ici" type="button" class="micro-rond" hidden
              aria-pressed="false" title="dicter avec le micro de cet appareil">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <rect x="9.2" y="3" width="5.6" height="10.4" rx="2.8"/>
          <path d="M5.8 11.4a6.2 6.2 0 0 0 12.4 0"/><path d="M12 17.6V21"/></svg>
      </button>
      <!-- Piloter le tour en cours : le comportement d'AVANT cette version, devenu le
           geste secondaire. Il n'apparait que pendant un tour, parce que c'est le seul
           moment ou il veut dire quelque chose de different d'« envoyer ».

           Pourquoi le defaut a change de camp. Un message envoye pendant qu'un tour tourne
           est injecte DANS ce tour par le SDK : la nouvelle tache est lue au milieu du plan
           de l'ancienne, le bilan parle des deux, et l'effort n'est pas reajuste. C'est
           parfois exactement ce qu'on veut — « non, pas ce fichier », « ajoute les tests » —
           mais c'est rarement ce qu'on veut, et ca ne se voyait nulle part. Le geste sur
           est donc celui qui tombe sous le pouce, et l'autre reste a cote de lui. -->
      <button id="maintenant" type="button" hidden
              title="injecter dans le tour en cours, au lieu d'attendre sa fin">maintenant</button>
      <button id="envoyer" type="submit" disabled>envoyer</button>
    </div>
  </form>
</div>
<script>
// Bandeau de diagnostic : une exception au chargement laissait une page muette, sans
// rien dans le flux pour l'expliquer. Ici elle s'affiche en bas de l'écran, avec sa ligne.
(function(){
  function montrer(t){
    var b=document.getElementById("diag-js");
    if(!b){b=document.createElement("div");b.id="diag-js";
      b.style.cssText="position:fixed;bottom:0;left:0;right:0;z-index:99;max-height:40vh;overflow:auto;"
        +"padding:8px 12px;font:12px/1.4 ui-monospace,monospace;color:#ffb86b;background:#1a1408;"
        +"border-top:1px solid #ffb86b66;white-space:pre-wrap;word-break:break-all";
      var x=document.createElement("button");x.textContent="✕";
      x.style.cssText="float:right;background:none;border:0;color:inherit;font-size:16px;cursor:pointer";
      x.onclick=function(){b.remove()};b.appendChild(x);
      document.body.appendChild(b);}
    var l=document.createElement("div");l.textContent=t;b.appendChild(l);
  }
  addEventListener("error",function(e){
    montrer("⚠ JS : "+(e.message||e)+(e.filename?" @"+e.lineno+":"+e.colno:""));
  });
  addEventListener("unhandledrejection",function(e){
    montrer("⚠ promesse : "+(e.reason&&e.reason.message||e.reason));
  });
})();
// --- les familles de lignes -------------------------------------------------------------
// Dix-huit boutons alignes ne disent ni ce qu'ils montrent ni pourquoi on voudrait les
// couper : il fallait les avoir ecrits pour s'en souvenir. Regroupes par famille, avec une
// phrase par ligne, le filtre devient lisible sans documentation.
//
// Source unique : le libelle du badge, l'explication et le defaut sont declares ICI. Une
// deuxieme liste aurait derive de celle-ci, et c'est deja arrive — le genre « session »
// arrivait dans le flux sans figurer dans les libelles, donc sa ligne etait creee
// invisible et AUCUN filtre ne pouvait la montrer.
const GROUPES = [
  { nom: "Conversation", aide: "ce qui a été dit, d'un côté comme de l'autre", genres: [
    { g: "toi",     lib: "toi",      quoi: "tes messages — une ligne par message pris en compte" },
    { g: "partiel", lib: "toi…",     quoi: "la transcription en cours, avant validation", cache: true },
    { g: "voix",    lib: "claude",   quoi: "ce que Claude dit à voix haute" },
    // Décoché par défaut : le texte retenu est déjà DANS la barre de saisie, avec sa note
    // qui dit pourquoi. La ligne du flux ne fait que répéter ce qu'on a sous les yeux, et
    // elle le répète au moment le plus chargé. Elle reste disponible pour relire après coup.
    { g: "dictee",  lib: "retenu",   quoi: "dit mais pas envoyé — ça attend dans la barre",
      cache: true },
    { g: "attente", lib: "attente",  quoi: "une autre conversation parle, celle-ci patiente" },
    { g: "question", lib: "question", quoi: "Claude te demande quelque chose, et ta réponse" },
    { g: "attente_reponse", lib: "attend ta réponse",
      quoi: "une question posée et pas encore répondue — la conversation s'arrête là" },
  ]},
  { nom: "Travail", aide: "ce que Claude fait pendant qu'il travaille", genres: [
    { g: "pensee",   lib: "réflexion", quoi: "sa réflexion, au fil de sa production" },
    { g: "texte",    lib: "écrit",     quoi: "sa réponse écrite, mise en forme — c'est celle qu'on lit" },
    { g: "outil",    lib: "actions",   quoi: "ce qu'il fait, rangé par tâche — touche une action pour son détail" },
    { g: "resultat", lib: "résultat",  quoi: "la sortie de chaque action — souvent longue", cache: true },
    // Décoché par défaut : sur un téléphone, ce bilan chiffré s'intercale entre deux
    // choses à lire sans rien apprendre à qui écoute — le nombre d'actions et les jetons
    // se regardent après coup, pas au milieu d'une conversation. Il reste coché d'un
    // doigt. ATTENTION : un tour qui s'est MAL terminé reste visible quoi qu'il arrive
    // (voir `toujoursVisible`) — c'est la seule ligne qui dise pourquoi, et la masquer
    // ramènerait exactement le silence qu'on vient de corriger.
    { g: "tour",     lib: "tour",      quoi: "le bilan d'un tour : actions, durée, jetons, fenêtre",
      cache: true },
    // Décoché par défaut. Cette ligne ne raconte pas le travail, elle raconte la décision
    // de ne pas en parler tout de suite — « je garde ce bilan pour le dire avec la suite ».
    // Elle s'intercale entre deux choses à lire, et ce qu'elle annonce est déjà dans le
    // panneau des tâches de fond, en plus détaillé : qui tourne, depuis quand, et ce qu'il
    // fait à cette seconde. Deux récits du même fait, dont un dans le flux de la
    // conversation : c'est celui-là qui gêne.
    { g: "attente_fond", lib: "dit plus tard",
      quoi: "un tour qui n'annonçait qu'une attente : gardé pour être dit avec la suite, en une seule écoute",
      cache: true },
    { g: "reprise_auto", lib: "reprise auto",
      quoi: "un tour coupé par une panne technique, reparti tout seul — sans rien te redemander" },
    // Décoché par défaut : c'est un ÉTAT, publié pour ce qui regarde la session du dehors —
    // le superviseur, qui ferme les sessions silencieuses et fermerait sinon celle qui a un
    // rendez-vous. Dans le flux, la ligne « reprise auto » juste au-dessus dit déjà la même
    // chose, en français et avec l'heure. Deux récits du même fait, et ici on republie
    // toutes les cinq minutes : laissé coché, il remplirait la conversation d'une attente.
    { g: "attente_quota", lib: "attente de quota",
      quoi: "le rendez-vous pris avec une fenêtre pleine : à quelle heure ça repart",
      cache: true },
    { g: "contexte", lib: "contexte",  quoi: "la conversation compactée, et ce qu'elle pesait" },
  ]},
  { nom: "Commandes", aide: "ce que tu pilotes, à la voix ou depuis cette page", genres: [
    // Décoché par défaut : ces lignes racontent la machinerie d'ici — « micro mis en veille
    // après 20 min de silence », un ordre tapé sur cette page. Rien de tout ça n'est la
    // conversation, et ça s'intercale dedans.
    { g: "ordre",      lib: "ordre local", quoi: "un ordre exécuté ici, jamais transmis à Claude",
      cache: true },
    { g: "micro",      lib: "micro",       quoi: "ouverture et coupure du micro", cache: true },
    { g: "arret",      lib: "arrêt",       quoi: "arrêt du travail en cours" },
    // Décoché par défaut : un changement de modèle est un RÉGLAGE, pas un moment de la
    // conversation. Le plus fréquent est même invisible à qui le subit — un emprunt d'un
    // tour se rend tout seul à la fin, et posait donc une ligne « opus 5 » en bas d'un
    // échange que personne n'avait demandé à changer. L'information reste : le sélecteur
    // en haut porte le modèle courant, et s'allume quand ce n'est pas celui de la session.
    { g: "modele",     lib: "modèle",      quoi: "changement de modèle, permanent ou d'un tour — le sélecteur en haut le dit déjà",
      cache: true },
    { g: "effort",     lib: "effort",      quoi: "changement du niveau d'effort" },
    { g: "permission", lib: "permission",  quoi: "une autorisation demandée, et ta réponse" },
  ]},
  { nom: "Système", aide: "l'état de la machinerie — utile quand quelque chose cloche", genres: [
    // Le fil porte des messages que la machine insère sous le rôle « user » : fin de tâche
    // de fond, résumé de compactage, commande locale. Ils s'affichaient en « toi », et
    // signaient donc à ta place. Genre à part, parce qu'ils ne sont ni toi ni Claude.
    // Décoché par défaut, même raison : ce que le harnais s'écrit à lui-même n'a jamais été
    // dit par personne. Le lire au milieu d'un échange fait chercher un sens qu'il n'a pas.
    { g: "systeme",     lib: "machine", quoi: "ce que la machine a inséré dans le fil : fin de tâche de fond, compactage, commande locale",
      cache: true },
    { g: "session",     lib: "session", quoi: "l'identifiant de session, celui qui sert à reprendre" },
    { g: "reprise",     lib: "reprise", quoi: "le rechargement d'une conversation précédente" },
    { g: "quota_seuil", lib: "quota",   quoi: "franchissement d'un palier de rate limit" },
    { g: "erreur",      lib: "erreur",  quoi: "ce qui a échoué" },
    { g: "log",         lib: "log",     quoi: "le journal technique de LiveKit et des modules", cache: true },
  ]},
];

const LIB = {};
const actifs = new Set();
for (const fam of GROUPES) {
  for (const e of fam.genres) {
    LIB[e.g] = e.lib;
    if (!e.cache) actifs.add(e.g);
  }
}
const flux = document.getElementById("flux");
const barre = document.getElementById("filtres");
let suivre = true, quota = [], quotaReleve = null;

// --- le mouvement : rien ne se teleporte ---------------------------------------------------
//
// « Prefere les decalages smooth plutot qu'en teleportation » (28 decembre 2026). Chaque
// changement se fait D'UN COUP dans la mise en page, puis l'ecart se rattrape a l'ecran : le
// code qui mesure lit toujours la verite, et un mouvement interrompu repart d'ou il est VU.
// « Reduire les animations » sur le telephone, onglet cache, vieux navigateur : tout redevient
// instantane.
const DUREE = 220, COURBE = "cubic-bezier(.22,1,.36,1)";
const mouvements = new Map();   // element -> animation en cours
function enDouceur() {
  return typeof matchMedia === "function" && !matchMedia("(prefers-reduced-motion: reduce)").matches
    && document.visibilityState !== "hidden" && typeof Element === "function"
    && typeof Element.prototype.animate === "function";
}
function animer(el, images) {
  const a = el.animate(images, { duration: DUREE, easing: COURBE });
  mouvements.set(el, a);
  a.onfinish = a.oncancel = () => { if (mouvements.get(el) === a) mouvements.delete(el); };
}
function arreterMouvement(el) {
  const a = mouvements.get(el);
  if (a) { mouvements.delete(el); a.cancel(); }
}
function finirMouvements() {
  for (const el of [...mouvements.keys()]) arreterMouvement(el);
  if (glisse) { arreterGlisse(); window.scrollTo(0, document.body.scrollHeight); }
}
// `changer` modifie l'element ; sa hauteur passe de ce qu'on voyait a ce qu'elle doit etre.
// `marge` : la marge du dessous suit, pour que la somme des deux ne bouge jamais.
function glisserHauteur(el, changer, marge = false) {
  if (!el || !enDouceur()) { changer(); return; }
  const boite = el.getBoundingClientRect(), h0 = boite.height;
  const m0 = marge ? getComputedStyle(el).marginBottom : "";
  arreterMouvement(el);
  changer();
  const h1 = el.getBoundingClientRect().height;
  // Hors de l'ecran, personne ne le verrait : on ne paie pas la mise en page.
  if (!h0 || !h1 || Math.abs(h1 - h0) < 2 || boite.bottom < 0 || boite.top > innerHeight) return;
  const image = (h, m) => Object.assign({ height: h + "px", overflow: "clip",
    boxSizing: "border-box", alignContent: "flex-start" }, marge ? { marginBottom: m } : {});
  animer(el, [image(h0, m0), image(h1, marge ? getComputedStyle(el).marginBottom : "")]);
}

// Une pile posee sur la barre : ce qui arrive monte en fondu, ce qui etait la glisse a sa
// nouvelle place. Un seul mecanisme pour toutes les notes, au lieu d'une transition chacune.
const piles = new Map();        // pile -> places connues de ses enfants
function glisserPile(pile) {
  const places = piles.get(pile);
  if (!places) return;
  const doux = enDouceur();
  // Le repere est le BAS de la pile : la barre d'adresse qui se replie n'est pas un mouvement.
  const base = getComputedStyle(pile).position === "fixed" ? -pile.offsetHeight : pile.offsetTop;
  for (const el of pile.children) {
    if (!el.offsetHeight) { places.delete(el); arreterMouvement(el); continue; }
    const y = base + el.offsetTop, avant = places.get(el);
    places.set(el, y);
    if (!doux || avant === y) continue;
    if (avant === undefined) {
      animer(el, [{ opacity: 0, transform: "translateY(10px)" }, { opacity: 1, transform: "none" }]);
      continue;
    }
    const la = mouvements.has(el) ? new DOMMatrixReadOnly(getComputedStyle(el).transform).m42 : 0;
    arreterMouvement(el);
    animer(el, [{ transform: `translateY(${avant + la - y}px)` }, { transform: "none" }]);
  }
}

// Le bas de la page se rejoint en glissant. C'est une POURSUITE et pas un trajet : pendant
// qu'une reponse s'ecrit le bas recule sans cesse, et un trajet recommence a chaque mot.
// Un geste du doigt l'arrete net. Loin du bas, on arrive d'un coup — l'historique qui se
// charge — sauf si on l'a demande (`voulu`) : alors on glisse sur le dernier ecran.
let glisse = 0, glisseY = 0, glisseT = 0;
const fondDePage = () => Math.max(0, document.documentElement.scrollHeight - innerHeight);
function arreterGlisse() { if (glisse) cancelAnimationFrame(glisse); glisse = 0; }
function allerEnBas(voulu = false) {
  if (glisse) return;
  // Une conversation qu'on recharge arrive en bas, elle ne defile pas devant nous.
  const reste = enDouceur() && !enRejeu ? fondDePage() - scrollY : 0;
  if (reste < 2 || (reste > innerHeight && !voulu)) {
    window.scrollTo(0, document.body.scrollHeight);
    return;
  }
  glisseY = Math.max(scrollY, fondDePage() - innerHeight);
  glisseT = performance.now();
  glisse = requestAnimationFrame(pasDeGlisse);
}
function pasDeGlisse(t) {
  const fond = fondDePage(), dt = Math.min(50, Math.max(0, t - glisseT));
  glisseT = t;
  glisseY = Math.max(glisseY, fond - innerHeight);   // jamais plus d'un ecran de retard
  glisseY += (fond - glisseY) * (1 - Math.exp(-dt / 75));
  if (Math.abs(fond - glisseY) < 1) {
    glisse = 0;
    window.scrollTo(0, document.body.scrollHeight);
    demanderMajSuivre();
    return;
  }
  window.scrollTo(0, glisseY);
  glisse = requestAnimationFrame(pasDeGlisse);
}
if (typeof addEventListener === "function") {
  const reprendreLaMain = (ev) => {
    if (!glisse || (ev.target && ev.target.closest && ev.target.closest("#saisie-barre, #pile-bas"))) return;
    arreterGlisse(); demanderMajSuivre();
  };
  addEventListener("touchmove", reprendreLaMain, { passive: true });
  addEventListener("wheel", reprendreLaMain, { passive: true });
  addEventListener("keydown", (ev) => {
    if (["PageUp", "PageDown", "Home", "ArrowUp"].includes(ev.key)) reprendreLaMain(ev);
  });
  // Onglet cache : plus aucune image n'est dessinee, la poursuite resterait en plan.
  addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") finirMouvements(); });
}
// Ce que Claude FAIT, rangé par tâche (voir `poserAction`).
const lesActions = new Map();      // identifiant de l'action -> son état et ses éléments
const blocsDelegues = new Map();   // l'action qui a délégué -> le bloc de ce délégué
let blocOuvert = null, titreTache = "", actionsTour = 0;
// Le numéro du dernier événement affiché. Toute la protection contre les doublons tient
// là : le serveur numérote, la page ignore ce qui est déjà passé. Ça couvre le rejeu
// d'historique à la reconnexion ET le cas où deux sockets seraient vivantes en même temps.
let vuJusqua = 0;
// Les états rejoués à la connexion, par numéro : l'historique qui suit les contient aussi et
// ne doit pas les repasser. Seuls « config » et « session » ajoutent une ligne au flux ;
// les autres états ne font que régler des panneaux, et se rejouent sans risque.
const etatsRejoues = new Set();
const ETATS_EN_LIGNE = new Set(["config", "session"]);
// Les numeros n'ont de sens que chez l'agent qui les donne, et un agent neuf repart de 1. Sans
// ce reperage, une page restee ouverte pendant une mise a jour ignorait TOUT ce que le nouveau
// disait. Il rejoue la conversation entiere : on repart donc d'un flux vide, sinon elle
// s'afficherait deux fois. La barre de saisie, elle, ne bouge pas.
let serieConnue = "";
function suivreSerie(serie) {
  if (!serie || serie === serieConnue) return;
  serieConnue = serie;
  if (!vuJusqua && !etatsRejoues.size) return;      // premiere liaison : rien a oublier
  vuJusqua = 0;
  etatsRejoues.clear();
  oublierFlux();
}
function dejaVu(e) {
  if (typeof e.n !== "number") return false;   // événement d'une version sans numéro
  if (etatsRejoues.has(e.n)) return true;
  if (e.n <= vuJusqua) return true;
  vuJusqua = e.n;
  return false;
}

// Une liste deroulante par famille. <details> porte l'ouverture et la fermeture sans une
// ligne de JS ; on ne code que ce qui a du sens metier : l'etat des cases et le compteur.
// Un filtre masque ce qui est ROUTINIER, jamais ce qui est anormal. Le bilan d'un tour est
// décoché par défaut parce qu'il ne dit rien d'intéressant quand tout va bien ; mais c'est
// AUSSI la seule ligne qui porte « pourquoi ça s'est arrêté ». La masquer dans ce cas-là
// rendrait un tour coupé parfaitement silencieux — la panne qu'on a passé la veille à faire
// parler. Ces lignes-là portent donc une marque, et elles passent outre le filtre.
function toujoursVisible(e) {
  return e.genre === "tour" && !!(e.pourquoi || (e.erreurs && e.erreurs.length));
}

function appliquerFiltres() {
  for (const el of flux.children) {
    if (!el.dataset.g) continue;
    el.style.display = (actifs.has(el.dataset.g) || el.dataset.toujours) ? "" : "none";
  }
  // La sortie d'une action vit sous son action, pas sur une ligne à elle.
  for (const a of lesActions.values()) majDetail(a);
}

for (const fam of GROUPES) {
  const bloc = document.createElement("details");
  bloc.className = "famille";

  const titre = document.createElement("summary");
  const compteur = document.createElement("b");
  const majCompteur = () => {
    const n = fam.genres.filter(e => actifs.has(e.g)).length;
    compteur.textContent = `${n}/${fam.genres.length}`;
    // Une famille entierement coupee doit se voir sans l'ouvrir.
    titre.classList.toggle("vide", n === 0);
    titre.classList.toggle("pleine", n === fam.genres.length);
  };
  titre.append(document.createTextNode(fam.nom + " "), compteur);
  titre.title = fam.aide;
  bloc.appendChild(titre);

  const panneau = document.createElement("div");
  panneau.className = "panneau";

  const aide = document.createElement("p");
  aide.className = "aide";
  aide.textContent = fam.aide;
  panneau.appendChild(aide);

  const cases = [];
  for (const e of fam.genres) {
    const ligne = document.createElement("label");
    const boite = document.createElement("input");
    boite.type = "checkbox";
    boite.checked = actifs.has(e.g);
    boite.onchange = () => {
      boite.checked ? actifs.add(e.g) : actifs.delete(e.g);
      majCompteur();
      appliquerFiltres();
    };
    cases.push({ boite, g: e.g });
    const nom = document.createElement("span");
    nom.className = "nom";
    nom.textContent = e.lib;
    const quoi = document.createElement("span");
    quoi.className = "quoi";
    quoi.textContent = e.quoi;
    ligne.append(boite, nom, quoi);
    panneau.appendChild(ligne);
  }

  // « tout / rien » : sans ca, couper une famille de cinq lignes demande cinq clics.
  const barreTout = document.createElement("div");
  barreTout.className = "tout-rien";
  for (const [libelle, veut] of [["tout", true], ["rien", false]]) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = libelle;
    b.onclick = () => {
      for (const c of cases) {
        c.boite.checked = veut;
        veut ? actifs.add(c.g) : actifs.delete(c.g);
      }
      majCompteur();
      appliquerFiltres();
    };
    barreTout.appendChild(b);
  }
  panneau.appendChild(barreTout);

  bloc.appendChild(panneau);
  majCompteur();
  barre.appendChild(bloc);
}

// Un clic ailleurs referme les listes : elles recouvrent le flux, et rester ouvertes en
// lisant est exactement ce qui gene.
addEventListener("click", ev => {
  for (const d of barre.querySelectorAll("details[open]")) {
    if (!d.contains(ev.target)) d.open = false;
  }
});

const fmtJetons = n => n >= 1000 ? `${(n / 1000).toFixed(n >= 10000 ? 0 : 1)} k` : String(n);

// Sur un siege entreprise le montant en dollars ne veut rien dire ; ce qui contraint le
// travail, c'est la fenetre de rate limit. L'en-tete affiche donc les pourcentages.
// Le temps qui reste avant reinitialisation, calcule ICI a partir de l'echeance absolue
// envoyee par le serveur. Une echeance connue n'a pas besoin d'etre redemandee pour etre
// affichee en temps reel : le pourcentage se rafraichit aux moments utiles, le decompte
// avance tout seul, et le reseau ne bouge pas.
function resteAvant(iso) {
  if (!iso) return "";
  const t = Date.parse(iso);
  if (isNaN(t)) return "";
  const min = Math.floor((t - Date.now()) / 60000);
  if (min <= 0) return "maintenant";
  if (min < 60) return `${min} min`;
  const h = Math.floor(min / 60), m = min % 60;
  if (h < 24) return `${h} h ${String(m).padStart(2, "0")}`;
  return `${Math.floor(h / 24)} j ${h % 24} h`;
}

function majCompteurs() {
  const pastilles = quota.map(f => {
    const c = f.pct >= 90 ? "chaud" : f.pct >= 70 ? "tiede" : "";
    const reste = resteAvant(f.reset_iso);
    // « 5h » laissait croire qu'il restait cinq heures : c'etait la LARGEUR de la fenetre.
    // Le nom dit maintenant sa fonction, et le temps restant est affiche a cote.
    const detail = [ech(f.taille || f.cle)];
    if (reste) detail.push(`renouvelée dans ${reste}`);
    if (f.reset) detail.push(`soit à ${ech(f.reset)}`);
    return `<span class="q ${c}" title="${detail.join(" — ")}">${ech(f.cle)} `
         + `<b>${f.pct.toFixed(0)} %</b>`
         + (reste ? `<i>${ech(reste)}</i>` : "") + `</span>`;
  }).join("");
  // Tant qu'aucune lecture n'est arrivee, on le DIT : une en-tete vide laissait croire a une
  // panne alors que la premiere lecture etait simplement en cours.
  const attente = quota.length ? "" : `<span class="q vide">quota…</span>`;
  // Un chiffre qui a vieilli le dit. Le tableau releve toutes les cinq minutes ; au-dela de
  // dix, le compte ne repond plus, et un pourcentage sans date se lit comme s'il etait neuf.
  const age = quotaReleve ? Math.floor((Date.now() / 1000 - quotaReleve) / 60) : 0;
  const vieux = quota.length && age > 10
    ? `<span class="q vide" title="le compte ne répond plus depuis : dernier chiffre connu">`
      + `relevé il y a ${age < 60 ? `${age} min` : `${Math.floor(age / 60)} h`}</span>` : "";
  document.getElementById("compteurs").innerHTML =
    pastilles + vieux + attente;
}

// Le decompte avance seul, une fois par minute : c'est la granularite affichee, donc rien de
// plus fin n'aurait d'effet visible — et c'est zero requete.
setInterval(() => { if (quota.length) majCompteurs(); }, 30000);

const ech = s => String(s ?? "").replace(/[&<>]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));

// --- rendre le markdown de la reponse ecrite ----------------------------------------------
//
// Pourquoi c'est ici et pas dans une bibliotheque : la page est servie par un serveur local
// sans acces reseau garanti, et tirer un paquet de 40 ko pour du gras et des puces serait
// payer cher une chose qu'on fait en cinquante lignes. Ce qui est couvert est ce que Claude
// ecrit reellement : gras, italique, code, listes, titres, citations, blocs de code, liens.
//
// Le principe de sécurité tient en un mot : on ECHAPPE D'ABORD, on balise ensuite. Rien de
// ce qui vient du modele ne peut donc devenir une balise ; seules les balises que CE code
// pose existent. Les liens sont filtres sur leur schema — un `javascript:` redevient du
// texte, parce qu'un lien de la conversation se tape au doigt sans reflechir.
function mdEnLigne(t) {
  return ech(t)
    // Le code en premier : ce qu'il contient ne doit plus etre interprete ensuite. Sans ca
    // un `**` cite dans du code deviendrait du gras, et le code mentirait.
    .replace(/`([^`\n]+)`/g, (m, c) => "\u0000c" + c.replace(/\*/g, "\u0001") + "\u0000")
    .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*\w])\*([^*\n]+)\*/g, "$1<em>$2</em>")
    .replace(/(^|[^_\w])_([^_\n]+)_/g, "$1<em>$2</em>")
    .replace(/\[([^\]\n]+)\]\(([^)\s]+)\)/g, (m, texte, url) =>
      /^https?:\/\//i.test(url)
        ? `<a href="${url.replace(/"/g, "%22")}" target="_blank" rel="noreferrer">${texte}</a>`
        : `${texte} (${url})`)
    .replace(/\u0001/g, "*")
    .replace(/\u0000c([^\u0000]*)\u0000/g, "<code>$1</code>");
}

// Ce qui PROPOSE quelque chose, cote page. La meme liste qu'en Python (voix/propositions.py)
// et il faut qu'elle le reste : si la page surligne une phrase que le registre n'a pas
// retenue, on cherche dans la liste une chose qu'on vient de voir en jaune et qui n'y est
// pas. `test_front_cas.js` tient les deux cotes sur les memes phrases.
//
// Pourquoi surligner ALORS QU'il y a une liste : la liste se consulte, le flux se subit.
// « Des fois elles sont au milieu du message, je ne les regarde pas » — une proposition
// doit pouvoir accrocher l'oeil la ou elle est ecrite, sans rien ouvrir.
// La liste est celle de voix/propositions.py, alternative par alternative, et elle
// doit le rester : la page surligne, le registre retient, et voir l'un sans l'autre
// fait chercher une proposition dans une liste ou elle n'est pas. Un test compare
// les deux listes a chaque passage.
const MARQUEURS_PROP = [
  "\\bje (te )?propose\\b",
  "\\bje sugg[èe]re\\b",
  "\\bon (pourrait|devrait|gagnerait)\\b",
  "\\bil (faudrait|faudra|resterait)\\b",
  "\\bil reste [àa]\\b",
  "\\breste [àa] faire\\b",
  "\\bce qui reste\\b",
  "\\bprochaine[s]? [ée]tape[s]?\\b",
  "[àa] faire (ensuite|plus tard|un jour)\\b",
  "\\bje ferais (ensuite|bien)?\\b",
  "\\bsi tu veux,? je (peux|pourrais)\\b",
  "\\bje peux (aussi|ensuite|le faire)\\b",
  "(ça|cela|ca) m[ée]riterait\\b",
  "\\bm[ée]riterait (d'|de |un|une)\\b",
  "\\bune piste\\b",
  "\\bpiste[s]? ([àa] creuser|possible)\\b",
  "\\bla suite logique\\b",
  "\\bl'[ée]tape d'apr[èe]s\\b",
  "\\bje n'ai pas (trait[ée]|fait|couvert|touch[ée])\\b",
  "\\bnon trait[ée]\\b",
  "\\bpas (encore )?trait[ée]\\b",
  "\\bun cran plus loin\\b",
  "\\bam[ée]lioration[s]? (possible|[àa] faire)\\b",
  "\\bdis-?\\s?moi si j'(enchaîne|enchaine|y vais|attaque)\\b",
  "\\bveux-tu que je\\b",
  "\\btu veux que je\\b",
];
const MARQUE_PROP = new RegExp(MARQUEURS_PROP.join("|"), "i");
const ANNULE_PROP = new RegExp("\\b(aurait fallu|ne pourrait pas|n'aurait|il fallait)\\b", "i");

function proposante(ligne) {
  const t = String(ligne || "");
  return t.length >= 25 && MARQUE_PROP.test(t) && !ANNULE_PROP.test(t);
}

// Enrobe la LIGNE entiere, pas la phrase. Decouper en phrases imposerait de recoudre du
// HTML deja balise — et une balise coupee en deux casse la mise en page du message entier,
// ce qui coute infiniment plus cher qu'un surlignage trop large.
function ligneRendue(l) {
  const html = mdEnLigne(l);
  return proposante(l) ? '<span class="prop">' + html + "</span>" : html;
}

function md(src) {
  const lignes = String(src ?? "").split("\n");
  const sortie = [];
  let para = [], liste = null, bloc = null, langue = "";
  const viderPara = () => {
    if (!para.length) return;
    // Un retour a la ligne simple reste un retour a la ligne. Le markdown strict le mange,
    // et ce n'est pas ce qu'on veut ici : une reponse se lit sur un telephone, et la coupe
    // voulue par l'auteur porte du sens.
    sortie.push("<p>" + para.map(ligneRendue).join("<br>") + "</p>");
    para = [];
  };
  const viderListe = () => {
    if (!liste) return;
    sortie.push(`<${liste.type}>` + liste.items.map(i => "<li>" + ligneRendue(i) + "</li>").join("")
                + `</${liste.type}>`);
    liste = null;
  };
  const vider = () => { viderPara(); viderListe(); };

  // Un bloc de code est le seul objet d'une reponse qu'on ne lit pas : on le PREND. Il
  // sort donc du paragraphe — une barre qui nomme le langage, et un bouton pour le copier
  // d'un doigt. Avant, il fallait le selectionner a la main sur un telephone, c'est-a-dire
  // viser le debut, tenir, faire glisser jusqu'au bout sans que la page defile.
  const blocRendu = (lignesCode, langue) =>
    `<figure class="bloc"><figcaption><span class="langue">${ech(langue || "texte")}</span>`
    + `<button type="button" class="copier">copier</button></figcaption>`
    + "<pre><code>" + ech(lignesCode.join("\n")) + "</code></pre></figure>";

  for (const brute of lignes) {
    const l = brute.replace(/\s+$/, "");
    if (bloc !== null) {
      if (/^```/.test(l.trim())) {
        sortie.push(blocRendu(bloc, langue));
        bloc = null; langue = "";
      } else bloc.push(brute);
      continue;
    }
    const ouvre = /^\s*```\s*([A-Za-z0-9_+#.-]*)/.exec(l);
    if (ouvre) { vider(); bloc = []; langue = ouvre[1] || ""; continue; }
    if (!l.trim()) { vider(); continue; }
    const titre = /^(#{1,6})\s+(.*)$/.exec(l);
    if (titre) {
      vider();
      // Toujours h4 : ces lignes vivent DANS un flux, pas dans un document. Un h1 du modele
      // y ferait une banniere plus grosse que l'en-tete de la page.
      sortie.push("<h4>" + mdEnLigne(titre[2]) + "</h4>");
      continue;
    }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(l)) { vider(); sortie.push("<hr>"); continue; }
    const puce = /^\s*[-*+]\s+(.*)$/.exec(l);
    const num = /^\s*\d+[.)]\s+(.*)$/.exec(l);
    if (puce || num) {
      viderPara();
      const type = puce ? "ul" : "ol";
      if (liste && liste.type !== type) viderListe();
      if (!liste) liste = { type, items: [] };
      liste.items.push((puce || num)[1]);
      continue;
    }
    const cite = /^\s*>\s?(.*)$/.exec(l);
    if (cite) { vider(); sortie.push("<blockquote>" + mdEnLigne(cite[1]) + "</blockquote>"); continue; }
    viderListe();
    para.push(l);
  }
  // Un bloc encore ouvert : la reponse arrive morceau par morceau, et on re-rend a chaque
  // fois. Le fermer visuellement est ce qu'il faut — sinon le code s'affiche comme du
  // texte courant pendant qu'il arrive, puis saute dans son cadre a la derniere ligne.
  if (bloc !== null) sortie.push(blocRendu(bloc, langue));
  vider();
  return sortie.join("");
}

// Copier un bloc de code.
//
// navigator.clipboard n'existe QUE en contexte sécurisé. La page est servie en http sur
// l'IP de la machine : depuis le téléphone — c'est-à-dire l'usage principal — il est
// absent. Le repli par textarea est donc le seul chemin qui marche là où on en a besoin,
// et pas une politesse pour vieux navigateurs.
function copierTexte(t) {
  if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(t);
  return new Promise((bon, non) => {
    const z = document.createElement("textarea");
    z.value = t;
    z.setAttribute("readonly", "");
    z.style.cssText = "position:fixed;top:0;left:0;width:1px;height:1px;opacity:0";
    document.body.appendChild(z);
    let fait = false;
    try {
      z.select();
      // iOS ignore select() sur un champ ; il lui faut la plage, explicitement.
      if (z.setSelectionRange) z.setSelectionRange(0, t.length);
      fait = document.execCommand("copy");
    } catch (err) { fait = false; }
    z.remove();
    fait ? bon() : non(new Error("copie refusée"));
  });
}

// L'écouteur est délégué au flux : chaque morceau reçu re-rend le corps du message, donc un
// écouteur posé sur le bouton partirait avec lui au morceau suivant — et le bouton ne
// répondrait qu'une fois sur deux, au hasard de l'arrivée du texte.
if (flux && flux.addEventListener) flux.addEventListener("click", (ev) => {
  const cible = ev.target;
  const b = cible && cible.closest ? cible.closest(".copier") : null;
  if (!b) return;
  const cadre = b.closest("figure");
  const code = cadre ? cadre.querySelector("code") : null;
  if (!code) return;
  const remettre = () => setTimeout(() => {
    b.textContent = "copier";
    b.classList.remove("fait", "rate");
  }, 1600);
  copierTexte(code.textContent).then(() => {
    b.textContent = "copié";
    b.classList.add("fait");
    remettre();
  }).catch(() => {
    // Un bouton qui ne réagit pas se represse trois fois. Dire que ça n'a pas marché vaut
    // mieux que se taire : on sélectionne à la main, en le sachant.
    b.textContent = "impossible";
    b.classList.add("rate");
    remettre();
  });
});

// Le titre de la fenêtre porte le projet. Avec trois conversations ouvertes, trois onglets
// nommés « claude-talk » sont indiscernables — et c'est le titre qu'on lit dans la barre des
// tâches, pas le contenu de la page.
function nommerFenetre(valeurs) {
  const chemin = (valeurs || {})["projet"] || "";
  const nom = chemin.replace(/\/+$/, "").split("/").filter(Boolean).pop();
  if (nom) document.title = `claude-talk — ${nom}`;
}

// La configuration n'est PLUS affichee. C'etait une carte de vingt lignes en tete de chaque
// conversation, lue une fois le premier jour et jamais ensuite — et elle repoussait hors de
// l'ecran, sur un telephone, les premieres lignes de ce qu'on venait lire.
//
// Deux choses qu'elle portait restent, parce qu'elles servent vraiment : le titre de la
// fenetre, qui distingue trois onglets ouverts, et le bandeau rouge — en bypassPermissions
// c'est le seul endroit qui dit que plus rien ne sera demande, et ça, ça ne se decouvre pas
// en cours de route. Le reste est dans le panneau des reglages, a la demande.
function carteConfig(e) {
  nommerFenetre(e.valeurs);
  if (e.valeurs?._alerte) {
    const en = document.getElementById("alerte-entete");
    en.textContent = "⚠ " + e.valeurs._alerte;
    en.style.display = "";
  }
}

// Trouve la dernière ligne « tour » et lui accroche l'écart de fenêtre. Si elle a déjà
// disparu de la mémoire de la page, la mesure est simplement perdue — sans bruit, parce
// qu'elle n'est qu'un complément d'information.
let ligneTour = null;   // la dernière ligne « tour », gardée pour la compléter

function completerTour(e) {
  if (!ligneTour || ligneTour.dejaComplete) return;
  ligneTour.dejaComplete = true;
  const cible = ligneTour.querySelector(".corps");
  if (!cible) return;
  const nul = (e.ecarts || []).every(x => !x.delta);
  const marque = document.createElement("span");
  marque.className = "fenetre" + (nul ? " nul" : "");
  marque.textContent = " · " + (e.texte || "");
  marque.title = nul
    ? "la fenêtre n'a pas bougé d'un point entier pendant ce tour"
    : "de combien la fenêtre a bougé pendant ce tour — elle est partagée "
      + "avec les autres sessions Claude Code";
  cible.appendChild(marque);
}

// L'URL qui sert une photo déjà jointe. Le chemin part tel quel : c'est le serveur qui
// vérifie qu'il tombe dans le dossier des photos, parce que lui seul peut le vérifier.
function urlJointe(chemin) {
  return location.pathname.replace(/[/]$/, "") + "/jointe?c=" + encodeURIComponent(chemin || "");
}
function nomDeChemin(chemin) {
  return String(chemin || "").split("/").pop() || "photo";
}

function corps(e) {
  switch (e.genre) {
    case "effort": {
      // Une bascule automatique se lit d'un coup : d'ou l'on vient, ou l'on va, et pourquoi.
      // La raison compte autant que le niveau — « élevé » seul laisse croire a un caprice,
      // « élevé, il faut chercher avant de savoir » se comprend et se conteste.
      if (e.auto && e.de && e.vers) {
        return `<span class="bascule">${ech(e.de)} <i>→</i> ${ech(e.vers)}</span>`
             + (e.pourquoi ? ` <span class="motif">${ech(e.pourquoi)}</span>` : "");
      }
      return ech(e.libelle || e.niveau || e.cle || "");
    }
    case "permission":
      return `${ech(e.texte)}${e.decision ? ` — <b>${ech(e.decision)}</b>` : ""}`;
    case "question": {
      // Les options sont AFFICHÉES même si la réponse est libre. À l'oral on répond ce
      // qu'on veut, mais savoir entre quoi et quoi Claude hésite change la réponse qu'on
      // donne — et c'est l'information qu'une réponse parlée ferait perdre.
      const opts = (e.questions || []).flatMap(q => q.options || [])
        .map(o => (typeof o === "string" ? o : ((o && o.titre) || ""))).filter(Boolean);
      const choix = opts.length
        ? ` <span class="opts">${opts.map(o => `<span class="opt">${ech(o)}</span>`).join("")}</span>`
        : "";
      const rep = e.reponse ? ` — <b>${ech(e.reponse)}</b>` : "";
      return `${ech(e.texte)}${choix}${rep}`;
    }
    case "tour": {
      const bouts = [];
      if (e.actions != null) bouts.push(`${e.actions} action${e.actions > 1 ? "s" : ""}`);
      if (e.duree != null) bouts.push(`${e.duree}s`);
      if (e.jetons != null) bouts.push(`${fmtJetons(e.jetons)} jetons`);
      if (e.texte) bouts.push(e.texte);
      const ligne = bouts.join(" · ") || "terminé";
      // Un tour coupé se lisait EXACTEMENT comme un tour fini : mêmes actions, même durée,
      // même couleur. La raison est donc affichée en clair, et le détail technique rendu par
      // le CLI reste en infobulle — utile pour un rapport, illisible dans le flux.
      if (!e.pourquoi) return ligne;
      const detail = [e.fin, ...(e.erreurs || [])].filter(Boolean).join(" · ");
      return ligne + `<span class="apres coupe" title="${ech(detail)}">⚠ ${ech(e.pourquoi)}</span>`;
    }
    case "log":
      return `<span style="opacity:.7">${ech(e.source)}</span> ${ech(e.texte)}`;
    case "dictee":
      // Plus rien ne part tout seul, donc la seule chose qui reste a dire est OU est alle
      // le texte — et, quand il s'ajoute a un brouillon, qu'il ne l'a pas ecrase. Les
      // raisons d'autrefois (mode, retenue d'office, rattrapage) expliquaient pourquoi
      // l'envoi automatique n'avait PAS eu lieu : la question ne se pose plus.
      return ech(e.texte) + `<span class="apres">` + ({
        attente: "ajouté à ce qui attendait déjà dans la barre",
      }[e.raison] || "déposé dans la barre — à relire, puis envoyer") + `</span>`;
    case "session":
      // Sans ce cas la ligne s'affichait VIDE : l'événement porte `id`, pas `texte`. Or
      // c'est précisément l'identifiant qu'on vient chercher pour reprendre.
      return `<code>${ech(e.id || "?")}</code>`
        + `<span class="apres">reprendre : vvreprendre ${ech(e.id || "")}</span>`;
    case "toi": {
      // Même badge, même couleur : c'est le même tour de conversation. Le petit glyphe dit
      // seulement par quel canal il est arrivé, ce qui compte pour relire un transcript.
      //
      // Et ce qui est PARTI avec la phrase se voit. Signalé le 23 novembre 2026 : « j'ai
      // envoyé deux pièces jointes, mais on ne voit pas qu'on en a envoyé — je suppose
      // qu'elles sont parties, en réalité je n'en sais rien. » Les vignettes du composeur
      // disparaîssent à l'envoi, donc après coup la page était muette sur le sujet.
      const vues = Array.isArray(e.jointes) ? e.jointes : [];
      const combien = vues.length > 1 ? vues.length + " photos jointes" : "1 photo jointe";
      const vignettes = vues.length
        ? `<span class="jointes-vues" title="${ech(combien)}">`
          + vues.map(c => `<a class="vue" target="_blank" rel="noopener" `
              + `href="${ech(urlJointe(c))}" title="${ech(nomDeChemin(c))}">`
              + `<img src="${ech(urlJointe(c))}" alt="${ech(nomDeChemin(c))}" loading="lazy"></a>`).join("")
          + `<span class="combien">&#128206; ${ech(combien)}</span></span>`
        : "";
      // Sorti de la file : personne n'a rien touché à cet instant, et la ligne arrive entre une
      // réponse et un travail qui démarre seul. Le dire là, c'est ce qui rend le fil lisible.
      const suite = e.a_la_suite
        ? `<span class="parti-suite">⏭ envoyé à la suite</span>` : "";
      return (e.tape ? `<span class="tape" title="écrit au clavier">⌨</span>` : "")
        + ech(e.texte) + vignettes + suite;
    }
    case "micro":
      return e.actif ? "micro rouvert" : "micro coupé — il ne t'entend plus";
    case "arret":
      return ech(e.texte);
    case "modele":
      return `${ech(e.libelle)}${e.temporaire ? " (juste pour ce tour)" : ""}`;
    case "texte":
      // La reponse ECRITE, rendue comme une reponse de modele : gras, listes, titres, code.
      // C'est elle qu'on lit — la ligne « claude » juste en dessous est la version parlee,
      // et les deux n'ont pas le meme metier. Tant que l'ecrit etait contraint a la prose
      // continue pour que la synthese vocale sonne juste, lire une reponse a l'ecran revenait
      // a lire un bloc sans relief, sur un telephone, dans un flux.
      return md(e.texte);
    default:
      return ech(e.texte);
  }
}

// ---------------------------------------------------------------------------------------
// Suivi du cycle de vie : ce qui tourne, ce qui a abouti, ce qui a échoué.
//
// Chaque action longue reçoit un indicateur qui tourne, remplacé par un verdict quand elle
// se termine. Le principe qui gouverne tout ce bloc : un indicateur bloqué mentirait, et
// mentirait dans le sens le plus coûteux — « ça travaille » alors que rien ne tourne. Donc
// tout ce qui s'allume ici a un chemin garanti pour s'éteindre : soit l'événement de
// résolution, soit la fin de tour, soit un garde-fou temporel.
// ---------------------------------------------------------------------------------------
const encours = new Map();          // clé de suivi -> élément .pip qui tourne
// Déclaré ICI, loin de tout le reste de la dictée : le bandeau de cogitation le lit, et une
// `let` posée plus bas dans le fichier serait en zone morte si le bandeau se peint pendant le
// chargement de la page.
let vocalEnvoi = false;

// L'état d'un indicateur à sa création. Les événements terminaux naissent déjà résolus :
// une transcription finale ou un tour fini n'a rien à attendre.
function etatInitial(e) {
  if (e.passe) return "";
  switch (e.genre) {
    case "outil": case "partiel": case "pensee": case "voix": return "encours";
    case "toi": case "tour": return "ok";
    case "resultat": return e.echec ? "echec" : "ok";
    case "erreur": return "echec";
    case "permission": return e.decision === "refusé" ? "echec" : "ok";
    case "question": return e.reponse ? "ok" : "encours";
    default: return "";
  }
}

// Ce qui identifie une action en attente de verdict. L'identifiant de l'outil vient du SDK,
// donc le rattachement action/résultat est exact et non deviné.
function cleDeSuivi(e) {
  // Rien du passé ne « tourne » : un outil rejoué a fini il y a des heures.
  if (e.passe) return null;
  if (e.genre === "outil") return "outil:" + (e.id || "?");
  if (e.genre === "partiel") return "stt";
  if (e.genre === "pensee" || e.genre === "voix") return e.genre;
  // Une question EN ATTENTE est le seul moment ou la machine attend l'utilisateur plutot que
  // l'inverse : elle merite son indicateur. Celle qui porte deja sa reponse n'attend plus
  // rien — la suivre la ferait tourner pour toujours, ce qui est exactement le defaut qu'on
  // a passe la journee a retirer d'ailleurs.
  if (e.genre === "question") return e.reponse ? null : "question:" + (e.id || "?");
  return null;
}

// Une même clé peut renaître : la réflexion reprend après un outil, et crée une ligne. La
// précédente ne doit pas rester à tourner pour toujours — elle est close, pas abandonnée.
function marquer(cle, el) {
  if (encours.has(cle)) resoudre(cle, "ok");
  encours.set(cle, el);
  majActivite();
}

function resoudre(cle, etat, pourquoi) {
  const el = encours.get(cle);
  if (!el) return;
  encours.delete(cle);
  el.className = "pip " + etat;
  if (pourquoi) el.title = pourquoi;
  if (cle.startsWith("outil:")) finirAction(cle.slice(6), etat);
  majActivite();
}

// Fin de tour : tout ce qui traîne encore est clos. Un outil sans résultat n'a pas réussi,
// il a été interrompu — le dire d'un tiret plutôt que d'une croix, parce que ce n'est pas
// une erreur de l'outil.
function toutClore(raison) {
  for (const cle of [...encours.keys()]) {
    resoudre(cle, cle.startsWith("outil:") ? "coupe" : "ok", raison);
  }
}

// L'en-tête liste les activités en cours. Les garde-fous : le STT peut émettre une
// transcription partielle jamais suivie d'une finale (faux positif du VAD, barge-in), et la
// réflexion peut être coupée net par une déconnexion. Sans échéance, la pastille resterait
// allumée sur un système inerte.
// 12 s pour la transcription : le moteur local met 4 a 7 s, et un garde-fou de 4 s eteignait
// le signal EN PLEINE attente — la page redevenait muette juste avant que le texte arrive.
//
// « parole » n'en avait AUCUN, et c'etait le trou le plus visible : l'indicateur s'allume au
// premier morceau du debrief et ne s'eteint qu'a l'etat suivant publie par l'agent. Si cet
// etat ne vient jamais — liaison coupee pendant la lecture, agent tue, session reprise — la
// pastille « parole » tourne pour toujours, et comme le bandeau de cogitation ne regarde que
// `encours.size`, les mots defilent eux aussi sur une page ou plus rien ne se passe. Le tour
// est deja fini quand la parole commence, donc meme la cloture de fin de tour ne l'attrape
// pas. 60 s, rearme a chaque signe de parole : au-dela, c'est que personne ne parle plus.
const GARDE = { stt: 12000, pensee: 30000, voix: 60000 };
const echeances = {};
function battre(nom) {
  clearTimeout(echeances[nom]);
  echeances[nom] = setTimeout(() => {
    resoudre(nom, "coupe", "sans suite");
    // Eteindre la pastille « parole » sans deposer la lecture laissait la page se
    // contredire : plus rien en cours en haut, et en bas un message qui attend toujours.
    if (nom === "voix") deposerLecture();
  }, GARDE[nom]);
}

const zoneActivite = document.getElementById("activite");
const zoneFond = document.getElementById("fond-detail");
const LIB_ACT = { stt: "transcription", pensee: "réflexion", voix: "parole" };
// Sur un moteur sans texte en direct, l'attente de transcription est la seule chose qui se
// passe pendant plusieurs secondes. Sans ce libellé, la page semble figée puis du texte
// apparaît sans explication — c'est exactement ce qui rendait le comportement incompréhensible.
let sttDirect = true;
// Volontairement HORS de `encours` : cette liste-la ne doit pas etre videe par la fin du
// tour. Elle ne se referme que sur la notification de fin, qui arrive plus tard.
let tachesFond = [];
// Les delegues en cours. Separe de `tachesFond` : un agent au PREMIER plan n'est pas une
// tache de fond — le tour l'attend — mais c'est pendant ces minutes-la qu'on se demande le
// plus ce qui se passe, et c'etait precisement le moment ou la page ne disait rien.
let agentsEnCours = [];
// Quels agents sont dépliés dans le panneau, par identifiant. Un ensemble plutôt qu'un
// booléen : avec six agents, tout déplier remplit l'écran et on ne lit plus rien.
const agentsDeplies = new Set();
function majActivite() {
  const outils = [...encours.keys()].filter(c => c.startsWith("outil:")).length;
  const bouts = [];
  for (const nom of ["stt", "pensee", "voix"]) {
    if (!encours.has(nom)) continue;
    const lib = (nom === "stt" && !sttDirect) ? "transcription (fin de phrase)" : LIB_ACT[nom];
    bouts.push(`<span class="act ${nom}">${lib}</span>`);
  }
  if (outils) {
    bouts.push(`<span class="act outil">${outils} action${outils > 1 ? "s" : ""}</span>`);
  }
  if (tachesFond.length) {
    const n = tachesFond.length;
    // Le detail au survol : savoir QUE ca tourne suffit a ne pas repondre trop tot, savoir
    // QUOI tourne evite d'avoir a le demander. Un workflow en plus compte ses agents :
    // « 2/6 » dit d'un coup d'oeil ou en est l'orchestration.
    const detail = tachesFond
      .map(t => (t.nom || "tâche") + (t.cible ? " · " + t.cible : "")).join("\n");
    const agents = tachesFond.flatMap(t => t.agents || []);
    const actifs = agents.filter(a => a.etat === "en cours").length;
    const lib = n + " en arrière-plan" + (agents.length
      ? " · " + actifs + "/" + agents.length + (agents.length > 1 ? " agents" : " agent") : "");
    bouts.unshift('<span class="act fond" role="button" title="' + detail.replace(/"/g, "&quot;")
      + '">' + lib + '</span>');
  }
  if (agentsEnCours.length) {
    const n = agentsEnCours.length;
    // En tete, avant les taches de fond : c'est la question la plus pressante quand
    // plusieurs choses tournent — qui travaille, et sur quoi.
    bouts.unshift('<span class="act fond delegues" role="button" title="'
      + agentsEnCours.map(a => (a.nom || "agent") + (a.fait ? " · " + a.fait : ""))
          .join("\n").replace(/"/g, "&quot;")
      + '">' + n + (n > 1 ? " agents" : " agent") + '</span>');
  }
  zoneActivite.innerHTML = bouts.join("");
  majFondDetail();
  majCogitation();
}

// Le panneau sous l'en-tete : ouvert au toucher de la pastille, ferme de lui-meme quand
// plus rien ne tourne. Il nomme chaque tache, et pour un workflow chacun de ses agents avec
// sa phase et son etat — c'est ce qu'on venait voir, sans descendre dans le flux.
let fondOuvert = false;
function basculerFond() { fondOuvert = !fondOuvert; majFondDetail(); }
function depuisTexte(epoque) {
  if (!epoque) return "";
  const s = Math.max(0, Math.round(Date.now() / 1000 - epoque));
  if (s < 60) return "depuis " + s + " s";
  if (s < 3600) return "depuis " + Math.round(s / 60) + " min";
  return "depuis " + (s / 3600).toFixed(1).replace(/\.0$/, "") + " h";
}
// Trois choses tres differentes finissent dans la meme liste et s'affichaient pareil : une
// COMMANDE lancee en arriere-plan, un SOUS-AGENT delegue, un WORKFLOW. Le dire repond a la
// question qu'on se pose en ouvrant le panneau — « pourquoi des agents tournent-ils ici ? » :
// une suite de tests lancee en fond n'en est pas un.
function sorteDeTache(nom) {
  if (nom === "Bash") return "commande en arrière-plan";
  if (nom === "Agent" || nom === "Task") return "sous-agent délégué";
  if (nom === "Workflow") return "workflow";
  return "";
}
// « depuis 4,9 h » ne prouve RIEN : c'est l'age de la FICHE, pas un signe de vie. Une tache
// tuee par le mur du quota n'envoie aucune notification de fin, donc sa fiche reste ouverte
// et ressemble trait pour trait a un workflow qui ecrit sans arret. Ce qu'on affiche ici est
// la date du dernier octet que la tache a ecrit ELLE-MEME, la seule chose que personne ne
// peut inventer. `null` veut dire « on ne sait pas », jamais « c'est mort » : on ne crie pas
// sur une ignorance.
function signeDeVie(vu) {
  if (vu === null || vu === undefined) return "";
  if (vu < 90) return "elle écrit encore";
  if (vu < 3600) return (vu < 600 ? "dernier signe il y a " : "silencieuse depuis ")
    + Math.round(vu / 60) + " min";
  return "silencieuse depuis " + (vu / 3600).toFixed(1).replace(/\.0$/, "") + " h";
}
function majFondDetail() {
  if (!zoneFond) return;
  if (!fondOuvert || (!tachesFond.length && !agentsEnCours.length)) {
    zoneFond.hidden = true; zoneFond.innerHTML = ""; battreChrono(); return;
  }
  // Un agent par ligne : son nom, ce qu'il fait a cette seconde, son age et le nombre
  // d'actions. C'est tout ce qu'on demande a la vue d'ensemble ; le chemin se deplie.
  const blocsAgents = agentsEnCours.map(a => {
    const ouvert = agentsDeplies.has(a.id);
    const chemin = ouvert && (a.actions || []).length
      ? '<ul class="chemin">' + a.actions.slice(-12).reverse()
          .map(x => '<li>' + ech(x) + '</li>').join("") + '</ul>'
      : "";
    const compte = a.combien ? a.combien + (a.combien > 1 ? " actions" : " action") : "";
    return '<button type="button" class="agent" data-agent="' + ech(a.id) + '">'
      + '<span class="plie">' + (ouvert ? "▾" : "▸") + '</span>'
      + '<b>' + ech(a.nom || "agent") + '</b>'
      + (a.sorte ? ' <small>' + ech(a.sorte) + '</small>' : '')
      + (a.fond ? ' <small>en fond</small>' : '')
      + ' <small>' + ech(depuisTexte(a.depuis)) + (compte ? ' · ' + compte : '') + '</small>'
      + '<span class="fait">' + ech(a.fait || "démarre…") + '</span>'
      + chemin + '</button>';
  }).join("");
  zoneFond.innerHTML = blocsAgents + tachesFond.map(t => {
    const tous = t.agents || [];
    const finis = tous.filter(a => a.etat === "fini").length;
    const rates = tous.filter(a => a.etat === "échoué").length;
    const vivants = tous.filter(a => a.etat === "en cours");
    // Les phases OUVERTES, pas « la » phase : un workflow en pipeline verifie les resultats
    // du premier angle pendant que le deuxieme cherche encore. N'en nommer qu'une ferait
    // croire que le reste attend.
    const phases = [...new Set(vivants.map(a => a.phase).filter(Boolean))];
    const barre = tous.length
      ? '<div class="avance"><i style="width:'
        + Math.round(100 * finis / tous.length) + '%"></i></div>'
        + '<div class="compte">' + finis + ' fini' + (finis > 1 ? 's' : '')
        + ' · ' + vivants.length + ' en cours'
        + (rates ? ' · ' + rates + ' échoué' + (rates > 1 ? 's' : '') : '')
        + ' · ' + tous.length + ' agents'
        + (phases.length ? ' · <span class="phase">'
            + phases.map(ech).join(" + ") + '</span>' : '')
        + '</div>'
      : "";
    const agents = tous.map(a => {
      const classe = a.etat === "fini" ? "fini" : a.etat === "échoué" ? "echoue" : "encours";
      const compte = a.combien ? ' · ' + a.combien + (a.combien > 1 ? ' actions' : ' action') : "";
      return '<li class="' + classe + '"><b>' + ech(a.nom) + '</b>'
        + (a.phase ? ' <small>' + ech(a.phase) + '</small>' : '')
        + ' <small>' + ech(a.etat === "en cours" ? depuisTexte(a.depuis) : a.etat)
        + compte + '</small>'
        + (a.fait ? '<span class="fait">' + ech(a.fait) + '</span>' : '')
        + '</li>';
    }).join("");
    const sorte = sorteDeTache(t.nom);
    const signe = signeDeVie(t.vu);
    return '<div class="tache"><b>' + ech(t.nom || "tâche") + '</b>'
      + (sorte ? ' <small>' + ech(sorte) + '</small>' : '')
      + ' <small>' + depuisTexte(t.depuis) + '</small>'
      + (signe ? ' <small class="signe' + (t.vu >= 600 ? ' muette' : '') + '">'
          + ech(signe) + '</small>' : '')
      + (t.cible ? '<span class="cible">' + ech(t.cible) + '</span>' : '')
      + barre + (agents ? '<ul>' + agents + '</ul>' : '') + '</div>';
  }).join("");
  zoneFond.hidden = false;
  battreChrono();
  // Le panneau est sous le dernier message : il pousse le bas du document. Sans ca, un
  // workflow qui demarre pendant qu'on suit la conversation s'ouvre SOUS l'ecran, et on
  // ne voit rien de ce qu'on vient d'ajouter. Rien ne bouge si l'on a deja remonte le fil :
  // « suivre » est faux des le premier geste de defilement.
  if (typeof suivre !== "undefined" && suivre
      && typeof window !== "undefined" && window.scrollTo) {
    allerEnBas();
  }
}

// « depuis 3 min » n'avance que si quelque chose le fait avancer. Calcule au rendu, l'age
// restait fige sur sa valeur du dernier evenement serveur : un agent qui reflechit dix
// minutes sans appeler d'outil affichait « depuis 12 s » pendant dix minutes, et la page
// donnait l'impression de s'etre arretee. Une seconde de battement, uniquement quand le
// panneau est ouvert — rien ne tourne en vain derriere un panneau ferme.
let chrono = null;
function battreChrono() {
  const utile = !!zoneFond && !zoneFond.hidden;
  if (utile && !chrono) chrono = setInterval(majFondDetail, 1000);
  else if (!utile && chrono) { clearInterval(chrono); chrono = null; }
}
if (zoneActivite && zoneActivite.addEventListener) {
  zoneActivite.addEventListener("click", e => {
    const cible = e && e.target && e.target.closest ? e.target.closest(".fond") : null;
    if (cible) basculerFond();
  });
}
function basculerAgent(id) {
  if (agentsDeplies.has(id)) agentsDeplies.delete(id); else agentsDeplies.add(id);
  majFondDetail();
}
if (zoneFond && zoneFond.addEventListener) {
  zoneFond.addEventListener("click", e => {
    const cible = e && e.target && e.target.closest ? e.target.closest(".agent") : null;
    if (cible) basculerAgent(cible.dataset.agent);
  });
}

// Les deltas s'agrègent dans une seule ligne : un jeton par ligne serait illisible et
// ferait ramer la page sur un run long. Nuance importante : une transcription partielle
// est renvoyée entière et grandissante par le STT, donc elle se REMPLACE au lieu de
// s'ajouter — sinon on lit « bon bonj bonjou bonjour ».
const AGREGE = new Set(["pensee", "texte", "voix"]);
let dernier = null;
// Ce qu'un tour laisse derriere lui, et qui ne doit JAMAIS franchir sa frontiere :
//
// - `ligneEcrit` : la ligne ecrite encore ouverte. Claude pense, ecrit, repense, reprend —
//   et chaque aller-retour ouvrait une ligne de plus. Une reponse arrivait donc a l'ecran
//   coupee en trois blocs separes, qu'il fallait recoller de l'oeil.
// - `ligneEcoute` : la seule ligne du tour qui porte « écouter ». Il y en avait jusqu'a
//   trois — l'interjection de depart, chaque bloc ecrit, puis le debrief parle — donc
//   reecouter une reponse voulait dire les retrouver un par un dans un flux qui defile.
// - `ligneReponse` : la derniere chose ECRITE du tour qui soit encore une reponse (pas une
//   etape depassee par un outil). Elle survit a la fin du tour, parce que le debrief parle
//   arrive APRES — c'est le porte-parole qui le dit une fois le travail fini.
// - `voixRepliee` : l'identifiant du debrief deja replie dans cette reponse. Un second
//   debrief, avec un autre identifiant, est une AUTRE reponse et reprend sa propre bulle.
let ligneEcrit = null, ligneEcoute = null, ligneReponse = null, voixRepliee = null;
// - `enSuspens` : ce que Claude ecrivait quand un message est arrive EN PLEIN tour. On ne
//   sait pas encore ce que c'est : un outil derriere en fait une etape, la fin du tour en
//   fait une reponse. L'oublier laissait une bulle qui avait tout d'une reponse, sauf le
//   bouton.
// - `tourOuvert` : le dernier « travail » vu DANS LE FLUX, en direct ou rejoue. Un tour
//   reparti tout seul n'a pas de « toi », et le rejeu ne le voyait donc pas commencer.
let enSuspens = null, numTour = 0, tourOuvert = false;
function nouveauTour(parTravail) {
  if (ligneEcrit && !ligneEcrit.conclue) enSuspens = ligneEcrit;
  // « c'est parti. » se dit entre le message et le debut du travail : c'est le meme tour,
  // et l'interjection doit encore pouvoir rendre son bouton a la reponse qui arrive.
  const inter = parTravail && ligneEcoute && ligneEcoute.estInterjection ? ligneEcoute : null;
  numTour++;
  ligneEcrit = null; ligneEcoute = inter; ligneReponse = null; voixRepliee = null;
  cloreBloc();
  titreTache = "";
  if (parTravail) actionsTour = 0;
}

// --- ce qui a deja ete ecoute --------------------------------------------------------------
//
// « Si j'ai envoye plusieurs messages et que je ne sais plus ou j'en suis » : une reponse
// jamais entendue se voit, une reponse entendue s'efface. La cle est `rid`, l'identifiant
// que l'API donne au message : c'est le seul qui soit le meme en direct et a la reprise.
const lignesRid = new Map();    // rid -> la ligne qui porte cette reponse
const ecoutees = new Set();     // les rid deja entendus, ici ou sur un autre appareil
let ligneLue = null;            // la ligne que CET appareil est en train de lire
// Ce que le PC n'a pas encore confirme. Une ecoute se finit souvent telephone verrouille,
// donc liaison coupee : la dire une fois et l'oublier la perdrait la ou elle compte le plus.
const CLE_ECOUTEES = "ecoutees-a-dire";
const ecouteesADire = new Set();
try {
  for (const rid of JSON.parse(localStorage.getItem(CLE_ECOUTEES) || "[]")) {
    if (typeof rid === "string") { ecouteesADire.add(rid); ecoutees.add(rid); }
  }
} catch (_) {}

function garderEcoutees() {
  try {
    if (ecouteesADire.size) {
      localStorage.setItem(CLE_ECOUTEES, JSON.stringify([...ecouteesADire].slice(-200)));
    } else localStorage.removeItem(CLE_ECOUTEES);
  } catch (_) {}
}

// Directement sur la socket, pas par `envoyerCmd` : hors ligne, celui-ci ne garde que le
// dernier ordre de chaque sorte et l'annonce dans la barre. Deux ecoutes en feraient une,
// et personne n'a rien demande qui merite une annonce.
function direEcoutees() {
  if (!ecouteesADire.size || !socket || socket.readyState !== 1) return;
  try {
    socket.send(JSON.stringify({ cmd: "ecoutee", ids: [...ecouteesADire].slice(0, 200) }));
  } catch (_) {}
}

// Ce que le PC confirme, ou ce qu'un autre appareil vient d'entendre.
function appliquerEcoutees(ids) {
  let retire = false;
  for (const rid of ids || []) {
    ecoutees.add(rid);
    retire = ecouteesADire.delete(rid) || retire;
    majEcoute(lignesRid.get(rid));
  }
  if (retire) garderEcoutees();
}

function marquerLue(ligne) {
  // Une reponse encore en train de s'ecrire n'a pas ete entendue : on en a entendu le debut.
  if (!ligne || !ligne.conclue || ligne.estEtape) return;
  const neufs = (ligne.rids || []).filter(rid => !ecoutees.has(rid));
  if (!neufs.length) return;
  for (const rid of neufs) { ecoutees.add(rid); ecouteesADire.add(rid); }
  majEcoute(ligne);
  garderEcoutees();
  direEcoutees();
}

// Trois allures, et une seule qui appelle. « jamais » : verte et pleine. « deja » : eteinte,
// et le bouton dit « réécouter » — la couleur seule ne se lit pas en plein soleil. Ni l'une
// ni l'autre : on ne sait pas (reponse d'avant ce suivi), donc on n'affirme rien.
function majEcoute(ligne) {
  if (!ligne || !ligne.classList) return;
  const rids = ligne.rids || [];
  const reponse = !!(rids.length && ligne.conclue && !ligne.estEtape);
  const deja = reponse && rids.every(rid => ecoutees.has(rid));
  ligne.classList.toggle("deja", deja);
  ligne.classList.toggle("jamais", reponse && !deja && !ligne.ancienne);
  const b = ligne.zoneEcoute && ligne.zoneEcoute.children[0];
  if (b) b.textContent = deja ? "réécouter" : "écouter";
}

// Cette ligne EST une reponse, plus rien ne la fera etape.
function conclure(ligne) {
  if (!ligne || ligne.estEtape || ligne.conclue) return;
  ligne.conclue = true;
  majEcoute(ligne);
}

function porterRid(ligne, rid) {
  if (!ligne || !rid) return;
  if (!ligne.rids) ligne.rids = [];
  if (!ligne.rids.includes(rid)) ligne.rids.push(rid);
  // Une étape cède sa place à la bulle qui raconte vraiment la réponse. Sans ça, chaque
  // morceau du débrief retrouvait l'étape au lieu de sa bulle, et en ouvrait une de plus.
  const tenue = lignesRid.get(rid);
  if (!tenue || (tenue.estEtape && !ligne.estEtape)) lignesRid.set(rid, ligne);
}

// Une reponse, une bulle, une ecoute.
//
// Signale le 23 novembre 2026 : « j'ai une premiere petite reponse, puis la suite qui
// semble etre la suite logique, ecrite dans une autre reponse. » Les deux etaient reelles :
// la reponse ECRITE (markdown, pour l'oeil) et le debrief PARLE (prose continue, pour
// l'oreille) sont deux redactions du meme tour, et la page en faisait deux messages
// consecutifs disant la meme chose autrement. A l'ecran, ça se lit comme une reponse coupee
// en deux.
//
// Le debrief ne s'affiche donc plus a part : il se REPLIE dans la reponse ecrite, dont il
// devient la version audio. Une seule bulle, un seul bouton « écouter », et ce bouton lit
// le texte fait pour etre dit — pas le markdown, qui s'entend mal.
//
// Seuls les debriefs IDENTIFIES se replient. Une interjection (« c'est parti. ») n'a pas
// d'identifiant, elle precede le travail, et un tour qui ne produit QU'elle doit rester
// reecoutable sur sa propre ligne.
//
// Et le debrief dit A QUI il appartient (`reponse`). La page le devinait a l'ordre
// d'arrivee : « la derniere chose ecrite ». Or un message mis en file part des la fin du
// tour, AVANT le debrief — l'ordre donnait donc soit la reponse d'apres, soit rien du tout,
// et une bulle a part a qui le tour suivant reprenait son bouton. C'est « je ne peux ecouter
// que la derniere » : mesure sur 25 conversations reelles, onze reponses sur 181.
function replierVoix(e) {
  if (e.genre !== "voix" || !e.id) return null;
  if (e.reponse) {
    const l = lignesRid.get(e.reponse);
    if (!l || l.estEtape || l.dataset.g !== "texte") return null;
    if (l.idDebrief && l.idDebrief !== e.id) return null;
    return replierDans(l, e);
  }
  if (!ligneReponse) return null;
  if (voixRepliee !== null && voixRepliee !== e.id) { ligneReponse = null; return null; }
  voixRepliee = e.id;
  return replierDans(ligneReponse, e);
}
function replierDans(ligne, e) {
  ligne.replieVoix = true;
  ligne.idDebrief = e.id;
  // Le filtre « écrit » pourrait la masquer, et elle porte desormais la reponse PARLEE :
  // la cacher reviendrait a perdre le debrief sans que rien ne le dise.
  if (ligne.dataset) ligne.dataset.toujours = "1";
  if (ligne.style) ligne.style.display = "";
  conclure(ligne);
  return ligne;
}
// Vrai pendant le rejeu de l'historique : les lignes du passé ne s'animent pas, sinon une
// reconnexion déclencherait cinq cents animations simultanées.
let enRejeu = false;

// Re-rendre l'ecrit, au plus une fois par image. Un debrief arrive en centaines de morceaux ;
// rendre le markdown a chaque morceau ferait des centaines de reconstructions de la meme
// reponse, et ça se sent tout de suite sur un telephone.
const __mdEnAttente = new Set();
let __mdPrevu = false;
function planifierMd(ligne) {
  __mdEnAttente.add(ligne);
  if (__mdPrevu) return;
  __mdPrevu = true;
  const faire = () => {
    __mdPrevu = false;
    for (const l of __mdEnAttente) {
      const p = l.querySelector(".propos");
      if (p) p.innerHTML = md(l.brutMd || "");
    }
    __mdEnAttente.clear();
    if (typeof suivre !== "undefined" && suivre && typeof window !== "undefined") {
      allerEnBas();
    }
  };
  if (typeof requestAnimationFrame === "function") requestAnimationFrame(faire);
  else setTimeout(faire, 16);
}

// Le premier message de l'utilisateur posé après cette ligne : là où son tour s'arrête.
function debutDuTourSuivant(ligne) {
  const lignes = [...flux.children];
  for (let i = lignes.indexOf(ligne) + 1; i > 0 && i < lignes.length; i++) {
    if (lignes[i].dataset.g === "toi") return lignes[i];
  }
  return null;
}

// --- ce que Claude FAIT ----------------------------------------------------------------------
//
// « Il y a marqué outils, des trucs illisibles, et trois petits points : je vois même pas la
// tâche en entier » (27 décembre 2026). Mesuré sur 30 conversations : 232 actions sur 242
// s'appellent « Bash », et 78 % des lignes étaient coupées à la largeur d'un téléphone.
//
// Une tâche, c'est la phrase que Claude écrit avant de se remettre au travail (« étape »),
// puis tout ce qu'il fait jusqu'à la suivante. Ces actions vivent dans UN bloc, sous leur
// phrase : combien, de quelles sortes, sur quels fichiers. Pendant le travail on voit les
// dernières ; la tâche finie, il ne reste que le bilan, et il se déplie.
const SORTES = [
  ["modification", "modification", "modifications"], ["test", "vérification", "vérifications"],
  ["livraison", "livraison", "livraisons"], ["lecture", "lecture", "lectures"],
  ["recherche", "recherche", "recherches"], ["web", "recherche web", "recherches web"],
  ["délégation", "délégation", "délégations"], ["commande", "commande", "commandes"],
];
const LIGNES_VUES = 3;       // au-delà, le bloc se replie
const DETAIL_MAX = 4000;     // une sortie de mille lignes gèle un téléphone
// Ce qui met fin à une tâche. Pas la réflexion ni une autorisation : elles s'intercalent, et
// le travail reprend derrière — le compte repartirait de zéro au milieu de la même tâche.
const CLOT_BLOC = new Set(["toi", "texte", "voix", "question", "tour", "arret", "erreur",
                           "reprise", "reprise_auto"]);

// La première phrase de ce qui a été écrit, sans sa mise en forme : c'est le nom de la tâche.
function premierePhrase(md) {
  const ligne = String(md || "").split("\n")
    .map(l => l.replace(/^[#>*\-\s]+/, "").replace(/[*_`]+/g, "").trim()).find(Boolean) || "";
  const phrase = (/^.{12,}?[.!?](?=\s|$)/.exec(ligne) || [ligne])[0].replace(/[.:]$/, "").trim();
  return phrase.length > 160 ? phrase.slice(0, 157).replace(/\s+\S*$/, "") + "…" : phrase;
}

function dureeEnClair(s) {
  s = Math.round(s);
  if (s < 60) return s + " s";
  return s < 3600 ? `${Math.floor(s / 60)} min ${s % 60} s`
    : `${Math.floor(s / 3600)} h ${Math.floor(s % 3600 / 60)} min`;
}

function ouvrirBloc(e) {
  const el = document.createElement("div");
  // Un délégué travaille SOUS l'action qui l'a lancé : la tâche garde un seul compte.
  const parent = e.parent ? lesActions.get(e.parent) : null;
  el.dataset.g = "outil";
  el.style.display = parent || actifs.has("outil") ? "" : "none";
  const badge = document.createElement("div"), corpsBloc = document.createElement("div");
  badge.className = "badge"; badge.textContent = LIB.outil;
  corpsBloc.className = "corps";
  const tete = document.createElement("button"), lignes = document.createElement("div");
  tete.type = "button"; tete.className = "bloc-tete"; tete.hidden = true;
  lignes.className = "bloc-lignes";
  corpsBloc.append(tete, lignes);
  el.append(badge, corpsBloc);
  el.tour = numTour;
  const bloc = {
    el, tete, lignes, actions: [], clos: false, deplie: false, delegue: !!e.parent, parent,
    rejoue: enRejeu, suivi: agentsEnCours.some(x => x.id === e.parent), titre: e.parent ? "" : titreTache,
    classes: "ev g-outil bloc" + (e.passe ? " passe" : "") + (e.parent ? " delegue" : "")
             + (enRejeu || e.passe ? "" : " neuve"),
  };
  tete.onclick = () => glisserHauteur(bloc.el, () => { bloc.deplie = !bloc.deplie; majBloc(bloc); });
  if (parent) { parent.delegue = bloc; parent.el.appendChild(el); }
  else flux.appendChild(el);
  return bloc;
}

function cloreBloc() {
  const b = blocOuvert;
  if (!b) return;
  blocOuvert = null;
  b.clos = true;
  // Quelqu'un lit le détail d'une action : on ne lui referme pas la page sous les yeux.
  if (b.actions.some(a => a.ouvert)) b.deplie = true;
  if (enRejeu) majBloc(b); else glisserHauteur(b.el, () => majBloc(b));
}

// Un délégué qui a rendu son rapport se replie comme une tâche finie. En fond, son résultat
// n'est qu'un accusé de réception : c'est sa sortie de la liste des agents qui le dit.
function cloreDelegue(b, clos = true) {
  if (b.clos === clos) return;
  b.clos = clos;
  majBloc(b);
  if (b.parent) majBloc(b.parent.bloc);
}
function cloreDelegues() {
  for (const [id, b] of blocsDelegues) {
    if (agentsEnCours.some(a => a.id === id)) { b.suivi = true; cloreDelegue(b, false); }
    else if (b.suivi || b.rejoue) cloreDelegue(b);
  }
}

// Le bloc qui reçoit cette action. Une réflexion a pu se poser sous lui : il redescend, sinon
// ce qui se fait MAINTENANT se passerait hors de l'écran.
function blocPour(e) {
  if (e.parent) {
    if (!blocsDelegues.has(e.parent)) blocsDelegues.set(e.parent, ouvrirBloc(e));
    return blocsDelegues.get(e.parent);
  }
  if (blocOuvert) {
    const lignes = [...flux.children];
    const dessous = lignes.slice(lignes.indexOf(blocOuvert.el) + 1);
    if (dessous.some(l => l.style.display !== "none")) {
      blocOuvert.classes = blocOuvert.classes.replace(" neuve", "");
      flux.appendChild(blocOuvert.el);
    }
  }
  if (!blocOuvert) blocOuvert = ouvrirBloc(e);
  return blocOuvert;
}

function poserAction(e) {
  if (!e.parent) {
    // Ce qui était écrit juste avant n'était pas une réponse : c'est le titre de ce qui suit.
    const etape = ligneEcrit || enSuspens;
    cloreEcrit();
    if (etape) titreTache = etape.estEtape ? premierePhrase(etape.brutMd) : "";
  }
  const bloc = blocPour(e), id = e.id || "?";
  const a = {
    bloc, etat: etatInitial(e), ouvert: false, sortie: "", args: e.args || null, h: e.h || "",
    // Un agent lancé avant cette version n'envoie que le nom et la cible.
    dit: e.dit || [e.nom, e.cible].filter(Boolean).join(" ") || "Action",
    sorte: e.sorte || "commande", fichiers: e.fichiers || [], langues: e.langues || [],
    debut: !e.passe && typeof e.t === "number" ? e.t : null, fin: null,
  };
  a.el = document.createElement("div");
  a.el.className = "bloc-action" + (enRejeu || e.passe ? "" : " neuve");
  // Une seule entree : sans ça, chaque depliage de la tache la rejouerait.
  a.el.onanimationend = () => a.el.classList.remove("neuve");
  a.bouton = document.createElement("button");
  a.bouton.type = "button";
  a.bouton.setAttribute("aria-expanded", "false");
  a.pip = document.createElement("span");
  a.pip.className = "pip " + a.etat;
  const phrase = document.createElement("span");
  phrase.className = "bloc-phrase";
  phrase.textContent = a.dit;
  a.bouton.append(a.pip, phrase);
  if (e.fond) {
    // Sans ça, rien ne dit que le résultat affiché dessous n'est qu'un accusé de réception.
    const fond = document.createElement("span");
    fond.className = "puce-fond";
    fond.title = "lancé en arrière-plan : le résultat arrivera plus tard";
    fond.textContent = "en fond";
    a.bouton.append(fond);
  }
  a.detail = document.createElement("div");
  a.detail.className = "bloc-detail";
  a.detail.hidden = true;
  a.bouton.onclick = () => glisserHauteur(a.el, () => { a.ouvert = !a.ouvert; majDetail(a); });
  a.el.append(a.bouton, a.detail);
  bloc.lignes.appendChild(a.el);
  bloc.actions.push(a);
  const cle = cleDeSuivi(e);
  if (cle) marquer(cle, a.pip);
  lesActions.set(id, a);
  if (!e.passe && !e.parent) actionsTour++;
  // Un délégué travaille à côté : ce que Claude écrit au même moment ne se coupe pas en deux.
  if (!e.parent) dernier = bloc.el;
  majBloc(bloc);
}

// Le verdict d'une action. `resoudre` a déjà changé sa pastille.
function finirAction(id, etat) {
  const a = lesActions.get(id);
  if (!a) return;
  a.etat = etat;
  if (a.delegue) cloreDelegue(a.delegue);
  majBloc(a.bloc);
}

// La sortie rejoint son action au lieu d'ouvrir une ligne loin d'elle.
function poserResultat(e) {
  const a = lesActions.get(e.id), etat = e.echec ? "echec" : "ok";
  a.sortie = e.texte || "";
  if (a.debut != null && typeof e.t === "number") a.fin = e.t;
  const pourquoi = e.echec ? "l'action a renvoyé une erreur" : (e.texte ? "" : "sans sortie");
  if (encours.has("outil:" + e.id)) resoudre("outil:" + e.id, etat, pourquoi);
  else {
    a.pip.className = "pip " + etat;
    if (pourquoi) a.pip.title = pourquoi;
    finirAction(e.id, etat);
  }
  majDetail(a);
}

// Ce que l'action a lancé, tel quel : la commande, le passage remplacé, le motif.
function argumentsEnClair(a) {
  const g = a.args;
  if (!g) return "";
  if (g.command) return String(g.command);
  if (g.old_string != null || g.new_string != null) {
    return `${g.file_path || ""}\n\n— avant —\n${g.old_string || ""}\n\n— après —\n${g.new_string || ""}`;
  }
  if (g.content != null && g.file_path) return `${g.file_path}\n\n${g.content}`;
  return Object.entries(g).filter(([cle]) => cle !== "description")
    .map(([cle, v]) => `${cle} : ${typeof v === "string" ? v : JSON.stringify(v, null, 2)}`).join("\n");
}
function borner(texte) {
  const t = String(texte || "");
  return t.length > DETAIL_MAX
    ? t.slice(0, DETAIL_MAX) + `\n[… ${(t.length - DETAIL_MAX).toLocaleString("fr")} caractères de plus]`
    : t;
}
function majDetail(a) {
  const sortieSeule = !a.ouvert && a.sortie && actifs.has("resultat");
  a.detail.hidden = !a.ouvert && !sortieSeule;
  a.bouton.setAttribute("aria-expanded", a.ouvert ? "true" : "false");
  if (a.detail.hidden) { a.detail.innerHTML = ""; return; }
  const bouts = [];
  if (a.ouvert) {
    const duree = a.fin != null && a.fin - a.debut >= 1 ? dureeEnClair(a.fin - a.debut) : "";
    const note = [a.h, duree].filter(Boolean).join(" · ");
    if (note) bouts.push(`<div class="bloc-note">${ech(note)}</div>`);
    const lance = argumentsEnClair(a);
    if (lance) bouts.push(`<pre>${ech(borner(lance))}</pre>`);
    bouts.push(`<div class="bloc-note">${a.sortie ? "résultat"
      : a.etat === "encours" ? "en cours…" : "rien d'affiché en retour"}</div>`);
  }
  if (a.sortie) bouts.push(`<pre>${ech(borner(a.sortie))}</pre>`);
  a.detail.innerHTML = bouts.join("");
}

// « tableau.py, worker.py et 3 autres (Python, HTML) »
function fichiersDuBloc(b) {
  const de = (sortes) => b.actions.filter(a => sortes.includes(a.sorte));
  let source = de(["modification"]).filter(a => a.fichiers.length), mot = "modifié";
  if (!source.length) { source = de(["lecture", "recherche"]); mot = "consulté"; }
  const noms = [...new Set(source.flatMap(a => a.fichiers))];
  if (!noms.length) return "";
  const langues = [...new Set(source.flatMap(a => a.langues))].slice(0, 4);
  const reste = noms.length - 4;
  const s = noms.length > 1 ? "s" : "";
  return `Fichier${s} ${mot}${s} : ${noms.slice(0, 4).join(", ")}`
    + (reste > 0 ? ` et ${reste} autre${reste > 1 ? "s" : ""}` : "")
    + (langues.length ? ` (${langues.join(", ")})` : "");
}

function majBloc(b) {
  const n = b.actions.length, repliable = n > LIGNES_VUES;
  b.actions.forEach((a, i) => {
    const tourne = a.etat === "encours" || (a.delegue && !a.delegue.clos);
    a.el.hidden = repliable && !b.deplie && !a.ouvert && !tourne
      && (b.clos || i < n - LIGNES_VUES);
  });
  b.el.className = b.classes + (repliable && b.deplie ? " deplie" : "");
  b.tete.hidden = n < 2 && !b.delegue;
  b.tete.disabled = !repliable;
  b.tete.setAttribute("aria-expanded", !repliable || b.deplie ? "true" : "false");
  const sortes = SORTES.map(([cle, un, des]) => {
    const k = b.actions.filter(a => a.sorte === cle).length;
    return k ? `${k} ${k > 1 ? des : un}` : "";
  }).filter(Boolean);
  const rates = b.actions.filter(a => a.etat === "echec").length;
  const fini = b.actions.every(a => a.etat !== "encours");
  const fins = b.actions.map(a => a.fin).filter(t => t != null);
  const duree = fini && fins.length ? Math.max(...fins) - Math.min(
    ...b.actions.map(a => a.debut).filter(t => t != null)) : 0;
  const fichiers = fichiersDuBloc(b);
  b.tete.innerHTML = (b.delegue ? `<span class="bloc-titre">Ce que fait l'agent</span>` : "")
    + `<span class="bloc-compte"><b>${n} action${n > 1 ? "s" : ""}</b>`
    + (sortes.length ? " · " + sortes.join(", ") : "")
    + (rates ? ` · <span class="bloc-rate">${rates} échec${rates > 1 ? "s" : ""}</span>` : "")
    + (duree >= 10 ? " · " + dureeEnClair(duree) : "") + "</span>"
    + (fichiers ? `<span class="bloc-fichiers">${ech(fichiers)}</span>` : "");
  if (b === blocOuvert) majTache();
}

// Sur quoi il travaille, contre la barre de saisie — quand on a remonté le fil et qu'on touche
// la pastille. D'office, ça cachait la conversation à qui remontait pour la lire. En bas, le
// bloc est juste au-dessus : le redire ferait lire deux fois la même chose.
let tacheDepliee = false;
function majTache() {
  const z = document.getElementById("cogite-tache");
  if (!z) return;
  const b = blocOuvert, a = b && b.actions[b.actions.length - 1];
  if (suivre) tacheDepliee = false;
  zoneCogite.classList.toggle("touchable", !suivre && !!a);
  z.hidden = suivre || !a || !tacheDepliee;
  if (z.hidden) return;
  const n = b.actions.length;
  z.innerHTML = (b.titre ? `<b>${ech(b.titre)}</b>` : "")
    + `<span>${n}${n > 1 ? "ᵉ" : "ʳᵉ"} action : ${ech(a.dit)}</span>`;
}

function ajouter(e) {
  if (e.genre === "config") { carteConfig(e); return; }
  // Une question neuve ouvre un tour neuf : ce qui a été écrit avant ne s'écoute plus avec
  // ce qui va l'être.
  if (e.genre === "toi") nouveauTour();
  // Dans l'historique, un message inséré par la machine — une tâche de fond qui se termine —
  // ouvre un tour au même titre qu'une question : ce qui suit est une autre réponse.
  if (e.genre === "systeme" && e.passe) nouveauTour();
  // Ces quatre-là ne sont pas des lignes, ce sont des FAITS sur les lignes. Le rejeu les
  // faisait passer ici, où ils devenaient des lignes invisibles sans effet : après un
  // rechargement, les tours se confondaient et « ta réponse » disparaissait.
  if (e.genre === "travail") {
    if (e.actif && !tourOuvert) nouveauTour(true);
    tourOuvert = !!e.actif;
    return;
  }
  if (e.genre === "parole_fin") { marquerAttente(e); outillerParole(e); return; }
  if (e.genre === "lecture") return;
  if (e.genre === "ecoutee") { appliquerEcoutees(e.ids); return; }
  // Le rappel du dernier échange revient à chaque reconnexion, sans numéro. Celui qui est
  // déjà à l'écran n'a pas besoin d'y être deux fois.
  if (e.genre === "texte" && e.rappel && e.rid && lignesRid.has(e.rid)) return;
  if (e.genre === "outil") {
    if (!e.parent) { clearTimeout(echeances.pensee); resoudre("pensee", "ok"); }
    poserAction(e);
    majCompteurs();
    if (suivre) allerEnBas();
    return;
  }
  if (e.genre === "resultat" && e.id && lesActions.has(e.id)) {
    poserResultat(e);
    if (suivre) allerEnBas();
    return;
  }
  // Un résultat vide sert à clore l'indicateur de son outil, pas à remplir le flux d'une
  // ligne sans contenu.
  if (e.genre === "resultat" && !e.texte && e.id) {
    resoudre("outil:" + e.id, e.echec ? "echec" : "ok",
             e.echec ? "l'outil a renvoyé une erreur" : "sans sortie");
    return;
  }
  // La reponse eteint l'attente de SA question, et ne laisse qu'une ligne : la question
  // seule et la question repondue sont le meme evenement a deux moments, pas deux echanges.
  if (e.genre === "question" && e.reponse && e.id) {
    resoudre("question:" + e.id, "ok");
  }
  // Deux reponses de Claude ne se fondent pas en une. Chaque debrief porte son identifiant,
  // et un identifiant nouveau ouvre une ligne — meme si son premier morceau dit « suite »,
  // ce qu'ils disent tous. Sans ça, deux reponses d'affilee — la courte, puis la vraie —
  // donnaient UNE ligne, un seul jeu de boutons pour la premiere, et la seconde impossible a
  // reecouter seule.
  const meme = dernier && dernier.dataset.g === e.genre
    && (e.genre !== "voix" || (e.id || null) === (dernier.idVoix || null));
  let nouvelle = false;
  // Le texte qui s'accumule vit dans SON element, jamais dans le corps entier.
  //
  // C'etait « corps.textContent += e.texte », et cette ligne faisait deux degats a chaque
  // morceau recu. Elle reecrit tout le contenu en texte pur, donc elle DETRUIT les elements
  // deja poses — le bouton « écouter » en premier. Et elle relit le textContent courant, qui
  // contient le libelle de ces boutons : le mot « écouter » se recollait dans le message.
  //
  // Une reponse arrivee en un seul morceau y survivait, une reponse arrivee en plusieurs —
  // c'est-a-dire tous les debriefs — perdait son bouton des le deuxieme. D'ou des messages
  // verts sans aucun moyen de les ecouter, sans regle apparente.
  const propos = dernier && dernier.querySelector(".propos");
  // Le debrief parle rejoint la reponse ecrite au lieu d'ouvrir sa propre ligne.
  const replie = replierVoix(e);
  // La ligne que CET evenement alimente. Pas forcement la derniere du flux : un bloc ecrit
  // continue de s'allonger alors qu'une ligne de reflexion s'est posee sous lui.
  let cible = null;
  // Un message qui arrive en plein milieu d'une phrase ne la coupe pas en deux : la suite
  // porte le même identifiant, elle rejoint sa ligne.
  const sienne = e.genre === "texte" && e.rid && !e.passe ? lignesRid.get(e.rid) : null;
  if (sienne && !sienne.estEtape && !sienne.idDebrief) ligneEcrit = sienne;
  // Même chose pour un débrief qui a sa propre bulle : le tour suivant a déjà pu poser des
  // lignes sous lui, et chaque morceau en ouvrait alors une de plus.
  const bulle = e.genre === "voix" && e.id && e.reponse && !replie
    ? lignesRid.get(e.reponse) : null;
  // Deux messages distincts qui se suivent sont deux paragraphes, pas une phrase collée.
  let joint = "";
  if (replie) {
    cible = replie;
  } else if (bulle && bulle.idVoix === e.id) {
    bulle.querySelector(".propos").textContent += e.texte;
    cible = bulle;
  } else if (e.genre === "partiel" && meme && propos) {
    propos.textContent = e.texte;
    cible = dernier;
  } else if (e.genre === "texte" && ligneEcrit) {
    // L'ecrit se rend en markdown, donc il ne s'ajoute pas morceau par morceau : une liste
    // a moitie arrivee n'est pas du markdown valide. On garde le texte BRUT et on re-rend
    // l'ensemble — groupe par image, sinon un long run paierait un rendu par jeton.
    //
    // Et il rejoint `ligneEcrit`, pas « la derniere ligne » : la reflexion s'intercale entre
    // deux phrases de la meme reponse, et exiger que l'ecrit soit la derniere ligne du flux
    // coupait cette reponse en autant de blocs que de pensees. Tant qu'aucun outil n'a
    // tourne, ce qui s'ecrit prolonge le meme message.
    if (e.passe || (e.rid && ligneEcrit.rids && !ligneEcrit.rids.includes(e.rid))) joint = "\n\n";
    ligneEcrit.brutMd = (ligneEcrit.brutMd || "") + joint + (e.texte || "");
    planifierMd(ligneEcrit);
    cible = ligneEcrit;
  } else if (AGREGE.has(e.genre) && meme && e.suite && propos) {
    propos.textContent += e.texte;
    cible = dernier;
  } else {
    const ligne = document.createElement("div");
    ligne.className = `ev g-${e.genre}` + (e.passe ? " passe" : "")
                    + (e.parent ? " delegue" : "")
                    + (enRejeu || e.passe ? "" : " neuve");
    ligne.dataset.g = e.genre;
    if (toujoursVisible(e)) ligne.dataset.toujours = "1";
    ligne.style.display = (actifs.has(e.genre) || ligne.dataset.toujours) ? "" : "none";
    // L'heure de l'horloge plutôt que des secondes depuis le lancement : « 14:23:07 » se
    // recoupe avec un commit ou un souvenir, « 812.4 » ne se recoupe avec rien. L'écoulé
    // reste en infobulle, parce qu'il sert à mesurer une latence entre deux lignes.
    const ecoule = e.t?.toFixed ? `${e.t.toFixed(1)} s après le lancement` : "";
    ligne.innerHTML = `<div class="t" title="${ecoule}">${ech(e.h || "")}</div>`
      + `<div class="badge">${LIB[e.genre] || e.genre}</div>`
      + `<div class="pip ${etatInitial(e)}"></div>`
      + `<div class="corps">`
      // Les genres qui s'accumulent recoivent une enveloppe pour leur texte : c'est elle
      // qu'on allonge, et les boutons vivent a cote d'elle plutot que dedans.
      + (AGREGE.has(e.genre) || e.genre === "partiel"
         ? `<span class="propos">${corps(e)}</span>` : corps(e))
      + `</div>`;
    // Un débrief se dit APRÈS le départ du message qui attendait à la suite. S'il lui faut sa
    // propre bulle, elle va avec la réponse qu'il raconte : posée en bas, elle s'intercale
    // entre mon message et le travail qui le suit, et repousse mon message hors de l'écran.
    const racontee = e.genre === "voix" && e.id && e.reponse ? lignesRid.get(e.reponse) : null;
    const avant = racontee && racontee.tour < numTour ? debutDuTourSuivant(racontee) : null;
    ligne.tour = avant ? racontee.tour : numTour;
    if (e.genre === "voix") { ligne.idVoix = e.id || null; ligne.estInterjection = !e.id; }
    if (e.genre === "texte") ligne.brutMd = e.texte || "";
    if (avant) flux.insertBefore(ligne, avant);
    else {
      if (CLOT_BLOC.has(e.genre)) cloreBloc();
      flux.appendChild(ligne); dernier = ligne;
    }
    cible = ligne;
    if (e.genre === "texte") { ligneEcrit = ligne; ligneReponse = ligne; }
    nouvelle = true;
  }

  // Enregistrement après la création OU la réutilisation de la ligne. Les deux cas diffèrent
  // et le test l'a montré : une nouvelle ligne prend la relève de l'ancienne, tandis qu'un
  // delta qui prolonge une ligne existante doit RALLUMER l'indicateur si un garde-fou
  // l'avait éteint — sinon l'en-tête affiche « rien ne tourne » pendant que ça tourne.
  const cle = cleDeSuivi(e);
  if (cle && cible) {
    if (nouvelle) {
      marquer(cle, cible.querySelector(".pip"));
    } else if (!encours.has(cle)) {
      const el = cible.querySelector(".pip");
      el.className = "pip encours";
      marquer(cle, el);
    }
  }
  if (e.genre === "modele") {
    if (e.cle) selModele.value = e.cle;
    if (e.cle && e.libelle) NOMS.modele.set(e.cle, e.libelle);
    modeleTemporaire = !!e.temporaire;
    majReglages();
  }
  // --- ce qui clôt ce qui tournait -------------------------------------------------
  if (e.genre === "partiel") battre("stt");
  if (e.genre === "toi") { clearTimeout(echeances.stt); resoudre("stt", "ok"); accuser(e.texte); }
  if (e.genre === "resultat" && e.id) {
    resoudre("outil:" + e.id, e.echec ? "echec" : "ok",
             e.echec ? "l'outil a renvoyé une erreur" : "");
  }
  if (e.genre === "pensee") battre("pensee");
  // L'identifiant de session confirme par le SDK. Il arrive APRES la liste des
  // conversations, et il peut la dementir : si la reprise n'a pas pris, Claude Code ouvre
  // une conversation neuve sans rien dire. Recaler ici garde le nom affiche honnete dans
  // les deux cas — celui ou la reprise a marche, et celui ou elle a echoue.
  if (e.genre === "session" && e.id && e.id !== convCourante) {
    convCourante = e.id;
    majConvs();
    // La liste des choses en attente est celle de CETTE conversation. Changer de
    // conversation sans la relire laisserait a l'ecran, et dans la pastille, le compte de
    // celle qu'on vient de quitter — « j'ai ouvert deux conversations differentes et la
    // liste etait la meme ».
    chargerProps();
  }
  if (e.genre === "voix") {
    battre("voix");
    // On RETIENT, on ne lit pas. Personne ne veut qu'un telephone se mette a parler tout
    // seul a la fin de chaque reponse — en reunion, dans le train, a cote de quelqu'un.
    // La lecture part du bouton, jamais de l'arrivee d'un message.
    suivreReponse(e);
  }
  // La réflexion s'arrête dès qu'elle produit quelque chose : du texte, ou une action (plus haut).
  if (e.genre === "texte") {
    clearTimeout(echeances.pensee); resoudre("pensee", "ok");
  }
  if (e.genre === "tour") toutClore("tour terminé");
  if (e.genre === "arret") toutClore("interrompu");

  // Les tours rejoues ne captent pas la mesure de fenetre : elle appartient a un tour vif.
  if (e.genre === "voix" && e.id && cible) lignesVoix.set(e.id, cible);
  // Ce que Claude a produit, et qu'on doit pouvoir reecouter : ce qu'il a DIT (« voix ») et,
  // pour une conversation reprise, ce qu'il a ECRIT (« texte ») — c'est tout ce que Claude
  // Code garde d'un tour passe.
  if ((e.genre === "voix" || e.genre === "texte") && cible) {
    // Le debrief replie ne s'ajoute PAS au texte ecrit : les deux disent la meme chose, et
    // les concatener ferait relire la reponse deux fois de suite a voix haute. Il vit a
    // cote, et c'est lui que le bouton prefere — il est ecrit pour l'oreille.
    if (replie) cible.texteParle = (cible.texteParle || "") + (e.texte || "");
    else cible.texteBrut = (cible.texteBrut || "") + joint + (e.texte || "");
    porterRid(cible, e.genre === "texte" ? e.rid : e.reponse);
    if (e.vue && e.rid) ecoutees.add(e.rid);
    if (e.ancienne) cible.ancienne = true;
    // TOUTE reponse de Claude doit pouvoir etre ecoutee. La version precedente ne posait le
    // bouton que sur les lignes rejouees, en comptant sur « relire » — qui arrive avec
    // parole_fin — pour les lignes en direct. Or parole_fin ne suit que les DEBRIEFS, ceux
    // qui portent un identifiant : les phrases courtes que l'agent dit lui-meme (« d'accord,
    // j'y vais ») n'en ont pas, donc n'avaient aucun bouton. D'ou « il apparait sur le
    // premier message et pas sur le second », selon lequel des deux etait une interjection.
    if (lireDeCeCote()) outillerEcoute(cible, e);
    // Ce qui vient de l'historique est deja fini ; un outil derriere le declassera quand
    // meme. Un debrief, lui, ne se dit qu'une fois le tour rendu.
    if (e.passe || e.rappel || (e.genre === "voix" && e.id)) conclure(cible);
    majEcoute(cible);
    // Autre chose s'ecrit : ce qui etait en suspens n'a pas ete depasse par un outil.
    if (e.genre === "texte" && enSuspens && enSuspens !== cible) {
      conclure(enSuspens); enSuspens = null;
    }
  }
  // Le tour est fini : ce qu'il a ecrit en dernier EST sa reponse, et le reste s'arrete la.
  if (e.genre === "tour" || e.genre === "arret") {
    conclure(ligneReponse); conclure(enSuspens);
    ligneEcrit = null; enSuspens = null;
  }
  if (e.genre === "tour" && !e.passe) ligneTour = cible;
  if (e.genre === "effort" && e.cle) {
    selEffort.value = e.cle;
    majReglages();
  }
  majCompteurs();
  if (suivre) allerEnBas(!e.passe);
}

// L'etat du micro appartient au serveur : le bouton demande, il n'agit pas. Sinon la page
// pourrait afficher « coupe » alors que le flux audio tourne toujours.
let socket = null, microActif = true, reconnexionPrevue = false;
// A-t-on déjà reçu un état de micro du serveur ? `microActif` démarre à `true` par défaut,
// donc avant la première nouvelle on ne compare à rien de réel — et sonner sur cette
// comparaison-là ferait biper une page qui s'ouvre sur une session au micro coupé.
let microVu = false;
// Ce que la machine repond en HTTP quand la WebSocket n'aboutit pas : null = pas encore su,
// true = elle repond donc l'agent est la, false = plus rien du tout. Declare ICI et pas pres
// de la fonction qui le remplit : `envoyerCmd` s'en sert, et une variable `let` lue avant sa
// ligne de declaration leve une erreur au lieu de valoir undefined.
let serveurRepond = null;
let diagEnCours = false;
let etatRecu = false, attenteAgent = null;   // l'agent a-t-il déjà dit où il en est ?
// Le dernier état publié par l'agent, gardé en VALEUR. Il n'existait que peint dans le DOM :
// pour savoir ce que l'agent faisait, la page lisait sa propre pastille — donc elle ne
// pouvait jamais la reconstruire après l'avoir écrasée par « reconnexion… ».
let etatAgent = "";

// --- le panneau de liaison : ce qui se passe, et le geste qui repare --------------------
//
// Sur telephone, la console du navigateur est inaccessible : une liaison qui ne s'etablit
// pas donnait « reconnexion… » sans jamais dire pourquoi. Le detail existait pourtant — il
// etait ecrit dans le PLACEHOLDER du champ de saisie. C'etait le pire endroit possible :
// gris pale, une seule ligne, tronque au deuxieme tiers de la phrase sur un ecran de
// telephone, et efface des qu'on tape une lettre. L'information la plus importante du moment
// etait celle qu'on lisait le moins bien, quand on la lisait.
//
// Elle a maintenant son panneau, au-dessus de la barre : un titre, une phrase, la cause
// technique en petit, et surtout des BOUTONS. Devant une panne, ce qu'on veut n'est pas une
// description — c'est le geste qui repare, a portee de pouce.
//
// Il ne parait pas a la moindre coupure : une fermeture suivie d'une reconnexion reussie est
// le fonctionnement normal d'un telephone qu'on met dans sa poche, et un bandeau d'alarme
// qui masque la conversation pour annoncer que tout va bien est pire que pas de bandeau.
const DIAG_APRES = 12000;   // au-dela, une coupure merite d'etre expliquee

let coupeDepuis = 0;        // Date.now() de la coupure en cours, 0 si la liaison tient

// Le projet, quand la page est servie derriere le tableau de bord sous /talk/<nom>/. C'est
// ce qui permet de ROUVRIR une conversation depuis la page elle-meme : le tableau de bord
// ferme les sessions restees sans activite, et jusqu'ici la page n'en savait rien — elle
// bouclait sur « connexion refusée » pendant que la seule chose a faire etait de relancer
// l'agent, depuis un autre appareil et un autre ecran.
// Lu a chaque fois plutot que fige au chargement : une page peut etre servie ailleurs, et
// une constante calculee a l'import ne se teste qu'en rechargeant tout le script.
function sousTableau() {
  return (/^\/talk\/([^/]+)\//.exec(location.pathname || "") || [])[1] || "";
}
let ouvertureEnCours = false;   // une relance est en vol : ne pas en lancer deux
let ouvertureDit = "";          // ce que la derniere relance a donne, a afficher
let insisterOuverture = null;   // la minuterie qui retente pendant que l'agent demarre
// Le numero de la relance en cours. La reponse du tableau de bord arrive apres coup : sans
// ce numero, une relance abandonnee entre-temps — la liaison est revenue toute seule, on a
// quitte l'ecran — repartait quand meme insister, et forcait des reconnexions sur une
// socket parfaitement saine.
let ouvertureNo = 0;

// Arreter d'insister. Appelee des que la liaison s'ouvre : continuer a forcer des
// reconnexions sur une socket qui vient d'aboutir ne ferait que la refermer.
function finirOuverture(dit) {
  if (insisterOuverture) { clearInterval(insisterOuverture); insisterOuverture = null; }
  ouvertureNo++;
  ouvertureEnCours = false;
  ouvertureDit = dit || "";
}

// Rouvrir la conversation sans quitter la page. Le tableau de bord sait le faire — c'est le
// meme appel que le bouton de son ecran d'accueil — et la page est servie par lui, donc sur
// la meme origine : le cookie suit, rien d'autre a prevoir.
function rouvrirConversation() {
  if (ouvertureEnCours || !sousTableau() || typeof fetch !== "function") return;
  ouvertureEnCours = true;
  ouvertureDit = "";
  const mien = ++ouvertureNo;
  majPanneauLiaison();
  fetch("/api/talk/" + encodeURIComponent(sousTableau()), {
    method: "POST", headers: { "content-type": "application/json" }, body: "{}",
  })
    .then(r => r.json().catch(() => ({})).then(d => ({ ok: r.ok, d })))
    .then(({ ok, d }) => {
      if (mien !== ouvertureNo) return;   // relance abandonnee entre-temps
      // 401 : le jeton du tableau de bord a expire. « non authentifie » tout nu ferait
      // chercher une panne ; le geste est d'y retourner et d'entrer le mot de passe.
      if (ok === false && d && d.erreur === "non authentifie") {
        throw new Error("ta session du tableau de bord a expiré — rouvre-le pour entrer");
      }
      if (!ok) throw new Error((d && d.erreur) || "le tableau de bord a refusé");
      // L'agent met quelques secondes a ouvrir son port. On ne reste pas a attendre le
      // prochain compte a rebours : on retente activement, c'est le moment ou quelqu'un
      // regarde l'ecran.
      ouvertureDit = "conversation relancée — elle ouvre son port…";
      echecs = 0;
      let essais = 0;
      if (insisterOuverture) clearInterval(insisterOuverture);
      insisterOuverture = setInterval(() => {
        essais++;
        if (essais > 30 || (socket && socket.readyState === 1)) {
          finirOuverture(socket && socket.readyState === 1
            ? "" : "relancée, mais toujours injoignable au bout d'une minute");
          majPanneauLiaison();
          return;
        }
        rebrancherMaintenant("la conversation vient d'être relancée", true);
      }, 2000);
      rebrancherMaintenant("la conversation vient d'être relancée", true);
      majPanneauLiaison();
    })
    .catch(erreur => {
      if (mien !== ouvertureNo) return;
      finirOuverture("la relance a échoué : " + ((erreur && erreur.message) || erreur));
      majPanneauLiaison();
    });
}

function __panneau() { return document.getElementById("liaison"); }
function retirerDiag() {
  const p = __panneau();
  if (p) p.hidden = true;
}

// Un bouton du panneau. Rendu a chaque mise a jour : le panneau est reconstruit plutot que
// corrige, parce qu'un panneau corrige par morceaux finit toujours par afficher le bouton
// d'un etat qu'on a quitte.
function __action(zone, libelle, premier, surClic, inactif) {
  const b = document.createElement("button");
  b.type = "button";
  b.textContent = libelle;
  if (premier) b.className = "premier";
  if (inactif) b.disabled = true;
  else b.onclick = surClic;
  zone.appendChild(b);
  return b;
}

// Appelee chaque seconde par l'affichage de la liaison : un seul endroit decide, et il
// decide sur la DUREE plutot que sur l'evenement.
function majPanneauLiaison() {
  const p = __panneau();
  if (!p) return;
  // La coupure est voulue, et le bandeau de la mise a jour la raconte deja.
  if (majCoupe() || (suiviMaj && suiviMaj.phase === "echec" && suiviMaj.coupee)) {
    p.hidden = true;
    return;
  }
  const dure = coupeDepuis ? Date.now() - coupeDepuis : 0;
  // Rien a dire : la liaison tient, ou la coupure est trop jeune pour etre autre chose
  // qu'un aller-retour. Une relance en cours, elle, se montre tout de suite — c'est une
  // action de l'utilisateur, elle doit avoir un retour immediat.
  if (!coupeDepuis || (dure < DIAG_APRES && !ouvertureEnCours && !ouvertureDit)) {
    p.hidden = true;
    return;
  }
  const secondes = Math.round(dure / 1000);
  const arrete = serveurRepond === false;
  const titre = document.getElementById("l-titre");
  const dit = document.getElementById("l-dit");
  const cause = document.getElementById("l-cause");
  const actions = document.getElementById("l-actions");
  if (!titre || !dit || !cause || !actions) return;

  p.classList.toggle("perdu", arrete || dure > 60000);
  if (ouvertureEnCours) {
    titre.textContent = "Relance de la conversation…";
    dit.textContent = "le tableau de bord rouvre la session ; la page s'y rebranchera "
      + "toute seule";
  } else if (arrete) {
    // LE cas du telephone, et celui qu'on ne savait pas nommer. Le tableau de bord ferme
    // les conversations restees sans activite pour rendre la memoire : rien n'est casse,
    // rien n'est perdu, il faut juste la rouvrir. Dit « déconnecté », on cherchait une
    // panne de reseau pendant que la reponse tenait en un bouton.
    titre.textContent = "Conversation fermée";
    dit.textContent = sousTableau()
      ? "plus personne ne répond sur cette conversation. Le tableau de bord ferme celles "
        + "qui restent sans activité — rien n'est perdu, l'historique est sur le disque."
      : "plus personne ne répond sur cette conversation : l'agent s'est arrêté, ou la "
        + "machine dort. Relance-le avec « vv » sur le PC.";
  } else {
    titre.textContent = "Reconnexion en cours";
    dit.textContent = serveurRepond === true
      ? "la machine répond, mais le flux ne s'établit pas. Ce que tu écris partira dès "
        + "le retour."
      : "la liaison est coupée et la page réessaie toute seule. Ce que tu écris partira "
        + "dès le retour.";
  }
  const lignes = [`coupée depuis ${secondes} s · essai ${echecs + 1}`];
  if (causeCoupure) lignes.push(causeCoupure);
  if (ouvertureDit) lignes.push(ouvertureDit);
  lignes.push(location.host + (sousTableau() ? " · /talk/" + sousTableau() + "/" : ""));
  cause.textContent = lignes.join("\n");

  actions.textContent = "";
  if (sousTableau()) {
    __action(actions, ouvertureEnCours ? "relance…" : "Rouvrir la conversation",
             arrete, rouvrirConversation, ouvertureEnCours);
  }
  __action(actions, "Réessayer", !arrete && !sousTableau(),
           () => rebrancherMaintenant("essai demandé à la main", true), ouvertureEnCours);
  if (arrete && sousTableau()) {
    __action(actions, "Tableau de bord", false, () => { location.href = "/"; });
  }
  p.hidden = false;
}

// L'ancien nom, garde parce qu'il est appele depuis l'affichage de l'etat.
function majDiagnostic() { majPanneauLiaison(); }

function __diagSocket(ws) {
  // Le talon des tests donne une socket sans addEventListener : rien a surveiller.
  if (!ws || typeof ws.addEventListener !== "function") return;
  const attente = setTimeout(() => {
    if (ws.readyState === WebSocket.CONNECTING) causeCoupure = "connexion bloquée à l'ouverture";
  }, 6000);
  ws.addEventListener("open", () => {
    clearTimeout(attente);
    coupeDepuis = 0;
    retirerDiag();
  });
  // On ENREGISTRE la cause, on ne l'affiche pas. Elle part dans l'infobulle de l'etat de
  // liaison, et dans la boite de diagnostic si la coupure s'installe — pas avant.
  ws.addEventListener("error", () => { causeCoupure = causeCoupure || "erreur de connexion"; });
  ws.addEventListener("close", (e) => {
    clearTimeout(attente);
    if (e.code === 1000 || e.code === 1001) return;
    causeCoupure = "fermeture code " + e.code + (e.reason ? " (" + e.reason + ")" : "");
  });
}

// --- aucun clic ne doit disparaitre -----------------------------------------------------
// Le bug qu'on croyait cote serveur etait ici : `if (socket.readyState === OPEN) send(...)`
// avalait silencieusement le clic quand la socket etait morte — apres une veille du
// portable, un onglet longtemps en arriere-plan, ou un redemarrage de l'agent. La page ne
// decouvrait la coupure QU'A CE MOMENT, affichait « reconnexion… », et le clic suivant
// passait. D'ou « le bouton ne marche pas du premier coup ».
//
// Desormais la commande attend la reconnexion au lieu d'etre perdue.
let enAttente = [];

function envoyerCmd(ordre) {
  if (socket && socket.readyState === WebSocket.OPEN) {
    socket.send(JSON.stringify(ordre));
    return true;
  }
  // Le DERNIER etat voulu gagne : cliquer trois fois hors ligne ne doit pas rejouer trois
  // bascules a la reconnexion, ca ramenerait a l'etat de depart. Sauf pour « texte » :
  // deux messages ecrits sont deux messages, pas un etat qu'on ecrase.
  if (ordre.cmd !== "texte") enAttente = enAttente.filter(o => o.cmd !== ordre.cmd);
  enAttente.push(ordre);
  // Le DIRE. Sans ça, appuyer sur le micro alors que la liaison est morte ne produisait
  // rigoureusement rien a l'ecran : le bouton ne changeait pas — c'est le serveur qui
  // confirme l'etat, et il n'est plus la — et une reconnexion partait en silence. Vu du
  // telephone, ça ressemble a une page qui ignore les appuis. L'action n'est pourtant pas
  // perdue : elle est en file et partira. C'est exactement ce qu'il faut annoncer.
  // « texte » est exclu : les messages ont deja leur zone « en vol », qui dit mieux.
  // « jointes » aussi : ce n'est pas une action, c'est la page qui declare ce qu'elle tient.
  // L'annoncer ecraserait la note du message qu'on vient justement d'envoyer.
  if (ordre.cmd !== "texte" && ordre.cmd !== "jointes") {
    // Quand on SAIT que la machine ne repond plus, le dire ainsi : « l'action partira des
    // que la connexion revient » laisse croire qu'elle revient toute seule, alors que c'est
    // un agent arrete, et que le geste qui repare est de le relancer.
    noteBarre(serveurRepond === false
      ? "l'agent est arrêté — relance-le (« vv »), l'action partira ensuite"
      : "liaison perdue — l'action partira dès que la connexion revient", true);
  }
  reconnecter();          // ne pas attendre le prochain clic pour s'en apercevoir
  return false;
}

function viderFile() {
  const file = enAttente;
  enAttente = [];
  for (const o of file) {
    try { socket.send(JSON.stringify(o)); } catch (_) { enAttente.push(o); }
  }
  // Et on redit ce qu'on tient. L'agent d'en face peut etre NEUF — il a redemarre pendant
  // qu'on etait hors ligne — et il ne sait alors rien des photos posees dans le composeur :
  // elles resteraient a l'ecran sans jamais suivre la phrase suivante.
  if (typeof jointes !== "undefined" && jointes.some(j => j.chemin)) declarerJointes();
  // Et le recit du micro ecrit pendant la coupure : il raconte justement ce qui s'est passe
  // quand la liaison n'etait pas la, ce qui est le moment qu'on cherche a comprendre.
  if (typeof viderTraces === "function") viderTraces();
}

// Rebrancher tout de suite, sans doublonner les tentatives. Un seul chemin de reconnexion
// dans toute la page : rebrancherMaintenant(), declare plus bas avec la gestion de la veille,
// du reseau et du compte a rebours. Il y en a eu deux pendant un temps — celui-ci et le sien —
// et ils se contredisaient exactement la ou ca comptait : celui-ci refusait de rebrancher
// tant que la socket se disait « ouverte », ce qui est precisement l'etat d'une socket morte
// au retour de veille. On revenait sur la page, rien ne se passait.
function reconnecter() {
  rebrancherMaintenant("une commande attend la liaison");
}
const microBas = document.getElementById("micro-bas");
// La parole est-elle détectée EN CE MOMENT. Vient du serveur (le VAD), jamais d'une
// supposition : une animation qui bouge sans raison donnerait une fausse confirmation d'être
// entendu, ce qui est pire que pas d'indicateur — on parlerait dans le vide en croyant que
// tout va bien. Le niveau audio, lui, n'est pas accessible en mode console : on montre donc
// ce qu'on sait (« ça t'entend »), pas ce qu'on n'a pas (« à ce volume »).
let paroleDetectee = false;

// Le micro du PC n'a plus qu'un bouton, celui de la barre. Il en a eu deux — un dans
// l'en-tete, un en bas — et c'etait deja une seule fonction pour les tenir a jour : deux
// mises a jour separees finissent toujours par se contredire, et le symptome serait le pire
// possible, croire qu'on est ecoute alors qu'on ne l'est pas.
function majMicro() {
  if (!microBas) return;
  microBas.className = "micro-rond " + (!microActif ? "coupe"
    : paroleDetectee ? "ouvert parle" : "ouvert");
  microBas.title = microActif
    ? (paroleDetectee ? "ça t'entend — clic pour couper (touche m)"
                      : "micro ouvert, silence — clic pour couper (touche m)")
    : "micro coupé — clic pour rouvrir (touche m).\nCoupe-le pour corriger le texte, "
      + "rouvre-le pour continuer à dicter.";
}
function basculerMicro() {
  const voulu = !microActif;
  // Retour immediat : un clic doit toujours se voir, meme si la reponse tarde. L'etat REEL
  // reste celui du serveur — c'est une attente affichee, pas une verite affirmee.
  const parti = envoyerCmd({ cmd: "micro", actif: voulu });
  if (!microBas) return;
  microBas.classList.toggle("attente", !parti);
  if (!parti) microBas.title = "en attente de la reconnexion…";
}
if (microBas) microBas.onclick = basculerMicro;
{
  const bc = document.getElementById("couper-lecture");
  if (bc) bc.onclick = () => envoyerCmd({ cmd: "couper_lecture" });
}

// Le travail en cours est montre, pas annonce. La narration parlee (« toujours dessus, je
// viens de lancer cat ») a ete retiree : on ne peut pas survoler du son, alors qu'un
// compteur dans l'en-tete se lit d'un coup d'oeil et ne coupe pas la parole.
// Le selecteur reflete l'etat du worker, il ne le devine pas : un changement vocal doit
// mettre la liste a jour, et une bascule temporaire doit se voir comme temporaire.
const selModele = document.getElementById("modele");
// « Opus 5 » plutot que « Opus 5 — le plus capable » : un select affiche le libelle complet
// de l'option choisie, et 250 px pour dire « tres eleve — defaut » ecrasait tout l'en-tete.
// La nuance reste, en infobulle.
const court = t => String(t).split(" — ")[0];
// Ce avec quoi la session a démarré — publié par l'agent, pas deviné. C'est la référence de
// l'écart : sans elle, « le modèle a changé » ne se dit qu'au moment du changement, donc dans
// le flux, donc exactement là où on n'en veut pas.
let modeleDefaut = "", effortDefaut = "", modeleTemporaire = false;
const NOMS = { modele: new Map(), effort: new Map() };

// Les changements de réglage ne passent plus par le flux : ils se lisent ICI, sur les deux
// sélecteurs de l'en-tête. Un réglage qui s'écarte de celui de la session s'allume et le dit
// dans son infobulle ; revenu au défaut, il s'éteint. C'est l'information que la ligne
// « modèle » portait — à ceci près qu'elle la portait UNE fois, au passage, au milieu d'une
// conversation, alors que la surbrillance la porte tant qu'elle est vraie.
function majReglages() {
  const nomM = NOMS.modele.get(selModele.value) || selModele.value;
  const base = NOMS.modele.get(modeleDefaut) || modeleDefaut;
  const ecartM = !!modeleDefaut && !!selModele.value && selModele.value !== modeleDefaut;
  selModele.className = modeleTemporaire ? "temporaire" : (ecartM ? "ecart" : "");
  selModele.title = (modeleTemporaire
      ? "emprunté pour ce tour, revient à " + base + " ensuite — "
      : ecartM ? "changé : la session a démarré sur " + base + " — "
      : "modèle utilisé pour le travail — ") + nomM;

  const nomE = NOMS.effort.get(selEffort.value) || selEffort.value;
  const baseE = NOMS.effort.get(effortDefaut) || effortDefaut;
  const ecartE = !!effortDefaut && !!selEffort.value && selEffort.value !== effortDefaut;
  selEffort.className = ecartE ? "ecart" : "";
  // Le verrou pendant un tour passe devant : c'est la réponse à « pourquoi ce menu ne
  // s'ouvre pas », et elle est plus urgente que l'écart, qui se voit à la couleur.
  selEffort.title = (selEffort.disabled
      ? "tâche en cours — l'effort ne peut changer qu'entre deux tâches ; "
      : "")
    + (ecartE ? "changé : la session a démarré sur " + baseE + " — " : "niveau d'effort — ")
    + nomE;
}

function remplirModeles(liste, actuel, defaut) {
  selModele.innerHTML = liste.map(m =>
    `<option value="${ech(m.cle)}" title="${ech(m.libelle)}">${ech(court(m.libelle))}</option>`
  ).join("");
  NOMS.modele.clear();
  for (const m of liste) NOMS.modele.set(m.cle, m.libelle);
  if (actuel) selModele.value = actuel;
  if (defaut) modeleDefaut = defaut;
  majReglages();
}
selModele.onchange = () => { envoyerCmd({ cmd: "modele", cle: selModele.value }); };

// Le niveau d'effort, à côté du modèle. Les cinq niveaux du SDK, pas plus : low, medium,
// high, xhigh, max. Contrairement au modèle, il ne peut pas changer en pleine tâche — il est
// figé à la construction de la session — donc le sélecteur se verrouille pendant le travail
// plutôt que d'accepter un clic qui n'aurait aucun effet.
const selEffort = document.getElementById("effort");
function remplirEfforts(liste, actuel, defaut) {
  selEffort.innerHTML = liste.map(e =>
    `<option value="${ech(e.cle)}" title="${ech(e.libelle)}">${ech(court(e.libelle))}</option>`
  ).join("");
  NOMS.effort.clear();
  for (const e of liste) NOMS.effort.set(e.cle, e.libelle);
  if (actuel) selEffort.value = actuel;
  if (defaut) effortDefaut = defaut;
  majReglages();
}
selEffort.onchange = () => { envoyerCmd({ cmd: "effort", cle: selEffort.value }); };

const btnStop = document.getElementById("arreter");
const pilTravail = document.getElementById("travail");
// Vrai tant que la liaison est coupee. Ce qui suit n'est pas un detail d'affichage : pendant
// une coupure, la page continuait d'egrener « travaille 14 min » a la seconde et de faire
// defiler les mots du bandeau de cogitation. Or ce bandeau ne sert qu'a UNE chose — dire que
// la machine n'est pas morte — et c'est exactement ce qu'on ne sait plus. Le chiffre, lui,
// etait mesure depuis l'horloge locale : il continuait de monter meme si l'agent etait mort
// depuis dix minutes. On garde donc la pastille, parce que le tour tourne probablement
// encore cote serveur, mais elle cesse de compter et de s'animer, et elle le dit.
let liaisonPerdue = false;
let debutTravail = null, minuteur = null;
function majTravail() {
  if (debutTravail == null) {
    pilTravail.style.display = "none";
    btnStop.disabled = true;
    if (minuteur) { clearInterval(minuteur); minuteur = null; }
    selEffort.disabled = false;
    majReglages();
    majCogitation();
    return;
  }
  const s = Math.round((Date.now() - debutTravail) / 1000);
  const duree = s < 60 ? s + " s" : Math.floor(s / 60) + " min " + (s % 60) + " s";
  // Sans le mot « travaille » : l'arc qui tourne devant le chiffre le dit deja, et la
  // pastille tient dans l'en-tete. Avec, elle faisait 140 px et poussait toute la zone
  // « ce qui se passe » sur un troisieme rang — un rang de plus pris au flux, en permanence
  // pendant un tour, pour repeter ce que l'animation montre. La phrase entiere reste en
  // infobulle, ou elle ne coute rien.
  pilTravail.textContent = liaisonPerdue ? "liaison perdue" : duree;
  pilTravail.classList.toggle("fige", liaisonPerdue);
  pilTravail.title = liaisonPerdue
    ? `travail commencé il y a ${duree} — il continue peut-être côté serveur, mais la page ne `
      + "le voit plus : le compteur est arrêté jusqu'à la reconnexion"
    : `Claude travaille depuis ${duree}`;
  // « inline-block », pas "" : la regle de base porte `display:none`, donc vider le style
  // en ligne ne revele rien du tout — ca REND la main a la feuille de style, qui cache.
  // Consequence longtemps invisible parce qu'elle se lit comme son contraire : la pastille
  // « travaille 3 min » n'est jamais apparue, sur aucun tour.
  pilTravail.style.display = "inline-block";
  btnStop.disabled = false;
  selEffort.disabled = true;
  majReglages();
  majCogitation();
}
// --- le bandeau de cogitation -----------------------------------------------------------
// Quarante mots, entre le jargon de consultant et le vieux français de bricolage. Aucun ne
// décrit ce qui se passe réellement — c'est le point : le vrai avancement est dans le flux
// juste au-dessus, ici on montre seulement que la machine n'est pas morte.
const MOTS = [
  "Solutionnage", "Cogitation", "Élucubration", "Ratiocination", "Tergiversation",
  "Réflexionnage", "Conceptualisage", "Optimisationnage", "Synergisation", "Alambiquage",
  "Tripatouillage", "Farfouillage", "Trifouillage", "Emberlificotage", "Entortillage",
  "Déverminage", "Pinaillage", "Fignolage", "Peaufinage", "Rafistolage",
  "Décorticage", "Débroussaillage", "Bidouillage", "Gribouillage", "Chipotage",
  "Mijotage", "Percolation", "Décantation", "Macération", "Touillage",
  "Turbinage", "Moulinage", "Engrenage", "Neuronage", "Synaptisage",
  "Chauffe-méninges", "Ruminage", "Marmonnage", "Circonvolution", "Perplexation",
];

// Un tirage purement aléatoire retombe assez souvent sur le même mot deux fois de suite
// pour donner l'impression que l'affichage est figé — exactement le doute qu'on veut lever.
// Un sac mélangé garde la surprise sans jamais bégayer : on vide la liste avant de la
// remélanger, donc les quarante mots passent tous avant qu'un seul revienne.
let sac = [], dernierMot = null;
function motSuivant() {
  if (!sac.length) {
    sac = MOTS.slice();
    for (let i = sac.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [sac[i], sac[j]] = [sac[j], sac[i]];
    }
    // Le sac empêche les répétitions à l'intérieur d'un tour, mais pas à la jointure : le
    // mélange peut replacer en tête le mot qui vient d'être affiché. Mesuré, ça arrivait
    // 3 fois sur 4000 tirages — rare, et pourtant c'est le seul cas visible à l'oeil, parce
    // qu'un mot qui ne change pas est exactement ce qui fait douter que ça tourne encore.
    if (sac[sac.length - 1] === dernierMot) {
      const j = Math.floor(Math.random() * (sac.length - 1));
      [sac[sac.length - 1], sac[j]] = [sac[j], sac[sac.length - 1]];
    }
  }
  dernierMot = sac.pop();
  return dernierMot;
}

const zoneCogite = document.getElementById("cogitation");
const zoneMot = document.getElementById("mot");
let rouleau = null, battementMesure = null;

// Visible tant que quelque chose tourne vraiment : un tour de travail en cours, ou une
// action non résolue. Le minuteur ne vit que pendant ce temps — laisser tourner un
// setInterval sur une page au repos, c'est ce qui avait fini par coûter 1,5 Go de mémoire.
// Le premier signe que l'API a repondu : la reponse a « mon message est-il arrive ? ».
let recuParClaude = false;

// Ce qui tourne alors qu'aucun tour n'est en cours. L'audio d'abord : c'est le seul envoi
// qui a VRAIMENT lieu ici, il part en HTTP vers le PC et peut prendre plusieurs secondes sur
// un reseau mobile — il merite d'etre nomme, pas confondu avec l'envoi d'un message.
function libelleHorsTour() {
  if (vocalEnvoi) return "vocal en route vers le PC…";
  for (const nom of ["voix", "pensee", "stt"]) {
    if (encours.has(nom)) return LIB_ACT[nom] + "…";
  }
  const outils = [...encours.keys()].filter(c => c.startsWith("outil:")).length;
  if (outils) return outils + " action" + (outils > 1 ? "s" : "") + " en cours";
  if ([...encours.keys()].some(c => c.startsWith("question:"))) return "en attente de ta réponse";
  return "";
}

// La ligne qui remplace les mots tires au sort. Trois etats, et chacun repond a une question
// qu'on se pose vraiment en regardant l'ecran.
function majMesureCogitation() {
  const el = document.getElementById("cogite-mesure");
  if (!el) return;
  majTache();
  // Un mot tire au sort n'occupe l'oeil que tant qu'il n'y a rien de vrai a dire.
  zoneMot.hidden = actionsTour > 0;
  const s = debutTravail != null ? Math.round((Date.now() - debutTravail) / 1000) : 0;
  const duree = s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`;
  // Hors tour, ce bandeau ne parle PAS d'un envoi. Il s'allume aussi pour la parole du
  // debrief, une transcription, les outils d'un tour deja clos — et il ecrivait « envoyé… »
  // dans tous ces cas. On lisait donc « envoyé… », trois points clignotants compris, en
  // PERMANENCE pendant qu'on tapait un message que personne n'avait encore envoyé : le
  // bandeau annonçait un envoi qui n'avait pas lieu. Il dit maintenant ce qui tourne.
  if (debutTravail == null) {
    el.textContent = libelleHorsTour() || "en cours…";
    el.className = "attente";
    return;
  }
  // Avant toute reponse de l'API : le message est parti, on attend. C'est le trou que rien
  // ne comblait, et pendant lequel on se demandait si quelque chose etait parti du tout.
  if (!recuParClaude) {
    el.textContent = `envoyé · ${duree}`;
    el.className = "attente";
    return;
  }
  // Le temps, et rien d'autre. Il y avait ici le niveau d'effort, le poids de la conversation,
  // les jetons ecrits et le nombre d'actions : « pas tres utile » (28 decembre 2026). Ce qu'il
  // FAIT se lit dans le fil, ou d'un appui sur la pastille quand on l'a remonte.
  el.textContent = `travaille · ${duree}`;
  el.className = "recu";
}

function majCogitation() {
  // Liaison coupee : on ne peut rien affirmer, donc on n'affirme rien. Le bandeau ne dit que
  // « la machine est vivante » — c'est precisement l'information qu'on a perdue.
  const occupe = !liaisonPerdue && (debutTravail != null || encours.size > 0 || vocalEnvoi);
  if (occupe && rouleau == null) {
    zoneMot.textContent = motSuivant();
    majMesureCogitation();
    zoneCogite.hidden = false;
    // La mesure bat a la seconde, le mot toutes les deux secondes et demie : l'un informe,
    // l'autre occupe l'oeil.
    rouleau = setInterval(() => {
      zoneMot.textContent = motSuivant();
    }, 2600);
    battementMesure = setInterval(majMesureCogitation, 1000);
  } else if (!occupe && rouleau != null) {
    clearInterval(rouleau);
    clearInterval(battementMesure);
    rouleau = null;
    battementMesure = null;
    zoneCogite.hidden = true;
  }
}

// Un mot contre la barre, effacé au premier signe que la situation a changé : on écrit, on
// envoie, ou une nouvelle dictée s'ouvre. Une explication qui survit à son objet devient
// fausse, et l'ancienne version restait affichée jusqu'au tour suivant.
// Les messages envoyés pendant que Claude parle. Ils partent, mais LiveKit les met en file
// derrière la parole en cours : rien ne se passe pendant plusieurs secondes, et comme la barre
// s'est vidée le texte a l'air perdu. On le garde affiché jusqu'à ce qu'il soit pris en compte.
let enAttenteLecture = [];
function majEnAttente() {
  const z = document.getElementById("en-attente");
  if (!z) return;
  if (!enAttenteLecture.length) { z.hidden = true; return; }
  const n = enAttenteLecture.length;
  z.innerHTML = `<span class="quoi">⏳ ${n > 1 ? n + " messages" : "envoi"} à la fin de la `
    + `lecture</span><span class="dit">${ech(enAttenteLecture.join(" · "))}</span>`;
  z.hidden = false;
}

// Ce qui attend la fin du tour pour partir dans un tour NEUF.
//
// La file vit dans l'agent, pas ici : le téléphone se verrouille pendant un tour de vingt
// minutes, et une file en JavaScript partirait avec l'onglet. La page n'en est que le
// miroir — elle l'affiche, et offre les deux seules sorties qui manquent au clavier :
// récupérer le texte dans la barre pour le corriger, ou le jeter.
let file = [], fileBlocage = "";
function majFile() {
  const z = document.getElementById("file");
  if (!z) return;
  if (!file.length) { z.hidden = true; z.innerHTML = ""; return; }
  const lignes = file.map((m, i) => {
    const img = m.images ? ` · ${m.images} image${m.images > 1 ? "s" : ""}` : "";
    const rang = file.length > 1 ? ` ${i + 1}/${file.length}` : "";
    // Laissé par une longue fermeture : il ne partira pas seul, donc il offre de partir.
    return `<div class="f"><span class="quoi">${m.retenu ? "⏸ gardé" : "⏭ à la suite"}${rang}${img}</span>`
      + `<span class="dit">${ech(m.texte || "")}</span>`
      + (m.retenu ? `<button type="button" data-i="${i}" data-ordre="envoyer">envoyer</button>` : "")
      + `<button type="button" data-i="${i}" data-ordre="rendre">corriger</button>`
      + `<button type="button" data-i="${i}" data-ordre="jeter">jeter</button></div>`;
  });
  // Le blocage se DIT. Sans lui, une file qui ne part pas — Claude attend une réponse, ou
  // le quota est plein — ressemble à une panne, et on renvoie le message à la main : c'est
  // exactement le pilotage qu'on voulait éviter.
  // En TÊTE : la liste défile dès qu'elle est longue, et tout en bas on ne le lirait pas.
  if (fileBlocage) lignes.unshift(`<div class="bloque">⏸ ${ech(fileBlocage)}</div>`);
  const ou = z.scrollTop;
  z.innerHTML = lignes.join("");
  z.hidden = false;
  z.scrollTop = ou;
  for (const b of z.querySelectorAll("[data-ordre]")) {
    b.onclick = () => envoyerCmd({ cmd: "file", ordre: b.getAttribute("data-ordre"),
                                   i: Number(b.getAttribute("data-i")) });
  }
}

let tempsNote = null;
// Suit l'état de la barre pour n'envoyer le signal qu'AU CHANGEMENT : une commande par frappe
// de touche noierait le journal et la liaison.
let barreVide = true;
function noteBarre(texte, collante = false) {
  const n = document.getElementById("note-barre");
  if (!n) return;
  if (tempsNote) { clearTimeout(tempsNote); tempsNote = null; }
  if (!texte) { n.classList.remove("montre", "collante"); n.hidden = true; return; }
  n.textContent = texte;
  n.hidden = false;
  // Une erreur qui disparait toute seule au bout de douze secondes n'a pas ete lue si on
  // avait le regard ailleurs. Collante, elle reste jusqu'a ce qu'on ecrive ou qu'on la touche.
  n.classList.toggle("collante", collante);
  n.onclick = () => noteBarre(null);
  requestAnimationFrame(() => n.classList.add("montre"));
  if (!collante) tempsNote = setTimeout(() => noteBarre(null), 12000);
}

// --- ce qui est parti mais pas encore pris en compte ---------------------------------------
// Entre le clic et la ligne « toi » qui revient du serveur, le message n'existait nulle part
// a l'ecran : la barre etait vide, le flux n'avait rien. Sur un lien lent, ou pendant que
// l'agent finit de demarrer, ca dure des secondes — et on ne sait pas s'il est parti. On le
// garde donc visible jusqu'a l'echo du serveur ; s'il echoue ou ne revient pas, on le rend.
const enVol = [];   // { texte, quand, jeton }
const ATTENTE_ACCUSE = 20000;

// Le jeton d'un message : ce qui permet au serveur de repondre « je l'ai deja » plutot que
// de le rejouer.
//
// Le defaut qu'il corrige, mesure : l'echo « toi » n'est publie qu'au moment ou l'agent
// CONSOMME le message. Si Claude travaille, cet echo peut arriver plusieurs minutes plus
// tard. Or la page renvoyait, a chaque reconnexion, tout ce dont l'echo n'etait pas revenu —
// et sur un telephone les reconnexions sont nombreuses. Un message ecrit pendant un tour long
// partait donc une fois par reveil, et la meme phrase arrivait cinq fois.
//
// « Est-ce que le serveur l'a reçu » et « est-ce que l'agent l'a traite » sont deux questions
// differentes. On confondait la seconde avec la premiere ; le jeton permet de poser la bonne.
let compteJetons = 0;
function nouveauJeton() {
  compteJetons += 1;
  return `${Date.now().toString(36)}-${compteJetons}-${Math.random().toString(36).slice(2, 8)}`;
}

// Ecrits sur le disque de l'appareil a chaque changement. iOS tue un onglet en arriere-plan
// sans prevenir : la page qui revient est NEUVE, et une liste tenue en memoire n'existe plus.
// C'est exactement le cas « j'ai envoye, je suis parti trop tot, et au retour il fallait
// tout renvoyer comme si de rien n'etait ». Par origine, donc par conversation — chaque
// conversation vit sur son port.
const CLE_EN_VOL = "voix.enVol";
function persisterEnVol() {
  try { localStorage.setItem(CLE_EN_VOL, JSON.stringify(
    // Le jeton part sur le disque avec le reste : sans lui, un onglet tue par iOS renverrait
    // au retour un message sous un jeton NEUF, que le serveur ne reconnaitrait pas — et le
    // doublon reviendrait par la porte qu'on vient de fermer.
    enVol.map(m => ({ texte: m.texte, quand: m.quand, jeton: m.jeton })))); }
  catch (_) {}
}
function restaurerEnVol() {
  let brut = [];
  try { brut = JSON.parse(localStorage.getItem(CLE_EN_VOL) || "[]"); } catch (_) {}
  // Un quart d'heure : au-dela, le message a ete revu dans le flux ou il est perdu pour de
  // bon, et le reposter surprendrait plus qu'il n'aiderait.
  const recents = (Array.isArray(brut) ? brut : [])
    .filter(m => m && m.texte && Date.now() - (m.quand || 0) < 15 * 60000);
  for (const m of recents) {
    if (!enVol.some(x => x.texte === m.texte)) {
      enVol.push({ texte: m.texte, quand: m.quand, jeton: m.jeton || nouveauJeton(),
                   restaure: true });
    }
  }
  if (enVol.length) majEnVol();
  return recents.length;
}

function majEnVol() {
  const z = document.getElementById("en-vol");
  if (!z) return;
  persisterEnVol();
  if (!enVol.length) { z.hidden = true; z.innerHTML = ""; return; }
  const horsLigne = !socket || socket.readyState !== WebSocket.OPEN;
  z.innerHTML = enVol.map((m, i) => {
    const tarde = !horsLigne && Date.now() - m.quand > ATTENTE_ACCUSE;
    const quoi = (m.restaure ? "envoyé avant de quitter la page — " : "")
      + (horsLigne ? "part à la reconnexion" : tarde ? "sans confirmation" : "envoi…");
    return `<div class="vol${tarde ? " tarde" : ""}"><span class="quoi">${tarde ? "⚠" : "⏳"} ${quoi}</span>`
      + `<span class="dit">${ech(m.texte)}</span>`
      + (tarde ? `<button type="button" data-vol="${i}">remettre dans le champ</button>` : "")
      + `</div>`;
  }).join("");
  z.hidden = false;
  z.querySelectorAll("[data-vol]").forEach(b => { b.onclick = () => rendreMessage(Number(b.dataset.vol)); });
}

// Rendre un message a son auteur : dans le champ, devant ce qu'il a pu commencer a ecrire.
function rendreMessage(i, raison) {
  const [m] = enVol.splice(i, 1);
  if (!m) return;
  champ.value = champ.value.trim() ? m.texte + "\n" + champ.value : m.texte;
  barreVide = false;
  ajusterHauteur(); majEnvoyer(); majEnVol();
  if (raison) noteBarre(raison, true);
  champ.focus();
}

function accuser(texte) {
  const i = enVol.findIndex(m => m.texte === texte);
  if (i >= 0) { enVol.splice(i, 1); majEnVol(); }
}

// L'accuse de RECEPTION, qui n'est pas l'echo. Il dit « le serveur tient ce message », pas
// « l'agent l'a traite » — et c'est precisement la distinction qui manquait. Il arrive dans
// la seconde, meme quand Claude travaille depuis dix minutes.
function accuserJeton(jeton) {
  if (!jeton) return;
  const i = enVol.findIndex(m => m.jeton === jeton);
  if (i >= 0) { enVol.splice(i, 1); majEnVol(); }
}

// Renvoyer ce qui n'est jamais arrive. Appele une seule fois par reconnexion, a la fin du
// rejeu : avant, on ne saurait pas distinguer « perdu » de « pas encore rejoue », et on
// posterait le message en double.
function renvoyerEnVol() {
  if (!enVol.length || !socket || socket.readyState !== WebSocket.OPEN) return 0;
  let renvoyes = 0;
  for (const m of enVol) {
    // Le MEME jeton qu'a l'envoi d'origine : c'est ce qui rend le renvoi inoffensif. Si le
    // serveur l'avait deja, il l'ignore et se contente d'accuser ; sinon il le traite. Dans
    // les deux cas le message existe une fois et une seule.
    try { socket.send(JSON.stringify({ cmd: "texte", texte: m.texte, jeton: m.jeton })); renvoyes++; m.quand = Date.now(); }
    catch (_) { break; }
  }
  majEnVol();
  return renvoyes;
}
// Le temps qui passe change ce qu'on affiche (« envoi… » puis « sans confirmation »).
setInterval(() => { if (enVol.length) majEnVol(); }, 1000);
// Au chargement : ce qui etait en vol quand la page precedente est morte. Le rejeu de
// l'historique accusera ce qui est arrive ; la fin de reprise renverra le reste, une fois.
restaurerEnVol();

function arreter() {
  if (btnStop.disabled) return;
  envoyerCmd({ cmd: "arreter" });
}
btnStop.onclick = arreter;
addEventListener("keydown", ev => {
  if (ev.metaKey || ev.ctrlKey || ev.altKey) return;
  if (/^(INPUT|TEXTAREA)$/.test(ev.target.tagName)) return;
  if (ev.key === "m") basculerMicro();
  if (ev.key === "s") arreter();
  if (ev.key === "/") { ev.preventDefault(); champ.focus(); }
  // Entrée hors du champ : envoyer ce qui attend dans la barre. Le meme geste qu'a
  // l'interieur du champ, pour n'avoir pas a y revenir apres avoir dicte.
  if (ev.key === "Enter" && !btnEnvoyer.disabled) {
    ev.preventDefault();
    document.getElementById("composer").requestSubmit();
  }
});
majMicro();

// --- écrire au lieu de parler -----------------------------------------------------------
// Le message part au serveur, qui l'injecte comme un tour utilisateur : il suit donc la
// même route qu'une phrase entendue. La page ne l'affiche pas elle-même — c'est le serveur
// qui republie « toi », comme pour la voix. Sinon un envoi refusé laisserait sur l'écran un
// message que l'agent n'a jamais reçu.
const champ = document.getElementById("saisie");
const btnEnvoyer = document.getElementById("envoyer");
const btnMaintenant = document.getElementById("maintenant");
const composer = document.getElementById("composer");

// Combien d'images sont pretes a partir. Tenu a jour par majJointes(), plus bas.
let imagesPretes = 0;
// Une tâche coupée par le quota attend de repartir. Rien ne tourne, et pourtant ce qu'on
// ajoute doit passer APRÈS elle : le bouton se comporte comme pendant un tour.
let pauseQuota = false;
const tourOccupe = () => debutTravail != null || pauseQuota;
function majEnvoyer() {
  // Le bouton suit le CONTENU du champ, pas l'état de la liaison. Il en dépendait, et Entrée
  // non : deux chemins pour la même intention, avec deux comportements différents — le clavier
  // mettait en file, le bouton refusait. Un bouton grisé alors que la touche marche est un
  // mensonge sur ce qui est possible.
  const vide = champ.value.trim().length === 0 && imagesPretes === 0;
  btnEnvoyer.disabled = vide;
  // Pendant un tour, le bouton principal ne fait plus la même chose — et il le dit.
  //
  // Envoyer pendant qu'un tour tourne n'ouvre pas un nouveau tour : le SDK injecte le texte
  // DANS celui qui travaille. La tâche suivante est donc lue au milieu du plan de la
  // précédente, le bilan parle des deux, et l'effort n'est pas réajusté. C'est utile pour
  // corriger le tir — « non, pas ce fichier » — et c'est rarement ce qu'on veut quand on
  // ajoute une tâche. Le geste sûr prend donc la place du pouce, l'autre se range à côté.
  const occupe = tourOccupe();
  btnEnvoyer.textContent = occupe ? "à la suite" : "envoyer";
  btnEnvoyer.classList.toggle("suite", occupe);
  if (btnMaintenant) btnMaintenant.hidden = !occupe || vide;
  // L'attente se voit, sans empêcher le geste : le message sera mis en file.
  const horsLigne = !socket || socket.readyState !== WebSocket.OPEN;
  btnEnvoyer.classList.toggle("attente", horsLigne && !btnEnvoyer.disabled);
  btnEnvoyer.title = horsLigne
    ? "hors ligne — le message sera envoyé à la reconnexion"
    : pauseQuota
      ? "garder pour après la tâche en pause : elle reprend au retour du quota, puis ceci (Entrée)"
    : occupe
      ? "garder pour la fin du tour, puis partir seul dans un tour neuf (Entrée)"
      : "envoyer (Entrée)";
  majGestes();
}

// --- vider la barre, et revenir en arrière -----------------------------------------------
// Trois boutons dans le coin du champ, dont deux au plus à la fois. Ils rendent au DOIGT
// deux gestes qui n'existaient qu'au clavier : effacer tout (ctrl+A, suppr) et remonter
// l'historique des messages envoyés (flèches haut/bas). Sur un téléphone il fallait poser
// le curseur, sélectionner à la main, effacer — pour la chose qu'on fait le plus souvent
// après une dictée ratée.
//
// Et la croix ne détruit rien : `viderBarre` dépose ce qu'elle efface dans le MÊME
// historique que la flèche remonte. C'est pour ça qu'elle ne demande pas confirmation —
// une confirmation coûterait un geste à chaque fois pour parer un accident rare, là où
// l'annulation ne coûte rien tant qu'on ne s'est pas trompé.
function majGestes() {
  const bVider = document.getElementById("vider-barre");
  const bPrec = document.getElementById("histo-prec");
  const bSuiv = document.getElementById("histo-suiv");
  if (!bVider || !bPrec || !bSuiv) return;
  let dispoPrec = false, navigue = false;
  try {
    // `histo` est déclaré plus bas avec `let` : appelée pendant l'initialisation, cette
    // fonction tomberait sur sa zone morte. Rien à montrer à ce moment-là de toute façon.
    dispoPrec = histo.length > 0 && histoPos + 1 < histo.length;
    navigue = histoPos >= 0;
  } catch (_) {}
  // La croix et « revenir au brouillon » se partagent le même emplacement : ils ne peuvent
  // pas coexister. Tant qu'on remonte l'historique, vider n'a aucun sens — le brouillon est
  // déjà en sécurité — et ce qu'on veut à cet endroit, c'est en redescendre.
  bVider.hidden = champ.value.length === 0 || navigue;
  bSuiv.hidden = !navigue;
  bPrec.hidden = !dispoPrec;
  champ.classList.toggle("a-gestes", bVider.hidden !== bSuiv.hidden && bPrec.hidden);
  champ.classList.toggle("a-gestes-2", !bPrec.hidden);
}

function viderBarre() {
  if (!champ.value) return;
  // Ranger AVANT d'effacer : c'est toute la différence entre un bouton qu'on ose toucher
  // et un bouton qu'on redoute.
  histoAjouter(champ.value.trim());
  champ.value = "";
  barreVide = true;
  // Le même signal que la barre vidée à la main, et il compte : sans lui l'agent croit
  // qu'un texte attend encore une relecture et retient TOUT indéfiniment.
  envoyerCmd({ cmd: "barre_vide" });
  fermerDictee(null);
  majEnvoyer();
  ajusterHauteur();
}
// --- la dictée s'écrit dans la barre ----------------------------------------------------
// Le principe qui évite tous les conflits : on retient le contenu du champ au DÉBUT de
// l'énoncé, et le texte reconnu s'ajoute à cette base. Champ vide, la dictée le remplit ;
// champ déjà rempli d'une correction, elle s'ajoute à la suite. Rien n'est jamais écrasé,
// parce qu'écraser une correction qu'on vient de taper serait la pire des trahisons.
// Trois choses distinctes, et les confondre produisait deux bugs reproduits :
//
// - `brouillon` : ce que TU avais tapé avant de parler. Il doit survivre à l'envoi de la
//   dictée — c'est ton texte, pas celui de la machine.
// - `segments`  : les morceaux déjà finalisés de la dictée EN COURS. Une pause de deux
//   secondes coupe la phrase en deux transcriptions finales, et chacune ne contient que son
//   propre segment. En les remplaçant au lieu de les cumuler, le début disparaissait de la
//   barre.
// - `dicteeOuverte` : y a-t-il une dictée en cours. Sans ce drapeau, une transcription
//   arrivant APRÈS l'envoi du tour — LiveKit le fait, il le journalise même — remettait dans
//   la barre un texte déjà envoyé, qui repartait au message suivant.
let brouillon = null, segments = "", dicteeOuverte = false;

// Une dictée s'ouvre quand tu commences à parler, et pas avant : c'est ce qui délimite un
// énoncé, et donc ce qui permet d'ignorer les transcriptions en retard.
function ouvrirDictee() {
  if (dicteeOuverte) return;
  brouillon = champ.value ? champ.value.trimEnd() + " " : "";
  segments = "";
  dicteeOuverte = true;
}

function poserDictee(texte, definitif) {
  // Rien à écrire hors dictée : une transcription tardive appartient à un tour déjà parti.
  if (!dicteeOuverte) return;
  if (definitif) {
    // Cumulé, pas remplacé : la suite de la phrase s'écrit derrière ce segment.
    segments = (segments + texte).trim() + " ";
    texte = "";
  }
  // Seule la JONCTION est normalisée. Nettoyer tout le champ détruirait la mise en forme
  // d'un brouillon tapé — retours à la ligne compris.
  const suite = segments ? texte.replace(/^\s+/, "") : texte;
  champ.value = (brouillon + segments + suite).trimEnd();
  champ.classList.toggle("dictee", true);
  majEnvoyer();
  // La dictée écrit sans passer par oninput : sans cet appel le champ ne grandirait que
  // quand on tape, c'est-à-dire jamais pendant qu'on parle.
  ajusterHauteur();
}

// La dictée est consommée. `garde` porte le texte à laisser dans la barre — celui que le
// serveur a retenu — ou rien du tout si le tour est parti chez Claude.
function fermerDictee(garde) {
  const debut = brouillon || "";
  champ.value = (garde ? (debut + garde) : debut).trimEnd();
  brouillon = null;
  segments = "";
  dicteeOuverte = false;
  champ.classList.remove("dictee");
  majEnvoyer();
  ajusterHauteur();
}

// Fin de tour en mode envoi direct : le texte est parti chez Claude, la barre se vide.
// Le tour est parti chez Claude : la dictée disparaît de la barre, le brouillon tapé reste.
function viderDictee() {
  // Ne retire QUE la partie dictée, jamais le brouillon tapé : on peut avoir écrit une phrase,
  // parlé ensuite, et le tour vocal parti ne doit pas emporter ce qu'on avait écrit à côté.
  //
  // J'ai voulu vider inconditionnellement, pour empêcher un texte retenu de survivre à un
  // envoi — et ça détruisait ce brouillon. Le vrai correctif est ailleurs, côté agent : la
  // retenue est COLLANTE, donc plus aucun tour vocal ne peut partir tant qu'un texte attend
  // une relecture. Le mauvais scénario ne peut plus se produire, il n'y a rien à rattraper ici.
  if (dicteeOuverte) fermerDictee(null);
  barreVide = !champ.value.trim();
}

// Taper reprend la main. L'événement input ne se déclenche que pour une vraie frappe — une
// valeur posée par le script ne le déclenche pas — donc ceci ne peut venir que de toi, et ce
// que tu écris devient la nouvelle base de la dictée suivante.
champ.oninput = () => {
  // Une note collante (une erreur) a ete lue des qu'on se remet a ecrire.
  if (document.getElementById("note-barre")?.classList.contains("collante")) noteBarre(null);
  // Taper reprend la main : ce que tu écris devient le brouillon, et la dictée en cours est
  // abandonnée. Sans ça, la transcription suivante écraserait ta correction.
  brouillon = null;
  segments = "";
  dicteeOuverte = false;
  champ.classList.remove("dictee");
  // La barre vidée à la main libère la retenue collante. Sans ce signal, l'agent croirait
  // qu'un texte attend encore une relecture et retiendrait TOUT indéfiniment — une
  // amélioration qui se transforme en blocage silencieux est pire que le défaut d'origine.
  // Taper sort de la navigation : ce qu'on modifie devient le brouillon courant, et
  // l'historique n'est jamais réécrit. Sans ça, corriger un message remonté puis redescendre
  // aurait perdu la correction.
  if (histoPos >= 0) { histoPos = -1; noteBarre(null); }
  const videMaintenant = !champ.value.trim();
  if (videMaintenant !== barreVide) {
    barreVide = videMaintenant;
    if (videMaintenant) envoyerCmd({ cmd: "barre_vide" });
  }
  majEnvoyer();
  ajusterHauteur();
};

// --- le champ grandit avec ce qu'on y met ------------------------------------------------
// Sur une seule ligne, une longue dictée sortait du champ : on ne voyait plus ce qui était en
// train d'être reconnu, donc on ne pouvait plus le corriger. Le champ suit maintenant son
// contenu, jusqu'à 40 % de la hauteur de fenêtre — au-delà il défile à l'intérieur, parce
// qu'un champ qui mange l'écran cache le flux qu'on est venu lire.
// Doit suivre la hauteur CSS du champ : les deux se contredisant, le champ oscillait d'un
// pixel a chaque frappe et « une-ligne » clignotait.
const HAUTEUR_MINI = 52;
const barreSaisie = document.getElementById("saisie-barre");
const btnBas = document.getElementById("bas");
const zoneFlux = document.querySelector("main");

function ajusterHauteur() {
  glisserHauteur(champ, tenirHauteur);
  reserverPlace();
}
function tenirHauteur() {
  // « auto » d'abord : sans ça scrollHeight reste bloqué sur la hauteur précédente et le
  // champ ne redescend jamais quand on efface.
  champ.style.height = "auto";
  // 55 % de la hauteur : une longue dictee doit se relire sans naviguer, et c'est ce
  // qu'on fait juste avant d'envoyer. En dessous, le texte defilait hors de vue des trois
  // phrases — or c'est precisement le moment ou l'on veut tout voir d'un coup.
  const plafond = Math.round((window.innerHeight || 800) * 0.55);
  const voulue = Math.min(Math.max(champ.scrollHeight || HAUTEUR_MINI, HAUTEUR_MINI), plafond);
  champ.style.height = voulue + "px";
  // La barre de defilement n'apparait qu'au plafond. Laisser `overflow-y:auto` en
  // permanence affichait une gouttiere des la deuxieme ligne, pour rien.
  champ.style.overflowY = voulue >= plafond ? "auto" : "hidden";
  champ.classList.toggle("une-ligne", voulue <= HAUTEUR_MINI + 2);
}

// La barre est en position fixe : si elle grandit sans que le flux recule, elle recouvre les
// dernières lignes — précisément celles qu'on veut voir en dictant.
function reserverPlace() {
  // La hauteur ou la barre ARRIVE, pas celle ou elle passe : le champ grandit en glissant.
  const enRoute = mouvements.has(champ) ? parseFloat(champ.style.height) - champ.offsetHeight : 0;
  const h = (barreSaisie.offsetHeight || 58) + Math.round(enRoute || 0);
  if (zoneFlux) zoneFlux.style.paddingBottom = (h + 60) + "px";
  if (suivre) allerEnBas();
}

// --- l'historique des messages, aux flèches ---------------------------------------------
// Ce que ça sert : retrouver ce qu'on a écrit. Un message qui n'est pas parti, un envoi qu'on
// veut refaire avec une correction, une phrase perdue par une coupure de liaison — sans
// historique, il faut la retaper de mémoire.
//
// Le comportement copie celui des champs de recherche d'un éditeur, parce qu'il est juste :
//
// - **La flèche ne navigue que si le curseur ne peut pas bouger.** Haut sur la première ligne,
//   bas sur la dernière. Sinon elle déplace le curseur, comme dans n'importe quel champ
//   multiligne. Confondre les deux rendrait la correction d'un long texte insupportable.
// - **Le brouillon en cours est gardé à l'indice -1.** Remonter puis redescendre le rend
//   intact : naviguer ne doit jamais détruire ce qu'on était en train d'écrire.
// - **Taper quoi que ce soit sort de la navigation.** On édite une copie, pas l'historique.
// - **Ça survit au rechargement de la page.** C'est tout l'intérêt quand « il y a eu un bug » :
//   un historique en mémoire disparaîtrait avec le problème qu'il devait réparer.
const HISTO_CLE = "claude-talk:historique";
const HISTO_MAX = 100;
let histo = [], histoPos = -1, histoBrouillon = "";

function histoCharger() {
  try {
    const brut = localStorage.getItem(HISTO_CLE);
    histo = brut ? JSON.parse(brut) : [];
    if (!Array.isArray(histo)) histo = [];
  } catch (_) {
    // Navigation privée, stockage refusé, JSON abîmé : on repart sur rien plutôt que de
    // casser la page pour un confort.
    histo = [];
  }
}
histoCharger();

function histoAjouter(texte) {
  texte = (texte || "").trim();
  if (!texte) return;
  // Le même message deux fois de suite n'occupe qu'une entrée : remonter dix fois le même
  // texte ne rend pas service.
  if (histo[0] === texte) { histoPos = -1; return; }
  histo.unshift(texte);
  if (histo.length > HISTO_MAX) histo.length = HISTO_MAX;
  histoPos = -1;
  histoBrouillon = "";
  rangerHistorique();
}

// Ecrire l'historique, et SURVIVRE a un quota plein.
//
// `localStorage` tient environ cinq megaoctets. Un seul gros message colle — une trace
// d'erreur, un fichier — peut le remplir, et `setItem` leve alors a CHAQUE appel suivant :
// l'historique gelait pour de bon, sans un mot, et remonter ses messages d'avant ne rendait
// plus que du vieux. On raccourcit donc jusqu'a ce que ça rentre, en gardant les plus
// recents — c'est eux qu'on remonte.
function rangerHistorique() {
  let essai = histo;
  for (let i = 0; i < 12; i++) {
    try {
      localStorage.setItem(HISTO_CLE, JSON.stringify(essai));
      histo = essai;
      return true;
    } catch (_) {
      if (essai.length <= 1) break;
      essai = essai.slice(0, Math.max(1, Math.floor(essai.length / 2)));
    }
  }
  // Meme une seule entree ne rentre pas : on renonce a la garder plutot que de laisser
  // l'historique dans un etat a moitie ecrit.
  try { localStorage.removeItem(HISTO_CLE); } catch (_) {}
  return false;
}

// Le curseur peut-il encore monter (ou descendre) dans le champ ? Si oui, la flèche lui
// appartient : c'est ce test qui empêche l'historique de voler la navigation d'un long texte.
function surPremiereLigne() {
  return champ.selectionStart === champ.selectionEnd
    && champ.value.lastIndexOf("\n", Math.max(0, champ.selectionStart - 1)) < 0;
}
function surDerniereLigne() {
  return champ.selectionStart === champ.selectionEnd
    && champ.value.indexOf("\n", champ.selectionStart) < 0;
}

function histoAller(pas) {
  const cible = histoPos + pas;
  if (cible < -1 || cible >= histo.length) return false;
  // Sauver le brouillon AVANT de quitter le présent, une seule fois : le réécrire à chaque
  // pas le remplacerait par une entrée d'historique.
  if (histoPos === -1) histoBrouillon = champ.value;
  histoPos = cible;
  champ.value = cible === -1 ? histoBrouillon : histo[cible];
  // La dictée en cours est abandonnée : on vient de choisir un texte, une transcription qui
  // arriverait derrière n'aurait rien à faire dedans.
  brouillon = null; segments = ""; dicteeOuverte = false;
  champ.classList.remove("dictee");
  ajusterHauteur();
  majEnvoyer();
  // Curseur à la fin : on veut compléter ou corriger la fin, presque jamais le début.
  const n = champ.value.length;
  champ.setSelectionRange(n, n);
  noteBarre(cible === -1 ? null
    : `message ${cible + 1} sur ${histo.length} · ↑↓ pour naviguer, Échap pour revenir`);
  return true;
}

champ.addEventListener("keydown", ev => {
  if (ev.metaKey || ev.ctrlKey || ev.altKey) return;
  if (ev.key === "ArrowUp" && surPremiereLigne()) {
    if (histoAller(+1)) ev.preventDefault();
  } else if (ev.key === "ArrowDown" && surDerniereLigne() && histoPos >= 0) {
    if (histoAller(-1)) ev.preventDefault();
  }
});

// Entrée envoie, Maj+Entrée passe à la ligne. Un textarea insère un retour par défaut et ne
// déclenche pas le submit du formulaire : sans ça, la touche la plus naturelle ne ferait
// plus rien.
champ.addEventListener("keydown", ev => {
  if (ev.key === "Enter" && !ev.shiftKey && !ev.ctrlKey && !ev.metaKey) {
    ev.preventDefault();
    if (composer.requestSubmit) composer.requestSubmit();
    else composer.onsubmit({ preventDefault() {} });
  }
});

addEventListener("resize", () => {
  ajusterHauteur();
  placerPanneau(document.getElementById("choix-moteur"));
  placerPanneau(document.getElementById("choix-conv"));
});
// Échap rend le clavier aux raccourcis, sans envoyer. Attaché ici et pas plus haut : le
// gestionnaire global s'exécute au chargement, et y toucher « champ » avant sa déclaration
// tuait tout le script — page blanche, sans rien dans le flux pour le dire.
champ.addEventListener("keydown", ev => {
  if (ev.key !== "Escape") return;
  // Échap en cours de navigation ramène au brouillon plutôt que de rendre le clavier : on
  // vient de remonter dans l'historique et on veut annuler CE geste, pas quitter le champ.
  // Un second Échap sort, comme avant.
  if (histoPos >= 0) { histoAller(-1 - histoPos); return; }
  noteBarre(null);
  champ.blur();
});

// Les trois gestes du coin, au doigt. `onmousedown` sur la croix et les flèches ferait
// perdre le focus du champ avant le clic sur un téléphone ; on reste sur `click`, et on
// rend le focus après coup pour que le clavier ne se referme pas sous la main.
for (const [id, faire] of [["vider-barre", () => viderBarre()],
                           ["histo-prec", () => histoAller(+1)],
                           ["histo-suiv", () => histoAller(-1)]]) {
  const b = document.getElementById(id);
  if (!b) continue;
  b.addEventListener("click", ev => {
    ev.preventDefault();
    faire();
    majGestes();
  });
}
majGestes();

// --- images jointes ----------------------------------------------------------------------
// Ce qui part n'est pas l'image mais son CHEMIN sur la machine : Claude Code sait lire une
// image a partir d'un chemin, et le flux d'evenements reste du texte.
const jointes = [];   // { chemin, url } — l'url ne sert qu'a la vignette locale
const zoneJointes = document.getElementById("jointes");
const champFichier = document.querySelector("#joindre input");

// Les chemins prets, declares a l'agent. C'est LUI qui les accole a la phrase, et ce
// deplacement est le coeur de la correction : tant que la page seule savait coller les
// chemins, une image ne partait qu'avec un message TAPE. Joindre une capture puis PARLER —
// le geste naturel sur un telephone — envoyait la phrase sans la photo, sans un mot.
// Declare a chaque changement, consomme par l'envoi, quel que soit le canal.
function declarerJointes() {
  // `Set` : deux vignettes peuvent pointer le meme fichier (le serveur rend le meme chemin
  // pour un contenu deja depose), et citer deux fois la meme image la ferait lire en double.
  // Envoye a chaque changement, sans memoire d'un etat precedent : la liaison tombe et se
  // refait, et un cache local finirait par mentir a l'agent sur ce qui attend vraiment.
  envoyerCmd({ cmd: "jointes",
               chemins: [...new Set(jointes.filter(j => j.chemin).map(j => j.chemin))] });
}

function majJointes() {
  imagesPretes = jointes.filter(j => j.chemin).length;
  zoneJointes.hidden = jointes.length === 0;
  // La croix est sur TOUTES les vignettes, y compris celles en echec. Sans elle, une piece
  // ratee ne pouvait plus etre retiree : elle restait collee au composeur, et comme un envoi
  // est desormais refuse tant qu'elle est la, il n'y aurait plus eu de sortie du tout.
  const croix = i => `<button type="button" data-jointe="${i}" title="retirer">&#10005;</button>`;
  zoneJointes.innerHTML = jointes.map((j, i) => j.rate
    ? `<div class="jointe rate">${ech(j.rate)}${croix(i)}</div>`
    : `<div class="jointe${j.chemin ? "" : " envoi"}"><img src="${j.url}" alt="">`
      + `${croix(i)}</div>`).join("");
  zoneJointes.querySelectorAll("[data-jointe]").forEach(b => {
    b.onclick = () => { jointes.splice(Number(b.dataset.jointe), 1); majJointes(); majEnvoyer(); };
  });
  declarerJointes();
  majEnvoyer();
}

// Combien de temps on accorde au depot d'une photo avant de declarer l'envoi perdu.
//
// Le defaut : un `fetch` sans limite n'echoue JAMAIS de lui-meme quand la liaison meurt en
// cours de televersement — il attend le delai du systeme, qui se compte en minutes. Pendant
// ce temps la vignette reste en « envoi », donc le bouton refuse de partir, donc la
// conversation est gelee sans un mot d'explication. Une requete qui ne revient pas doit
// devenir une ERREUR, et une erreur se retire d'un clic.
//
// Le budget suit le poids du fichier plutot que d'etre fixe : le serveur accepte jusqu'a
// 25 Mo, et sur un reseau mobile mediocre une photo de quatre megaoctets prend legitimement
// une demi-minute. Un plafond unique serait soit trop court pour les grosses (on abandonnerait
// un envoi qui marchait), soit trop long pour les petites (on attendrait deux minutes pour
// apprendre que rien ne part). Trente secondes de base, dix de plus par megaoctet, et jamais
// plus de trois minutes.
//
// `let` et non `const`, comme DELAI_SONDE : un test qui devrait attendre trente secondes pour
// verifier l'abandon ne serait jamais ecrit, donc le comportement ne serait jamais verifie.
let IMAGE_DELAI_BASE = 30000;
let IMAGE_DELAI_PAR_MO = 10000;
let IMAGE_DELAI_MAX = 180000;

function delaiImage(octets) {
  return Math.min(IMAGE_DELAI_MAX,
                  IMAGE_DELAI_BASE + IMAGE_DELAI_PAR_MO * ((octets || 0) / 1048576));
}

async function joindre(fichier) {
  const entree = { url: URL.createObjectURL(fichier), chemin: null, rate: null };
  jointes.push(entree);
  majJointes();
  const limite = delaiImage(fichier && fichier.size);
  const abandon = new AbortController();
  // `expire` distingue « c'est nous qui avons coupe » d'un abandon venu d'ailleurs : les deux
  // arrivent en AbortError, et seul le premier merite de nommer le delai.
  let expire = false;
  const minuteur = setTimeout(() => { expire = true; abandon.abort(); }, limite);
  try {
    const corps = new FormData();
    corps.append("image", fichier, fichier.name || "photo.jpg");
    // Relatif au chemin de la page : servie derriere un proxy, une adresse absolue
    // viserait la racine du proxy — le meme piege que pour le WebSocket.
    const r = await fetch(location.pathname.replace(/\/$/, "") + "/image",
                          { method: "POST", body: corps, signal: abandon.signal });
    const d = await r.json().catch(() => ({}));
    if (!r.ok || !d.chemin) throw new Error(d.erreur || `envoi refuse (${r.status})`);
    // Le serveur reconnait un contenu deja depose et rend le meme chemin. Si une autre
    // vignette le porte deja, celle-ci est la MEME photo jointe deux fois : on la retire au
    // lieu d'empiler un doublon, sinon le message citerait deux fois le meme fichier.
    if (d.deja && jointes.some(j => j !== entree && j.chemin === d.chemin)) {
      const i = jointes.indexOf(entree);
      if (i >= 0) jointes.splice(i, 1);
      noteBarre("cette photo était déjà jointe");
      majJointes();
      return;
    }
    entree.chemin = d.chemin;
  } catch (e) {
    entree.rate = expire
      ? `image non envoyee — rien revenu apres ${Math.max(1, Math.round(limite / 1000))} s, reessaie`
      : "image non envoyee — " + ((e && e.message) || e);
  } finally {
    clearTimeout(minuteur);
  }
  majJointes();
}

champFichier.onchange = () => {
  for (const f of champFichier.files) joindre(f);
  champFichier.value = "";   // sans ca, choisir deux fois la meme photo ne declenche rien
};

// Le second argument décide du chemin : `true` met à la suite, `false` injecte dans le tour
// en cours. Non précisé — c'est le cas du submit du navigateur et des deux appels synthétiques
// plus bas — il suit l'état du tour, comme le bouton l'annonce.
composer.onsubmit = (ev, suite) => {
  ev.preventDefault();
  const aLaSuite = suite === undefined ? tourOccupe() : !!suite;
  const prets = jointes.filter(j => j.chemin).length;
  const texte = champ.value.trim();
  // Une photo seule est un message : sans phrase, c'est « regarde ca », et l'agent met les
  // mots. Ce qui compte est qu'on ne sorte pas en silence quand le champ est vide.
  if (!texte && !prets) return;
  // Une image encore en cours d'envoi partirait sans son chemin : on attend le tour suivant
  // plutot que d'envoyer un message qui parle d'une piece absente.
  if (jointes.some(j => !j.chemin && !j.rate)) {
    noteBarre("une image finit de partir…");
    return;
  }
  // Une piece en ECHEC, elle, ne partira jamais. Le message s'en allait quand meme, sans elle
  // et sans un mot : Claude recevait « regarde cette capture » sans capture, et repondait
  // qu'il ne voyait rien — on cherchait alors le defaut chez lui. On refuse plutot, et on
  // nomme la sortie : retirer la vignette par sa croix, ou rejoindre la photo.
  const ratees = jointes.filter(j => j.rate).length;
  if (ratees) {
    noteBarre(ratees === 1
      ? "une image n'est pas partie — retire-la par sa croix, ou joins-la de nouveau : "
        + "sans ça le message parlerait d'une photo que Claude ne verrait pas"
      : `${ratees} images ne sont pas parties — retire-les par leur croix, ou joins-les de `
        + "nouveau : sans ça le message parlerait de photos que Claude ne verrait pas", true);
    return;
  }
  // Plus de test sur l'état de la liaison, et c'était un vrai défaut : la fonction sortait
  // AVANT d'appeler envoyerCmd, qui sait pourtant mettre en file et reconnecter. Liaison
  // coupée, on tapait un message, on faisait Entrée, et il ne se passait rien — sans un mot.
  // Le commentaire de cette ligne disait « jamais perdu » alors que le code le jetait.
  //
  // La liaison tombe pour des raisons banales : l'onglet passe en arrière-plan, le portable
  // se met en veille, l'agent redémarre. C'est exactement là qu'on ne veut pas perdre ce
  // qu'on vient d'écrire.
  histoAjouter(texte);
  const jeton = nouveauJeton();
  enVol.push({ texte, quand: Date.now(), jeton });
  majEnVol();
  const parti = envoyerCmd({ cmd: "texte", texte, jeton, suite: aLaSuite });
  // Une lecture est en cours : le message part mais ne sera traité qu'après. On le garde
  // visible en grisé plutôt que de laisser un vide de plusieurs secondes.
  if (parti && lectureEnCours) {
    enAttenteLecture.push(texte);
    majEnAttente();
  }
  // « relis, puis envoie » restait douze secondes au-dessus d'une barre deja vide.
  noteBarre(null);
  if (!parti) {
    // On le DIT plutôt que de laisser croire à un envoi : le message part à la reconnexion.
    noteBarre("hors ligne — le message part dès que la liaison revient");
  }
  jointes.length = 0;
  majJointes();
  champ.value = "";
  barreVide = true;
  majEnvoyer();
  ajusterHauteur();
  suivre = true;
  allerEnBas(true);
};

// « maintenant » force l'ancien comportement : le texte entre DANS le tour qui travaille.
// C'est le geste du pilotage — « non, pas ce fichier », « ajoute les tests » — et il reste
// à portée, en plus petit, parce qu'il est le plus rare des deux.
if (btnMaintenant) btnMaintenant.onclick = () => composer.onsubmit({ preventDefault() {} }, false);

// --- répondre à une question en la touchant ----------------------------------------------
// Une question d'AskUserQuestion arrive avec ses options et, pour chacune, ce qu'elle
// engage. Tout ça finissait en une phrase dans le flux, et il fallait retaper l'intitulé
// d'une option au clavier — le geste le plus coûteux du téléphone, pour l'information la
// plus facile à rendre tactile.
//
// Ce qu'on répond reste du TEXTE LIBRE côté agent : toucher une option ne fait qu'écrire
// la phrase à notre place. C'est ce qui permet de garder « autre réponse » sans chemin de
// code séparé, et c'est aussi ce qui fait qu'une réponse dictée continue de marcher
// exactement comme avant.
const questionnaire = document.getElementById("questionnaire");
const qEntete = document.getElementById("q-entete");
const qRangEl = document.getElementById("q-rang");
const qLibelle = document.getElementById("q-libelle");
const qOptions = document.getElementById("q-options");
const qPied = document.getElementById("q-pied");
const btnQAutre = document.getElementById("q-autre");
const btnQValider = document.getElementById("q-valider");
const btnQRouvrir = document.getElementById("q-rouvrir");

let questionPosee = null;   // { id, questions: [...] } — la question en attente
let qRang = 0;              // laquelle des questions on remplit
let qReponses = [];         // ce qui est déjà choisi, une entrée par question
let qCoches = [];           // la sélection en cours, quand la question en accepte plusieurs
let qReplie = false;        // replié : on écrit une réponse libre, les choix attendent

// Les options ont voyagé en simples chaînes avant de porter leur description. Une page
// rouverte sur une vieille conversation rejoue ces événements-là : elle doit les afficher,
// pas les perdre.
function qTitre(o) { return typeof o === "string" ? o : ((o && o.titre) || ""); }
function qDetail(o) { return typeof o === "string" ? "" : ((o && o.detail) || ""); }

function ouvrirQuestionnaire(e) {
  const qs = (e.questions || []).filter(q => (q.options || []).length);
  // Une question sans option ne se touche pas : elle se répond en parlant, et un panneau
  // vide ne ferait que couvrir le flux.
  if (!qs.length) { fermerQuestionnaire(); return; }
  // Rouvrir LA MÊME question ne remet pas les compteurs à zéro : l'état est republié à
  // chaque reconnexion, et un téléphone qu'on met dans sa poche en reçoit plusieurs. Sans
  // ce test, deux options cochées sur trois disparaissaient en revenant sur la page.
  if (questionPosee && questionPosee.id === (e.id || "")) { majQuestionnaire(); return; }
  questionPosee = { id: e.id || "", questions: qs };
  qRang = 0; qReponses = []; qCoches = []; qReplie = false;
  majQuestionnaire();
}

function fermerQuestionnaire() {
  questionPosee = null; qRang = 0; qReponses = []; qCoches = []; qReplie = false;
  majQuestionnaire();
}

function majQuestionnaire() {
  if (!questionnaire) return;
  questionnaire.hidden = !questionPosee;
  if (!questionPosee) { qOptions.textContent = ""; return; }
  const q = questionPosee.questions[qRang] || {};
  // Replié, il ne reste que la porte du retour : on est en train d'écrire autre chose.
  btnQRouvrir.hidden = !qReplie;
  qEntete.hidden = qLibelle.hidden = qOptions.hidden = qPied.hidden = qReplie;
  if (qReplie) return;

  qEntete.textContent = q.entete || "Claude te demande";
  // Le rang n'a de sens qu'à plusieurs : « 1 / 1 » est du bruit.
  qRangEl.textContent = questionPosee.questions.length > 1
    ? `${qRang + 1} / ${questionPosee.questions.length}` : "";
  qLibelle.textContent = q.question || "";
  qOptions.textContent = "";
  (q.options || []).forEach(o => {
    const titre = qTitre(o), detail = qDetail(o);
    const b = document.createElement("button");
    b.type = "button";
    b.className = "q-opt" + (qCoches.includes(titre) ? " coche" : "");
    b.setAttribute("data-titre", titre);
    const t = document.createElement("span");
    t.className = "q-titre";
    t.textContent = (q.multi ? (qCoches.includes(titre) ? "☑ " : "☐ ") : "") + titre;
    b.appendChild(t);
    if (detail) {
      const d = document.createElement("span");
      d.className = "q-detail";
      d.textContent = detail;
      b.appendChild(d);
    }
    b.onclick = () => choisirOption(titre);
    qOptions.appendChild(b);
  });
  // Valider n'apparaît que là où il sert : un choix unique part au toucher, sans deuxième
  // geste. Le faire valider aussi doublerait le nombre de touches pour le cas courant.
  btnQValider.hidden = !q.multi;
  btnQValider.disabled = q.multi && qCoches.length === 0;
  btnQValider.textContent = qCoches.length > 1 ? `valider (${qCoches.length})` : "valider";
}

function choisirOption(titre) {
  if (!questionPosee) return;
  const q = questionPosee.questions[qRang] || {};
  if (q.multi) {
    const i = qCoches.indexOf(titre);
    if (i >= 0) qCoches.splice(i, 1); else qCoches.push(titre);
    majQuestionnaire();
    return;
  }
  repondreQuestion([titre]);
}

// Une entrée par question, et on passe à la suivante tant qu'il en reste. Les réponses ne
// partent qu'une fois TOUTES les questions traitées : AskUserQuestion en pose jusqu'à
// quatre d'un coup, et répondre à la première seule laisse Claude redemander le reste.
function repondreQuestion(choix) {
  if (!questionPosee) return;
  qReponses[qRang] = choix;
  if (qRang + 1 < questionPosee.questions.length) {
    qRang++; qCoches = [];
    majQuestionnaire();
    return;
  }
  const texte = composerReponse();
  fermerQuestionnaire();
  envoyerReponseQuestion(texte);
}

function composerReponse() {
  const qs = questionPosee.questions;
  const dit = i => (qReponses[i] || []).join(", ");
  // Une seule question : la réponse est l'intitulé, rien autour. C'est ce que Claude
  // attend, et c'est aussi ce qui se relit le mieux dans le flux.
  if (qs.length === 1) return dit(0);
  return qs.map((q, i) => `${q.entete || q.question} : ${dit(i)}`).join("\n");
}

// Le même chemin qu'un message tapé : la réponse passe par la barre de saisie et par
// `composer.onsubmit`. Pas de commande dédiée — le serveur route déjà toute phrase vers la
// question en attente, et un second chemin aurait sa propre façon de se tromper.
function envoyerReponseQuestion(texte) {
  if (!texte) return;
  champ.value = texte;
  majEnvoyer();
  composer.onsubmit({ preventDefault() {} });
}

if (btnQValider) btnQValider.onclick = () => { if (qCoches.length) repondreQuestion(qCoches.slice()); };
if (btnQAutre) btnQAutre.onclick = () => {
  // On ne REFUSE pas la question : on range les propositions le temps d'écrire. L'attente
  // reste ouverte côté agent, et la phrase tapée la dénouera comme n'importe quelle autre.
  qReplie = true;
  majQuestionnaire();
  champ.focus();
};
if (btnQRouvrir) btnQRouvrir.onclick = () => { qReplie = false; majQuestionnaire(); };

// Le point d'entree unique de tout ce qui arrive du serveur. Nomme, et hors de
// ws.onmessage, pour deux raisons : le routage est la partie la plus facile a casser en
// ajoutant un genre, et un harnais qui appelle `ajouter()` directement ne le traverse pas —
// c'est ainsi qu'un apercu montrait des selecteurs vides en croyant montrer l'application.
function oublierFlux() {
  flux.textContent = "";
  nouveauTour();
  idReponse = null; texteReponse = "";
  lignesVoix.clear();
  lignesRid.clear(); enSuspens = null; ligneLue = null; tourOuvert = false;
  lesActions.clear(); blocsDelegues.clear(); blocOuvert = null; actionsTour = 0;
  majCompteurs();
}
function recevoir(e, etat = false) {
    if (e.genre === "_histoire") {
      // L'état du micro se relit sur TOUTE l'histoire, y compris la partie déjà affichée :
      // c'est une resynchronisation, pas un affichage.
      e.evenements.forEach(ev => {
        if (ev.genre === "micro") { microActif = ev.actif; microVu = true; }
      });
      majMicro();
      enRejeu = true;
      try { e.evenements.filter(ev => !dejaVu(ev)).forEach(ajouter); }
      finally { enRejeu = false; }
      cloreDelegues();
      return;
    }
    if (etat) {
      // Un état rejoué à la connexion ne passe PAS par le compteur monotone. Le serveur
      // renvoie l'état dans l'ordre de son dictionnaire, pas dans l'ordre des numéros : le
      // quota (n° 116) arrivait avant les modèles (n° 9), pris alors pour du déjà-vu — comme
      // les efforts, les délais, et tout l'historique derrière. Listes vides et page muette
      // pour toute page ouverte après les premières minutes de session.
      if (typeof e.n === "number") {
        if (etatsRejoues.has(e.n)) return;
        if (ETATS_EN_LIGNE.has(e.genre) && e.n <= vuJusqua) return;   // déjà dans le flux
        etatsRejoues.add(e.n);
      }
    } else if (dejaVu(e)) return;
    if (e.genre === "erreur" && !enRejeu) {
      // Le serveur nomme le message qui a echoue quand il le connait : on le rend, avec la
      // raison. Une erreur sans rapport (un quota de transcription, par exemple) ne rend
      // rien, mais se lit quand meme dans la barre — le flux, on ne le regarde pas toujours.
      const i = e.commande === "texte"
        ? (e.message ? enVol.findIndex(m => m.texte === e.message) : (enVol.length ? 0 : -1))
        : -1;
      if (i >= 0) rendreMessage(i, e.texte); else noteBarre(e.texte, true);
    }
    // Le questionnaire suit l'ÉTAT d'attente, pas la ligne de flux : c'est l'état qui est
    // rejoué à la reconnexion et qui survit au relancement, donc c'est lui qui sait encore,
    // dix minutes plus tard, qu'une question attend quelqu'un. On ne sort pas : la ligne a
    // sa place dans le flux comme avant.
    if (e.genre === "attente_reponse" && !enRejeu) {
      if (e.actif) ouvrirQuestionnaire(e);
      else if (!questionPosee || questionPosee.id === (e.id || "")) fermerQuestionnaire();
    }
    // Une proposition notee ou soldee ne fait PAS une ligne de flux : ce serait une ligne
    // de plus dans le fil qu'on ne lit pas, pour annoncer une chose faite exactement pour
    // ne plus dependre de ce fil. Seule la pastille bouge.
    if (e.genre === "propositions") { chargerProps(); return; }
    if (e.genre === "modeles") { remplirModeles(e.liste || [], e.actuel, e.defaut); return; }
    if (e.genre === "efforts") { remplirEfforts(e.liste || [], e.actuel, e.defaut); return; }
    // Plus rien ne part tout seul : le delai d'envoi et le mode « retenir » ne pilotent
    // plus rien ici. Ils arrivent encore — une session ouverte avant cette version les
    // publie — et on les avale sans bruit plutot que de les laisser tomber dans le flux.
    if (e.genre === "delais" || e.genre === "delai") return;
    // La mesure de fenêtre arrive une seconde après le bilan du tour : elle complète la
    // ligne existante au lieu d'en créer une seconde, sinon un tour laisserait deux traces
    // pour un seul événement.
    if (e.genre === "tour_quota") { completerTour(e); return; }
    if (e.genre === "moteurs_stt") {
      inventaireMoteurs = e.liste || [];
      chaineMoteurs = e.chaine || [];
      moteurImpose = !!e.impose;
      const tete = inventaireMoteurs.find(m => m.cle === e.actif);
      if (e.direct != null) sttDirect = !!e.direct;
      majMoteur(tete ? tete.libelle : e.actif, false);
      majResteMoteur();
      const b = document.getElementById("choix-moteur");
      if (b && !b.hidden) dessinerChoix();
      return;
    }
    if (e.genre === "vider") {
      // Changer de conversation ne doit pas empiler deux conversations dans le même flux :
      // on ne saurait plus laquelle on lit, et les compteurs additionneraient les deux.
      // Le rejeu de la nouvelle arrive juste après.
      oublierFlux();
      // Et tout ce qui se lisait. Le haut-parleur de la barre lit `texteReponse`, qui n'est
      // reecrit que par un debrief parle NEUF : une conversation reprise n'en produit aucun
      // avant le tour suivant, et le bouton lisait donc la derniere reponse de celle qu'on
      // venait de quitter.
      deposerLecture();
      // L'agent vide sa file en changeant de conversation — il le republie, mais le bandeau
      // ne doit pas survivre une seconde de plus à la conversation qui le portait.
      file = []; fileBlocage = ""; majFile();
      // La barre aussi, et sans condition : ce qu'elle porte appartient à la conversation
      // qu'on quitte. Le garder l'enverrait à la suivante, qui n'a rien demandé — c'est la
      // même famille de bug que le texte déjà envoyé qui réapparaît.
      viderDictee();
      champ.value = "";
      ajusterHauteur();
      majEnvoyer();
      barreVide = true;
      noteBarre(null);
      return;
    }
    if (e.genre === "conversations") {
      convs = e.liste || [];
      convCourante = e.courante || null;
      convDossier = e.dossier || "";
      majConvs();
      const b = document.getElementById("choix-conv");
      if (b && !b.hidden) dessinerConvs();
      return;
    }
    if (e.genre === "consommation") {
      consoMoteurs = e.moteurs || [];
      majResteMoteur();
      const b = document.getElementById("choix-moteur");
      if (b && !b.hidden) dessinerChoix();
      return;
    }
    if (e.genre === "moteur_actif") {
      majMoteur(e.libelle, (e.tombes || []).length > 0);
      return;
    }
    if (e.genre === "fond") {
      // Remplacement complet, jamais d'ajout : le serveur envoie la liste entiere a chaque
      // changement, donc une tache disparue disparait ici sans qu'on ait a la retirer.
      // Le panneau s'ouvre de lui-meme quand le fond passe de RIEN a quelque chose. La
      // pastille seule dit QUE ca tourne, et il faut la toucher pour savoir QUOI — or on ne
      // touche pas ce qu'on n'a pas remarque, et « je lance la revue, je te previens »
      // suivi d'une pastille muette est exactement la situation ou l'on ne sait pas ce qui
      // se passe. Ferme a la main, il reste ferme tant que ce lot-la tourne : la liste
      // entiere revient a chaque agent qui avance, et un panneau qui se rouvre toutes les
      // deux secondes est pire que pas de panneau du tout.
      const avant = tachesFond.length;
      tachesFond = e.taches || [];
      if (!avant && tachesFond.length) fondOuvert = true;
      majActivite();
      return;
    }
    if (e.genre === "agents") {
      // Liste entiere a chaque changement, comme « fond » : un agent qui a fini disparait
      // sans qu'on ait a le retirer, et une page rechargee repart de l'etat vrai.
      agentsEnCours = e.liste || [];
      for (const id of [...agentsDeplies]) {
        if (!agentsEnCours.some(a => a.id === id)) agentsDeplies.delete(id);
      }
      cloreDelegues();
      majActivite();
      return;
    }
    if (e.genre === "transcrit") {
      if (e.actif) {
        if (e.direct != null) sttDirect = !!e.direct;
        // On réutilise la clé « stt » du cycle de vie : la pastille existe déjà, elle
        // n'attendait qu'un signal qu'un moteur batch ne donne jamais.
        if (!encours.has("stt")) marquer("stt", document.createElement("span"));
        battre("stt");
      } else {
        clearTimeout(echeances.stt);
        resoudre("stt", "ok");
      }
      return;
    }
    if (e.genre === "pupitre") { majPupitre(e); return; }
    // Le texte est complet, mais la voix le lit encore : on rearme le garde-fou plutot
    // que d'eteindre l'indicateur, sinon « parole » s'eteindrait en pleine phrase.
    // La fin de la reponse vide le tampon : la derniere phrase n'a pas toujours de point,
    // et sans ce coup de balai elle resterait a attendre une suite qui ne vient jamais.
    if (e.genre === "parole_fin") {
      battre("voix");
      // AVANT d'outiller : outillerParole se retire tout de suite quand c'est le PC qui
      // lit, et la marque d'attente, elle, doit se poser dans les deux cas — c'est meme
      // sur le telephone, ou on ecoute sans lire, qu'elle sert le plus.
      marquerAttente(e);
      outillerParole(e);
      return;
    }
    if (e.genre === "ecoutee") { appliquerEcoutees(e.ids); return; }
    if (e.genre === "lecture") {
      lectureEnCours = e.actif ? e.id : null;
      majBoutonsLecture();
      // Le PC vient de la dire a voix haute, jusqu'au bout, a quelqu'un assis devant. Vu
      // d'un telephone, ça ne prouve rien : le PC parle peut-etre dans une piece vide.
      if (!e.actif && e.entendue && !etat && !enRejeu && !lireDeCeCote()
          && document.visibilityState === "visible") marquerLue(lignesVoix.get(e.id));
      // Filet de sécurité : si la lecture s'arrête et que le message n'a toujours pas été
      // pris en compte dix secondes plus tard, quelque chose s'est mal passé. Mieux vaut
      // effacer l'attente que la laisser affichée pour toujours — une indication fausse est
      // pire qu'une absence d'indication.
      if (!lectureEnCours && enAttenteLecture.length) {
        setTimeout(() => {
          if (!lectureEnCours && enAttenteLecture.length) {
            enAttenteLecture = [];
            majEnAttente();
          }
        }, 10000);
      }
      return;
    }
    if (e.genre === "micro") {
      // Le même son que pour le micro du téléphone, pour le micro du PC — c'est le même
      // fait : on est écouté, ou on ne l'est plus. Il vient de la réponse du SERVEUR, donc
      // d'un état confirmé, jamais d'un clic.
      //
      // Trois conditions, et chacune évite un son faux. Un vrai CHANGEMENT, sinon une
      // resynchronisation anodine sonnerait pour rien. Pas pendant un rejeu ni dans un état
      // renvoyé à la connexion : ouvrir la page déclencherait sinon une rafale de bips pour
      // des ouvertures de micro vieilles de deux jours. Et le silence au tout premier état,
      // puisque `microActif` vaut encore sa valeur de départ et qu'on ne compare à rien.
      if (!etat && !enRejeu && microVu && e.actif !== microActif) sonMicro(!!e.actif);
      microVu = true;
      microActif = e.actif;
      // Le micro change d'état : l'énoncé en cours n'en est plus un. Sans cette remise à
      // zéro, couper le micro en pleine parole laissait les ondes s'animer indéfiniment
      // alors que plus rien n'était entendu — une confirmation FAUSSE d'être écouté, donc
      // exactement le défaut que cet indicateur est censé éviter.
      paroleDetectee = false;
      if (microBas) microBas.classList.remove("attente");  // le serveur a repondu
      majMicro();
    }
    if (e.genre === "file") {
      file = e.messages || [];
      fileBlocage = e.blocage || "";
      majFile();
      return;
    }
    if (e.genre === "attente_quota") {
      // L'heure passee sans reprise, plus rien ne retient un message : il part tout de suite.
      pauseQuota = !!e.actif && !e.manquee;
      majEnvoyer();
    }
    if (e.genre === "reprise_choix") {
      repriseAuto = { active: e.active !== false, ici: e.ici !== false,
                      generale: e.generale !== false };
      majReprise();
      return;
    }
    if (e.genre === "maj") {
      majVoulue = !!e.voulue;
      suivreMaj(e, etat);
      majDeploiement(deploie);
      return;
    }
    if (e.genre === "travail") {
      // Un tour qui s'ouvre repart a zero : le compteur du tour precedent n'a plus cours, et
      // « reçu » doit redevenir faux, sinon le tour suivant naitrait deja confirme.
      if (e.actif && debutTravail == null) {
        recuParClaude = false;
        // Un tour reparti tout seul — une tache de fond qui se termine et redonne la parole
        // au modele — ne passe par aucun « toi ». Sans cette remise a zero, sa premiere
        // ligne ecrite masquait le bouton « écouter » du tour precedent et lisait les deux
        // reponses collees. L'ouverture du travail, elle, est emise dans tous les cas.
        nouveauTour(true);
      }
      if (!etat) tourOuvert = !!e.actif;
      if (!e.actif) { toutClore("travail terminé"); cloreBloc(); }
      debutTravail = e.actif ? Date.now() : null;
      if (e.actif && !minuteur) minuteur = setInterval(majTravail, 1000);
      majTravail();
      // Le bouton d'envoi change de sens avec l'état du tour : sans cet appel il garderait
      // « à la suite » après la fin du tour, et mettrait en file ce qui pouvait partir.
      majEnvoyer();
      return;
    }
    if (e.genre === "partiel") {
      // `final` doit être transmis : une transcription finale ne remplace pas la précédente,
      // elle s'ajoute derrière. Le passer en dur à `false` faisait disparaître le début de
      // toute phrase coupée par une pause — et une pause de deux secondes suffit.
      poserDictee(e.texte || "", !!e.final);
      ajouter(e);
      return;
    }
    // Déposé pour relecture : la dictée devient définitive dans la barre, à toi de jouer.
    if (e.genre === "dictee") {
      // Pendant le rejeu de l'historique, on ignore : la dictee qui compte est arrivee
      // juste avant, comme etat, et c'est elle qui fait foi. Les copies dans l'historique
      // sont le passe — souvent deja envoye.
      if (enRejeu) { ajouter(e); return; }
      // Le texte du serveur est le texte CONSOLIDÉ du tour : il fait autorité sur les
      // segments accumulés côté page, qui peuvent avoir manqué un morceau.
      fermerDictee(e.texte || "");
      champ.focus();
      // Un mot sous la barre, au moment exact où le texte s'y dépose : c'est là que le regard
      // est. Le trouver dans le flux quinze lignes plus haut ne sert à rien.
      noteBarre({
        attente: "ajouté à ce qui attendait déjà — relis, puis envoie",
      }[e.raison] || "relis, puis envoie");
      ajouter(e);            // et une ligne, sinon rien ne dit qu'on a parlé pour rien
      return;
    }
    // Parti chez Claude : la barre n'a plus à porter le texte.
    // La ligne « toi » signifie « pris en compte » : c'est le seul signal qui l'atteste, et
    // donc le seul moment ou l'attente cesse d'etre vraie. La retirer sur « fin de lecture »
    // serait faux — le tour n'est pas encore passe par llm_node a cet instant.
    if (e.genre === "toi" && enAttenteLecture.length) {
      // Sur correspondance SEULEMENT : un « toi » etranger a la file — une dictee, qui ne
      // passe pas par la retenue — en retirait la plus ancienne entree. Le message tape
      // disparaissait de l'indicateur sans avoir ete pris en compte. Le filet de dix
      // secondes nettoie ce qui resterait.
      const i = enAttenteLecture.indexOf((e.texte || "").trim());
      if (i >= 0) enAttenteLecture.splice(i, 1);
      majEnAttente();
    }
    if (e.genre === "toi" && !e.tape) {
      // Une dictée prise en compte entre aussi dans l'historique : « les dernières choses que
      // j'ai écrit » et « ce que j'ai dit » sont la même liste à l'usage — on remonte pour
      // renvoyer une phrase, sans se souvenir par quel canal elle est passée.
      histoAjouter(e.texte || "");
      viderDictee();
      noteBarre(null);
    }
    // `recu` est le premier signe que l'API a
    // repondu : c'est LA reponse a « est-ce que mon message est arrive ? ».
    if (e.genre === "jetons") {
      if (e.recu) recuParClaude = true;
      majMesureCogitation();
      return;
    }
    if (e.genre === "retenir") return;
    if (e.genre === "ecoute") {
      // `parle` marque le DÉBUT de la parole : c'est là qu'une nouvelle dictée s'ouvre, et
      // nulle part ailleurs. Ce repère est ce qui permet d'ignorer une transcription en
      // retard, qui appartient au tour précédent.
      if (e.parle) { ouvrirDictee(); noteBarre(null); }
      // `parle` marque le début de la parole, `actif` le début du silence : les deux bornes
      // du même énoncé. L'animation suit donc exactement ce que le VAD entend.
      if (e.parle) { paroleDetectee = true; majMicro(); }
      else if (e.actif) { paroleDetectee = false; majMicro(); }
      return;
    }
    if (e.genre === "quota") {
      quota = e.fenetres || []; quotaReleve = e.releve || null; majCompteurs(); return;
    }
    if (e.genre === "etat") {
      // On garde la VALEUR, et on laisse peindre celui dont c'est le travail. L'infobulle
      // suit au passage, sinon le motif de la DERNIERE coupure resterait affiche sur une
      // liaison redevenue saine — on lisait « coupure réseau » en survolant une pastille
      // parfaitement verte.
      etatRecu = true; etatAgent = e.vers;
      peindreEtatAgent();
      if (e.vers !== "speaking") resoudre("voix", "ok");
      return;
    }
    ajouter(e);
}

// --- qui transcrit, en ce moment -------------------------------------------------------
// C'est la première question qu'on se pose quand une transcription est mauvaise, et la
// réponse n'était nulle part. La pastille dit le moteur actif ; la liste dit ce que chaque
// palier gratuit donne, sans quoi choisir revient à tirer au sort.
const pastilleMoteur = document.getElementById("moteur");
let inventaireMoteurs = [], chaineMoteurs = [], moteurImpose = false;

function majMoteur(actif, replie) {
  if (!actif) { pastilleMoteur.className = ""; return; }
  pastilleMoteur.className = "montre" + (replie ? " replie" : "");
  pastilleMoteur.textContent = actif;
  // « sans direct » se lit d'un coup d'œil : c'est ce qui explique qu'aucun texte ne
  // s'écrive pendant qu'on parle.
  pastilleMoteur.textContent = actif + (sttDirect ? "" : " · sans direct");
  pastilleMoteur.title = (replie
    ? actif + " — repli : le moteur de tête ne répond plus"
    : actif + " — moteur de reconnaissance")
    + (sttDirect ? "" : " · ne transcrit qu'à la fin de la phrase : rien ne s'écrit "
                        + "pendant que tu parles, le texte arrive d'un coup dans la barre")
    + " (clic pour choisir)";
}

// Mettre un moteur en tête sans jeter les autres : le reste garde son ordre derrière. Une
// fonction nommée plutôt qu'une ligne dans un gestionnaire de clic — c'est la seule vraie
// règle de cet écran, et elle mérite d'être vérifiable.
let consoMoteurs = [];

// « 2 h 04 », « 37 min » — jamais « 7440 ». La meme regle que cote Python (consommation.duree),
// volontairement dupliquee : le tableau doit rester lisible meme sur un etat rejoue d'une
// version anterieure, sans dependre d'un champ pre-formate qui pourrait manquer.
function dureeCourte(s) {
  if (s == null) return "—";
  s = Math.floor(s);
  if (s >= 3600) return Math.floor(s / 3600) + " h " + String(Math.floor((s % 3600) / 60)).padStart(2, "0");
  if (s >= 60) return Math.floor(s / 60) + " min";
  return s + " s";
}

// Ce que la pastille dit au survol : le moteur en tête et ce qu'il lui reste. Sans ouvrir le
// panneau, c'est la seule occasion de voir venir un quota qui se vide.
function majResteMoteur() {
  const tete = consoMoteurs.find(m => m.cle === (chaineMoteurs[0] || ""));
  if (!tete) return;
  const reste = tete.epuise ? "palier épuisé (constaté)"
    : tete.palier_s
      ? dureeCourte(tete.consomme_s) + " utilisées sur " + dureeCourte(tete.palier_s)
        + " · il reste ~" + dureeCourte(tete.reste_s)
      : tete.gratuit;
  pastilleMoteur.title = tete.libelle + " — " + reste
    + "\nMesuré micro ouvert, réactualisé toutes les 20 s pendant que tu parles."
    + "\nEstimation locale. Cliquer pour tout voir.";
}

function ordreAvecTete(tete) {
  if (!tete) return "";
  const suite = chaineMoteurs.filter(c => c !== tete);
  return [tete, ...suite].join(",");
}

// Un panneau ancré à droite de son bouton sort par la gauche quand le bouton s'est déplacé —
// et il se déplace, parce que le titre de la conversation courante est généré par un modèle et
// que sa longueur pousse tout l'en-tête. Le CSS ne peut pas connaître la place disponible : on
// la mesure à l'ouverture. Mesuré : le panneau des moteurs sortait de 47 px en fenêtre de
// 860 px, donc une partie de la liste était inatteignable.
function placerPanneau(el) {
  if (!el || el.hidden) return;
  el.style.maxWidth = "";
  const r = el.getBoundingClientRect();
  const place = r.right - 12;                 // du bord gauche de l'écran au bord droit du panneau
  if (r.width > place) el.style.maxWidth = Math.max(240, place) + "px";
}

function dessinerChoix() {
  const b = document.getElementById("choix-moteur");
  const lignes = inventaireMoteurs.map(m => {
    const rang = m.rang == null ? "" : String(m.rang + 1);
    const etat = m.dispo
      ? (m.rang == null ? "hors chaîne" : "rang " + rang)
      : "pas de clé";
    const c = consoMoteurs.find(x => x.cle === m.cle) || {};
    // La jauge n'apparait que s'il y a un palier a jauger : une barre vide sur « illimite »
    // laisserait croire a un quota qui n'existe pas.
    const part = c.epuise ? 1 : (c.part || 0);
    const classe = c.epuise || part >= 1 ? " vide" : part >= 0.8 ? " tendu" : "";
    const jauge = c.palier_s
      ? `<div class="jauge${classe}"><i style="width:${Math.round(part * 100)}%"></i></div>` : "";
    // Le CONSOMMÉ en évidence, le restant en second. C'était l'inverse, et sur un palier de
    // 330 h une minute d'usage était invisible : on lisait « il reste 329 h 59 » après avoir
    // parlé, et on concluait à un compteur cassé. Le chiffre qu'on vient vérifier est ce qu'on
    // a dépensé, pas ce qui reste — surtout quand ce qui reste se compte en centaines d'heures.
    const vif = c.en_cours_s > 0 ? ` <span class="vif">· en cours</span>` : "";
    const reste = c.epuise
      ? `<span class="vide">épuisé</span><br>constaté`
      : c.palier_s
        ? `<b>${ech(dureeCourte(c.consomme_s))}</b>${vif}<br>`
          + `reste ${ech(dureeCourte(c.reste_s))}`
        : c.consomme_s ? `<b>${ech(dureeCourte(c.consomme_s))}</b>${vif}<br>utilisé` : `illimité`;
    return `<div class="m${m.dispo ? "" : " absent"}">`
      + `<span class="rang">${ech(rang)}</span>`
      + `<span><span class="nom">${ech(m.libelle)}</span> — `
      + `<span class="quoi">${ech(m.gratuit)}`
      + (m.streaming ? "" : " · sans streaming")
      + (m.note ? " · " + ech(m.note) : "") + `</span>`
      + (c.motif ? `<br><span class="quoi">refus : ${ech(String(c.motif).slice(0, 110))}</span>` : "")
      + jauge + `</span>`
      + `<span class="reste">${m.dispo ? reste : ech(etat)}</span></div>`;
  }).join("");
  const dispo = inventaireMoteurs.filter(m => m.dispo).map(m => m.cle);
  b.innerHTML = lignes + `<div class="pied">`
    + `<b>Ordre par défaut</b> : les quotas mensuels d'abord — ils reviennent, autant les `
    + `dépenser — puis les crédits uniques, puis le local, illimité mais lent.<br>`
    + `<b>Les restes sont une estimation locale</b> : on compte le temps micro ouvert sur `
    + `cette machine, depuis l'installation du compteur. Ce qui a été consommé ailleurs, ou `
    + `avant, n'y est pas. « épuisé — constaté » est en revanche un fait : le fournisseur a `
    + `refusé pour cause de quota.<br>`
    + (moteurImpose
        ? `<b>VOIX_STT est posé dans l'environnement</b> : il gagne sur tout choix fait ici.`
        : `<b>Choisir ici</b> vaut pour le prochain lancement : le moteur ne peut pas changer `
          + `en cours de session.`)
    + `<div class="tout-rien" style="margin-top:8px">`
    + `<button type="button" id="moteur-defaut">ordre par défaut</button>`
    + dispo.map(c => `<button type="button" data-tete="${ech(c)}">`
        + `${ech((inventaireMoteurs.find(m => m.cle === c) || {}).libelle)} en tête</button>`).join("")
    + `</div></div>`;

  b.querySelector("#moteur-defaut").onclick = () => envoyerCmd({ cmd: "moteur_stt", ordre: "" });
  for (const bouton of [...b.querySelectorAll("[data-tete]")]) {
    bouton.onclick = () => envoyerCmd({
      cmd: "moteur_stt", ordre: ordreAvecTete(bouton.getAttribute("data-tete")) });
  }
}

// --- les conversations de ce dossier ----------------------------------------------------
// Le défaut qu'on corrige : « vv » ouvrait une conversation neuve à chaque lancement, et la
// liste comptait les LANCEMENTS. Sur cette machine, 23 lignes pour 5 conversations réelles —
// d'où l'impression que les conversations se multiplient et qu'on perd le contexte. Ici une
// ligne = une conversation, et on la reconnaît à ce qu'on y a dit en dernier : entre quatre
// conversations sur le même projet, « 22:49 » et « 22:55 » ne distinguent rien.
let convs = [], convCourante = null, convDossier = "";
const btnConvs = document.getElementById("convs");
const ou = document.getElementById("ou");

function ilYA(iso) {
  if (!iso) return "";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 90) return "à l'instant";
  if (s < 5400) return "il y a " + Math.round(s / 60) + " min";
  if (s < 172800) return "il y a " + Math.round(s / 3600) + " h";
  return "il y a " + Math.round(s / 86400) + " j";
}

function majConvs() {
  const vraies = convs.filter(c => c.session_id && c.tours);
  const c = vraies.find(x => x.session_id === convCourante);
  // Le nom de la conversation courante d'abord, le compte ensuite : ce qu'on veut savoir d'un
  // coup d'oeil est « où suis-je », pas « combien y en a-t-il ».
  const nom = c ? (c.titre || c.projet || "sans nom") : "nouvelle conversation";
  // Combien d'autres conversations attendent une reponse. Dans le bouton, parce que c'est
  // la seule information de la liste qui merite qu'on OUVRE la liste : le reste attend
  // simplement qu'on y revienne, celles-ci attendent quelque chose de precis.
  const dus = vraies.filter(x => (x.attend || "").trim() && x.session_id !== convCourante);
  btnConvs.innerHTML = `<span class="rond"></span><b>${ech(nom)}</b>`
    + (vraies.length > 1 ? ` <span>+${vraies.length - 1}</span>` : "")
    + (dus.length ? ` <span class="att">${dus.length} ↩</span>` : "");
  // Le PROJET, et lui seul. Le sujet y a figure un temps — « claude-talk · bouton suivre » —
  // et l'usage a tranche : ce qu'on cherche en levant les yeux, c'est dans quelle
  // conversation on se trouve, pas de quoi elle parle. Ça, on le lit dans le flux, qui est
  // juste en dessous. Le sujet prenait la place d'une information qu'on ne demandait pas, et
  // il la prenait sur un ecran de telephone. Il reste dans l'infobulle et dans la liste des
  // conversations, ou il sert a choisir entre plusieurs.
  const dossier = (c && c.projet) || convDossier || "";
  ou.textContent = String(dossier).replace(/\/+$/, "").split("/").pop() || nom;
  ou.hidden = false;
  ou.title = nom;
  btnConvs.title = (c
    ? `${c.titre ? c.titre + " · " : ""}${c.projet} — ${c.tours} tours`
      + `\nCliquer pour en reprendre une autre, ou en ouvrir une neuve.`
    : "conversation neuve — cliquer pour en reprendre une, ou en ouvrir une autre")
    + (dus.length ? `\n${dus.length} autre(s) conversation(s) attendent ta réponse.` : "");
}

function dessinerConvs() {
  const b = document.getElementById("choix-conv");
  // Une conversation sans identifiant de session n'est pas reprenable : Claude Code n'en a
  // gardé aucune trace. L'afficher comme cliquable promettrait une reprise qui repartirait
  // de zéro — précisément le silence qu'on cherche à supprimer.
  const utiles = convs.filter(c => c.session_id && c.tours);
  const perdues = convs.length - utiles.length;

  // En HAUT, et toujours present — meme quand la liste est vide. C'est une action, pas une
  // entree de liste : la meler aux conversations existantes ferait cliquer dessus par erreur.
  let html = `<button type="button" class="c neuve" data-neuve="1">`
    + `<span class="haut"><span class="nom"><span class="plus">+</span> nouvelle conversation`
    + `</span></span>`
    + `<div class="dit">Repart d'un contexte vide, pour un autre sujet. `
    + `Les conversations en cours sont conservées et restent reprenables.</div></button>`;
  let section = null;
  for (const c of utiles) {
    const titre = c.ici ? "ce dossier" : (c.sous ? "sous-dossiers" : "ailleurs");
    if (titre !== section) { section = titre; html += `<div class="titre">${ech(titre)}</div>`; }
    const active = c.session_id === convCourante;
    const morte = c.etat === "en cours" && !active;   // tenue par un autre agent
    // La pastille dit l'état d'un coup d'œil, et son titre le dit en toutes lettres : une
    // icône qu'il faut deviner ne vaut pas mieux qu'une absence d'icône.
    const et = active ? ["vit", "celle que tu utilises en ce moment"]
      : morte ? ["prise", "ouverte dans une autre fenêtre — on ne peut pas y être à deux"]
      : c.etat === "interrompue" ? ["coupee", "interrompue — l'agent s'est arrêté sans se fermer"]
      : ["close", "fermée proprement, prête à reprendre"];
    // Ce qu'on vient chercher dans cette liste n'est pas seulement « laquelle », c'est
    // « laquelle est restee en plan ». Une conversation qui attend simplement un nouveau
    // sujet peut dormir un mois sans dommage ; une conversation arretee sur une question
    // est un travail suspendu, et rien ne le disait.
    const attend = (c.attend || "").trim();
    html += `<button type="button" class="c${active ? " active" : ""}${morte ? " morte" : ""}`
      + `${attend ? " attend" : ""}" `
      + `data-sid="${ech(c.session_id)}"${morte ? " disabled" : ""} `
      + `title="${ech(attend ? "elle attend ta réponse : " + attend : et[1])}">`
      + `<span class="haut"><span class="nom">`
      + `<span class="etat ${et[0]}"></span>${ech(c.titre || c.projet || "?")}`
      + (attend ? ` <span class="att">· attend ta réponse</span>` : "")
      + (active ? ` <span class="ici">· en cours</span>` : "")
      + (morte ? ` <span class="ici">· ouverte ailleurs</span>` : "")
      + `</span><span class="quand">${ech(ilYA(c.maj))}</span></span>`
      + `<div class="dit">${ech(c.apercu || "(rien n'y a encore été dit)")}</div>`
      + `<div class="meta">`
      + (c.titre ? `${ech(c.projet || "?")} · ` : "")
      + `${c.tours} tour${c.tours > 1 ? "s" : ""}`
      + (c.reprises > 1 ? `<span class="repr">↻ ${c.reprises}</span>` : "")
      + (c.sous ? ` · ./${ech(c.sous)}` : "") + `</div></button>`;
  }
  if (!utiles.length) {
    html += `<div class="pied">Aucune autre conversation dans ce dossier — celle-ci `
      + `apparaîtra ici dès son premier échange.</div>`;
    b.innerHTML = html;
    brancherChoixConv(b);
    return;
  }
  html += `<div class="pied">`
    + `Reprendre garde <b>tout le contexte</b> : Claude Code relit sa session sur disque, `
    + `ce n'est pas un résumé.<br>`
    + `<b>↻</b> = nombre de fois où la conversation a été reprise. Une conversation reste `
    + `<b>une seule</b> conversation, même relancée dix fois.<br>`
    + `« vv » reprend la dernière d'ici tout seul ; « vvneuf » en ouvre une neuve.`
    + (perdues ? `<br>${perdues} lancement(s) sans session enregistrée — rien à y reprendre.` : "")
    + `</div>`;
  b.innerHTML = html;
  brancherChoixConv(b);
}

// Les gestionnaires, en un seul endroit : le panneau se redessine dans deux branches (liste
// vide ou non) et brancher deux fois laissait la version vide sans aucun clic actif.
function brancherChoixConv(b) {
  for (const bouton of [...b.querySelectorAll("[data-sid]")]) {
    bouton.onclick = () => {
      envoyerCmd({ cmd: "reprendre", session_id: bouton.getAttribute("data-sid") });
      b.hidden = true;
    };
  }
  for (const bouton of [...b.querySelectorAll("[data-neuve]")]) {
    bouton.onclick = () => {
      envoyerCmd({ cmd: "nouvelle_conversation" });
      b.hidden = true;
    };
  }
}

btnConvs.onclick = ev => {
  ev.stopPropagation();
  const b = document.getElementById("choix-conv");
  b.hidden = !b.hidden;
  // Rafraîchi à l'ouverture plutôt qu'en continu : la liste ne bouge qu'entre deux
  // lancements, et relire l'index chaque seconde pour rien serait du travail pur.
  if (!b.hidden) { envoyerCmd({ cmd: "conversations" }); dessinerConvs(); placerPanneau(b); }
};
addEventListener("click", ev => {
  const b = document.getElementById("choix-conv");
  if (b && !b.hidden && !b.contains(ev.target) && ev.target !== btnConvs) b.hidden = true;
});

pastilleMoteur.onclick = ev => {
  ev.stopPropagation();
  const b = document.getElementById("choix-moteur");
  b.hidden = !b.hidden;
  if (!b.hidden) { dessinerChoix(); placerPanneau(b); }
};
addEventListener("click", ev => {
  const b = document.getElementById("choix-moteur");
  if (b && !b.hidden && !b.contains(ev.target) && ev.target !== pastilleMoteur) b.hidden = true;
});

// --- les propositions qui attendent ------------------------------------------------------
//
// Le defaut, dit tel quel : « le dev est fini, je ne regarde pas le message de reponse, et
// je renvoie un message pour une nouvelle chose ». Ce qui se perd la n'est pas n'importe
// quoi : c'est systematiquement la partie qui PROPOSE la suite. Elle est ecrite une fois,
// a la fin, au moment ou l'attention est deja partie — puis le message suivant l'enterre.
//
// Une liste separee du flux, donc, parce qu'un flux n'a pas d'etat : rien n'y distingue une
// proposition traitee d'une proposition jamais lue. Elle est servie par HTTP et non poussee
// dans le flux, parce qu'elle survit aux conversations : une page ouverte aujourd'hui doit
// voir ce qui a ete propose la semaine derniere, sur un autre projet.
let props = [];
// Ce qui est deja tranche. Il reste a l'ecran parce qu'ecarter prend un dixieme de seconde
// et se regrette la minute d'apres : sans cette liste, le texte de la proposition n'existe
// plus nulle part et il faut retrouver la conversation d'origine pour le relire.
let propsFaites = [];
// Deplie a la demande, ligne par ligne, et garde ici plutot que dans le DOM : le panneau
// se redessine entier a chaque tranche, et un etat pose sur un noeud disparaitrait avec lui.
let ctxOuverts = new Set();
// Les lignes deja tranchees sont repliees par defaut — voir #choix-prop .arch.
let archivesVues = false;
const btnProps = document.getElementById("props");

// Une liste dont une partie se coche. Trois traits et une coche, en 16x16 : a 13 px a
// l'ecran, c'est tout ce qui reste lisible. Le viewBox est garde carre pour que le trait
// ne se deforme pas quand la rangee change de hauteur.
const ICO_PROP = '<svg class="ico-prop" viewBox="0 0 16 16" aria-hidden="true">'
  + '<path d="M2 4h6M2 8h6M2 12h4"/>'
  + '<path d="M10 11.4l1.9 2L15 9.6"/></svg>';

function majPastilleProps() {
  if (!btnProps) return;
  const n = props.length;
  btnProps.classList.toggle("calme", n === 0);
  // Le losange et le NOMBRE, rien de plus. Le mot entier etait deja masque sur telephone
  // depuis la 0.40.0 : la forme courte est donc la seule que Mathieu ait jamais vue, et
  // l ecrire au large coutait cent pixels dans une rangee qui n en a pas — assez pour
  // pousser l en-tete a un troisieme rang, et chaque rang est vole au flux.
  // Ce que le mot disait, le title le dit, et le panneau le redit en l ouvrant.
  btnProps.innerHTML = ICO_PROP + (n ? '<span class="nb">' + n + "</span>" : "");
  btnProps.title = n
    ? n + " chose(s) en attente dans cette conversation — propositions jamais tranchées "
      + "et questions restées sans réponse. Appuie pour les traiter"
    : "ce qui attend dans cette conversation : rien pour l\'instant, et ce qui a déjà "
      + "été tranché";
}

// La page est servie PAR LE TABLEAU DE BORD, sous /talk/<nom>/ — et ces deux appels-la
// partaient a la RACINE, qui ne connait ni /propositions.json ni /proposition. Le fetch
// tombait en 404, le `catch` rendait la main sans un mot, et le bouton restait eteint pour
// toujours : « ça ne s'allume jamais, je n'ai jamais aucun élément à gérer ». Il y avait
// treize propositions ouvertes dans le registre a ce moment-la.
// Tout le reste de la page construisait deja son URL a partir de `location.pathname` —
// /audio, /image, /jointe, /etat.json, le flux. Ces deux-la avaient ete oublies.
function urlAgent(bout) {
  return location.pathname.replace(/\/$/, "") + bout;
}

async function chargerProps(redessiner) {
  try {
    const r = await fetch(urlAgent("/propositions.json"), { cache: "no-store" });
    const d = await r.json();
    props = (d && d.liste) || [];
    propsFaites = (d && d.traitees) || [];
  } catch (e) { return; }
  majPastilleProps();
  const b = document.getElementById("choix-prop");
  if (b && (redessiner || !b.hidden)) dessinerProps();
}

function acte(cle, nom, classe, libelle, titre) {
  return '<button type="button" class="' + classe + '" data-a="' + nom
    + '" data-cle="' + ech(cle) + '" title="' + ech(titre) + '">' + libelle + "</button>";
}

// Le « quand » d'une proposition, en relatif : la date absolue d'une ligne qui dit
// « on pourrait... » n'apprend rien, son age si.
function quandProp(p, tranchee) {
  const t = tranchee ? (p.repondu || p.quand) : p.quand;
  return [p.projet || "", t ? ilYA(new Date(t * 1000).toISOString()) : ""]
    .filter(Boolean).join(" · ");
}

function dessinerProps() {
  const b = document.getElementById("choix-prop");
  if (!b) return;
  let html = "";
  if (!props.length) {
    html += '<div class="vide">Rien de proposé dans cette conversation. Les '
      + 'nouveautés et les corrections qui sortent d\'une réponse arrivent ici : '
      + 'rien à lancer pour l\'instant.</div>';
  }
  for (const p of props) {
    const ou = quandProp(p, false);
    // Une QUESTION restee sans reponse arrive ici par le meme chemin qu'une proposition,
    // et elle ne se traite pas pareil : « faire » n'a aucun sens — on n'envoie pas sa
    // propre question a celui qui l'a posee. Les deux gestes sont y répondre, ou dire
    // qu'elle n'appelle plus de réponse. Depuis la 1.46.0 le tri en amont n'en garde
    // plus que si elle porte un travail ; celles du registre d'avant restent lisibles.
    const q = p.genre === "question";
    // De quoi il s'agit, en un mot, AVANT de lire la ligne. « J'ai l'impression que c'est
    // pas clairement des fonctionnalités proposées ou des corrections proposées. » Les
    // lignes qui n'ont pas encore ete triees — celles du registre d'avant, et celles de la
    // seconde qui separe l'enregistrement de la fiche — n'en portent aucune et restent
    // affichees telles quelles : une pastille vide vaudrait moins que pas de pastille.
    const G = { fonctionnalite: ["nouveauté", "nf"], correction: ["correction", "cr"],
                question: ["question", "qu"] };
    const g = G[p.genre || ""] || null;
    // Le passage d'ou la ligne vient, replie. Ce qui manquait : une tache nue est claire
    // le jour ou on l'ecrit et opaque trois semaines apres, et la conversation d'origine
    // etait alors le seul endroit ou aller chercher POURQUOI. Depuis la 1.46.0 le pourquoi
    // est sur la carte ; le contexte reste, pour la fois ou il ne suffit pas.
    const ouvert = ctxOuverts.has(p.cle);
    html += '<div class="p' + (q ? " att" : "") + (g ? " " + g[1] : "")
      + '" data-cle="' + ech(p.cle) + '">'
      + (g || ou
         ? '<div class="tete">'
           + (g ? '<span class="g ' + g[1] + '">' + g[0] + "</span>" : "")
           + (ou ? '<span class="ou">' + ech(ou) + "</span>" : "")
           + "</div>"
         : "")
      + '<div class="quoi">' + ech(p.texte) + "</div>"
      // Pourquoi, puis ce que ça change. Dans cet ordre : le defaut d'abord — c'est lui
      // qui dit si la ligne vaut encore quelque chose trois semaines apres — et le gain
      // ensuite, qui est la reponse a « qu'est-ce que je fais en envoyant le dev ».
      + (p.pourquoi ? '<div class="pq">' + ech(p.pourquoi) + "</div>" : "")
      + (p.effet ? '<div class="ef">→ ' + ech(p.effet) + "</div>" : "")
      + (p.contexte
         ? '<div class="meta"><button type="button" class="ctxb" data-a="contexte" '
           + 'data-cle="' + ech(p.cle) + '" title="'
           + (ouvert ? "replier" : "le passage de la réponse d\'où elle vient")
           + '">' + (ouvert ? "⌃ masquer le passage" : "⌄ le passage d\'où ça vient")
           + "</button></div>"
         : "")
      + (ouvert && p.contexte ? '<div class="ctx">' + ech(p.contexte) + "</div>" : "")
      + '<div class="actes">'
      // La cle est portee par CHAQUE bouton, pas seulement par la carte : remonter au
      // parent suppose un arbre, et le talon des tests n'en a pas — mais surtout, un
      // bouton qui porte lui-meme ce sur quoi il agit ne peut pas se tromper de ligne.
      + (q ? "" : acte(p.cle, "faire", "faire", "↑ lancer",
                       "l\'envoyer maintenant, avec son pourquoi et son effet attendu"))
      + acte(p.cle, "modifier", "modifier", q ? "✎ répondre" : "✎ modifier",
             q ? "y répondre maintenant : la question part dans la barre"
               : "la mettre dans la barre pour la compléter avant de l\'envoyer")
      + acte(p.cle, "ecarter", "ecarter", "✕ écarter",
             q ? "elle n\'appelle plus de réponse — la sortir de la liste"
               : "elle ne se fera pas — la sortir de la liste")
      + "</div></div>";
  }
  if (props.length) {
    html += '<div class="pied"><b>lancer</b> envoie la ligne telle quelle, avec son '
      + 'pourquoi et son effet attendu — c\'est ce que le développement reçoit. '
      + '<b>modifier</b> la dépose dans la barre : elle partira avec ce que tu ajoutes. '
      + 'Une ligne sort aussi d\'ici toute seule dès qu\'on redemande ce qu\'elle dit, '
      + 'depuis n\'importe quelle conversation. Celle-ci est la liste de <b>cette '
      + 'conversation</b> : chacune a la sienne.</div>';
  }
  // Ce qui a deja ete tranche, sous un trait. Le bouton etant desormais toujours la, un
  // panneau qui n'ouvre QUE « rien en attente » serait un bouton qu'on cesse d'appuyer.
  if (propsFaites.length) {
    html += '<div class="arch"><button type="button" data-a="archives" data-cle="" title="'
      + 'ce qui a déjà été tranché — pour revenir sur une ligne écartée trop vite">'
      + (archivesVues ? "⌃ masquer les " : "⌄ voir les ") + propsFaites.length
      + " déjà tranchée" + (propsFaites.length > 1 ? "s" : "") + "</button></div>";
  }
  if (propsFaites.length && archivesVues) {
    html += '<div class="deja"><div class="titre-deja">déjà tranché</div>';
    for (const p of propsFaites) {
      const faite = p.etat === "faite";
      const ou = quandProp(p, true);
      html += '<div class="p fini ' + (faite ? "ok" : "non") + '" data-cle="' + ech(p.cle) + '">'
        + '<div class="quoi">' + (faite ? "✓ " : "✕ ") + ech(p.texte) + "</div>"
        + (ou ? '<div class="meta">' + ech(ou) + "</div>" : "")
        + '<div class="actes">'
        + acte(p.cle, "rouvrir", "rouvrir", "↺ remettre",
               "la remettre en attente — tranchée trop vite, ça se répare")
        + "</div></div>";
    }
    html += "</div>";
  }
  b.innerHTML = html;
  brancherProps(b);
}

// La phrase qu'on envoie. Elle CITE la proposition mot pour mot, et c'est volontaire a deux
// titres : Claude retrouve de quoi il s'agit sans avoir a relire la conversation d'origine,
// et le solde automatique — qui compare les mots — reconnait la proposition dans la demande.
function demandeProp(p) {
  // Le pourquoi et l'effet partent AVEC. C'est tout l'objet de la fiche : lancee depuis le
  // tableau de bord, une ligne arrivait nue dans la conversation, et il fallait deviner de
  // quoi elle parlait avant de pouvoir la faire.
  const t = typeof p === "string" ? { texte: p } : (p || {});
  let s = "Mets en place cette proposition : « " + (t.texte || "") + " »";
  if (t.pourquoi) s += "\n\nPourquoi : " + t.pourquoi;
  if (t.effet) s += "\nEffet attendu : " + t.effet;
  return s;
}

// Pour une question, l'amorce CITE la question et laisse le curseur apres les deux points :
// la reponse arrive souvent en deux mots (« le second »), et deux mots tout nus, des jours
// apres, ne disent a personne de quoi ils parlent.
function reponseProp(texte) {
  return "Tu m'avais demandé : « " + texte + " » — ";
}

function brancherProps(b) {
  for (const bouton of [...b.querySelectorAll("[data-a]")]) {
    bouton.onclick = async ev => {
      ev.stopPropagation();
      const cle = bouton.getAttribute("data-cle");
      if (bouton.getAttribute("data-a") === "archives") {
        archivesVues = !archivesVues;
        dessinerProps();
        return;
      }
      const p = props.find(x => x.cle === cle) || propsFaites.find(x => x.cle === cle);
      if (!p) return;
      const acte = bouton.getAttribute("data-a");
      if (acte === "contexte") {
        // Rien ne part au serveur : le passage voyage deja avec la ligne. Deplier ne doit
        // coûter aucun aller-retour, sinon on hesite a le faire.
        if (ctxOuverts.has(cle)) ctxOuverts.delete(cle); else ctxOuverts.add(cle);
        dessinerProps();
        return;
      }
      if (acte === "rouvrir") {
        // Le panneau RESTE ouvert : on vient de remonter une ligne de quelques centimetres,
        // fermer par-dessus ferait croire qu'on a tranché une deuxieme fois.
        await trancherProp(cle, "ouverte");
        return;
      }
      if (acte === "modifier") {
        // Rien n'est tranché ici : c'est l'envoi qui tranchera. La proposition reste dans
        // la liste tant que le message n'est pas parti — sortir avant, c'est la perdre si
        // on change d'avis en écrivant.
        champ.value = p.genre === "question"
          ? reponseProp(p.texte)
          : demandeProp(p) + " ";
        b.hidden = true;
        majEnvoyer();
        ajusterHauteur();
        champ.focus();
        champ.setSelectionRange(champ.value.length, champ.value.length);
        return;
      }
      await trancherProp(cle, acte === "faire" ? "faite" : "ecartee");
      if (acte === "faire") {
        b.hidden = true;
        envoyerReponseQuestion(demandeProp(p));
      }
    };
  }
}

async function trancherProp(cle, etat) {
  // On retire TOUT DE SUITE, sans attendre le serveur. Un doigt qui appuie sur un téléphone
  // doit voir la ligne partir ; attendre l'aller-retour donne l'impression que rien ne s'est
  // passé, et on appuie deux fois.
  const ici = props.find(p => p.cle === cle) || propsFaites.find(p => p.cle === cle);
  props = props.filter(p => p.cle !== cle);
  propsFaites = propsFaites.filter(p => p.cle !== cle);
  if (ici) {
    ici.etat = etat;
    ici.repondu = Date.now() / 1000;
    if (etat === "ouverte") props.unshift(ici); else propsFaites.unshift(ici);
  }
  majPastilleProps();
  dessinerProps();
  try {
    await fetch(urlAgent("/proposition"), {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cle, etat }),
    });
  } catch (e) { chargerProps(); }
}

if (btnProps) {
  btnProps.onclick = ev => {
    ev.stopPropagation();
    const b = document.getElementById("choix-prop");
    b.hidden = !b.hidden;
    // Relu a l'ouverture : une autre conversation a pu en ajouter ou en solder depuis.
    if (!b.hidden) { dessinerProps(); placerPanneau(b); chargerProps(true); }
  };
  addEventListener("click", ev => {
    const b = document.getElementById("choix-prop");
    if (b && !b.hidden && !b.contains(ev.target) && !btnProps.contains(ev.target)) b.hidden = true;
  });
  chargerProps();
}

// --- repartir tout seul au retour du quota ------------------------------------------------
// Deux interrupteurs, un seul « non » suffit : celui d'ici, et le general dans les reglages du
// tableau de bord. La page n'en tient aucun : elle montre ce que l'agent dit en vigueur.
let repriseAuto = { active: true, ici: true, generale: true };
const btnReprise = document.getElementById("reprise");

function majReprise() {
  if (!btnReprise) return;
  const on = repriseAuto.active;
  btnReprise.classList.toggle("coupee", !on);
  btnReprise.innerHTML = '<svg viewBox="0 0 16 16" aria-hidden="true">'
    + '<path d="M13 8a5 5 0 1 1-1.6-3.7"/><path d="M13.2 2v2.9h-2.9"/>'
    + (on ? "" : '<path d="M2.4 13.6 13.6 2.4"/>') + "</svg>";
  btnReprise.title = on
    ? "quota plein : la tâche coupée repart toute seule à la remise à zéro"
    : "reprise automatique coupée : rien ne repart tout seul au retour du quota";
  btnReprise.setAttribute("aria-label", btnReprise.title);
  const b = document.getElementById("choix-reprise");
  if (b && !b.hidden) dessinerReprise();
}

function dessinerReprise() {
  const b = document.getElementById("choix-reprise");
  const { ici, generale } = repriseAuto;
  b.innerHTML = '<button type="button" class="inter" role="switch" data-reprise="1" '
    + 'aria-checked="' + ici + '"><span class="lib">Reprendre tout seul au retour du quota'
    + '</span><span class="rail"></span></button>'
    + "<div>" + (ici
      ? "Quota plein : la tâche coupée, puis la file, repartent d'elles-mêmes à la remise à zéro."
      : "Quota plein : rien ne repart tout seul dans cette conversation. Ton prochain message "
        + "relance la tâche coupée.") + "</div>"
    + (generale ? "" : '<div class="gen">Coupé pour toutes les conversations dans les réglages '
      + "Dev : rien ne repartira tant que ça le reste.</div>");
  b.querySelectorAll("[data-reprise]").forEach(el => {
    el.onclick = ev => {
      ev.stopPropagation();
      envoyerCmd({ cmd: "reprise_auto", actif: !repriseAuto.ici });
    };
  });
}

if (btnReprise) {
  btnReprise.onclick = ev => {
    ev.stopPropagation();
    const b = document.getElementById("choix-reprise");
    b.hidden = !b.hidden;
    if (!b.hidden) { dessinerReprise(); placerPanneau(b); }
  };
  addEventListener("click", ev => {
    const b = document.getElementById("choix-reprise");
    if (b && !b.hidden && !b.contains(ev.target) && !btnReprise.contains(ev.target)) b.hidden = true;
  });
  majReprise();
}

// --- les conversations en parallèle -----------------------------------------------------
// Une seule écoute à la fois. Le reste continue de travailler : le micro est la seule
// ressource réellement exclusive, et couper le travail des autres n'aurait aucun sens.
const zonePupitre = document.getElementById("pupitre");
let monPid = null, lectureEnCours = null;

// Oublier une lecture dont on sait qu'elle n'aura pas de fin. Trois situations y menent et
// aucune n'etait traitee : la liaison tombe pendant qu'on lit, le garde-fou d'une minute
// s'arme, ou l'on change de conversation. Dans les trois cas la page restait persuadee que
// quelqu'un parlait — « couper la lecture » clignotait sur un haut-parleur muet, et le
// message suivant s'annonçait « en attente de la fin de la lecture » sans jamais partir.
function deposerLecture() {
  if (lectureEnCours) { lectureEnCours = null; majBoutonsLecture(); }
  if (enAttenteLecture.length) { enAttenteLecture = []; majEnAttente(); }
}

function majPupitre(e) {
  monPid = e.moi;
  const s = e.sessions || [];
  // Seul, il n'y a rien à arbitrer : afficher un sélecteur d'une entrée serait du bruit.
  if (s.length < 2) { zonePupitre.innerHTML = ""; return; }
  const moi = s.find(x => x.pid === monPid);
  const bouts = s.map(x => {
    const classes = ["sess", x.micro ? "ecoute" : "muette"];
    if (x.pid === monPid) classes.push("moi");
    if (x.parle) classes.push("parle");
    const detail = [x.chemin || "", x.micro ? "écoute" : "muette",
                    x.parle ? "lit une réponse" : ""].filter(Boolean).join(" — ");
    const nom = ech(x.projet);
    // Les autres sont des liens : leur tableau vit sur son propre port.
    return x.pid === monPid
      ? `<span class="${classes.join(" ")}" title="${ech(detail)}">${nom}</span>`
      : `<a class="${classes.join(" ")}" href="http://127.0.0.1:${x.port}/" target="_blank"`
        + ` title="${ech(detail)} — ouvrir son tableau">${nom}</a>`;
  });
  if (moi && !moi.micro) {
    bouts.push(`<button id="prendre-micro" type="button"`
      + ` title="couper l'écoute des autres et écouter ici">écouter ici</button>`);
  }
  zonePupitre.innerHTML = bouts.join("");
  const b = document.getElementById("prendre-micro");
  if (b) b.onclick = () => envoyerCmd({ cmd: "prendre_micro" });
}

// --- couper ou relire UNE réponse -------------------------------------------------------
// Accrochés à la ligne concernée : « couper la parole » ne dit pas laquelle, et relire la
// dernière n'est pas relire celle-ci.
const lignesVoix = new Map();   // id de réponse -> sa ligne dans le flux

// Le texte d'une ligne, tel qu'il est arrive — pas tel qu'il est affiche. Le relire dans le
// DOM obligerait a retrancher les boutons « couper », « relire » et « écouter » que
// l'outillage y ajoute : on dependrait de la mise en forme pour recuperer du texte qu'on
// avait deja en main, et un libelle qui change casserait la lecture en silence.
function texteDeLigne(ligne) {
  if (!ligne) return "";
  // La version dite passe avant la version ecrite : le markdown s'entend mal — les asterisques
  // du gras, les tirets des listes et le contenu des blocs de code partent tels quels dans la
  // synthese. Le debrief, lui, est redige pour etre dit.
  if (typeof ligne.texteParle === "string" && ligne.texteParle.trim()) {
    return ligne.texteParle.trim();
  }
  if (typeof ligne.texteBrut === "string") return ligne.texteBrut.trim();
  const corps = ligne.querySelector?.(".corps");
  return ((corps && corps.textContent) || "")
    .replace(/\s*(couper|relire|réécouter|écouter)\s*/g, " ").trim();
}

// Un tour, une chose à écouter.
//
// Signalé le 12 novembre 2026 : « au lieu de pouvoir tout écouter d'un coup, je dois
// cliquer sur trois boutons écouter, alors qu'à la fin je devrais avoir qu'une chose à
// écouter ». Les trois sont réels, et ce sont trois lignes différentes du même tour :
// l'interjection dite au départ (« d'accord, j'y vais »), ce que Claude écrit entre deux
// outils, et le débrief parlé qui conclut. Chacune portait son bouton.
//
// La règle tient en une phrase : le bouton MIGRE vers la dernière chose que Claude a
// produite dans ce tour. L'interjection le perd quand la réponse arrive, la réponse écrite
// le perd quand le débrief arrive — et à la fin du tour il n'en reste qu'un, en bas, là où
// le regard est déjà. Il lit la ligne sur laquelle il se trouve : c'est la réponse.
//
// Ce qui a été écrit puis dépassé par un outil n'est plus une réponse mais une étape, et
// une étape ne s'écoute pas — « tant que c'est pas fini, on n'a pas besoin d'écouter ça ».
function retirerEcoute(ligne) {
  const z = ligne && ligne.zoneEcoute;
  if (!z) return;
  z.hidden = true;
  if (z.style) z.style.display = "none";
}

function rendreEcoute(ligne) {
  const z = ligne && ligne.zoneEcoute;
  if (!z) return;
  z.hidden = false;
  if (z.style) z.style.display = "";
}

// Fermer la ligne écrite du tour et la déclasser en étape. Appelée quand un outil démarre :
// Claude a écrit, puis il est reparti travailler, donc ce qu'il venait d'écrire racontait
// son travail — ce n'était pas sa réponse.
function cloreEcrit() {
  const l = ligneEcrit, s = enSuspens;
  ligneEcrit = null; enSuspens = null;
  declasser(l);
  if (s !== l) declasser(s);
}
function declasser(l) {
  // Un debrief replie dedans en a fait une reponse pour de bon.
  if (!l || l.estEtape || l.idDebrief) return;
  l.estEtape = true;
  majEcoute(l);
  if (ligneReponse === l) ligneReponse = null;
  if (l.classList) l.classList.add("etape");
  const badge = l.querySelector?.(".badge");
  if (badge) badge.textContent = "étape";
  retirerEcoute(l);
  if (ligneEcoute === l) ligneEcoute = null;
}

function outillerEcoute(ligne, e) {
  if (!ligne || ligne.estEtape || !lireDeCeCote()) return;
  // Une interjection isolée garde le sien tant que rien d'autre n'arrive : un tour qui ne
  // produit QUE « le micro est bien coupé » doit rester réécoutable. C'est la migration,
  // pas une liste de genres, qui règle le cas — et c'est pour ça qu'elle vaut mieux.
  //
  // Et SEULE une interjection le cède. Une réponse garde le sien pour toujours, parce qu'on
  // remonte le fil pour la réécouter ; un débrief qui rejoint la réponse d'un tour passé ne
  // retire donc rien au tour en cours.
  if (ligne.tour === undefined || ligne.tour === numTour) {
    if (ligneEcoute && ligneEcoute !== ligne && ligneEcoute.estInterjection) {
      retirerEcoute(ligneEcoute);
    }
    ligneEcoute = ligne;
  }
  if (ligne.zoneEcoute) { rendreEcoute(ligne); return; }
  const corps = ligne.querySelector?.(".corps");
  if (!corps) return;
  const zone = document.createElement("span");
  zone.className = "lecture";
  const b = document.createElement("button");
  b.type = "button";
  // La classe porte l'allure, pas le libellé : `texteDeLigne` relit le textContent quand une
  // ligne n'a pas de texte brut, et un pictogramme collé au mot serait lu à voix haute.
  b.className = "ecouter";
  b.textContent = "écouter";
  b.title = "lire cette réponse sur cet appareil";
  b.onclick = () => {
    debloquerLecture();
    const t = texteDeLigne(ligne);
    if (!t) { noteBarre("rien à lire dans cette ligne"); return; }
    couperLectureLocale();
    lectureLocale = true;
    ligneLue = ligne;
    majBoutonLecture();
    lireTexte(t).then(bon => { if (!bon) couperLectureLocale(); });
  };
  zone.appendChild(b);
  corps.appendChild(zone);
  ligne.zoneEcoute = zone;
}

// Dire qu'il FAUT repondre, sur la ligne elle-meme. Le besoin tient en une phrase : « est-ce
// que j'ai besoin d'ecouter cette reponse en entier ? ». Sans marque, la reponse est la meme
// a chaque fois — oui, jusqu'au bout, au cas ou elle se terminerait par une question.
function marquerAttente(e) {
  const ligne = lignesVoix.get(e.id);
  if (!ligne) return;
  const demande = (e.attend || "").trim();
  ligne.classList.toggle("attend", !!demande);
  const corps = ligne.querySelector(".corps");
  if (!demande) {
    if (ligne.pastilleAttente && ligne.pastilleAttente.remove) ligne.pastilleAttente.remove();
    ligne.pastilleAttente = null;
    return;
  }
  // La question en infobulle : pouvoir la relire sans rouvrir toute la reponse est la
  // moitie de l'interet, et sur un telephone un appui long la montre.
  ligne.title = demande;
  // La pastille est retenue sur la LIGNE, pas cherchee dans le DOM : un rejeu de
  // reconnexion repasse les memes evenements, et deux pastilles sur la meme ligne poussent
  // le texte sur une ligne de plus — le genre de doublon qu on ne voit que sur telephone.
  if (ligne.pastilleAttente) return;
  const p = document.createElement("span");
  p.className = "quest";
  p.textContent = "ta réponse";
  p.title = demande;
  (corps || ligne).appendChild(p);
  ligne.pastilleAttente = p;
}

function outillerParole(e) {
  // Sur un appareil distant, la ligne porte deja « écouter », qui lit ICI. Y ajouter
  // « couper » et « relire », qui pilotent les haut-parleurs du PC, ferait trois boutons
  // dont deux inutiles — et sur un telephone, trois boutons de treize pixels cote a cote.
  if (lireDeCeCote()) return;
  const ligne = lignesVoix.get(e.id);
  if (!ligne || ligne.dejaOutille) return;
  ligne.dejaOutille = true;
  const corps = ligne.querySelector(".corps");
  if (!corps) return;
  const zone = document.createElement("span");
  zone.className = "lecture";

  const couper = document.createElement("button");
  couper.type = "button";
  couper.textContent = "couper";
  couper.title = "arrêter cette lecture";
  couper.onclick = () => envoyerCmd({ cmd: "couper_lecture" });

  const relire = document.createElement("button");
  relire.type = "button";
  relire.textContent = "relire";
  relire.title = "relire cette réponse — utile si la lecture a été coupée";
  relire.onclick = () => {
    // Quand cet appareil lit lui-meme, « relire » ne doit pas reveiller les haut-parleurs du
    // PC — souvent dans une autre piece, et parfois devant quelqu'un d'autre.
    if (lireDeCeCote()) {
      debloquerLecture();
      const t = texteDeLigne(ligne);
      if (t) {
        couperLectureLocale();
        lectureLocale = true;
        ligneLue = ligne;
        majBoutonLecture();
        lireTexte(t).then(bon => { if (!bon) couperLectureLocale(); });
        return;
      }
    }
    envoyerCmd({ cmd: "relire", id: e.id });
  };

  zone.append(couper, relire);
  corps.appendChild(zone);
  ligne.zoneLecture = zone;
  majBoutonsLecture();
}

// --- lire les reponses sur CET appareil --------------------------------------------------
// La voix du projet sort des haut-parleurs du PC, parce que c'est lui qui tient Azure et la
// session. Vu du telephone, ça rend la page a moitie muette : on lit les reponses, on ne les
// entend pas — alors que le telephone sait parler tout seul, gratuitement et hors ligne.
//
// Trois contraintes de WebKit commandent tout ce qui suit, et chacune se manifeste par un
// SILENCE plutot que par une erreur, ce qui les rend penibles a diagnostiquer :
//
//  1. Aucune synthese sans geste de l'utilisateur. D'ou le bouton, et d'ou le fait qu'il
//     serve de clef : le premier appui debloque la synthese pour le reste de la session.
//  2. La liste des voix arrive APRES le premier appel. `getVoices()` rend un tableau vide au
//     chargement ; il faut attendre `voiceschanged`, sinon on lit en anglais un texte
//     francais, ce qui est pire que de ne pas lire.
//  3. Les longs textes sont tronques sans prevenir. On decoupe donc par phrases — ce qui a
//     l'avantage de rendre la coupure naturelle a l'oreille plutot que de la subir au milieu
//     d'un mot.
const peutLireIci = typeof speechSynthesis !== "undefined"
                 && typeof SpeechSynthesisUtterance !== "undefined";
// Atteindre la page en localhost veut dire qu'on est ASSIS devant la machine qui tient la
// session — celle dont les haut-parleurs disent deja tout a voix haute. Y relire quoi que ce
// soit avec la voix du navigateur ferait parler deux fois. Depuis n'importe quelle autre
// adresse, on est ailleurs : le PC parle dans une piece vide, et le seul son utile est ici.
// Evalue a chaque appel plutot que fige au chargement. Le nom d'hote ne change pas en
// pratique, mais une decision qu'on ne peut pas reproduire dans un test est une decision
// qu'on ne verifie jamais — et celle-ci commande ou le son va sortir.
const surLaMachine = () => ["127.0.0.1", "localhost", "::1", "[::1]"]
  .includes((location.hostname || "").toLowerCase());
const lireDeCeCote = () => peutLireIci && !surLaMachine();
// Un bouton d'ACTION, pas un abonnement. La premiere version lisait tout ce qui arrivait
// une fois allumee : c'est le contraire de ce qu'on veut sur un telephone qu'on sort de sa
// poche au milieu d'une reunion. On appuie quand on veut entendre, et seulement alors.
let lectureLocale = false;    // une lecture est en train de se jouer ICI
let voixChoisie = null;

function choisirVoix() {
  if (!peutLireIci) return null;
  const dispo = speechSynthesis.getVoices() || [];
  // Une voix francaise, et de preference locale : sur iOS les voix distantes se taisent
  // quand le reseau hesite, ce qui est exactement la situation ou l'on tient son telephone.
  const fr = dispo.filter(v => (v.lang || "").toLowerCase().startsWith("fr"));
  voixChoisie = fr.find(v => v.localService) || fr[0] || null;
  return voixChoisie;
}
if (peutLireIci) {
  choisirVoix();
  speechSynthesis.addEventListener?.("voiceschanged", choisirVoix);
}

// Decoupe en phrases : (3) les longs textes sont tronques sans prevenir, et une coupure
// sur une fin de phrase s'entend comme une respiration au lieu d'un accident.
function decouperPhrases(texte) {
  const sorties = [];
  let reste = (texte || "").trim();
  const coupe = /[.!?…]["»)]?\s/;
  let m;
  while ((m = coupe.exec(reste)) !== null) {
    sorties.push(reste.slice(0, m.index + m[0].length).trim());
    reste = reste.slice(m.index + m[0].length);
  }
  if (reste.trim()) sorties.push(reste.trim());
  return sorties.filter(Boolean);
}

// La voix d'Azure, celle du PC, servie par le serveur en MP3. `speechSynthesis` reste en
// repli : pas de cle, Azure injoignable, quota epuise — une voix passable vaut mieux qu'un
// bouton qui ne fait rien. Ce qui change s'entend immediatement, et c'est le point : c'est la
// meme conversation, ce doit etre la meme voix.
//
// UN SEUL element audio, cree une fois, et ce n'est pas une economie : c'est ce qui fait
// marcher la lecture sur iPhone. Safari n'autorise le son que dans la foulee d'un appui, et
// tolere quelques secondes de delai — au-dela, play() est refuse sans un bruit. La premiere
// version creait un element neuf APRES avoir demande le MP3 au serveur : une reponse courte
// etait synthetisee vite et passait ; une vraie reponse prenait plus longtemps chez Azure,
// l'autorisation expirait pendant l'attente, et la lecture etait refusee — « la petite
// reponse se lit, la grande non ». La parade : DEBLOQUER l'element dans l'appui lui-meme
// avec un silence d'un vingtieme de seconde, puis lui donner l'adresse du vrai son quand
// elle arrive. Un element deja joue dans un geste accepte ensuite un nouveau src sans geste.
const SILENCE = "data:audio/mpeg;base64,SUQzBAAAAAAAIlRTU0UAAAAOAAADTGF2ZjYxLjcuMTAzAAAAAAAAAAAAAAD/4zjAAAAAAAAAAAAASW5mbwAAAA8AAAADAAABsACqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqrV1dXV1dXV1dXV1dXV1dXV1dXV1dXV1dXV1dXV1dXV1dX///////////////////////////////////////////8AAAAATGF2YzYxLjE5AAAAAAAAAAAAAAAAJALwAAAAAAAAAbD3CmUrAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAD/4xjEAAAAA0gAAAAATEFNRTMuMTAwVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVX/4xjEOwAAA0gAAAAAVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVX/4xjEdgAAA0gAAAAAVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVU=";
const lecteur = typeof Audio !== "undefined" ? new Audio() : null;
if (lecteur) lecteur.preload = "auto";
let lecteurFin = null;         // resout la lecture en cours : "ok", "erreur" ou "coupe"
// Combien de temps on accorde a un son pour COMMENCER. Un flux qui cale ne leve rien : ni
// `ended`, ni `error`. La promesse de `jouer` n'etait alors jamais resolue — le bouton
// restait « en lecture » pour de bon, aucun repli ne partait, et seul un rechargement de la
// page rendait le son utilisable. C'est la forme exacte du defaut qu'on corrige partout
// ailleurs : un etat qui ne sait pas se defaire. Les tests l'abaissent pour ne pas attendre.
let DEMARRAGE_MAX = 10000;

// A appeler DANS le gestionnaire du clic, avant tout await. Deux amorces, pour les deux
// voix : l'element audio pour Azure, une utterance vide pour le repli.
function debloquerLecture() {
  if (lecteur) {
    try {
      lecteur.onended = null; lecteur.onerror = null;
      lecteur.src = SILENCE;
      const p = lecteur.play();
      if (p && p.catch) p.catch(() => {});
    } catch (_) {}
  }
  if (peutLireIci) { try { speechSynthesis.speak(new SpeechSynthesisUtterance(" ")); } catch (_) {} }
}

function arreterAudio() {
  if (!lecteur) return;
  try { lecteur.onended = null; lecteur.onerror = null; lecteur.pause(); } catch (_) {}
  if (lecteurFin) { const f = lecteurFin; lecteurFin = null; f("coupe"); }
}

// Rendre la session audio du systeme, pas seulement mettre la lecture en pause.
//
// Un element <audio> en pause avec une source chargee garde la session d'iOS en categorie
// « lecture ». Le micro ouvert par-dessus rend alors un flux silencieux, sans la moindre
// erreur. On vide donc la source pour de bon. Le DEBLOCAGE, lui, survit : l'autorisation de
// jouer accordee a cet element dans un geste utilisateur ne se perd pas quand on vide `src`.
function libererSessionAudio() {
  if (!lecteur) return;
  try { lecteur.onended = null; lecteur.onerror = null; lecteur.pause(); } catch (_) {}
  // Les deux formes : `src = ""` marche partout, `removeAttribute` est ce que Safari veut
  // vraiment pour rendre la session. Chacune dans son try : la premiere ne doit pas emporter
  // la seconde si l'element n'en veut pas.
  try { lecteur.src = ""; } catch (_) {}
  try { lecteur.removeAttribute("src"); } catch (_) {}
  try { if (lecteur.load) lecteur.load(); } catch (_) {}
  try { speechSynthesis.cancel(); } catch (_) {}
}

// Joue une adresse dans l'element debloque. Rend "ok" a la fin, "erreur" si l'element ou le
// reseau refusent, "coupe" si quelqu'un a arrete entre-temps.
function jouer(src) {
  return new Promise(resolve => {
    lecteurFin = resolve;
    let garde = null;
    const fini = (quoi) => {
      clearTimeout(garde);
      if (lecteurFin === resolve) lecteurFin = null;
      resolve(quoi);
    };
    lecteur.onended = () => fini("ok");
    lecteur.onerror = () => fini("erreur");
    lecteur.src = src;
    // Reposée à chaque son : changer de `src` remet `playbackRate` à 1 sur plusieurs
    // navigateurs, et la deuxième réponse se serait lue à vitesse normale sans que le
    // bouton ait bougé.
    appliquerVitesse();
    // Mettre en pause PENDANT qu'Azure synthetise est le cas le plus frequent : la lecture
    // part, on s'apercoit qu'on ne peut pas ecouter, on appuie — et le son n'est pas encore
    // la. Jouer quand meme a son arrivee annulerait l'appui, ce qui se lit comme un bouton
    // qui ne marche pas.
    if (lectureEnPause) return;
    const p = lecteur.play();
    if (p && p.catch) p.catch(() => fini("erreur"));
    // Le garde-fou du demarrage. On ne coupe JAMAIS une lecture qui avance — seulement une
    // qui n'a pas commence. Mis en pause, on se redonne le meme delai : la pause est voulue,
    // elle ne doit pas compter comme une panne.
    const verifier = () => {
      if (lecteurFin !== resolve) return;
      if (lectureEnPause || lecteur.currentTime > 0) {
        garde = setTimeout(verifier, DEMARRAGE_MAX);
        return;
      }
      fini("erreur");
    };
    garde = setTimeout(verifier, DEMARRAGE_MAX);
  });
}

// Rend true si Azure a parle (ou si on a coupe exprès), false s'il faut le repli.
async function lireParAzure(texte) {
  if (!lecteur) return false;
  const base = location.pathname.replace(/\/$/, "");
  try {
    // On ne demande pas le son, on demande son ADRESSE : c'est l'element audio qui ira le
    // chercher, et lui a le droit, puisqu'il a ete debloque dans l'appui.
    const r = await fetch(base + "/parler/preparer",
                          { method: "POST", headers: { "Content-Type": "application/json" },
                            body: JSON.stringify({ texte }) });
    const type = (r.headers && r.headers.get("content-type")) || "";
    if (!r.ok || r.redirected || !/json/.test(type)) return false;
    const d = await r.json().catch(() => ({}));
    if (!d.cle) return false;
    const sort = await jouer(base + "/parler/" + d.cle);
    return sort !== "erreur";
  } catch (_) {
    return false;
  }
}

function direIci(texte, derniere, rang) {
  if (!peutLireIci || !texte) return;
  const u = new SpeechSynthesisUtterance(texte);
  if (voixChoisie) u.voice = voixChoisie;
  u.lang = voixChoisie?.lang || "fr-FR";
  // 1,05 est la vitesse de base : la synthèse du navigateur est un peu lente au naturel.
  // Le facteur choisi s'y multiplie, et le tout est borné — au-delà de 2,2 la voix du
  // navigateur hache les syllabes au lieu d'accélérer, ce qui la rend moins lisible, pas plus.
  u.rate = Math.min(2.2, 1.05 * vitesseLecture);
  // Seule la DERNIERE phrase rend le bouton a son etat normal : le faire sur chacune le
  // ferait clignoter entre deux phrases, comme si la lecture s'arretait sans arret.
  //
  // La generation : `speechSynthesis.cancel()` declenche `onend` sur ce qui etait en file.
  // Sans ce garde-fou, reprendre au debut s'annonçait comme une fin de lecture — le bandeau
  // disparaissait a l'instant meme ou la lecture repartait.
  const gen = genLecture;
  // Quelle phrase se dit MAINTENANT. C'est tout ce qu'on peut savoir de « ou on en est »
  // quand c'est le navigateur qui parle : sa synthese ne donne ni duree ni position. Un rang
  // de phrase est une position honnete ; une barre qui avancerait au jugé ne le serait pas.
  if (rang != null) u.onstart = () => {
    if (gen !== genLecture) return;
    phraseCourante = rang;
    majJaugeLecture();
    // La premiere phrase est passee : ce n'est plus un appui par erreur.
    if (rang >= 1) marquerLue(ligneLue);
  };
  if (derniere) u.onend = () => {
    if (gen !== genLecture) return;
    marquerLue(ligneLue); ligneLue = null;
    lectureLocale = false; lectureEnPause = false; majBoutonLecture();
  };
  // speak() EMPILE : la file est tenue par le navigateur, donc enchainer les phrases ne
  // demande aucun ordonnanceur de notre cote.
  speechSynthesis.speak(u);
}

// Appele pour chaque morceau de reponse qui arrive. Pas pendant un rejeu : revenir sur la
// page relirait alors toute la conversation depuis le debut, d'un coup, par-dessus elle-meme.
// Un texte entier. Azure d'abord — c'est la voix du PC, donc celle qu'on attend — et la
// synthese du navigateur si elle ne repond pas. Le decoupage en phrases ne sert qu'au repli :
// Azure prend le texte entier, et le decoupe mieux que nous puisqu'il l'a lu.
async function lireTexte(texte) {
  if (!texte) return false;
  // Ce qui se lit est retenu : sans le texte, « reprendre au debut » n'a rien a reprendre
  // quand c'est la synthese du navigateur qui parle — elle ne se rembobine pas.
  genLecture++;
  // La generation est prise ICI et relue apres chaque attente. Couper une lecture puis en
  // relancer une aussitot — le geste le plus courant du bandeau — laissait la promesse de
  // l'ancienne se resoudre en retard et annoncer « plus rien ne se lit » : le son de la
  // NOUVELLE jouait, et le bandeau avait disparu.
  const gen = genLecture;
  texteEnLecture = texte;
  lectureEnPause = false;
  lectureParAzure = true;
  majBarreLecture();
  const azure = await lireParAzure(texte);
  if (gen !== genLecture) return true;   // une autre lecture a pris la main entre-temps
  if (azure) { marquerLue(ligneLue); ligneLue = null;
               lectureLocale = false; lectureEnPause = false;
               majBoutonLecture(); return true; }
  lectureParAzure = false;
  phrasesEnLecture = decouperPhrases(texte);
  if (!phrasesEnLecture.length) return false;
  jouerPhrasesDepuis(0);
  return true;
}

// Reprendre la lecture du navigateur a partir d'une phrase donnee. C'est tout ce que sa
// synthese permet : une utterance ne se rembobine pas, on la refait dire. Le decoupage en
// phrases existait deja pour une autre raison — les longs textes sont tronques sans prevenir
// — et il donne gratuitement la seule navigation honnete de ce cote-la.
function jouerPhrasesDepuis(rang) {
  if (!phrasesEnLecture.length) return;
  // La generation D'ABORD : `cancel()` declenche le `onend` de ce qui etait en file. Sans
  // elle, repartir a la phrase 3 s'annoncerait comme une fin de lecture, et le bandeau
  // disparaitrait a l'instant meme ou la lecture repart.
  genLecture++;
  try { speechSynthesis.cancel(); } catch (_) {}
  phraseCourante = Math.max(0, Math.min(rang, phrasesEnLecture.length - 1));
  lectureLocale = true;
  lectureEnPause = false;
  const fin = phrasesEnLecture.length - 1;
  for (let i = phraseCourante; i <= fin; i++) direIci(phrasesEnLecture[i], i === fin, i);
  majBarreLecture();
  majJaugeLecture();
}

// Le texte de la derniere reponse, tenu au fil de l'eau plutot que relu dans la page. Le
// relire dans le DOM paraissait economique et ne l'etait pas : il fallait retrouver la bonne
// ligne, puis retrancher les boutons « couper » et « relire » que l'outillage y ajoute — donc
// dependre de la mise en forme pour recuperer du texte qu'on avait deja eu en main.
//
// Accumule MEME pendant un rejeu, alors qu'on ne lit rien pendant un rejeu : revenir sur la
// page et vouloir se faire relire la derniere reponse est un geste parfaitement normal, et
// c'est meme le plus probable sur un telephone qu'on ressort de sa poche.
let idReponse = null, texteReponse = "";
function suivreReponse(e) {
  // Seules les reponses IDENTIFIEES comptent : une ligne sans identifiant est une
  // interjection — « d'accord, j'y vais » — et la coller au dernier debrief faisait relire
  // ce « d'accord » a la fin de la reponse. Elle a son propre bouton sur sa ligne.
  if (!e.id) return;
  if (e.id !== idReponse) { idReponse = e.id; texteReponse = ""; }
  texteReponse += e.texte || "";
}
function derniereReponse() { return texteReponse.trim(); }

function majBoutonLecture() {
  const b = document.getElementById("lire-ici");
  if (b) {
    b.setAttribute("aria-pressed", lectureLocale ? "true" : "false");
    b.title = lectureLocale ? "arrêter la lecture"
                            : "lire la dernière réponse sur cet appareil";
  }
  majBarreLecture();
}

// --- le bandeau de lecture : pause, reprise, retour au début -----------------------------
//
// Une lecture qu'on ne peut pas suspendre est une lecture qu'on coupe — et la reprendre,
// c'est la réentendre depuis le début. Sur un débrief d'une minute, on ne le fait pas : on
// laisse parler, ou on perd la réponse. Les commandes existaient pourtant, mais accrochées
// à la ligne de la réponse : il fallait la retrouver dans un flux qui défile, pendant que
// ça parle, sur un téléphone.
//
// D'où un bandeau fixe, au-dessus de la barre de saisie. Il couvre du flux, et c'est le prix
// assumé : pendant une lecture, c'est la seule chose qu'on cherche.
let lectureEnPause = false;    // suspendue ici, et reprenable où elle en est
let lectureParAzure = true;    // le son joue dans l'élément audio — donc pause et rembobinage
let texteEnLecture = "";       // ce qui se lit, pour le reprendre au début sans le rechercher
let genLecture = 0;            // la lecture courante : ce qui vient d'avant ne la commande pas
let phrasesEnLecture = [];     // le texte découpé, quand c'est la voix du navigateur qui parle
let phraseCourante = 0;        // laquelle se dit — la seule « position » que cette voix donne
let railTire = false;          // un doigt est posé sur le rail : la lecture ne repeint plus
// Le cran des flèches sur un son dont on connaît la durée. Dix secondes est la valeur de
// tous les lecteurs de podcast, et c'est à peu près une phrase parlée : on retrouve ce qu'on
// vient de manquer sans dépasser.
const SAUT_SECONDES = 10;

// Le bandeau vaut pour la lecture D'ICI, et pour celle du PC quand on est devant le PC. Sur
// un appareil distant, la lecture du PC a ses propres boutons sur sa ligne : y ajouter un
// bandeau qui pilote des haut-parleurs d'une autre pièce tromperait sur ce qu'on commande.
function lectureAMontrer() {
  if (lectureLocale) return "ici";
  if (lectureEnCours && !lireDeCeCote()) return "pc";
  return "";
}

// Les paliers. Pas un curseur : sur un téléphone, viser 1,4× sur un rail de 3 mm demande
// plus d'attention que de réécouter la phrase. Cinq valeurs qui tournent en boucle, un
// toucher par cran, et on entend immédiatement le résultat.
const VITESSES = [1, 1.25, 1.5, 1.75, 2];
let vitesseLecture = 1;
try {
  const gardee = parseFloat(localStorage.getItem("vitesse-lecture"));
  if (VITESSES.includes(gardee)) vitesseLecture = gardee;
} catch (_) {}

function libelleVitesse(v) {
  return (v === 1 ? "1" : String(v).replace(".", ",")) + "×";
}

// Appliquée À CHAUD sur l'élément audio : Azure rend un MP3, et changer `playbackRate`
// pendant qu'il joue accélère la phrase en cours sans la reprendre au début. La synthèse du
// navigateur, elle, fige sa vitesse au moment où l'utterance part — le changement vaut donc
// pour la phrase suivante, et on le dit plutôt que de laisser croire à un bouton mort.
function appliquerVitesse() {
  if (lecteur) { try { lecteur.playbackRate = vitesseLecture; } catch (_) {} }
}

function changerVitesse() {
  const i = VITESSES.indexOf(vitesseLecture);
  vitesseLecture = VITESSES[(i + 1) % VITESSES.length];
  try { localStorage.setItem("vitesse-lecture", String(vitesseLecture)); } catch (_) {}
  appliquerVitesse();
  if (lectureLocale && !lectureParAzure) {
    noteBarre("la voix du navigateur garde sa vitesse jusqu'à la phrase suivante");
  }
  majBarreLecture();
}

function majBarreLecture() {
  const barre = document.getElementById("lecture-barre");
  if (!barre) return;
  const ou = lectureAMontrer();
  barre.hidden = !ou;
  if (!ou) return;
  const ici = ou === "ici";
  const mettre = (id, cache) => {
    const b = document.getElementById(id);
    if (b) b.hidden = cache;
    return b;
  };
  // Le PC ne sait pas suspendre : sa voix est un flux déjà parti, qu'on ne peut
  // qu'interrompre. Un bouton pause qui couperait pour de bon serait un mensonge. Même
  // raison pour les flèches et pour la vitesse : rien à déplacer dans un son qui joue dans
  // une autre pièce, et dont on ne connaît ni la durée ni la position.
  const bp = mettre("lec-pause", !ici);
  if (bp) {
    bp.classList.toggle("reprendre", lectureEnPause);
    bp.title = lectureEnPause ? "reprendre là où on s'est arrêté"
                              : "mettre la lecture en pause";
    bp.setAttribute("aria-label", bp.title);
  }
  // « au début » ne sert plus QUE pour la lecture du PC. Ici, le rail le fait mieux : on y
  // va d'un geste, et au passage on peut viser autre chose que zéro.
  mettre("lec-debut", ici);
  mettre("lec-couper", false);
  const parPhrase = ici && !lectureParAzure;
  const br = mettre("lec-recul", !ici);
  const ba = mettre("lec-avance", !ici);
  if (br && ba) {
    // Le libellé dit la VRAIE unité. Un bouton « −10 s » sur la voix du navigateur
    // promettrait des secondes qu'on ne sait pas compter : de ce côté on recule d'une
    // phrase, et c'est ce qu'il faut annoncer.
    br.title = parPhrase ? "la phrase précédente" : "reculer de " + SAUT_SECONDES + " secondes";
    ba.title = parPhrase ? "la phrase suivante" : "avancer de " + SAUT_SECONDES + " secondes";
    br.setAttribute("aria-label", br.title);
    ba.setAttribute("aria-label", ba.title);
  }
  const bv = mettre("lec-vitesse", !ici);
  if (bv) {
    bv.textContent = libelleVitesse(vitesseLecture);
    bv.className = vitesseLecture > 1 ? "vite" : "";
    bv.title = "lire plus vite — actuellement " + libelleVitesse(vitesseLecture);
  }
  // Le rail vaut pour les DEUX voix d'ici, et pas seulement pour celle d'Azure. Il était
  // réservé au son dont on connaît la durée, au motif qu'une barre immobile ferait croire à
  // une lecture bloquée — c'est vrai, et la parade n'était pas de le cacher : du côté du
  // navigateur il se gradue en PHRASES, qu'on sait compter.
  mettre("lecture-piste", !ici);
  majJaugeLecture();
}

function mmss(secondes) {
  if (!isFinite(secondes) || secondes < 0) secondes = 0;
  const m = Math.floor(secondes / 60), r = Math.floor(secondes % 60);
  return m + ":" + (r < 10 ? "0" : "") + r;
}

// Peindre le rail, sans rien commander. Separe du reste pour une raison precise : pendant
// qu'un doigt glisse, on veut voir la cible AVANT d'y aller — c'est ce qui fait la
// difference entre viser et tatonner.
function peindreRail(part, dit, glisse) {
  const jauge = document.getElementById("lecture-jauge");
  if (!jauge) return;
  const cent = Math.min(100, Math.max(0, part * 100));
  if (!glisse) figerRail();
  for (const quoi of ["u", "b"]) {
    const n = jauge.querySelector && jauge.querySelector(quoi);
    if (n && n.style) n.style.transform = "translateX(" + cent.toFixed(3) + "%)";
  }
  if (jauge.setAttribute) jauge.setAttribute("aria-valuenow", String(Math.round(cent)));
  const temps = document.getElementById("lecture-temps");
  if (temps) temps.innerHTML = dit;
  if (jauge.setAttribute && dit) {
    jauge.setAttribute("aria-valuetext", String(dit).replace(/<[^>]*>/g, ""));
  }
}

// --- le rail avance entre deux nouvelles du son --------------------------------------------
// `timeupdate` ne parle que quatre fois par seconde : repeindre la barre a ce moment-la, c'est
// la voir sauter. Le navigateur la fait donc glisser seul sur toute la duree du son, et chaque
// nouvelle ne sert plus qu'a corriger sa VITESSE — la recaler d'un coup referait le saut.
let railGlisse = [], railDuree = 0;

function figerRail() {
  for (const a of railGlisse) { try { a.cancel(); } catch (_) {} }
  railGlisse = [];
}

// Rend vrai si la barre glisse ; faux si elle doit rester posee la ou en est le son.
function glisserRail() {
  if (!lectureParAzure || !lecteur || lecteur.paused || lecteur.ended
      || lecteur.readyState < 3) return false;      // le son attend le reseau : la barre aussi
  const duree = Number(lecteur.duration), ou = Number(lecteur.currentTime);
  if (!isFinite(duree) || duree <= 0 || !isFinite(ou)) return false;
  const vitesse = lecteur.playbackRate || 1;
  if (!railGlisse.length || railDuree !== duree
      || railGlisse.some(a => a.playState !== "running")) {
    figerRail();
    const jauge = document.getElementById("lecture-jauge");
    const noeuds = ["u", "b"].map(q => jauge && jauge.querySelector(q));
    if (!noeuds.every(n => n && n.animate)) return false;
    railDuree = duree;
    railGlisse = noeuds.map(n => n.animate(
      [{ transform: "translateX(0%)" }, { transform: "translateX(100%)" }],
      { duration: duree * 1000, fill: "both" }));
    for (const a of railGlisse) { a.currentTime = ou * 1000; a.playbackRate = vitesse; }
    return true;
  }
  const ecart = railGlisse[0].currentTime / 1000 - ou;
  for (const a of railGlisse) {
    if (Math.abs(ecart) > 0.4 * Math.max(1, vitesse)) {   // on s'est deplace dans la reponse
      a.currentTime = ou * 1000;
      a.playbackRate = vitesse;
    } else {
      a.updatePlaybackRate(Math.max(0.3 * vitesse,
        Math.abs(ecart) < 0.04 ? vitesse : vitesse - ecart));
    }
  }
  return true;
}

// Ou en est la lecture, dans l'unite que cette voix-la sait donner.
function ouEnEstLaLecture() {
  if (lectureParAzure && lecteur) {
    const duree = Number(lecteur.duration), ou = Number(lecteur.currentTime);
    const connue = isFinite(duree) && duree > 0;
    return { part: connue && isFinite(ou) ? Math.min(1, Math.max(0, ou / duree)) : 0,
             // Trois petits points tant qu'Azure synthetise : annoncer « 0:00 / 0:00 »
             // ressemble a un son vide, alors qu'il n'est simplement pas encore arrive.
             dit: connue ? "<b>" + mmss(ou) + "</b> / " + mmss(duree) : "…" };
  }
  if (phrasesEnLecture.length) {
    return { part: (phraseCourante + 1) / phrasesEnLecture.length,
             dit: "<b>phrase " + (phraseCourante + 1) + "</b> / " + phrasesEnLecture.length };
  }
  return { part: 0, dit: "" };
}

function majJaugeLecture() {
  const piste = document.getElementById("lecture-piste");
  if (!piste || piste.hidden) return;
  // Un doigt pose sur le rail gagne contre la lecture : sans ça, chaque `timeupdate`
  // ramenait la poignee sous le doigt a la position REELLE, et viser devenait impossible.
  if (railTire) return;
  const { part, dit } = ouEnEstLaLecture();
  const jauge = document.getElementById("lecture-jauge");
  if (jauge && jauge.classList) jauge.classList.toggle("phrases", !lectureParAzure);
  peindreRail(part, dit, glisserRail());
}

// --- se deplacer dans la reponse ---------------------------------------------------------

function allerA(part) {
  part = Math.min(1, Math.max(0, part));
  if (lectureParAzure && lecteur) {
    const duree = Number(lecteur.duration);
    if (isFinite(duree) && duree > 0) {
      try { lecteur.currentTime = part * duree; } catch (_) {}
    }
  } else if (phrasesEnLecture.length) {
    // La derniere phrase doit etre atteignable : `part === 1` tomberait hors du tableau.
    jouerPhrasesDepuis(Math.min(phrasesEnLecture.length - 1,
                                Math.floor(part * phrasesEnLecture.length)));
  }
  majJaugeLecture();
}

function decalerLecture(sens) {
  if (lectureParAzure && lecteur) {
    const duree = Number(lecteur.duration), ou = Number(lecteur.currentTime);
    if (!isFinite(ou)) return;
    let cible = Math.max(0, ou + sens * SAUT_SECONDES);
    // Rester un cheveu avant la fin : se poser exactement dessus declenche `ended`, donc
    // « avancer » couperait la lecture au lieu de la faire avancer.
    if (isFinite(duree) && duree > 0) cible = Math.min(duree - 0.05, cible);
    try { lecteur.currentTime = cible; } catch (_) {}
    majJaugeLecture();
  } else if (phrasesEnLecture.length) {
    jouerPhrasesDepuis(phraseCourante + sens);
  }
}

// Ou le doigt est tombe sur le rail, en fraction de sa largeur.
function partDuRail(ev) {
  const jauge = document.getElementById("lecture-jauge");
  if (!jauge || !jauge.getBoundingClientRect) return 0;
  const r = jauge.getBoundingClientRect();
  if (!r.width) return 0;
  const x = ev && ev.clientX != null ? ev.clientX
          : (ev && ev.touches && ev.touches[0] ? ev.touches[0].clientX : r.left);
  return Math.min(1, Math.max(0, (x - r.left) / r.width));
}

function basculerPauseLecture() {
  if (!lectureLocale) return;
  lectureEnPause = !lectureEnPause;
  if (lectureParAzure && lecteur) {
    try {
      // `lecteur.pause()` et NON `arreterAudio()` : celui-ci décroche `onended`, et la
      // promesse de lecture ne se résoudrait plus jamais.
      if (lectureEnPause) lecteur.pause();
      else { const p = lecteur.play(); if (p && p.catch) p.catch(() => {}); }
    } catch (_) {}
  } else {
    try { lectureEnPause ? speechSynthesis.pause() : speechSynthesis.resume(); } catch (_) {}
  }
  majBarreLecture();
}

function relancerLectureDebut() {
  if (!lectureLocale) return;
  lectureEnPause = false;
  if (lectureParAzure && lecteur) {
    // Rembobiner, sans toucher à la source ni aux rappels : la session audio d'iOS reste
    // acquise, donc le son repart sans nouvel appui et sans nouvelle synthèse Azure.
    try { lecteur.currentTime = 0; } catch (_) {}
    try { const p = lecteur.play(); if (p && p.catch) p.catch(() => {}); } catch (_) {}
  } else if (texteEnLecture) {
    // Le decoupage est refait s'il manque : « au debut » peut arriver apres un rejeu de la
    // page, ou apres une lecture d'Azure — dans les deux cas on n'a que le texte.
    if (!phrasesEnLecture.length) phrasesEnLecture = decouperPhrases(texteEnLecture);
    jouerPhrasesDepuis(0);
    return;
  }
  majJaugeLecture();
  majBarreLecture();
}

function couperDepuisBandeau() {
  if (lectureLocale) { couperLectureLocale(); libererSessionAudio(); return; }
  envoyerCmd({ cmd: "couper_lecture" });
}

function reprendreDepuisBandeau() {
  if (lectureLocale) { relancerLectureDebut(); return; }
  // Côté PC, « au début » est une relecture : le texte est gardé par l'agent, et une
  // seconde synthèse ne coûte que des caractères.
  envoyerCmd({ cmd: "relire", id: lectureEnCours || undefined });
}

(() => {
  const bp = document.getElementById("lec-pause");
  const bd = document.getElementById("lec-debut");
  const bc = document.getElementById("lec-couper");
  if (bp) bp.onclick = basculerPauseLecture;
  if (bd) bd.onclick = reprendreDepuisBandeau;
  if (bc) bc.onclick = couperDepuisBandeau;
  const bv = document.getElementById("lec-vitesse");
  if (bv) bv.onclick = changerVitesse;
  const br = document.getElementById("lec-recul");
  const ba = document.getElementById("lec-avance");
  if (br) br.onclick = () => decalerLecture(-1);
  if (ba) ba.onclick = () => decalerLecture(1);
  if (lecteur) {
    lecteur.ontimeupdate = () => {
      majJaugeLecture();
      // Entendue, pas seulement demandee : trois secondes de son, ou la fin si elle est plus
      // courte. `lecteurFin` dit que c'est bien la reponse qui joue, et non le silence qui
      // debloque l'element, ni la queue de la precedente.
      if (lecteurFin && lecteur.currentTime >= ECOUTE_MIN) marquerLue(ligneLue);
    };
    // La duree n'est connue qu'une fois les en-tetes du MP3 lus. Sans ces deux-la, le rail
    // restait a « … » pendant toute la premiere lecture : `timeupdate` ne part qu'avec le
    // son, et Safari ne le repete pas si rien ne change.
    lecteur.onloadedmetadata = majJaugeLecture;
    lecteur.ondurationchange = majJaugeLecture;
    // Le son qui attend le reseau, repart, ou change de vitesse : la barre suit aussitot.
    lecteur.onwaiting = lecteur.onplaying = lecteur.onpause = majJaugeLecture;
    lecteur.onseeked = lecteur.onratechange = majJaugeLecture;
  }

  // Le rail : on y tape, on y glisse, et les fleches du clavier l'actionnent aussi.
  const jauge = document.getElementById("lecture-jauge");
  if (!jauge || !jauge.addEventListener) return;
  jauge.addEventListener("pointerdown", (ev) => {
    railTire = true;
    if (jauge.classList) jauge.classList.add("tire");
    // La capture : sans elle, glisser hors du rail — ce qui arrive a tous les coups sur un
    // telephone — rend la poignee au document et le son se fige la ou le doigt est sorti.
    try { jauge.setPointerCapture(ev.pointerId); } catch (_) {}
    const part = partDuRail(ev);
    allerA(part);
    peindreRail(part, ouEnEstLaLecture().dit);
    if (ev.preventDefault) ev.preventDefault();
  });
  jauge.addEventListener("pointermove", (ev) => {
    if (!railTire) return;
    const part = partDuRail(ev);
    // Azure se deplace EN CONTINU : c'est un fichier, chercher coute presque rien et on
    // s'entend arriver. La voix du navigateur, elle, devrait relancer une phrase a chaque
    // pixel — on se contente donc de montrer la cible, et on n'y va qu'au lacher.
    if (lectureParAzure) allerA(part);
    peindreRail(part, lectureParAzure ? ouEnEstLaLecture().dit
      : "<b>phrase " + (Math.min(phrasesEnLecture.length,
                                 Math.floor(part * phrasesEnLecture.length) + 1) || 1)
        + "</b> / " + phrasesEnLecture.length);
  });
  const lacher = (ev) => {
    if (!railTire) return;
    railTire = false;
    if (jauge.classList) jauge.classList.remove("tire");
    if (!lectureParAzure) allerA(partDuRail(ev));
    majJaugeLecture();
  };
  jauge.addEventListener("pointerup", lacher);
  jauge.addEventListener("pointercancel", lacher);
  jauge.addEventListener("keydown", (ev) => {
    const k = ev && ev.key;
    if (k === "ArrowRight" || k === "ArrowUp") decalerLecture(1);
    else if (k === "ArrowLeft" || k === "ArrowDown") decalerLecture(-1);
    else if (k === "Home") allerA(0);
    else if (k === "End") allerA(1);
    else return;
    if (ev.preventDefault) ev.preventDefault();
  });
})();

const ECOUTE_MIN = 3;   // secondes de son a partir desquelles une reponse a ete ecoutee
function couperLectureLocale() {
  ligneLue = null;
  lectureLocale = false;
  lectureEnPause = false;
  phraseCourante = 0;
  genLecture++;
  arreterAudio();
  try { speechSynthesis.cancel(); } catch (_) {}
  majBoutonLecture();
}

function basculerLectureIci() {
  if (lectureLocale) { couperLectureLocale(); return; }
  debloquerLecture();            // dans l'appui, avant le moindre await
  const texte = derniereReponse();
  // Le dire plutot que de ne rien faire : un bouton qui reste inerte passe pour casse, et
  // « il n'y a rien a lire » est une reponse, pas une panne.
  if (!texte) { noteBarre("rien à lire : aucune réponse reçue pour l'instant"); return; }
  choisirVoix();
  lectureLocale = true;
  ligneLue = lignesVoix.get(idReponse) || null;
  majBoutonLecture();
  lireTexte(texte).then(bon => { if (!bon) couperLectureLocale(); });
}

if (lireDeCeCote()) {
  const b = document.getElementById("lire-ici");
  if (b) {
    b.hidden = false;
    // Pose explicitement plutot que laisse au HTML : l'etat du bouton et la variable qui
    // decide vraiment doivent partir du meme endroit, sinon ils divergent au premier oubli.
    b.setAttribute("aria-pressed", "false");
    b.onclick = basculerLectureIci;
  }
}

// --- dicter depuis CET appareil ----------------------------------------------------------
// Le telephone ENREGISTRE, le PC TRANSCRIT. C'est la deuxieme version de cette fonction, et
// la premiere merite d'etre racontee : elle s'appuyait sur la reconnaissance vocale du
// navigateur. Sur Android, ça marche. Sur iPhone, ça s'allume, ne demande aucune
// autorisation, n'entend rien, et ne dit rien — tout ce qui a ete tente pour la faire parler
// a echoue en silence. Un fichier audio, lui, ne peut pas mentir : ou il contient de la voix,
// ou il n'en contient pas, et dans les deux cas on le sait.
//
// Le gain va au-dela d'iOS. Le son passe par la MEME chaine que le micro du PC — Azure,
// Deepgram, le vocabulaire du projet, les sigles maison — et le texte entre dans la
// conversation comme une phrase entendue : decompte avant envoi, « retenir », retenue
// d'office pendant que Claude travaille. Rien de tout ça n'existait avec la reconnaissance du
// navigateur, qui rendait du texte a envoyer soi-meme.
//
// Appuyer, parler, appuyer. Pas de maintien : sur un ecran tactile, le doigt qui glisse d'un
// millimetre relache le bouton en pleine phrase, et un enregistrement coupe au milieu d'un
// mot ne se transcrit pas. Une minute et demie de garde-fou, pour l'appui qu'on oublie.
const peutEnregistrerIci = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia)
                        && typeof MediaRecorder !== "undefined";
const VOCAL_MAX_MS = 90000;
let enregistreur = null, fluxMicro = null, morceauxAudio = [], minuterieVocal = null;
let vocalEnCours = false, veilleLiaisonVocal = null;
let debutVocal = 0;   // quand l'enregistrement en cours a commence
let DELAI_SESSION_AUDIO = 60;   // le repit laisse a iOS pour rendre sa session audio
// Le temps laisse a `onstop` avant de considerer l'enregistreur perdu. `let` : un test
// verifie le deblocage sans avoir a dormir une seconde et demie.
let DELAI_GARDE_ARRET = 1500, gardeArret = null;
// L'enregistrement qui n'a pas pu partir. Il est GARDE : quelqu'un vient de parler trente
// secondes, et jeter ça parce que le reseau a hoquete est la pire chose que cette page
// puisse faire. Il repart tout seul au retour de la liaison.
let vocalEnAttente = null;   // { blob, type, quand, secondes }
let vocalInterrompu = "";    // la raison d'un arret subi, a dire avec l'echec qui suit
let envoiEnCours = null;     // de quoi abandonner la requete en vol
// --- ce qu'il faut pour que le micro SURVIVE a un aller-retour hors de l'application ------
//
// Le defaut vecu, encore : on dicte une fois, on quitte l'application, on y revient, et le
// micro ne repond plus. Il n'y a pas UNE cause mais une famille, et chacune a sa porte :
//   - une ouverture commencee avant le depart et resolue apres — iOS rend le micro bien apres
//     `getUserMedia` quand on a quitte entre-temps — demarrait un enregistrement sur un flux
//     mort, ou laissait un flux ouvert que personne ne tenait ;
//   - une piste rendue « muted » le temps que la session audio se remette d'aplomb etait
//     refusee comme « micro occupe » ;
//   - un `getUserMedia` qui ne repond ni oui ni non laissait le bouton inerte, sans un mot ;
//   - un enregistreur qui refuse de demarrer laissait le flux ouvert, donc le micro pris ;
//   - un contexte audio « interrupted » faisait passer un enregistrement bon pour muet, et on
//     le jetait ;
//   - une liaison revenue un dixieme de seconde apres l'appui etait refusee, ou coupee a la
//     troisieme seconde de parole.
// Chaque ouverture porte donc un numero : partir de la page en change, et ce qui se resout
// apres coup se voit perime, rend le flux, et ne demarre rien.
let generationVocal = 0;
let ouvertureVocal = false;      // une ouverture est en vol : ni une seconde, ni un arret
// Les echecs d'ouverture d'affilee, hors refus d'autorisation. Deux de suite, c'est que
// l'etat de capture de la page est casse, et seul un rechargement le remet d'aplomb.
let echecsMicro = 0;
let DELAI_OUVERTURE_MICRO = 6000;   // getUserMedia qui ne repond ni oui ni non : on tranche
let DELAI_DEMUTE = 1500;            // une piste muette a l'ouverture a ce temps pour revenir
let DELAI_ATTENTE_LIAISON = 3000;   // une liaison absente a l'appui a ce temps pour revenir
let DELAI_TOLERANCE_LIAISON = 2000; // une liaison qui tombe EN PARLANT a ce temps pour revenir
let DELAI_ENVOI_VOCAL = 120000;     // un envoi qui ne revient jamais ne bloque pas le bouton
let DELAI_RECHARGE_MICRO = 800;     // le temps de lire pourquoi la page se recharge
// Deux essais d'ouverture, pas un : voir le commentaire du `for` dans `ouvrirMicro`.
let ESSAIS_OUVERTURE = 2, DELAI_SECONDE_CHANCE = 250;
// En dessous, il n'y a rien a sauver : un entete de conteneur et deux trames. Au-dessus, il
// y a de la parole, et on ne la jette pas sur la foi d'une mesure qui a pu rater le debut.
let OCTETS_PAROLE = 8000;
// Le systeme a coupe la piste PENDANT qu'on parlait. Voyage avec l'enregistrement en cours.
let pisteMuetteVue = false, gardeMute = null;
// L'enregistrement est deja parti par `sendBeacon` au depart de la page : `onstop`, s'il
// finit par venir, ne doit pas l'envoyer une seconde fois.
let envoiAuDepart = false;

// La page RACONTE son micro a l'agent. Quand « le micro ne marche plus » arrive sur un
// telephone, personne n'est devant la console : sans ce recit, on ne sait ni si le micro a
// ete demande, ni ce qu'il a rendu, ni ou ça s'est arrete. Chaque etape part dans le journal
// de l'agent — quelques octets — et ce qui est dit socket fermee attend l'ouverture suivante.
let tracesEnAttente = [], numeroTrace = 0;
function tracerMicro(etape, detail) {
  // Numerotees, et ce n'est pas de la decoration. `readyState` MENT — c'est ecrit plus bas,
  // et ça vaut aussi pour les traces : `send()` sur une socket morte-mais-OPEN ne jette pas,
  // il remplit un tampon que personne ne videra. L'etape etait alors perdue SANS TRACE DE SA
  // PERTE, et le journal montrait un `getUserMedia a échoué` sans l'appui qui l'avait
  // demande — mesure faite : trois cas sur les journaux reels. Un numero qui saute se voit ;
  // un trou ne se voit pas. Et `bufferedAmount` dit, lui, si c'est vraiment parti.
  const n = ++numeroTrace;
  const ordre = { cmd: "trace",
                  texte: "micro · " + etape + (detail ? " — " + detail : "") + " · #" + n };
  if (socket && socket.readyState === 1) {
    try { socket.send(JSON.stringify(ordre)); if (!socket.bufferedAmount) return; } catch (_) {}
  }
  tracesEnAttente.push(ordre);
  // Large : une dictee entiere tient en une quinzaine d'etapes, et c'est justement quand la
  // liaison est absente longtemps qu'on a besoin de tout le recit, pas de sa fin.
  if (tracesEnAttente.length > 120) tracesEnAttente.shift();
}
function viderTraces() {
  const file = tracesEnAttente;
  tracesEnAttente = [];
  for (const o of file) {
    try { socket.send(JSON.stringify(o)); } catch (_) { tracesEnAttente.push(o); }
  }
}

// Peut-on envoyer, maintenant ? La question se pose AVANT d'ouvrir le micro et PENDANT qu'il
// enregistre — pas seulement au moment d'envoyer, qui est trop tard : la parole est deja
// dite, et le temps passe a la dire est perdu.
function liaisonVivante() {
  // `readyState` MENT. C'est tout le probleme : un telephone qui se verrouille, un portable
  // qui se met en veille, un reseau qui bascule — la socket est morte et le navigateur
  // affiche toujours OPEN, parfois pendant des minutes. On ouvrait donc le micro, on parlait
  // trente secondes, et on l'apprenait a l'arrivee. `perimee()` est la seule mesure qui ne
  // depende pas de ce que le navigateur croit : le serveur envoie un pouls toutes les 25 s,
  // son absence prolongee est un fait.
  return !!(socket && socket.readyState === WebSocket.OPEN) && !liaisonPerdue && !perimee();
}

// Un signal qu'on ne peut pas manquer : on est en train de parler, donc on ne regarde pas
// forcement l'ecran. La vibration n'existe pas sur iOS, mais elle ne coute rien a demander.
function alerterFort() {
  try { navigator.vibrate?.([120, 80, 120]); } catch (_) {}
}

// --- les deux petits sons du micro -------------------------------------------------------
//
// Pourquoi un son alors que le bouton change déjà d'allure : on appuie sur le micro PUIS on
// regarde ailleurs — c'est tout l'intérêt de parler plutôt que de taper. Le changement
// d'apparence a donc lieu sur un écran que personne ne regarde à cet instant, et un
// enregistrement qui n'a pas démarré ne se découvre qu'après la phrase, quand elle est
// perdue. C'est le même raisonnement que la vibration juste au-dessus, par l'autre sens.
//
// Synthétisés plutôt que servis en fichier, et ce n'est pas de la coquetterie : un fichier,
// c'est une requête de plus au moment précis où la liaison peut être en train de tomber, un
// cache à invalider, et un format à choisir pour Safari. Deux sinus et une enveloppe tiennent
// en quinze lignes, partent en deux millisecondes et ne dépendent de rien.
//
// La forme est celle qu'on reconnaît sans l'avoir apprise : deux notes qui MONTENT à
// l'ouverture, les deux mêmes qui DESCENDENT à la fermeture. Rien à mémoriser.
let ctxSons = null;

// WebKit refuse tout son qui ne descend pas d'un geste de l'utilisateur, et il le refuse en
// SILENCE : un contexte créé au chargement reste suspendu pour le reste de la session, sans
// la moindre erreur. On le crée donc au premier appui — qui est justement le geste qu'on
// sonorise. C'est la contrainte qui tient déjà « lire ici » éteint au chargement.
function reveillerSons() {
  const AC = (typeof AudioContext === "function" && AudioContext)
          || (typeof webkitAudioContext === "function" && webkitAudioContext);
  if (!AC) return null;
  try {
    if (!ctxSons || ctxSons.state === "closed") ctxSons = new AC();
    // « suspended » n'est pas le seul etat ou rien ne sort : iOS met le contexte en
    // « interrupted » quand on quitte l'application, et il y reste souvent au retour. On
    // reprend des que ce n'est pas « running », quel que soit le nom que WebKit donne a l'arret.
    if (ctxSons.state !== "running" && ctxSons.resume) {
      const p = ctxSons.resume();
      if (p && p.catch) p.catch(() => {});
    }
  } catch (_) { ctxSons = null; }
  return ctxSons;
}

// Rendre le contexte des sons quand on quitte la page. Un contexte garde a travers un
// aller-retour hors de l'application revient « interrupted » sur iOS, et parfois n'en sort
// plus : le petit son qui confirme l'ouverture du micro ne part plus — et c'est precisement
// ce son qu'on ecoute au lieu de regarder l'ecran. Un contexte NEUF, cree dans le geste
// suivant, est ce que WebKit accepte toujours.
function oublierSons() {
  if (!ctxSons) return;
  try { ctxSons.close(); } catch (_) {}
  ctxSons = null;
}

// Deux notes courtes. L'enveloppe n'est pas un ornement : une sinusoïde qui démarre et
// s'arrête net produit un clic, et sur un petit haut-parleur le clic s'entend plus que la
// note elle-même.
function sonMicro(ouvert) {
  const ctx = reveillerSons();
  if (!ctx) return false;
  const notes = ouvert ? [740, 1108] : [1108, 740];   // fa#5 → do#6, et l'inverse
  try {
    notes.forEach((hz, i) => {
      const debut = ctx.currentTime + i * 0.075;
      const fin = debut + 0.07;
      const o = ctx.createOscillator();
      const g = ctx.createGain();
      o.type = "sine";
      o.frequency.setValueAtTime(hz, debut);
      // Volume délibérément bas : c'est une confirmation, pas une alarme. Elle se place
      // sous une voix qui parle, elle ne la couvre pas.
      g.gain.setValueAtTime(0.0001, debut);
      g.gain.exponentialRampToValueAtTime(0.14, debut + 0.012);
      g.gain.exponentialRampToValueAtTime(0.0001, fin);
      o.connect(g); g.connect(ctx.destination);
      o.start(debut); o.stop(fin + 0.02);
    });
  } catch (_) { return false; }
  return true;
}

// Opus dans WebM la ou c'est possible (Chrome, Firefox), AAC dans MP4 sinon (Safari). Le PC
// decode les deux ; ce qui compte est de demander un format que CET appareil sait produire,
// sinon MediaRecorder leve a la construction et rien ne s'enregistre.
function mimeVocal() {
  const candidats = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"];
  for (const c of candidats) {
    try { if (MediaRecorder.isTypeSupported(c)) return c; } catch (_) {}
  }
  return "";
}

function majBoutonDictee() {
  const b = document.getElementById("dicter-ici");
  if (!b) return;
  b.setAttribute("aria-pressed", vocalEnCours ? "true" : "false");
  b.classList.toggle("envoi", vocalEnvoi);
  b.classList.toggle("ouverture", ouvertureVocal && !vocalEnCours);
  // Un enregistrement garde n'est pas une erreur de l'utilisateur, mais il attend quelque
  // chose de lui : le bouton le porte, pour qu'on ne l'oublie pas dans une note qui s'efface.
  b.classList.toggle("garde", !!vocalEnAttente && !vocalEnCours && !vocalEnvoi);
  // Le bandeau au-dessus de la barre suit l'envoi du vocal : l'infobulle d'un bouton ne se
  // lit pas sur un telephone, et c'est pourtant la seule chose qui disait que l'audio partait.
  majCogitation();
  majMesureCogitation();
  b.title = vocalEnCours ? "arrêter et envoyer l'enregistrement"
          : ouvertureVocal ? "le micro s'ouvre…"
          : vocalEnvoi ? "transcription en cours sur le PC — elle ira jusqu'au bout"
          : vocalEnAttente ? "un enregistrement attend la liaison — appuie pour réessayer"
          : "dicter avec le micro de cet appareil — appuie, parle, appuie";
}

function libererMicro() {
  if (fluxMicro) {
    try {
      fluxMicro.getTracks().forEach(t => { t.onended = t.onmute = t.onunmute = null; t.stop(); });
    } catch (_) {}
  }
  fluxMicro = null;
  enregistreur = null;
  clearTimeout(minuterieVocal);
  minuterieVocal = null;
  arreterMesureNiveau();
}

// --- entendre qu'on n'entend rien ---------------------------------------------------------
//
// Le defaut qu'on repare : un micro peut rendre un flux parfaitement valide et parfaitement
// MUET — session audio prise par la lecture, micro saisi par une autre application, page
// revenue de veille. Rien ne le signale : l'enregistrement se deroule, le fichier a la bonne
// taille, et c'est le PC qui annonce « rien compris » une fois la phrase finie. On parle
// trente secondes pour rien, et on l'apprend trop tard.
//
// On ecoute donc ce qu'on enregistre, pendant qu'on l'enregistre. Une mesure d'amplitude
// suffit : un micro mort rend exactement le point milieu, echantillon apres echantillon.
let ctxNiveau = null, analyseurNiveau = null, tamponNiveau = null;
let niveauVu = 0;             // l'amplitude maximale observee depuis le debut
let silencePrevenu = false;
// Sait-on mesurer, sur CET appareil ? Sans la reponse, un navigateur sans AudioContext
// verrait tous ses enregistrements declares muets : l'absence de mesure n'est pas un silence.
let mesureNiveauDispo = false;
// Combien de mesures on a reellement prises. Sans ce compte, un enregistrement trop court
// pour avoir ete observe passerait pour muet et serait jete — on jetterait de la parole sur
// une presomption, ce qui est exactement ce qu'on cherche a ne plus faire.
let mesuresNiveau = 0;
let minuterieNiveau = null;
// Cent millisecondes : assez fin pour attraper une syllabe, assez large pour ne rien couter.
let DELAI_NIVEAU_MS = 100;
// Une demi-seconde d'observation avant d'oser conclure au silence.
let MESURES_MIN = 5;
// 3 : au-dessus du bruit de fond numerique, bien en dessous d'un souffle. Mesure sur un micro
// de telephone, parler meme tout bas depasse 15.
let SEUIL_NIVEAU = 3;
// 3 s : le temps de poser sa voix. Prevenir au bout d'une seconde se declencherait sur
// quelqu'un qui reflechit avant de parler, ce qui est le cas le plus normal du monde.
let DELAI_SILENCE_MS = 3000;

function demarrerMesureNiveau(flux) {
  niveauVu = 0;
  mesuresNiveau = 0;
  silencePrevenu = false;
  mesureNiveauDispo = false;
  const AC = (typeof AudioContext === "function" && AudioContext)
          || (typeof webkitAudioContext === "function" && webkitAudioContext);
  if (!AC) return;                       // pas de mesure possible : on n'empeche rien
  try {
    ctxNiveau = new AC();
    if (ctxNiveau.resume) ctxNiveau.resume();
    analyseurNiveau = ctxNiveau.createAnalyser();
    analyseurNiveau.fftSize = 512;
    tamponNiveau = new Uint8Array(analyseurNiveau.fftSize);
    ctxNiveau.createMediaStreamSource(flux).connect(analyseurNiveau);
    mesureNiveauDispo = true;
    // Un intervalle a part, et plus serre que la veille de liaison : la question « est-ce
    // que ça entre » se pose en continu, pas toutes les demi-secondes.
    clearInterval(minuterieNiveau);
    minuterieNiveau = setInterval(surveillerNiveau, DELAI_NIVEAU_MS);
  } catch (_) { arreterMesureNiveau(); mesureNiveauDispo = false; }
}

function arreterMesureNiveau() {
  clearInterval(minuterieNiveau);
  minuterieNiveau = null;
  if (ctxNiveau) { try { ctxNiveau.close(); } catch (_) {} }
  ctxNiveau = null; analyseurNiveau = null; tamponNiveau = null;
}

// A-t-on observe assez longtemps pour affirmer que rien n'est entre ?
function micromuet() {
  return mesureNiveauDispo && mesuresNiveau >= MESURES_MIN && niveauVu < SEUIL_NIVEAU;
}

// Mesurer, et le DIRE pendant qu'il est encore temps d'agir. On ne coupe pas — quelqu'un peut
// parler bas, ou n'avoir pas encore commence — mais se taire pendant qu'une phrase se perd
// est precisement ce qu'on reproche a la version precedente.
function surveillerNiveau() {
  niveauInstantane();
  if (!vocalEnCours || silencePrevenu) return;
  if (!micromuet() || Date.now() - debutVocal <= DELAI_SILENCE_MS) return;
  silencePrevenu = true;
  alerterFort();
  noteBarre("le micro ne capte rien — vérifie qu'aucune autre application ne l'utilise, "
            + "appuie pour arrêter et réessayer", true);
}

// L'amplitude du dernier instant, 0 si on ne sait pas mesurer.
function niveauInstantane() {
  if (!analyseurNiveau || !tamponNiveau) return 0;
  // Un contexte qui ne tourne pas ne mesure rien : WebKit le cree « suspended » hors d'un
  // geste, et le laisse « interrupted » apres un passage en arriere-plan. Ses echantillons
  // valent alors tous 128 — le silence parfait — et la version precedente en concluait « le
  // micro est reste muet » et JETAIT un enregistrement parfaitement bon. Ne pas savoir
  // mesurer n'est pas un silence : la mesure ne compte pas, et on tente de reprendre.
  if (ctxNiveau && ctxNiveau.state && ctxNiveau.state !== "running") {
    try { const p = ctxNiveau.resume && ctxNiveau.resume(); if (p && p.catch) p.catch(() => {}); }
    catch (_) {}
    return 0;
  }
  try { analyseurNiveau.getByteTimeDomainData(tamponNiveau); } catch (_) { return 0; }
  let pic = 0;
  for (let i = 0; i < tamponNiveau.length; i++) {
    const ecart = Math.abs(tamponNiveau[i] - 128);
    if (ecart > pic) pic = ecart;
  }
  mesuresNiveau++;
  if (pic > niveauVu) niveauVu = pic;
  return pic;
}

async function demarrerVocal() {
  if (ouvertureVocal) return;
  const gen = ++generationVocal;
  ouvertureVocal = true;
  majBoutonDictee();
  tracerMicro("ouverture", (socket ? "socket " + socket.readyState : "sans socket")
              + (vocalEnAttente ? ", un vocal attend" : ""));
  try {
    await ouvrirMicro(gen);
  } finally {
    ouvertureVocal = false;
    majBoutonDictee();
  }
}

// Une ouverture qui echoue : on libere tout, on le dit, et on COMPTE. Le compte est ce qui
// rend la reparation durable : un micro que la page n'arrive plus a ouvrir deux fois de
// suite — flux muet qui ne revient pas, `getUserMedia` qui ne repond plus, enregistreur qui
// refuse de demarrer — est un etat de capture casse par l'aller-retour hors de
// l'application, et aucun appel de la page ne le repare. Seul un rechargement le fait : on
// le fait, plutot que de laisser appuyer dans le vide. Sauf s'il y a quelque chose a perdre.
function echecMicro(cause, compte = true) {
  libererMicro();
  vocalEnCours = false;
  majBoutonDictee();
  alerterFort();
  tracerMicro("échec", cause + (compte ? " (" + (echecsMicro + 1) + " de suite)" : ""));
  if (!compte) { noteBarre(cause, true); return; }
  echecsMicro++;
  if (echecsMicro >= 2 && peutRecharger()) {
    noteBarre(cause + " — deux échecs de suite : la page se recharge pour récupérer le micro",
              true);
    setTimeout(() => { try { location.reload(); } catch (_) {} }, DELAI_RECHARGE_MICRO);
    return;
  }
  noteBarre(cause + (echecsMicro >= 2
    ? " — recharge la page pour récupérer le micro (ce qui est dans la barre serait perdu)"
    : " — appuie pour réessayer"), true);
}

// Recharger ne se fait ni sur un brouillon ni sur une parole qui attend de partir.
function peutRecharger() {
  if (typeof location === "undefined" || typeof location.reload !== "function") return false;
  if (vocalEnAttente || vocalEnvoi) return false;
  const c = typeof champ !== "undefined" && champ;
  return !(c && (c.value || "").trim());
}

function avecDelai(promesse, ms, message) {
  if (!(ms > 0)) return promesse;
  return new Promise((resolve, reject) => {
    const t = setTimeout(() => {
      const e = new Error(message); e.name = "TimeoutError"; reject(e);
    }, ms);
    promesse.then(v => { clearTimeout(t); resolve(v); }, e => { clearTimeout(t); reject(e); });
  });
}

// Attendre qu'une piste muette se reveille. iOS rend souvent le micro « muted » au retour
// dans l'application, le temps de remettre sa session audio d'aplomb, et le demute dans la
// demi-seconde. Le refuser sur-le-champ — c'etait le cas — disait « micro occupe par une
// autre application » a quelqu'un qui n'en avait ouvert aucune.
function attendreDemute(pistes, ms) {
  return new Promise(resolve => {
    const vivante = () => pistes.some(t => !t.muted && t.readyState !== "ended");
    if (vivante()) return resolve(true);
    let fini = false, t = null, i = null;
    const conclure = ok => {
      if (fini) return;
      fini = true; clearTimeout(t); clearInterval(i);
      pistes.forEach(p => { p.onunmute = null; });
      resolve(ok);
    };
    t = setTimeout(() => conclure(vivante()), ms);
    i = setInterval(() => { if (vivante()) conclure(true); }, 50);
    pistes.forEach(p => { p.onunmute = () => conclure(true); });
  });
}

// Attendre une liaison qui revient. Au retour sur la page, la socket se rebranche en un
// dixieme de seconde ; l'appui sur le micro arrive souvent avant. Refuser sur-le-champ,
// c'etait dire « liaison coupee » a quelqu'un dont la liaison etait revenue avant qu'il ait
// fini de lire.
function attendreLiaison(ms) {
  return new Promise(resolve => {
    if (liaisonVivante()) return resolve(true);
    if (!(ms > 0)) return resolve(false);
    const debut = Date.now();
    const t = setInterval(() => {
      if (liaisonVivante()) { clearInterval(t); resolve(true); }
      else if (Date.now() - debut >= ms) { clearInterval(t); resolve(false); }
    }, 100);
  });
}

async function ouvrirMicro(gen) {
  // La lecture s'arrete AVANT qu'on demande le micro, et c'est tout sauf un detail d'ordre.
  //
  // iOS n'a qu'UNE session audio par page. Tant qu'un element <audio> tient la session en
  // lecture, le micro qu'on ouvre par-dessus rend un flux valide... et SILENCIEUX. Le
  // navigateur ne signale rien : l'enregistrement se deroule normalement, le fichier a la
  // bonne taille, et c'est le PC qui annonce « rien compris » trente secondes plus tard.
  // L'intention etait deja ecrite ici — mais la coupure venait APRES getUserMedia, donc
  // apres le moment ou elle servait. Ecouter une reponse puis dicter suffisait a perdre la
  // phrase, ce qui est exactement l'enchainement le plus naturel de l'application.
  couperLectureLocale();
  libererSessionAudio();
  // Un flux oublie — une ouverture interrompue, un enregistreur qui n'a pas demarre —
  // tiendrait le micro : iOS rend alors muets tous les suivants. Jamais deux flux.
  if (fluxMicro) libererMicro();
  // Une image de repit : iOS rend la session audio de facon asynchrone, et demander le micro
  // dans la foulee immediate retombe parfois sur l'ancienne categorie. `let`, comme les
  // autres delais de ce fichier : un test ne doit pas avoir a dormir pour verifier l'ordre.
  await new Promise(r => setTimeout(r, DELAI_SESSION_AUDIO));
  if (gen !== generationVocal) { tracerMicro("ouverture abandonnée", "avant la demande"); return; }
  // C'est CET appel qui fait apparaitre la demande d'autorisation. Et s'il est refuse, on le
  // sait tout de suite, avec la raison. Borne dans le temps : apres un aller-retour hors de
  // l'application, iOS repond parfois ni oui ni non — sans borne, le bouton restait inerte
  // et chaque appui redemandait dans le vide, en silence.
  //
  // DEUX essais, et c'est une mesure qui l'impose. Sur 301 appuis reels releves dans les
  // journaux, 26 n'ont rien transcrit, dont 4 echecs d'ouverture — tous juste apres un
  // aller-retour hors de l'application. Deux portaient `OverconstrainedError Invalid
  // constraint` alors que la demande est `{ audio: true }`, qui ne contraint RIEN : ce
  // n'est donc pas la demande qui est refusee, c'est la session de capture de WebKit qui
  // n'est pas encore revenue. Un `NotAllowedError` au meme endroit dit la meme chose —
  // l'autorisation, elle, etait accordee les 275 fois d'avant. Une seconde chance un quart
  // de seconde plus tard coute un quart de seconde ; ne pas la donner coute la phrase.
  let flux = null, dernier = null;
  for (let essai = 1; essai <= ESSAIS_OUVERTURE; essai++) {
    try {
      flux = await avecDelai(navigator.mediaDevices.getUserMedia({ audio: true }),
                             DELAI_OUVERTURE_MICRO, "le micro n'a pas répondu");
      dernier = null;
      break;
    } catch (e) {
      dernier = e;
      tracerMicro("getUserMedia a échoué", ((e && e.name) || "") + " " + ((e && e.message) || "")
                  + " (essai " + essai + "/" + ESSAIS_OUVERTURE + ")");
      if (essai >= ESSAIS_OUVERTURE) break;
      await new Promise(r => setTimeout(r, DELAI_SECONDE_CHANCE));
      if (gen !== generationVocal) {
        tracerMicro("ouverture abandonnée", "entre deux essais"); return;
      }
    }
  }
  if (dernier || !flux) {
    const nom = (dernier && dernier.name) || "";
    if (nom === "NotAllowedError" || nom === "SecurityError") {
      // Et ça COMPTE, desormais. L'ancienne version ne comptait pas ce refus — « ce n'est
      // pas une panne de la page » — donc le filet des deux echecs, celui qui recharge et
      // rend le micro, ne se declenchait jamais sur le seul cas ou il aurait servi. Le
      // message, lui, accusait l'utilisateur d'un refus d'autorisation qu'il n'avait pas
      // donne : la permission etait accordee, 275 fois sur 301.
      echecMicro("le système a refusé le micro — appuie pour réessayer ; si ça recommence, "
                 + "vérifie l'autorisation du micro pour ce site");
    } else if (nom === "TimeoutError") {
      echecMicro("le micro ne répond pas (" + Math.round(DELAI_OUVERTURE_MICRO / 1000)
                 + " s sans réponse du système)");
    } else {
      echecMicro("micro indisponible : " + (nom || dernier || "raison inconnue"));
    }
    return;
  }
  const pistes = (flux.getAudioTracks && flux.getAudioTracks()) || [];
  const etatPistes = pistes.map(t => (t.readyState || "?") + (t.muted ? "/muted" : "")
                                     + (t.label ? " " + t.label : "")).join(", ");
  if (gen !== generationVocal) {
    // On a quitte la page pendant que le systeme reflechissait. Ce flux n'a plus de
    // preneur : le rendre tout de suite, sinon il tient le micro jusqu'au rechargement.
    try { flux.getTracks().forEach(t => t.stop()); } catch (_) {}
    tracerMicro("ouverture abandonnée", "flux rendu (" + etatPistes + ")");
    noteBarre("l'ouverture du micro a été interrompue par le départ de la page — appuie "
              + "pour reparler", true);
    return;
  }
  fluxMicro = flux;
  morceauxAudio = [];
  tracerMicro("flux obtenu", pistes.length + " piste(s) : " + etatPistes);
  if (!pistes.length || pistes.every(t => t.readyState === "ended")) {
    echecMicro("le système a rendu un micro déjà fermé");
    return;
  }
  // Une piste muette a l'ouverture n'est pas encore un micro occupe : on lui laisse le
  // temps de se reveiller. Si elle reste muette, LA, c'est qu'une autre application le tient
  // — ou que la lecture n'a pas rendu la session.
  if (pistes.every(t => t.muted || t.readyState === "ended")) {
    const revenue = await attendreDemute(pistes, DELAI_DEMUTE);
    if (gen !== generationVocal) {
      libererMicro();
      tracerMicro("ouverture abandonnée", "pendant l'attente du réveil de la piste");
      return;
    }
    if (!revenue) {
      echecMicro("le micro est occupé par une autre application — ferme-la, ou coupe la "
                 + "lecture en cours, puis réessaie");
      return;
    }
    tracerMicro("piste réveillée");
  }
  const mime = mimeVocal();
  try {
    enregistreur = mime ? new MediaRecorder(flux, { mimeType: mime }) : new MediaRecorder(flux);
  } catch (e) {
    echecMicro("impossible d'enregistrer sur cet appareil : " + ((e && e.message) || e));
    return;
  }
  enregistreur.ondataavailable = ev => { if (ev.data && ev.data.size) morceauxAudio.push(ev.data); };
  enregistreur.onstop = () => {
    const type = (enregistreur && enregistreur.mimeType) || mime || "audio/webm";
    const blob = new Blob(morceauxAudio, { type });
    // Une derniere mesure AVANT de fermer le contexte : sur un enregistrement court, c'est
    // peut-etre la seule qu'on aura eue.
    niveauInstantane();
    const muetMesure = micromuet();
    clearTimeout(gardeArret);
    gardeArret = null;
    libererMicro();
    vocalEnCours = false;
    majBoutonDictee();
    tracerMicro("arrêt", blob.size + " octets, " + Math.round((Date.now() - debutVocal) / 1000)
                + " s, niveau max " + niveauVu + (muetMesure ? ", MUET" : "")
                + (pisteMuetteVue ? ", piste coupée en route" : ""));
    // Deja parti par `sendBeacon` au depart de la page. Le renvoyer ferait transcrire la
    // meme phrase deux fois, et Claude recevrait deux messages pour une parole.
    if (envoiAuDepart) {
      envoiAuDepart = false;
      tracerMicro("pas de second envoi", "la parole est partie au départ de la page");
      return;
    }
    if (!blob.size) { noteBarre("enregistrement vide — rien n'a été capté", true); return; }
    // La mesure ne decide plus seule de jeter. Mesure : deux enregistrements de 141 Ko en
    // 8 s et de 115 Ko en 7 s ont ete mis a la poubelle avec « rien n'a été capté ». Dans
    // les deux cas la piste avait ete coupee EN ROUTE — la mesure, qui demarre « suspended »
    // sur iOS, ne s'est reveillee que pendant la partie muette et a conclu sur elle. Un
    // fichier qui pese n'est pas un silence : on l'envoie, et c'est le PC qui tranche.
    if (muetMesure && (pisteMuetteVue || blob.size >= OCTETS_PAROLE)) {
      tracerMicro("muet à la mesure, envoyé quand même", blob.size + " octets");
      // Retenue plutot qu'affichee : `envoyerVocal` ecrit « envoi au PC… » dans la
      // milliseconde qui suit, et l'ecraserait. Elle se dira avec le verdict.
      vocalInterrompu = vocalInterrompu || "le micro a peut-être été coupé en route";
      envoyerVocal(blob, type);
      return;
    }
    // Silencieux d'un bout a l'autre : inutile de l'envoyer. Le PC repondrait « rien compris »
    // apres plusieurs secondes de transcription, et ce message-la ne dit pas quoi faire. On
    // nomme la cause ici, tout de suite, et la parole n'est pas gardee pour une reconnexion
    // qui ne changerait rien.
    if (muetMesure) {
      alerterFort();
      noteBarre("rien n'a été capté : le micro est resté muet pendant tout l'enregistrement. "
                + "Une autre application le tenait peut-être — réessaie", true);
      return;
    }
    envoyerVocal(blob, type);
  };
  enregistreur.onerror = ev => {
    noteBarre("l'enregistrement a échoué : " + ((ev && ev.error && ev.error.name) || "?"), true);
    arreterVocal();
  };
  // Une tranche par seconde : iOS a eu des versions qui rendaient un fichier vide quand
  // tout arrivait en un seul bloc a l'arret. Et ça dit, seconde apres seconde, que ça
  // enregistre vraiment.
  try {
    enregistreur.start(1000);
  } catch (e) {
    // `start()` peut JETER — flux deja inactif, session audio refusee — et il jetait hors
    // de tout `try` : le flux restait ouvert, donc le micro pris, et aucun message. L'appui
    // suivant refaisait exactement la meme chose. C'est l'une des portes du « ne marche
    // plus apres un aller-retour ».
    enregistreur = null;
    echecMicro("l'enregistreur refuse de démarrer : " + ((e && e.name) || e));
    return;
  }
  // Le systeme peut REPRENDRE le micro pendant qu'on parle — appel entrant, Siri, autre
  // application, retour de veille — sans que la page change de visibilite. La piste le dit.
  pistes.forEach(t => {
    t.onended = () => {
      if (!vocalEnCours || fluxMicro !== flux) return;
      tracerMicro("piste terminée pendant la dictée");
      interrompreVocal("le système a repris le micro");
    };
    // Et ici, le defaut le plus couteux de tous : cette piste coupee n'etait QUE notee.
    //
    // Le son de confirmation a deja sonne — il part apres `start()`, donc on l'a entendu —,
    // on parle, et le systeme reprend le micro : appel entrant, Siri, une autre application,
    // la lecture d'une reponse. Rien ne le disait. On finissait sa phrase dans le vide, et
    // on l'apprenait a l'arrivee, par un message rouge. C'est exactement « il y a la
    // notification sonore mais ça ne marche pas » : 12 occurrences dans les journaux.
    //
    // Mais on ne coupe pas sur-le-champ : iOS rend la piste muette une seconde au retour
    // dans l'application et la rend ensuite — c'est arrive 5 fois sur 12, et ces
    // enregistrements-la ont ete transcrits sans incident. On laisse donc le meme repit
    // qu'a l'ouverture, puis on tranche en le DISANT, et ce qui a ete dit avant la coupure
    // part quand meme : `interrompreVocal` garde l'enregistrement.
    t.onmute = () => {
      if (!vocalEnCours || fluxMicro !== flux) return;
      pisteMuetteVue = true;
      tracerMicro("piste muette pendant la dictée");
      clearTimeout(gardeMute);
      gardeMute = setTimeout(() => {
        gardeMute = null;
        if (!vocalEnCours || fluxMicro !== flux) return;
        if (pistes.some(p => !p.muted && p.readyState !== "ended")) return;
        tracerMicro("piste muette trop longtemps", DELAI_DEMUTE + " ms sans réveil");
        interrompreVocal("le système a coupé le micro pendant que tu parlais");
      }, DELAI_DEMUTE);
    };
    t.onunmute = () => {
      clearTimeout(gardeMute);
      gardeMute = null;
      tracerMicro("piste réveillée pendant la dictée");
    };
  });
  demarrerMesureNiveau(flux);
  clearTimeout(gardeMute);
  gardeMute = null;
  pisteMuetteVue = false;
  envoiAuDepart = false;
  debutVocal = Date.now();
  vocalEnCours = true;
  echecsMicro = 0;
  majBoutonDictee();
  // Ici et pas au clic : le clic dit ce qu'on a demandé, ce son-ci dit que ça ENREGISTRE
  // vraiment. Entre les deux il y a l'autorisation du micro, un flux à ouvrir et un
  // MediaRecorder à construire, et chacun peut échouer. Un son qui part sur l'intention
  // serait une confirmation fausse, c'est-à-dire pire que pas de son du tout.
  sonMicro(true);
  tracerMicro("enregistre", (enregistreur.mimeType || mime || "format par défaut")
              + (ctxNiveau ? ", mesure " + ctxNiveau.state : ", sans mesure"));
  noteBarre("j'écoute (" + (enregistreur.mimeType || mime || "format par défaut")
            + ") — appuie à nouveau pour envoyer");
  minuterieVocal = setTimeout(() => { if (vocalEnCours) arreterVocal(); }, VOCAL_MAX_MS);
  // La surveillance, seconde apres seconde. C'est le coeur de la correction : la liaison peut
  // tomber PENDANT qu'on parle, et jusqu'ici rien ne le disait — on parlait trente secondes,
  // on appuyait, et on apprenait a ce moment-la que rien ne partirait. Une demi-seconde de
  // detection valait mieux que trente secondes de parole perdue.
  clearInterval(veilleLiaisonVocal);
  let tics = 0, liaisonMorteDepuis = 0;
  veilleLiaisonVocal = setInterval(() => {
    if (!vocalEnCours) return;
    // L'enregistrement peut mourir sous nos pieds sans que la page change de visibilite : le
    // systeme reprend le micro, l'enregistreur se fige. Regarder ne coute rien, et c'est ce
    // qui rend le bouton de nouveau utilisable sans attendre un retour sur la page.
    if (!dicteeVivante()) { assainirDictee("l'enregistrement s'est arrêté tout seul"); return; }
    if (!liaisonVivante()) {
      // Une liaison qui tombe en parlant n'est pas encore une liaison perdue : une socket
      // zombie detectee au retour sur la page se rebranche en un dixieme de seconde, et
      // l'audio part en HTTP de toute facon. Couper sur-le-champ, c'etait couper quelqu'un a
      // sa troisieme seconde pour une liaison deja revenue.
      if (!liaisonMorteDepuis) liaisonMorteDepuis = Date.now();
      if (Date.now() - liaisonMorteDepuis >= DELAI_TOLERANCE_LIAISON) {
        interrompreVocal("la liaison est tombée pendant que tu parlais");
      }
      return;
    }
    liaisonMorteDepuis = 0;
    // Toutes les cinq secondes, on ne se contente pas de regarder : on demande. Sans ça, une
    // socket morte en silence pendant qu'on parle ne serait vue qu'au bout de 70 s d'absence
    // de pouls — c'est-a-dire apres l'enregistrement, donc trop tard. Interroger coute une
    // trame de quelques octets ; se taire coute la phrase entiere.
    if (++tics % 10 === 0) sonder("vérification pendant que tu parles");
  }, 500);
}

// Couper court, en gardant ce qui a deja ete dit. « arreterVocal » est le geste normal — on a
// fini de parler ; celle-ci est l'accident, et les deux ne se lisent pas pareil a l'ecran.
function interrompreVocal(pourquoi) {
  if (!vocalEnCours) return;
  clearInterval(veilleLiaisonVocal);
  veilleLiaisonVocal = null;
  alerterFort();
  // La raison est RETENUE plutot qu'affichee tout de suite : l'envoi qui suit va echouer —
  // c'est bien pourquoi on interrompt — et son message ecraserait celui-ci. Or « arrête de
  // parler » est la phrase qui compte : on est en train de parler quand elle arrive. Les
  // deux sont donc dits ensemble, en une fois.
  vocalInterrompu = pourquoi;
  tracerMicro("interrompu", pourquoi);
  noteBarre(pourquoi + " — arrête de parler, ce que tu as dit est gardé.", true);
  arreterVocal();            // onstop garde l'enregistrement et tentera l'envoi
}

// --- le micro doit survivre a un aller-retour hors de la page -----------------------------
//
// Le defaut repare ici : on dicte, on bascule ailleurs sur le telephone, on revient — et le
// bouton ne repond plus. L'onglet a ete GELE. L'OS a repris le micro, MediaRecorder est mort
// sans jamais emettre `onstop`, et `vocalEnCours` est reste a `true`. Le bouton proposait
// donc « arreter et envoyer » ; l'appui appelait `stop()` sur un enregistreur qui ne
// repondrait plus jamais, et rien ne se debloquait. Seul un rechargement de la page — quitter
// la conversation et y revenir — remettait les compteurs a zero.
//
// Trois reparations, parce que le defaut a trois portes :
//   1. PARTIR proprement : quitter la page pendant un enregistrement l'arrete et l'envoie.
//      Ce qui a ete dit avant le depart est sauve, et aucun zombie ne reste derriere.
//   2. REVENIR propre : au retour, un enregistrement qui se croit en cours alors que son flux
//      ou son enregistreur est mort est solde sur-le-champ.
//   3. Ne jamais dependre de `onstop` : un enregistreur qui ne rend pas la main est double
//      par un garde-temps, sinon le point 1 herite exactement du meme blocage.

// Le flux capte-t-il encore vraiment ? Une piste `ended` ne reviendra pas, et un enregistreur
// qui n'est plus `recording` ne rendra plus de donnees.
function dicteeVivante() {
  if (!vocalEnCours) return true;
  const etat = enregistreur && enregistreur.state;
  if (etat && etat !== "recording" && etat !== "paused") return false;
  const pistes = (fluxMicro && fluxMicro.getAudioTracks && fluxMicro.getAudioTracks()) || [];
  if (!pistes.length) return false;
  return pistes.some(t => t.readyState !== "ended");
}

// Solder un enregistrement mort. On NE tente PAS de recuperer le son : ce qui a ete capte
// avant le gel est au mieux un fragment, et le presenter comme une phrase complete serait
// pire que de le perdre. Ce qu'on garantit, c'est que le bouton redevient utilisable tout de
// suite — sans rechargement.
function assainirDictee(pourquoi) {
  if (!vocalEnCours || dicteeVivante()) return false;
  tracerMicro("assaini", pourquoi || "au retour sur la page");
  clearInterval(veilleLiaisonVocal);
  veilleLiaisonVocal = null;
  if (enregistreur) { try { enregistreur.onstop = null; enregistreur.stop(); } catch (_) {} }
  libererMicro();
  vocalEnCours = false;
  silencePrevenu = false;
  majBoutonDictee();
  noteBarre((pourquoi || "l'enregistrement s'est arrêté pendant que tu étais ailleurs")
            + " — le micro est de nouveau prêt, appuie pour reparler", true);
  return true;
}

// Partir : on ferme nous-memes, pendant qu'on le peut encore. Ce qui est en vol est perime,
// ce qui enregistre s'arrete et part, et le contexte des sons est rendu — un contexte garde
// a travers l'absence revient « interrupted » et ne joue plus.
function quitterLaPage(comment) {
  tracerMicro(comment, vocalEnCours ? "en pleine dictée" : ouvertureVocal ? "pendant l'ouverture"
              : vocalEnvoi ? "pendant l'envoi" : "au repos");
  if (ouvertureVocal) generationVocal++;
  if (vocalEnCours) { sauverAuDepart(); arreterVocal(); }
  oublierSons();
}

// Partir en pleine dictee emportait la phrase, sans un mot. Mesure sur 301 appuis reels :
// 9 pertes ou le micro avait bien demarre et ou PLUS RIEN n'est trace ensuite — ni arret,
// ni envoi — et cinq d'entre elles se terminent sur « pagehide — en pleine dictée ».
//
// La raison : `arreterVocal()` attend `onstop`, qui est asynchrone, et `envoyerVocal` attend
// un `fetch`, qui l'est davantage. Une page qu'iOS range dans son cache arriere n'a ni l'un
// ni l'autre — elle est gelee entre les deux. On ne peut donc pas attendre.
//
// Mais on n'a pas besoin d'attendre : l'enregistreur rend une tranche par seconde, donc
// `morceauxAudio` contient DEJA tout sauf la seconde entamee. `sendBeacon` existe
// exactement pour cet instant — il part de facon synchrone et le navigateur s'engage a le
// livrer meme si la page meurt juste apres. Ce qu'on perd au pire, c'est la seconde en
// cours : celle ou on est deja en train de partir.
function sauverAuDepart() {
  envoiAuDepart = false;
  if (!morceauxAudio.length) return false;
  if (typeof navigator === "undefined" || typeof navigator.sendBeacon !== "function") {
    tracerMicro("envoi au départ impossible", "sendBeacon absent de ce navigateur");
    return false;
  }
  try {
    const type = (enregistreur && enregistreur.mimeType) || mimeVocal() || "audio/webm";
    const blob = new Blob(morceauxAudio, { type });
    // Rien a sauver : une tranche d'entete, pas une phrase. L'envoyer ferait repondre
    // « rien compris » a quelqu'un qui n'a rien dit.
    if (blob.size < OCTETS_PAROLE) return false;
    const ext = /mp4|m4a|aac/.test(type) ? "m4a" : /ogg/.test(type) ? "ogg"
              : /wav/.test(type) ? "wav" : "webm";
    const corps = new FormData();
    corps.append("audio", blob, "vocal." + ext);
    // Meme chemin relatif que `envoyerVocal` : derriere le proxy du tableau, l'absolu
    // viserait la racine du proxy.
    envoiAuDepart = !!navigator.sendBeacon(
      location.pathname.replace(/\/$/, "") + "/audio", corps);
    tracerMicro("envoi au départ de la page", blob.size + " octets, "
                + (envoiAuDepart ? "pris en charge" : "REFUSÉ par le navigateur"));
    // Ecrite maintenant, lue AU RETOUR. La page part : personne ne regarde cette ligne a
    // l'instant ou elle s'ecrit, mais elle est encore la quand on revient — et c'est
    // exactement le moment ou l'on se demande si la phrase est partie. Le texte transcrit,
    // lui, arrive par le flux comme d'habitude : le beacon n'a pas de reponse a rendre.
    noteBarre(envoiAuDepart
      ? "tu es parti en pleine dictée — ce que tu avais dit est parti au PC, la transcription "
        + "arrivera dans la barre"
      : "tu es parti en pleine dictée et le navigateur a refusé d'envoyer ce que tu avais dit "
        + "— il faut le redire", !envoiAuDepart);
  } catch (e) {
    envoiAuDepart = false;
    tracerMicro("envoi au départ impossible", (e && e.message) || String(e));
  }
  return envoiAuDepart;
}

// Revenir : le filet. Si la sortie n'a pas pu se faire — onglet tue sans preavis — c'est ici
// que le blocage se defait.
function revenirSurLaPage(comment) {
  tracerMicro(comment, vocalEnCours ? "une dictée se croit en cours"
              : vocalEnvoi ? "un envoi est en vol" : vocalEnAttente ? "un vocal attend" : "au repos");
  assainirDictee();
}

if (typeof addEventListener === "function") {
  // Partir : on ferme nous-memes, pendant qu'on le peut encore. `hidden` arrive AVANT le gel
  // sur telephone, `pagehide` couvre la fermeture et le cache arriere/avant.
  addEventListener("visibilitychange", () => {
    if (typeof document === "undefined") return;
    if (document.visibilityState === "hidden") { quitterLaPage("page cachée"); return; }
    revenirSurLaPage("page visible");
  });
  addEventListener("pagehide", () => quitterLaPage("pagehide"));
  // Restauration depuis le cache arriere/avant : la page revient telle quelle, et certains
  // retours ne passent pas par `visibilitychange`.
  addEventListener("pageshow", e => { if (e && e.persisted) revenirSurLaPage("pageshow"); });
}

function arreterVocal() {
  clearInterval(veilleLiaisonVocal);
  veilleLiaisonVocal = null;
  // Le son de fermeture part ici, et pas seulement sur l'appui : on arrive aussi dans cette
  // fonction par la durée maximale et par une liaison qui tombe. Ces fois-là sont justement
  // celles où on ne regarde pas l'écran, et où apprendre que le micro s'est refermé compte
  // le plus.
  if (vocalEnCours) sonMicro(false);
  if (!enregistreur) { vocalEnCours = false; libererMicro(); majBoutonDictee(); return; }
  // Un enregistreur gele ne JETTE pas : il accepte `stop()` et ne rappelle jamais. Sans ce
  // garde-temps, le `catch` ci-dessous ne sert a rien et l'etat reste bloque pour de bon.
  const mort = enregistreur;
  clearTimeout(gardeArret);
  gardeArret = setTimeout(() => {
    gardeArret = null;
    if (!vocalEnCours || enregistreur !== mort) return;
    libererMicro();
    vocalEnCours = false;
    majBoutonDictee();
    tracerMicro("enregistreur figé", "stop() sans réponse en " + DELAI_GARDE_ARRET + " ms");
    noteBarre("le micro n'a pas rendu la main — il est réinitialisé, appuie pour reparler",
              true);
  }, DELAI_GARDE_ARRET);
  try { enregistreur.stop(); }          // onstop fait le reste
  catch (_) { libererMicro(); vocalEnCours = false; majBoutonDictee(); }
}

async function envoyerVocal(blob, type) {
  vocalEnvoi = true;
  majBoutonDictee();
  noteBarre("envoi au PC pour transcription…");
  const controle = typeof AbortController === "function" ? new AbortController() : null;
  envoiEnCours = controle;
  // Un envoi qui ne revient jamais — page gelee en plein transfert, requete avalee par le
  // reseau — laissait le bouton en « transcription en cours » pour toujours, et l'appui
  // suivant ANNULAIT au lieu d'enregistrer. Passe ce delai, c'est un echec de transport : la
  // parole est gardee et repartira.
  let expire = false;
  const garde = controle
    ? setTimeout(() => { expire = true; try { controle.abort(); } catch (_) {} }, DELAI_ENVOI_VOCAL)
    : null;
  tracerMicro("envoi", blob.size + " octets");
  try {
    const corps = new FormData();
    const ext = /mp4|m4a|aac/.test(type) ? "m4a" : /ogg/.test(type) ? "ogg"
              : /wav/.test(type) ? "wav" : "webm";
    corps.append("audio", blob, "vocal." + ext);
    // Relatif au chemin de la page, comme les images : derriere un proxy, l'absolu viserait
    // la racine du proxy.
    const r = await fetch(location.pathname.replace(/\/$/, "") + "/audio",
                          { method: "POST", body: corps,
                            signal: controle ? controle.signal : undefined });
    // Le socle redirige vers sa page de connexion quand la session est tombee. fetch SUIT la
    // redirection et rend un 200 avec du HTML : pris pour un succes, c'etait un vocal qui
    // partait dans le vide sans un mot. Verifie en rejouant la chaine sans cookie.
    const typeReponse = (r.headers && r.headers.get("content-type")) || "";
    if (r.redirected || (r.ok && !/json/.test(typeReponse))) {
      throw new Error("la session du socle a expiré : reconnecte-toi sur le tableau de bord, "
                      + "puis réessaie");
    }
    const d = await r.json().catch(() => ({}));
    if (!r.ok || d.erreur) {
      const refus = new Error(d.erreur || `envoi refusé (${r.status})`);
      // Le serveur a REPONDU. Ces codes-la disent que l'enregistrement lui-meme ne convient
      // pas — vide, trop court, trop lourd, illisible, rien compris — et le renvoyer donnerait
      // exactement le meme verdict. On marque donc le refus comme definitif : le garder en
      // promettant qu'« il repartira a la reconnexion » etait un mensonge, et pire, il laissait
      // le bouton micro en mode « renvoyer ». L'appui suivant relancait le vieux vocal au lieu
      // d'en commencer un neuf — on croyait enregistrer, et rien ne partait.
      refus.definitif = [400, 413, 415, 422].indexOf(r.status) >= 0;
      throw refus;
    }
    // Le texte n'est PAS pris ici : il arrive par le flux d'evenements, comme une dictee du
    // PC, et c'est ce chemin-la qui remplit la barre. Deux sources pour un meme texte
    // finiraient par l'ecrire deux fois. Mais on DIT que ça a marche, et par
    // qui : un vocal qui reussit sans un mot ressemble a un vocal perdu.
    vocalEnAttente = null;
    // La raison d'une coupure SUBIE se dit AVEC le succes, pas a sa place. Sans ça elle
    // etait ecrasee un dixieme de seconde plus tard par « envoi au PC… », puis par
    // « transcrit par… » : on apprenait que ça avait marche sans jamais savoir que le
    // systeme avait coupe le micro en route — donc sans savoir que la phrase est tronquee,
    // ni pourquoi Claude repond a cote. C'est le meme raisonnement que pour l'echec juste
    // en dessous, et il vaut encore plus quand ça reussit : personne ne va chercher.
    const coupe = vocalInterrompu;
    vocalInterrompu = "";
    tracerMicro("transcrit", (d.moteur || "?") + (d.secondes ? ", " + d.secondes + " s" : ""));
    noteBarre((coupe ? coupe + " — ce qui a été dit avant est parti, " : "")
              + `transcrit par ${d.moteur || "le PC"}`
              + (d.secondes ? ` — ${d.secondes} s de parole` : ""));
  } catch (e) {
    // Une coupure qui ne vient pas du garde-temps : plus personne n'abandonne la requete
    // a la main depuis que l'appui n'annule plus, mais un abandon venu d'ailleurs n'est
    // pas un echec a raconter.
    if (e && e.name === "AbortError" && !expire) return;
    const cause = vocalInterrompu
      || (expire ? "l'envoi n'a pas abouti en " + Math.round(DELAI_ENVOI_VOCAL / 1000) + " s"
                 : ((e && e.message) || String(e)));
    tracerMicro("envoi en échec", cause);
    vocalInterrompu = "";
    alerterFort();
    if (e && e.definitif) {
      // Refus definitif : rien a garder, rien a reessayer a l'identique. Le micro reste
      // LIBRE, pour que l'appui suivant soit un nouvel enregistrement et pas la relance du
      // precedent.
      vocalEnAttente = null;
      majBoutonDictee();
      noteBarre(cause + " — rien n'a été envoyé à Claude. Appuie sur le micro pour "
                + "recommencer.", true);
      return;
    }
    // Un echec de TRANSPORT, lui, ne jette RIEN. Quelqu'un vient de parler : reperdre ça
    // parce que le reseau a hoquete serait le pire service a lui rendre. L'enregistrement
    // attend, et repart seul des que la liaison revient.
    vocalEnAttente = { blob, type, quand: Date.now() };
    // Un seul message, qui dit la cause ET ce qu'il advient de la parole. Quand l'arret a ete
    // subi, sa raison passe devant : elle explique pourquoi on s'est fait couper.
    noteBarre(cause + " — arrête de parler. Ce que tu as dit est GARDÉ : il repartira "
              + "à la reconnexion, ou appuie sur le micro pour réessayer.", true);
  } finally {
    clearTimeout(garde);
    envoiEnCours = null;
    vocalEnvoi = false;
    majBoutonDictee();
  }
}

// Reessayer ce qui attend. Appele au retour de la liaison, et par un appui sur le micro —
// parce qu'attendre sans pouvoir rien tenter est insupportable.
async function renvoyerVocalEnAttente() {
  if (!vocalEnAttente || vocalEnvoi) return;
  if (!liaisonVivante()) {
    noteBarre("toujours pas de liaison — l'enregistrement reste gardé", true);
    return;
  }
  const { blob, type } = vocalEnAttente;
  vocalEnAttente = null;
  majBoutonDictee();
  await envoyerVocal(blob, type);
}

async function basculerDicteeIci() {
  // Dans le GESTE, avant tout `await` : WebKit n'accorde le son qu'a un contexte cree ou
  // repris pendant un geste de l'utilisateur. Le petit son de confirmation part plus tard,
  // quand ça enregistre vraiment — mais le droit de le jouer se prend ici.
  reveillerSons();
  tracerMicro("appui", (vocalEnCours ? "dictée en cours" : ouvertureVocal ? "ouverture en vol"
              : vocalEnvoi ? "envoi en cours" : vocalEnAttente ? "un vocal attend" : "au repos")
              + ", liaison " + (liaisonVivante() ? "vivante" : "absente"));
  if (vocalEnCours) {
    // Un enregistrement qui se croit en cours alors que son flux est mort — le systeme a
    // repris le micro sans que la page change de visibilite — est solde, et l'appui vaut
    // pour ce qu'il voulait dire : parler. On rouvre dans la foulee.
    if (!assainirDictee("l'enregistrement s'était arrêté tout seul")) { arreterVocal(); return; }
  }
  // Une ouverture est en vol : un second appui n'en lance pas une deuxieme — deux flux, et
  // iOS rend le second muet — et ne l'annule pas non plus. Il dit ou on en est.
  if (ouvertureVocal) { noteBarre("le micro s'ouvre… un instant"); return; }
  // L'envoi est en cours : on attend, et cet appui ne jette RIEN. Il annulait, et c'etait
  // une mauvaise idee deux fois. D'abord parce que ça ne marchait pas : le serveur finit
  // souvent de transcrire avant de voir la coupure, son texte remonte par le flux, et il
  // fallait une fenetre de refus de dix secondes pour le rattraper — un garde-fou qui
  // rattrapait un geste dont personne ne voulait. Ensuite parce que la parole n'est pas
  // ce qu'on jette : un texte qu'on regrette s'efface dans la barre, en le voyant, sans
  // course contre un aller-retour reseau. Une transcription partie va jusqu'au bout.
  // Mais l'appui doit s'ARRETER ici : sans ce retour il tombait sur le chemin d'ouverture
  // et demarrait un second enregistrement pendant que le premier se transcrivait.
  if (vocalEnvoi) {
    noteBarre("transcription en cours sur le PC — elle arrive dans la barre");
    return;
  }
  // Un enregistrement garde attend son tour : le geste sert a le renvoyer, pas a en empiler
  // un second par-dessus.
  if (vocalEnAttente) { renvoyerVocalEnAttente(); return; }
  // Sans https, Safari refuse le micro — et il le refuse en silence, ce qui se lit comme
  // « la page est cassee ». On teste avant, et on le DIT.
  if (!globalThis.isSecureContext) {
    noteBarre("le micro de cet appareil demande une connexion sécurisée : ouvre la page "
              + "en https plutôt qu'en http", true);
    return;
  }
  // Le dire AVANT, pas apres. Ouvrir le micro alors que la liaison est deja tombee, c'est
  // laisser quelqu'un parler une minute pour rien : c'est arrive, et c'est precisement ce
  // qu'on refuse ici. Mais une liaison absente a l'appui est souvent une liaison qui
  // REVIENT — on sort de veille, la socket se rebranche en un dixieme de seconde. On lui
  // laisse ce temps, en le disant, avant de refuser.
  if (!liaisonVivante()) {
    noteBarre("la liaison revient… le micro s'ouvrira dès qu'elle répond");
    rebrancherMaintenant("ouverture du micro");
    const revenue = await attendreLiaison(DELAI_ATTENTE_LIAISON);
    if (!revenue) {
      alerterFort();
      tracerMicro("refusé", "liaison absente après " + DELAI_ATTENTE_LIAISON + " ms");
      noteBarre("liaison coupée — inutile de parler pour l'instant, ça ne partirait pas. "
                + "Réessaie dès que la connexion revient.", true);
      return;
    }
    if (vocalEnCours || ouvertureVocal) return;   // lance entre-temps par un autre chemin
  } else {
    // La liaison a l'air bonne — mais « a l'air » ne suffit pas pour un geste qui engage une
    // minute de parole. On POSE la question au serveur au moment ou l'on ouvre le micro. La
    // reponse arrive en quelques centiemes ; si elle ne vient pas, la sonde rebranche, et la
    // surveillance de l'enregistrement tolere la reprise avant d'interrompre.
    sonder("ouverture du micro");
  }
  demarrerVocal();
}

// Pourquoi cet appareil ne peut pas enregistrer, quand il ne peut pas. Un bouton qui
// disparait ne s'explique pas ; un bouton qui refuse en disant pourquoi, si. Les deux causes
// qu'on rencontre vraiment : une page servie en http — Safari retire alors mediaDevices tout
// entier, sans erreur — et un navigateur trop vieux pour MediaRecorder.
function pourquoiPasDEnregistrement() {
  if (!globalThis.isSecureContext) {
    return "le micro demande une page en https : ouvre le socle par son adresse https, "
         + "pas par l'adresse IP";
  }
  if (!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia)) {
    return "ce navigateur ne donne pas accès au micro (mediaDevices absent)";
  }
  if (typeof MediaRecorder === "undefined") {
    return "ce navigateur ne sait pas enregistrer (MediaRecorder absent) — iOS 14.5 au moins";
  }
  return "";
}

{
  const b = document.getElementById("dicter-ici");
  if (b) {
    b.hidden = false;
    b.setAttribute("aria-pressed", "false");
    if (peutEnregistrerIci) {
      b.onclick = basculerDicteeIci;
    } else {
      // Visible mais explicite : l'appui dit la cause au lieu de ne rien faire.
      b.classList.add("indisponible");
      b.title = pourquoiPasDEnregistrement();
      b.onclick = () => noteBarre(pourquoiPasDEnregistrement(), true);
    }
  }
  // La classe porte la decision au CSS : sur telephone, le micro du PC cede sa place a
  // celui d'ici. Un booleen JS ne peut pas etre lu par une media query.
  if (peutEnregistrerIci) document.getElementById("composer")?.classList.add("dictee-locale");
}

// « couper » n'a de sens que sur la lecture qui joue : ailleurs, il ne ferait rien.
function majBoutonsLecture() {
  // Le bouton de la barre suit le MEME etat que ceux du flux : une seule source, donc pas
  // moyen qu'ils se contredisent.
  const bc = document.getElementById("couper-lecture");
  // Il coupe la lecture du PC : inutile sur un appareil distant, ou le haut-parleur de la
  // barre coupe deja ce qui joue ici.
  if (bc) bc.hidden = !lectureEnCours || lireDeCeCote();
  majBarreLecture();
  for (const [id, ligne] of lignesVoix) {
    const z = ligne.zoneLecture;
    if (!z) continue;
    const joue = lectureEnCours === id;
    z.children[0].style.display = joue ? "" : "none";
    z.children[1].classList.toggle("vif", !joue);
  }
}

const ETATS = { listening: "écoute", thinking: "réfléchit", speaking: "parle", initializing: "démarre" };

// --- la version EN SERVICE, et comment la remettre a jour --------------------------------
// A ne pas confondre avec la version de la PAGE, juste en dessous. La page se recharge d'un
// F5 ; l'agent, lui, a charge son code Python au demarrage et ne le relira jamais. Une
// conversation ouverte depuis la veille tourne donc sur le code de la veille, correction
// comprise ou non, et rien ne le disait : on corrigeait, on relancait la page, on constatait
// que « ca ne marche toujours pas ». La pastille repond a ca, et le bouton y remedie.
let deploie = null;
// Demandée, et en attente de la fin du tour. C'est l'agent qui le dit : partir et revenir
// ne doit pas faire oublier qu'on a déjà appuyé.
let majVoulue = false;

// Prendre le code ecrit depuis. La conversation est reprise a l'identique de l'autre cote,
// file comprise, et seulement quand elle a fini : l'agent repond par l'etat « maj ».
function lancerMiseAJour(bouton) {
  if (bouton) { bouton.disabled = true; bouton.textContent = "mise à jour demandée…"; }
  // Le bandeau AVANT la reponse de l'agent : un appui sans effet visible se refait.
  poserSuivi({ phase: "attente", t0: Date.now(), agent: (deploie && deploie.depuis) || 0,
               vers: (deploie && deploie.version_disque) || "", recu: false });
  const p = document.getElementById("choix-deploie");
  if (p) p.hidden = true;
  envoyerCmd({ cmd: "redeployer" });
}

// --- suivre la mise a jour, de l'appui jusqu'au retour -----------------------------------
// « Semble ne pas marcher, être longue, zéro info pour voir l'avancement » (28 decembre
// 2026). L'agent ne peut pas raconter sa propre fin : il est ferme au milieu. C'est donc la
// PAGE qui tient le recit, et elle reconnait l'agent neuf a sa date de demarrage.
//
//   attente    — le travail en cours finit d'abord (`attend` dit lequel)
//   fermeture  — plus rien ne retient, le script ferme
//   coupee     — la liaison est tombee, et c'est prevu
//   demarrage  — l'agent neuf repond, sa session se prepare
//   finie, echec
//
// Garde dans le telephone, par conversation : elles partagent toutes la meme origine.
const CLE_MAJ = "maj-suivie:" + (location.pathname || "/");
const MAJ_SILENCE = 12000;       // sans accuse de reception, l'agent n'a pas entendu
const MAJ_COUPURE_MAX = 90000;   // il en faut une dizaine de secondes ; au-dela, c'est rate
const MAJ_RELANCE = 1000;        // on sait que ça revient : pas d'attente qui s'allonge
let DELAI_MAJ_FINIE = 6000;
let suiviMaj = null, minuterieMaj = null, dernierTicMaj = 0;
try {
  suiviMaj = JSON.parse(localStorage.getItem(CLE_MAJ) || "null");
  // La page vient de se recharger pour prendre le code neuf : dire « à jour » maintenant.
  if (suiviMaj && suiviMaj.phase === "finie") suiviMaj.tFin = Date.now();
} catch (_) { suiviMaj = null; }

const majCoupe = () => !!suiviMaj && ["coupee", "demarrage"].includes(suiviMaj.phase);

function poserSuivi(s) {
  suiviMaj = s;
  try {
    if (s) localStorage.setItem(CLE_MAJ, JSON.stringify(s));
    else localStorage.removeItem(CLE_MAJ);
  } catch (_) {}
  clearInterval(minuterieMaj);
  minuterieMaj = s ? setInterval(ticMaj, 500) : null;
  dernierTicMaj = Date.now();
  dessinerMaj();
}
function phaserMaj(phase, plus) {
  if (!suiviMaj) return;
  const s = { ...suiviMaj, ...plus, phase };
  // Le chronometre de la mise a jour elle-meme part quand plus rien ne la retient : vingt
  // minutes de tour ne sont pas vingt minutes de mise a jour.
  if (phase === "attente") s.tActe = 0;
  else if (!s.tActe) s.tActe = Date.now();
  poserSuivi(s);
}

const attenteDevinee = () => debutTravail != null ? "tour" : tachesFond.length ? "fond" : "";

// Ce que l'agent dit d'elle. `rejoue` : un etat redonne a la reconnexion — il peut venir de
// l'agent NEUF, qui n'a rien de demande ; seul le bonjour, qui le date, permet de trancher.
function suivreMaj(e, rejoue) {
  if (!e.voulue) {
    if (!suiviMaj || rejoue || majCoupe() || suiviMaj.phase === "finie") return;
    if (e.echec) phaserMaj("echec", { pourquoi: e.echec });
    else poserSuivi(null);
    return;
  }
  if (!suiviMaj || suiviMaj.phase === "finie" || suiviMaj.phase === "echec") {
    suiviMaj = { t0: e.depuis ? e.depuis * 1000 : Date.now(),
                 agent: (deploie && deploie.depuis) || 0,
                 vers: (deploie && deploie.version_disque) || "" };
  }
  // Un agent d'avant cette version ne dit pas ce qui le retient, et ne sait pas annuler.
  const dit = typeof e.attend === "string";
  const attend = dit ? e.attend : attenteDevinee();
  phaserMaj(attend ? "attente" : "fermeture",
            { recu: true, attend, quoi: e.quoi || "", annulable: dit });
}

// Le bonjour ou le pouls datent l'agent : le meme, ou celui d'apres ?
function suivreAgent(d, bonjour) {
  const s = suiviMaj, dep = d && d.deploiement;
  if (!s || s.phase === "finie" || !dep || !dep.depuis) return;
  if (!s.agent) { s.agent = dep.depuis; s.vers = s.vers || dep.version_disque || ""; }
  if (Math.abs(dep.depuis - s.agent) > 1) {
    // Revenu longtemps apres : elle s'est faite sans nous, il n'y a plus rien a raconter.
    if (Date.now() - dep.depuis * 1000 > 600000) { poserSuivi(null); return; }
    if (s.phase !== "demarrage") phaserMaj("demarrage", { vers: dep.version, page: d.version, tCoupe: Date.now() });
    ticMaj();
    return;
  }
  if (!bonjour || s.phase === "echec") return;
  if (!majVoulue && s.recu) poserSuivi(null);          // annulee pendant qu'on etait parti
  else if (majCoupe()) phaserMaj(s.attend ? "attente" : "fermeture");   // simple hoquet
}

function ticMaj() {
  const s = suiviMaj;
  if (!s) return;
  // Un telephone en veille gele la page : ce temps-la n'est pas du temps d'attente.
  const gel = Date.now() - dernierTicMaj;
  dernierTicMaj = Date.now();
  if (gel > 5000 && s.tCoupe) s.tCoupe += gel;
  if (s.phase === "attente" && !s.recu && liaisonSaine() && Date.now() - s.t0 > MAJ_SILENCE) {
    phaserMaj("echec", { pourquoi: "la conversation n'a pas répondu à la demande" });
    return;
  }
  if (s.recu && !s.annulable && (s.phase === "attente" || s.phase === "fermeture")
      && attenteDevinee() !== s.attend) {
    const attend = attenteDevinee();
    phaserMaj(attend ? "attente" : "fermeture", { attend });
    return;
  }
  if (majCoupe() && Date.now() - s.tCoupe > MAJ_COUPURE_MAX) {
    phaserMaj("echec", { coupee: !liaisonSaine(), pourquoi: "la conversation ne s'est pas "
      + "rouverte — rien n'est perdu, son historique est sur le disque" });
    return;
  }
  if (s.phase === "demarrage" && etatRecu && liaisonSaine()
      && document.visibilityState !== "hidden") {
    phaserMaj("finie", { tFin: Date.now(), dure: Date.now() - s.tActe });
    // L'agent est neuf, mais CETTE page est encore l'ancienne : sans la relire, ce qu'on
    // vient de mettre a jour ne se voit pas. Jamais s'il y a quelque chose a perdre.
    if (VERSION_CONNUE && s.page && String(s.page) !== MA_VERSION && peutRecharger()
        && !jointes.length && !vocalEnCours && !ouvertureVocal) {
      setTimeout(() => { try { location.reload(); } catch (_) {} }, 400);
    }
    return;
  }
  if (s.phase === "finie" && Date.now() - s.tFin > DELAI_MAJ_FINIE) { poserSuivi(null); return; }
  dessinerMaj();
}

function dureeMaj(ms) {
  const n = Math.max(0, Math.round(ms / 1000));
  return n < 60 ? n + " s" : Math.floor(n / 60) + " min" + (n < 600 ? " " + (n % 60) + " s" : "");
}
function motAttenteMaj(s) {
  if (!s.recu) return "demande envoyée…";
  if (s.attend === "quota") return "le quota est plein : elle se fera après la reprise de la tâche en pause.";
  if (s.attend === "fond") {
    return "elle attend un travail en arrière-plan" + (s.quoi ? " : " + s.quoi : "")
      + ". S'il ne bouge plus pendant dix minutes, elle passe quand même.";
  }
  return "elle se fera dès que Claude aura fini ce tour. Rien n'est coupé.";
}
const ETAPES_MAJ = ["Fin du travail", "Fermeture", "Réouverture", "À jour"];
let majDessin = "";
function dessinerMaj() {
  const z = document.getElementById("maj-bande");
  if (!z) return;
  const s = suiviMaj;
  z.hidden = !s;
  if (!s) { majDessin = ""; return; }
  const vers = s.vers && s.vers !== "?" ? " v" + s.vers : "";
  const fini = s.phase === "finie", rate = s.phase === "echec";
  document.getElementById("majb-duree").textContent = rate ? ""
    : fini ? (s.tActe ? "en " + dureeMaj(s.dure) : "")
    : dureeMaj(Date.now() - (s.tActe || s.t0));
  // Le reste ne se refait que s'il change : reconstruire un bouton deux fois par seconde le
  // retire de sous le doigt.
  const cle = JSON.stringify([s.phase, s.recu, s.attend, s.quoi, vers, s.pourquoi, s.annule]);
  if (cle === majDessin) return;
  majDessin = cle;
  z.className = fini ? "majb-finie" : rate ? "majb-echec" : "";
  document.getElementById("majb-titre").textContent = fini ? "Conversation à jour" + (vers && " ·" + vers)
    : rate ? "Mise à jour ratée" : "Mise à jour" + (vers && " vers" + vers);
  document.getElementById("majb-dit").textContent = {
    attente: motAttenteMaj(s),
    fermeture: "la conversation se ferme. Tout est gardé.",
    coupee: "elle se rouvre sur le nouveau code, en général en une dizaine de secondes.",
    demarrage: "elle est revenue, Claude se prépare.",
    finie: "", echec: s.pourquoi || "",
  }[s.phase];
  const ici = { attente: 0, fermeture: 1, coupee: 2, demarrage: 2 }[s.phase];
  const etapes = document.getElementById("majb-etapes");
  etapes.hidden = fini || rate;
  etapes.innerHTML = ETAPES_MAJ.map((mot, i) => '<span class="'
    + (i < ici ? "majb-faite" : i === ici ? "majb-ici" : "") + '">' + mot + "</span>").join("");
  const zone = document.getElementById("majb-actions");
  zone.textContent = "";
  if (s.phase === "attente" && s.annulable) {
    __action(zone, s.annule ? "annulation…" : "Annuler", false, () => {
      poserSuivi({ ...suiviMaj, annule: true });
      envoyerCmd({ cmd: "annuler_maj" });
    }, s.annule);
  }
  if (rate) {
    if (s.coupee && sousTableau()) {
      __action(zone, "Rouvrir la conversation", true,
               () => { poserSuivi(null); rouvrirConversation(); });
    } else if (!s.coupee) __action(zone, "Réessayer", true, () => lancerMiseAJour());
    __action(zone, "Fermer", false, () => poserSuivi(null));
  }
}

// Quand ce qui tourne a ete mis en service, sous deux formes : l'age, qui dit si c'est
// vieux, et la date d'horloge, qui dit si c'est AVANT ou APRES la correction qu'on vient
// d'ecrire. L'une sans l'autre ne repond pas : « il y a 3 h » ne se compare a rien entre
// deux applications, et « 30/11 14:22 » tout seul demande un calcul mental.
function dateDeploiement(d) {
  const t = d && d.depuis ? d.depuis * 1000 : 0;
  if (!t) return { age: "", heure: "", complet: "" };
  const quand = new Date(t);
  const ecoule = Math.max(0, (Date.now() - quand.getTime()) / 1000);
  const age = ecoule < 90 ? "à l'instant"
    : ecoule < 5400 ? "il y a " + Math.round(ecoule / 60) + " min"
    : ecoule < 172800 ? "il y a " + Math.round(ecoule / 3600) + " h"
    : "il y a " + Math.round(ecoule / 86400) + " j";
  return {
    age,
    // Jour et heure, sans l'annee : on compare des deploiements du jour ou de la veille,
    // jamais de l'an dernier, et chaque caractere se paie sur une rangee de telephone.
    heure: quand.toLocaleString("fr-FR",
      { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }),
    complet: quand.toLocaleString("fr-FR"),
  };
}

function majDeploiement(d) {
  if (!d) return;
  deploie = d;
  // Un seul endroit pour dire « il y a du retard », et c'est la pastille : elle passe en
  // orange et compte les commits. Un second bouton a cote d'elle disait la meme chose une
  // deuxieme fois, en gris, dans une rangee ou chaque pixel se dispute.
  const b = document.getElementById("deploie");
  if (!b) return;
  const retard = d.retard || 0;
  b.classList.toggle("vieux", !d.a_jour);
  b.innerHTML = '<span class="pt"></span><span class="num"></span>'
    + '<span class="quand"></span>';
  b.querySelector(".num").textContent =
    "v" + d.version + (majVoulue ? " ⟳" : retard ? " ↑" + retard : "");
  // La date EST affichee, pas rangee derriere un clic. C'est la demande telle quelle :
  // « le jour et l'heure du deploiement, pour savoir si je suis sur la derniere ». Un
  // detail qu'il faut ouvrir pour voir est un detail qu'on ne consulte jamais.
  const q = dateDeploiement(d);
  b.querySelector(".quand").textContent = q.heure;
  b.title = (d.a_jour
    ? "version " + d.version + " — à jour"
    : retard + (retard > 1 ? " commits écrits" : " commit écrit")
      + " depuis le démarrage de cette conversation")
    + (q.complet ? " — en service depuis le " + q.complet + " (" + q.age + ")" : "");
  const p = document.getElementById("choix-deploie");
  if (p && !p.hidden) dessinerDeploiement();
}

function dessinerDeploiement() {
  const p = document.getElementById("choix-deploie");
  if (!p || !deploie) return;
  const d = deploie;
  // Le meme calcul que la pastille, et pas un second : deux horodatages derives
  // separement finissent par ne plus dire la meme heure.
  const { age, heure } = dateDeploiement(d);
  // Le panneau repond a UNE question : « est-ce que je tiens le dernier code, et sinon,
  // comment le prendre ». Le hash du commit n'y repondait pas — huit caracteres qu'on ne
  // compare a rien de tete, sur un ecran ou on lit a bout de bras. Et « relancer sur ce
  // code » proposait une relance de trente secondes pour arriver exactement la ou on
  // etait : une action sans effet, offerte juste parce qu'un bouton tenait dans la place.
  const lignes = ["<div>en service : <b>v" + d.version + "</b></div>"];
  if (heure) lignes.push("<div>déployée " + age + " — " + heure + "</div>");
  if (d.a_jour) {
    lignes.push('<div style="color:var(--accent)">c\'est le dernier code écrit</div>');
  } else {
    const n = d.retard || 0;
    lignes.push('<div style="color:#e3b341">écrit depuis : <b>v' + d.version_disque
      + "</b>" + (n ? " · " + n + (n > 1 ? " commits" : " commit") : "") + "</div>");
  }
  p.innerHTML = lignes.join("");
  // Un bouton seulement quand il y a quelque chose a faire.
  if (!d.a_jour) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "maj";
    const attend = suiviMaj && suiviMaj.annulable && suiviMaj.phase === "attente" ? suiviMaj.attend : "";
    b.textContent = majVoulue
      ? (attend === "fond" ? "elle attend l'arrière-plan"
         : attend === "quota" ? "elle attend le retour du quota"
         : attend || debutTravail != null ? "mise à jour à la fin de ce tour"
         : "mise à jour en cours…")
      : "⟳ mettre à jour";
    b.disabled = majVoulue;
    b.title = "reprendre cette conversation sur la v" + d.version_disque
      + " — dès qu'elle a fini, sans rien couper ; ce qui est à la suite part après";
    b.onclick = () => lancerMiseAJour(b);
    p.appendChild(b);
  }
  placerPanneau(p);
}

function brancherDeploiement() {
  const b = document.getElementById("deploie");
  const p = document.getElementById("choix-deploie");
  if (!b || !p) return;
  b.onclick = (ev) => {
    ev.stopPropagation();
    p.hidden = !p.hidden;
    if (!p.hidden) dessinerDeploiement();
  };
  // Meme idiome que les panneaux voisins : l'ecouteur est global, pas sur `document` —
  // c'est ce que la page utilise partout ailleurs, et ce que le banc d'essai sait simuler.
  addEventListener("click", (ev) => {
    if (!p.hidden && !p.contains(ev.target) && ev.target !== b) p.hidden = true;
  });
}


// --- servir a se savoir perimee ----------------------------------------------------------
// On developpe cette page DEPUIS cette page, en parlant. Le serveur la garde en memoire au
// demarrage : modifier le code, recharger l'onglet et ne rien voir changer est donc le
// comportement NORMAL, et c'est un piege parfait — on cherche un bug dans un correctif qui
// n'est pas la. Le serveur relit maintenant son fichier, et annonce sa version dans chaque
// pouls. Il ne reste qu'a comparer.
//
// Proposer, jamais imposer : un rechargement automatique effacerait le message en cours de
// frappe, et arriverait forcement au pire moment. Le flux, lui, ne risque rien — le serveur
// le rejoue.
const MA_VERSION = "__VERSION_PAGE__";
const MON_LIBELLE = "__VERSION_LIBELLE__";   // la version de CETTE page, telle que servie
// Se comparer au marqueur litteral pour savoir s'il a ete substitue ne pouvait pas marcher :
// la substitution remplace TOUTES ses occurrences, donc la garde elle-meme devenait vraie et
// la fonction sortait toujours. Un piege joli — le code se lit correctement, et il se
// desamorce lui-meme. On teste donc la FORME du resultat, qui ne peut pas se confondre.
const VERSION_CONNUE = /^[0-9]+$/.test(MA_VERSION);

// Pose explicitement plutot que laisse au seul balisage : l'etat de depart et la variable
// qui decide doivent partir du meme endroit.
document.getElementById("maj-page")?.setAttribute("hidden", "");
if (document.getElementById("maj-page")) document.getElementById("maj-page").hidden = true;

function afficherVersion(libelle, perimee) {
  const el = document.getElementById("version");
  if (!el) return;
  const propre = libelle && !/^__/.test(libelle) ? libelle : "";
  el.textContent = propre ? propre.replace(/ · [0-9a-f]{6,}.*$/, "") : "";
  el.classList.toggle("perimee", !!perimee);
  el.onclick = () => noteBarre(
    (propre ? "serveur : " + propre : "version du serveur inconnue")
    + (MON_LIBELLE && !/^__/.test(MON_LIBELLE) && MON_LIBELLE !== propre
       ? " — cette page : " + MON_LIBELLE + " (recharge pour la mettre à jour)" : ""), true);
}
afficherVersion(MON_LIBELLE, false);

function verifierVersion(v, libelle) {
  if (!v || !VERSION_CONNUE) return;
  const b = document.getElementById("maj-page");
  if (!b) return;
  const perimee = String(v) !== MA_VERSION;
  afficherVersion(libelle || MON_LIBELLE, perimee);
  if (!perimee) { b.hidden = true; return; }
  b.hidden = false;
  b.textContent = "↻ nouvelle version" + (libelle ? " " + String(libelle).split(" · ")[0] : "");
  b.onclick = () => location.reload();
}

// --- l'etat de la liaison, et ce qu'on en dit --------------------------------------------
// Ce bloc remplace un compteur d'echecs et un delai fixe de 1,2 s. Ce que ca ratait, dans
// l'ordre ou on s'en apercoit :
//
//  1. Revenir sur l'onglet du telephone. Le systeme gele la page et tue la socket ; au retour
//     la page decouvrait la coupure, la comptait comme un ECHEC, et au troisieme affichait
//     « deconnecte » — alors que le reseau allait tres bien et qu'il suffisait de rebrancher.
//     Une coupure subie en arriere-plan ne compte donc plus, et le retour rebranche TOUT DE
//     SUITE au lieu d'attendre le prochain reveil de minuterie.
//  2. La socket zombie. Un reseau mobile qui bascule laisse une socket « ouverte » dont plus
//     rien ne sort : aucune fermeture, donc aucune reconnexion, donc une page morte qui a
//     l'air vivante. Le pouls du serveur donne la mesure qui manquait.
//  3. « deconnecte » tout court. Ni pourquoi, ni depuis quand, ni si quelque chose est tente.
//     L'etat porte maintenant la tentative en cours et le compte a rebours ; l'infobulle
//     porte le code de fermeture et ce que le serveur disait de lui-meme en dernier.
let echecs = 0;            // reconnexions ratees d'affilee — les vraies, pas les mises en veille
let dernierPouls = 0;      // Date.now() du dernier signe de vie du serveur
let serveur = null;        // le dernier _pouls recu, tel quel
let causeCoupure = "";     // ce qu'on sait de la derniere fermeture
let minuterieRebranche = null, minuterieCompte = null, prochaineTentative = 0;
let minuterieOuverture = null;   // le garde-temps d'une socket qui n'aboutit pas
let minuterieBonjour = null;     // le garde-temps d'une socket ouverte mais muette

// Une socket OUVERTE qui ne rejoue jamais rien. C'est le dernier cas ou la page pouvait
// rester indefiniment sur « reconnexion… » : le navigateur a bien ouvert la liaison, donc
// ni `onclose` ni le garde-temps d'ouverture ne se declenchent, mais le serveur n'envoie
// pas un octet — un rejeu qui s'etrangle, un proxy qui retient le flux. On attendait alors
// les 70 s de `perimee()`, c'est-a-dire une eternite passee a regarder trois points.
let DELAI_BONJOUR = 20000;

// Ce que dit le champ de saisie au repos. Nomme parce qu'il se repose a deux endroits :
// a l'ouverture de la liaison, et quand l'agent se branche enfin.
const ECRIRE_ICI = "écrire au lieu de parler";

// Combien de temps on laisse une socket neuve aboutir avant de la declarer morte-nee.
// Huit secondes : un handshake WebSocket local se compte en millisecondes, et meme un reseau
// mobile mediocre reste tres en dessous. Au-dela, ce n'est pas de la lenteur — c'est une
// connexion qui n'arrivera jamais, et l'attendre revient a ne plus jamais se rebrancher.
// `let` et non `const`, comme DELAI_SONDE : un test qui devrait attendre huit secondes ne
// serait jamais ecrit, donc le comportement ne serait jamais verifie.
let DELAI_OUVERTURE = 8000;

// 0,8 s puis on s'ecarte, jusqu'a 20 s. Reessayer toutes les 1,2 s pendant qu'un portable est
// hors couverture ne reconnecte rien et vide la batterie ; l'ecart laisse aussi le temps a un
// agent qui redemarre de rouvrir son port.
const ATTENTES = [800, 1500, 3000, 5000, 8000, 12000, 20000];
const attenteRebranche = () => majCoupe() ? MAJ_RELANCE : ATTENTES[Math.min(echecs, ATTENTES.length - 1)];

// Recaler l'affichage sur ce que le SERVEUR dit, pouls ou bonjour. Un champ `etat` vide
// n'est pas une absence d'information : il dit que l'agent n'a pas encore publie d'etat,
// donc qu'il demarre. Le cas se produit vraiment — l'agent est relance pendant qu'une page
// reste ouverte — et croire l'ancien etat affichait « écoute » sur une session qui n'existe
// plus.
function recalerEtatAgent(d) {
  if (!d || typeof d.etat === "undefined") return;
  etatAgent = d.etat || "";
  etatRecu = !!d.etat;
  if (liaisonSaine()) peindreEtatAgent();
}

// Recaler les taches de fond sur ce que le SERVEUR compte, pouls ou bonjour.
//
// `tachesFond` est volontairement hors de la cloture de fin de tour : une tache de fond
// SURVIT au tour, et c'est tout son interet. Le prix de ce choix, c'est qu'une entree ne se
// referme que sur la notification de fin — et quand cette fin n'arrive jamais (processus
// Claude Code remplace, workflow tue, agent relance pendant que le telephone reste ouvert),
// elle reste affichee pour toujours. Mesure du 7 decembre 2026 : « 1 en arrière-plan »
// depuis sept heures sur une conversation au repos, et rien dans le rejeu ne venait la
// detromper puisque le nouvel agent n'avait jamais rien eu a dire sur ce sujet-la.
//
// Le serveur, lui, sait, et il le dit toutes les 25 s. On le croit — mais seulement a la
// BAISSE : il publie deja l'etat complet par evenement, donc un compte plus grand que le
// notre est une trame qui arrive, pas une liste a reconstruire ici sans ses details.
function recalerFond(d) {
  // Un agent d'avant cette version ne publie pas ces comptes : ne rien savoir n'est pas
  // savoir que rien ne tourne, et effacer la liste serait alors effacer la verite.
  if (!d || typeof d.fond !== "number") return;
  let change = false;
  if (!d.fond && tachesFond.length) { tachesFond = []; fondOuvert = false; change = true; }
  // Le compte seul ne tranche que le tout-ou-rien. Le cas qui restait : le serveur en a
  // ferme deux sur trois et l'evenement `fond` s'est perdu — page en arriere-plan, liaison
  // qui hoquete. La page gardait ses trois lignes, dont deux nommant un travail fini depuis
  // des heures. Les cles disent LESQUELLES sont encore ouvertes : on garde celles-la.
  // Une fiche sans identifiant reste : fermer sur une ignorance est le seul defaut pire
  // que la derive qu'on corrige ici.
  else if (Array.isArray(d.fond_cles) && tachesFond.length) {
    const ouvertes = new Set(d.fond_cles.map(String));
    const restantes = tachesFond.filter(t => !t.id || ouvertes.has(String(t.id)));
    if (restantes.length !== tachesFond.length) {
      tachesFond = restantes;
      if (!tachesFond.length) fondOuvert = false;
      change = true;
    }
  }
  if (!d.delegues && agentsEnCours.length) {
    agentsEnCours = []; agentsDeplies.clear(); cloreDelegues(); change = true;
  }
  if (change) majActivite();
}

// Ce que le serveur a dit de lui-meme en dernier, en une ligne d'infobulle.
function motDuServeur() {
  if (!serveur) return "aucun signe du serveur pour l'instant";
  const bouts = [serveur.pret ? "agent prêt" : "agent pas encore branché"];
  if (serveur.travail) bouts.push("un tour est en cours");
  if (serveur.en_attente) bouts.push(`${serveur.en_attente} commande(s) en attente`);
  if (serveur.depuis != null) bouts.push(`en vie depuis ${Math.round(serveur.depuis)} s`);
  if (serveur.evenements != null) bouts.push(`${serveur.evenements} événements`);
  if (serveur.clients != null) bouts.push(`${serveur.clients} page(s) branchée(s)`);
  const vu = dernierPouls ? Math.round((Date.now() - dernierPouls) / 1000) : null;
  if (vu != null) bouts.push(`dernier signe il y a ${vu} s`);
  return bouts.join(" · ");
}

// --- la pastille d'etat : une seule fonction peint, et elle connait la priorite ---------
//
// Trois endroits la peignaient sans se parler : le compte a rebours de reconnexion, le
// gestionnaire d'ouverture de la socket, et l'etat publie par l'agent. Aucun ne savait ce
// que les deux autres venaient d'ecrire, donc ce qui restait a l'ecran dependait de l'ordre
// d'arrivee. Deux consequences vecues, et c'est la meme cause :
//
// - Apres une reconnexion, `onopen` ne repeignait QUE si l'agent n'avait JAMAIS donne son
//   etat. Sur une conversation deja ouverte une fois, plus personne ne repeignait : la
//   pastille restait sur « reconnexion… », halo compris, pendant que les messages partaient
//   et revenaient normalement. Et le serveur ne republie son etat qu'au CHANGEMENT — donc
//   ca durait jusqu'au prochain tour, parfois des heures.
// - Le diagnostic HTTP repeint en DIFFERE : parti pendant la coupure, il repond quelques
//   centaines de millisecondes plus tard et rappelait `direLiaison()` sans regarder si la
//   liaison etait revenue entre-temps. D'ou le « reconnexion » qui reapparait tout seul une
//   ou deux secondes apres que tout est reparti, en boucle.
//
// La regle, desormais : la LIAISON prime sur l'agent — un etat d'agent sans liaison est une
// information perimee — et une seule fonction tranche entre les deux.
function liaisonSaine() {
  return !!socket && socket.readyState === 1 && !perimee();
}

// Arme le filet des 30 s sans le REARMER : cette fonction est appelee a chaque repeinture,
// y compris par la veille toutes les 15 s. Rearmee a chaque passage, l'echeance n'aurait
// jamais ete atteinte, et un agent muet ne l'aurait jamais ete non plus.
function veillerSurAgent(el) {
  if (attenteAgent) return;
  attenteAgent = setTimeout(() => {
    attenteAgent = null;
    if (etatRecu || !liaisonSaine()) return;
    el.textContent = "l'agent ne répond pas"; el.className = "e-listening";
    noteBarre("l'agent n'a pas donné signe de vie en 30 s — voir son journal", true);
  }, 30000);
}

// Ce que l'ecran dit quand la liaison tient : l'etat de l'agent, et lui seul.
function peindreEtatAgent() {
  const el = document.getElementById("etat");
  if (!el) return;
  // Le clic « reessayer » appartient a la pastille de panne. Le laisser sur une liaison
  // saine proposait de reparer ce qui marche, et un appui refermait une socket vivante.
  el.onclick = null;
  el.title = motDuServeur();
  if (!etatRecu) {
    // La page de l'agent repond avant que sa session soit prete : plusieurs secondes.
    // Annoncer « prêt » ici etait un mensonge, et le premier message partait dans le vide.
    el.textContent = "l'agent démarre…"; el.className = "e-initializing vif";
    if (champ) champ.placeholder = "l'agent démarre — ça partira";
    veillerSurAgent(el);
    return;
  }
  clearTimeout(attenteAgent); attenteAgent = null;
  const vers = etatAgent || "listening";
  el.textContent = ETATS[vers] || vers;
  // « vif » fait respirer la pastille tant que la session n'est pas au repos : un coup
  // d'oeil suffit alors pour savoir si le systeme est vivant.
  el.className = "e-" + vers + (vers === "listening" ? "" : " vif");
  if (champ) champ.placeholder = ECRIRE_ICI;
}

// L'affichage de la liaison quand elle n'est PAS etablie. Appelee a chaque seconde du compte
// a rebours : dire « reconnexion... » sans fin ne distingue pas une reprise d'une panne.
function direLiaison() {
  const el = document.getElementById("etat");
  if (!el) return;
  // La liaison est revenue : tout ce qui suit est perime. Sans ce garde, n'importe quel
  // appel differe — diagnostic HTTP, minuterie de compte a rebours rescapee, un `offline`
  // suivi d'un `online` — repeint « reconnexion » par-dessus une liaison parfaitement saine.
  if (liaisonSaine()) { arreterRebranche(); peindreEtatAgent(); return; }
  if (!navigator.onLine) {
    el.textContent = "hors ligne";
    el.className = "e-perdu";
    champ.placeholder = "hors ligne — ça partira au retour";
    el.title = "l'appareil n'a pas de réseau. " + motDuServeur();
    return;
  }
  // Coupee parce qu'on l'a demande : « déconnecté · 5 s » ferait croire a une panne.
  if (majCoupe()) {
    el.textContent = "mise à jour…";
    el.className = "e-reprise vif";
    el.title = "la conversation se rouvre sur le nouveau code";
    champ.placeholder = "mise à jour — ça partira";
    majDiagnostic();
    return;
  }
  const reste = Math.max(0, Math.ceil((prochaineTentative - Date.now()) / 1000));
  // « deconnecte » reste reserve a l'echec repete : une coupure d'une seconde annoncee comme
  // une panne fait chercher un bug la ou il n'y a qu'un aller-retour.
  const perdu = echecs >= 4;
  const essai = echecs + 1;
  const depuis = coupeDepuis ? Math.round((Date.now() - coupeDepuis) / 1000) : 0;
  // Court, parce que la couleur dit deja de quoi il s'agit — et parce que chaque caractere
  // ici est pris au titre de la conversation, qui partage cette ligne. Le detail complet
  // (cause, numero d'essai, ce qui va se passer) est dans la barre de saisie juste en
  // dessous, et dans l'infobulle : rien n'est perdu, tout est ailleurs.
  // Trois etats, pas deux. « l'agent est arrete » n'est pas « deconnecte » : le premier se
  // repare en relancant `vv`, le second en attendant le reseau. Les confondre faisait fixer
  // un ecran qui disait « reconnexion… » pendant que plus personne n'ecoutait a l'autre bout.
  const arrete = perdu && serveurRepond === false;
  el.textContent = arrete
    ? (reste ? `agent arrêté · ${reste} s` : "agent arrêté")
    : perdu
    ? (reste ? `déconnecté · ${reste} s` : "déconnecté")
    : (reste > 1 ? `reconnexion · ${reste} s` : "reconnexion…");
  el.className = (perdu ? "e-perdu" : "e-reprise") + " vif";
  // Le POURQUOI, la ou le regard est. « reconnexion… » tout seul, en haut a gauche, se lit
  // comme « quelque chose s'est casse cote serveur et j'ai perdu l'etat ». Or neuf fois sur
  // dix c'est le telephone qui a mis la page en veille, l'agent n'a rien vu, et rien n'est
  // perdu. La cause, le numero d'essai et ce qui va se passer tiennent dans la barre de
  // saisie, qui est vide a ce moment-la et sous les yeux.
  // Le placeholder reste COURT. Il portait toute l'explication — cause, numero d'essai,
  // geste a faire — et c'etait la plus mauvaise place qui soit : gris pale, une ligne,
  // tronque au deuxieme tiers sur un telephone, et efface des qu'on tape une lettre. Tout
  // cela est maintenant dans le panneau de liaison, qui a la largeur, la couleur et les
  // boutons pour le porter. Ici, on garde la seule chose qui concerne CE champ : ce qui
  // arrive au texte qu'on est en train d'y ecrire.
  champ.placeholder = arrete
    ? `sans liaison depuis ${depuis} s`
    : `${perdu ? "déconnecté" : "reconnexion"} — ça partira`;
  el.title = (causeCoupure ? causeCoupure + ". " : "")
    + (serveurRepond === false ? "la machine ne répond plus en HTTP non plus. "
       : serveurRepond === true ? "la machine répond en HTTP : l'agent est là. " : "")
    + motDuServeur();
  // Sur telephone il n'y a pas d'infobulle : un appui sur l'etat la remplace. Et il REESSAYE
  // tout de suite — c'est le geste qu'on fait quand on regarde un compte a rebours en se
  // demandant s'il sert a quelque chose, et le faire attendre vingt secondes de plus pour
  // rien etait la pire reponse possible.
  el.onclick = () => {
    noteBarre(el.title, true);
    rebrancherMaintenant("essai demandé à la main", true);
  };
  majDiagnostic();
}

function arreterRebranche() {
  if (minuterieRebranche) { clearTimeout(minuterieRebranche); minuterieRebranche = null; }
  if (minuterieCompte) { clearInterval(minuterieCompte); minuterieCompte = null; }
}

// L'agent est-il encore la, ou est-ce le reseau ?
//
// La page ne pouvait pas repondre a cette question, et c'est elle qu'on se pose vraiment
// devant un « reconnexion… » qui dure. Une WebSocket qui n'aboutit pas ne distingue pas
// « l'agent s'est arrete » de « mon telephone n'a plus de reseau » — et les deux demandent
// des gestes opposes : relancer `vv` d'un cote, attendre de l'autre. On pose donc la question
// en HTTP, qui repond meme quand la WebSocket ne s'etablit pas.
//
// Le resultat ne sert qu'a DIRE : les tentatives continuent dans tous les cas, parce qu'un
// agent relance doit etre retrouve sans qu'on ait a recharger la page.
function diagnostiquerPanne() {
  if (diagEnCours || typeof fetch !== "function") return;
  diagEnCours = true;
  const fin = () => { diagEnCours = false; direLiaison(); };
  // `cache: no-store` : une reponse mise en cache par le navigateur dirait « ca repond »
  // alors que plus rien n'ecoute. On veut un vrai aller-retour, ou rien.
  // `/etat.json` plutot que la page : deux cents octets au lieu de deux cents kilo-octets,
  // et c'est une route que seul CE serveur sert — un portail captif qui repondrait 200 a
  // tout ne nous ferait pas croire que l'agent va bien.
  fetch((location.pathname || "").replace(/\/$/, "") + "/etat.json?sante=" + Date.now(),
        { cache: "no-store" })
    .then(r => { if (!r || !r.ok) throw new Error("refus"); return r; })
    .then(() => { serveurRepond = true; fin(); })
    .catch(() => { serveurRepond = false; fin(); });
}

function programmerRebranche() {
  arreterRebranche();
  // Au bout de quelques essais, on arrete de dire « reconnexion » sans savoir : on demande
  // au serveur s'il est la. Pas avant : une coupure de deux secondes se repare toute seule,
  // et un diagnostic a chaque aller-retour serait du bruit.
  // Des le DEUXIEME echec : la question « l'agent est-il encore la ? » est la seule qui
  // compte, et elle coute deux cents octets. L'attendre trois echecs, c'est-a-dire une
  // dizaine de secondes de plus, n'economisait rien et laissait la page dire « reconnexion »
  // sans savoir si quelqu'un ecoutait encore en face.
  if (echecs >= 2 && !majCoupe()) diagnostiquerPanne();
  const delai = attenteRebranche();
  prochaineTentative = Date.now() + delai;
  reconnexionPrevue = true;
  direLiaison();
  // La seconde qui s'affiche EST la seconde qui s'ecoule : un compte a rebours fige ressemble
  // a une page plantee, ce qui est precisement le doute qu'on cherche a lever.
  minuterieCompte = setInterval(direLiaison, 1000);
  minuterieRebranche = setTimeout(() => {
    arreterRebranche();
    reconnexionPrevue = false;
    brancher();
  }, delai);
}

// Rebrancher SANS attendre, et sans compter ca comme un echec : on revient sur la page, le
// reseau revient, l'appareil se reveille. Dans ces trois cas l'attente n'apporte rien —
// c'est meme exactement le moment ou l'utilisateur regarde l'ecran.
// `force` court-circuite le garde-fou « la socket est ouverte, donc tout va bien » : c'est
// precisement cette croyance qui laissait une page morte se croire vivante.
function rebrancherMaintenant(pourquoi, force) {
  // Liaison saine : rien a faire. Tentative deja en vol (CONNECTING) : la laisser aboutir —
  // sans ce second cas, trois clics pendant une coupure ouvraient et refermaient trois
  // sockets d'affilee en remettant le compte a rebours a zero a chaque fois, ce qui martele
  // un serveur qui est justement en train de redemarrer.
  if (socket && socket.readyState === 0 && !force) return;
  if (socket && socket.readyState === 1 && !perimee() && !force) return;
  causeCoupure = pourquoi;
  // L'horloge de la coupure demarre ICI et ne repart pas a chaque tentative : ce qui
  // interesse est « depuis combien de temps je n'ai plus de serveur », pas « depuis combien
  // de temps dure cet essai-ci ».
  if (!coupeDepuis) coupeDepuis = Date.now();
  // Le compteur d'echecs n'est PAS remis a zero ici, et c'est le coeur du defaut « trois
  // petits points a l'infini, sans la moindre information ». Cette fonction est appelee a
  // chaque retour sur la page, a chaque retour du reseau, a chaque appui sur l'etat. Sur un
  // telephone, on quitte et on revient sans arret : le compteur retombait a zero avant
  // d'atteindre les seuils qui RENSEIGNENT — trois echecs pour demander au serveur s'il
  // repond encore, quatre pour afficher « deconnecte » et la boite de diagnostic. On
  // reessayait donc eternellement en affichant « reconnexion… essai 1 », sans jamais rien
  // apprendre ni rien dire. Seule une ouverture reussie remet le compteur a zero : c'est la
  // seule preuve qu'il n'y a plus d'echec a compter.
  arreterRebranche();
  // Pas de compte a rebours : la tentative part maintenant. Sans cette remise a zero,
  // l'echeance d'un report precedent serait encore affichee, et on lirait « reconnexion
  // dans 12 s » sur une tentative deja en cours.
  prochaineTentative = 0;
  reconnexionPrevue = false;
  // `brancher()` AVANT de peindre, et l'ordre compte : cette fonction est appelee surtout
  // quand la socket ment — toujours « ouverte », plus rien qui circule. Peindre d'abord
  // laissait `liaisonSaine()` regarder cette socket-la, conclure que tout allait bien, et
  // effacer la cause qu'on venait justement de nommer. `brancher()` la jette ; ce qui suit
  // voit alors une liaison qui s'ouvre, c'est-a-dire la verite.
  brancher();
  direLiaison();
}

// Une socket « ouverte » dont plus rien ne sort. Le serveur envoie un pouls toutes les 25 s :
// passe 70 s sans rien, la liaison est morte meme si le navigateur ne l'a pas encore admis.
function perimee() {
  return dernierPouls > 0 && Date.now() - dernierPouls > 70000;
}

// Poser la question au serveur au lieu de croire le navigateur.
//
// Le defaut, exactement : on envoie un message, on verrouille son telephone, on revient. La
// socket a ete tuee par le systeme, mais `readyState` vaut toujours OPEN — iOS ne previent
// pas. La page se croit donc branchee, `send()` ne leve rien, le message part dans le vide,
// et il faut quitter la conversation et y revenir pour que quoi que ce soit reparte. Regarder
// `readyState` ne pouvait pas trouver ca : il ment. Une reponse, elle, ne ment pas.
let sonde = null;
// 2,5 s : un aller-retour local en prend trois centiemes, et meme un reseau mobile mediocre
// reste tres en dessous. Au-dela, ce n'est pas de la lenteur, c'est une socket morte.
let DELAI_SONDE = 2500;
function sonder(pourquoi) {
  // Deja fermee, ou muette depuis plus longtemps que le pouls du serveur ne l'autorise : pas
  // la peine de demander, on sait. Rebrancher tout de suite vaut mieux que 2,5 s d'attente
  // supplementaire au moment precis ou quelqu'un revient regarder son ecran.
  if (!socket || socket.readyState !== 1 || perimee()) {
    rebrancherMaintenant(pourquoi, true);
    return;
  }
  const avant = dernierPouls;
  try { socket.send(JSON.stringify({ cmd: "ping" })); }
  catch (_) { rebrancherMaintenant(pourquoi, true); return; }
  clearTimeout(sonde);
  sonde = setTimeout(() => {
    if (dernierPouls === avant) {
      rebrancherMaintenant(pourquoi + " — le serveur n'a pas répondu à la vérification", true);
    }
  }, DELAI_SONDE);
}

// La surveillance continue, page OUVERTE sous les yeux.
//
// `perimee()` existait deja, mais rien ne la consultait tant qu'on ne revenait pas sur la
// page : la seule sonde partait de `visibilitychange`. Une socket zombie — toujours OPEN,
// plus rien qui circule — restait donc invisible exactement dans le cas ou l'on regarde
// l'ecran en attendant une reponse. On attend, la page a l'air vivante, et rien n'arrive.
//
// Toutes les quinze secondes : le serveur bat toutes les 25 s, donc ce rythme repere une
// liaison morte dans la minute sans rien couter.
let DELAI_VEILLE = 15000;
let veilleLiaison = null;
function surveillerLiaison() {
  if (veilleLiaison) clearInterval(veilleLiaison);
  veilleLiaison = setInterval(() => {
    // Page cachee : ne rien faire. Les minuteries y sont bridees de toute facon, et le retour
    // declenche sa propre verification.
    if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
    if (!socket) { rebrancherMaintenant("aucune liaison", true); return; }
    // Une socket restee en CONNECTING sans garde-temps actif : filet de secours.
    if (socket.readyState === 0 && !minuterieOuverture) {
      rebrancherMaintenant("connexion jamais aboutie", true);
      return;
    }
    if (socket.readyState === 1 && perimee()) {
      rebrancherMaintenant("plus aucun signe du serveur", true);
      return;
    }
    // Fermee, et aucune MINUTERIE ne tourne. On ne regarde plus `reconnexionPrevue` : une
    // socket fermee pendant que la page etait en arriere-plan le laisse a `true` sans
    // qu'aucune minuterie n'existe — la reprise y est confiee au retour sur la page. Quand
    // ce retour n'emet pas `visibilitychange` (page gelee puis restauree, certains retours
    // depuis l'ecran d'accueil), plus personne ne rebranchait, et le drapeau desarmait
    // justement le filet cense rattraper ce cas. On se fie donc a ce qui tourne vraiment.
    if (socket.readyState === 3 && !minuterieRebranche) {
      rebrancherMaintenant("liaison fermée sans reprise programmée", true);
      return;
    }
    // Le dernier filet, et il ne regarde pas la liaison mais l'ECRAN. Tout ce qui precede
    // verifie que la socket va bien ; rien ne verifiait que ce qu'on lit dit la meme chose.
    // Une seule repeinture manquee, et la pastille garde « reconnexion… » sur une liaison
    // saine jusqu'au prochain changement d'etat de l'agent. Ici, l'ecart ne peut pas durer
    // plus de quinze secondes.
    if (socket.readyState === 1) peindreEtatAgent();
  }, DELAI_VEILLE);
}

if (typeof addEventListener === "function") {
  // Le retour sur la page. C'est LE cas du telephone : l'onglet a ete gele, la socket coupee
  // en silence, et sans ce gestionnaire la page attendait le prochain reveil de minuterie —
  // qui, gelee elle aussi, pouvait ne jamais arriver. On ne se contente pas de regarder si
  // elle est fermee : on VERIFIE qu'elle repond encore.
  addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible") return;
    sonder("retour sur la page après une mise en veille");
  });
  // Restauration depuis le cache arriere/avant : la page revient telle quelle, socket morte
  // comprise, et aucun evenement de fermeture n'a ete delivre.
  addEventListener("pageshow", e => {
    if (e && e.persisted) rebrancherMaintenant("page restaurée depuis le cache du navigateur");
  });
  addEventListener("online", () => rebrancherMaintenant("le réseau est revenu"));
  addEventListener("offline", () => { causeCoupure = "réseau perdu"; direLiaison(); });
}

function brancher() {
  // Fermer l'ancienne avant d'ouvrir : deux sockets vivantes recevaient les mêmes
  // événements, et la page les affichait deux fois.
  if (socket && socket.readyState <= 1) {
    try { socket.onclose = null; socket.close(); } catch (_) {}
  }
  // L'URL se construit a partir du chemin de la page, pas en absolu : servie derriere un
  // proxy (« /talk/ »), un « /flux » absolu viserait le mauvais serveur. Et wss:// suit
  // automatiquement si la page est servie en https.
  let ws;
  try {
    ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://")
      + location.host + (location.pathname || "").replace(/\/$/, "") + "/flux");
  } catch (e) {
    // Le constructeur PEUT jeter — contexte mixte, trop de sockets ouvertes, URL que le
    // navigateur refuse. L'exception traversait brancher() et personne ne la rattrapait :
    // plus de minuterie, plus de socket, donc plus jamais de tentative. La page restait sur
    // « reconnexion… » pour toujours, et seul un retour sur l'application la reveillait.
    causeCoupure = "connexion impossible à ouvrir — " + ((e && e.message) || e);
    echecs++;
    programmerRebranche();
    return;
  }
  socket = ws;
  __diagSocket(ws);
  // Le garde-temps d'OUVERTURE, et c'est le defaut principal qu'il repare.
  //
  // Une socket peut rester en CONNECTING indefiniment : le navigateur a lance le handshake,
  // les paquets partent dans le vide — reseau mobile qui bascule du wifi a la 4G, passerelle
  // qui avale la connexion sans la refuser — et il n'emet NI `open` NI `close`. Or tout le
  // rebranchement de cette page est accroche a `onclose`. Sans fermeture, rien ne reprogramme
  // rien : l'etat reste fige sur « reconnexion… », et il le reste jusqu'a ce qu'on quitte
  // l'application et qu'on y revienne — le retour, lui, declenche `visibilitychange`, qui
  // force une nouvelle socket. C'est exactement le symptome vecu sur telephone.
  //
  // Passe ce delai, on ne CROIT plus la socket : on la jette et on reprogramme.
  clearTimeout(minuterieOuverture);
  minuterieOuverture = setTimeout(() => {
    minuterieOuverture = null;
    if (socket !== ws || ws.readyState !== 0) return;
    try { ws.onopen = null; ws.onclose = null; ws.close(); } catch (_) {}
    causeCoupure = "le serveur n'a pas répondu à l'ouverture";
    echecs++;
    programmerRebranche();
  }, DELAI_OUVERTURE);
  // Le bouton suit l'état réel de la liaison : proposer « envoyer » sur une socket morte
  // ferait disparaître le message sans rien dire.
  ws.onopen = () => {
    clearTimeout(minuterieOuverture);
    minuterieOuverture = null;
    echecs = 0;
    serveurRepond = null;
    causeCoupure = "";
    coupeDepuis = 0;
    finirOuverture("");
    retirerDiag();
    dernierPouls = Date.now();
    arreterRebranche();
    reconnexionPrevue = false;
    clearTimeout(minuterieBonjour);
    minuterieBonjour = setTimeout(() => {
      minuterieBonjour = null;
      if (socket !== ws) return;
      rebrancherMaintenant("liaison ouverte mais le serveur n'a rien rejoué", true);
    }, DELAI_BONJOUR);
    // La verite du travail en cours revient avec l'etat rejoue, juste apres. En attendant on
    // leve le gel : si l'agent ne travaille plus, l'etat rejoue eteindra la pastille ; s'il
    // travaille, le compteur repart d'un chiffre juste.
    liaisonPerdue = false;
    if (debutTravail != null && !minuteur) minuteur = setInterval(majTravail, 1000);
    majTravail();
    // Le serveur ne publie l'état qu'au premier changement d'état de l'agent :
    // avant tout échange, la pastille restait sur « connexion… » alors que la
    // liaison était ouverte — le témoin mentait. Dès l'ouverture, on affiche « prêt » ;
    // le premier état réel le remplacera.
    // La liaison est ouverte, mais l'agent n'est peut-être pas encore là : son serveur
    // écoute plusieurs secondes avant que la session soit prête. Dire « prêt » ici était
    // un mensonge — on l'a cru, et le premier message partait dans le vide. L'état réel
    // arrive en rejeu dès qu'il existe ; d'ici là, on dit ce qu'on sait.
    // Repeindre SANS condition. Ce bloc ne repeignait que si l'agent n'avait jamais donne
    // son etat : sur une conversation deja ouverte une fois, la pastille restait donc sur
    // « reconnexion… » apres chaque retour de liaison, pendant que tout fonctionnait.
    peindreEtatAgent();
    majEnvoyer();
    // Les clics faits pendant la coupure partent maintenant, dans l'ordre.
    viderFile();
  };
  ws.onmessage = m => {
    const d = JSON.parse(m.data);
    // Tout ce qui arrive est un signe de vie, pouls ou pas : c'est cette date qui distingue
    // une liaison silencieuse parce que rien ne se passe d'une liaison silencieuse parce
    // qu'elle est morte.
    dernierPouls = Date.now();
    if (d.genre === "_recu") { accuserJeton(d.jeton); return; }
    if (d.genre === "_pouls") {
      serveur = d; verifierVersion(d.version, d.libelle);
      // Le pouls porte l'etat de l'agent, et c'est le filet d'integrite : toutes les 25 s,
      // ce que l'ecran affiche est recale sur ce que le serveur sait, quoi qu'il se soit
      // passe entre-temps. Sans lui, un seul evenement manque et l'ecran ment jusqu'au
      // prochain tour.
      recalerEtatAgent(d);
      recalerFond(d);
      suivreAgent(d, false);
      majDeploiement(d.deploiement); return;
    }
    if (d.genre === "_bonjour") {
      clearTimeout(minuterieBonjour);
      minuterieBonjour = null;
      serveur = d;
      verifierVersion(d.version, d.libelle);
      // Avant tout le reste : la pastille affiche encore « reconnexion… » a cet instant, et
      // le bonjour est la premiere chose qui dise ce que l'agent fait VRAIMENT.
      recalerEtatAgent(d);
      // Apres le rejeu, pas avant : c'est lui qui vient de reposer les taches de fond que
      // le serveur garde en etat, et c'est donc maintenant que les deux comptes se comparent.
      recalerFond(d);
      const enSuivi = !!suiviMaj;      // le bandeau dit deja le retour
      suivreAgent(d, true);
      majDeploiement(d.deploiement);
      // Le rejeu RALLUME les indicateurs du passe, et c'est la source la plus visible de
      // « ça tourne alors que rien ne tourne ». L'historique renvoyé contient les lignes
      // telles qu'elles ont été publiées : un vieux « voix » y rallume la pastille parole,
      // et rien derrière ne l'éteint — l'état de l'agent, lui, est envoyé AVANT l'historique,
      // donc il est déjà passé quand la ligne le rallume. Résultat : une session au repos
      // affichait « parole » et faisait défiler les mots du bandeau, après CHAQUE
      // reconnexion — donc souvent, sur un téléphone.
      //
      // Ici on sait ce que le serveur sait : s'il ne travaille pas et ne parle pas, rien ne
      // peut être en cours, quoi qu'ait rallumé le rejeu. S'il travaille ou parle vraiment,
      // on ne touche à rien : l'indicateur dit alors la vérité.
      if (!d.travail && d.etat !== "speaking" && d.etat !== "thinking") {
        toutClore("rien n'était en cours à la reconnexion");
      }
      // Le bouton « couper la lecture » pulse tant qu'une lecture est declaree en cours, et
      // sa seule extinction est l'evenement de fin. Perdre la liaison PENDANT une lecture le
      // laissait allume, a clignoter, sur une page ou plus personne ne parle. Le filet ne
      // regardait que « l'agent ne fait rien » : une tache de fond qui relance un tour
      // pendant la veille le desarmait. Or l'etat suffit a trancher — on peut travailler
      // sans lire, on ne peut pas lire sans etre « speaking ».
      if (d.etat !== "speaking") deposerLecture();
      // Le bonjour arrive APRES tout le rejeu. Donc a cet instant precis, un message encore
      // « en vol » n'a pas seulement perdu son accuse : il n'est jamais arrive — s'il etait
      // passe, son echo serait dans l'historique qu'on vient de rejouer, et l'aurait retire.
      // C'est le seul moment ou on peut le renvoyer sans risquer de le poster deux fois, et
      // sans lui, le message tape juste avant une mise en veille etait simplement perdu.
      // Un vocal garde repart AVANT les messages ecrits : il a ete dit, donc il est plus
      // ancien que tout ce qu'on a pu taper depuis, et son ordre dans la conversation compte.
      if (vocalEnAttente) renvoyerVocalEnAttente();
      direEcoutees();
      const perdus = renvoyerEnVol();
      if (perdus) noteBarre(`rebranché — ${perdus} message${perdus > 1 ? "s" : ""} renvoyé${perdus > 1 ? "s" : ""}`, true);
      // Ce qu'on vient de retrouver, dit une fois. Le silence d'apres-reconnexion laissait
      // croire que la page repartait de zero alors qu'elle rejouait cent lignes.
      else if (d.rejoue && !enSuivi) {
        noteBarre(d.travail
          ? `rebranché — ${d.rejoue} lignes retrouvées, un tour est en cours`
          : `rebranché — ${d.rejoue} lignes retrouvées`);
      }
      return;
    }
    // L'état arrive dans une enveloppe pour être distingué du flux, mais il traverse le même
    // routage : un second chemin aurait fini par diverger.
    suivreSerie(d.serie);
    if (d.genre === "_etat") { recevoir(d.evenement, true); return; }
    recevoir(d);
  };
  ws.onclose = (ev) => {
    // Une socket périmée qui se referme après qu'une nouvelle est en place ne doit ni
    // relancer un branchement, ni faire clignoter l'état.
    if (socket !== ws) return;
    clearTimeout(minuterieOuverture);
    minuterieOuverture = null;
    clearTimeout(minuterieBonjour);
    minuterieBonjour = null;
    if (suiviMaj && suiviMaj.phase === "fermeture") phaserMaj("coupee", { tCoupe: Date.now() });
    else if (suiviMaj && suiviMaj.phase === "demarrage") suiviMaj.phase = "coupee";
    majEnvoyer();
    toutClore("connexion perdue");
    // Le compteur du tour s'arrete ici : il mesurait depuis l'horloge locale, donc il
    // continuait de monter meme sur un agent mort. Le minuteur aussi — une page au repos
    // n'a rien a faire tourner.
    liaisonPerdue = true;
    if (minuteur) { clearInterval(minuteur); minuteur = null; }
    majTravail();
    // La page était-elle en arrière-plan ? Alors ce n'est pas une panne, c'est le système qui
    // a rangé l'onglet. Le compter comme un échec faisait afficher « déconnecté » au retour,
    // avec un délai de reprise de plus en plus long, pour un réseau parfaitement sain.
    const enVeille = document.visibilityState === "hidden";
    const code = ev && ev.code ? ev.code : 0;
    causeCoupure = enVeille
      ? "liaison fermée pendant que la page était en arrière-plan"
      : ((ev && ev.reason) || ({
          1001: "le serveur ou l'onglet s'est retiré",
          1005: "fermée sans motif",
          1006: "coupure réseau — aucune fermeture propre",
          1011: "erreur interne du serveur",
          1012: "le serveur redémarre",
        }[code] || `fermée (code ${code || "?"})`));
    if (!enVeille) echecs++;
    if (enVeille) {
      // Inutile de rebrancher maintenant : les minuteries d'un onglet caché sont bridées, et
      // le retour sur la page le fera immédiatement. On garde juste l'état juste.
      reconnexionPrevue = true;
      direLiaison();
      return;
    }
    programmerRebranche();
  };
}
// Sur téléphone, l'en-tête complet prend un quart de l'écran. Dès qu'on lit la conversation,
// il se replie à ses deux premières lignes (titre, état, micro, arrêter, modèle) et redevient
// entier en haut de page. Et quand on a remonté le fil, on LIT : il n'en reste qu'une ligne.
//
// La place qu'il rend est gardée en marge sous lui : sans elle le document raccourcit, le texte
// saute sous le doigt, et près d'un seuil on le repasserait aussitôt — l'en-tête battrait. On
// le rouvre donc à l'instant où cette marge deviendrait visible. La feuille de bureau ignore
// les deux classes.
const __entete = document.querySelector("header");
let __replie = false, enLecture = false, __pleine = 0, __marge = 0;
// Au dixième de pixel : `offsetHeight` arrondit, et l'arrondi se voyait — un pixel de saut.
const hautEntete = () => __entete.getBoundingClientRect().height || 0;
function poserEntete() {
  if (__entete) glisserHauteur(__entete, plierEntete, true);
}
function plierEntete() {
  const lit = __replie && !suivre;
  if (__replie && !__entete.classList.contains("compact")) __pleine = hautEntete();
  __entete.classList.toggle("compact", __replie);
  __entete.classList.toggle("relit", lit);
  enLecture = lit;
  __marge = __replie ? Math.max(0, __pleine - hautEntete()) : 0;
  __entete.style.marginBottom = __marge ? __marge + "px" : "";
}
function __plierEntete() {
  const reste = document.documentElement.scrollHeight - innerHeight;
  if (!__replie && scrollY > Math.max(160, __entete.offsetHeight || 0) && reste > 320) __replie = true;
  else if (__replie && scrollY < Math.max(8, __marge)) __replie = false;
  else return;
  poserEntete();
}
if (__entete && typeof addEventListener === "function") {
  addEventListener("scroll", __plierEntete, { passive: true });
}

brancher();
brancherDeploiement();
if (suiviMaj) poserSuivi(suiviMaj);
surveillerLiaison();

// --- « suivre » : le bouton qui ramene en bas ---------------------------------------------
//
// Il ne se decidait QU'AU defilement. C'etait le prendre par le mauvais bout : ce qui rend ce
// bouton necessaire n'est pas qu'on ait fait defiler, c'est qu'on soit LOIN DU BAS — et on
// peut s'en eloigner sans bouger le petit doigt, simplement parce que la page grandit sous
// soi. C'est exactement ce qui se passe en ouvrant une longue conversation : l'historique
// arrive par paquets de deux cents lignes, le document gagne des milliers de pixels, aucun
// evenement « scroll » n'est emis, et le bouton reste cache alors qu'on est a des ecrans du
// bas. Meme chose au retour sur l'onglet, ou apres une rotation de telephone.
//
// La distance est donc mesuree a chaque fois qu'elle peut avoir change, et le defilement
// n'est plus qu'une cause parmi d'autres.
function majSuivre() {
  const bouton = document.getElementById("bas");
  if (!bouton) return;
  const hauteur = (typeof window !== "undefined" && window.innerHeight) || 0;
  const position = (typeof window !== "undefined" && window.scrollY) || 0;
  const total = (document.body && document.body.scrollHeight) || 0;
  // 60 px de tolerance : a un demi-pouce du bas, on est en bas. Sans cette marge, un pixel
  // de sous-pixel ou une barre d'adresse qui se retracte suffirait a faire clignoter le
  // bouton. Et un document plus court que la fenetre est toujours « en bas ».
  // Pendant qu'on y va, on y est : la poursuite passe par des endroits « loin du bas ».
  const loin = !glisse && total > hauteur && hauteur + position < total - 60;
  suivre = !loin;
  if (enLecture !== (__replie && !suivre)) poserEntete();
  majTache();
  bouton.classList.toggle("vu", loin);
  placerPile();
}

// La pile de notes ne se leve que si une note PASSE sous le bouton. Elle montait a chaque
// fois : la pastille « envoyé », a gauche et loin de lui, sautait de quarante pixels des
// qu'on remontait le fil.
function doitMonter(gaucheBouton, hautBouton, notes) {
  return notes.some(n => n.droite > gaucheBouton - 8 && n.bas < hautBouton);
}
function placerPile() {
  const pile = document.getElementById("pile-barre"), bouton = document.getElementById("bas");
  if (!pile || !bouton) return;
  const notes = [...pile.children].filter(n => n.offsetHeight).map(n => ({
    droite: n.getBoundingClientRect().right,
    bas: pile.offsetHeight - n.offsetTop - n.offsetHeight }));
  const monte = bouton.classList.contains("vu")
    && doitMonter(bouton.offsetLeft, (bouton.offsetHeight || 0) + 8, notes);
  document.documentElement.style.setProperty("--bouton-bas",
    monte ? ((bouton.offsetHeight || 0) + 8) + "px" : "0px");
  glisserPile(pile);
}
if (typeof ResizeObserver === "function") {
  for (const [id, placer] of [["pile-barre", placerPile], ["pile-bas", null]]) {
    const pile = document.getElementById(id);
    if (!pile) continue;
    piles.set(pile, new Map());
    const veille = new ResizeObserver(placer || (() => glisserPile(pile)));
    for (const el of pile.children) veille.observe(el);
  }
}

// Groupe les rafales : le rejeu ajoute deux cents lignes d'affilee, et recalculer a chaque
// ligne ferait deux cents mesures de mise en page pour un seul resultat.
let __suivrePrevu = false;
function demanderMajSuivre() {
  if (__suivrePrevu) return;
  __suivrePrevu = true;
  const apres = () => { __suivrePrevu = false; majSuivre(); };
  if (typeof requestAnimationFrame === "function") requestAnimationFrame(apres);
  else setTimeout(apres, 16);
}

addEventListener("scroll", majSuivre, { passive: true });
addEventListener("resize", demanderMajSuivre);
// Le retour sur l'onglet : un telephone reveille restaure sa position sans emettre de
// defilement, et la conversation a pu grandir pendant l'absence.
addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") demanderMajSuivre();
});
// Le flux qui grandit — rejeu, nouvelle reponse, arguments deplies, image chargee. C'est LE
// cas que le defilement ne pouvait pas voir. Observer le flux et non le corps evite la
// boucle : la hauteur du bouton ne nourrit que la pile de notes, qui est hors du flux.
if (typeof ResizeObserver === "function" && flux) {
  new ResizeObserver(demanderMajSuivre).observe(flux);
}
// Et au chargement, une fois la mise en page faite : sans ça, une conversation rouverte en
// haut n'a son bouton qu'au premier geste — c'est-a-dire trop tard pour servir.
demanderMajSuivre();

zoneCogite.onclick = () => { if (!suivre) { tacheDepliee = !tacheDepliee; majTache(); } };

document.getElementById("bas").onclick = () => {
  suivre = true;
  allerEnBas(true);
  demanderMajSuivre();
};
</script></body></html>
"""

# --- servir la DERNIERE version de la page ------------------------------------------------
# `PAGE` est une constante de module : elle est figee au premier import, donc un serveur qui
# tourne sert eternellement la page telle qu'elle etait a son demarrage. C'est sans importance
# pour une application installee, et c'en est une ici — on developpe claude-talk DEPUIS
# claude-talk, en parlant. Modifier la page, recharger l'onglet, et constater qu'il ne s'est
# rien passe : le temps perdu a chercher un bug dans un correctif absent est considerable.
#
# On relit donc le fichier quand sa date de modification a bouge. Le cout est un `stat` par
# requete de page — c'est-a-dire rien — et le fichier n'est relu que s'il a change.
_SOURCE = pathlib.Path(__file__).resolve()
_cache_page: dict = {"mtime": None, "html": None}


def _version_page() -> int:
    """La date de modification du source, en secondes. L'identite de la version servie."""
    try:
        return int(_SOURCE.stat().st_mtime)
    except OSError:
        return 0


_cache_version: dict = {"cle": None, "libelle": ""}


def _libelle_version() -> str:
    """« v21 · 2026-09-29 · eedc991 », et « +modifs » si le depot a des changements.

    Derive de git a chaque fois qu'il peut avoir change, jamais ecrit a la main : un numero
    qu'on doit penser a incrementer finit toujours par mentir. Le compte de commits donne un
    ordre lisible, la date situe, le hash identifie. Sans git — archive, autre machine — la
    date de modification du fichier fait foi, ce qui est deja plus que rien."""
    racine = _SOURCE.parent.parent
    try:
        cle = (_version_page(),
               int((racine / ".git" / "index").stat().st_mtime),
               int((racine / ".git" / "HEAD").stat().st_mtime))
    except OSError:
        cle = (_version_page(),)
    if _cache_version["cle"] == cle and _cache_version["libelle"]:
        return _cache_version["libelle"]
    libelle = ""
    try:
        import subprocess
        def git(*args):
            return subprocess.run(["git", "-C", str(racine), *args], capture_output=True,
                                  text=True, timeout=3).stdout.strip()
        n, entete = git("rev-list", "--count", "HEAD"), git("log", "-1", "--format=%h %cs")
        if n and entete:
            h, date = entete.split(" ", 1)
            sale = git("status", "--porcelain", "--untracked-files=no")
            libelle = f"v{n} · {date} · {h}" + (" +modifs" if sale else "")
    except Exception:
        libelle = ""
    if not libelle:
        m = _version_page()
        libelle = time.strftime("%Y-%m-%d %H:%M", time.localtime(m)) if m else "version inconnue"
    _cache_version.update(cle=cle, libelle=libelle)
    return libelle


def _page_html() -> str:
    """Le HTML a servir, relu du disque si le fichier a change depuis la derniere fois."""
    mtime = _version_page()
    if _cache_page["mtime"] == mtime and _cache_page["html"]:
        return _cache_page["html"]
    html = PAGE
    if mtime:
        try:
            brut = _SOURCE.read_text(encoding="utf-8")
            trouve = re.search(r'PAGE = r"""(.*?)"""', brut, re.S)
            if trouve:
                html = _decorer_page(trouve.group(1))
        except OSError:
            # Le fichier a disparu ou n'est pas lisible : la version en memoire fait tres
            # bien l'affaire. Une page un peu vieille vaut mieux qu'une page absente.
            pass
    html = html.replace("__VERSION_PAGE__", str(mtime))
    html = html.replace("__VERSION_LIBELLE__", _libelle_version())
    _cache_page.update(mtime=mtime, html=html)
    return html


# Le lien de retour n'existe que si quelqu'un a dit ou retourner. Lancee a la main dans un
# terminal, la page n'a pas de « liste des sessions » ou revenir ; servie par le tableau de
# bord de la maison, elle en a une, et c'est lui qui la nomme.
_RETOUR = os.environ.get("VOIX_UI_RETOUR", "").strip()


def _decorer_page(html: str) -> str:
    """Ce qu'on ajoute au HTML brut. Extrait pour que la relecture du fichier passe par le
    MEME chemin que le chargement initial : sans ça, la page relue perdrait son lien de
    retour, et le defaut ne se verrait que sur les machines qui en ont un."""
    if not _RETOUR:
        return html
    echappe = _RETOUR.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")
    return html.replace("<!--RETOUR-->",
                        f'<a id="retour" href="{echappe}" '
                        f'title="revenir a la liste des sessions">&#8592;</a>')


PAGE = _decorer_page(PAGE)
