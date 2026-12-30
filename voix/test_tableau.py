"""Invariants du serveur du tableau de bord.

Ce fichier existe a cause d'un bug precis, et il est ecrit pour qu'il ne revienne pas.

Symptome rapporte : « quand je clique sur micro coupe, des fois le micro ne s'arrete pas de
suite, il faut recliquer, et a gauche l'etat passe en deconnecte ».

Cause : `await self.on_commande(...)` n'etait pas protege. UNE exception dans UNE commande
sortait de la boucle `async for` du WebSocket, passait par le `finally` qui retire le client,
et tuait la connexion. La page affichait « deconnecte », la commande n'avait pas eu lieu, et
le clic suivant marchait parce que la page s'etait rebranchee entre-temps.

Ce qui levait : `Agent.session` passe par `_get_activity_or_raise()`, qui leve des que
l'activite est momentanement absente. Le tableau appelle `couper_micro()` depuis l'EXTERIEUR
d'un tour de parole — d'ou l'echec intermittent, et d'ou le fait que seul *couper* echouait,
puisque *rouvrir* passait par l'objet session capture dans l'entrypoint.

    ../.venv/bin/python voix/test_tableau.py
"""

import asyncio
import json
import logging
import os
import re
import sys
import tempfile
import time
from pathlib import Path

import aiohttp

from tableau import Tableau

ok = True


def faux_voix(**etat):
    """Un Voix complet sans passer par son __init__ (qui exige une vraie session).

    Centralise parce que chaque nouvel attribut cassait sinon tous les fixtures un par un —
    c'est arrive avec `_retenir_ce_tour`. Ici, un attribut ajoute se declare une fois.
    """

    from agent import Voix   # importe ici : agent charge tout le venv, inutile a l'import

    v = Voix.__new__(Voix)
    v._amorcer_etat()          # le meme amorçage que la vraie construction
    v.tableau = None
    v.worker = None
    v.conv = None
    v.quota = None
    v.permission_en_cours = None
    v.retenir = False
    v._retenir_ce_tour = False
    v._tape_en_attente = False
    v._debut_tour = None
    v._dernier_debrief = None
    v._quota_depart = {}
    v._session_directe = None
    v._activity = None
    v.inscription = None          # aucun bail : cet agent est seul, il ecoute
    v.micro_voulu = True
    v._lecture = None
    v._paroles = {}
    v._id_parole = None
    for k, val in etat.items():
        setattr(v, k, val)
    return v


def dire(bon: bool, texte: str):
    global ok
    ok = ok and bon
    print(f"  {'OK  ' if bon else 'ECHEC'} {texte}")


async def une_commande_qui_leve_ne_tue_pas_la_socket():
    print("\n=== une commande en echec ne doit pas tuer la connexion ===")
    recues = []

    async def commande(nom, donnees):
        recues.append(nom)
        if nom == "micro":
            raise RuntimeError("no activity context found, the agent is not running")

    t = Tableau(port=7899, ouvrir=False, on_commande=commande)
    url = await t.demarrer()
    try:
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(url.replace("http", "ws") + "/flux") as ws:
                await ws.receive()  # _histoire
                await ws.send_str(json.dumps({"cmd": "micro", "actif": False}))
                await asyncio.sleep(0.25)
                await ws.send_str(json.dumps({"cmd": "arreter"}))
                await asyncio.sleep(0.25)
                dire(not ws.closed, "la socket est toujours ouverte")
                dire("arreter" in recues, "la commande suivante arrive bien")
        erreurs = [e for e in t.histoire if e["genre"] == "erreur"]
        dire(bool(erreurs), "l'echec est publie sur la page, pas avale en silence")
        if erreurs:
            dire("micro" in erreurs[0]["texte"], f"il nomme la commande : {erreurs[0]['texte']!r}")
    finally:
        await t.arreter()


async def une_commande_avant_l_agent_attend():
    """Le premier message d'une session ne doit pas disparaitre.

    Reproduit sur la machine : le serveur du tableau repond 3,6 s apres le lancement, la
    session de l'agent est prete une seconde plus tard, et le gestionnaire de commandes
    n'est branche qu'a ce moment. Un message tape entre les deux n'avait personne pour le
    recevoir — ni echo, ni erreur, ni trace. Et la page s'ouvre precisement dans cette
    fenetre, puisqu'on l'ouvre des que le serveur repond.
    """
    print("\n=== une commande arrivee avant l'agent attend, elle n'est pas jetee ===")
    recues = []

    async def commande(nom, donnees):
        recues.append((nom, donnees.get("texte")))

    t = Tableau(port=7896, ouvrir=False)            # SANS gestionnaire : l'agent demarre encore
    url = await t.demarrer()
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(url + "/etat.json") as r:
                d = json.loads(await r.text())
            dire(d["pret"] is False, "tant que l'agent n'a pas branche ses commandes, le tableau ne se dit pas pret")
            async with s.ws_connect(url.replace("http", "ws") + "/flux") as ws:
                await ws.receive()  # _histoire
                await ws.send_str(json.dumps({"cmd": "texte", "texte": "premier message, tape trop tot"}))
                await asyncio.sleep(0.25)
                dire(recues == [], "rien n'est execute avant que l'agent soit la")
                async with s.get(url + "/etat.json") as r:
                    d = json.loads(await r.text())
                dire(d["en_attente"] == 1, "mais la commande est gardee, pas jetee")
                t.on_commande = commande
                await asyncio.sleep(0.25)
                dire(recues == [("texte", "premier message, tape trop tot")],
                     f"et elle est executee des que l'agent arrive : {recues}")
                async with s.get(url + "/etat.json") as r:
                    d = json.loads(await r.text())
                dire(d["pret"] is True and d["en_attente"] == 0, "le tableau se dit pret, plus rien n'attend")
                dire(not ws.closed, "la socket n'a pas bouge")
    finally:
        await t.arreter()


async def un_message_renvoye_n_arrive_qu_une_fois():
    """Le meme message renvoye sous le meme jeton ne doit etre traite qu'UNE fois.

    Le cas vecu : on ecrit pendant que Claude travaille. L'echo « toi » n'est publie qu'au
    moment ou l'agent CONSOMME le message — donc plusieurs minutes plus tard. Entre-temps le
    telephone se met en veille et se rebranche, et la page renvoie tout ce dont l'echo n'est
    pas revenu. La meme phrase arrivait cinq fois.

    Ce test verifie les deux moities de la correction, et la seconde compte autant que la
    premiere : le doublon est ignore, ET il est quand meme accuse. Un doublon ignore en
    silence laisserait la page croire que son message n'est jamais arrive, donc le renvoyer
    encore — on aurait deplace la boucle au lieu de la casser.
    """
    print("\n=== un message renvoye n'arrive qu'une fois ===")
    recus = []

    async def commande(nom, donnees):
        recus.append(donnees.get("texte"))

    t = Tableau(port=7899, ouvrir=False, on_commande=commande)
    url = await t.demarrer()
    try:
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(url.replace("http", "ws") + "/flux") as ws:
                await ws.receive()
                ordre = {"cmd": "texte", "texte": "relance les tests", "jeton": "j-42"}
                for _ in range(3):          # l'envoi, puis deux reconnexions
                    await ws.send_str(json.dumps(ordre))
                await asyncio.sleep(0.3)
                # Un autre message, jeton different : lui doit passer. Sans cette moitie, un
                # test vert prouverait seulement qu'on a cesse de traiter les commandes.
                await ws.send_str(json.dumps(
                    {"cmd": "texte", "texte": "et commite", "jeton": "j-43"}))
                await asyncio.sleep(0.3)
                accuses = []
                while True:
                    try:
                        m = await asyncio.wait_for(ws.receive(), timeout=0.2)
                    except asyncio.TimeoutError:
                        break
                    if m.type is not aiohttp.WSMsgType.TEXT:
                        break
                    d = json.loads(m.data)
                    if d.get("genre") == "_recu":
                        accuses.append(d.get("jeton"))
        dire(recus == ["relance les tests", "et commite"],
             f"trois envois du meme jeton donnent UN message : {recus}")
        dire(accuses.count("j-42") == 3,
             f"et chaque envoi est accuse, doublons compris ({accuses.count('j-42')}/3) — "
             f"sinon la page le renverrait sans fin")
        dire("j-43" in accuses, "un jeton neuf est accuse lui aussi")
    finally:
        await t.arreter()


async def un_message_en_echec_est_nomme():
    """Quand la commande « texte » echoue, l'erreur porte le message : la page le rend."""
    print("\n=== un message en echec est nomme dans l'erreur ===")

    async def commande(nom, donnees):
        raise RuntimeError("no activity context found, the agent is not running")

    t = Tableau(port=7897, ouvrir=False, on_commande=commande)
    url = await t.demarrer()
    try:
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(url.replace("http", "ws") + "/flux") as ws:
                await ws.receive()
                await ws.send_str(json.dumps({"cmd": "texte", "texte": "deploie en prod"}))
                await asyncio.sleep(0.25)
        erreurs = [e for e in t.histoire if e["genre"] == "erreur"]
        dire(bool(erreurs), "l'echec est publie")
        if erreurs:
            dire(erreurs[0].get("commande") == "texte", "il nomme la commande")
            dire(erreurs[0].get("message") == "deploie en prod",
                 f"et porte le message, pour qu'on n'ait pas a le retaper : {erreurs[0].get('message')!r}")
    finally:
        await t.arreter()


