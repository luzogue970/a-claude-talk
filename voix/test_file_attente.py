#!/usr/bin/env python3
"""« À la suite » : la tâche suivante part dans un tour NEUF, pas dans celui qui tourne.

Ce qui se passait avant, et qui n'était écrit nulle part. Envoyer un message pendant qu'un
tour travaille n'ouvre pas un second tour : `Worker.envoyer` appelle `client.query` sur une
session déjà occupée, et le SDK injecte le texte DANS le tour en cours. Le journal le dit
lui-même — il recolle les deux demandes en « A / B ». Trois conséquences, aucune voulue :

- la nouvelle tâche est lue au milieu du plan de l'ancienne ;
- le bilan parlé, la durée et les jetons comptent pour les deux ;
- `_ajuster_effort` est sauté (`if not deja_occupe`), donc une tâche dure envoyée pendant
  une tâche simple tourne à l'effort de la simple.

C'est parfois exactement ce qu'on veut — « non, pas ce fichier », « ajoute les tests ». Ce
n'est presque jamais ce qu'on veut quand on ajoute une TÂCHE. D'où la file, et d'où ce
fichier : il tient les trois niveaux.

- TU : la file elle-même — ajouter, retirer, vider, et dire pourquoi elle ne part pas.
- TI : la file branchée à la fin d'un tour, à la commande de la page et à `/etat.json`.
- TF : le parcours tel qu'on le vit — un tour tourne, je mets une tâche à la suite, le tour
  finit, elle part seule, et son tour à elle ne parle que d'elle.

Les deux garde-fous valent le reste : une file qui partirait pendant qu'une QUESTION attend
sa réponse ferait passer le message pour cette réponse, et une file qui partirait contre un
MUR DE QUOTA reprendrait un 429 dans la seconde en grillant la reprise déjà programmée.
Dans les deux cas on reproduirait, par une autre porte, le dégât qu'elle corrige.
"""

import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

# Avant tout import du projet : la file s'écrit sur le disque, et celle d'un test ne doit
# jamais revenir dans une vraie conversation.
BAC = tempfile.TemporaryDirectory(prefix="claude-talk-attente-")
os.environ["VOIX_ATTENTE"] = BAC.name
os.environ["VOIX_REPRISE"] = os.path.join(BAC.name, "reprise")
os.environ["VOIX_REGLAGES"] = os.path.join(BAC.name, "reglages.json")
os.environ.pop("VOIX_REPRISE_AUTO", None)

ok = True


def dire(bon, texte):
    global ok
    ok = ok and bon
    print(f"  {'OK  ' if bon else 'ECHEC'} {texte}")


class WorkerFactice:
    def __init__(self, occupe=False, mur=False, sid="sess-file"):
        self.occupe = occupe
        self._mur_annonce = mur
        self.session_id = sid


class SessionFactice:
    def __init__(self):
        self.envoyes = []

    def generate_reply(self, user_input="", input_modality="text"):
        self.envoyes.append((user_input, input_modality))


def sur_le_disque(sid="sess-file"):
    """Ce qu'un agent neuf retrouverait."""
    f = Path(BAC.name) / f"{sid}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None


def vieillir(sid, heures):
    f = Path(BAC.name) / f"{sid}.json"
    d = json.loads(f.read_text(encoding="utf-8"))
    d["ecrit"] = time.time() - heures * 3600
    f.write_text(json.dumps(d), encoding="utf-8")


def agent_nu(occupe=False, mur=False, sess=None, sid="sess-file"):
    """Un Voix sans son __init__ (qui exige une vraie session LiveKit).

    Les vraies méthodes sont exercées, pas une imitation : c'est le comportement de
    l'application qu'on teste.
    """
    from agent import Voix

    v = Voix.__new__(Voix)
    v._amorcer_etat()
    v.worker = WorkerFactice(occupe=occupe, mur=mur, sid=sid)
    v.tableau = None
    v._session_directe = sess if sess is not None else SessionFactice()
    v._activity = None
    v._tape_en_attente = False
    v._attend_reponse = None
    v.vus = []
    v._voir = lambda genre, **d: v.vus.append((genre, d))
    # Le vrai script fermerait la conversation d'ou l'on lance ces tests.
    v.lanceur, v.lanceur_rend = [], (0, "")

    async def lanceur(*options):
        v.lanceur.append(options)
        return v.lanceur_rend
    v._maj_lanceur = lanceur
    return v


def etats(v, genre="file"):
    return [d for g, d in v.vus if g == genre]


