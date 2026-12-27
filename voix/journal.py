"""Persiste chaque conversation vocale : un transcript lisible, et de quoi la reprendre.

Le probleme resolu : une conversation finie ne laissait rien. Le tableau de bord vit en
memoire, la voix passe, et au prochain lancement on repartait de zero.

Deux choses sont conservees, et elles ne servent pas a la meme chose :

- **Un fichier Markdown par conversation**, pour la relire. C'est pour toi, pas pour la
  machine : ce qui a ete dit, ce qui a ete fait, dans l'ordre.
- **L'identifiant de session Claude Code**, pour la reprendre. Claude Code ecrit deja ses
  sessions sur disque — c'est ce qui fait marcher `--resume` — donc reprendre une
  conversation rend le contexte COMPLET, pas seulement ce que j'aurais recopie.

L'ecriture est incrementale : une coupure de courant en plein echange ne perd que le tour
en cours, pas la conversation.
"""

import json
import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path

import config

RACINE = Path(config.JOURNAL_DIR)
INDEX = RACINE / "index.jsonl"


def _horodatage() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


log = logging.getLogger("voix.journal")


class Conversation:
    """One vocal conversation, written as it happens."""

    def __init__(self, projet: str, modele: str, effort: str, reprise: str | None = None,
                 chemin: str | None = None):
        RACINE.mkdir(parents=True, exist_ok=True)
        self.debut = datetime.now()
        # Le chemin complet, pas seulement le nom du dossier : deux projets peuvent
        # s'appeler « front », et c'est le chemin qui permet de remonter en premier les
        # conversations du dossier depuis lequel on regarde.
        self.chemin = chemin or os.getcwd()
        # Le nom du projet, pas celui du dossier — ecrit ici pour que le transcript qu'on
        # relit porte lui aussi le bon nom. Voir nom_du_projet.
        self.projet = nom_du_projet(self.chemin, projet)
        # Le PID est la seule autorite fiable sur « est-elle encore ouverte ». Un marqueur
        # de fermeture ne s'ecrit que si le processus meurt proprement — et les deux jours
        # de panne silencieuse etaient precisement deux processus zombies. Un PID, on peut
        # le verifier apres coup.
        self.pid = os.getpid()
        self.fin: str | None = None
        self.modele = modele
        self.effort = effort
        self.session_id: str | None = None
        self.reprise = reprise
        self.tours = 0
        # Le SUJET de la conversation, ecrit une fois apres le premier echange. La liste les
        # nommait d'apres le dossier : quatre conversations sur le meme projet s'appelaient
        # toutes pareil et il fallait lire la derniere phrase de chacune pour deviner laquelle
        # etait laquelle.
        self.titre: str | None = None
        # La question laissee en plan par la derniere reponse de Claude, s'il y en a une.
        # Ecrite dans l'index pour que la LISTE des conversations puisse distinguer celle
        # qui attend simplement un nouveau sujet de celle dont on a interrompu le fil sur
        # une question — la seule qu'on perde vraiment en l'oubliant.
        self.attend: str | None = None
        nom = f"{self.debut:%Y-%m-%d_%H%M}_{projet}".replace("/", "-")
        # Le nom est a la MINUTE, et deux lancements du meme projet dans la meme minute
        # tombaient donc sur le meme fichier : le second ecrivait par-dessus le premier, et
        # l'index — qui deduplique par fichier — n'en gardait qu'un. Un relancement rapide,
        # apres une coupure ou un plantage, perdait ainsi le transcript precedent en silence.
        # Le suffixe ne s'ajoute qu'en cas de collision reelle, pour que les noms restent
        # ceux qu'on lit depuis toujours.
        self.fichier = RACINE / f"{nom}.md"
        rang = 2
        while self.fichier.exists():
            self.fichier = RACINE / f"{nom}-{rang}.md"
            rang += 1
        self._entete()

    def _entete(self):
        lignes = [
            f"# Conversation — {self.projet}",
            "",
            f"- **début** {_horodatage()}",
            f"- **modèle** {self.modele}, effort {self.effort}",
        ]
        if self.reprise:
            lignes.append(f"- **reprise de** `{self.reprise}`")
        lignes += ["- **session** _(en attente du premier tour)_", ""]
        self.fichier.write_text("\n".join(lignes) + "\n", encoding="utf-8")

    def _ajouter(self, texte: str):
        with self.fichier.open("a", encoding="utf-8") as fh:
            fh.write(texte)

    # --- ce qui se passe ------------------------------------------------------
    def note_titre(self, titre: str):
        """Poser le titre, une seule fois.

        Jamais rejoue : un titre qui change en cours de route rend la liste inutilisable — on
        cherche « celle sur les notifications » et elle s'appelle autrement. La premiere valeur
        gagne, y compris sur une reprise ou le sujet a derive.
        """
        titre = " ".join((titre or "").split())
        if self.titre or not titre:
            return
        self.titre = titre[:60]
        try:
            contenu = self.fichier.read_text(encoding="utf-8")
            if contenu.startswith("# Conversation"):
                fin = contenu.index("\n")
                contenu = f"# {self.titre}\n\n_{self.projet}_" + contenu[fin:]
                self.fichier.write_text(contenu, encoding="utf-8")
        except (OSError, ValueError):
            log.debug("titre non ecrit dans le transcript", exc_info=True)
        self.indexer()

    def note_session(self, session_id: str):
        """Le SDK ne donne l'identifiant qu'au premier message : on le recolle apres coup."""
        if self.session_id or not session_id:
            return
        self.session_id = session_id
        contenu = self.fichier.read_text(encoding="utf-8").replace(
            "- **session** _(en attente du premier tour)_",
            f"- **session** `{session_id}`  \n"
            f"  reprendre : `vvreprendre {session_id}`")
        self.fichier.write_text(contenu, encoding="utf-8")
        self.indexer()

    def tour_utilisateur(self, texte: str, repond: bool = False):
        self.tours += 1
        self._ajouter(f"\n## {datetime.now():%H:%M} — toi\n\n{texte.strip()}\n")
        # Repondre solde l'attente, et l'index doit l'apprendre TOUT DE SUITE : le tour qui
        # suit peut durer vingt minutes, pendant lesquelles la liste afficherait encore
        # « attend ta réponse » pour une question a laquelle on vient de repondre. On
        # n'ecrit qu'en cas de bascule : indexer chaque tour utilisateur doublerait l'index
        # pour ne rien dire de neuf.
        if repond and self.attend:
            self.attend = None
            self.indexer()

    def tour_claude(self, parle: str, outils: list[str] | None = None,
                    jetons: int | None = None, duree: float | None = None,
                    attend: str | None = None):
        detail = []
        if outils:
            detail.append(f"{len(outils)} action(s) : " + ", ".join(outils))
        if duree is not None:
            detail.append(f"{duree:.0f} s")
        if jetons:
            detail.append(f"{jetons} jetons")
        entete = f"\n## {datetime.now():%H:%M} — claude\n\n"
        if detail:
            entete += f"*{' · '.join(detail)}*\n\n"
        self._ajouter(entete + (parle.strip() or "_(rien dit)_") + "\n")
        self.attend = attend or None
        self.indexer()

    def ordre_local(self, quoi: str):
        self._ajouter(f"\n> ordre local : {quoi}\n")

    def clore(self, raison: str = ""):
        self.fin = datetime.now().isoformat(timespec="seconds")
        self._ajouter(f"\n---\n\n_fin {_horodatage()}"
                      + (f" — {raison}" if raison else "") + f", {self.tours} tour(s)._\n")
        self.indexer()

    # --- l'index -------------------------------------------------------------
    def indexer(self):
        """Append-only : le lecteur garde la derniere ligne de chaque fichier.

        Reecrire l'index a chaque tour inviterait a le corrompre sur une coupure ; ajouter
        ne peut que laisser une ligne incomplete, que le lecteur ignore."""
        ligne = {
            "fichier": self.fichier.name,
            "projet": self.projet,
            "chemin": self.chemin,
            "session_id": self.session_id,
            "titre": self.titre,
            "debut": self.debut.isoformat(timespec="seconds"),
            "maj": datetime.now().isoformat(timespec="seconds"),
            "fin": self.fin,
            "pid": self.pid,
            "tours": self.tours,
            "modele": self.modele,
            "attend": self.attend,
        }
        with INDEX.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(ligne, ensure_ascii=False) + "\n")