def couper_le_micro_ne_depend_plus_de_l_activite():
    print("\n=== couper le micro hors activite ===")

    class Entree:
        def __init__(self):
            self.audio_enabled = True

        def set_audio_enabled(self, v):
            self.audio_enabled = v

    class Session:
        def __init__(self):
            self.input = Entree()

    class Worker:
        occupe = False

    v = faux_voix(worker=Worker())   # _activity a None : l'etat qui faisait tout tomber

    try:
        v.session
        dire(False, "Agent.session aurait du lever hors activite")
    except RuntimeError:
        dire(True, "Agent.session leve bien hors activite (le piege d'origine)")

    s = Session()
    v.attacher_session(s)
    dire(v.sess is s, "sess court-circuite le controle d'activite")
    message = v.couper_micro()
    dire(s.input.audio_enabled is False, "le micro est coupe DU PREMIER appel")
    dire("coupé" in message, "la confirmation nomme bien la coupure")

    # sans reference directe, on doit retomber sur le comportement d'origine
    v2 = faux_voix(worker=Worker())
    s2 = Session()

    class Activite:
        def __init__(self, sess):
            self.session = sess

    v2._activity = Activite(s2)
    dire(v2.sess is s2, "sans reference directe, repli sur Agent.session")


async def une_dictee_retenue_ne_sort_pas_dans_le_flux():
    """« toi » doit signifier « pris en compte », et rien d'autre.

    Le bug : la ligne etait publiee AVANT le test du mode retenu. Le flux affichait donc un
    message parti alors qu'il attendait dans la barre — en relisant les logs, impossible de
    savoir ce qui avait reellement ete envoye.
    """
    print("\n=== mode retenu : rien ne doit apparaitre comme envoye ===")

    vus = []

    class FauxTableau:
        def publier(self, genre, **d):
            vus.append((genre, d.get("texte")))

    class Worker:
        occupe = False

        async def envoyer(self, t):
            vus.append(("ENVOYE-A-CLAUDE", t))

    class Item:
        role = "user"
        text_content = "ajoute un bouton pour exporter en CSV"

    class Ctx:
        items = [Item()]

    v = faux_voix(tableau=FauxTableau(), worker=Worker(), retenir=True)

    async for _ in v.llm_node(Ctx(), None, None):
        pass
    genres = [g for g, _ in vus]
    dire("toi" not in genres, f"aucune ligne « toi » publiee : {genres}")
    dire("dictee" in genres, "une ligne « dictee » est publiee a la place")
    dire("ENVOYE-A-CLAUDE" not in genres, "rien n'est parti chez Claude")

    # et en mode normal, la ligne revient
    vus.clear()
    v.retenir = False
    async for _ in v.llm_node(Ctx(), None, None):
        pass
    genres = [g for g, _ in vus]
    dire("toi" in genres, "mode normal : la ligne « toi » est bien publiee")
    dire("ENVOYE-A-CLAUDE" in genres, "mode normal : le message part bien chez Claude")


async def la_retenue_d_un_tour_ne_vaut_que_pour_lui():
    """« Retenir au dernier moment » rattrape le message en vol, sans armer le mode.

    Sinon il faudrait armer « retenir » AVANT de parler, donc savoir a l'avance qu'on allait
    se tromper. Et si le rattrapage laissait le mode arme, le tour suivant serait retenu sans
    qu'on l'ait demande — une surprise dans le sens ou l'on croit avoir envoye.
    """
    print("\n=== retenue d'un seul tour ===")

    vus = []

    class FauxTableau:
        def publier(self, genre, **d):
            vus.append(genre)

    class Worker:
        occupe = False

        async def envoyer(self, t):
            vus.append("ENVOYE")

    class Item:
        role = "user"
        text_content = "ajoute un export CSV"

    class Ctx:
        items = [Item()]

    # le mode n'est PAS arme, mais on a clique pendant le decompte
    v = faux_voix(tableau=FauxTableau(), worker=Worker(),
                  retenir=False, _retenir_ce_tour=True)

    async for _ in v.llm_node(Ctx(), None, None):
        pass
    dire("dictee" in vus and "ENVOYE" not in vus, f"le tour rattrape est retenu : {vus}")
    dire(v._retenir_ce_tour is False, "le rattrapage est consomme")
    dire(v.retenir is False, "le mode permanent n'a pas ete arme au passage")

    vus.clear()
    async for _ in v.llm_node(Ctx(), None, None):
        pass
    dire("ENVOYE" in vus, f"le tour SUIVANT part normalement : {vus}")


async def la_retenue_pendant_le_travail():
    """Parler pendant que Claude travaille ne doit rien envoyer — sauf ce qui doit passer.

    Le probleme : le worker acceptait le second message, repondait « note, j'ajoute ca », et
    il partait sans qu'on ait rien relu. Or c'est le moment ou l'on parle pour REAGIR a ce
    qu'on voit passer, donc celui ou une phrase mal transcrite coute le plus cher.

    Ce qui doit continuer de passer : les ordres locaux et les reponses a une permission. Ce
    sont des reactions, pas des taches a relire — les parquer dans une boite serait absurde,
    et « arrete » parqué serait dangereux.
    """
    print("\n=== retenue automatique pendant une tache ===")
    import asyncio
    vus = []

    class FauxTableau:
        def publier(self, genre, **d):
            vus.append((genre, d))

    class Worker:
        def __init__(self, occupe):
            self.occupe = occupe

        async def envoyer(self, t):
            vus.append(("ENVOYE", {}))

        async def interrompre(self):
            vus.append(("INTERROMPU", {}))

    def ctx(texte):
        class I:
            role = "user"
            text_content = texte
        class C:
            items = [I()]
        return C()

    class Entree:
        def __init__(self):
            self.audio_enabled = True

        def set_audio_enabled(self, v):
            self.audio_enabled = v

    class Session:
        def __init__(self):
            self.input = Entree()

        def interrupt(self):
            vus.append(("COUPE-PAROLE", {}))

    async def tour(texte, occupe, **etat):
        vus.clear()
        # _session_directe plutot que .session : Agent.session est une propriete en lecture
        # seule, et c'est justement la raison d'exister de Voix.sess.
        v = faux_voix(tableau=FauxTableau(), worker=Worker(occupe),
                      _session_directe=Session(), **etat)
        async for _ in v.llm_node(ctx(texte), None, None):
            pass
        return [g for g, _ in vus]

    # une tache est en cours : la phrase est retenue, rien ne part
    g = await tour("ajoute aussi un export CSV", occupe=True)
    dire("dictee" in g and "ENVOYE" not in g, f"occupe -> retenu, rien envoye : {g}")
    auto = next(d for n, d in vus if n == "dictee")
    dire(auto.get("auto") is True, "la ligne dit que c'est automatique, pas un reglage")
    dire("toi" not in g, "aucune ligne « toi » : le message n'a pas ete pris en compte")

    # au repos, la meme phrase part normalement
    g = await tour("ajoute aussi un export CSV", occupe=False)
    dire("ENVOYE" in g and "toi" in g, f"au repos -> envoye : {g}")

    # LE point : un ordre local doit passer MEME pendant une tache
    g = await tour("coupe le micro", occupe=True)
    dire("ordre" in g and "dictee" not in g,
         f"« coupe le micro » passe pendant une tache : {g}")
    g = await tour("stop", occupe=True)
    dire("ordre" in g and "INTERROMPU" in g and "dictee" not in g,
         f"« stop » passe et interrompt vraiment : {g}")

    # et une reponse a une permission aussi
    boucle = asyncio.get_running_loop()
    attente = boucle.create_future()
    g = await tour("oui", occupe=True, permission_en_cours=attente)
    dire("dictee" not in g and attente.done() and attente.result() is True,
         f"« oui » repond bien a la permission en attente : {g}")

    # le reglage peut etre coupe
    import config
    ancien = config.RETENIR_SI_OCCUPE
    config.RETENIR_SI_OCCUPE = False
    try:
        g = await tour("ajoute un export CSV", occupe=True)
        dire("ENVOYE" in g, f"réglage coupé -> l'ancien comportement revient : {g}")
    finally:
        config.RETENIR_SI_OCCUPE = ancien


def le_plafond_suit_le_plancher():
    print("\n=== plafond du delai d'envoi ===")
    import config
    for plancher in (2.0, 3.0, 5.0, 10.0, 20.0):
        plafond = config.plafond_ecoute(plancher)
        dire(plafond > plancher,
             f"plancher {plancher:g} s -> plafond {plafond:g} s (strictement au-dessus)")


async def l_etat_survit_a_l_eviction():
    """Les selecteurs ne doivent JAMAIS etre vides, quelle que soit la longueur de la session.

    Le bug, reproduit : `config`, `modeles`, `efforts`, `delais` et `moteurs_stt` sont publies
    au demarrage, donc ils sont les PREMIERS dans une file bornee — et donc les premiers
    evinces. Sur une conversation longue (ou apres un rejeu d'historique de 1 200 lignes), une
    page ouverte ensuite ne recevait plus rien de tout ca : panneau de configuration absent,
    listes vides, impossible de changer de modele ou de delai. Les conversations courtes
    n'etaient pas touchees, ce qui rendait le defaut incomprehensible.

    La cause de fond : un etat n'est pas un evenement. « Quels modeles existent » reste vrai
    tant que personne ne le change ; « un outil a demarre » appartient a un instant.
    """
    print("\n=== l'etat survit a une session longue ===")
    import json
    from tableau import Tableau, MEMOIRE, ETATS

    t = Tableau(port=7893, ouvrir=False)
    url = await t.demarrer()
    try:
        # Le demarrage se fait AVANT toute connexion : c'est le cas reel, et c'est celui qui
        # cassait, parce que la capture etait placee apres le retour « aucun client ».
        depart = {
            "config": {"valeurs": {"projet": "/home/x/insnap"}},
            "modeles": {"liste": [{"cle": "opus", "libelle": "Opus 5"}], "actuel": "opus"},
            "efforts": {"liste": [{"cle": "xhigh", "libelle": "tres eleve"}],
                        "actuel": "xhigh"},
            "delais": {"paliers": [{"s": 3}, {"s": 5}], "actuel": 5.0, "plafond": 12.5},
            "moteurs_stt": {"liste": [{"cle": "local", "libelle": "local"}],
                            "chaine": ["local"], "actif": "local"},
        }
        for genre, d in depart.items():
            t.publier(genre, **d)
        dire(all(g in t.etat for g in depart),
             "l'etat est retenu meme sans client connecte")

        for i in range(MEMOIRE + 300):
            t.publier("outil", nom="Bash", cible=f"c{i}", id=f"t{i}")
        dans_flux = {e["genre"] for e in t.histoire}
        dire(not (set(depart) & dans_flux),
             "apres une session longue, l'etat a bien disparu du flux (c'est normal)")
        dire(all(g in t.etat for g in depart),
             "mais il est toujours la, hors de la file bornee")

        recus, lignes = {}, 0
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(url.replace("http", "ws") + "/flux") as ws:
                while True:
                    try:
                        m = await asyncio.wait_for(ws.receive(), timeout=2)
                    except asyncio.TimeoutError:
                        break
                    if m.type is not aiohttp.WSMsgType.TEXT:
                        break
                    d = json.loads(m.data)
                    if d.get("genre") == "_etat":
                        recus[d["evenement"]["genre"]] = d["evenement"]
                    elif d.get("genre") == "_histoire":
                        lignes += len(d["evenements"])
        manque = [g for g in depart if g not in recus]
        dire(not manque,
             f"une page ouverte APRES retrouve tout son etat"
             + (f" — MANQUENT {manque}" if manque else ""))
        dire(recus.get("modeles", {}).get("liste"),
             "et les listes ne sont pas vides")
        dire(lignes > 0, f"le flux suit, par lots ({lignes} lignes)")

        # le plus recent gagne : un changement de modele ne doit pas etre annule par l'ancien
        t.publier("modeles", liste=[{"cle": "sonnet"}], actuel="sonnet")
        dire(json.loads(t.etat["modeles"])["actuel"] == "sonnet",
             "un etat republie remplace le precedent")

        dire("outil" not in ETATS and "toi" not in ETATS,
             "les vrais evenements ne sont pas traites comme de l'etat")
    finally:
        await t.arreter()