# ======================================================================================
# TU — la file toute seule
# ======================================================================================
def tu_ajouter_retirer_vider():
    print("\n=== TU : ce qu'on met à la suite, on le retrouve ===")
    v = agent_nu(occupe=True)

    dire(v.file_ajouter("relis le module des quotas") is True,
         "une tâche mise à la suite est acceptée")
    dire(v.file_ajouter("   ") is False, "un texte vide n'entre pas dans la file")
    dire(v.file_ajouter("\n\t") is False, "ni un texte qui n'est que des blancs")
    dire(len(v._file) == 1, "et la file n'a donc qu'une seule chose dedans")

    dire(v.file_ajouter("  range les imports  ") is True, "le texte est épuré à l'entrée")
    dire(v._file[1]["texte"] == "range les imports",
         "les blancs du bord ne partiront pas avec le message")

    # Le plus important de cette section : la file est un ÉTAT. Sans ça, le téléphone qui
    # se verrouille pendant un tour de vingt minutes revient sur une page qui a tout oublié.
    pub = etats(v)
    dire(len(pub) == 2, f"chaque ajout RETENU est publié, et lui seul : les deux textes "
         f"vides n'ont rien publié ({len(pub)} publications pour 4 tentatives)")
    dire(pub[-1]["total"] == 2, "la publication porte le compte")
    dire([m["texte"] for m in pub[-1]["messages"]]
         == ["relis le module des quotas", "range les imports"],
         "et les messages dans l'ordre où ils partiront")

    parti = v.file_retirer(0)
    dire(parti and parti["texte"] == "relis le module des quotas",
         "on récupère un message pour le corriger")
    dire(len(v._file) == 1 and v._file[0]["texte"] == "range les imports",
         "et c'est bien celui-là qui est sorti, pas l'autre")
    dire(v.file_retirer(7) is None, "un rang qui n'existe pas ne fait rien tomber")
    dire(v.file_retirer(-1) is None, "un rang négatif non plus — pas d'indexation par la fin")

    v.file_ajouter("a")
    dire(v.file_quitter() == 2, "quitter la conversation dit combien de messages y restent")
    dire(v._file == [] and etats(v)[-1]["total"] == 0,
         "la file n'est plus à l'écran, et la page l'apprend")


def tu_plafond():
    print("\n=== TU : une file n'est pas un déversoir ===")
    v = agent_nu(occupe=True)
    for i in range(v.FILE_MAX):
        v.file_ajouter(f"tâche {i}")
    dire(len(v._file) == v.FILE_MAX, f"on en garde {v.FILE_MAX}")
    dire(v.file_ajouter("la onzième") is False,
         "au-delà, c'est refusé — et le refus se voit, la page rend le texte à la barre")
    dire(len(v._file) == v.FILE_MAX, "rien n'a été écrasé pour lui faire de la place")


def tu_images_comptees_pas_livrees():
    print("\n=== TU : les photos partent avec leur message, pas avec le suivant ===")
    v = agent_nu(occupe=True)
    v.file_ajouter("regarde ça", ["/tmp/a.png", "/tmp/b.png"])
    msg = etats(v)[-1]["messages"][0]
    dire(msg.get("images") == 2, "la page sait combien de photos accompagnent le message")
    dire("jointes" not in msg and "/tmp/a.png" not in json.dumps(msg),
         "mais pas les chemins : ils ne servent qu'à l'agent, et ils sont privés")
    dire(v._file[0]["jointes"] == ["/tmp/a.png", "/tmp/b.png"],
         "l'agent, lui, les garde — le composeur peut servir dix fois entre-temps")


def tu_blocage():
    print("\n=== TU : pourquoi la file ne part pas, en clair ===")
    v = agent_nu(occupe=True)
    dire(v._file_blocage() == "", "file vide : rien à dire")
    v.file_ajouter("passe en xhigh et reprends le bug")
    dire(v._file_blocage() == "",
         "un tour qui tourne n'est PAS un blocage : c'est ce que la file attend")

    v._attend_reponse = {"texte": "je remplace le fichier ?"}
    dire("attend ta réponse" in v._file_blocage(),
         "une question en plan, elle, retient la file — et le dit")
    v._attend_reponse = None

    ecrit = "Je remplace le fichier existant ou j'en crée un nouveau ?"
    dire("attend ta réponse" in v._file_blocage(ecrit),
         "y compris quand la question vient juste d'être écrite, avant que l'état soit posé")
    dire(v._file_blocage("c'est fait, les 1342 tests passent.") == "",
         "une réponse ordinaire ne retient rien")
    # 23 decembre 2026 : cette fin de reponse a retenu un lot valide depuis le tableau. La
    # conversation, au repos, a ete refermee dessus, et le lot n'est jamais parti.
    dire(v._file_blocage("C'est en place. Les 150 millisecondes sont mon choix : dis-moi si "
                         "c'est trop sévère ou trop souple, et je l'ajuste.") == "",
         "une retouche proposée non plus : la tâche suivante part sans attendre ma réponse")

    v.worker._mur_annonce = True
    dire("quota" in v._file_blocage(),
         "un mur de quota aussi : partir maintenant reprendrait un 429 dans la seconde")


