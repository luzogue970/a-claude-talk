#!/usr/bin/env python3
"""Le travail qui continue APRÈS la réponse, et qu'on doit voir.

Le symptôme : Claude dit « je lance ça, je te dis quand c'est bon », le tour se termine, et
plus rien à l'écran ne distingue cette fin-là d'une vraie. On répond alors à une conversation
qui n'a pas fini de travailler, et le message part au milieu d'autre chose.

Ce que ces tests tiennent — et c'est subtil, parce que **deux identifiants différents**
interviennent :

- l'outil a le sien (`toolu_…`), connu dès l'appel ;
- la tâche de fond en reçoit un autre à son démarrage — « (ID: bdjie0kr9) » pour une
  commande, « agentId: … » pour un sous-agent — et c'est **celui-là** que portera la
  notification de fin.

Sans ce rattachement, la pastille ne s'éteindrait jamais. Avec un mauvais rattachement, elle
s'éteindrait trop tôt, ce qui est pire : on croit le travail fini.

Le dernier bloc est un test fonctionnel : de vrais messages du SDK traversent la vraie boucle
de drainage, du lancement jusqu'à la notification qui arrive un tour plus tard.
"""
import json
import asyncio
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
os.environ.setdefault("VOIX_WORKDIR", str(Path(__file__).resolve().parent.parent))

from claude_agent_sdk import (AssistantMessage, ResultMessage, TextBlock, ToolResultBlock,
                              ToolUseBlock, UserMessage)

from worker import FOND_AGE_MAX as W_FOND_AGE_MAX
from worker import FOND_AGENT_MUET as W_FOND_AGENT_MUET
from worker import RELANCE_DE_FOND, Worker

ok = True


def dire(bon: bool, texte: str):
    global ok
    ok = ok and bon
    print(f"  {'OK  ' if bon else 'ECHEC'} {texte}")


class FauxTableau:
    def __init__(self):
        self.publies = []

    def publier(self, genre, **d):
        self.publies.append((genre, d))

    def dernier(self, genre):
        for g, d in reversed(self.publies):
            if g == genre:
                return d
        return None

    def tous(self, genre):
        return [d for g, d in self.publies if g == genre]


def neuf():
    w = Worker(tableau=FauxTableau())
    return w


def taches(w):
    """Ce que la page affiche en ce moment."""
    d = w._tableau.dernier("fond")
    return [t["id"] for t in d["taches"]] if d else []


# --- 1. le rattachement des deux identifiants ---------------------------------------------

def la_tache_s_ouvre_sur_son_PROPRE_identifiant():
    print("\n=== l'identifiant de la tâche n'est pas celui de l'outil ===")
    w = neuf()
    w._attente_fond["toolu_abc"] = ("Bash", "npm test")
    w._fond_resultat("toolu_abc", "Command running in background (ID: bdjie0kr9)")
    dire(taches(w) == ["bdjie0kr9"],
         f"c'est l'ID de la TACHE qui est retenu, pas celui de l'outil : {taches(w)}")
    dire(w._fond["bdjie0kr9"]["cible"] == "npm test",
         "et la pastille sait quoi dire : « npm test », pas « Bash »")
    dire(w._attente_fond == {},
         "l'attente est consommee : un outil ne s'ouvre pas deux fois")

    w = neuf()
    w._attente_fond["toolu_x"] = ("Agent", "cherche les usages")
    w._fond_resultat("toolu_x", "Launched agent (agentId: ag_42)")
    dire(taches(w) == ["ag_42"], "un sous-agent annonce son id autrement, et ça marche aussi")

    # Relevé le 9 décembre 2026 sur tous les transcripts de la machine : « background with
    # ID: » 760 fois, la forme parenthésée 54. C'est la forme COURANTE du CLI, et elle
    # n'était pas lue — donc toute commande de fond s'ouvrait sous l'identifiant de l'outil
    # pendant que la notification de fin portait celui de la tâche. La pastille ne pouvait
    # pas s'éteindre.
    w = neuf()
    w._attente_fond["toolu_y"] = ("Bash", "./tests.py")
    w._fond_resultat("toolu_y", "Command running in background with ID: ba931657q. Output "
                                "is being written to: /tmp/x/tasks/ba931657q.output.")
    dire(taches(w) == ["ba931657q"],
         f"la forme courante du CLI est lue elle aussi : {taches(w)}")

    w = neuf()
    w._attente_fond["toolu_z"] = ("Bash", "systemd-run …")
    w._fond_resultat("toolu_z", "Running as unit: maj.service; invocation ID: 7f3c9a2b")
    dire(taches(w) == ["toolu_z"],
         f"mais un « ID: » qui traîne dans la SORTIE d'une commande n'est pas "
         f"l'identifiant d'une tâche : on ne l'adopte pas, sinon la fiche s'ouvre sous "
         f"une clé que personne n'éteindra : {taches(w)}")


def sans_identifiant_lisible_on_retombe_sur_celui_de_l_outil():
    print("\n=== quand le retour ne contient aucun identifiant ===")
    w = neuf()
    w._attente_fond["toolu_abc"] = ("Bash", "npm test")
    w._fond_resultat("toolu_abc", "ok")
    # Mieux vaut une ligne qui ne s'eteindra peut-etre jamais qu'une tache invisible : la
    # premiere se voit et s'explique, la seconde fait repondre au milieu d'un travail.
    dire(taches(w) == ["toolu_abc"],
         "on retombe sur l'id de l'outil plutot que de perdre la tache")


def un_outil_ordinaire_n_ouvre_rien():
    print("\n=== un outil qui n'est PAS en arrière-plan ===")
    w = neuf()
    w._fond_resultat("toolu_jamais_vu", "Command running in background (ID: zz)")
    dire(w._fond == {} and w._tableau.tous("fond") == [],
         "aucune tache ouverte : seul `run_in_background` compte, pas le texte du retour")


# --- 2. la fermeture ----------------------------------------------------------------------

def la_notification_de_fin_eteint_la_bonne_ligne():
    print("\n=== la notification de fin, qui arrive un tour plus tard ===")
    w = neuf()
    w._fond_ouvrir("a1", "Bash", "npm test")
    w._fond_ouvrir("a2", "Agent", "cherche les usages")
    dire(taches(w) == ["a1", "a2"], "deux travaux en cours")

    w._fond_notifie("<task-notification><task-id>a1</task-id>fini</task-notification>")
    dire(taches(w) == ["a2"], "la notification eteint CELLE-LA, et laisse l'autre allumee")

    w._fond_notifie("<task-id>a1</task-id>")
    dire(taches(w) == ["a2"], "une notification en double ne rallume ni ne casse rien")

    w._fond_notifie("<task-id>a2</task-id><task-id>inconnue</task-id>")
    dire(taches(w) == [], "plusieurs identifiants dans un seul texte sont tous traites")
    dire(len(w._tableau.tous("fond")) == 4,
         "et la page est republiee a chaque VRAI changement, pas a chaque texte lu")


def un_texte_sans_notification_ne_ferme_rien():
    print("\n=== ce qui ressemble à une notification sans en être une ===")
    w = neuf()
    w._fond_ouvrir("a1", "Bash", "npm test")
    for bruit in ("la tache a1 est finie", "<task-id>", "task-id: a1", ""):
        w._fond_notifie(bruit)
    dire(taches(w) == ["a1"],
         "aucun de ces textes n'eteint la pastille : seule la balise fermee compte")
    dire(w._fond_fermer("") is False and w._fond_fermer("jamais vue") is False,
         "et fermer ce qui n'existe pas rend False plutot que de republier dans le vide")


def rouvrir_une_tache_deja_ouverte_ne_la_redemarre_pas():
    print("\n=== la même tâche annoncée deux fois ===")
    w = neuf()
    w._fond_ouvrir("a1", "Bash", "npm test")
    depuis = w._fond["a1"]["depuis"]
    w._fond_ouvrir("a1", "Bash", "autre chose")
    dire(w._fond["a1"]["depuis"] == depuis and w._fond["a1"]["cible"] == "npm test",
         "la premiere ouverture fait foi : son horodatage est ce qui dit « depuis quand »")
    dire(len(w._tableau.tous("fond")) == 1, "et la page n'est pas republiee pour rien")


# --- 3. fonctionnel : le parcours entier, par la vraie boucle -----------------------------

class FauxClient:
    """Rend les messages qu'on lui donne, comme le ferait le SDK."""

    def __init__(self, messages):
        self.messages = list(messages)

    async def receive_messages(self):
        for m in self.messages:
            yield m


def fin(n=1):
    return ResultMessage(subtype="success", duration_ms=1200, duration_api_ms=1000,
                         is_error=False, num_turns=n, session_id="s1",
                         total_cost_usd=0.01, result="")


def drainer(w, messages):
    w.client = FauxClient(messages)
    asyncio.run(w._drainer_boucle())