async def le_dernier_echange_survit_a_tout():
    """On doit TOUJOURS pouvoir relire sa derniere question et la derniere reponse.

    Le symptome, signale le 17 octobre 2026 : on rouvre la page et le fil ne dit plus de quoi
    on parlait — ni ce qu'on avait demande, ni ce qui avait ete repondu. Une conversation
    qu'on ne peut pas resituer en deux secondes sur un telephone est une conversation perdue :
    on repose la question, ou pire, on repond a cote.

    Le flux de la page est une fenetre glissante, et il le reste : c'est ce qui empeche une
    session de deux jours de remplir la memoire du navigateur. Mais l'echange en cours, lui,
    est tenu a part et remis en tete du rejeu quand la fenetre l'a laisse filer.
    """
    print("\n=== la derniere question et la derniere reponse ne se perdent jamais ===")
    import json
    from tableau import Tableau, MEMOIRE

    t = Tableau(port=7894, ouvrir=False)
    url = await t.demarrer()
    try:
        t.publier("toi", texte="relis la carte et dis-moi ce qui cloche", tape=True)
        # La reponse arrive en fragments, comme en direct : un evenement par poignee de
        # caracteres. Ce qu'on veut relire est une reponse, pas un morceau de reponse.
        for bout in ("La carte ", "affiche une version ", "vieille de onze jours."):
            t.publier("texte", texte=bout, suite=True)
        dire(t.dernier_echange["question"] == "relis la carte et dis-moi ce qui cloche",
             "la question posee est retenue hors du flux")
        dire(t.dernier_echange["reponse"] == "La carte affiche une version vieille de onze jours.",
             f"et la reponse est recollee entiere : {t.dernier_echange['reponse']!r}")

        # Un outil au milieu d'une reponse ne la coupe pas en deux : au retour, on la lit
        # d'un seul tenant, et c'est bien ce qu'on veut relire.
        t.publier("outil", nom="Bash", cible="git log", id="t1")
        t.publier("texte", texte=" Onze jours, c'est quatre-vingt-un commits.", suite=True)
        dire(t.dernier_echange["reponse"].endswith("quatre-vingt-un commits."),
             "ce qui s'ecrit apres un outil appartient encore a la meme reponse")

        dire(t._rappels(list(t.histoire)) == [],
             "tant que le flux porte l'echange, rien n'est rappele : pas de redite")

        # Une session qui dure : la fenetre glissante finit par avaler l'echange.
        for i in range(MEMOIRE + 300):
            t.publier("outil", nom="Bash", cible=f"c{i}", id=f"t{i}")
        dire(not any(e["genre"] in ("toi", "texte") for e in t.histoire),
             "apres une longue session, le flux garde en memoire a bien perdu l'echange")

        lignes = []
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(url.replace("http", "ws") + "/flux") as ws:
                while True:
                    try:
                        m = await asyncio.wait_for(ws.receive(), timeout=2)
                    except asyncio.TimeoutError:
                        break
                    if m.type is not aiohttp.WSMsgType.TEXT:
                        break
                    d = json.loads(m.data)
                    if d.get("genre") == "_histoire":
                        lignes += d["evenements"]
        mes_mots = [e for e in lignes if e["genre"] == "toi"]
        reponses = [e for e in lignes if e["genre"] == "texte"]
        dire(len(mes_mots) == 1 and mes_mots[0]["texte"].startswith("relis la carte"),
             "une page ouverte apres coup retrouve MA derniere question")
        dire(len(reponses) == 1 and "quatre-vingt-un commits" in reponses[0]["texte"],
             "et la derniere reponse recue, entiere")
        dire(mes_mots[0].get("rappel") and reponses[0].get("rappel"),
             "marquees comme rappel : la page peut dire que ce sont des retrouvailles")

        # Changer de conversation efface le rappel : le rappeler au-dessus de la nouvelle
        # ferait croire qu'on y a deja parle.
        t.vider()
        dire(t._rappels([]) == [], "une conversation neuve ne rappelle pas celle d'avant")
    finally:
        await t.arreter()


async def l_etat_se_lit_sans_page():
    """« Qui travaille encore ? » doit se lire sans ouvrir la page.

    Le tableau de bord de la maison montre plusieurs sessions cote a cote. Sans ce point
    d'entree il lui faudrait ouvrir un WebSocket par session — devenir un client de plus,
    et recevoir tout l'historique de chacune — pour lire deux booleens.
    """
    print("\n=== l'etat se lit sans ouvrir la page ===")
    import json as _json
    from tableau import Tableau

    t = Tableau(port=7894, ouvrir=False)
    url = await t.demarrer()
    try:
        t.publier("config", valeurs={"projet": "/home/x/palier"})
        t.publier("session", id="abc", titre="refonte des cartes")
        t.publier("etat", vers="thinking")
        t.publier("travail", actif=True)
        async with aiohttp.ClientSession() as s:
            async with s.get(url + "/etat.json") as r:
                dire(r.status == 200, f"la ressource repond ({r.status})")
                d = _json.loads(await r.text())
        dire(d["projet"] == "/home/x/palier", f"le projet est dit : {d['projet']}")
        dire(d["travail"] is True, "un travail en cours est signale")
        dire(d["etat"] == "thinking", "l'etat de l'agent aussi")
        dire(d["session"]["titre"] == "refonte des cartes", "et le titre de la conversation")

        dire(d["fin"] == 0, "tant que le tour dure, aucune fin n'est datee")
        # Le defaut du 20 novembre 2026 : le tableau de bord n'avait que « depuis » pour
        # dire depuis combien de temps ca travaille, et « depuis » est l'age de l'AGENT.
        # Une conversation ouverte la veille et occupee depuis dix secondes s'affichait
        # « travaille · 26 h ». Le debut du tour, lui, ne parle que du tour.
        import time as _t
        dire(abs(d["debut"] - _t.time()) < 5,
             f"le debut du tour en cours est date en temps d'horloge ({d['debut']:.0f})")
        dire(d["debut"] > _t.time() - d["depuis"] - 5 or d["depuis"] < 5,
             "et il ne se confond pas avec l'age de l'agent")

        # Sur QUOI elle travaille, en clair : la phrase que le CLI ecrit lui-meme pour
        # chaque outil. C'est ce qu'on venait lire en ouvrant la conversation.
        t.publier("outil", nom="Grep", cible="titre dans voix")
        t.publier("outil", nom="Bash", cible="Lancer la suite complète")
        async with aiohttp.ClientSession() as s:
            async with s.get(url + "/etat.json") as r:
                da = _json.loads(await r.text())
        dire(da["activite"]["quoi"] == "Lancer la suite complète",
             f"ce qu'elle fait a l'instant se lit sans ouvrir la page : {da['activite']}")
        dire(da["activite"]["outil"] == "Bash", "avec l'outil qui le fait")

        t.publier("travail", actif=False, reponse="Les cartes sont refaites, relis la deuxième.")
        async with aiohttp.ClientSession() as s:
            async with s.get(url + "/etat.json") as r:
                d2 = _json.loads(await r.text())
        dire(d2["travail"] is False, "la fin du travail se lit aussitot — c'est le signal attendu")
        # Le tour est fini : plus d'activite. Une vieille phrase qu'on croit fraiche est
        # pire que rien — c'est tout le defaut du titre de session, qui datait du premier
        # sujet de la conversation et ne bougeait plus.
        dire(d2["activite"]["quoi"] == "",
             f"et ce qu'elle faisait ne traine pas une fois le tour fini : {d2['activite']}")
        dire(d2["inactif"] >= 0, f"et l'inactivite est mesuree ({d2['inactif']} s)")
        # Un superviseur qui ne passe que toutes les quinze secondes manquait les tours
        # plus courts : il n'avait jamais vu le travail commencer. Une date de fin qui
        # change se voit a n'importe quelle cadence.
        import time as _time
        dire(abs(d2["fin"] - _time.time()) < 5,
             f"la fin du dernier tour est datee en temps d'horloge ({d2['fin']:.0f})")
        dire(d2["reponse"].startswith("Les cartes sont refaites"),
             "et un extrait de la reponse voyage avec, pour une notification qui dit quoi")
        dire(d2["debut"] == 0,
             "et le tour fini n'a plus de debut — sinon on compterait encore")

        # L'entretien ne fait pas une session active. La consommation des moteurs se
        # republie toutes les vingt secondes : si elle comptait, une session oubliee
        # ouverte paraitrait occupee pour toujours, et rien ne la fermerait jamais.
        await asyncio.sleep(0.2)
        t.publier("consommation", moteurs=[{"cle": "azure", "reste": 42}])
        t.publier("quota", fenetres=[{"cle": "session", "pct": 3.0}])
        async with aiohttp.ClientSession() as s:
            async with s.get(url + "/etat.json") as r:
                d3 = _json.loads(await r.text())
        dire(d3["inactif"] >= d2["inactif"],
             f"la consommation et le quota ne rajeunissent pas la session "
             f"({d2['inactif']} s -> {d3['inactif']} s)")
        t.publier("toi", texte="une vraie phrase", h="12:00:00")
        async with aiohttp.ClientSession() as s:
            async with s.get(url + "/etat.json") as r:
                d4 = _json.loads(await r.text())
        dire(d4["inactif"] < 0.2,
             f"un vrai message, lui, la remet a zero ({d4['inactif']} s)")
    finally:
        await t.arreter()