SIGNATURE = "voix/agent.py"   # ce qu'on doit lire dans la ligne de commande d'un agent


def _vivant(pid) -> bool:
    """Ce PID est-il encore un agent vocal ?

    Deux verifications, pas une. Un PID libere est reattribue, donc « le processus 12345
    existe » ne veut pas dire « ma conversation tourne encore » — ca peut etre un navigateur.
    On lit donc aussi la ligne de commande. Sans ce second test, une conversation morte
    apparaitrait comme active des qu'un autre programme herite du numero, et l'avertissement
    de session unique deviendrait du bruit qu'on apprend a ignorer.
    """
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", "replace")
    except (FileNotFoundError, ProcessLookupError, PermissionError, OSError):
        return False
    return SIGNATURE in cmd


def etat(d: dict) -> str:
    """« en cours », « fermée » ou « interrompue ».

    Le troisieme cas n'est pas un detail : un agent tue par un kill -9 ne laisse aucun
    marqueur de fermeture. Le presenter comme « fermee » serait faux, et comme « en cours »
    serait pire. Sa derniere activite connue reste la meilleure reponse disponible.
    """
    if _vivant(d.get("pid")):
        return "en cours"
    return "fermée" if d.get("fin") else "interrompue"


# --- comment s'appelle un projet -----------------------------------------------------------
# Le defaut qu'on corrige : le projet s'appelait d'apres son DOSSIER. « insnap » a ete
# renomme Halo il y a longtemps — le depot GitHub s'appelle Halo, le CLAUDE.md s'appelle
# Halo, l'application s'appelle Halo — mais le dossier sur le disque est reste « insnap ».
# La liste des conversations continuait donc d'annoncer un projet qui n'existe plus sous ce
# nom, et renommer le dossier casserait les chemins de tout ce qui pointe dessus.
#
# L'autorite choisie est le TITRE du CLAUDE.md du projet. C'est lui qui est ecrit a la main,
# c'est lui qu'on relit, et c'est donc lui qui dit le nom sous lequel on connait le projet.
# Le depot Git a ete essaye et jete : « socle », « piano-training », « flashcard-master »,
# « a-claude-talk » — aucun de ces noms n'est celui sous lequel je pense a ces projets.
_NOMS: dict[str, str] = {}
# Un nom, pas une phrase. Au-dela, c'est que la premiere ligne n'etait pas un titre de
# projet, et le nom du dossier vaut mieux qu'un bout de paragraphe dans une liste.
NOM_MAX = 40


def nom_du_projet(chemin: str | None, defaut: str = "") -> str:
    """Le nom sous lequel le projet se presente, a defaut celui de son dossier."""
    if not chemin:
        return defaut
    if chemin in _NOMS:
        return _NOMS[chemin] or defaut
    trouve = ""
    try:
        texte = (Path(chemin) / "CLAUDE.md").read_text(encoding="utf-8")[:400]
        for ligne in texte.splitlines():
            if not ligne.strip():
                continue
            # Seulement la PREMIERE ligne non vide : un « # » rencontre plus bas est un
            # titre de section, pas le nom du projet.
            if ligne.startswith("# "):
                # « Halo — conventions de travail » : ce qui suit le tiret decrit le
                # fichier, pas le projet.
                nom = re.split(r"\s+[—–-]\s+|\s*:\s+", ligne[2:].strip())[0].strip()
                if nom and len(nom) <= NOM_MAX:
                    trouve = nom
            break
    except (OSError, ValueError):
        pass
    _NOMS[chemin] = trouve
    return trouve or defaut


def historique(limite: int = 20, ici: str | None = None,
               sous_arbre: bool = False) -> list[dict]:
    """Les conversations, dedupliquees par fichier, celles d'ICI d'abord.

    Le tri repond a la question qu'on se pose vraiment en tapant la commande : « qu'est-ce
    que j'ai fait dans CE projet ». Une liste triee seulement par date noie les conversations
    du dossier courant sous celles de tous les autres.

    `sous_arbre` restreint au dossier courant ET a ses descendants : depuis la racine on voit
    tout, depuis un projet on ne voit que lui. C'est un choix d'AFFICHAGE, donc desactive par
    defaut — deux appelants ne doivent surtout pas etre filtres :

    - `actives()` arbitre le micro entre TOUTES les conversations vivantes, ou qu'elles
      soient ; filtrer la rendrait aveugle a celle qui detient le micro ailleurs.
    - `resoudre()` sert a `vvreprendre <identifiant>`, qui doit marcher depuis n'importe quel
      dossier — sinon reprendre une conversation demanderait de savoir d'ou elle a ete lancee,
      ce qui est precisement l'information qu'on vient chercher.
    """
    if not INDEX.is_file():
        return []
    ici = os.path.realpath(ici or os.getcwd())
    par_fichier: dict[str, dict] = {}
    for ligne in INDEX.read_text(encoding="utf-8").splitlines():
        ligne = ligne.strip()
        if not ligne:
            continue
        try:
            d = json.loads(ligne)
        except json.JSONDecodeError:
            continue  # ligne tronquee par une coupure : on l'ignore
        par_fichier[d.get("fichier", "?")] = d

    lignes = list(par_fichier.values())
    for d in lignes:
        d["etat"] = etat(d)
        # Resolu ICI plutot qu'a l'ecriture : l'index s'ajoute sans jamais se reecrire, et
        # un projet renomme doit retrouver son nom dans TOUTE son histoire, pas seulement
        # dans les conversations ouvertes apres le changement.
        d["projet"] = nom_du_projet(d.get("chemin"), d.get("projet") or "")
        chemin = d.get("chemin")
        if chemin:
            reel = os.path.realpath(chemin)
            d["ici"] = reel == ici
            # Descendant : le separateur evite qu'« /a/bc » passe pour un enfant d'« /a/b ».
            d["sous"] = (os.path.relpath(reel, ici)
                         if reel.startswith(ici + os.sep) else "")
            d["portee"] = d["ici"] or bool(d["sous"])
        else:
            # Conversations anterieures a l'enregistrement du chemin. Le nom du projet est le
            # seul indice disponible : c'est le nom du dossier de travail, donc la comparaison
            # tombe juste dans le cas courant. On marque le rapprochement comme suppose, pour
            # que l'affichage ne presente pas une deduction comme un fait.
            d["ici"] = bool(d.get("projet")) and d["projet"] == os.path.basename(ici)
            d["suppose"] = d["ici"]
            d["sous"] = ""
            # Sans chemin enregistre, on ne peut pas savoir si c'est un descendant. On ne le
            # garde donc que si le nom du projet correspond — deviner plus large reviendrait
            # a polluer la vue d'un projet avec l'historique de tous les autres.
            d["portee"] = d["ici"]
    if sous_arbre:
        lignes = [d for d in lignes if d.get("portee")]
    # « d'ici » d'abord, puis les descendants, puis la plus recemment active. Les booleens
    # sont inverses parce que le tri est descendant.
    lignes.sort(key=lambda d: (d["ici"], bool(d.get("sous")), d.get("maj", "")),
                reverse=True)
    return lignes[:limite]