def le_parcours_entier_d_un_travail_en_fond():
    print("\n=== fonctionnel : « je lance ça, je te dis quand c'est bon » ===")
    w = neuf()

    # Tour 1 : Claude lance une commande en arriere-plan, puis termine son tour.
    drainer(w, [
        AssistantMessage(content=[ToolUseBlock(
            id="toolu_1", name="Bash",
            input={"command": "npm test", "run_in_background": True,
                   "description": "Lance la suite de tests"})], model="opus"),
        UserMessage(content=[ToolResultBlock(
            tool_use_id="toolu_1",
            content="Command running in background (ID: bdjie0kr9)")]),
        AssistantMessage(content=[TextBlock(text="Je lance les tests, je te dis quand c'est bon.")],
                         model="opus"),
        fin(),
    ])

    dire(w.occupe is False, "le tour est bien termine")
    dire(taches(w) == ["bdjie0kr9"],
         "MAIS la tache reste allumee : c'est tout l'interet, elle survit a la fin du tour")
    ligne = w._tableau.dernier("outil")
    dire(ligne["fond"] is True,
         "et la ligne de l'outil porte sa marque, pour qu'on la reconnaisse dans le flux")

    # Tour 2 : la notification de fin arrive, sur le tour utilisateur, sans aucun outil.
    drainer(w, [
        UserMessage(content=[TextBlock(
            text="<task-notification><task-id>bdjie0kr9</task-id>"
                 "<status>completed</status></task-notification>")]),
        AssistantMessage(content=[TextBlock(text="Les tests passent.")], model="opus"),
        fin(2),
    ])
    dire(taches(w) == [], "au tour suivant, la notification eteint la pastille")


def une_notification_en_simple_chaine_est_vue_aussi():
    print("\n=== fonctionnel : la notification arrivée sans blocs ===")
    # Mesure : quand le contenu du tour utilisateur est une simple chaine, la boucle qui
    # parcourt les blocs ne la voyait pas passer, et la ligne restait allumee pour toujours.
    w = neuf()
    w._fond_ouvrir("bdjie0kr9", "Bash", "npm test")
    drainer(w, [
        UserMessage(content="<task-notification><task-id>bdjie0kr9</task-id></task-notification>"),
        fin(),
    ])
    dire(taches(w) == [],
         "une notification en texte brut eteint la pastille comme une autre")


def un_outil_ordinaire_traverse_sans_rien_allumer():
    print("\n=== fonctionnel : un tour normal ne laisse rien derrière lui ===")
    w = neuf()
    drainer(w, [
        AssistantMessage(content=[ToolUseBlock(
            id="toolu_9", name="Bash", input={"command": "ls", "description": "Liste"})],
            model="opus"),
        UserMessage(content=[ToolResultBlock(tool_use_id="toolu_9", content="a\nb")]),
        fin(),
    ])
    dire(w._fond == {}, "rien n'est allume")
    dire(w._tableau.tous("fond") == [],
         "et la page ne reçoit meme pas d'evenement : pas de pastille vide a afficher")
    dire(w._tableau.dernier("outil")["fond"] is False, "la ligne dit explicitement « pas en fond »")


# --- 3. les outils qui travaillent en fond sans le dire ----------------------------------
#
# Mesure du 13 octobre 2026 : un workflow de six agents a tourné vingt minutes sur la
# conversation insnap sans qu'une seule pastille s'allume. `Agent` et `Workflow` ne posent
# pas `run_in_background` ; seul leur retour dit qu'ils continuent.

def un_agent_delegue_s_allume_sans_le_drapeau():
    print("\n=== un agent délégué s'allume même sans « run_in_background » ===")
    w = neuf()
    w._attente_fond["toolu_a"] = ("Agent", "Explorer les tests")
    w._fond_resultat("toolu_a", "Async agent launched successfully.\nagentId: a9f0c1b2\n"
                                "Use TaskOutput to read its result.")
    dire(taches(w) == ["a9f0c1b2"],
         f"l'agent lancé en fond est suivi sous son identifiant : {taches(w)}")

    w2 = neuf()
    w2._attente_fond["toolu_b"] = ("Agent", "Relire le module")
    w2._fond_resultat("toolu_b", "Voici mon rapport : tout est conforme, rien à signaler.")
    dire(w2._fond == {} and w2._tableau.tous("fond") == [],
         "un agent au premier plan rend son rapport : il a fini, rien ne s'allume")

    w3 = neuf()
    w3._attente_fond["toolu_c"] = ("Workflow", "Veille terrain")
    w3._fond_resultat("toolu_c", "Workflow launched in background. Task ID: w7c7dxs4d\n"
                                 "Summary: six veilles\nTranscript dir: /tmp/nulle-part/wf_1\n"
                                 "Script file: /tmp/x.js")
    dire(taches(w3) == ["w7c7dxs4d"],
         f"un workflow est suivi sous l'identifiant de sa tâche : {taches(w3)}")
    dire(w3._suivis == {},
         "hors boucle d'événements, pas de lecteur de journal — et pas de plantage")


def les_agents_d_un_workflow_se_lisent_dans_son_journal():
    print("\n=== les agents d'un workflow se lisent dans son journal ===")
    from worker import agents_du_journal
    journal = (
        '{"type":"launched"}\n'
        '{"type":"started","key":"k1","agentId":"a1","label":"veille:snapchat","phase":"Veille"}\n'
        '{"type":"started","key":"k2","agentId":"a2","label":"veille:discord","phase":"Veille"}\n'
        '{"type":"result","key":"k1","agentId":"a1","result":{"verdict":"ok"}}\n'
        '{"type":"started","key":"k3","agentId":"a3","label":"mesure:snap","phase":"Mesure"}\n'
        '{"type":"failed","key":"k2","error":"boom"}\n'
        '{"type":"started","key":"k4","agentId":"a4","lab'
    )
    agents = agents_du_journal(journal)
    dire([a["nom"] for a in agents] == ["veille:snapchat", "veille:discord", "mesure:snap"],
         f"chaque agent démarré est nommé par son libellé : {[a['nom'] for a in agents]}")
    dire([a["etat"] for a in agents] == ["fini", "échoué", "en cours"],
         f"et porte son état — fini, échoué, en cours : {[a['etat'] for a in agents]}")
    dire(agents[2]["phase"] == "Mesure", "la phase de l'orchestration est dite")
    dire(len(agents) == 3, "la dernière ligne, coupée au milieu, n'est ni comptée ni fatale")
    dire(agents_du_journal("") == [] and agents_du_journal("pas du json\n[]\n") == [],
         "un journal vide ou illisible ne donne aucun agent, sans erreur")


def une_etape_rejouee_ne_fait_pas_trois_agents():
    """TU — mesuré le 8 décembre 2026 sur osu, et le chiffre affiché était faux de dix.

    La carte annonçait « 54 agents, 31 actifs » sur un workflow qui n'en portait que 26.
    `agentId` change à chaque RELANCE d'une étape ; `key` est l'empreinte de l'étape, celle
    qui sert à reprendre un workflow. Compté par identifiant, une étape rejouée trois fois
    faisait trois agents — et les deux premières tentatives restaient « en cours » pour
    toujours, puisque seul le dernier `result` porte leur numéro.

    Un compte faux dans ce sens-là est le pire des deux : il fait croire qu'une machine de
    4,7 Go porte trente agents, et il brouille ce que le travail coûte vraiment.
    """
    print("\n=== une étape rejouée ne fait pas trois agents ===")
    from worker import agents_du_journal
    journal = (
        '{"type":"launched"}\n'
        '{"type":"started","key":"kA","agentId":"a1","label":"impl:6","phase":"Impl"}\n'
        '{"type":"started","key":"kB","agentId":"a2","label":"verification","phase":"Verif"}\n'
        '{"type":"started","key":"kA","agentId":"a7","label":"impl:6","phase":"Impl"}\n'
        '{"type":"started","key":"kA","agentId":"a9","label":"impl:6","phase":"Impl"}\n'
        '{"type":"result","key":"kA","agentId":"a9","result":{}}\n'
    )
    agents = agents_du_journal(journal)
    dire(len(agents) == 2, f"trois tentatives de la même étape font UN agent : {len(agents)}")
    dire([a["etat"] for a in agents] == ["fini", "en cours"],
         f"la dernière tentative donne l'état, les précédentes ne traînent pas : "
         f"{[a['etat'] for a in agents]}")
    dire(agents[0]["id"] == "a9",
         "et l'identifiant retenu est celui de la DERNIÈRE tentative — c'est son "
         "transcript, `agent-a9.jsonl`, qui dit ce que l'agent fait à cette seconde")