def le_resume_du_fond_tient_dans_une_sonde():
    """TU — ce que /etat.json dit du travail d'arriere-plan, sans serveur.

    Le defaut : « travail: false » etait la seule chose qu'on pouvait lire de l'exterieur,
    et un tour qui rend la main en laissant tourner un workflow la publie exactement comme
    un tour vraiment fini. La carte disait « prête », la notification disait « c'est fini ».
    """
    print("\n=== le resume du fond tient dans une sonde ===")
    from tableau import FOND_DETAIL_MAX, FOND_TEXTE_MAX, resume_du_fond

    # None, et pas un objet rempli de zeros. Un lecteur qui teste la PRESENCE du champ —
    # la facon naturelle de lire ce fichier — prenait l'objet vide pour « il y a quelque
    # chose ». Mesure du 7 decembre 2026 : insnap publiait cet objet vide, et seul le fait
    # que le lecteur comptait les taches plutot que l'objet l'a sauve.
    dire(resume_du_fond({}) is None,
         "rien qui tourne : le champ ne dit rien plutot que de dire zero sept fois")
    dire(resume_du_fond({"fond": {"taches": []}, "agents": {"liste": []}}) is None,
         "et des listes vides publiees ne sont pas davantage « quelque chose »")

    etat = {"fond": {"taches": [
        {"id": "w1", "nom": "Workflow", "cible": "revue en six angles", "depuis": 1000.0,
         "agents": [{"nom": "a", "etat": "en cours", "phase": "Verify"},
                    {"nom": "b", "etat": "fini", "phase": "Review"},
                    {"nom": "c", "etat": "en cours", "phase": "Verify"}]},
        {"id": "b1", "nom": "Bash", "cible": "npm test", "depuis": 1200.0},
    ]}, "agents": {"liste": [
        {"id": "t1", "nom": "explorer les tests", "sorte": "Explore",
         "fait": "Grep tests/", "depuis": 1300.0, "fond": False},
    ]}}
    r = resume_du_fond(etat)
    dire(r["taches"] == 2, f"les taches de fond se comptent ({r['taches']})")
    dire(r["delegues"] == 1, "les delegues du premier plan se comptent a part : une tache "
                             "de fond survit au tour, un delegue ne vit que pendant")
    dire((r["agents"], r["actifs"]) == (3, 2),
         f"et les agents d'un workflow, dont ceux qui tournent encore ({r['actifs']}/{r['agents']})")
    dire(r["depuis"] == 1000.0,
         "« depuis » date le PLUS ANCIEN : c'est lui qui dit depuis combien de temps "
         "la conversation n'est plus disponible")
    dire([q["nom"] for q in r["quoi"]] == ["Workflow", "Bash"], "chaque tache est nommee")
    dire(r["quoi"][0]["cible"] == "revue en six angles",
         "avec ce sur quoi elle porte — sinon « 2 en arriere-plan » ne dit rien d'utile")
    dire((r["quoi"][0]["agents"], r["quoi"][0]["actifs"]) == (3, 2),
         "et un workflow dit ou en est son orchestration")
    dire(r["quoi"][0]["phase"] == "Verify",
         f"la phase OUVERTE est nommee, pas celle des agents deja finis : {r['quoi'][0]['phase']!r}")
    dire(r["quoi"][1]["phase"] == "",
         "une commande en fond n'a pas de phase, et n'en invente pas")
    # Un pipeline verifie le premier angle pendant que le deuxieme cherche encore. N'en
    # nommer qu'une ferait croire que le reste attend.
    deux = resume_du_fond({"fond": {"taches": [{"nom": "Workflow", "depuis": 1.0, "agents": [
        {"etat": "en cours", "phase": "Review"}, {"etat": "en cours", "phase": "Verify"},
        {"etat": "en cours", "phase": "Review"}]}]}})
    dire(deux["quoi"][0]["phase"] == "Review + Verify",
         f"deux phases ouvertes se disent toutes les deux, une seule fois chacune : "
         f"{deux['quoi'][0]['phase']!r}")
    dire(r["qui"][0]["fait"] == "Grep tests/",
         "un delegue dit ce qu'il fait a cette seconde")

    # Ce fichier est relu toutes les cinq secondes, pour chaque conversation ouverte. Une
    # cible non bornee, c'est le prompt entier d'un workflow qui part a chaque sonde.
    long = resume_du_fond({"fond": {"taches": [
        {"nom": "Workflow", "cible": "mot " * 400, "depuis": 1.0}
        for _ in range(FOND_DETAIL_MAX + 4)]}})
    dire(long["taches"] == FOND_DETAIL_MAX + 4, "tout ce qui tourne est COMPTE")
    dire(len(long["quoi"]) == FOND_DETAIL_MAX,
         f"mais seuls les premiers sont nommes ({FOND_DETAIL_MAX}) : au-dela, "
         f"la sonde couterait plus cher que la page qu'elle evite d'ouvrir")
    dire(len(long["quoi"][0]["cible"]) <= FOND_TEXTE_MAX,
         f"et chaque libelle est borne a {FOND_TEXTE_MAX} caracteres")

    # Le worker publie ces etats ; rien ne garantit leur forme apres une mise a jour de
    # l'un des deux cotes. Une sonde qui leve, c'est une session declaree morte.
    casse = resume_du_fond({"fond": {"taches": ["pas un dict", None]},
                            "agents": {"liste": "n'importe quoi"}})
    dire(casse is None,
         "une charge malformee ne fait pas tomber la sonde : elle ne compte rien")


def les_cles_du_fond_ne_mentent_jamais_par_omission():
    """TU — le pouls nomme les taches ouvertes, ou ne dit rien. Jamais une liste amputee.

    La page FERME ce qui n'est pas dans cette liste. Une liste tronquee fermerait donc des
    taches bien vivantes — et une fiche sans identifiant ne peut pas s'y retrouver, donc la
    laisser passer reviendrait a la fermer. Dans les deux cas on omet le champ : la page
    retombe sur le compte seul, moins precis, jamais faux. Meme regle que `_fond_perime`
    devant une fiche sans date : on ne ferme jamais sur une ignorance.
    """
    print("\n=== les cles du fond : completes, ou absentes ===")
    from tableau import FOND_CLES_MAX, _cles_du_fond

    dire(_cles_du_fond({}) == {"fond_cles": []},
         "rien ne tourne : une liste vide, qui est une information — pas une absence")
    dire(_cles_du_fond({"fond": {"taches": [{"id": "a"}, {"id": "b"}]}})
         == {"fond_cles": ["a", "b"]},
         "deux taches ouvertes : leurs deux identifiants, dans l'ordre publie")
    dire(_cles_du_fond({"fond": {"taches": [{"id": "a"}, {"nom": "Bash"}]}}) == {},
         "une fiche sans identifiant fait taire tout le champ : on ne la fermerait "
         "pas, on fermerait les autres a sa place")
    trop = {"fond": {"taches": [{"id": f"t{i}"} for i in range(FOND_CLES_MAX + 1)]}}
    dire(_cles_du_fond(trop) == {},
         "au-dela du plafond, pas de liste tronquee : elle fermerait ce qu'elle a coupe")
    juste = {"fond": {"taches": [{"id": f"t{i}"} for i in range(FOND_CLES_MAX)]}}
    dire(len(_cles_du_fond(juste).get("fond_cles") or []) == FOND_CLES_MAX,
         "pile au plafond, elle part entiere")
    dire(_cles_du_fond({"fond": {"taches": ["pas un dict", None, {"id": "ok"}]}}) == {},
         "une fiche illisible compte comme une fiche sans identifiant")


async def le_pouls_porte_les_cles_du_fond():
    """TI — du vrai etat publie jusqu'a la trame que la page recoit.

    Le TU tient la decision ; celui-ci tient le branchement, et c'est lui qui attrape le
    renommage silencieux : `fond_cles` ecrit d'un seul cote ne leve rien, la page retombe
    simplement sur le compte et la derive revient sans qu'une ligne ne le dise.
    """
    print("\n=== le pouls nomme ce qui tourne encore ===")
    from tableau import Tableau

    t = Tableau(port=7899, ouvrir=False)
    await t.demarrer()
    try:
        dire(t._pouls().get("fond_cles") == [],
         "au repos, le pouls dit explicitement qu'il ne reste rien")
        t.publier("fond", taches=[{"id": "wf1", "nom": "Workflow", "cible": "revue",
                                   "depuis": time.time(), "agents": []},
                                  {"id": "sh2", "nom": "Bash", "cible": "npm test",
                                   "depuis": time.time(), "agents": []}])
        pouls = t._pouls()
        dire(pouls["fond"] == 2 and pouls["fond_cles"] == ["wf1", "sh2"],
             "le compte et les cles voyagent ensemble, et disent la meme chose")
        t.publier("fond", taches=[{"id": "sh2", "nom": "Bash", "cible": "npm test",
                                   "depuis": time.time(), "agents": []}])
        pouls = t._pouls()
        dire(pouls["fond"] == 1 and pouls["fond_cles"] == ["sh2"],
             "une tache fermee disparait des cles : c'est ce qui permet a la page de "
             "refermer LA bonne ligne, et pas seulement de tout vider a zero")
    finally:
        await t.arreter()