def conversations(ici: str | None = None, sous_arbre: bool = True,
                  limite: int = 200) -> list[dict]:
    """Une entree par CONVERSATION REELLE, et non par lancement.

    C'est la difference qui rendait tout illisible. L'index compte les lancements : ouvrir
    l'agent six fois sur le meme projet en reprenant a chaque fois la meme session Claude
    ecrit six fichiers de transcript — donc six lignes — pour UNE conversation. Sur cette
    machine : 23 lignes pour 5 conversations. On croit que les conversations se multiplient
    et qu'on perd le contexte, alors que le contexte est intact et que c'est la LISTE qui
    compte mal.

    Le regroupement se fait sur `session_id`, qui est l'identite reelle d'une conversation
    cote Claude Code. Les lancements sans session_id (agent ouvert puis referme sans avoir
    rien dit) n'ont pas d'identite : ils restent separes mais se reconnaissent a leur zero
    tour, et l'appelant peut les ecarter.

    Chaque entree porte de quoi CHOISIR sans deviner : quand on y a parle pour la derniere
    fois, combien de tours en tout, en combien de reprises, et l'apercu du dernier echange.
    Un identifiant et une heure ne suffisent pas a se rappeler de quoi on parlait.
    """
    # La limite porte sur les CONVERSATIONS rendues, pas sur les lancements lus : tronquer
    # avant le regroupement amputait les conversations de leurs plus anciens lancements, et
    # une conversation de 59 tours en 7 reprises s'affichait « 13 tours, repris 2 fois ». Un
    # chiffre faux presente comme un total est pire qu'une liste plus longue a calculer.
    lancements = historique(10_000, ici, sous_arbre=sous_arbre)
    groupes: dict[str, dict] = {}
    for lc in lancements:
        sid = lc.get("session_id")
        # Sans identite cote Claude, chaque lancement reste lui-meme : les fusionner
        # inventerait une continuite qui n'existe pas.
        cle = sid or f"_sans_session_{lc['fichier']}"
        g = groupes.get(cle)
        if g is None:
            groupes[cle] = g = {
                "session_id": sid,
                "projet": lc.get("projet"),
                "chemin": lc.get("chemin"),
                "debut": lc.get("debut"),
                "maj": lc.get("maj"),
                "tours": 0,
                "reprises": 0,
                "fichiers": [],
                "etat": lc.get("etat"),
                "modele": lc.get("modele"),
                "titre": lc.get("titre"),
                # Pose des la creation : il n'etait ecrit que dans la branche « plus recent
                # que ce qu'on avait », jamais franchie pour le premier lancement du groupe.
                # La cle manquait donc sur toute conversation d'un seul lancement.
                "fichier": lc["fichier"],
                "pid": lc.get("pid"),
                # La question laissee en plan. C'est l'etat le plus RECENT qui fait foi :
                # une conversation reprise et poursuivie n'attend plus la question de sa
                # premiere vie.
                "attend": lc.get("attend"),
                "ici": lc.get("ici"),
                "sous": lc.get("sous"),
            }
        g["tours"] += lc.get("tours") or 0
        g["reprises"] += 1
        g["fichiers"].append(lc["fichier"])
        # Le debut est le plus ancien, la mise a jour la plus recente : la conversation
        # s'etend sur tous ses lancements, ce n'est pas une suite de conversations courtes.
        if (lc.get("debut") or "") < (g["debut"] or "\uffff"):
            g["debut"] = lc.get("debut")
        if (lc.get("maj") or "") > (g["maj"] or ""):
            g["maj"] = lc.get("maj")
            g["etat"] = lc.get("etat")       # l'etat du lancement le plus recent
            g["modele"] = lc.get("modele")
            g["fichier"] = lc["fichier"]     # ou lire la suite
            g["pid"] = lc.get("pid")
            g["attend"] = lc.get("attend")
        if lc.get("chemin") and not g["chemin"]:
            g["chemin"] = lc["chemin"]
        # Le titre vient du premier lancement qui en a un : une conversation reprise garde le
        # sujet sous lequel on la connait, meme si un lancement plus recent n'a pas de titre.
        if lc.get("titre") and not g.get("titre"):
            g["titre"] = lc["titre"]
        g["ici"] = g["ici"] or lc.get("ici")
        g["sous"] = g["sous"] or lc.get("sous")
    # Une question REELLEMENT en attente prime sur la devinette. `attend` est jusqu'ici tire
    # du dernier texte ecrit : une heuristique, qui ne voit rien quand Claude a pose sa
    # question par l'outil plutot qu'en fin de phrase. Or ce cas-la est justement celui qui
    # bloque la conversation — et si la session est morte avec sa question en vol, plus rien
    # ne la signale : son /etat.json a disparu avec le processus, et le superviseur qui
    # notifie les questions en attente n'a plus rien a lire. Le fichier des questions, lui,
    # est toujours la. On rend donc la conversation reconnaissable dans la LISTE, sans avoir
    # a la rouvrir pour l'apprendre.
    posees = _questions()
    for g in groupes.values():
        laissee = posees.get(g.get("session_id") or "")
        if laissee and laissee.get("texte"):
            g["attend"] = laissee["texte"]
    # Meme tri que l'index, en une seule cle : ce qui est ICI d'abord, puis ses descendants,
    # puis le reste — et a egalite, le plus recemment touche. On se demande « qu'est-ce que je
    # faisais dans CE projet », pas « qu'ai-je fait de plus recent, ou que ce soit ».
    # `maj` est inverse par un tri decroissant sur le tuple entier, d'ou les booleens pris a
    # l'envers : `ici` vaut True et doit passer devant.
    ordonne = sorted(groupes.values(),
                     key=lambda g: (bool(g.get("ici")), bool(g.get("sous")), g.get("maj") or ""),
                     reverse=True)
    return ordonne[:limite]