def un_agent_tue_par_le_quota_cesse_d_etre_compte_actif():
    """TU — un agent mort ne se voit pas dans le journal ; il se voit à son silence.

    Mesuré le 8 décembre 2026 sur osu : trois agents de vérification avaient été coupés
    net par le mur de quota à 10 h 55, 17 h 49 et 4 h 53. Un agent tué comme ça n'écrit
    ni `result` ni `failed` — son `started` reste seul dans le journal pour toujours, et
    la carte le comptait parmi les actifs. Rien ne tournait, et la page annonçait trente
    agents au travail.
    """
    print("\n=== un agent tué par le quota cesse d'être compté actif ===")
    import tempfile
    from worker import FOND_AGENT_MUET, agent_muet
    from tableau import resume_du_fond

    with tempfile.TemporaryDirectory() as d:
        frais = Path(d) / "agent-a1.jsonl"
        frais.write_text("{}\n", encoding="utf-8")
        vieux = Path(d) / "agent-a2.jsonl"
        vieux.write_text("{}\n", encoding="utf-8")
        os.utime(vieux, (0, time.time() - FOND_AGENT_MUET - 60))
        dire(agent_muet(frais) is False, "un agent qui vient d'écrire n'est pas muet")
        dire(agent_muet(vieux) is True,
             f"un agent silencieux depuis plus de {int(FOND_AGENT_MUET // 60)} min l'est")
        # Le cas qui compte le plus : un agent SANS transcript vient de démarrer. Le
        # compter mort l'éteindrait à sa naissance.
        dire(agent_muet(Path(d) / "agent-jamais-vu.jsonl") is False,
             "un transcript absent n'est pas un silence : c'est un agent qui démarre")

    etat = {"fond": {"taches": [{"nom": "Workflow", "cible": "revue", "depuis": 1.0, "agents": [
        {"id": "a1", "nom": "impl:6", "phase": "Impl", "etat": "fini"},
        {"id": "a2", "nom": "verification", "phase": "Verif", "etat": "muet"},
        {"id": "a3", "nom": "impl:9", "phase": "Impl", "etat": "en cours"},
    ]}]}}
    resume = resume_du_fond(etat)
    dire(resume["agents"] == 3 and resume["actifs"] == 1,
         f"la carte garde les trois agents mais n'en dit qu'un actif : "
         f"{resume['agents']} agents, {resume['actifs']} actif(s)")
    dire(resume["quoi"][0]["phase"] == "Impl",
         f"et la phase annoncée est celle de ce qui tourne VRAIMENT, pas celle d'un "
         f"agent mort depuis six heures : {resume['quoi'][0]['phase']!r}")


def une_tache_de_fond_qui_n_ecrit_plus_rien_se_ferme():
    """TI — la contradiction du 8 décembre 2026, en deux captures d'écran.

    La conversation répondait « Rien à reprendre : le travail est fini » et sa propre carte,
    juste en dessous, annonçait trois tâches en arrière-plan — une commande « depuis 4,9 h »,
    un workflow « depuis 3 h ». Les trois avaient été tuées par le mur de quota, et une tâche
    tuée n'envoie jamais sa notification de fin : sa fiche restait ouverte six heures.

    La preuve de vie est le fichier que la tâche écrit elle-même, sous le dossier de la
    session. Pas de fichier du tout, c'est « on ne sait pas » — et on ne ferme jamais une
    tâche sur une ignorance.
    """
    print("\n=== une tâche de fond qui n'écrit plus rien se ferme ===")
    import tempfile
    from worker import FOND_AGENT_MUET, preuve_de_vie

    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        (base / "tool-results").mkdir()
        (base / "subagents" / "workflows" / "wf9").mkdir(parents=True)
        bash = base / "tool-results" / "b0c19h8ei.txt"
        bash.write_text("sortie\n", encoding="utf-8")
        wf = base / "subagents" / "workflows" / "wf9" / "journal.jsonl"
        wf.write_text("{}\n", encoding="utf-8")
        os.utime(wf, (0, time.time() - FOND_AGENT_MUET - 60))

        dire(preuve_de_vie(None, "b0c19h8ei", base) is not None
             and time.time() - preuve_de_vie(None, "b0c19h8ei", base) < 60,
             "une commande de fond se date par sa sortie, `tool-results/<id>.txt`")
        dire(time.time() - preuve_de_vie(None, "wf9", base) > FOND_AGENT_MUET,
             "un workflow se date par son journal — muet depuis des heures ici")
        dire(preuve_de_vie(None, "jamais-vue", base) is None,
             "et une tâche dont on ne trouve aucune trace rend None, pas zéro : "
             "on ne ferme jamais une fiche sur une ignorance")

        w = neuf()
        w._fond = {"b0c19h8ei": {"nom": "Bash", "cible": "re-arm", "depuis": time.time()},
                   "wf9": {"nom": "Workflow", "cible": "auditer", "depuis": time.time()},
                   "inconnue": {"nom": "Task", "cible": "finitions", "depuis": time.time()}}
        w._sid_vivant = lambda: "sid"
        import worker as W
        vrai = W.dossier_de_fond
        W.dossier_de_fond = lambda sid: base
        try:
            w._fond_balayer()
        finally:
            W.dossier_de_fond = vrai
        dire(sorted(w._fond) == ["b0c19h8ei", "inconnue"],
             f"la tâche morte part, la vivante et l'inconnue restent : {sorted(w._fond)}")


def chaque_fiche_porte_sa_preuve_de_vie():
    """TU — « est-ce que ces tâches tournent VRAIMENT ? », posée le 8 décembre 2026.

    La fiche n'affichait que l'âge de la fiche — « Bash depuis 4,9 h ». Une tâche tuée par
    le mur du quota et un workflow qui écrit sans arrêt donnaient exactement la même ligne :
    rien, dans ce qui s'affichait, ne permettait de les distinguer. On publie donc l'âge du
    dernier octet que la tâche a écrit elle-même.
    """
    print("\n=== chaque fiche porte sa preuve de vie ===")
    import tempfile
    from worker import FOND_AGENT_MUET
    import worker as W

    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        (base / "tool-results").mkdir()
        vive = base / "tool-results" / "bviv.txt"
        vive.write_text("ça avance\n", encoding="utf-8")
        morte = base / "tool-results" / "bmor.txt"
        morte.write_text("plus rien\n", encoding="utf-8")
        os.utime(morte, (0, time.time() - FOND_AGENT_MUET - 60))

        w = neuf()
        w._fond = {"bviv": {"nom": "Bash", "cible": "tests", "depuis": time.time() - 17000},
                   "bmor": {"nom": "Bash", "cible": "build", "depuis": time.time() - 17000},
                   "rien": {"nom": "Agent", "cible": "cherche", "depuis": time.time()}}
        w._sid_vivant = lambda: "sid"
        vrai = W.dossier_de_fond
        W.dossier_de_fond = lambda sid: base
        try:
            w._fond_publier()
        finally:
            W.dossier_de_fond = vrai

        par_id = {t["id"]: t for t in w._tableau.dernier("fond")["taches"]}
        dire(par_id["bviv"]["vu"] is not None and par_id["bviv"]["vu"] < 60,
             "celle qui écrit encore le dit, et son chiffre ne vient pas de l'âge "
             f"de la fiche : {par_id['bviv']['vu']} s")
        dire(par_id["bmor"]["vu"] > FOND_AGENT_MUET,
             "celle qui s'est tue le dit aussi — c'est ce qu'on ne pouvait pas voir")
        dire(par_id["rien"]["vu"] is None,
             "et sans aucune trace c'est None : « on ne sait pas », jamais « c'est mort »")

        w2 = neuf()
        w2._fond = {"b1": {"nom": "Bash", "cible": "x", "depuis": time.time()}}
        w2._sid_vivant = lambda: (_ for _ in ()).throw(RuntimeError("pas de session"))
        w2._fond_publier()
        dire(w2._tableau.dernier("fond")["taches"][0]["vu"] is None,
             "une session dont on ne sait rien publie quand même sa fiche, sans preuve")