async def le_fond_se_lit_sans_page():
    """TI — le meme resume, mais via le vrai serveur et de vrais evenements publies.

    Le TU ci-dessus tient la forme ; celui-ci tient le branchement, c'est-a-dire les deux
    noms d'etat (« fond », « agents ») qui relient le worker a la sonde. Les renommer d'un
    seul cote ne leve rien : ça publie zero, et la conversation redevient « prête ».
    """
    print("\n=== le travail de fond se lit sans ouvrir la page ===")
    import json as _json
    from tableau import Tableau

    t = Tableau(port=7899, ouvrir=False)
    url = await t.demarrer()
    try:
        t.publier("config", valeurs={"projet": "/home/x/insnap"})
        t.publier("travail", actif=False, reponse="Je lance ça, je te préviens.")
        async with aiohttp.ClientSession() as s:
            async with s.get(url + "/etat.json") as r:
                d = _json.loads(await r.text())
        dire(d["travail"] is False and d["fond"] is None,
             "un tour vraiment fini ne laisse rien derriere lui")

        t.publier("fond", taches=[{"id": "wf1", "nom": "Workflow",
                                   "cible": "revue en six angles", "depuis": time.time(),
                                   "agents": [{"nom": "bugs", "etat": "en cours"},
                                              {"nom": "perf", "etat": "fini"}]}])
        t.publier("agents", liste=[{"id": "tu1", "nom": "auditer les tests",
                                    "sorte": "Explore", "fait": "Read tests.py",
                                    "depuis": time.time(), "fond": False}])
        async with aiohttp.ClientSession() as s:
            async with s.get(url + "/etat.json") as r:
                d2 = _json.loads(await r.text())
        dire(d2["travail"] is False, "le tour est bien fini — c'est tout le probleme")
        dire(d2["fond"]["taches"] == 1 and d2["fond"]["delegues"] == 1,
             "et pourtant la sonde dit qu'il reste du travail : la conversation n'est "
             "pas disponible, meme si plus personne ne reflechit")
        dire(d2["fond"]["quoi"][0]["cible"] == "revue en six angles",
             "elle dit meme sur quoi, pour qu'on sache s'il faut y aller")
        dire((d2["fond"]["agents"], d2["fond"]["actifs"]) == (2, 1),
             "et ou en est le workflow")
        dire(abs(d2["fond"]["depuis"] - time.time()) < 5,
             "l'age est en temps d'horloge, comme « fin » et « debut » : une duree se "
             "calcule sur un nombre, a n'importe quelle cadence de relecture")

        # Le worker republie la liste entiere a chaque changement — jamais un ajout. Une
        # tache finie disparait donc d'elle-meme, et la sonde doit suivre sans retard :
        # c'est ce qui rouvre la conversation.
        t.publier("fond", taches=[])
        t.publier("agents", liste=[])
        async with aiohttp.ClientSession() as s:
            async with s.get(url + "/etat.json") as r:
                d3 = _json.loads(await r.text())
        dire(d3["fond"] is None,
             "la derniere tache terminee rend la conversation disponible, tout de suite")
    finally:
        await t.arreter()


async def une_image_arrive_par_son_chemin():
    """Montrer vaut mieux que decrire — encore faut-il que l'image se pose quelque part.

    Une maquette griffonnee ou une erreur a l'ecran se decrivent mal au clavier, et la
    description perd ce qu'on n'a pas pense a dire. L'image est ecrite sur la machine et
    c'est son chemin qui part dans le message : Claude Code sait lire une image depuis un
    chemin, et le flux d'evenements reste du texte.
    """
    print("\n=== une image jointe arrive par son chemin ===")
    import base64
    import json as _json
    import os as _os
    import tempfile
    from pathlib import Path as _Path
    from tableau import Tableau

    PNG = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
    dossier = tempfile.mkdtemp(prefix="claude-talk-images-")
    _os.environ["VOIX_IMAGES"] = dossier
    t = Tableau(port=7895, ouvrir=False)
    url = await t.demarrer()
    try:
        async with aiohttp.ClientSession() as s:
            envoi = aiohttp.FormData()
            envoi.add_field("image", PNG, filename="photo.png", content_type="image/png")
            async with s.post(url + "/image", data=envoi) as r:
                dire(r.status == 200, f"l'image est acceptee ({r.status})")
                rep = _json.loads(await r.text())
        chemin = _Path(rep.get("chemin", "/inexistant"))
        dire(chemin.is_file() and chemin.read_bytes() == PNG, "elle est ecrite telle quelle")
        dire(chemin.parent == _Path(dossier),
             "hors de l'arborescence du projet : une photo n'a rien a faire dans un depot")

        async with aiohttp.ClientSession() as s:
            envoi = aiohttp.FormData()
            envoi.add_field("image", b"#!/bin/sh\nrm -rf /", filename="x.sh",
                            content_type="text/x-shellscript")
            async with s.post(url + "/image", data=envoi) as r:
                dire(r.status == 415, f"ce qui n'est pas une image est refuse ({r.status})")

        async with aiohttp.ClientSession() as s:
            envoi = aiohttp.FormData()
            envoi.add_field("image", PNG, filename="../../../evasion.png",
                            content_type="image/png")
            async with s.post(url + "/image", data=envoi) as r:
                rep2 = _json.loads(await r.text())
        dire(_Path(rep2["chemin"]).parent == _Path(dossier),
             "le nom vient de nous : un chemin relatif dans le nom d'origine n'ecrit pas ailleurs")
        # Meme contenu, meme chemin. Joindre deux fois la meme photo — apres un echec, apres
        # avoir rouvert la page — deposait deux fichiers jumeaux, et le message partait avec
        # deux chemins pour une seule image : Claude la lisait deux fois et le transcript
        # pesait le double pour rien.
        dire(rep2["chemin"] == rep["chemin"], "la meme photo jointe deux fois garde son chemin")
        dire(rep2.get("deja") is True, "et le dit, pour que la page n'affiche pas un doublon")
        dire(len(list(_Path(dossier).iterdir())) == 1,
             "un seul fichier sur le disque pour un seul contenu")

        AUTRE = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADElEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
        async with aiohttp.ClientSession() as s:
            envoi = aiohttp.FormData()
            envoi.add_field("image", AUTRE, filename="autre.png", content_type="image/png")
            async with s.post(url + "/image", data=envoi) as r:
                rep3 = _json.loads(await r.text())
        dire(rep3["chemin"] != rep["chemin"] and len(list(_Path(dossier).iterdir())) == 2,
             "deux contenus differents restent deux fichiers")
    finally:
        _os.environ.pop("VOIX_IMAGES", None)
        await t.arreter()


def un_moteur_sans_direct_est_annonce():
    """Un moteur qui ne transcrit qu'a la fin doit le DIRE.

    Sinon rien ne s'ecrit pendant qu'on parle, le texte apparait plusieurs secondes plus tard
    sans explication, et « retenir » n'a rien a relire au moment de decider. Trois symptomes
    pour une seule cause, et aucun moyen de la deviner depuis l'interface.
    """
    print("\n=== un moteur sans texte en direct s'annonce ===")
    import moteurs_stt as M

    sans = [m for m in M.MOTEURS if not m.direct]
    dire(len(sans) == 2 and {m.cle for m in sans} == {"groq", "local"},
         f"deux moteurs sans direct : {[m.cle for m in sans]}")
    dire(all("fin" in m.note or "direct" in m.note for m in sans),
         "et leur note l'explique")

    avec = [m for m in M.MOTEURS if m.direct]
    dire(all(m.streaming for m in avec),
         "tout moteur avec du direct fait aussi du streaming (l'inverse est faux)")
    local = M.PAR_CLE["local"]
    dire(local.streaming and not local.direct,
         "le local EST un flux mais SANS resultats intermediaires — c'est cette nuance "
         "qui rendait le comportement incomprehensible")

    inv = {m["cle"]: m for m in M.inventaire()}
    dire(inv["local"]["direct"] is False and inv["azure"]["direct"] is True,
         "la capacite est exposee au tableau, qui peut donc l'afficher")