# ======================================================================================
# TI — la file branchée au reste
# ======================================================================================
async def ti_depart():
    print("\n=== TI : le départ passe par le MÊME chemin qu'un message tapé ===")
    sess = SessionFactice()
    v = agent_nu(occupe=True, sess=sess)
    v.file_ajouter("refais la mise en page du bandeau", ["/tmp/capture.png"])

    dire(await v.file_partir() is False, "tant que le tour tourne, rien ne part")
    dire(sess.envoyes == [], "et la session n'a rien reçu")

    v.worker.occupe = False
    dire(await v.file_partir() is True, "le tour fini, le premier message part")
    dire(sess.envoyes == [("refais la mise en page du bandeau", "text")],
         "par generate_reply, comme s'il venait d'être tapé — donc avec les permissions, "
         "les ordres locaux, la ligne « toi », l'ajustement d'effort et le bilan parlé")
    dire(v._jointes == ["/tmp/capture.png"],
         "ses photos sont reposées juste avant : c'est _avec_jointes qui les consomme")
    dire(v._tape_en_attente is True, "le tour est marqué comme venant du clavier")
    dire(v._file == [], "et la file est vide")

    dire(await v.file_partir() is False, "une file vide ne déclenche rien")


async def ti_depart_bloque():
    print("\n=== TI : bloquée, elle reste pleine ET elle le dit ===")
    sess = SessionFactice()
    v = agent_nu(occupe=False, sess=sess)
    v.file_ajouter("lance la suite complète")
    v._attend_reponse = {"texte": "lequel des deux ?"}

    dire(await v.file_partir() is False, "une question en plan empêche le départ")
    dire(sess.envoyes == [],
         "et c'est tout l'objet : sinon ce message passerait pour la réponse à la question")
    dire(len(v._file) == 1, "le message est toujours là")
    dire("attend ta réponse" in (etats(v)[-1].get("blocage") or ""),
         "la raison est publiée — une file qui reste pleine sans un mot semble cassée")

    v._attend_reponse = None
    dire(await v.file_partir() is True, "la question répondue, elle repart")


async def ti_sans_session():
    print("\n=== TI : pas de session, rien n'est jeté ===")
    v = agent_nu(occupe=False, sess=None)
    v._session_directe = None
    v._activity = None
    v.file_ajouter("à faire quand même")
    dire(await v.file_partir() is False, "sans session, le départ échoue proprement")
    dire([m["texte"] for m in v._file] == ["à faire quand même"],
         "et le message revient EN TÊTE : un message perdu en silence est exactement ce "
         "que cette file devait empêcher")
    dire("session" in (etats(v)[-1].get("blocage") or ""), "la page l'apprend")


def ti_vidage_de_la_file_avant_le_bilan():
    print("\n=== TI : la file part à la fin du tour, AVANT que le bilan parle ===")
    source = (Path(__file__).parent / "agent.py").read_text(encoding="utf-8")
    debut = source.index("async def pomper_evenements")
    corps = source[debut:debut + 4000]
    i_file = corps.index("await self.file_partir(")
    i_lire = corps.index("await self._lire(")
    i_fond = corps.index("if self._en_attente_de_fond(")
    dire(i_file < i_lire,
         "sinon une réponse de deux minutes repousserait d'autant la tâche suivante, et on "
         "paierait l'attente deux fois")
    dire(i_file < i_fond,
         "et un bilan mis de côté parce qu'une tâche de fond tourne ne doit pas retenir la "
         "file non plus : la file ne dépend pas du bilan")
    dire(corps.index("self._file_publier()", i_lire) > i_lire,
         "republiée après le débrief, parce que c'est lui qui pose _attend_reponse : sans "
         "ça le bandeau n'aurait jamais sa vraie raison d'attendre")


def ti_file_est_un_etat():
    print("\n=== TI : la file survit à une page qui se recharge ===")
    from tableau import ETATS
    dire("file" in ETATS,
         "« file » est un ÉTAT, rejoué tel quel à la reconnexion — le téléphone se "
         "verrouille pendant les vingt minutes du tour")