def une_fin_ecrite_dans_le_fichier_de_sortie_se_lit():
    """TU — la marque de fin, et tout ce qui n'en est pas une.

    Mesure du 9 décembre 2026, sur la conversation insnap : deux commandes de fond finies
    depuis des heures, `[exited with code 0]` écrit noir sur blanc à la fin de leur fichier
    de sortie, et la pastille toujours allumée. La notification de fin, elle, n'arrive plus
    sous la forme que `_fond_notifie` sait lire.

    Cette marque est une preuve de FIN, et seulement ça. Son absence ne prouve rien : la
    sortie d'un workflow finit sur du JSON et n'en porte jamais. Lue comme une preuve de
    vie, elle fermerait des tâches qui tournent — le défaut inverse, et le plus cher.
    """
    print("\n=== la fin d'une tâche s'écrit à la fin de son fichier de sortie ===")
    import tempfile
    from worker import FOND_QUEUE_FIN, fichier_de_sortie, tache_terminee

    with tempfile.TemporaryDirectory() as d:
        base = Path(d)

        def pose(nom, octets):
            f = base / nom
            f.write_bytes(octets)
            return f

        dire(tache_terminee(pose("fini.output", b"... 3212 vertes.\n\n[exited with code 0]\n")),
             "une commande qui s'est terminée le dit : « [exited with code 0] »")
        dire(tache_terminee(pose("rate.output", b"boum\n[exited with code 1]")),
             "un code de retour non nul est une fin tout autant — sans saut de ligne final")
        dire(tache_terminee(pose("tue.output", b"\n[killed]\n")),
             "une tâche tuée par le mur du quota le dit aussi, et c'est le cas qui nous "
             "intéresse : elle n'enverra jamais de notification")
        dire(not tache_terminee(pose("wf.output", b'{"ok": true, "totalTokens": 4210}')),
             "la sortie d'un workflow finit sur du JSON : pas de marque, donc on ne "
             "conclut RIEN — surtout pas qu'elle est finie")
        dire(not tache_terminee(pose("cours.output", b"[exited with code 0] disait le doc\nsuite...")),
             "la marque au MILIEU du texte ne ferme rien : seule la toute fin compte")
        dire(not tache_terminee(base / "jamais-ecrit.output") and not tache_terminee(None),
             "un fichier absent, ou pas de fichier du tout, c'est « on ne sait pas »")
        gros = pose("gros.output", b"x" * (FOND_QUEUE_FIN * 3) + b"\n[exited with code 0]\n")
        dire(tache_terminee(gros),
             "et on ne relit que la queue : une suite bavarde écrit des mégaoctets, ce "
             "balayage repasse toutes les minutes")

        dire(fichier_de_sortie("sid", "abc", dossier=base, chemin=str(base / "dit.output"))
             == base / "dit.output",
             "le chemin annoncé par l'outil gagne : c'est lui que Claude Code a écrit")
        attendu = (Path(os.environ.get("TMPDIR") or "/tmp") / f"claude-{os.getuid()}"
                   / base.parent.name / base.name / "tasks" / "abc.output")
        dire(fichier_de_sortie("sid", "abc", dossier=base) == attendu,
             "sans chemin annoncé, on le déduit — une fiche d'avant cette version en a besoin")
        dire(fichier_de_sortie("sid", "abc", dossier=None) is None
             and fichier_de_sortie("sid", "", dossier=base) is None,
             "et sans dossier de session, on ne devine pas : None, pas un chemin au hasard")


def une_commande_de_fond_se_date_par_son_fichier_de_sortie():
    """TI — le trou que la mesure du 9 décembre 2026 a révélé.

    `preuve_de_vie` connaissait trois pistes : `tool-results/<id>.txt`, le transcript d'un
    sous-agent, le journal d'un workflow. Une commande lancée en arrière-plan n'écrit
    AUCUNE des trois — vérifié sur insnap : ni `tool-results/btg9wh80c.txt`, ni
    `subagents/agent-btg9wh80c.jsonl`. Elle rendait donc None pour toutes, « on ne sait
    pas », et `_fond_muettes` refusait de fermer. Seul le balayage des six heures restait.

    Sa sortie est pourtant sur le disque, horodatée, et elle porte son code de retour.
    """
    print("\n=== une commande de fond se date par sa sortie, et sa fin s'y lit ===")
    import tempfile
    from worker import FOND_AGENT_MUET, preuve_de_vie

    with tempfile.TemporaryDirectory() as d:
        base = Path(d) / "projet" / "sid"
        (base / "tool-results").mkdir(parents=True)
        (base / "subagents" / "workflows" / "wf9").mkdir(parents=True)
        tasks = Path(d) / "tmp" / f"claude-{os.getuid()}" / "projet" / "sid" / "tasks"
        tasks.mkdir(parents=True)
        (tasks / "bfinie.output").write_text("3212 vertes.\n\n[exited with code 0]\n")
        (tasks / "bcourt.output").write_text("ça avance...\n")
        wf = base / "subagents" / "workflows" / "wf9" / "journal.jsonl"
        wf.write_text("{}\n", encoding="utf-8")

        vrai_tmp = os.environ.get("TMPDIR")
        os.environ["TMPDIR"] = str(Path(d) / "tmp")
        try:
            vu = preuve_de_vie(None, "bfinie", base)
            dire(vu is not None and time.time() - vu < 60,
                 "la sortie d'une commande de fond la date — avant, c'était None, "
                 "donc rien ne pouvait plus jamais la fermer")
            dire(preuve_de_vie(None, "bjamais-lancee", base) is None,
                 "et sans fichier nulle part, c'est toujours None : on ne ferme jamais "
                 "une fiche sur une ignorance")

            w = neuf()
            maintenant = time.time()
            w._fond = {
                "bfinie": {"nom": "Bash", "cible": "attendre la suite", "depuis": maintenant,
                           "sortie": str(tasks / "bfinie.output")},
                "bcourt": {"nom": "Bash", "cible": "suivre le journal", "depuis": maintenant,
                           "sortie": str(tasks / "bcourt.output")},
                "wf9": {"nom": "Workflow", "cible": "auditer", "depuis": maintenant},
            }
            w._sid_vivant = lambda: "sid"
            import worker as W
            vrai = W.dossier_de_fond
            W.dossier_de_fond = lambda sid: base
            try:
                w._fond_balayer()
            finally:
                W.dossier_de_fond = vrai
        finally:
            if vrai_tmp is None:
                os.environ.pop("TMPDIR", None)
            else:
                os.environ["TMPDIR"] = vrai_tmp

        dire(sorted(w._fond) == ["bcourt", "wf9"],
             f"celle dont la sortie porte son code de retour se ferme TOUT DE SUITE — "
             f"pas au bout de trente minutes de silence, pas au bout de six heures : "
             f"{sorted(w._fond)}")
        dit = [d["texte"] for g, d in w._tableau.publies
               if g == "log" and d.get("source") == "fond"]
        dire(any("sans que leur notification de fin" in t for t in dit),
             "et la conversation le dit, au lieu d'éteindre une pastille en silence")
        dire("wf9" in w._fond,
             "un workflow, lui, ne porte jamais cette marque : sa fiche reste ouverte, et c'est le silence qui la fermera")


def une_tache_finie_sans_notification_s_eteint_quand_meme():
    """TF — le parcours mesuré sur insnap le 9 décembre 2026.

    Deux commandes lancées en arrière-plan, finies depuis des heures, et la carte qui
    annonçait « 2 tâches en arrière-plan » sur une conversation au repos. Depuis la
    2.1.322, la notification de fin arrive sous une forme que `_fond_notifie` ne voit pas
    passer : elle n'est plus un bloc de texte du tour utilisateur.

    Ce test ne lui en envoie donc AUCUNE. C'est tout le propos : la fiche doit s'éteindre
    sur ce que la tâche a écrit elle-même, sans dépendre de ce qui manque.
    """
    print("\n=== fonctionnel : finie, aucune notification, et la pastille s'éteint ===")
    import tempfile
    w = neuf()

    with tempfile.TemporaryDirectory() as d:
        sortie = Path(d) / "btg9wh80c.output"
        sortie.write_text("La suite tourne...\n", encoding="utf-8")

        drainer(w, [
            AssistantMessage(content=[ToolUseBlock(
                id="toolu_1", name="Bash",
                input={"command": "./tests.py", "run_in_background": True,
                       "description": "Attendre la fin de la suite"})], model="opus"),
            UserMessage(content=[ToolResultBlock(
                tool_use_id="toolu_1",
                content=f"Command running in background with ID: btg9wh80c. Output is "
                        f"being written to: {sortie}. You will be notified when it "
                        f"completes.")]),
            AssistantMessage(content=[TextBlock(text="Je lance la suite.")], model="opus"),
            fin(),
        ])
        dire(taches(w) == ["btg9wh80c"],
             "la tâche s'ouvre, et le chemin de sa sortie est retenu avec elle")
        dire(w._fond["btg9wh80c"]["sortie"] == str(sortie),
             f"le point final de la phrase n'est pas dans le nom du fichier : "
             f"{w._fond['btg9wh80c']['sortie']!r}")

        # La suite se termine. Personne ne nous prévient.
        sortie.write_text("La suite tourne...\n3212 vertes.\n\n[exited with code 0]\n",
                          encoding="utf-8")

        drainer(w, [
            AssistantMessage(content=[TextBlock(text="Autre chose ?")], model="opus"),
            fin(2),
        ])

    dire(taches(w) == [],
         f"au tour suivant la pastille s'éteint, sans qu'aucune notification ne soit "
         f"arrivée : {taches(w)}")
    dire(w._tableau.dernier("fond")["taches"] == [],
         "la page ne montre plus rien en arrière-plan sur une conversation au repos — "
         "c'est exactement ce qu'on voyait et qui était faux")