def tout_genre_affiche_a_un_filtre():
    """Un genre qui arrive dans le flux DOIT etre declare dans une famille de filtres.

    Sinon sa ligne est creee avec `display:none` — il n'est pas dans les actifs — et aucune
    case ne peut la montrer : elle est invisible pour toujours. C'est arrive au genre
    « session », publie par le worker et absent des libelles.

    On lit les DEUX cotes dans la source : ce qui est publie d'un cote, ce qui est declare de
    l'autre. Un test qui recopierait la liste ne verrait jamais l'oubli.
    """
    # config.py contenait 155 lignes dupliquees : les sections « ecoute et interruption » a
    # « tableau de bord » y figuraient deux fois, a l'identique. Python garde la DERNIERE
    # definition, donc modifier la premiere ne faisait rien — un reglage change qui reste sans
    # effet, sans aucun message d'erreur. C'est le pire symptome possible sur un fichier de
    # configuration : on croit avoir agi.
    # Le trou qu'il bouche : faster-whisper etait importe par stt_local et absent de
    # requirements.txt. Sur cette machine tout marchait — il avait ete installe a la main —
    # et une installation neuve plantait au premier repli vers le local. Le genre de panne
    # qui n'arrive qu'a celui a qui on partage le depot.
    # Un nom indefini ne se voit ni a la compilation ni aux tests qui ne passent pas par la
    # ligne fautive : j'ai ecrit trois `log.warning` dans worker.py ou `log` n'existait pas.
    # Ca aurait leve un NameError en pleine session, sur le chemin d'erreur — donc au pire
    # moment, celui ou l'on cherche deja pourquoi quelque chose ne marche pas.
    print("\n=== aucun nom indefini ===")
    import subprocess
    racine = Path(__file__).parent
    voix = sorted(str(f) for f in racine.glob("*.py"))
    r = subprocess.run([sys.executable, "-m", "pyflakes", *voix, str(racine.parent / "tests.py")],
                       capture_output=True, text=True)
    graves = [l for l in (r.stdout + r.stderr).splitlines()
              if "undefined name" in l or "syntax" in l.lower()]
    dire(not graves, "aucun nom indefini ni erreur de syntaxe"
                     + (" — " + " ; ".join(graves[:4]) if graves else ""))

    print("\n=== chaque plugin importe est declare dans requirements ===")
    racine = Path(__file__).parent
    exigences = (racine.parent / "requirements.txt").read_text(encoding="utf-8")
    manquants = []
    for fichier in sorted(racine.glob("*.py")):
        texte = fichier.read_text(encoding="utf-8")
        # Ancre en DEBUT DE LIGNE : sans ça, une phrase de documentation qui cite
        # « from livekit.plugins import X » devenait un plugin a epingler. C'est arrive, et le
        # faux positif est pire qu'un oubli — on cherche a corriger une dependance qui n'existe
        # pas. Les chaines de caracteres litterales restent couvertes, elles, parce qu'un
        # import dynamique s'ecrit bien en debut de ligne dans le code qui l'execute.
        motifs = (re.findall(r"^\s*from livekit\.plugins import (\w+)", texte, re.M)
                  + re.findall(r"^\s*from livekit\.plugins\.(\w+)", texte, re.M)
                  + re.findall(r"^\s*import livekit\.plugins\.(\w+)", texte, re.M)
                  + re.findall(r'"livekit\.plugins\.(\w+)"', texte))
        for plugin in set(motifs):
            # turn-detector s'importe sous un autre nom que celui du paquet.
            paquet = {"turn_detector": "turn-detector"}.get(plugin, plugin)
            if f"livekit-plugins-{paquet}==" not in exigences:
                manquants.append(f"{plugin} (dans {fichier.name})")
    dire(not manquants,
         "tout plugin importe est epingle" + (f" — MANQUENT : {sorted(set(manquants))}"
                                              if manquants else ""))
    # Et l'inverse : les versions doivent toutes s'accorder, sinon pip fait remonter le noyau
    # tout seul — c'est exactement ce qu'a fait livekit-plugins-deepgram en tirant la 1.7.0.
    versions = set(re.findall(r"^livekit-(?:agents|plugins-[\w-]+)==([\d.]+)", exigences, re.M))
    dire(len(versions) == 1,
         f"une seule version de livekit epinglee partout : {sorted(versions)}")

    # Une variable CSS absente ne leve RIEN : elle rend la valeur initiale. Pour une couleur
    # de fond, c'est « transparent » — donc invisible. C'est exactement ce qui est arrive :
    # var(--accent) n'etait definie nulle part et les barres du micro devenaient invisibles
    # au moment ou elles devaient montrer quelque chose. Six usages, aucun message d'erreur.
    # Une option documentee qui n'agit pas est pire qu'une option absente : on croit avoir
    # regle le probleme et on cherche ailleurs. VOIX_INPUT_DEVICE etait dans le README et lu
    # depuis l'environnement, mais utilise nulle part.
    print("\n=== toute variable VOIX_ documentee est vraiment lue ===")
    lisible = "".join((racine / f.name).read_text(encoding="utf-8")
                      for f in racine.glob("*.py"))
    lisible += (racine.parent / "outils" / "voix.fish").read_text(encoding="utf-8")
    doc = (racine.parent / "README.md").read_text(encoding="utf-8")
    promises = set(re.findall(r"`(VOIX_[A-Z0-9_]+)`", doc))
    mortes = sorted(v for v in promises if v not in lisible)
    dire(not mortes,
         f"{len(promises)} variables documentees, toutes lues par le code"
         + (f" — PROMISES SANS EFFET : {mortes}" if mortes else ""))

    print("\n=== toute variable CSS utilisee est definie ===")
    page = (racine / "tableau.py").read_text(encoding="utf-8")
    definies = set(re.findall(r"(--[\w-]+)\s*:", page))
    utilisees = set(re.findall(r"var\((--[\w-]+)", page))
    orphelines = sorted(utilisees - definies)
    dire(not orphelines,
         f"{len(utilisees)} variables utilisees, toutes definies"
         + (f" — ABSENTES : {orphelines}" if orphelines else ""))

    print("\n=== aucune constante definie deux fois ===")
    racine = Path(__file__).parent
    for fichier in ("config.py", "moteurs_stt.py", "consommation.py"):
        texte = (racine / fichier).read_text(encoding="utf-8")
        noms = re.findall(r"^([A-Z][A-Z0-9_]*)\s*=", texte, re.M)
        noms += re.findall(r"^def ([a-z_][a-z0-9_]*)\(", texte, re.M)
        vus, doubles = set(), []
        for n in noms:
            (doubles.append(n) if n in vus else vus.add(n))
        dire(not doubles, f"{fichier} : {len(noms)} definitions, aucune en double"
                          + (f" — DOUBLONS : {sorted(set(doubles))}" if doubles else ""))

    print("\n=== chaque genre affiche a un filtre ===")
    racine = Path(__file__).parent

    publies = set()
    for fichier in ("agent.py", "worker.py", "quota.py", "tableau.py"):
        texte = (racine / fichier).read_text(encoding="utf-8")
        publies |= set(re.findall(r'(?:publier|_voir)\(\s*"([a-z_]+)"', texte))

    # La relecture d'une session publie elle aussi des lignes de flux, mais en dictionnaires
    # et non par `_voir` : sans cette passe, tout le chemin de reprise echappait au controle.
    # Il n'a tenu que par accident — « toi » et « outil » existent aussi en direct. Un genre
    # qui n'aurait existe qu'au rejeu serait ne invisible, sans qu'aucun test le voie.
    rejeu = (racine / "journal.py").read_text(encoding="utf-8")
    publies |= set(re.findall(r'"genre":\s*"([a-z_]+)"', rejeu))

    page = (racine / "tableau.py").read_text(encoding="utf-8")
    declares = set(re.findall(r'\{\s*g:\s*"([a-z_]+)"', page))
    # Les genres traites avant `ajouter()` ne deviennent jamais une ligne du flux : ils
    # pilotent l'interface au lieu de s'y afficher.
    hors_flux = {
        "config", "modeles", "efforts", "delais", "delai", "travail", "etat", "quota",
        "ecoute", "retenir", "tour_quota", "_histoire",
        "pupitre", "parole_fin", "lecture", "moteurs_stt", "moteur_actif", "transcrit",
        "consommation", "conversations",
        # « vider » est un ORDRE ponctuel, pas une ligne du flux : il efface la page au
        # changement de conversation. Il n'est deliberement pas dans ETATS non plus — le
        # rejouer a la reconnexion effacerait ce qu'on vient de recharger.
        "vider",
        # « jetons » est une MESURE du tour en cours, publiee plusieurs fois par tour et lue
        # par le seul bandeau au-dessus de la barre. En faire des lignes de flux noierait la
        # conversation sous des chiffres, et le bilan de fin de tour dit deja le total. Hors
        # d'ETATS volontairement : un compteur rejoue a la reconnexion afficherait la
        # consommation d'un tour termine comme si elle etait en cours.
        "jetons",
        # « fond » est la LISTE des taches encore en cours a la fin du tour : elle pilote une
        # pastille, pas une ligne. En faire du flux republierait la meme liste a chaque
        # ouverture et fermeture de tache, au milieu de la conversation.
        "fond",
        # « agents » est la LISTE des delegues en cours : meme raison, et un agent qui mene
        # trente actions republierait trente fois la meme liste dans la conversation.
        "agents",
        # « propositions » ne pilote qu'une pastille et une liste servie par HTTP. En faire
        # une ligne de flux serait contradictoire : cette liste existe precisement parce
        # qu'une proposition posee dans le fil ne se lit pas.
        "propositions",
        # « file » est la LISTE de ce qui attend la fin du tour : elle pilote un bandeau
        # au-dessus de la barre, pas une ligne de conversation. En faire du flux
        # republierait la meme liste a chaque ajout, retrait et depart — au milieu de la
        # reponse qu'on est justement en train de lire.
        "file",
        # « ecoutee » dit QUELLES reponses ont ete entendues : elle change l'allure de
        # lignes deja la, elle n'en ajoute aucune. Une ligne par ecoute raconterait dans la
        # conversation ce que le lisere vert dit deja a cote de la reponse.
        "ecoutee",
        # « maj » allume la pastille de version et son bouton : la phrase qui l'annonce
        # dans le flux est un « ordre », publie a cote.
        "maj",
        # « reprise_choix » regle un bouton. Le couper est un geste qu'on vient de faire, et
        # le quota atteint reprise coupee a deja sa ligne (« reprise auto »).
        "reprise_choix",
    }
    attendus = publies - hors_flux
    manquants = sorted(attendus - declares)

    # Le pendant du meme oubli, de l'autre cote : un genre hors-flux qui pilote un morceau
    # DURABLE de l'interface doit figurer dans ETATS, sinon il est evince du deque sur une
    # longue conversation et le morceau reste vide a la reconnexion. C'est exactement ce qui
    # a vide les selecteurs de modele et de delai pendant des semaines.
    durables = {"config", "modeles", "efforts", "delais", "moteurs_stt", "moteur_actif",
                "consommation", "conversations", "micro", "quota", "pupitre", "retenir",
                "travail", "etat", "fond", "agents",
                # Un message mis « a la suite » survit a la reconnexion : le telephone se
                # verrouille pendant un tour de vingt minutes, et au reveil la page doit
                # redire ce qui attend — sinon on le retape, et il part deux fois.
                "file",
                # Une mise a jour demandee attend la fin du tour : meme raison.
                "maj",
                # Evince, le bouton reviendrait a « permise » sur une conversation coupee.
                "reprise_choix"}
    from tableau import ETATS
    oublies = sorted(durables - set(ETATS))
    dire(not oublies,
         "les etats durables survivent a l'eviction du deque"
         + (f" — MANQUENT dans ETATS : {oublies}" if oublies else ""))

    dire(not manquants,
         f"{len(attendus)} genres affiches, tous filtrables"
         + (f" — MANQUENT : {manquants}" if manquants else ""))

    inutiles = sorted(declares - publies)
    dire(not inutiles,
         "aucun filtre pour un genre jamais publie"
         + (f" — EN TROP : {inutiles}" if inutiles else ""))