async def ti_etat_json():
    print("\n=== TI : /etat.json dit ce qui attend ===")
    import aiohttp
    from tableau import Tableau

    t = Tableau(port=7899, ouvrir=False)
    t.on_commande = lambda nom, donnees: asyncio.sleep(0)
    url = await t.demarrer()
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(url + "/etat.json") as r:
                d = json.loads(await r.text())
            dire(d["file"] == {"n": 0, "texte": "", "textes": [], "pleine": False,
                               "durable": True, "blocage": ""},
                 "rien en attente, et le champ existe quand même : un champ absent est un "
                 "champ que quelqu'un d'autre reconstruit mal")

            t.publier("file", total=2, blocage="",
                      messages=[{"texte": "reprends le bug du micro", "quand": time.time(),
                                 "images": 0},
                                {"texte": "puis range les imports", "quand": time.time(),
                                 "images": 1}])
            async with s.get(url + "/etat.json") as r:
                d = json.loads(await r.text())
            dire(d["file"]["n"] == 2, "deux messages attendent")
            dire(d["file"]["texte"] == "reprends le bug du micro",
                 "et c'est le PROCHAIN qui est nommé, pas le dernier arrivé")
            dire(d["file"]["blocage"] == "", "rien ne la retient")
            dire(d["reprise"] == {"active": True, "ici": True, "generale": True}
                 and d["attente"]["manquee"] is False,
                 "sans rien de publié, la reprise automatique est permise")
            t.publier("reprise_choix", active=False, ici=False, generale=True)
            t.publier("attente_quota", actif=True, quand=1.0, texte="", seule=False,
                      manquee=True)
            async with s.get(url + "/etat.json") as r:
                d = json.loads(await r.text())
            dire(d["reprise"] == {"active": False, "ici": False, "generale": True}
                 and d["attente"]["manquee"] is True,
                 "coupée ici, le tableau de bord le lit : il ne relancera pas à ma place")
            t.publier("attente_quota", actif=False, quand=0.0, texte="", seule=False,
                      manquee=False)
            dire(d["file"]["textes"] == ["reprends le bug du micro", "puis range les imports"],
                 "et chacun est nommé, dans l'ordre : le tableau y retrouve le lot qu'il a "
                 "mis à la suite, même derrière un message dicté avant lui")
            dire(d["file"]["pleine"] is False, "il reste de la place")

            # La vraie file, remplie jusqu'au bout par le vrai agent, publiée dans le vrai
            # tableau : c'est le contrat, pas une copie du dictionnaire.
            v = agent_nu(occupe=True)
            v._tableau = t
            v._voir = lambda genre, **champs: t.publier(genre, **champs)
            for i in range(v.FILE_MAX):
                v.file_ajouter(f"[Lot 20261223-{i} — une tâche] " + "x" * 200)
            async with s.get(url + "/etat.json") as r:
                d = json.loads(await r.text())
            dire(d["file"]["durable"] is True,
                 "écrite sur le disque, elle le dit : c'est ce que lit la mise à jour pour "
                 "passer devant la file au lieu de l'attendre")
            v._file_sid = None
            v.worker.session_id = None
            v._file_publier()
            async with s.get(url + "/etat.json") as r:
                dire(json.loads(await r.text())["file"]["durable"] is False,
                     "et une file sans session, donc nulle part sur le disque, dit le "
                     "contraire : la fermer la perdrait")
            dire(d["file"]["pleine"] is True and len(d["file"]["textes"]) == v.FILE_MAX,
                 "pleine, elle le dit : un lot lancé du tableau serait sinon rendu à la "
                 "barre d'une page que personne ne regarde")
            dire(d["file"]["textes"][3].startswith("[Lot 20261223-3 ")
                 and all(len(x) <= 80 for x in d["file"]["textes"]),
                 "le début suffit à reconnaître un lot, et la réponse ne grossit pas de dix "
                 "messages entiers relus toutes les deux secondes")

            t.publier("file", total=1, blocage="Claude attend ta réponse — la file part après",
                      messages=[{"texte": "x", "quand": time.time(), "images": 0}])
            async with s.get(url + "/etat.json") as r:
                d = json.loads(await r.text())
            dire("attend ta réponse" in d["file"]["blocage"],
                 "une file retenue se lit de l'extérieur : sans ça, une conversation qui "
                 "tient trois tâches en attente ressemble à une conversation oisive, et un "
                 "superviseur qui ferme les sessions inactives emporterait le travail")
    finally:
        await t.arreter()


# ======================================================================================
# TF — le parcours tel qu'on le vit
# ======================================================================================
async def tf_parcours():
    print("\n=== TF : « je mets la suite en attente, elle part seule, le contexte est propre » ===")
    sess = SessionFactice()
    v = agent_nu(occupe=True, sess=sess)

    # 1. Un tour travaille. Je tape ma tâche suivante et j'appuie sur « à la suite ».
    dire(v.file_ajouter("maintenant passe au panneau des quotas") is True,
         "pendant que ça travaille, je peux poser la tâche suivante")
    dire(sess.envoyes == [],
         "elle ne touche PAS le tour en cours — c'est tout ce qu'on demandait")

    # 2. Le tour finit. Rien d'autre ne se passe : pas de clic, pas de rappel.
    v.worker.occupe = False
    await v.file_partir("voilà, le bandeau est en place.")
    dire(sess.envoyes == [("maintenant passe au panneau des quotas", "text")],
         "le tour fini, elle part toute seule")
    dire(v._file == [], "et il ne reste rien à faire partir")

    # 3. Le bilan précédent reste écoutable : on ne l'a pas sacrifié à la vitesse.
    dire([g for g, _ in v.vus].count("ordre") == 1,
         "le départ est annoncé dans le flux, pour qu'on sache d'où vient ce nouveau tour")

    # 4. Deux tâches à la suite partent l'une APRÈS l'autre, jamais ensemble.
    v2 = agent_nu(occupe=True)
    v2.file_ajouter("première")
    v2.file_ajouter("seconde")
    v2.worker.occupe = False
    await v2.file_partir()
    dire(len(v2._session_directe.envoyes) == 1 and len(v2._file) == 1,
         "une seule part : la seconde attend la fin de la première, sinon on recollerait "
         "les deux dans un tour — le défaut qu'on corrige")
    await v2.file_partir()
    dire([t for t, _ in v2._session_directe.envoyes] == ["première", "seconde"],
         "et elles partent dans l'ordre où on les a posées")