def la_fin_ecrite_d_un_sous_agent_se_lit_dans_son_meta():
    """TU — mesure du 13 décembre 2026, conversation « Produits téléphone BURGA ».

    Deux sous-agents avaient rendu leur rapport à 22 h 04 et 22 h 05, le tour s'était
    terminé à 22 h 10 avec une réponse complète à l'écran, et à 22 h 32 la pastille
    annonçait encore « 2 en arrière-plan ». Aucune des trois règles ne pouvait les voir :
    un sous-agent n'écrit pas de `[exited with code 0]`, il n'avait pas six heures, et son
    silence n'aurait atteint la demi-heure qu'à 22 h 35.

    La réponse était pourtant sur le disque depuis le début, écrite par le CLI lui-même.
    """
    print("\n=== un sous-agent écrit sa propre fin, et on sait enfin la lire ===")
    import tempfile
    from worker import agent_fini

    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        (base / "subagents").mkdir()
        rendu = base / "subagents" / "agent-a1c9.meta.json"
        rendu.write_text(json.dumps(
            {"agentType": "web-fetch", "description": "Chercher un bleu canard chez BURGA",
             "requestShape": "background", "finished": True}), encoding="utf-8")
        encours = base / "subagents" / "agent-b2d0.meta.json"
        encours.write_text(json.dumps(
            {"agentType": "Explore", "description": "Balayer le dépôt"}), encoding="utf-8")
        casse = base / "subagents" / "agent-c3e1.meta.json"
        casse.write_text("{ceci n'est pas du JSON", encoding="utf-8")

        dire(agent_fini("a1c9", base) is True,
             "l'agent qui a rendu son rapport est reconnu fini — c'est écrit noir sur "
             "blanc, et personne n'avait besoin de nous prévenir")
        dire(agent_fini("b2d0", base) is False,
             "celui qui n'a pas encore le drapeau n'est PAS déclaré fini : il travaille "
             "peut-être, et on ne ferme jamais sur une supposition")
        dire(agent_fini("jamais-vu", base) is False,
             "un agent sans fiche sur le disque non plus : absent veut dire « on ne sait "
             "pas », pas « c'est fini »")
        dire(agent_fini("c3e1", base) is False,
             "un fichier illisible ne fait pas tomber le balayage, et ne ferme rien")
        dire(agent_fini("a1c9", None) is False and agent_fini("", base) is False,
             "sans dossier ni clé, on répond non plutôt que de lever")


def un_sous_agent_qui_a_rendu_sa_copie_n_attend_pas_la_demi_heure():
    """TI — la règle branchée au balayage, et le délai qu'elle supprime."""
    print("\n=== la fiche s'éteint à la seconde où l'agent a rendu ===")
    import tempfile
    import worker as W

    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        (base / "subagents").mkdir()
        (base / "subagents" / "agent-fini1.meta.json").write_text(
            json.dumps({"finished": True}), encoding="utf-8")
        (base / "subagents" / "agent-fini1.jsonl").write_text("{}\n", encoding="utf-8")
        (base / "subagents" / "agent-court.meta.json").write_text(
            json.dumps({"description": "cherche encore"}), encoding="utf-8")
        (base / "subagents" / "agent-court.jsonl").write_text("{}\n", encoding="utf-8")

        w = neuf()
        w._sid_vivant = lambda: "sid"
        maintenant = time.time()
        w._fond = {
            "fini1": {"nom": "Agent", "cible": "Chercher un bleu canard",
                      "depuis": maintenant - 300, "sortie": "", "journal": ""},
            "court": {"nom": "Agent", "cible": "Lire la conversation",
                      "depuis": maintenant - 300, "sortie": "", "journal": ""},
        }
        vrai = W.dossier_de_fond
        W.dossier_de_fond = lambda sid: base
        try:
            finies = w._fond_finies()
            dire(finies == ["fini1"],
                 f"seul l'agent qui a rendu est déclaré fini : {finies}")
            dire(w._fond_muettes() == [],
                 "et il n'est pas « muet » — il vient d'écrire : sans cette règle-là, il "
                 f"faudrait {int(W_FOND_AGENT_MUET // 60)} min de silence pour le voir")
            dire(w._fond_balayer() is True, "le balayage dit qu'il a fermé quelque chose")
        finally:
            W.dossier_de_fond = vrai

        dire(taches(w) == ["court"],
             f"la fiche de l'agent rendu disparaît, l'autre reste : {taches(w)}")
        dit = " ".join(str(x.get("texte", "")) for g, x in w._tableau.publies if g == "log")
        dire("arrière-plan" in dit,
             f"et ça se dit, au lieu de disparaître sans un mot — « {dit[:80]}… »")


def je_lance_une_recherche_en_fond_elle_rend_et_la_pastille_s_eteint():
    """TF — le parcours tel qu'il s'est vécu le 13 décembre 2026."""
    print("\n=== fonctionnel : l'agent de fond rend son rapport, la pastille s'éteint ===")
    import tempfile
    import worker as W

    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        (base / "subagents").mkdir()
        vrai = W.dossier_de_fond
        W.dossier_de_fond = lambda sid: base
        try:
            w = neuf()
            w._sid_vivant = lambda: "sid"
            drainer(w, [
                AssistantMessage(content=[ToolUseBlock(
                    id="toolu_1", name="Agent",
                    input={"description": "Chercher un bleu canard chez BURGA",
                           "subagent_type": "web-fetch", "run_in_background": True,
                           "prompt": "…"})], model="opus"),
                UserMessage(content=[ToolResultBlock(
                    tool_use_id="toolu_1",
                    content="Async agent launched successfully.\n"
                            "agentId: a1c99bef964a4b608 (internal ID - do not mention)")]),
                AssistantMessage(content=[TextBlock(
                    text="Je cherche, je te dis ce que je trouve.")], model="opus"),
                fin(),
            ])
            dire(taches(w) == ["a1c99bef964a4b608"],
                 f"la recherche s'affiche comme tournant en arrière-plan : {taches(w)}")

            # L'agent rend son rapport. Aucune notification ne nous parvient.
            (base / "subagents" / "agent-a1c99bef964a4b608.meta.json").write_text(
                json.dumps({"agentType": "web-fetch", "finished": True}), encoding="utf-8")

            drainer(w, [
                AssistantMessage(content=[TextBlock(text="Voilà ce que j'ai trouvé.")],
                                 model="opus"),
                fin(2),
            ])
            dire(taches(w) == [],
                 f"et au tour suivant la pastille est éteinte : {taches(w)} — la réponse "
                 "finale et la page disent enfin la même chose")
        finally:
            W.dossier_de_fond = vrai


def un_agent_du_premier_plan_n_ouvre_aucune_fiche_de_fond():
    """TF — l'autre moitié du 13 décembre 2026, et elle se voyait encore moins.

    Le rapport d'un agent lancé au PREMIER plan se termine désormais par « agentId: xxx
    (use SendMessage with to: 'xxx' to continue this agent) ». C'est une adresse — « tu
    peux lui reparler » — pas un signe de vie. `_MARQUE_FOND` l'attrapait : chaque agent
    du premier plan ouvrait une fiche « en arrière-plan » au moment précis où il finissait,
    et elle y restait une demi-heure.
    """
    print("\n=== fonctionnel : un agent qui a déjà rendu n'ouvre rien ===")
    w = neuf()
    rapport = ("Voici ce que dit la conversation partagée : …\n\n"
               "agentId: ae218421d5f0ed9ec (use SendMessage with to: "
               "'ae218421d5f0ed9ec', summary: '<5-10 word recap>' to continue this agent)")
    drainer(w, [
        AssistantMessage(content=[ToolUseBlock(
            id="toolu_1", name="Agent",
            input={"description": "Lire une conversation ChatGPT partagée",
                   "subagent_type": "web-fetch", "run_in_background": False,
                   "prompt": "…"})], model="opus"),
        UserMessage(content=[ToolResultBlock(tool_use_id="toolu_1", content=rapport)]),
        AssistantMessage(content=[TextBlock(text="La conversation dit ceci.")], model="opus"),
        fin(),
    ])
    dire(taches(w) == [],
         f"son rapport ne vaut pas lancement : rien ne s'affiche en arrière-plan "
         f"{taches(w)}")
    dire(w._tableau.dernier("agents")["liste"] == [],
         "et sa fiche de délégué s'éteint aussi — elle restait allumée « en fond » sur un "
         "agent dont on tenait déjà le rapport")

    # Le même outil SANS le drapeau : la valeur par défaut est « en fond », et là il faut
    # bien que ça s'allume. La règle ne doit pas éteindre ce cas-là en passant.
    w2 = neuf()
    drainer(w2, [
        AssistantMessage(content=[ToolUseBlock(
            id="toolu_2", name="Agent",
            input={"description": "Veille terrain", "subagent_type": "Explore"})],
            model="opus"),
        UserMessage(content=[ToolResultBlock(
            tool_use_id="toolu_2",
            content="Async agent launched successfully.\nagentId: ag_42")]),
        fin(),
    ])
    dire(taches(w2) == ["ag_42"],
         f"sans le drapeau, l'Agent part en fond par défaut, et la fiche s'ouvre : "
         f"{taches(w2)}")