def le_rejeu_ne_garde_que_ce_qui_se_relit():
    print("\n=== rejeu d'historique ===")
    import journal

    long = "x" * 5000
    faux = [
        {"role": "user", "content": "ma question"},
        {"role": "assistant", "content": [
            {"type": "thinking", "thinking": ""},          # vide sur disque, mesure
            {"type": "text", "text": "voila ce que j'ai fait"},
            {"type": "tool_use", "id": "t1", "name": "Read",
             "input": {"file_path": "/x/config.py"}},
        ]},
        {"role": "user", "content": [
            {"tool_use_id": "t1", "type": "tool_result", "content": long}]},
    ]

    class M:
        def __init__(self, d):
            self.message = d

    import unittest.mock as mock
    with mock.patch("claude_agent_sdk.get_session_messages",
                    return_value=[M(d) for d in faux]):
        evs, ecartes = journal.rejouer_session("sid-factice", "/x")

    genres = [e["genre"] for e in evs]
    dire(genres == ["toi", "texte", "outil", "resultat", "tour"],
         f"tout ce qui a du contenu est rejoue, ligne par ligne : {genres}")
    dire(not any(e["genre"] == "pensee" for e in evs),
         "la reflexion est ecartee : elle est VIDE sur disque (349 blocs, 0 Ko mesures)")

    res = next(e for e in evs if e["genre"] == "resultat")
    dire(len(res["texte"]) <= journal.RESULTAT_MAX + 8,
         f"une sortie d'outil est tronquee : {len(res['texte'])} caracteres")
    dire(res.get("tronque") is True, "et la troncature est signalee")
    dire(res.get("id") == "t1",
         "le resultat garde l'identifiant qui le rattache a son appel")

    outil = next(e for e in evs if e["genre"] == "outil")
    dire(outil.get("id") == "t1" and outil["cible"] == "config.py",
         f"l'appel garde son identifiant et sa cible : {outil}")

    bilan = next(e for e in evs if e["genre"] == "tour")
    dire(bilan["actions"] == 1 and "config.py" in bilan["texte"],
         f"le bilan du tour recapitule quand meme : {bilan['texte']!r}")
    dire(ecartes == 0, "rien d'ecarte par la limite sur un petit historique")

    # plusieurs tours : chacun son bilan, dans l'ordre de lecture
    trois = []
    for i in range(3):
        trois.append({"role": "user", "content": f"question {i}"})
        trois.append({"role": "assistant", "content": [
            {"type": "tool_use", "id": f"a{i}", "name": "Bash",
             "input": {"command": "ls"}},
            {"type": "text", "text": f"reponse {i}"},
        ]})
    with mock.patch("claude_agent_sdk.get_session_messages",
                    return_value=[M(d) for d in trois]):
        evs3, _ = journal.rejouer_session("sid", "/x")
    dire(sum(1 for e in evs3 if e["genre"] == "tour") == 3,
         "trois tours -> trois bilans, pas un seul agrege")
    # Le bilan se glisse AVANT la conclusion du tour. Pose apres, il etait la derniere
    # ligne d'une conversation rouverte : on retrouvait « outil bash monter la version et
    # pousser » la ou on venait chercher la reponse. Un tour se LIT « voila ce que j'ai
    # fait, voila ce que j'en dis ».
    dire([e["genre"] for e in evs3[:4]] == ["toi", "outil", "tour", "texte"],
         f"et l'ordre est celui de la lecture : {[e['genre'] for e in evs3[:4]]}")
    dire(evs3[-1]["genre"] == "texte",
         f"donc le dernier tour finit sur sa reponse ({evs3[-1]['genre']})")



async def la_reprise_dit_sur_quoi_on_retombe():
    """Se rebrancher ne doit pas etre un saut dans le noir.

    Le defaut mesure : une page qui revient recevait l'etat puis l'historique, et rien
    d'autre. Impossible de distinguer « l'agent travaille depuis dix minutes » de « l'agent
    est mort » — les deux rendaient exactement la meme chose, c'est-a-dire du silence. Et sur
    une session ou personne ne parle, ce silence durait des minutes : aucun octet ne traversait
    la socket, donc rien ne disait qu'elle etait encore bonne.
    """
    print("\n=== se rebrancher dit ce qu'on retrouve, et le serveur donne signe de vie ===")
    t = Tableau(port=7893, ouvrir=False, on_commande=lambda *a: None)
    # Le pouls est regle AVANT la connexion : l'ecrivain capte son echeance a chaque tour de
    # boucle, donc le baisser apres coup laisse d'abord passer l'attente d'origine.
    t.POULS = 0.4
    t.publier("toi", texte="refais la barre du bas")
    t.publier("travail", actif=True)
    url = await t.demarrer()
    try:
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(url.replace("http", "ws") + "/flux") as ws:
                vus = {}
                for _ in range(6):
                    m = await asyncio.wait_for(ws.receive(), timeout=2)
                    if m.type is not aiohttp.WSMsgType.TEXT:
                        break
                    d = json.loads(m.data)
                    vus[d.get("genre")] = d
                    if d.get("genre") == "_bonjour":
                        break
                b = vus.get("_bonjour")
                dire(b is not None, "la reprise se termine par un bonjour, pas par du silence")
                if b:
                    dire(b["rejoue"] == 2, f"il dit combien de lignes sont rejouees ({b.get('rejoue')})")
                    dire(b["travail"] is True, "et qu'un tour est en cours")
                    dire(b["pret"] is True, "et que l'agent a branche ses commandes")
                    dire(b["clients"] == 1, f"et combien de pages sont branchees ({b.get('clients')})")

                # Le pouls : la meme information, mais repetee, et c'est ce qui tient la
                # liaison ouverte sur une session ou rien ne se passe.
                pouls = None
                for _ in range(4):
                    m = await asyncio.wait_for(ws.receive(), timeout=3)
                    if m.type is not aiohttp.WSMsgType.TEXT:
                        break
                    d = json.loads(m.data)
                    if d.get("genre") == "_pouls":
                        pouls = d
                        break
                dire(pouls is not None, "le serveur donne signe de vie sans qu'il se passe rien")
                if pouls:
                    dire(pouls["evenements"] == t._n,
                         f"et le pouls porte l'etat courant ({pouls.get('evenements')} evenements)")

                # La sonde. Une socket tuee par un systeme mobile reste « ouverte » cote
                # navigateur : `readyState` ment, et tout ce qu'on y ecrit part dans le vide.
                # Seule une REPONSE prouve la liaison — d'ou cette commande, qui n'en est pas
                # une : elle ne fait rien, elle repond.
                appelees = []
                t.on_commande = lambda nom, d: appelees.append(nom)
                await ws.send_str(json.dumps({"cmd": "ping"}))
                reponse = None
                for _ in range(5):
                    m = await asyncio.wait_for(ws.receive(), timeout=3)
                    if m.type is not aiohttp.WSMsgType.TEXT:
                        break
                    d = json.loads(m.data)
                    if d.get("genre") == "_pouls":
                        reponse = d
                        break
                dire(reponse is not None, "une sonde obtient une reponse, donc la liaison est prouvee")
                dire(appelees == [], "et elle ne traverse pas le gestionnaire de commandes")
                if reponse:
                    dire("etat" in reponse, "la reponse porte l'etat de l'agent, pas seulement un accuse")
    finally:
        await t.arreter()


async def le_serveur_ecoute_pendant_qu_il_rejoue():
    """La reconnexion sans fin, prise a sa racine.

    Le rejeu d'une longue conversation precedait la boucle de lecture : tant qu'il durait,
    le serveur n'entendait RIEN. Or une page qui revient de veille sonde la liaison aussitot
    et jette la socket si la sonde reste 2,5 s sans reponse. Sur une conversation de
    plusieurs milliers de lignes, le rejeu depasse ce delai : la page jetait une socket
    saine, en ouvrait une autre, qui relancait un rejeu complet, qu'elle jetait encore. Plus
    la conversation etait longue, plus la boucle etait certaine de ne jamais converger.
    """
    print("\n=== une sonde obtient sa reponse meme pendant le rejeu d'une longue conversation ===")
    t = Tableau(port=7903, ouvrir=False, on_commande=None)
    # Volumineux a dessein : c'est la LONGUEUR du rejeu qui cree la fenetre pendant laquelle
    # le serveur etait sourd. Une poignee de lignes se rejoue plus vite qu'un aller-retour et
    # ne prouverait rien.
    for i in range(3000):
        t.publier("texte", texte=f"ligne {i} " + "x" * 6000)
    url = await t.demarrer()
    try:
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(url.replace("http", "ws") + "/flux") as ws:
                # Sans attendre une seule trame du rejeu : c'est exactement ce que fait une
                # page qui revient de veille.
                await ws.send_str(json.dumps({"cmd": "ping"}))
                vu_bonjour = False
                pouls_avant_la_fin = False
                pouls = None
                debut = time.monotonic()
                while time.monotonic() - debut < 10:
                    m = await asyncio.wait_for(ws.receive(), timeout=5)
                    if m.type is not aiohttp.WSMsgType.TEXT:
                        break
                    d = json.loads(m.data)
                    if d.get("genre") == "_bonjour":
                        vu_bonjour = True
                    elif d.get("genre") == "_pouls":
                        pouls = d
                        pouls_avant_la_fin = pouls_avant_la_fin or not vu_bonjour
                    if vu_bonjour and pouls:
                        break
                dire(vu_bonjour, "le rejeu va jusqu'au bout et dit son mot de la fin")
                dire(pouls is not None,
                     "et la sonde envoyee pendant le rejeu obtient sa reponse : la page "
                     "n'a aucune raison de jeter la socket")
                dire(pouls_avant_la_fin,
                     "la reponse arrive PENDANT le rejeu, pas apres — sinon la page a deja "
                     "conclu que la liaison etait morte et rouvert une socket")
                dire(not ws.closed, "la liaison tient — pas de fermeture 1006 opaque")
    finally:
        await t.arreter()