async def tf_changer_de_conversation():
    print("\n=== TF : changer de conversation n'emmène pas la file avec soi ===")
    source = (Path(__file__).parent / "agent.py").read_text(encoding="utf-8")
    for quoi, bascule in (("nouvelle_conversation", "worker.nouvelle_conversation()"),
                          ("reprendre", "worker.changer_conversation(sid)")):
        i = source.index(f'nom == "{quoi}"')
        corps = source[i:i + 3500]
        dire(0 < corps.find("file_quitter()") < corps.index(bascule),
             f"« {quoi} » range la file AVANT de basculer : après, la session a déjà changé "
             "de nom et la file s'écrirait chez la voisine")
        dire("agent.file_reprendre(quittee)" in corps,
             "et si la bascule échoue, la file est toujours là")

    v = agent_nu(occupe=True, sid="conv-a")
    v.file_ajouter("pour la conversation A")
    v.file_quitter()
    v.worker.session_id = None
    v.file_reprendre("conv-b")
    v.file_rattacher("conv-b")
    v.worker.occupe = False
    dire(await v.file_partir() is False and v._session_directe.envoyes == [],
         "dans la conversation B, le message de A ne part pas")
    v.file_quitter()
    v.worker.session_id = "conv-b"
    dire(v.file_reprendre("conv-a") == 1, "de retour dans A, il est là")
    await v.file_partir()
    dire(v._session_directe.envoyes == [("pour la conversation A", "text")],
         "et c'est là qu'il part")


# ======================================================================================
# La file sur le disque, et la mise à jour
# ======================================================================================
def tu_disque():
    print("\n=== TU : ce qui est à la suite est à l'abri, à chaque instant ===")
    import journal
    v = agent_nu(occupe=True, sid="disque")
    v.file_ajouter("première", ["/tmp/a.png"])
    v.file_ajouter("seconde")
    d = sur_le_disque("disque")
    dire([m["texte"] for m in d["messages"]] == ["première", "seconde"]
         and d["messages"][0]["jointes"] == ["/tmp/a.png"],
         "chaque ajout est écrit, photos comprises")
    v.file_retirer(0)
    dire([m["texte"] for m in sur_le_disque("disque")["messages"]] == ["seconde"],
         "un message repris pour être corrigé ne reviendra pas tout seul")
    v.file_retirer(0)
    dire(sur_le_disque("disque") is None, "une file vide ne laisse rien derrière elle")

    for mauvais in (None, "", "../../etc/passwd", "a/b", "x" * 200):
        dire(journal.garder_file(mauvais, {"messages": []}) is False
             and journal.file_gardee(mauvais) is None,
             f"{str(mauvais)[:20]!r} n'est pas une session : rien n'est écrit ni lu")
    (Path(BAC.name) / "casse.json").write_text("{à moitié", encoding="utf-8")
    dire(agent_nu(sid="casse").file_reprendre("casse") == 0,
         "un fichier abîmé n'empêche pas la conversation de s'ouvrir")

    ancien, journal.ATTENTE = journal.ATTENTE, Path("/proc/interdit")
    try:
        v = agent_nu(occupe=True, sid="plein")
        dire(v.file_ajouter("quand même") is True and etats(v)[-1]["durable"] is False,
             "disque refusé : le message est gardé en mémoire, et la file avoue qu'elle ne "
             "survivrait pas à une fermeture")
    finally:
        journal.ATTENTE = ancien


def tu_session_inconnue():
    print("\n=== TU : mis à la suite avant que la session ait un nom ===")
    v = agent_nu(occupe=True, sid=None)
    v.file_ajouter("trop tôt")
    dire(etats(v)[-1]["durable"] is False, "sans session, la file dit qu'elle n'est pas à l'abri")
    v.file_rattacher("nee")
    dire(etats(v)[-1]["durable"] is True
         and sur_le_disque("nee")["messages"][0]["texte"] == "trop tôt",
         "la session nommée, elle l'est aussitôt")
    v.file_rattacher("autre")
    dire(sur_le_disque("nee") is None and sur_le_disque("autre") is not None,
         "la reprise n'a pas pris : la file suit la conversation qui la remplace")
    source = (Path(__file__).parent / "worker.py").read_text(encoding="utf-8")
    i = source.index("self.session_id = sid\n")
    dire("self.a_la_session(sid)" in source[i:i + 500],
         "et c'est le worker qui prévient, au premier message de Claude")