def ce_que_fait_un_agent_se_lit_a_la_fin_de_son_transcript():
    print("\n=== ce qu'un agent de workflow fait, lu a la fin de son transcript ===")
    import tempfile
    from worker import fait_de_l_agent

    def ligne(nom, args):
        return json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t", "name": nom, "input": args}]}}) + "\n"

    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "agent-a1.jsonl"
        f.write_text(
            json.dumps({"type": "user", "message": {"role": "user", "content": "va"}}) + "\n"
            + ligne("Read", {"file_path": "/x/y/config.py"})
            + ligne("Bash", {"description": "lancer la suite complète"}),
            encoding="utf-8")
        fait, combien = fait_de_l_agent(f)
        dire(fait == "Bash · lancer la suite complète",
             f"la DERNIÈRE action est celle qu'on affiche : {fait!r}")
        dire(combien == 2, f"et le nombre d'outils appelés est compté : {combien}")

        # Le CLI recopie ses envois à l'API dans le même fichier (décembre 2026) : comptées,
        # ces copies doublaient le nombre d'outils annoncé pour chaque agent.
        double = Path(d) / "agent-a3.jsonl"
        appel = ligne("Read", {"file_path": "/x/y/config.py"})
        double.write_text(appel + appel.replace('"type": "assistant"',
                                                '"type": "api-request-blob"', 1),
                          encoding="utf-8")
        dire(fait_de_l_agent(double)[1] == 1,
             "un appel recopié par le CLI ne compte qu'une fois")

        # Un agent qui vient de démarrer n'a pas encore de fichier. Cette lecture est un
        # agrément : si elle jette, elle emporte le suivi du workflow avec elle, et on
        # perd la seule chose qui disait que quelque chose tournait.
        vide, zero = fait_de_l_agent(Path(d) / "agent-jamais-vu.jsonl")
        dire((vide, zero) == ("", 0), "un transcript absent ne dit rien, et ne lève rien")

        # Le défaut qu'on évite : 4 Mo relus toutes les deux secondes, pour six agents, sur
        # une machine qui a 4,7 Go. Même leçon que `rejouer_session` — on lit la FIN, et la
        # première ligne du budget, coupée en deux par la position de départ, est jetée.
        gros = Path(d) / "agent-a2.jsonl"
        gros.write_text(ligne("Read", {"file_path": "vieux.py"}) * 400
                        + ligne("Grep", {"pattern": "def", "path": "/a/voix"}),
                        encoding="utf-8")
        fait, combien = fait_de_l_agent(gros, octets=2048)
        dire(fait == "Grep · def dans voix",
             f"sur un gros transcript, la dernière action reste juste : {fait!r}")
        dire(0 < combien < 400,
             f"et le compte est celui de la fenêtre lue, pas du fichier ({combien})")

        # Une ligne illisible n'est pas une erreur : c'est une ligne en cours d'écriture.
        casse = Path(d) / "agent-a3.jsonl"
        casse.write_text('{"type":"assistant","message":{"content":[{"type":"tool_use"'
                         + "\n" + ligne("Write", {"file_path": "neuf.py"}), encoding="utf-8")
        dire(fait_de_l_agent(casse) == ("Write · neuf.py", 1),
             "une ligne coupée au milieu est relue plus tard, pas fatale")


def le_workflow_montre_ses_agents_puis_s_eteint():
    print("\n=== fonctionnel : je vois les agents du workflow tourner, puis finir ===")
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        journal = Path(d) / "journal.jsonl"
        journal.write_text('{"type":"launched"}\n{"type":"started","key":"k1","agentId":"a1",'
                           '"label":"veille:snapchat","phase":"Veille"}\n', encoding="utf-8")
        # Le transcript de l'agent, à côté du journal : c'est là, et là seulement, que se
        # lit ce qu'il fait. Le journal ne porte qu'un libellé posé au démarrage.
        (Path(d) / "agent-a1.jsonl").write_text(json.dumps(
            {"type": "assistant", "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": "t1", "name": "Read",
                 "input": {"file_path": "/src/camera.ts"}}]}}) + "\n", encoding="utf-8")
        w = neuf()
        w.PAS_SUIVI = 0.05

        async def scenario():
            # Tour 1 : Claude lance un workflow — sans drapeau — et termine son tour.
            w.client = FauxClient([
                AssistantMessage(content=[ToolUseBlock(
                    id="toolu_w", name="Workflow",
                    input={"script": "export const meta = {}"})], model="opus"),
                UserMessage(content=[ToolResultBlock(
                    tool_use_id="toolu_w",
                    content=f"Workflow launched in background. Task ID: wf9\n"
                            f"Summary: veille\nTranscript dir: {d}\nScript file: x.js")]),
                AssistantMessage(content=[TextBlock(text="Je lance la veille.")], model="opus"),
                fin(),
            ])
            await w._drainer_boucle()
            await asyncio.sleep(0.15)
            dire(w.occupe is False and taches(w) == ["wf9"],
                 "le tour est fini et le workflow reste allumé")
            agents = w._tableau.dernier("fond")["taches"][0]["agents"]
            dire([a["nom"] for a in agents] == ["veille:snapchat"],
                 f"la page sait déjà quel agent tourne : {[a['nom'] for a in agents]}")
            # Le sommaire du CLI plutôt que l'argument de l'outil : l'argument est le
            # SCRIPT, et « export const meta = {} » ne dit pas ce que le workflow fait.
            dire(w._tableau.dernier("fond")["taches"][0]["cible"] == "veille",
                 "et à quoi sert ce workflow, dit par son sommaire, pas par son script")
            dire(agents[0]["depuis"] > 0,
                 "l'agent est daté — le journal du CLI, lui, n'horodate rien")
            dire(agents[0]["fait"] == "Read · camera.ts",
                 f"et la page dit ce qu'il fait à cette seconde : {agents[0]['fait']!r}")

            # L'orchestration avance : un agent finit, un autre démarre.
            with journal.open("a", encoding="utf-8") as f:
                f.write('{"type":"result","key":"k1","agentId":"a1","result":{}}\n'
                        '{"type":"started","key":"k2","agentId":"a2","label":"mesure:snap",'
                        '"phase":"Mesure"}\n')
            await asyncio.sleep(0.2)
            agents = w._tableau.dernier("fond")["taches"][0]["agents"]
            dire([(a["nom"], a["etat"]) for a in agents]
                 == [("veille:snapchat", "fini"), ("mesure:snap", "en cours")],
                 "sans rien demander, la page voit le premier fini et le second en cours")
            # Un agent fini garde sa dernière action. Relire son transcript ne dirait plus
            # rien de neuf, et une ligne qui se vide en arrivant au bout se lit comme une
            # perte — alors que c'est l'inverse qui vient de se produire.
            dire(agents[0]["fait"] == "Read · camera.ts",
                 f"et celui qui a fini garde ce qu'il a fait en dernier : {agents[0]['fait']!r}")

            # Le second agent se fait couper net — mur de quota, processus tué : son
            # transcript cesse d'avancer et le journal du workflow n'en dira JAMAIS rien.
            mort = Path(d) / "agent-a2.jsonl"
            mort.write_text("{}\n", encoding="utf-8")
            os.utime(mort, (0, time.time() - W_FOND_AGENT_MUET - 60))
            await asyncio.sleep(0.2)
            agents = w._tableau.dernier("fond")["taches"][0]["agents"]
            dire(agents[1]["etat"] == "muet",
                 f"son silence suffit à le sortir des actifs : {agents[1]['etat']!r}")
            # Réversible, et c'est la raison d'être du mot « muet » plutôt que « fini » :
            # dire fini d'un silence, ce serait annoncer un résultat qui n'existe pas.
            mort.write_text("{}\n{}\n", encoding="utf-8")
            await asyncio.sleep(0.2)
            agents = w._tableau.dernier("fond")["taches"][0]["agents"]
            dire(agents[1]["etat"] == "en cours",
                 "et un agent qui se remet à écrire redevient actif au passage suivant")

            # Tour 2 : la notification de fin arrive, un tour plus tard.
            w.client = FauxClient([
                UserMessage(content="<task-notification><task-id>wf9</task-id>"
                                    "<status>completed</status></task-notification>"),
                AssistantMessage(content=[TextBlock(text="La veille est finie.")], model="opus"),
                fin(2),
            ])
            await w._drainer_boucle()
            dire(taches(w) == [], "la notification éteint la pastille")
            dire(w._suivis == {}, "et arrête le lecteur du journal avec elle")

        asyncio.run(scenario())



# --- 4. le tour que personne n'a demandé ---------------------------------------------------