def dernier_echange(fichier: str, taille: int = 160) -> str:
    """La derniere chose qu'on a DITE dans cette conversation.

    Un identifiant et une heure ne permettent pas de se rappeler de quoi on parlait : devant
    quatre conversations ouvertes sur le meme projet, « 22:49 » et « 22:55 » ne distinguent
    rien. Une phrase, si — c'est ce qui rend la liste choisissable.

    On lit la fin du fichier, pas le debut : ce qu'on cherche est le point ou l'on s'est
    arrete, pas la façon dont on avait commence. Et on prend le tour de l'UTILISATEUR plutot
    que la reponse : c'est ce qu'on a demande dont on se souvient, pas ce qui a ete repondu.
    """
    chemin = RACINE / fichier
    try:
        # Les derniers kilo-octets suffisent et evitent de lire un transcript de plusieurs Mo
        # juste pour afficher une ligne de liste.
        taille_fichier = chemin.stat().st_size
        with chemin.open("r", encoding="utf-8", errors="replace") as fh:
            if taille_fichier > 8192:
                fh.seek(taille_fichier - 8192)
            fin = fh.read()
    except OSError:
        return ""
    dernier = ""
    for bloc in fin.split("\n## "):
        if "— toi" not in bloc.split("\n", 1)[0]:
            continue
        corps = bloc.split("\n", 1)[1] if "\n" in bloc else ""
        corps = " ".join(corps.split())
        if corps:
            dernier = corps
    return dernier[:taille] + ("…" if len(dernier) > taille else "")


def session_a_reprendre(ici: str | None = None, demandee: str | None = None,
                        auto: bool = True) -> str | None:
    """Quelle conversation ce lancement va reprendre — SANS avoir rien lance.

    La decision ne depend que de choses locales : ce qu'on a demande, le reglage
    « nouvelle conversation », et l'index que Claude Code tient sur le disque. Ni le SDK,
    ni le processus « claude », ni le reseau. Elle est donc connaissable des la premiere
    seconde, alors qu'elle n'etait lue qu'une fois le worker debout.

    Pourquoi elle existe a part : l'historique de la page etait republie APRES le
    lancement de « claude ». Mesure du 8 novembre 2026 — la page de l'agent repond a 7 s,
    c'est a cet instant que le tableau rend la main et que le telephone y arrive ; le
    worker, lui, n'etait pret qu'a 13 s. On regardait donc une conversation VIDE pendant
    six secondes, en se demandant si on venait d'en ouvrir une neuve. Avec cette
    fonction, le rejeu part en meme temps que le reste.

    Elle sert aux DEUX endroits qui tranchent — ici et dans le worker — pour qu'ils ne
    puissent pas diverger : deviner une conversation et en reprendre une autre
    afficherait l'historique du voisin, ce qui est pire que de ne rien afficher.
    """
    if demandee:
        return demandee
    if not auto:
        return None
    return (derniere_conversation(ici) or {}).get("session_id") or None


def derniere_conversation(ici: str | None = None) -> dict | None:
    """La conversation a reprendre par defaut dans ce dossier, s'il y en a une.

    Deux exclusions, et chacune evite un degat precis :

    - **sans session_id** : rien a reprendre, Claude Code n'en a pas gardé trace. La
      « reprendre » repartirait de zero en silence — exactement le symptome qu'on corrige.
    - **deja ouverte ailleurs** : deux agents sur la MEME session Claude s'ecriraient
      par-dessus. Mieux vaut une nouvelle conversation qu'une conversation corrompue.

    Exige aussi que le dossier corresponde exactement : Claude Code range ses sessions par
    repertoire, et reprendre depuis un autre dossier ne donne pas une erreur mais une session
    introuvable, donc un contexte perdu sans le moindre message.
    """
    ici = os.path.realpath(ici or os.getcwd())
    occupes = {d.get("session_id") for d in actives() if d.get("session_id")}
    for c in conversations(ici, sous_arbre=False):
        if not c.get("session_id") or not c.get("tours"):
            continue
        if c["session_id"] in occupes:
            continue
        if (c.get("chemin") and os.path.realpath(c["chemin"]) != ici):
            continue
        return c
    return None


def actives(ici: str | None = None) -> list[dict]:
    """Les conversations dont l'agent tourne encore.

    Sert a l'avertissement de session unique. Deux agents en parallele ne se cassent pas
    mutuellement — le tableau bascule de port tout seul — mais ils se disputent le micro et
    les quotas, et c'est ainsi qu'on se retrouve avec un zombie qui mange la fenetre de rate
    limit sans que personne l'ecoute.
    """
    return [d for d in historique(200, ici) if d["etat"] == "en cours"]


SESSIONS = Path.home() / ".claude" / "projects"


# Les questions posées et pas encore répondues, une par session. Sur le disque, et non en
# mémoire du processus : c'est exactement quand l'application se ferme — Ctrl-C, téléphone
# posé, machine qui redémarre — qu'une question en attente a le plus de chances d'être
# oubliée. Elle doit revenir au relancement, sinon la conversation reste arrêtée sur une
# question que plus personne ne voit.
QUESTIONS = RACINE / "questions.json"