async def ti_en_route():
    print("\n=== TI : sorti de la file, pas encore reçu par Claude ===")
    v = agent_nu(sid="route")
    v.file_ajouter("change d'effort puis travaille")
    await v.file_partir()
    dire(v._file == [] and sur_le_disque("route")["en_route"]["texte"]
         == "change d'effort puis travaille",
         "ajuster l'effort prend des secondes : fermée là, la conversation le retrouverait")
    neuf = agent_nu(sid=None)
    dire(neuf.file_reprendre("route") == 1, "un agent neuf le reprend")
    v._file_arrivee()
    dire(sur_le_disque("route") is None, "reçu, il n'est plus gardé : il ne partira pas deux fois")
    source = (Path(__file__).parent / "agent.py").read_text(encoding="utf-8")
    dire("await self.worker.envoyer(envoi)\n        self._file_arrivee()" in source,
         "et c'est l'envoi à Claude qui le solde")


async def ti_session_qui_refuse():
    print("\n=== TI : la session refuse le message ===")

    class Fermee:
        def generate_reply(self, **_):
            raise RuntimeError("AgentSession isn't running")

    v = agent_nu(sess=Fermee(), sid="refus")
    v.file_ajouter("à garder")
    dire(await v.file_partir() is False and [m["texte"] for m in v._file] == ["à garder"],
         "il revient dans la file au lieu de disparaître dans une exception")
    dire(sur_le_disque("refus")["messages"][0]["texte"] == "à garder", "sur le disque aussi")


async def ti_question_gardee():
    print("\n=== TI : rouvrir ne fait pas passer la file pour une réponse ===")
    v = agent_nu(sid="question")
    v._attend_reponse = "je remplace le fichier ?"
    v.file_ajouter("autre chose")
    v._file_publier()
    neuf = agent_nu(sid=None)
    neuf.file_reprendre("question")
    dire(await neuf.file_partir() is False and neuf._session_directe.envoyes == [],
         "la question posée avant la fermeture retient toujours la file")
    neuf._attend_reponse = None
    neuf._attente = {"id": "q", "texte": "lequel ?"}
    dire(await neuf.file_partir() is False, "une question retrouvée en rouvrant aussi")
    neuf._attente = None
    dire(await neuf.file_partir() is True, "répondue, la file repart")


async def ti_longue_fermeture():
    print("\n=== TI : rouvrir deux jours plus tard ne lance rien tout seul ===")
    v = agent_nu(occupe=True, sid="vieux")
    v.file_ajouter("oubliée depuis dimanche")
    vieillir("vieux", 48)
    neuf = agent_nu(sid=None)
    neuf.file_reprendre("vieux")
    dire(await neuf.file_partir() is False and "envoyer" in etats(neuf)[-1]["blocage"],
         "elle se voit, elle ne part pas, et elle dit comment la faire partir")
    neuf.file_ajouter("celle d'aujourd'hui")
    await neuf.file_partir()
    dire([t for t, _ in neuf._session_directe.envoyes] == ["celle d'aujourd'hui"],
         "elle ne bloque pas ce qu'on ajoute ensuite")
    neuf._file_arrivee()
    encore = agent_nu(sid=None)
    encore.file_reprendre("vieux")
    dire(encore._file[0]["retenu"] is True, "rouverte aussitôt, elle reste retenue")
    dire(await encore.file_envoyer(0) is True
         and encore._session_directe.envoyes == [("oubliée depuis dimanche", "text")],
         "« envoyer » la fait partir")
    dire(await encore.file_envoyer(5) is False, "un rang qui n'existe pas ne fait rien tomber")