def un_tour_relance_par_une_tache_de_fond_rallume_le_travail():
    print("\n=== une tâche de fond qui se termine redonne la parole au modèle ===")
    # Mesuré le 15 octobre 2026 sur la conversation insnap : réponse à 15:44:03, fin de la
    # tâche à 15:44:33, nouveau Bash à 15:44:36. L'indicateur n'étant allumé que par
    # `envoyer()`, tout ce tour-là se déroulait éteint — le tableau affichait « prête »
    # pendant que la page montrait Claude en train de travailler.
    w = neuf()
    w.occupe = False
    drainer(w, [AssistantMessage(content=[TextBlock(text="Je reprends là où j'en étais.")],
                                 model="opus")])
    etats = [d["actif"] for g, d in w._tableau.publies if g == "travail"]
    dire(etats[:1] == [True],
         f"la conversation se rallume toute seule : elle n'est PAS prête ({etats})")
    dire(w.journal.question == RELANCE_DE_FOND,
         f"et le bilan dit d'où sort ce tour : {w.journal.question!r}")


def un_message_qui_traine_apres_un_arret_ne_rallume_rien():
    print("\n=== ce qui arrive encore APRÈS « arrête » ===")

    class ClientQuiRepond:
        async def interrupt(self):
            return None

    w = neuf()
    w.client = ClientQuiRepond()
    w.occupe = True
    asyncio.run(w.interrompre())
    w._tableau.publies.clear()
    # Le tube n'est pas vide quand on appuie sur « arrête » : le dernier bloc du modèle
    # arrive souvent après. Le rallumer ferait repartir un indicateur qu'on vient
    # volontairement d'éteindre, et le bouton passerait pour cassé.
    drainer(w, [AssistantMessage(content=[TextBlock(text="...je disais donc")], model="opus")])
    dire(w._tableau.tous("travail") == [],
         "un reste de message ne rallume pas un tour qu'on vient d'arrêter")
    dire(w.occupe is False, "et la conversation reste rendue")


def le_parcours_entier_d_une_relance_automatique():
    print("\n=== fonctionnel : répondre, puis repartir sans qu'on ait rien dit ===")
    w = neuf()
    w.occupe = True       # un tour demandé par nous, en cours

    drainer(w, [
        AssistantMessage(content=[ToolUseBlock(
            id="toolu_1", name="Bash",
            input={"command": "npm test", "run_in_background": True})], model="opus"),
        UserMessage(content=[ToolResultBlock(
            tool_use_id="toolu_1", content="Command running in background (ID: bd42)")]),
        AssistantMessage(content=[TextBlock(text="Version poussée. Je te dis quand c'est bon.")],
                         model="opus"),
        fin(),
    ])
    dire([d["actif"] for g, d in w._tableau.publies if g == "travail"] == [False],
         "le tour rend la main : c'est là que la notification « c'est fini » part")

    # Trente secondes plus tard, la tâche se termine : Claude Code glisse la notification
    # et le modèle reprend la parole. Personne n'a rien envoyé.
    w._tableau.publies.clear()
    drainer(w, [
        UserMessage(content=[TextBlock(
            text="<task-notification><task-id>bd42</task-id><status>completed</status>"
                 "</task-notification>")]),
        AssistantMessage(content=[ToolUseBlock(
            id="toolu_2", name="Bash", input={"command": "curl -I https://exemple"})],
            model="opus"),
        AssistantMessage(content=[TextBlock(text="C'est en ligne : version 0.20.0.")],
                         model="opus"),
        fin(2),
    ])
    etats = [d["actif"] for g, d in w._tableau.publies if g == "travail"]
    dire(etats == [True, False],
         f"la conversation se rallume pour ce tour-là, puis se rend vraiment : {etats}")
    dire(w._tableau.dernier("travail").get("reponse", "").startswith("C'est en ligne"),
         "et c'est CETTE réponse-là que la notification de fin montrera")
    dire(taches(w) == [], "la tâche de fond s'est éteinte au passage")


def le_tableau_de_bord_voit_le_workflow_sans_ouvrir_la_page():
    """TF — le parcours tel que je le vis, vu du tableau de bord.

    « Côté socle, les conversations sont présentées comme prêtes ; j'y vais, et le dernier
    message dit qu'un workflow est lancé et qu'on attend ses réponses. » La page de la
    conversation savait tout cela depuis novembre ; ce qui la regarde de l'extérieur n'avait
    que « travail », et « travail » est faux dès la seconde où le tour rend la main.

    Rien de simulé ici : un vrai serveur, de vrais messages du SDK dans la vraie boucle de
    drainage, et la sonde HTTP que le tableau interroge toutes les cinq secondes.
    """
    print("\n=== fonctionnel : le tableau de bord voit le workflow ===")
    import json as _json
    import aiohttp
    from tableau import Tableau

    async def parcours():
        tab = Tableau(port=7901, ouvrir=False)
        url = await tab.demarrer()
        try:
            w = Worker(tableau=tab)
            tab.publier("config", valeurs={"projet": "/home/x/insnap"})

            async def sonder():
                async with aiohttp.ClientSession() as s:
                    async with s.get(url + "/etat.json") as r:
                        return _json.loads(await r.text())

            # Tour 1 : je demande une revue, Claude lance un workflow, et rend la main.
            w.client = FauxClient([
                AssistantMessage(content=[ToolUseBlock(
                    id="toolu_w", name="Workflow",
                    input={"script": "...", "description": "revue en six angles"})],
                    model="opus"),
                UserMessage(content=[ToolResultBlock(
                    tool_use_id="toolu_w",
                    content="Workflow launched in background. Task ID: w0airn0p0\n"
                            "Summary: revue en six angles")]),
                AssistantMessage(content=[TextBlock(
                    text="Je lance la revue, je te préviens quand les six agents ont rendu.")],
                    model="opus"),
                fin(),
            ])
            await w._drainer_boucle()

            d = await sonder()
            dire(d["travail"] is False,
                 "le tour est fini : plus personne ne réfléchit, et c'est vrai")
            dire(d["fond"]["taches"] == 1,
                 "mais la sonde dit qu'une tâche tourne encore — c'est exactement ce que "
                 "le tableau n'avait aucun moyen de savoir, d'où « prête »")
            dire(d["fond"]["quoi"][0]["nom"] == "Workflow"
                 and "revue" in d["fond"]["quoi"][0]["cible"],
                 f"et elle la nomme : {d['fond']['quoi'][0]['nom']} · "
                 f"{d['fond']['quoi'][0]['cible']}")
            dire(d["reponse"].startswith("Je lance la revue"),
                 "la réponse du tour dit la même chose, mot pour mot : les deux doivent "
                 "concorder, sinon c'est la notification qui ment")

            # Tour 2 : la notification de fin arrive, un tour plus tard.
            w.client = FauxClient([
                UserMessage(content="<task-notification><task-id>w0airn0p0</task-id>"
                                    "<status>completed</status></task-notification>"),
                AssistantMessage(content=[TextBlock(text="La revue a rendu ses six avis.")],
                                 model="opus"),
                fin(2),
            ])
            await w._drainer_boucle()

            d2 = await sonder()
            # `None`, et pas un objet rempli de zéros. Un lecteur extérieur teste la
            # PRÉSENCE du champ — c'est la façon naturelle de lire ce fichier — et un objet
            # vide lui répond « il y a quelque chose » avant de se démentir deux lignes plus
            # bas. Le piège a été rencontré pour de vrai : insnap publiait cet objet-là.
            dire(d2["fond"] is None,
                 "la notification reçue, la conversation redevient disponible — et la "
                 "sonde le dit tout de suite, sans attendre que quelqu'un ouvre la page")
        finally:
            await tab.arreter()

    asyncio.run(parcours())



# --- 5. une tâche de fond a une fin, quelle que soit la façon dont elle se termine --------
#
# Mesuré le 7 décembre 2026 à 17 h : un téléphone affichait « 1 en arrière-plan » depuis
# SEPT HEURES sur une conversation au repos. Côté serveur, rien ne tournait. L'entrée ne se
# referme que sur la notification de fin — et quand le processus qui portait la tâche a été
# remplacé, cette notification n'arrivera jamais. « Jamais » était donc une durée possible.

def une_tache_trop_vieille_se_ferme_toute_seule():
    import time as _t
    print("\n=== ce qui dure plus longtemps qu'un quota n'est plus croyable ===")
    w = neuf()
    w._fond_ouvrir("vieille", "Workflow", "revue en six angles")
    w._fond_ouvrir("fraiche", "Bash", "npm test")
    w._fond["vieille"]["depuis"] = _t.time() - W_FOND_AGE_MAX - 60

    dire(w._fond_perime() == ["vieille"],
         "seule la tâche qui a passé l'âge est repérée, pas celle de tout à l'heure")
    dire(w._fond_balayer() is True, "le balayage dit qu'il a fermé quelque chose")
    dire(taches(w) == ["fraiche"],
         "la vieille disparaît de l'affichage, celle qui tourne vraiment reste")
    dire(w._fond_balayer() is False,
         "repasser ne referme rien : sinon la page recevrait un état par minute pour rien")
    dit = " ".join(str(d.get("texte", "")) for g, d in w._tableau.publies if g == "log")
    dire("arrière-plan" in dit and "ferme" in dit,
         f"et ça se DIT, au lieu de disparaître sans explication — « {dit[:70]}… »")