async def un_long_message_arrive_entier():
    """Coller une trace d'erreur entiere, et qu'elle parte TELLE QUELLE.

    Le champ de saisie portait `maxlength="4000"` : au-dela, le navigateur refusait les
    caracteres sans rien dire — pas de message, pas de compteur, le texte colle arrivait
    simplement ampute. Trois bornes se cachaient derriere, et il fallait les lever toutes :
    le champ, le tampon de « relis », et la taille des trames de la WebSocket.

    Celle-ci est la pire des trois : aiohttp ne rend pas une erreur sur une trame trop
    grosse, il FERME la socket. L'envoi aurait coupe la liaison, et la page n'aurait vu
    qu'une reconnexion — rien qui dise que le message n'est jamais parti.
    """
    print("\n=== un long message arrive entier ===")
    recus = []

    async def commande(nom, donnees):
        recus.append(donnees.get("texte"))

    # 250 000 caracteres : une vraie sortie de test, ou un fichier colle. Au-dessus de
    # l'ancienne borne du champ, au-dessus de l'ancien tampon de relecture.
    long = "ligne de trace numero %d\n" % 0 + ("x" * 250_000)
    t = Tableau(port=7899, ouvrir=False, on_commande=commande)
    url = await t.demarrer()
    try:
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(url.replace("http", "ws") + "/flux") as ws:
                await ws.receive()
                await ws.send_str(json.dumps(
                    {"cmd": "texte", "texte": long, "jeton": "j-long"}))
                await asyncio.sleep(0.4)
                # La preuve que la socket a SURVECU : un message court derriere, qui doit
                # arriver. `ws.closed` ne suffit pas — le client ne bascule qu'a la trame de
                # fermeture, donc il repond encore « ouverte » alors que rien ne passe plus.
                # Sous except : une socket deja fermee fait LEVER l'envoi, et un traceback
                # dit « rouge » sans dire quoi. On veut la phrase, pas la pile.
                try:
                    await ws.send_str(json.dumps(
                        {"cmd": "texte", "texte": "et apres ?", "jeton": "j-apres"}))
                    await asyncio.sleep(0.3)
                except Exception as e:
                    recus.append(f"liaison perdue : {type(e).__name__}")
        dire(recus[-1:] == ["et apres ?"],
             "la liaison tient : une trame longue ne ferme pas la socket")
        dire(recus[:1] == [long],
             f"et le message arrive ENTIER, pas tronque ({len(recus[0]) if recus else 0} "
             f"caracteres sur {len(long)})")
    finally:
        await t.arreter()

    # Le tampon de « relis » ne doit pas devenir la nouvelle borne : relire une question
    # coupee au milieu d'un mot est pire que de ne pas la relire.
    t = Tableau(port=7899, ouvrir=False)
    try:
        t.publier("toi", texte=long)
        garde = t.dernier_echange["question"]
        dire(len(garde) == len(long),
             f"le tampon de relecture garde la question entiere ({len(garde)})")
    finally:
        pass


async def l_etat_dit_sur_quel_code_l_agent_tourne():
    """Un agent charge son code au demarrage et ne le relira jamais : une session ouverte
    depuis deux jours tourne sur le code d'il y a deux jours, et rien dehors ne le disait.

    Le champ existait — il voyageait dans le pouls, c'est-a-dire uniquement vers les pages
    deja ouvertes. Le tableau de bord, lui, ne lit que /etat.json : il ne pouvait pas
    savoir laquelle des neuf conversations est en retard, donc il offrait « remettre sur
    le code ecrit » aux neuf. Un bouton toujours offert ne dit plus rien.
    """
    print("\n=== /etat.json dit sur quelle version du code cette conversation tourne ===")
    t = Tableau(port=7896, ouvrir=False)
    url = await t.demarrer()
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(url + "/etat.json") as r:
                d = json.loads(await r.text())
    finally:
        await t.arreter()
    code = d.get("deploiement")
    dire(isinstance(code, dict), f"/etat.json porte « deploiement » : {code!r}")
    if isinstance(code, dict):
        dire(set(("version", "retard", "a_jour")) <= set(code),
             f"avec de quoi trancher sans rien recalculer dehors : {sorted(code)}")
        dire(isinstance(code.get("a_jour"), bool) and isinstance(code.get("retard"), int),
             "« a_jour » est un booleen et « retard » un nombre de commits — "
             "ce qui regarde du dehors n'a rien a interpreter")


async def un_tableau_d_essai_ne_vole_pas_le_fichier_de_port():
    """Mesure du 23 decembre 2026 : deux conversations ouvertes, leurs fichiers de port
    menaient a 7903 et 7998 — les ports de CETTE suite, lancee depuis ces conversations."""
    print("\n=== un test lance depuis une conversation ne vole pas son fichier de port ===")
    with tempfile.TemporaryDirectory() as bac:
        fichier = Path(bac) / "claude-talk-essai.port"
        avant = {c: os.environ.pop(c, None) for c in ("VOIX_UI_PORT", "VOIX_UI_PORTFILE")}
        try:
            os.environ["VOIX_UI_PORTFILE"] = str(fichier)
            for port, attendu, quoi in (
                    ("7810", "7810\n", "le port de la conversation reste celui de son agent"),
                    ("7904", "7904\n", "l'agent a qui est le fichier, lui, y ecrit le sien")):
                fichier.write_text("7810\n", encoding="utf-8")
                os.environ["VOIX_UI_PORT"] = port
                t = Tableau(port=7904, ouvrir=False, on_commande=None)
                await t.demarrer()
                await t.arreter()
                dire(fichier.read_text(encoding="utf-8") == attendu, quoi)
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
            import tests
            env = tests.environnement(bac)
            dire("VOIX_UI_PORT" not in env and "VOIX_UI_PORTFILE" not in env,
                 "et la commande unique ne transmet ni l'un ni l'autre aux suites")
            dire(env["VOIX_ATTENTE"] == bac,
                 "les files d'essai vont dans un bac, pas dans une vraie conversation")
            dire(all(env[c].startswith(bac) for c in ("VOIX_REPRISE", "VOIX_REGLAGES"))
                 and "VOIX_REPRISE_AUTO" not in env,
                 "et mes vrais réglages ne décident pas du résultat d'un essai")
        finally:
            for c, v in avant.items():
                os.environ.pop(c, None)
                if v is not None:
                    os.environ[c] = v


def une_suite_ne_parle_jamais_dans_ma_conversation():
    """23 decembre 2026 : « Compte les fichiers Python… » et trois autres consignes d'essai
    affichees sous « toi » dans la conversation ouverte, envoyees au vrai Claude."""
    print("\n=== une suite de tests ne parle jamais dans ma conversation ===")
    import subprocess
    racine = Path(__file__).resolve().parent
    sys.path.insert(0, str(racine.parent))
    import tests
    avant = os.environ.get("VOIX_REPRENDRE")
    os.environ["VOIX_REPRENDRE"] = "ma-conversation"
    try:
        env = tests.environnement("/tmp")
        herite = {**os.environ}
        herite.pop("VOIX_NOUVELLE", None)
        dire("VOIX_REPRENDRE" not in env and env.get("VOIX_NOUVELLE") == "1",
             "la commande unique ouvre toujours une conversation neuve")
        # Les deux qui parlent au vrai Claude se lancent aussi a la main, sans tests.py.
        for suite in ("test_boucle", "test_noyau"):
            r = subprocess.run(
                [sys.executable, "-c", f"import {suite}; from worker import Worker; "
                 "print('REPRIS', Worker()._a_reprendre())"],
                cwd=racine, env=herite, capture_output=True, text=True, timeout=60)
            dire("REPRIS None" in r.stdout,
                 f"{suite} lancee a la main n'ecrit pas dans ma conversation "
                 f"({(r.stdout or r.stderr).strip()[-120:]})")
    finally:
        os.environ.pop("VOIX_REPRENDRE", None)
        if avant is not None:
            os.environ["VOIX_REPRENDRE"] = avant


async def principal():
    logging.disable(logging.CRITICAL)  # le traceback attendu n'a pas a polluer la sortie
    une_suite_ne_parle_jamais_dans_ma_conversation()
    await une_commande_qui_leve_ne_tue_pas_la_socket()
    await une_commande_avant_l_agent_attend()
    await la_reprise_dit_sur_quoi_on_retombe()
    await un_message_en_echec_est_nomme()
    await un_message_renvoye_n_arrive_qu_une_fois()
    couper_le_micro_ne_depend_plus_de_l_activite()
    await une_dictee_retenue_ne_sort_pas_dans_le_flux()
    await la_retenue_d_un_tour_ne_vaut_que_pour_lui()
    await la_retenue_pendant_le_travail()
    le_plafond_suit_le_plancher()
    await l_etat_survit_a_l_eviction()
    await l_etat_se_lit_sans_page()
    await l_etat_dit_sur_quel_code_l_agent_tourne()
    le_resume_du_fond_tient_dans_une_sonde()
    les_cles_du_fond_ne_mentent_jamais_par_omission()
    await le_pouls_porte_les_cles_du_fond()
    await le_fond_se_lit_sans_page()
    await une_image_arrive_par_son_chemin()
    un_moteur_sans_direct_est_annonce()
    tout_genre_affiche_a_un_filtre()
    le_rejeu_ne_garde_que_ce_qui_se_relit()
    await le_dernier_echange_survit_a_tout()
    await un_long_message_arrive_entier()
    await le_serveur_ecoute_pendant_qu_il_rejoue()
    await un_tableau_d_essai_ne_vole_pas_le_fichier_de_port()
    print(f"\n{'TOUT VERT' if ok else 'DES ECHECS'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(principal()))