async def ti_maj_devant_la_file():
    print("\n=== TI : la mise à jour passe devant la file, et ne la bloque jamais pour de bon ===")
    v = agent_nu(occupe=True, sid="maj")
    v.MAJ_CADENCE_S, v.MAJ_PATIENCE_S = 0.01, 0.05
    v.file_ajouter("après la mise à jour")
    v.maj_demander()
    dire(etats(v, "maj")[-1]["voulue"] is True
         and "fin de ce tour" in etats(v)[-1]["blocage"],
         "pendant le tour, la page dit que c'est pris en compte et ce qui va se passer")
    await asyncio.sleep(0.12)
    dire(v._maj_voulue is True, "un long tour ne la fait pas renoncer")
    v.worker.occupe = False
    dire(await v.file_partir() is False and "mise à jour en cours" in etats(v)[-1]["blocage"],
         "le tour fini, la file attend l'agent neuf au lieu de rouvrir un tour")
    await asyncio.sleep(0.2)
    dire(v._maj_voulue is False and v._session_directe.envoyes
         == [("après la mise à jour", "text")],
         "personne n'est venu fermer : la file repart, elle n'attend pas pour toujours")
    dire(etats(v, "erreur") and etats(v, "maj")[-1]["voulue"] is False
         and "pas eu lieu" in etats(v, "maj")[-1]["echec"],
         "et la page dit que la mise à jour n'a pas eu lieu")
    dire(v.lanceur == [("--annuler",)],
         "le script est arrêté d'abord : elle n'arrivera pas plus tard, par surprise")

    class Tableau:
        etat = {"fond": json.dumps({"taches": [{"id": "t", "quoi": "la suite de tests"}]})}

    v = agent_nu(sid="maj-fond")
    v.tableau = Tableau()
    v.file_ajouter("pendant le fond")
    v._maj_voulue = True
    dire(await v.file_partir() is True,
         "un travail de fond retient la mise à jour, pas la file : elle continue sans elle")


async def ti_maj_dit_ce_qui_la_retient():
    # 28 décembre 2026 : « semble ne pas marcher, zéro info pour voir l'avancement ». Une tâche
    # de fond la retenait, et la page n'affichait que « en cours… ».
    print("\n=== TI : la mise à jour dit ce qui la retient, et s'annule ===")

    class Tableau:
        etat = {}

    v = agent_nu(occupe=True, sid="maj-dit")
    v.MAJ_CADENCE_S, v.tableau = 0.01, Tableau()
    v.maj_demander()
    dit = etats(v, "maj")[-1]
    dire(dit["attend"] == "tour" and abs(dit["depuis"] - time.time()) < 5,
         "elle attend la fin du tour, et depuis quand")
    await asyncio.sleep(0.08)
    dire(len(etats(v, "maj")) == 1, "tant que rien ne change, elle ne se répète pas")
    v.worker.occupe = False
    Tableau.etat = {"fond": json.dumps({"taches": [
        {"id": "t", "nom": "Bash", "cible": "la suite de tests"}]})}
    await asyncio.sleep(0.05)
    dit = etats(v, "maj")[-1]
    dire(dit["attend"] == "fond" and dit["quoi"] == "la suite de tests",
         "puis elle nomme le travail de fond qui la retient")
    Tableau.etat = {}
    await asyncio.sleep(0.05)
    dire(etats(v, "maj")[-1]["attend"] == "", "puis plus rien ne la retient")
    v.worker.en_pause = True
    await asyncio.sleep(0.05)
    dire(etats(v, "maj")[-1]["attend"] == "quota", "un quota plein se dit aussi")
    v.worker.en_pause = False

    v.lanceur_rend = (1, "trop tard : la conversation est déjà en train de se rouvrir")
    await v.maj_annuler()
    dire(v._maj_voulue is True and "trop tard" in etats(v, "ordre")[-1]["texte"],
         "la fermeture commencée, « annuler » dit que c'est trop tard au lieu de mentir")
    v.lanceur_rend = (0, "")
    v.worker.occupe = True
    v.file_ajouter("la suite")
    v.worker.occupe = False
    await v.maj_annuler()
    dire(etats(v, "maj")[-1]["voulue"] is False and etats(v, "maj")[-1]["echec"] == "",
         "annulée, elle ne passe pas pour une panne")
    dire(v._session_directe.envoyes == [("la suite", "text")],
         "et ce qui attendait derrière elle repart tout de suite")


async def tf_mettre_a_jour_pendant_un_tour():
    # 23 décembre 2026, conversation piano : une consigne à la suite d'un lot en cours,
    # « mettre à jour » à 18:09:27, l'agent tué à 18:09:30 et revenu à 18:09:43 sans elle.
    print("\n=== TF : à la suite, « mettre à jour », je pars, je reviens ===")
    avant = agent_nu(occupe=True, sid="piano")
    avant.file_ajouter("remplace le titre de la section", ["/tmp/capture.png"])
    avant.maj_demander()
    avant.worker.occupe = False
    await avant.file_partir("Le lot est fini.")
    dire(avant._session_directe.envoyes == [], "le tour fini, la conversation peut se fermer")
    avant._maj_veilleur.cancel()
    del avant                                  # l'agent est tué, sa mémoire avec

    apres = agent_nu(sid=None)
    dire(apres.file_reprendre("piano") == 1, "je reviens : ma consigne est là")
    dire(etats(apres)[-1]["messages"][0]["texte"] == "remplace le titre de la section",
         "et elle est à l'écran")
    await apres.file_relancer(0)
    dire(apres._session_directe.envoyes == [("remplace le titre de la section", "text")]
         and apres._jointes == ["/tmp/capture.png"],
         "elle part toute seule sur le code neuf, avec sa photo")
    apres._file_arrivee()
    dire(agent_nu(sid=None).file_reprendre("piano") == 0, "et une seule fois")

    source = (Path(__file__).parent / "agent.py").read_text(encoding="utf-8")
    dire(source.index("agent.file_reprendre(reprise_initiale)")
         < source.index("asyncio.create_task(agent.file_relancer())"),
         "au démarrage, la file est relue puis relancée")