def une_fiche_sans_date_n_est_pas_une_fiche_vieille():
    """Mesure du 7 decembre 2026 : la premiere version lisait `t.get("depuis") or 0.0`, donc
    une fiche sans date naissait en 1970 et se faisait fermer au premier balayage — y compris
    pendant qu'elle tournait. Le balayage ferme ce qu'on SAIT mort, pas ce qu'on ignore."""
    print("\n=== une tâche dont on ignore l'âge n'est pas une tâche morte ===")
    w = neuf()
    w._fond["sans_date"] = {"nom": "Bash", "cible": "npm test"}

    dire(w._fond_perime() == [],
         "une tâche dont la date manque n'est pas déclarée périmée : on ne sait pas, "
         "et ne pas savoir n'autorise pas à fermer")
    dire(w._fond_balayer() is False,
         "donc le balayage la laisse tranquille — elle tourne peut-être très bien")
    dire("sans_date" in w._fond,
         "et elle reste affichée : la faire disparaître serait mentir dans l'autre sens")


def un_menage_ne_tombe_jamais_sur_un_worker_a_peine_construit():
    """Le balayage part d'un timer et des chemins de panne. S'il lève, il aggrave
    exactement ce qu'il venait réparer."""
    print("\n=== le ménage ne lève pas, même sur un Worker sans page ===")
    import worker as W
    w = W.Worker.__new__(W.Worker)
    w._fond = {"t1": {"nom": "Bash", "cible": "tests.py", "depuis": 1.0}}
    w._suivis, w._agents = {}, {}
    try:
        w._fond_balayer()
        dire(True, "fermer une tâche périmée sans tableau branché ne lève pas")
    except Exception as exc:
        dire(False, f"le balayage a levé : {exc!r}")


def une_liaison_reconstruite_emporte_ses_taches_de_fond():
    """Le cœur du défaut : quatre commandes remplacent le processus, et laissaient tout
    allumé derrière elles."""
    print("\n=== changer de conversation, d'effort ou débloquer tue ce qui tournait ===")
    w = neuf()
    w._fond_ouvrir("t1", "Workflow", "revue en six angles")
    w._agents["a1"] = {"id": "a1", "nom": "review:bugs", "etat": "en cours"}
    w._fond_du_tour.add("t1")
    w._attente_fond["toolu_x"] = ("Bash", "npm test")

    dire(w._fond_tout_fermer("on a changé de conversation") is True,
         "la fermeture en masse dit qu'elle a agi")
    dire(taches(w) == [], "plus aucune tâche : le processus qui les portait n'existe plus")
    dire(w._agents == {} and w._fond_du_tour == set() and w._attente_fond == {},
         "ni agent délégué, ni attente, ni tâche du tour : tout part ensemble")
    agents = w._tableau.dernier("agents")
    dire(agents is not None and agents.get("liste") == [],
         "et l'état « agents » est republié VIDE — sans ça la page garde sa liste")
    dit = " ".join(str(d.get("texte", "")) for g, d in w._tableau.publies if g == "log")
    dire("changé de conversation" in dit,
         "la raison est dite : « ça tournait, et puis plus » est pire que pas d'affichage")
    dire(w._fond_tout_fermer("rien à fermer") is False,
         "et sur une session au repos, ça ne publie rien du tout")


def les_quatre_portes_ferment_vraiment():
    """La règle ne vaut que si elle est branchée. Quatre chemins reconstruisent le client,
    et c'est en les oubliant un par un qu'on fabrique le bug d'origine."""
    import inspect
    print("\n=== les chemins qui remplacent le processus appellent tous la fermeture ===")
    import worker as W
    for nom in ("debloquer", "changer_effort", "changer_conversation",
                "nouvelle_conversation", "_clore_sur_panne"):
        source = inspect.getsource(getattr(W.Worker, nom))
        dire("_fond_tout_fermer" in source,
             f"« {nom} » ferme ce qui tournait avant de rendre la main")


def un_agent_neuf_publie_un_fond_VIDE():
    """L'autre moitié du défaut, et elle est invisible : un agent neuf n'a rien à dire du
    fond, donc il ne publiait AUCUN état « fond ». Rien n'est rejoué à la reconnexion, donc
    un téléphone ouvert depuis la veille gardait les tâches de l'agent précédent."""
    import inspect
    print("\n=== au démarrage, l'agent dit « rien ne tourne » au lieu de se taire ===")
    import worker as W
    source = inspect.getsource(W.Worker.start)
    dire("_fond_publier()" in source and "_agents_publier()" in source,
         "start() publie les deux états à vide : un état jamais publié n'est jamais rejoué")
    dire("_balayer_le_fond" in source,
         "et il lance le balayeur — seul chemin qui repasse par là quand on est au repos")
    dire("_balayeur" in inspect.getsource(W.Worker.stop),
         "qui s'arrête avec la session, sinon il survit à ce qu'il surveille")
    dire(0 < W.PAS_DE_BALAYAGE <= 300 and 3600 <= W_FOND_AGE_MAX <= 24 * 3600,
         f"la cadence et l'âge restent raisonnables ({W.PAS_DE_BALAYAGE:.0f} s, "
         f"{W_FOND_AGE_MAX / 3600:.0f} h)")


def le_pouls_porte_les_deux_comptes():
    """Ce qui regarde une session du dehors n'a que /etat.json : un champ qu'on n'y publie
    pas devient un champ que quelqu'un d'autre reconstruit mal."""
    print("\n=== le pouls dit combien de tâches tournent, pas seulement « occupée » ===")
    import tableau as T
    tab = T.Tableau.__new__(T.Tableau)
    tab.etat = {"fond": json.dumps({"taches": [{"id": "t1"}, {"id": "t2"}]}),
                "agents": json.dumps({"liste": [{"id": "a1"}]})}
    tab._t0, tab._n = 0.0, 0
    tab.clients = []
    tab._on_commande = None
    tab._commandes_en_attente = {}
    d = tab._pouls()
    dire(d.get("fond") == 2, "deux tâches de fond, comptées dans le pouls")
    dire(d.get("delegues") == 1, "et un agent délégué")

    tab.etat = {}
    vide = tab._pouls()
    dire(vide.get("fond") == 0 and vide.get("delegues") == 0,
         "rien de publié veut dire zéro — c'est ce zéro qui recale la page")


def main():
    la_tache_s_ouvre_sur_son_PROPRE_identifiant()
    sans_identifiant_lisible_on_retombe_sur_celui_de_l_outil()
    un_outil_ordinaire_n_ouvre_rien()
    la_notification_de_fin_eteint_la_bonne_ligne()
    un_texte_sans_notification_ne_ferme_rien()
    rouvrir_une_tache_deja_ouverte_ne_la_redemarre_pas()
    le_parcours_entier_d_un_travail_en_fond()
    une_notification_en_simple_chaine_est_vue_aussi()
    un_outil_ordinaire_traverse_sans_rien_allumer()
    un_agent_delegue_s_allume_sans_le_drapeau()
    les_agents_d_un_workflow_se_lisent_dans_son_journal()
    une_etape_rejouee_ne_fait_pas_trois_agents()
    un_agent_tue_par_le_quota_cesse_d_etre_compte_actif()
    une_tache_de_fond_qui_n_ecrit_plus_rien_se_ferme()
    chaque_fiche_porte_sa_preuve_de_vie()
    une_fin_ecrite_dans_le_fichier_de_sortie_se_lit()
    une_commande_de_fond_se_date_par_son_fichier_de_sortie()
    une_tache_finie_sans_notification_s_eteint_quand_meme()
    la_fin_ecrite_d_un_sous_agent_se_lit_dans_son_meta()
    un_sous_agent_qui_a_rendu_sa_copie_n_attend_pas_la_demi_heure()
    je_lance_une_recherche_en_fond_elle_rend_et_la_pastille_s_eteint()
    un_agent_du_premier_plan_n_ouvre_aucune_fiche_de_fond()
    ce_que_fait_un_agent_se_lit_a_la_fin_de_son_transcript()
    le_workflow_montre_ses_agents_puis_s_eteint()
    un_tour_relance_par_une_tache_de_fond_rallume_le_travail()
    un_message_qui_traine_apres_un_arret_ne_rallume_rien()
    le_parcours_entier_d_une_relance_automatique()
    le_tableau_de_bord_voit_le_workflow_sans_ouvrir_la_page()
    une_tache_trop_vieille_se_ferme_toute_seule()
    une_fiche_sans_date_n_est_pas_une_fiche_vieille()
    un_menage_ne_tombe_jamais_sur_un_worker_a_peine_construit()
    une_liaison_reconstruite_emporte_ses_taches_de_fond()
    les_quatre_portes_ferment_vraiment()
    un_agent_neuf_publie_un_fond_VIDE()
    le_pouls_porte_les_deux_comptes()
    print("\nTOUT VERT" if ok else "\nDES ECHECS")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