def _questions() -> dict:
    try:
        return json.loads(QUESTIONS.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        return {}


def noter_question(sid: str | None, question: dict) -> None:
    """Retenir qu'une question attend sa réponse dans cette session."""
    if not sid:
        return
    etat = _questions()
    etat[sid] = question
    try:
        QUESTIONS.parent.mkdir(parents=True, exist_ok=True)
        QUESTIONS.write_text(json.dumps(etat, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        log.debug("question non enregistree", exc_info=True)


def effacer_question(sid: str | None) -> None:
    if not sid:
        return
    etat = _questions()
    if etat.pop(sid, None) is None:
        return
    try:
        QUESTIONS.write_text(json.dumps(etat, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        log.debug("question non effacee", exc_info=True)


def question_en_attente(sid: str | None) -> dict | None:
    """La question laissée en plan par un lancement précédent, s'il y en a une."""
    return _questions().get(sid) if sid else None


# Ce qui attend « à la suite », un fichier par session. Sur le disque pour la raison des
# questions juste au-dessus : la file ne vivait qu'en mémoire, et le 23 décembre 2026 une
# mise à jour de la conversation piano a emporté avec le processus la consigne qui y
# attendait, sans un mot. Un fichier par session, et non un registre commun : neuf agents
# écrivent en même temps, et une relecture-réécriture partagée perdrait celle du voisin.
ATTENTE = Path(os.environ.get("VOIX_ATTENTE") or RACINE / "attente")


def _fichier_attente(sid: str | None) -> Path | None:
    # L'identifiant devient un nom de fichier : tout ce qui n'en est pas un est refusé.
    return ATTENTE / f"{sid}.json" if sid and re.fullmatch(r"[\w-]{1,80}", sid) else None


def garder_file(sid: str | None, etat: dict | None) -> bool:
    """Écrire ce qui attend dans cette session. `None` efface. Vrai si c'est à l'abri."""
    fichier = _fichier_attente(sid)
    if fichier is None:
        return False
    try:
        if not etat:
            fichier.unlink(missing_ok=True)
            return True
        fichier.parent.mkdir(parents=True, exist_ok=True)
        # Écrit à côté puis renommé : tué au milieu, l'agent laisse l'ancienne version
        # entière plutôt qu'une moitié de la nouvelle.
        neuf = fichier.with_suffix(".neuf")
        neuf.write_text(json.dumps(etat, ensure_ascii=False, indent=1, default=str),
                        encoding="utf-8")
        os.replace(neuf, fichier)
        return True
    except OSError:
        log.warning("file d'attente non enregistree (%s)", sid, exc_info=True)
        return False


def file_gardee(sid: str | None) -> dict | None:
    """Ce qui attendait dans cette session quand elle s'est fermée. None si rien."""
    fichier = _fichier_attente(sid)
    if fichier is None:
        return None
    try:
        etat = json.loads(fichier.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return etat if isinstance(etat, dict) else None


def poids_session(sid: str) -> int:
    """Ce que pese une conversation sur disque, en jetons de contexte. 0 si on ne sait pas.

    Lu dans le dernier `usage` ecrit par Claude Code : entree neuve + lecture de cache +
    ecriture de cache, c'est-a-dire tout ce que le modele a RELU au dernier aller-retour.
    C'est la seule mesure honnete du poids — le nombre de tours n'en dit rien, une
    conversation de vingt tours sur de gros fichiers pese plus que cent tours de questions
    courtes.

    Pourquoi le dire au moment de reprendre, et pas seulement en cours de route : c'est la
    qu'on peut encore choisir. Une fois la question posee dans une conversation de 900 k,
    elle est payee.
    """
    if not sid or not SESSIONS.is_dir():
        return 0
    fichiers = list(SESSIONS.glob(f"*/{sid}.jsonl"))
    if not fichiers:
        return 0
    poids = 0
    try:
        with fichiers[0].open(encoding="utf-8", errors="replace") as f:
            for ligne in f:
                # Filtre avant de parser : ces fichiers pesent des dizaines de Mo, et
                # json.loads sur chaque ligne coutait plusieurs secondes au demarrage.
                if '"usage"' not in ligne:
                    continue
                try:
                    u = (json.loads(ligne).get("message") or {}).get("usage") or {}
                except (ValueError, TypeError, AttributeError):
                    continue
                total = (int(u.get("input_tokens") or 0)
                         + int(u.get("cache_read_input_tokens") or 0)
                         + int(u.get("cache_creation_input_tokens") or 0))
                if total:
                    poids = total
    except OSError:
        return 0
    return poids


def dossier_de_session(sid: str) -> str | None:
    """Le repertoire de travail dans lequel une session Claude Code a ete ouverte.

    C'est la piece qui manquait, et son absence etait un vrai piege : Claude Code range ses
    sessions PAR REPERTOIRE. Reprendre depuis un autre dossier ne donne pas une erreur, ca
    donne une session introuvable — donc une conversation qui repart de zero en silence,
    exactement ce qu'on croyait avoir repare.

    On lit la source d'autorite : le champ `cwd` du fichier de session lui-meme. Ca marche
    aussi pour les conversations anterieures a l'enregistrement du chemin dans notre index, et
    ca ne demande pas de deviner un chemin depuis un nom de dossier aplati (« a-b » peut venir
    de « a/b » comme de « a-b »).

    Le PREMIER cwd, pas le plus frequent : Claude Code change de repertoire en travaillant, et
    ce qu'on veut est celui d'ouverture.
    """
    if not sid or not SESSIONS.is_dir():
        return None
    for fichier in SESSIONS.glob(f"*/{sid}.jsonl"):
        try:
            with fichier.open(encoding="utf-8") as fh:
                for ligne in fh:
                    ligne = ligne.strip()
                    if not ligne:
                        continue
                    try:
                        d = json.loads(ligne)
                    except json.JSONDecodeError:
                        continue
                    if d.get("cwd"):
                        return d["cwd"]
        except OSError:
            continue
    return None


def compte_messages(sid: str, dossier: str | None = None) -> int:
    """Combien de messages Claude Code a sur disque pour cette session.

    Sert a verifier qu'une reprise va reellement recharger quelque chose, avant de lancer
    l'agent. Zero message veut dire que la reprise partira de rien, et il vaut mieux le savoir
    avant de parler pendant dix minutes a une session amnesique.
    """
    try:
        from claude_agent_sdk import get_session_messages
        return len(get_session_messages(sid, directory=dossier))
    except Exception:
        return -1


def attendre_transcript(sid: str, patience: float = 4.0, calme: float = 0.6) -> bool:
    """Attendre que Claude Code ait fini d'ecrire la session qu'on veut reprendre.

    Le degat repare : relancer une conversation dans la seconde qui suit la fermeture de la
    precedente — ce qu'on fait sans y penser, en tapant « vv » juste apres un Ctrl-C — tombait
    parfois sur un transcript encore en cours d'ecriture. Claude Code ne rale pas dans ce
    cas : il ouvre une conversation NEUVE, et tout le contexte est perdu en silence. Quelques
    dixiemes de seconde d'attente valent mieux qu'une heure de travail qu'il faut reexpliquer.

    Rend True si le fichier existe et ne bouge plus, False s'il reste introuvable — auquel cas
    la reprise se tentera quand meme : mieux vaut essayer que refuser sur une heuristique.
    """
    fichiers = list(SESSIONS.glob(f"*/{sid}.jsonl")) if sid and SESSIONS.is_dir() else []
    if not fichiers:
        return False
    fichier = fichiers[0]
    fin = time.monotonic() + max(0.0, patience)
    dernier = None
    while time.monotonic() < fin:
        try:
            marque = fichier.stat().st_mtime_ns
        except OSError:
            return False
        if marque == dernier:
            return True
        dernier = marque
        time.sleep(calme)
    log.warning("le transcript de %s bouge encore apres %.1f s — reprise tentee quand meme",
                sid[:8], patience)
    return True


# Combien de messages de l'historique on rejoue au maximum sur le tableau. Une conversation
# de soixante tours en compte huit cents : tout rejouer remplirait la memoire de la page et
# chasserait la session en cours. On garde donc les plus RECENTS, et on dit ce qu'on a laisse.
# Assez pour une conversation de soixante tours rejouee ENTIEREMENT : mesure, elle produit
# environ 1 200 lignes. Tronquer au milieu d'une reprise donnerait l'impression que la
# conversation commence en cours de route.
REJEU_MAX = 2000

# Les sorties d'outils completes pesaient 4,76 Mo sur cette meme session — 85 % du volume,
# pour des sorties de `cat` vieilles de trois semaines. Ce qui compte en relecture est qu'un
# outil a rendu quelque chose, et son debut.
RESULTAT_MAX = 400

# Combien d'octets de la FIN du transcript on relit. Une transcription de Claude Code n'a
# aucune taille bornee : celle d'insnap pesait 334 Mo le 8 novembre 2026, et le chargement
# complet du SDK en tirait les 21 lignes qu'on affiche en 164 SECONDES, pour 1,9 Go de RSS
# sur une machine qui en a 4,7. Pendant ce temps la page de l'agent ne repondait pas, le
# lanceur le declarait mort et tuait son groupe de processus : « je reviens sur la
# conversation et elle rouvre a neuf ». Le cout etait invisible tant que les transcripts
# restaient petits ; il ne l'est plus.
#
# On ne lit donc que la fin. Ce n'est pas une approximation : `rejouer_session` renvoie
# deja `evenements[-limite:]`, donc tout ce qui precede etait parse pour etre jete. Huit
# megaoctets couvrent tres largement les 2 000 evenements de REJEU_MAX — la session de
# soixante tours qui en produit 1 200 pese 5,6 Mo en entier.
REJEU_OCTETS = 8 * 1024 * 1024


# Ce que la machine glisse dans le fil SOUS LE ROLE « user », et que l'utilisateur n'a jamais
# tape. Mesure du 13 octobre 2026 sur les 1 982 messages « user » a contenu texte de toutes
# les sessions de cette machine : 1 858 viennent vraiment de lui, 124 non — notifications de
# fin de tache de fond (61), resumes de compaction (30), commandes locales et leur sortie
# (33). Rejoues tels quels, ces 124-la s'affichaient en « toi » : la page affirmait qu'il
# avait ecrit un bloc XML de quinze lignes. On ne peut pas relire une conversation dont on ne
# sait plus qui a parle.
INJECTE = (
    "<task-notification>",
    "<local-command-caveat>",
    "<local-command-stdout>",
    "<command-name>",
    "<command-message>",
    "<system-reminder>",
    "Caveat: The messages below were generated by the user",
    "This session is being continued from a previous conversation",
)

_STATUTS = {"completed": "terminée", "failed": "échouée", "cancelled": "annulée"}


def message_injecte(texte: str) -> bool:
    """Vrai si ce message « utilisateur » vient de la machine et non de l'utilisateur."""
    return texte.lstrip().startswith(INJECTE)


def _balise(texte: str, nom: str) -> str:
    """Le contenu de <nom>…</nom>, ou une chaine vide. Pas de parseur XML : ces blocs ne sont
    pas du XML valide — plusieurs <task-id> frere a frere, rien n'est echappe — et un parseur
    strict levait la ou on veut justement degrader en silence."""
    ouvre, ferme = f"<{nom}>", f"</{nom}>"
    i = texte.find(ouvre)
    if i < 0:
        return ""
    j = texte.find(ferme, i)
    return texte[i + len(ouvre):j if j >= 0 else None].strip()


def libelle_injecte(texte: str) -> str:
    """Une ligne lisible pour un message insere par la machine.

    Masquer ces messages serait plus simple, et ce serait une perte : la fin d'une tache de
    fond est une vraie information — c'est meme souvent la seule trace qu'un travail lance il
    y a vingt minutes a abouti. Ce qui etait faux, ce n'est pas qu'on les montre : c'est
    qu'on les attribuait a quelqu'un.
    """
    t = texte.lstrip()
    if t.startswith("<task-notification>"):
        statut = _STATUTS.get(_balise(t, "status"), "terminée")
        resume = _balise(t, "summary") or _balise(t, "task-id")
        resume = resume[:200] + (" […]" if len(resume) > 200 else "")
        return f"tâche de fond {statut} — {resume}" if resume else f"tâche de fond {statut}"
    if t.startswith("This session is being continued"):
        return "conversation compactée — Claude est reparti sur un résumé"
    if t.startswith(("<command-name>", "<command-message>")):
        return f"commande locale : {_balise(t, 'command-name') or '?'}"
    if t.startswith("<local-command-stdout>"):
        return "sortie d'une commande locale"
    if t.startswith(("<local-command-caveat>", "Caveat:")):
        return "ce qui suit vient d'une commande locale, pas de toi"
    if t.startswith("<system-reminder>"):
        return "rappel système inséré dans le fil"
    return "message inséré par la machine"


class _Message:
    """Juste assez pour que la boucle de rejeu ne sache pas d'ou vient la ligne.

    `rejouer_session` ne lit que `.message` — et `.quand` s'il y est. Reproduire ca ne
    demande pas le SDK — et le SDK, lui, demande le fichier entier."""

    __slots__ = ("message", "quand")

    def __init__(self, charge: dict, quand=None):
        self.message = charge
        self.quand = quand


def fichier_de_session(sid: str, dossier: str | None = None) -> Path | None:
    """Le `.jsonl` d'une session, s'il existe."""
    if not sid or not SESSIONS.is_dir():
        return None
    for fichier in SESSIONS.glob(f"*/{sid}.jsonl"):
        return fichier
    return None


def messages_de_la_fin(sid: str, dossier: str | None = None,
                       octets: int = REJEU_OCTETS) -> list | None:
    """Les derniers messages du transcript, lus par la FIN du fichier.

    Renvoie None si le fichier est introuvable — a l'appelant de se rabattre sur le SDK.

    Un fichier plus petit que le budget est lu en entier : la lecture par la fin ne doit
    rien changer au cas courant, qui est le seul que les tests voyaient jusqu'ici.
    Au-dela, on se place a `taille - octets` et on JETTE la premiere ligne, forcement
    coupee en deux. L'oublier donnerait un `json.JSONDecodeError` sur la ligne la plus
    ancienne a chaque rejeu d'une grosse conversation — une erreur qui ne se voit pas,
    puisqu'elle est avalee ligne par ligne, mais qui mange un message.
    """
    fichier = fichier_de_session(sid, dossier)
    if fichier is None:
        return None
    messages: list = []
    try:
        taille = fichier.stat().st_size
        with fichier.open("rb") as fh:
            if taille > octets:
                fh.seek(taille - octets)
                fh.readline()
            for brute in fh:
                # Filtrer avant de parser : la meme lecon que `poids_contexte`, et c'est
                # elle qui fait la difference entre une seconde et une minute.
                if b'"message"' not in brute:
                    continue
                try:
                    d = json.loads(brute.decode("utf-8", "replace"))
                except (ValueError, UnicodeDecodeError):
                    continue
                if not isinstance(d, dict):
                    continue
                # Le travail interieur d'un sous-agent n'est pas la conversation : le
                # rejouer ferait apparaitre, sous le nom de l'utilisateur, des consignes
                # qu'il n'a jamais ecrites. Le direct ne les publie pas davantage.
                if d.get("isSidechain"):
                    continue
                # Depuis la mi-decembre 2026, le CLI range aussi dans le transcript une copie
                # de ce qu'il envoie a l'API (`api-request-blob`), sans identifiant ni date.
                # Mesure du 23 : 148 des 150 derniers transcripts en portent, et chaque
                # reponse recopiee revenait une seconde fois a l'ecran, sous la question
                # SUIVANTE. Seules les lignes « user » et « assistant » sont la conversation.
                if d.get("type") not in ("user", "assistant"):
                    continue
                charge = d.get("message")
                if isinstance(charge, dict):
                    messages.append(_Message(charge, d.get("timestamp")))
    except OSError:
        return None
    return messages


def rejouer_session(sid: str, dossier: str | None = None,
                    limite: int = REJEU_MAX) -> tuple[list[dict], int]:
    """L'historique d'une session, converti en evenements du tableau.

    Reprendre une conversation rendait le contexte complet a Claude mais laissait la page
    VIDE : le tableau vit en memoire du processus, et un nouveau processus part de rien. On
    relit donc ce que Claude Code a ecrit sur disque, et on le republie.

    **On rejoue tout ce qui a du contenu**, ligne par ligne comme en direct : ce que tu as dit,
    la reflexion, ce qu'il a ecrit, chaque appel d'outil avec son resultat, et le bilan du
    tour. Les filtres du tableau decident ensuite de ce qui s'affiche — c'est leur role, et ca
    evite d'avoir a choisir a ta place.

    Deux exceptions, mesurees et non supposees sur une session de soixante tours :

    - **La reflexion est ecartee** parce qu'elle est VIDE sur disque : 349 blocs `thinking`
      pour 0 Ko de contenu. Les rejouer ajouterait 349 lignes blanches.
    - **Les sorties d'outils sont tronquees** a `RESULTAT_MAX` caracteres. Completes, elles
      pesaient 4,76 Mo — 85 % du volume total — pour des sorties de `cat` vieilles de trois
      semaines. Ce qui compte en relecture est qu'un outil a rendu quelque chose, et son
      debut ; la trace complete vit dans la session Claude Code, qui est intacte.

    Renvoie (evenements, nombre d'evenements ecartes par la limite).
    """
    if not sid:
        return [], 0
    messages = messages_de_la_fin(sid, dossier)
    if messages is None:
        # Pas de fichier la ou on l'attend : le SDK sait peut-etre le trouver ailleurs.
        try:
            from claude_agent_sdk import get_session_messages
            messages = get_session_messages(sid, directory=dossier)
        except Exception:
            return [], 0

    import recit
    from worker import _cible

    evenements: list[dict] = []
    outils: list[str] = []      # les actions du tour en cours, pour son bilan

    def clore_tour():
        if not outils:
            return
        apercu_actions = ", ".join(outils[:8]) + (" …" if len(outils) > 8 else "")
        bilan = {"genre": "tour", "actions": len(outils), "texte": apercu_actions}
        outils.clear()
        # Le bilan se pose AVANT la conclusion du tour, jamais apres.
        #
        # Signale le 25 novembre 2026 : « quand je reviens sur les conversations, au lieu
        # d'avoir le dernier message, j'ai outil bash monter la version et pousser, alors
        # que je devrais avoir un message que je peux ecouter ». La ligne lue etait celle-ci,
        # et elle etait la DERNIERE du flux rejoue : dans un transcript, les appels d'outils
        # d'un tour precedent la reponse, donc le bilan accumule jusqu'au bout arrivait
        # apres elle.
        #
        # En direct la ligne est muette — le worker l'emet sans `texte`, avec des jetons et
        # une duree, et personne ne la lit. Ici elle porte la liste des outils, ce qui est
        # utile quand on filtre les appels un par un, et franchement bavard en bas d'ecran.
        #
        # Une conversation se termine par ce qu'il a REPONDU : c'est la seule ligne qu'on
        # vient relire, et la seule qui porte le bouton « ecouter ». On recule donc sur la
        # conclusion — une reponse arrive souvent en plusieurs blocs de texte — et on glisse
        # le bilan juste avant. Un tour coupe en plein travail, lui, n'a pas de conclusion :
        # son bilan reste en queue, et c'est exact.
        i = len(evenements)
        while i > 0 and evenements[i - 1].get("genre") == "texte":
            i -= 1
        evenements.insert(i, bilan)

    for m in messages:
        charge = getattr(m, "message", None)
        if not isinstance(charge, dict):
            continue
        role = charge.get("role")
        contenu = charge.get("content")

        if role == "user":
            if isinstance(contenu, str) and contenu.strip():
                clore_tour()
                texte = contenu.strip()
                # « toi » veut dire « il l'a dit ». Le role « user » du transcript, lui, veut
                # seulement dire « ce n'etait pas le modele » — le CLI s'en sert aussi pour
                # ses propres injections. Confondre les deux faisait signer a l'utilisateur
                # des messages qu'il n'avait pas ecrits.
                if message_injecte(texte):
                    evenements.append({"genre": "systeme",
                                       "texte": libelle_injecte(texte)})
                else:
                    evenements.append({"genre": "toi", "texte": texte})
            elif isinstance(contenu, list):
                for bloc in contenu:
                    if not isinstance(bloc, dict) or bloc.get("type") != "tool_result":
                        continue
                    brut = bloc.get("content")
                    if isinstance(brut, list):
                        brut = " ".join(b.get("text", "") for b in brut
                                        if isinstance(b, dict))
                    texte = str(brut or "").strip()
                    if not texte:
                        continue
                    coupe = len(texte) > RESULTAT_MAX
                    evenements.append({
                        "genre": "resultat",
                        "texte": texte[:RESULTAT_MAX] + (" […]" if coupe else ""),
                        "id": bloc.get("tool_use_id"),
                        "echec": bool(bloc.get("is_error")),
                        "tronque": coupe,
                    })
            continue

        if role != "assistant" or not isinstance(contenu, list):
            continue
        for bloc in contenu:
            if not isinstance(bloc, dict):
                continue
            sorte = bloc.get("type")
            if sorte == "text" and (bloc.get("text") or "").strip():
                # L'identifiant et la date partent avec : c'est ce qui permet de dire, a la
                # reprise, si cette reponse-la a deja ete ecoutee.
                evenements.append({"genre": "texte", "texte": bloc["text"].strip(),
                                   "rid": charge.get("id") or "",
                                   "quand": getattr(m, "quand", None)})
            elif sorte == "tool_use":
                nom = bloc.get("name") or "?"
                cible = _cible(nom, bloc.get("input") or {})
                outils.append(f"{nom} {cible}".strip())
                # Une ligne par appel, comme en direct, avec son identifiant : c'est lui qui
                # rattache le resultat a l'action.
                # Les memes mots qu'en direct, et des arguments abreges : l'historique repart
                # vers le telephone a chaque reconnexion.
                args = bloc.get("input") or {}
                evenements.append({"genre": "outil", "nom": nom, "cible": cible,
                                   "id": bloc.get("id"), "args": recit.abreger(args),
                                   **recit.decrire(nom, args)})

    clore_tour()
    ecartes = max(0, len(evenements) - limite)
    return evenements[-limite:], ecartes


def _quand(iso: str | None, relatif: bool = False) -> str:
    """Une date lisible. « il y a 3 min » vaut mieux qu'un horodatage pour ce qui vient de
    se passer, et un horodatage vaut mieux qu'« il y a 4 jours » pour ce qui est ancien."""
    if not iso:
        return "—"
    try:
        t = datetime.fromisoformat(iso)
    except ValueError:
        return "—"
    if not relatif:
        return t.strftime("%d/%m %H:%M")
    ecart = (datetime.now() - t).total_seconds()
    if ecart < 90:
        return "à l'instant"
    if ecart < 3600:
        return f"il y a {int(ecart // 60)} min"
    if ecart < 86400:
        return f"il y a {int(ecart // 3600)} h"
    return t.strftime("%d/%m %H:%M")


def apercu(limite: int = 15, ici: str | None = None, tout: bool = False) -> list[str]:
    """La liste, mise en forme. Ici plutot que dans le script fish : une logique d'affichage
    enfouie dans un heredoc n'est ni relisible ni testable.

    Par defaut, restreinte au dossier courant et a ses descendants : depuis la racine on voit
    tout, depuis un projet on ne voit que lui. `tout` leve la restriction — et le nombre de
    conversations masquees est toujours annonce, parce qu'une liste qui raccourcit sans le
    dire se lit comme une perte de donnees.
    """
    ici = os.path.realpath(ici or os.getcwd())
    # Une ligne par CONVERSATION, pas par lancement. Rouvrir l'agent six fois sur le meme
    # projet en reprenant la meme session ecrivait six lignes pour une seule conversation :
    # 23 lignes pour 5 conversations reelles. On croyait que les conversations se
    # multipliaient et qu'on perdait le contexte, alors que le contexte etait intact.
    lignes = conversations(ici, sous_arbre=not tout, limite=limite)
    caches = 0
    if not tout:
        # Compte sur l'ensemble, pas sur la page : « 3 masquees » alors qu'il y en a 40 serait
        # un chiffre faux presente comme exact.
        caches = (len(conversations(ici, sous_arbre=False, limite=10_000))
                  - len(conversations(ici, sous_arbre=True, limite=10_000)))
    if not lignes:
        vide = ["  aucune conversation lancée depuis ici"]
        if caches:
            vide += ["", f"  {caches} ailleurs sur la machine — « vvconv --tout » les montre,",
                     "  ou place-toi plus haut dans l'arborescence."]
        return vide if caches else ["  aucune conversation enregistrée"]

    sortie: list[str] = []
    vivantes = [d for d in lignes if d["etat"] == "en cours"]
    if len(vivantes) > 1:
        sortie += [f"  ⚠  {len(vivantes)} sessions actives en même temps — elles se partagent",
                   "     le micro et la fenêtre de quota. « vvstop » les ferme.", ""]
    elif vivantes:
        sortie += ["  1 session active.", ""]

    section = None
    for i, d in enumerate(lignes, 1):
        if d["ici"]:
            titre = "ce dossier"
        elif d.get("sous"):
            titre = "sous-dossiers"
        else:
            titre = "ailleurs"
        if titre != section:
            section = titre
            sortie += [f"  ── {titre}" + (f" : {ici}" if titre == "ce dossier" else "") + " ──",
                       ""]

        etiquette = {"en cours": "● en cours", "fermée": "○ fermée",
                     "interrompue": "◍ interrompue"}.get(d["etat"], d["etat"])
        nom = d.get("titre") or d.get("projet") or "?"
        sortie.append(f"  {i:2d}. {nom[:34]:<34} {etiquette}")
        if d.get("titre") and d.get("projet"):
            sortie.append(f"      {d['projet']}")

        # Le couple demarrage / derniere activite. Pour une conversation vivante la
        # « fin » n'existe pas encore : ce qui compte est la derniere fois qu'elle a bouge.
        if d["etat"] == "en cours":
            droite = f"activité  {_quand(d.get('maj'), relatif=True)}  (pid {d.get('pid')})"
        elif d.get("fin"):
            droite = f"fermée    {_quand(d['fin'])}"
        else:
            droite = f"dernier signe  {_quand(d.get('maj'))}"
        sortie.append(f"      début     {_quand(d.get('debut'))}      {droite}")
        # « en N lancements » dit ce qui manquait : cette conversation a ete reprise, elle
        # n'est pas une conversation courte de plus.
        reprises = d.get("reprises", 1)
        suite = f" · repris {reprises} fois" if reprises > 1 else ""
        sortie.append(f"      {d.get('tours', 0)} tour(s){suite} · {d.get('modele') or '?'}")
        if d.get("sous"):
            # Le sous-chemin relatif plutot que l'absolu : depuis la racine d'un projet, ce
            # qu'on veut savoir est « dans quel sous-dossier », pas le chemin complet.
            sortie.append(f"      ./{d['sous']}")
        elif d.get("chemin"):
            sortie.append(f"      {d['chemin']}")
        elif d.get("suppose"):
            sortie.append("      chemin non enregistré — rapproché d'ici par le nom du projet")
        else:
            sortie.append("      chemin non enregistré (conversation antérieure au suivi)")
        if d.get("session_id"):
            sortie.append(f"      {d['session_id']}")
        sortie.append("")

    sortie += ["  reprendre : vvreprendre 1   (ou l'identifiant de session)",
               "  relire    : vvlire 1",
               "  « vv » reprend tout seul la dernière d'ici ; « vvneuf » en ouvre une neuve."]
    if caches:
        sortie.append(f"  {caches} conversation(s) hors de ce dossier — « vvconv --tout »")
    return sortie


def resoudre(reference: str, ici: str | None = None, tout: bool = False) -> dict | None:
    """Un rang (« 1 » = la premiere de la liste), un identifiant de session, ou un bout de nom.

    Le rang est resolu sur EXACTEMENT la liste qu'affiche `apercu` — meme dossier, meme
    portee, meme regroupement. C'etait faux : l'affichage numerotait une liste restreinte au
    sous-arbre et la resolution cherchait dans la liste complete, si bien que « vvreprendre 3 »
    pouvait reprendre une autre conversation que la troisieme affichee. Silencieusement, et en
    donnant l'impression qu'une conversation repartait toute seule.

    Un identifiant, lui, est cherche PARTOUT : il designe une conversation precise, et exiger
    d'etre dans le bon dossier pour l'utiliser reviendrait a demander l'information qu'on vient
    justement chercher.
    """
    if reference.isdigit():
        liste = conversations(ici, sous_arbre=not tout)
        rang = int(reference)
        return liste[rang - 1] if 1 <= rang <= len(liste) else None
    partout = conversations(ici, sous_arbre=False, limite=1000)
    for d in partout:
        if d.get("session_id") == reference:
            return d
    for d in partout:
        if reference in (d.get("session_id") or "") or reference in (d.get("fichier") or ""):
            return d
    return None