# ======================================================================================
# Ce que je vois dans le fil quand mon message part tout seul
# ======================================================================================
# 23 décembre 2026 : « j'ai une réponse que je peux écouter, et ensuite directement le truc
# repart — je n'ai même pas la partie moi, avec le message envoyé. »
def agent_qui_parle(sid="fil"):
    """Un agent dont la session rend la parole au vrai `llm_node`, comme LiveKit le fait."""
    v = agent_nu(sid=sid)
    v.conv = v.quota = None
    recus = []

    async def envoyer(texte):
        recus.append(texte)

    async def effort(_):
        pass

    v.worker.envoyer = envoyer
    v._ajuster_effort = effort
    v._solder_propositions = lambda _t: None
    v._garder_question = lambda *_a: None
    return v, recus


async def dire_a(v, texte):
    class Message:
        role = "user"
        text_content = texte

    class Contexte:
        items = [Message()]

    return [p async for p in v.llm_node(Contexte(), None, None)]


async def ti_ma_ligne_dans_le_fil():
    print("\n=== TI : le message qui part de la file a SA ligne, et elle dit d'où il vient ===")
    v, recus = agent_qui_parle()
    v.file_ajouter("  passe au panneau des quotas ")
    await v.file_partir("voilà, le bandeau est en place.")
    await dire_a(v, v._session_directe.envoyes[0][0].strip())
    toi = etats(v, "toi")
    dire(len(toi) == 1 and toi[0]["texte"] == "passe au panneau des quotas",
         f"mon message est dans le fil, une fois, en entier : {toi}")
    dire(bool(toi) and toi[0].get("a_la_suite") is True, "avec la marque « à la suite »")
    dire(recus == ["passe au panneau des quotas"], "et Claude l'a reçu")

    await dire_a(v, "et maintenant autre chose")
    dire("a_la_suite" not in etats(v, "toi")[-1],
         "le message suivant, tapé normalement, ne porte pas la mention")

    v, _ = agent_qui_parle(sid="croise")
    v.file_ajouter("range les imports")
    await v.file_partir()
    await dire_a(v, "attends, une seconde")
    dire("a_la_suite" not in etats(v, "toi")[-1],
         "une phrase dictée pile au moment du départ ne prend pas la mention d'un autre")

    v, recus = agent_qui_parle(sid="ordre")
    v._executer = lambda *_a: asyncio.sleep(0, "d'accord")
    v.file_ajouter("coupe le micro")
    await v.file_partir()
    await dire_a(v, "coupe le micro")
    dire(recus == [] and etats(v, "toi")[-1].get("a_la_suite") is True,
         "un ordre local mis à la suite a sa ligne marquée, lui aussi")


async def ti_relu_au_retour():
    print("\n=== TI : téléphone verrouillé au moment du départ ===")
    from tableau import Tableau
    t = Tableau(port=7899, ouvrir=False)
    t.publier("toi", texte="la suite, partie sans moi", a_la_suite=True)
    t.publier("texte", texte="voilà.", rid="msg_1")
    rappel = [e for e in t._rappels([]) if e["genre"] == "toi"]
    dire(bool(rappel) and rappel[0].get("a_la_suite") is True,
         "le rappel du dernier échange garde la mention quand le flux a été tronqué")
    t.publier("toi", texte="tapé à la main")
    dire(not [e for e in t._rappels([]) if e.get("a_la_suite")],
         "et ne la colle pas au message d'après")


async def principal():
    tu_ajouter_retirer_vider()
    tu_plafond()
    tu_images_comptees_pas_livrees()
    tu_blocage()
    await ti_depart()
    await ti_depart_bloque()
    await ti_sans_session()
    ti_vidage_de_la_file_avant_le_bilan()
    ti_file_est_un_etat()
    await ti_etat_json()
    await tf_parcours()
    await tf_changer_de_conversation()
    tu_disque()
    tu_session_inconnue()
    await ti_en_route()
    await ti_session_qui_refuse()
    await ti_question_gardee()
    await ti_longue_fermeture()
    await ti_maj_devant_la_file()
    await ti_maj_dit_ce_qui_la_retient()
    await tf_mettre_a_jour_pendant_un_tour()
    await ti_ma_ligne_dans_le_fil()
    await ti_relu_au_retour()
    print(f"\n{'TOUT VERT' if ok else 'DES ECHECS'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(principal()))
