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
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

ok = True


def dire(bon, texte):
    global ok
    ok = ok and bon
    print(f"  {'OK  ' if bon else 'ECHEC'} {texte}")


class WorkerFactice:
    def __init__(self, occupe=False, mur=False):
        self.occupe = occupe
        self._mur_annonce = mur
        self.session_id = "sess-file"


class SessionFactice:
    def __init__(self):
        self.envoyes = []

    def generate_reply(self, user_input="", input_modality="text"):
        self.envoyes.append((user_input, input_modality))


def agent_nu(occupe=False, mur=False, sess=None):
    """Un Voix sans son __init__ (qui exige une vraie session LiveKit).

    Les vraies méthodes sont exercées, pas une imitation : c'est le comportement de
    l'application qu'on teste.
    """
    from agent import Voix

    v = Voix.__new__(Voix)
    v._amorcer_etat()
    v.worker = WorkerFactice(occupe=occupe, mur=mur)
    v._session_directe = sess if sess is not None else SessionFactice()
    v._activity = None
    v._tape_en_attente = False
    v._attend_reponse = None
    v.vus = []
    v._voir = lambda genre, **d: v.vus.append((genre, d))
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
    dire(v.file_vider() == 2, "vider dit combien de messages on vient d'oublier")
    dire(v._file == [] and etats(v)[-1]["total"] == 0,
         "la file est vide, et la page l'apprend")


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
                               "blocage": ""},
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
    for quoi in ("nouvelle_conversation", "reprendre"):
        i = source.index(f'nom == "{quoi}"')
        corps = source[i:i + 3000]
        dire("file_vider()" in corps,
             f"« {quoi} » oublie ce qui attendait : un message mis à la suite l'a été POUR "
             "une conversation, le poser dans celle d'à côté serait le même dégât par "
             "l'autre porte")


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
    print(f"\n{'TOUT VERT' if ok else 'DES ECHECS'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(principal()))
