#!/usr/bin/env python3
"""Une proposition faite un jour ne se perd pas dans le flux.

Le symptôme, dit tel quel : « le dev est fini, je ne regarde pas le message de réponse, et
je renvoie un message pour une nouvelle chose ». Ce qui se perd là n'est jamais quelconque :
c'est la partie qui PROPOSE la suite. Elle s'écrit une fois, à la fin, au moment précis où
l'attention est déjà sur le sujet suivant — et le message d'après l'enterre.

Ce que ce fichier protège, dans l'ordre où ça casse :

1. **Ce qui propose est reconnu, ce qui raconte ne l'est pas.** Une liste qui se remplit de
   phrases au hasard se ferme au bout de trois jours et ne se rouvre plus.
2. **Une proposition a un ÉTAT.** C'est toute la différence avec le flux : ouverte, faite,
   écartée. Sans état, rien ne distingue une proposition traitée d'une jamais lue.
3. **Elle ne s'empile pas.** La même phrase répétée dans trois bilans fait une entrée.
4. **Elle se solde quand on la demande**, y compris des jours plus tard et depuis une autre
   conversation — sinon la liste ne décroît jamais, et une liste qui ne décroît pas ment.
5. **Le serveur la rend et la tranche**, parce que la page doit pouvoir la demander à
   l'ouverture : la liste survit aux conversations, le flux non.
"""

import asyncio
import json
import os
import sys
import time
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import aiohttp

import config
import journal
import propositions
from tableau import Tableau

ok = True


def dire(bon, texte):
    global ok
    ok = ok and bon
    print(f"  {'OK  ' if bon else 'ECHEC'} {texte}")


# --- TU : ce qu'un tour vient de FAIRE cesse d'attendre ---------------------------------
def un_compte_rendu_dit_ce_qu_il_a_fait():
    print("\n=== on reconnaît une chose annoncée comme faite, pas une chose proposée ===")
    rendu = ("J'ai corrigé le compteur d'ouverture du tableau.\n"
             "Il faudrait maintenant dater les mesures du carnet.\n"
             "*77 action(s) : lancé 3, terminé 70*\n"
             "Le relais de notifications est désormais branché sur Palier.")
    dites = propositions.accomplies(rendu)
    dire(any("compteur d'ouverture" in p for p in dites),
         "« j'ai corrigé … » est un accompli")
    dire(any("relais de notifications" in p for p in dites),
         "« est désormais branché » aussi : ce n'est pas toujours « j'ai »")
    dire(all("faudrait" not in p for p in dites),
         "« il faudrait » ne l'est pas — c'est l'inverse exact, et un motif large "
         "fermerait la proposition qu'on vient d'écrire")
    dire(all("action(s)" not in p for p in dites),
         "la ligne de bilan des tâches de fond est écartée : elle porte des verbes "
         "d'accompli par construction et ne parle d'aucune proposition")

    # Le défaut du premier jet : une liste blanche de verbes. « borner » n'y était pas,
    # donc la ligne survivait au chantier qui venait de la faire. On part de la FORME.
    dire(propositions.accomplies("J'ai borné l'attente de la liaison à trois secondes."),
         "un verbe qu'aucune liste n'avait prévu est reconnu quand même : une liste de "
         "verbes a toujours un verbe de retard, et c'est celui du chantier du jour")
    dire(propositions.accomplies("On a branché la veille sur le carnet."),
         "« on a … » compte autant que « j'ai … »")

    # Et ce qui, sous la même forme, ne dit rien d'une action.
    for faux in ("J'ai proposé de borner l'attente de la liaison.",
                 "J'ai pensé à colorer les propositions du flux.",
                 "J'ai vu que l'attente n'était pas bornée.",
                 "J'ai voulu borner l'attente."):
        dire(not propositions.accomplies(faux),
             f"« {faux[:28]}… » n'est pas un accompli : une intention ou un constat "
             "fermerait la proposition à l'instant où on la pose")


def une_ligne_d_un_seul_mot_ne_se_ferme_pas_toute_seule():
    print("\n=== une proposition trop courte ne se ferme pas sur une coïncidence ===")
    # Mesuré sur le registre réel : « Dis-moi si j'y vais. » n'a qu'un mot significatif,
    # donc le moindre compte rendu qui le prononce la recouvre à cent pour cent.
    courte = {"texte": "Dis-moi si j'y vais."}
    longue = {"texte": "Borner l'attente de la liaison à trois secondes."}
    phrases = [propositions._mots("J'ai borné l'attente de la liaison à trois secondes, "
                                  "et je vais pousser.")]
    dire(propositions._recouvrement(courte, phrases) == 0.0,
         "une ligne d'un seul mot ne se ferme pas : elle se trie d'un doigt, et une "
         "fermeture à tort, elle, disparaît sans bruit")
    dire(propositions._recouvrement(longue, phrases) >= propositions.SEUIL_ACCOMPLI,
         "celle qui porte vraiment des mots, oui")


def ce_que_le_tour_a_fait_quitte_la_liste():
    print("\n=== une proposition faite en passant ne reste pas à l'écran ===")
    with tempfile.TemporaryDirectory() as d:
        ancien = propositions.FICHIER
        propositions.FICHIER = Path(d) / "propositions.json"
        try:
            propositions.enregistrer(
                ["Il faudrait borner l'attente de la liaison à trois secondes."],
                projet="claude-talk", session="ici")
            propositions.enregistrer(
                ["On pourrait colorer les propositions dans le flux."],
                projet="claude-talk", session="ici")
            fermees, candidates = propositions.solder_accomplies(
                "J'ai borné l'attente de la liaison à trois secondes, et poussé.",
                projet="claude-talk")
            dire(len(fermees) == 1 and "liaison" in fermees[0],
                 "celle que le tour vient de faire est fermée sans qu'on ait rien "
                 "demandé : c'est le cas normal d'un chantier")
            dire(propositions.compter() == 1,
                 "et elle sort de la liste — une liste qui ne décroît pas ment")
            dire(any(p["etat"] == "faite" for p in propositions.tranchees()),
                 "fermée veut dire FAITE, pas effacée : elle se relit sous « déjà "
                 "tranché », avec son texte")
            dire(not candidates,
                 "l'autre n'est même pas soumise à l'arbitre : rien dans le compte "
                 "rendu ne lui ressemble, donc rien à payer")
        finally:
            propositions.FICHIER = ancien


def on_ne_ferme_pas_la_proposition_du_projet_d_a_cote():
    print("\n=== un compte rendu ne parle jamais du dépôt d'à côté ===")
    with tempfile.TemporaryDirectory() as d:
        ancien = propositions.FICHIER
        propositions.FICHIER = Path(d) / "propositions.json"
        try:
            propositions.enregistrer(
                ["Il faudrait borner l'attente de la liaison à trois secondes."],
                projet="insnap", session="ailleurs")
            fermees, candidates = propositions.solder_accomplies(
                "J'ai borné l'attente de la liaison à trois secondes.",
                projet="claude-talk")
            dire(not fermees and not candidates,
                 "les mots se recouvrent, et pourtant rien ne bouge : fermer la ligne "
                 "d'un autre projet serait exactement la fermeture à tort qu'on refuse")
            dire(propositions.compter() == 1, "elle attend toujours, chez elle")
        finally:
            propositions.FICHIER = ancien


def un_tour_qui_ne_fait_rien_ne_ferme_rien():
    print("\n=== on penche vers GARDER, parce qu'une ligne fermée à tort disparaît ===")
    with tempfile.TemporaryDirectory() as d:
        ancien = propositions.FICHIER
        propositions.FICHIER = Path(d) / "propositions.json"
        try:
            propositions.enregistrer(
                ["Il faudrait borner l'attente de la liaison à trois secondes."],
                projet="claude-talk", session="ici")
            fermees, candidates = propositions.solder_accomplies(
                "Il reste à borner l'attente de la liaison à trois secondes ; "
                "dis-moi si je m'y mets.", projet="claude-talk")
            dire(not fermees,
                 "un tour qui REPROPOSE la chose ne la ferme pas, même mot pour mot")
            dire(propositions.compter() == 1, "elle attend encore")
        finally:
            propositions.FICHIER = ancien


def l_arbitre_lit_les_verdicts_par_leur_numero():
    print("\n=== le numéro est le seul lien entre un verdict et sa proposition ===")
    import porte_parole as PP
    dire(PP.verdicts_de("1. faite\n2. non\n3. faite", 3) == [True, False, True],
         "trois verdicts lus dans l'ordre")
    dire(PP.verdicts_de("Voici mon avis :\n1. non\n2. faite", 2) == [False, True],
         "une ligne de préambule ne décale rien : on lit les numéros, pas l'ordre "
         "d'arrivée")
    dire(PP.verdicts_de("1. faite", 3) == [],
         "et un compte qui ne tombe pas juste ne rend RIEN : réattribuer à la louche "
         "fermerait une proposition sur le travail d'une autre")
    dire(PP.verdicts_de("1. non — le compte rendu ne fait qu'y toucher", 1) == [False],
         "un verdict commenté se lit quand même")


# --- TI : l'agent solde, et fait trancher ce qu'il ne sait pas ---------------------------
def l_agent_ferme_ce_que_son_tour_vient_de_faire():
    print("\n=== l'agent solde ses accomplies, et fait arbitrer le reste ===")
    source = (Path(__file__).parent / "agent.py").read_text(encoding="utf-8")
    debut = source.index("async def _debrief")
    corps = source[debut:source.index("def _noter_propositions", debut)]
    dire(corps.index("_solder_accomplies") < corps.index("_noter_propositions"),
         "le solde passe AVANT l'enregistrement des neuves : un compte rendu propose "
         "et accomplit dans le même texte, et l'ordre inverse fermerait une ligne que "
         "le tour vient d'ouvrir")

    import agent as A

    class AgentMinimal:
        class conv:
            projet = "claude-talk"
        _dernier_debrief = None

        def __init__(self):
            self.vus = []
            self.arbitres = []

        def _voir(self, genre, **d):
            self.vus.append((genre, d))

        _solder_accomplies = A.Voix._solder_accomplies

        # Doublé : le vrai lance un appel de modèle, et aucune suite par défaut ne dépense
        # d'argent. Ce qu'on vérifie est qu'il est DEMANDÉ, avec les bonnes lignes.
        def _arbitrer_plus_tard(self, candidates, reponse=""):
            self.arbitres.append(([p["texte"] for p in candidates], reponse))

    with tempfile.TemporaryDirectory() as d:
        ancien = propositions.FICHIER
        propositions.FICHIER = Path(d) / "propositions.json"
        try:
            propositions.enregistrer(
                ["Il faudrait borner l'attente de la liaison à trois secondes."],
                projet="claude-talk", session="ici")
            a = AgentMinimal()
            a._solder_accomplies("J'ai borné l'attente de la liaison à trois secondes.")
            dire(propositions.compter() == 0, "la ligne est fermée par le tour lui-même")
            dire(any(g == "propositions" and v.get("faites") for g, v in a.vus),
                 "la page l'apprend tout de suite : la ligne disparaît sans recharger")
            dire(a.arbitres and not a.arbitres[0][0],
                 "et aucun arbitrage n'est demandé quand le crible a tranché seul")

            # Hors boucle, et sur un registre illisible : on ne perd jamais une réponse
            # pour une liste de bonnes idées.
            propositions.FICHIER.write_text("{ pas du json", encoding="utf-8")
            a._solder_accomplies("J'ai tout corrigé.")
            dire(True, "un registre illisible ne fait pas tomber le tour")
        finally:
            propositions.FICHIER = ancien


async def l_arbitre_ferme_ce_qu_il_reconnait_et_garde_le_reste():
    print("\n=== ce que le crible ne sait pas trancher, un modèle le tranche ===")
    import agent as A

    class AgentMinimal:
        def __init__(self, verdicts):
            self.vus = []
            self.verdicts = verdicts

        def _voir(self, genre, **d):
            self.vus.append((genre, d))

        _arbitrer = A.Voix._arbitrer

    with tempfile.TemporaryDirectory() as d:
        ancien = propositions.FICHIER
        propositions.FICHIER = Path(d) / "propositions.json"
        ancien_pp = sys.modules.get("porte_parole")
        try:
            propositions.enregistrer(["Il faudrait borner l'attente de la liaison.",
                                      "On pourrait colorer les propositions du flux."],
                                     projet="claude-talk", session="ici")
            candidates = propositions.ouvertes()

            import types
            faux = types.ModuleType("porte_parole")
            vues = []

            async def solder(reponse, textes):
                vues.append((reponse, list(textes)))
                # Une faite, une non : c'est le cas qui prouve que le verdict suit SA ligne.
                return ["liaison" in t for t in textes]

            faux.solder = solder
            sys.modules["porte_parole"] = faux

            a = AgentMinimal(None)
            await a._arbitrer(candidates, "J'ai réglé le délai de liaison.")
            restantes = [p["texte"] for p in propositions.ouvertes()]
            dire(len(restantes) == 1 and "colorer" in restantes[0],
                 "le « faite » ferme SA ligne, et le « non » laisse l'autre en place")
            dire(vues and "délai de liaison" in vues[0][0],
                 "l'arbitre voit le compte rendu : une ligne jugée hors de son "
                 "paragraphe ne peut rien dire de ce qui vient d'être fait")

            # Le modèle muet : on ne ferme rien. C'est le repli d'avant, et il est honnête.
            async def muet(reponse, textes):
                return []

            faux.solder = muet
            await a._arbitrer(propositions.ouvertes(), "J'ai coloré le flux.")
            dire(propositions.compter() == 1,
                 "un arbitre muet ne ferme rien : sans verdict, la ligne reste sous "
                 "les yeux plutôt que de disparaître sans bruit")
        finally:
            propositions.FICHIER = ancien
            if ancien_pp is not None:
                sys.modules["porte_parole"] = ancien_pp
            else:
                sys.modules.pop("porte_parole", None)


# --- TF : je propose, c'est fait, et la carte cesse de me le proposer --------------------
async def une_feature_developpee_disparait_de_la_liste():
    print("\n=== je propose, c'est développé, et la liste cesse de me le proposer ===")
    import agent as A

    class AgentMinimal:
        class conv:
            projet = "claude-talk"
        _dernier_debrief = None

        def __init__(self):
            self.vus = []

        def _voir(self, genre, **d):
            self.vus.append((genre, d))

        _solder_accomplies = A.Voix._solder_accomplies

        def _arbitrer_plus_tard(self, candidates, reponse=""):
            pass

        def _session_des_propositions(self):
            return "ici"

        _noter_propositions = A.Voix._noter_propositions

        def _ficher_plus_tard(self, neuves, reponse=""):
            pass

    with tempfile.TemporaryDirectory() as d:
        ancien = propositions.FICHIER
        propositions.FICHIER = Path(d) / "propositions.json"
        t = Tableau(port=7896, ouvrir=False)
        url = await t.demarrer()
        try:
            t.etat["session"] = json.dumps({"id": "ici", "titre": "la courante"})
            a = AgentMinimal()
            # Le tour qui PROPOSE.
            a._solder_accomplies("Il faudrait borner l'attente de la liaison à trois "
                                 "secondes : aujourd'hui elle tourne sans fin.")
            a._noter_propositions("Il faudrait borner l'attente de la liaison à trois "
                                  "secondes : aujourd'hui elle tourne sans fin.")
            async with aiohttp.ClientSession() as http:
                async with http.get(f"{url}/propositions.json") as r:
                    liste = (await r.json())["liste"]
                dire(len(liste) == 1 and "liaison" in liste[0]["texte"],
                     "elle attend, et la page la voit")

                # Le tour qui la FAIT, sans que personne ne l'ait redemandée.
                a._solder_accomplies(
                    "J'ai borné l'attente de la liaison à trois secondes ; "
                    "au-delà, la page le dit au lieu de tourner.")
                async with http.get(f"{url}/propositions.json") as r:
                    rendu = await r.json()
                dire(not rendu["liste"],
                     "au tour d'après elle a disparu : c'est tout le défaut — « la "
                     "feature est dev, et la question continue d'exister dans socle »")
                dire(any(p["etat"] == "faite" for p in rendu.get("traitees", [])),
                     "et elle se relit sous « déjà tranché », faite : rien ne se perd")
        finally:
            await t.arreter()
            propositions.FICHIER = ancien


# --- TU : ce qui propose, et ce qui n'en est pas -----------------------------------------
def on_reconnait_ce_qui_propose():
    print("\n=== une phrase qui propose est repérée là où elle est écrite ===")
    fin = """C'est fait, 2478 vertes.

Ce qui reste, et que je n'ai pas traité : 94 conversations sur 536 n'ont pas de ligne `_fin`.

Il faudrait un filet côté tableau de bord pour les rattraper.
"""
    trouve = propositions.extraire(fin)
    dire(len(trouve) == 2, f"les deux propositions de ce bilan, et elles seules ({len(trouve)})")
    dire(any("_fin" in p for p in trouve),
         "le code en ligne est GARDÉ : « pas de ligne _fin » sans son objet ne veut plus rien dire")

    # Le défaut de départ : elle est au MILIEU, pas à la fin. C'est l'inverse d'une question,
    # qui engage la suite et se tient donc en dernier.
    milieu = ("J'ai corrigé le micro.\n\nOn pourrait aussi borner l'attente de la liaison, "
              "pendant qu'on y est.\n\nLa suite complète passe.")
    dire(propositions.extraire(milieu) == ["On pourrait aussi borner l'attente de la liaison, "
                                           "pendant qu'on y est."],
         "une proposition au milieu du message est vue — c'est là qu'on ne la lit jamais")

    print("\n=== et un compte rendu ordinaire n'en produit aucune ===")
    for texte in ["C'est fait. Le build passe, 1342 vertes.",
                  "Il aurait fallu le voir plus tôt, mais c'est corrigé.",
                  "J'ai mis en place ce que tu avais demandé.",
                  "Le test tombait parce qu'une ligne masquée mesure zéro pixel."]:
        dire(propositions.extraire(texte) == [], f"rien à retenir dans « {texte[:46]}… »")

    print("\n=== ni un bout de phrase, ni un paragraphe entier ===")
    dire(propositions.extraire("À faire ensuite.") == [],
         "trop court pour vouloir dire quelque chose hors de son message")
    long = "Il faudrait " + "x" * (propositions.MAXI + 40)
    dire(propositions.extraire(long) == [],
         "trop long pour une liste qu'on balaie du pouce")
    beaucoup = "\n".join(f"- Il faudrait corriger le point numéro {i} du rapport." for i in range(9))
    dire(len(propositions.extraire(beaucoup)) == propositions.PAR_TOUR,
         f"un bilan bavard ne verse pas neuf lignes d'un coup ({propositions.PAR_TOUR} au plus)")

    print("\n=== le code n'est pas une proposition ===")
    dans_bloc = "Voilà :\n\n```python\n# il faudrait passer par là un jour\nx = 1\n```\n"
    dire(propositions.extraire(dans_bloc) == [],
         "un commentaire DANS un bloc de code ne propose rien à personne")


# --- TU : le registre --------------------------------------------------------------------
def une_proposition_a_un_etat():
    print("\n=== elle est retenue, elle ne s'empile pas, elle se tranche ===")
    with tempfile.TemporaryDirectory() as d:
        ancien = propositions.FICHIER
        propositions.FICHIER = Path(d) / "propositions.json"
        try:
            neuves = propositions.enregistrer(["Il faudrait borner l'attente de la liaison."],
                                              projet="claude-talk", session="sess-1")
            dire(len(neuves) == 1 and propositions.compter() == 1, "une proposition, une entrée")

            encore = propositions.enregistrer(["Il faudrait   borner l'attente de la LIAISON !"])
            dire(encore == [] and propositions.compter() == 1,
                 "la même phrase, reformulée à la ponctuation près, ne fait pas un doublon")

            cle = propositions.ouvertes()[0]["cle"]
            dire(propositions.marquer(cle, "ecartee"), "elle s'écarte")
            dire(propositions.compter() == 0, "et elle quitte la liste des ouvertes")

            # Le piège qui ferait fermer la liste pour de bon : une proposition écartée qui
            # revient parce que le bilan du tour suivant l'a répétée.
            propositions.enregistrer(["Il faudrait borner l'attente de la liaison."])
            dire(propositions.compter() == 0,
                 "écartée, elle ne revient pas quand la réponse suivante la répète")

            dire(not propositions.marquer("inconnue", "faite"),
                 "trancher une clé qui n'existe pas ne crée rien")

            propositions.FICHIER.write_text("{ ceci n'est pas du JSON", encoding="utf-8")
            dire(propositions.ouvertes() == [],
                 "un fichier illisible rend une liste vide, il ne fait pas tomber la session")
        finally:
            propositions.FICHIER = ancien


def ce_qui_est_tranche_reste_consultable():
    print("\n=== trancher n'efface pas : ce qui est fait ou écarté reste relisible ===")
    with tempfile.TemporaryDirectory() as d:
        ancien = propositions.FICHIER
        propositions.FICHIER = Path(d) / "propositions.json"
        try:
            dire(propositions.tranchees() == [],
                 "rien de tranché, rien à montrer — pas une erreur, une liste vide")

            propositions.enregistrer(["Il faudrait borner l'attente de la liaison."],
                                     projet="claude-talk")
            propositions.enregistrer(["On pourrait colorer les propositions dans le flux."],
                                     projet="insnap")
            a, b = [p["cle"] for p in propositions.ouvertes()]
            propositions.marquer(a, "ecartee")
            time.sleep(0.01)          # deux dates distinctes, sinon l'ordre ne veut rien dire
            propositions.marquer(b, "faite")

            faits = propositions.tranchees()
            dire(len(faits) == 2, f"les deux tranchées sont là → {len(faits)}")
            # Écarter prend un dixième de seconde et se regrette la minute d'après. Sans
            # cette liste, le TEXTE de la proposition n'existe plus nulle part : il faut
            # retrouver la conversation d'origine pour le relire.
            dire(faits[0]["cle"] == b,
                 "la plus récemment tranchée d'abord : c'est celle qu'on vient de rater")
            dire(all(p.get("texte") for p in faits),
                 "avec leur texte entier — c'est tout ce qui permet d'y revenir")
            dire({p["etat"] for p in faits} == {"faite", "ecartee"},
                 "et leur sort, pour distinguer « c'est fait » de « j'ai dit non »")

            dire(propositions.compter() == 0 and len(propositions.tranchees()) == 2,
                 "les deux listes ne se mélangent pas : ce qui attend n'est pas ce qui est fait")

            # La porte du retour : remettre en attente ce qu'on a tranché trop vite.
            propositions.marquer(b, "ouverte")
            dire(propositions.compter() == 1 and len(propositions.tranchees()) == 1,
                 "remise en attente, elle repasse dans la liste qui attend")

            dire(len(propositions.tranchees(limite=0)) == 0,
                 "la liste se borne : elle informe, elle ne devient pas une archive")
        finally:
            propositions.FICHIER = ancien


def demander_une_proposition_la_solde():
    print("\n=== « mets ça en place » la sort de la liste, même trois jours plus tard ===")
    with tempfile.TemporaryDirectory() as d:
        ancien = propositions.FICHIER
        propositions.FICHIER = Path(d) / "propositions.json"
        try:
            propositions.enregistrer([
                "Il faudrait un filet côté tableau pour les conversations sans ligne de fin.",
                "On pourrait colorer les propositions dans le flux de la page.",
            ])
            faites = propositions.resoudre(
                "Mets en place cette proposition : « On pourrait colorer les propositions "
                "dans le flux de la page. »")
            dire(len(faites) == 1 and "colorer" in faites[0],
                 "celle qu'on vient de demander se ferme")
            restantes = propositions.ouvertes()
            dire(len(restantes) == 1 and "filet" in restantes[0]["texte"],
                 "l'autre reste : elle n'a pas été demandée")

            dire(propositions.resoudre("ok") == [],
                 "un message trop court ne ferme rien — « ok » ne désigne aucune proposition")
            dire(propositions.resoudre("corrige le son qui se coupe dans le fil") == [],
                 "un message sur un autre sujet ne ferme rien non plus")
            dire(propositions.compter() == 1, "et la liste n'a pas bougé")
        finally:
            propositions.FICHIER = ancien


# --- TI : le serveur rend la liste et la tranche -----------------------------------------
async def le_serveur_sert_la_liste_et_la_tranche():
    print("\n=== la page peut demander la liste, et trancher dessus ===")
    with tempfile.TemporaryDirectory() as d:
        ancien = propositions.FICHIER
        propositions.FICHIER = Path(d) / "propositions.json"
        t = Tableau(port=7897, ouvrir=False)
        url = await t.demarrer()
        try:
            # La conversation que cette page regarde. Le serveur la lit dans l'état publié
            # par le worker ; ici on la pose à la main, c'est la même entrée.
            t.etat["session"] = json.dumps({"id": "ici", "titre": "la courante"})
            propositions.enregistrer(["Il faudrait borner l'attente de la liaison à trois "
                                      "secondes."], projet="claude-talk", session="ici")
            # Et une proposition d'une AUTRE conversation. « J'ai ouvert deux conversations
            # différentes et la liste était la même » : c'est cette ligne-là qui ne doit
            # jamais apparaître.
            propositions.enregistrer(["On pourrait colorer les propositions du flux."],
                                     projet="insnap", session="ailleurs")
            async with aiohttp.ClientSession() as http:
                async with http.get(f"{url}/propositions.json") as r:
                    rendu0 = await r.json()
                liste = rendu0["liste"]
                dire(len(liste) == 1 and liste[0]["projet"] == "claude-talk",
                     "la liste arrive par HTTP : une page qui s'ouvre la demande, "
                     "elle n'a pas à avoir été là quand la proposition est passée")
                dire(all("colorer" not in p["texte"] for p in liste),
                     "et c'est la liste de CETTE conversation : celle d'à côté reste "
                     "chez elle, sinon on ne sait de quoi aucune ligne parle")
                dire(rendu0.get("session") == "ici",
                     "le serveur dit de quelle conversation il parle : la page peut "
                     "vérifier qu'elle regarde bien la sienne")
                cle = liste[0]["cle"]

                async with http.post(f"{url}/proposition",
                                     json={"cle": cle, "etat": "ecartee"}) as r:
                    rep = await r.json()
                dire(rep.get("ok") and rep.get("total") == 0, "écarter la fait sortir")

                async with http.post(f"{url}/proposition", json={"cle": cle}) as r:
                    dire(r.status == 400, "un ordre sans état est refusé, pas deviné")

                async with http.get(f"{url}/propositions.json") as r:
                    rendu = await r.json()
                dire(rendu["liste"] == [], "et elle ne revient pas")
                dire(propositions.compter() == 1,
                     "le registre, lui, garde celle d'à côté : il est commun, c'est "
                     "l'affichage qui est par conversation")
                # Le même appel rend les deux : une page qui s'ouvre doit pouvoir montrer
                # ce qui attend ET ce qui a été tranché, sans un second aller-retour.
                dire(len(rendu.get("traitees") or []) == 1
                     and rendu["traitees"][0]["etat"] == "ecartee",
                     "mais elle reste consultable, avec son sort, dans la même réponse")

                # Une conversation dont on ne connait pas encore l'identifiant. Rendre
                # tout le registre serait exactement le defaut de depart, en pire : on
                # verrait les lignes de quatre projets sans savoir de quoi elles parlent.
                t.etat["session"] = json.dumps({"id": "", "titre": ""})
                ancienne_reprise = journal.session_a_reprendre
                journal.session_a_reprendre = lambda *a, **k: ""
                try:
                    async with http.get(f"{url}/propositions.json") as r:
                        orpheline = await r.json()
                finally:
                    journal.session_a_reprendre = ancienne_reprise
                dire(orpheline["liste"] == [] and orpheline["traitees"] == [],
                     "une conversation sans identité n'a rien proposé : sa liste est "
                     "vide, elle ne reçoit pas celle des autres")

            publies = [json.loads(c).get("genre") for c in
                       [c for c in t.etat.values()]] if t.etat else []
            dire("propositions" in [e.get("genre") for e in list(t.histoire)],
                 "la décision est publiée : un onglet resté ouvert ailleurs voit la "
                 "pastille décroître sans qu'on le recharge")
        finally:
            await t.arreter()
            propositions.FICHIER = ancien


# --- TI : le branchement dans l'agent ----------------------------------------------------
def l_agent_note_et_solde_sans_jamais_tomber():
    print("\n=== l'agent note ce qu'il propose, et solde ce qu'on lui demande ===")
    source = (Path(__file__).parent / "agent.py").read_text(encoding="utf-8")
    debut = source.index("async def _debrief")
    corps = source[debut:source.index("def _noter_propositions", debut)]
    dire("_noter_propositions" in corps,
         "le relevé se fait dans _debrief : c'est le seul endroit qui tient le texte "
         "complet d'une réponse")

    import agent as A

    class AgentMinimal:
        conv = None
        _dernier_debrief = None

        def __init__(self):
            self.vus = []
            self.enonces = []
            self.vues = []

        def _voir(self, genre, **d):
            self.vus.append((genre, d))

        _noter_propositions = A.Voix._noter_propositions
        _solder_propositions = A.Voix._solder_propositions
        # Doublée : la vraie lance un appel de modèle, et aucune suite par défaut ne
        # dépense d'argent. Ce qu'on vérifie ici est qu'elle est DEMANDÉE, avec les
        # lignes qui viennent d'être retenues.
        enonces = []

        def _ficher_plus_tard(self, neuves, reponse=""):
            self.enonces.append([p["texte"] for p in neuves])
            self.vues.append(reponse)

        # La conversation a laquelle ce qui est retenu se rattache. Doublee aussi : la
        # vraie lit l'index des sessions de la machine, et un test ne doit pas ecrire
        # dans le registre sous l'identite d'une vraie conversation.
        def _session_des_propositions(self):
            return "la-courante"

    with tempfile.TemporaryDirectory() as d:
        ancien = propositions.FICHIER
        propositions.FICHIER = Path(d) / "propositions.json"
        try:
            a = AgentMinimal()
            a._noter_propositions("C'est fait. Il faudrait maintenant borner l'attente de "
                                  "la liaison à trois secondes.")
            dire(propositions.compter() == 1, "la proposition de la réponse est retenue")
            dire(any(g == "propositions" for g, _ in a.vus),
                 "la page l'apprend tout de suite : la pastille monte sans recharger")
            dire(a.enonces and "borner l'attente" in a.enonces[0][0],
                 "et sa mise en fiche est demandée dans la foulée")
            # Le defaut du 4 decembre 2026 : la phrase partait SEULE au modele, donc jugee
            # hors de son paragraphe. « Clore un sondage — aucun connecteur n'expose
            # HandleMatrixPollEnd » en est sorti, et personne n'a jamais su quoi en faire.
            dire(a.vues and "C'est fait" in a.vues[0],
                 "avec la réponse ENTIÈRE : une phrase jugée hors de son paragraphe ne "
                 "peut pas dire pourquoi elle existe")
            dire("C'est fait" in (propositions.ouvertes()[0].get("contexte") or ""),
                 "avec le passage de la réponse d'où elle vient : c'est le seul endroit "
                 "où le texte complet existe encore")
            dire(propositions.ouvertes()[0]["session"] == "la-courante",
                 "et elle est rattachée à CETTE conversation : « je vais sur home sweet "
                 "home, je n'ai que les points de home sweet home »")

            a.vus.clear()
            a._solder_propositions("Mets en place cette proposition : « Il faudrait maintenant "
                                   "borner l'attente de la liaison à trois secondes. »")
            dire(propositions.compter() == 0, "et la demander la solde")

            # Le garde-fou qui compte le plus : une liste de bonnes idées ne vaut pas qu'on
            # perde une réponse parce que son fichier était en lecture seule.
            propositions.FICHIER = Path(d) / "interdit" / "propositions.json"
            Path(d, "interdit").mkdir()
            Path(d, "interdit").chmod(0o500)
            try:
                a._noter_propositions("Il faudrait essayer d'écrire là-dedans, pour voir.")
                dire(True, "un registre impossible à écrire ne fait pas tomber le débrief")
            except Exception as e:
                dire(False, f"le débrief est tombé sur le registre : {e}")
            finally:
                Path(d, "interdit").chmod(0o700)
        finally:
            propositions.FICHIER = ancien


# --- la page et le serveur parlent de la même chose --------------------------------------
def la_page_surligne_ce_que_le_registre_retient():
    print("\n=== la page et le registre s'accordent sur ce qui est une proposition ===")
    page = (Path(__file__).parent / "tableau.py").read_text(encoding="utf-8")
    dire("MARQUE_PROP" in page and "class=\"prop\"" in page,
         "la page porte sa propre liste de marqueurs — elle surligne sans attendre l'agent")
    dire("btnProps.hidden" not in page,
         "le bouton ne se masque plus tout seul : il est au même endroit tous les jours, "
         "y compris ceux où la réponse à « qu'est-ce que j'ai laissé en plan ? » est « rien »")
    # Le defaut du 26 novembre 2026, et il rendait TOUT le reste invisible : ces deux
    # appels etaient les seuls de la page a partir en chemin absolu. Servie par le tableau
    # de bord sous /talk/<nom>/, la page demandait /propositions.json a la racine du
    # tableau — 404, `catch` muet, bouton eteint. Treize propositions ouvertes attendaient.
    dire('fetch("/propositions.json"' not in page and 'fetch("/proposition"' not in page,
         "aucune URL absolue : derrière le tableau de bord, elles partent à la racine")
    dire('urlAgent("/propositions.json")' in page and 'urlAgent("/proposition")' in page
         and "location.pathname" in page,
         "les deux passent par urlAgent, comme /audio, /image et /jointe avant elles")
    dire('id="props"' in page and "/propositions.json" in page,
         "et le bouton, qui va chercher la liste par HTTP")
    # Les deux listes ne peuvent pas être partagées (l'une est en Python, l'autre dans du
    # JavaScript servi en dur), donc on vérifie qu'elles sont IDENTIQUES, alternative par
    # alternative. Une divergence se paie cher dans le mauvais sens : on voit une phrase
    # surlignée en jaune, on ouvre la liste pour la traiter, elle n'y est pas.
    import re as _re
    bloc = _re.search(r"const MARQUEURS_PROP = \[(.*?)\];", page, _re.S)
    dire(bloc is not None, "la page expose sa liste de marqueurs en clair")
    cote_page = [m.replace("\\\\", "\\") for m in _re.findall(r'"(.*?)",', bloc.group(1))]
    dire(cote_page == propositions.MARQUEURS,
         f"les deux listes sont la même, à l'alternative près "
         f"({len(cote_page)} côté page, {len(propositions.MARQUEURS)} côté registre)")


# --- TU : une ligne dit la TACHE, pas la façon dont on l'a racontée ----------------------
def une_ligne_dit_la_tache_et_pas_le_recit():
    print("\n=== ce qu'on lit dans la liste est la chose à faire, pas le récit ===")
    # Les quinze entrées réelles du registre du 26 novembre 2026, celles qui ont motivé
    # la demande : « qu'on n'ait pas des informations du méta-discours ».
    cas = [
        ("Ce que je ferais ensuite : une prise Zigbee en amont de la lampe.",
         "Une prise Zigbee en amont de la lampe."),
        ("Ce qui reste, et c'est ton geste : créer le raccourci et l'accrocher à "
         "une automatisation quotidienne.",
         "Créer le raccourci et l'accrocher à une automatisation quotidienne."),
        ("Ce qui reste à juger sur le téléphone, parce qu'aucun banc ne reproduit ce "
         "bug : rouvrir Halo et regarder si la bande a disparu.",
         "Rouvrir Halo et regarder si la bande a disparu."),
        ("Il reste à appuyer sur « Mettre à jour » dans Monitoring.",
         "Appuyer sur « Mettre à jour » dans Monitoring."),
        ("Il faudrait un filet pour les conversations sans ligne de fin.",
         "Un filet pour les conversations sans ligne de fin."),
        ("Tu veux que je monte la version maintenant ?", "Monte la version maintenant ?"),
    ]
    for brut, attendu in cas:
        rendu = propositions.sans_cadre(brut)
        dire(rendu == attendu, f"« {brut[:38]}… » → « {rendu[:52]} »")

    # Le garde-fou qui compte : un décapage ne doit JAMAIS rendre la ligne moins lisible.
    pronom = "Dis-moi si tu veux que je le pousse quand même."
    dire(propositions.sans_cadre(pronom) == pronom,
         "un pronom qui perdrait son antécédent retient tout le décapage : « Le pousse "
         "quand même » ne dit plus quoi")
    dire(propositions.sans_cadre("On pourrait colorer les propositions dans le flux.")
         == "On pourrait colorer les propositions dans le flux.",
         "et une phrase qui dit déjà la chose n'est pas touchée")
    dire(propositions.sans_cadre("Ce qui reste : ça.") == "Ce qui reste : ça.",
         "un décapage qui ne laisserait que trois mots a mangé le sujet : on garde tout")

    # Et c'est l'extraction elle-même qui l'applique : sans ça, rien n'arriverait décapé
    # dans le registre.
    trouve = propositions.extraire(
        "C'est fait, 2677 vertes.\n\n"
        "Ce que je ferais ensuite : borner l'attente de la liaison à trois secondes.")
    dire(trouve == ["Borner l'attente de la liaison à trois secondes."],
         f"l'extraction rend déjà la tâche nue → {trouve}")


def une_ligne_se_reecrit_sans_changer_d_identite():
    print("\n=== et sa réécriture ne la dédouble pas ===")
    with tempfile.TemporaryDirectory() as d:
        ancien = propositions.FICHIER
        propositions.FICHIER = Path(d) / "propositions.json"
        try:
            brut = "Il faudrait un filet pour les conversations sans ligne de fin."
            [neuve] = propositions.enregistrer([brut], projet="claude-talk", session="ici")
            cle = neuve["cle"]
            dire(propositions.reformuler(cle, "Poser un filet sur les conversations qui "
                                              "n'écrivent pas leur ligne de fin."),
                 "la ligne se réécrit en énoncé de tâche")
            [p] = propositions.ouvertes()
            dire(p["cle"] == cle,
                 "sans changer de clé : la recalculer ferait revenir, sous un autre nom, "
                 "ce qu'on vient d'écarter")
            dire(p["texte"].startswith("Poser un filet"), "c'est l'énoncé qu'on affiche")
            dire(p["source"] == brut, "et l'original reste, pour qu'on sache d'où ça vient")

            # Le piège : redemander la chose avec les mots de la RÉPONSE d'origine. Après
            # réécriture, comparer au seul texte affiché ne reconnaîtrait plus rien.
            dire(propositions.resoudre("Mets en place cette proposition : « " + brut + " »"),
                 "la redemander avec les mots d'origine la solde encore")
            propositions.marquer(cle, "ouverte")
            dire(propositions.resoudre("Pose un filet sur les conversations qui n'écrivent "
                                       "pas leur ligne de fin."),
                 "et la redemander avec les mots de l'énoncé aussi")
        finally:
            propositions.FICHIER = ancien


def la_reecriture_ne_reattribue_jamais_une_ligne_a_une_autre():
    print("\n=== le modèle rend autant de lignes qu'on lui en donne, ou rien ===")
    import porte_parole as PP
    lu = PP._lignes_numerotees
    dire(lu("1. Borner l'attente\n2. Colorer le flux", 2)
         == ["Borner l'attente", "Colorer le flux"], "deux lignes pour deux entrées")
    dire(lu("Voici les énoncés :\n1. Borner l'attente\n2. Colorer le flux", 2)
         == ["Borner l'attente", "Colorer le flux"],
         "un préambule ne décale rien : c'est le NUMÉRO qui rattache, pas le rang")
    dire(lu("2. Colorer le flux\n1. Borner l'attente", 2)
         == ["Borner l'attente", "Colorer le flux"],
         "et l'ordre d'arrivée non plus")
    dire(lu("1. Borner l'attente", 2) == [],
         "une ligne manquante annule TOUT : porter le texte d'une tâche sur une autre "
         "coûte infiniment plus cher qu'une ligne mal tournée")
    dire(lu("1. Borner l'attente\n2.   ", 2) == [], "une ligne vide aussi")
    dire(lu("Je vais reformuler ces phrases pour toi.", 1) == [],
         "et un modèle qui accuse réception au lieu de répondre ne donne rien")
    dire(lu("1. « Borner l'attente de la liaison »", 1) == ["Borner l'attente de la liaison"],
         "les guillemets du modèle ne se retrouvent pas dans la liste")


# --- TU : une liste par conversation -----------------------------------------------------
def chaque_conversation_a_sa_liste():
    print("\n=== chaque conversation a SA liste : deux conversations, deux listes ===")
    with tempfile.TemporaryDirectory() as d:
        ancien = propositions.FICHIER
        propositions.FICHIER = Path(d) / "propositions.json"
        try:
            propositions.enregistrer(["Borner l'attente de la liaison."],
                                     projet="claude-talk", session="ici")
            propositions.enregistrer(["Colorer les propositions du flux."],
                                     projet="insnap", session="ailleurs")
            propositions.enregistrer(["Reprendre la veille des sessions oisives."],
                                     projet="claude-talk", session="ici")
            dire(propositions.compter() == 3, "le registre reste commun : trois entrées")
            dire(propositions.compter(session="ici") == 2
                 and propositions.compter(session="ailleurs") == 1,
                 "mais chaque conversation ne compte que les siennes")
            dire(all("Colorer" not in p["texte"]
                     for p in propositions.ouvertes(session="ici")),
                 "« j'ai ouvert deux conversations différentes et la liste était la "
                 "même » : celle d'à côté ne traverse plus")

            propositions.marquer(propositions.ouvertes(session="ailleurs")[0]["cle"],
                                 "ecartee")
            dire(propositions.tranchees(session="ici") == [],
                 "ce qui a été tranché ailleurs ne revient pas non plus sous le trait")
            dire(len(propositions.tranchees(session="ailleurs")) == 1,
                 "et reste consultable là où ça a été décidé")

            # Le solde, lui, reste COMMUN, et c'est voulu : « tant que je n'ai pas dit,
            # ce truc-là mets-le en place » peut arriver dans une autre conversation.
            propositions.resoudre("Borne l'attente de la liaison, maintenant.")
            dire(propositions.compter(session="ici") == 1,
                 "demander la chose la solde, même depuis ailleurs : c'est l'AFFICHAGE "
                 "qui est par conversation, pas le registre")
        finally:
            propositions.FICHIER = ancien


def chaque_ligne_garde_le_passage_d_ou_elle_vient():
    print("\n=== une ligne garde le passage d'où elle vient ===")
    reponse = (
        "C'est fait, 2717 vertes.\n\n"
        "Le pont vers Santé lit déjà les pas du téléphone, mais rien ne les écrit côté "
        "maison : la carte reste vide tant qu'un capteur ne pousse pas la valeur.\n\n"
        "Ce qui reste : trancher le pont vers Santé.\n\n"
        "Et sans rapport, l'écran Cartes garde trois rangées de filtres.")
    ph = "Trancher le pont vers Santé."
    autour = propositions.contexte_de(reponse, ph)
    dire("rien ne les écrit côté maison" in autour,
         "« des fois je n'arrive pas à comprendre de quoi ça parle » : le passage qui dit "
         "POURQUOI voyage avec la ligne")
    dire("écran Cartes" not in autour,
         "et pas le paragraphe d'à côté : un contexte qui ramasse tout le message ne "
         "renseigne pas mieux, il se lit moins")

    # Le piege, et c'est celui qui aurait rate en silence : la phrase a ete DECAPEE de son
    # cadre avant d'arriver ici. « Ce qui reste : trancher… » n'existe nulle part sous la
    # forme « Trancher… », donc une recherche litterale ne trouverait rien.
    dire(propositions.contexte_de(reponse, "Trancher le pont vers Santé") != "",
         "la phrase est reconnue par ses MOTS, pas par ses caractères : sinon le décapage "
         "ferait perdre le contexte des lignes qui en avaient le plus besoin")
    dire(propositions.contexte_de(reponse, "Rouvrir Halo et regarder la bande.") == "",
         "et une phrase qui ne vient pas de ce message n'en reçoit pas un au hasard")
    dire(propositions.contexte_de("", ph) == ""
         and propositions.contexte_de(reponse, "") == "",
         "rien d'un côté, rien de l'autre : aucun des deux ne fait tomber la réponse")

    long = "mot " * 500
    borne = propositions.contexte_de("Début.\n\n" + ph + " " + long, ph)
    dire(len(borne) <= propositions.CONTEXTE_MAX + 1,
         f"et il est borné : un registre qui recopie la conversation ne se lit plus "
         f"({len(borne)} caractères)")

    with tempfile.TemporaryDirectory() as d:
        ancien = propositions.FICHIER
        propositions.FICHIER = Path(d) / "propositions.json"
        try:
            [neuve] = propositions.enregistrer([ph], session="ici", reponse=reponse)
            dire("rien ne les écrit" in (neuve.get("contexte") or ""),
                 "l'enregistrement l'écrit avec la ligne : c'est le seul instant où la "
                 "réponse complète existe encore ailleurs que dans le flux")
            [sans] = propositions.enregistrer(["Colorer les propositions du flux."],
                                              session="ici")
            dire("contexte" not in sans,
                 "sans réponse à relire, le champ n'est pas écrit du tout — une clé vide "
                 "ferait afficher un bouton qui n'ouvre rien")
        finally:
            propositions.FICHIER = ancien


def ce_qui_est_retenu_se_rattache_a_la_conversation_reprise():
    print("\n=== et ce rattachement survit aux reprises ===")
    import agent as A

    class Conv:
        projet = "home-sweet-home"
        fichier = None
        def __init__(self, sid): self.session_id = sid

    class Minimal:
        _session_des_propositions = A.Voix._session_des_propositions

    m = Minimal()
    m.conv = Conv("acf34942")
    dire(m._session_des_propositions() == "acf34942",
         "l'identifiant de session fait foi : une conversation reprise le GARDE — "
         "mesuré le 26 novembre 2026, 557 transcrits pour 26 sessions, dont une seule "
         "porte les 78 reprises de « home sweet home »")

    # Le transcrit, lui, est neuf a chaque relance : s'y rattacher viderait la liste a
    # chaque ouverture. C'est la raison d'etre du choix ci-dessus.
    m.conv = Conv(None)
    ancienne = journal.session_a_reprendre
    journal.session_a_reprendre = lambda *a, **k: "celle-qu-on-reprend"
    try:
        dire(m._session_des_propositions() == "celle-qu-on-reprend",
             "avant le premier message du SDK, la session à reprendre prend le relais : "
             "sans ça l'entrée partirait sans conversation, donc invisible partout")
        journal.session_a_reprendre = lambda *a, **k: (_ for _ in ()).throw(OSError("index"))
        dire(m._session_des_propositions() == "",
             "et un index illisible ne fait pas tomber la réponse en cours")
    finally:
        journal.session_a_reprendre = ancienne


# --- TU : une question restee sans reponse ------------------------------------------------
def une_question_sans_reponse_se_reconnait():
    print("\n=== répondre, ça se reconnaît : sinon la question tombe dans la liste ===")
    q = "Tu veux que je monte la version maintenant ?"
    for court in ("oui", "Ouais", "non", "ok", "vas-y", "le second", "les deux",
                  "peu importe", "comme tu veux", "laisse tomber", "pas la peine",
                  "d'accord", "carrément", "plutôt le premier"):
        dire(propositions.repond_a(court, q),
             f"« {court} » répond — deux syllabes, aucun mot commun, et ça tranche")
    dire(propositions.repond_a("oui monte la version", q),
         "une réponse qui reprend la question répond deux fois plutôt qu'aucune")
    dire(propositions.repond_a("La version, monte-la maintenant.", q),
         "et la reprise seule suffit : répondre, c'est presque toujours citer")
    # Le cas qui MOTIVE tout le module : on enchaîne sur autre chose, et la question
    # disparaît sans que rien ne la retienne nulle part.
    dire(not propositions.repond_a("Corrige le micro qui se coupe sur le téléphone.", q),
         "un message qui change de sujet ne répond pas — c'est là qu'une question se perd")
    dire(not propositions.repond_a(
        "Relis test_micro_navigateur et dis-moi pourquoi il traîne.", q),
        "même long et même précis : précis sur autre chose")
    dire(propositions.repond_a("", q) and propositions.repond_a("peu importe", ""),
         "sans message ou sans question, il n'y a rien à garder")


def une_question_gardee_porte_son_genre():
    print("\n=== et elle arrive dans la liste en disant qu'elle est une question ===")
    with tempfile.TemporaryDirectory() as d:
        ancien = propositions.FICHIER
        propositions.FICHIER = Path(d) / "propositions.json"
        try:
            propositions.enregistrer(["Tu veux que je monte la version ?"],
                                     projet="claude-talk", genre="question")
            propositions.enregistrer(["On pourrait borner l'attente de la liaison."],
                                     projet="claude-talk")
            liste = {p["texte"]: p for p in propositions.ouvertes()}
            dire(len(liste) == 2, "les deux vivent dans le même registre, et le même bouton")
            dire(liste["Tu veux que je monte la version ?"].get("genre") == "question",
                 "la question se dit question : la page n'offre pas « faire » sur une question")
            dire("genre" not in liste["On pourrait borner l'attente de la liaison."],
                 "et une proposition n'écrit rien : les entrées d'avant la 0.43.0 se lisent "
                 "toujours, sans migrer le fichier")
        finally:
            propositions.FICHIER = ancien


# --- TI : le branchement de la question dans l'agent -------------------------------------
def l_agent_garde_la_question_qu_on_n_a_pas_honoree():
    print("\n=== l'agent garde la question à laquelle le message suivant n'a pas répondu ===")
    source = (Path(__file__).parent / "agent.py").read_text(encoding="utf-8")
    # Le relevé doit être pris AVANT la ligne qui l'efface : c'est tout l'objet du
    # correctif, et c'est la première chose qu'un refactor remettrait au mauvais endroit.
    debut = source.index("attendait = self._attend_reponse")
    dire(debut < source.index("self.conv.tour_utilisateur(texte"),
         "l'attente est relevée avant la ligne qui la solde — après, elle n'existe plus")
    dire(source.index("self._solder_propositions(texte)", debut)
         < source.index("self._garder_question(attendait, texte)"),
         "et gardée APRÈS le solde : un message qui reprend la question la ferme, "
         "la garder avant la rouvrirait dans la foulée")

    import agent as A

    class AgentMinimal:
        conv = None

        def __init__(self):
            self.vus = []
            self.enonces = []
            self.vues = []

        def _voir(self, genre, **d):
            self.vus.append((genre, d))

        _garder_question = A.Voix._garder_question
        enonces = []
        # La reponse qui PORTAIT la question. Posee par le tour de parole, bien avant que
        # le message suivant arrive — c'est tout l'interet : la question nue (« laquelle
        # des deux ? ») est illisible sans les deux options qui la precedaient.
        _ecrit_de_la_question = ("Deux chemins, et ils ne coûtent pas pareil : borner "
                                 "l'attente de la liaison, ou rouvrir le micro au retour "
                                 "sur la page.\n\nTu veux que je monte la version "
                                 "maintenant ?")

        def _ficher_plus_tard(self, neuves, reponse=""):
            self.enonces.append([p["texte"] for p in neuves])
            self.vues.append(reponse)

        # La conversation a laquelle ce qui est retenu se rattache. Doublee aussi : la
        # vraie lit l'index des sessions de la machine, et un test ne doit pas ecrire
        # dans le registre sous l'identite d'une vraie conversation.
        def _session_des_propositions(self):
            return "la-courante"

    with tempfile.TemporaryDirectory() as d:
        ancien = propositions.FICHIER
        propositions.FICHIER = Path(d) / "propositions.json"
        try:
            a = AgentMinimal()
            q = "Tu veux que je monte la version maintenant ?"
            a._garder_question(q, "oui")
            dire(propositions.compter() == 0,
                 "une question honorée ne laisse rien : la liste ne se remplit pas de "
                 "choses déjà réglées")

            a._garder_question(q, "Corrige plutôt le micro du téléphone.")
            ouvertes = propositions.ouvertes()
            dire(len(ouvertes) == 1 and ouvertes[0]["texte"] == q,
                 "une question enterrée par le message suivant est retenue, mot pour mot")
            dire(ouvertes[0].get("genre") == "question", "et elle se dit question")
            dire("Deux chemins" in (ouvertes[0].get("contexte") or ""),
                 "avec le passage qui la portait : « le premier » répondu trois semaines "
                 "plus tard ne dit plus de quoi il parle sans les deux options")
            dire(any(g == "propositions" for g, _ in a.vus),
                 "la page l'apprend tout de suite, sans recharger")
            # Le tri qui ferait disparaître exactement ce qu'on vient de sauver : le
            # modèle répond « rien » à une question — c'en est une, elle ne décrit aucun
            # travail — et la ligne quitterait la liste. Son titre non plus ne se récrit
            # pas : « répondre » remet la question CITÉE dans la barre, et un « oui » tout
            # nu trois jours après n'a de sens que si c'est bien la question qu'on relit.
            dire(a.enonces == [],
                 "une question ne part JAMAIS au tri : elle serait jugée « pas une tâche » "
                 "et sortirait de la liste où on vient de la rattraper")
            dire(all("genre" not in d for g, d in a.vus if g == "propositions"),
                 "sans jamais réécrire le `genre` de l'événement : « propositions » est "
                 "ce que la page attend pour recharger, et le repasser ferait tomber l'appel")

            a._garder_question(None, "n'importe quoi")
            dire(propositions.compter() == 1, "pas de question posée, rien à garder")

            # Le même garde-fou que pour les propositions : une liste de questions ne vaut
            # pas qu'on perde un message.
            propositions.FICHIER = Path(d) / "interdit" / "propositions.json"
            Path(d, "interdit").mkdir()
            Path(d, "interdit").chmod(0o500)
            try:
                a._garder_question("Tu préfères laquelle des deux ?", "autre chose")
                dire(True, "un registre illisible ne fait pas tomber l'envoi du message")
            except Exception as e:
                dire(False, f"l'envoi est tombé sur le registre : {e}")
            finally:
                Path(d, "interdit").chmod(0o700)
        finally:
            propositions.FICHIER = ancien


# --- TU : une ligne de la liste est une FICHE, ou elle n'est pas une tache ---------------
def une_ligne_est_une_fiche_ou_n_est_pas_une_tache():
    print("\n=== chaque ligne dit son genre, pourquoi elle existe, et ce qu'elle change ===")
    import porte_parole as PP
    lu = PP.fiches_de

    [f] = lu("1. correction | Borner l'attente de la liaison à trois secondes | au retour "
             "sur la page la socket met un dixième de seconde à revenir et l'appui arrive "
             "avant | le micro répond du premier coup quand je reviens sur la page", 1)
    dire(f.get("genre") == "correction", "le genre se lit : correction")
    dire(f["texte"].startswith("Borner l'attente"), "le titre est la chose à faire")
    dire("socket" in f["pourquoi"], "le pourquoi dit le défaut observé")
    dire("du premier coup" in f["effet"], "et l'effet dit ce que ça change pour moi")

    dire(lu("1. nouveauté | Colorer les propositions dans le flux | rien ne les distingue "
            "| je les repère sans lire | ", 1)[0]["genre"] == "fonctionnalite",
         "« nouveauté » est le mot du modèle, « fonctionnalite » la clé du registre : la "
         "page et le tableau de bord lisent le même fichier")

    # LE cas qui motive tout : « des fois ça pose une question, ou ça donne une
    # information, et je ne sais même pas ce que ça ferait en envoyant le dev. »
    dire(lu("1. rien", 1) == [{"rien": True}], "« rien » sort la ligne de la liste")
    dire(lu("1. Rien\n2. correction | Borner l'attente | parce que | pour ça", 2)[0]
         == {"rien": True}, "majuscule comprise, et sans décaler la ligne d'à côté")

    # Le repli, et il compte : un modele qui n'a pas tenu la forme a quand meme reformule.
    # Jeter sa ligne rendrait la liste PIRE qu'avant le tri.
    nue = lu("1. Borner l'attente de la liaison à trois secondes", 1)[0]
    dire(nue == {"texte": "Borner l'attente de la liaison à trois secondes"},
         "une phrase sans barres garde son titre : c'est exactement ce que faisait la "
         "version d'avant, et c'est un repli honnête")
    dire(lu("1. inconnu | Borner l'attente | a | b", 1)[0].get("genre") is None,
         "un genre que le registre ne connaît pas ne s'écrit pas : mieux vaut pas de "
         "pastille qu'une pastille fausse")

    # Le contrat strict d'avant, et il ne bouge pas : porter la fiche d'une tache sur une
    # autre coute infiniment plus cher qu'une ligne mal tournee.
    dire(lu("1. correction | Borner l'attente | a | b", 2) == [],
         "une ligne manquante annule TOUT")
    dire(lu("Je vais trier ces phrases pour toi.", 1) == [],
         "et un modèle qui accuse réception ne donne rien")

    # Des bornes : un « pourquoi » de six lignes chasse les boutons sous la ligne de
    # flottaison, sur un telephone ou la carte fait 390 px de large.
    long = "x" * 400
    f = lu(f"1. correction | {long} | {long} | {long}", 1)[0]
    dire(len(f["texte"]) <= PP.TITRE_MAX + 1 and len(f["pourquoi"]) <= PP.PHRASE_MAX + 1,
         f"les champs sont bornés ({len(f['texte'])} et {len(f['pourquoi'])} caractères)")


def une_fiche_s_ecrit_sans_changer_d_identite():
    print("\n=== la fiche se pose sur la ligne, sans la dédoubler ni la rouvrir ===")
    with tempfile.TemporaryDirectory() as d:
        ancien = propositions.FICHIER
        propositions.FICHIER = Path(d) / "propositions.json"
        try:
            brut = "Il faudrait un filet pour les conversations sans ligne de fin."
            [neuve] = propositions.enregistrer([brut], projet="claude-talk", session="ici")
            cle = neuve["cle"]
            dire(propositions.preciser(cle, {
                "genre": "correction",
                "texte": "Poser un filet sur les conversations sans ligne de fin.",
                "pourquoi": "une conversation tuée en route ne ferme jamais sa ligne.",
                "effet": "la liste ne garde plus de conversations qui ne finiront pas."}),
                 "la fiche s'écrit")
            [p] = propositions.ouvertes()
            dire(p["cle"] == cle, "sans changer de clé : la recalculer ferait revenir, "
                                  "sous un autre nom, ce qu'on vient d'écarter")
            dire(p["genre"] == "correction" and p["texte"].startswith("Poser un filet"),
                 "le genre et le titre sont ceux de la fiche")
            dire("tuée en route" in p["pourquoi"] and "ne finiront pas" in p["effet"],
                 "le pourquoi et l'effet aussi")
            dire(p["source"] == brut, "et l'original reste, pour qu'on sache d'où ça vient")

            # Une fiche partielle — le modele n'a pas tenu la forme — ne doit pas effacer
            # ce qui etait deja la. Sinon un tour rate vide la carte de ses deux phrases.
            propositions.preciser(cle, {"texte": "Un filet sur les conversations."})
            [p] = propositions.ouvertes()
            dire(p.get("pourquoi") and p.get("genre") == "correction",
                 "une fiche partielle complète, elle n'efface pas")

            dire(propositions.resoudre("Mets en place cette proposition : « " + brut + " »"),
                 "et la redemander avec les mots d'origine la solde encore")
        finally:
            propositions.FICHIER = ancien


def ce_qui_n_etait_pas_une_tache_quitte_la_liste_sans_revenir():
    print("\n=== ce qui n'était pas une tâche sort de la liste, et ne revient pas ===")
    with tempfile.TemporaryDirectory() as d:
        ancien = propositions.FICHIER
        propositions.FICHIER = Path(d) / "propositions.json"
        try:
            constat = ("Il faudrait noter que le connecteur n'expose pas "
                       "HandleMatrixPollEnd.")
            [p] = propositions.enregistrer([constat], session="ici")
            dire(propositions.sans_tache(p["cle"]), "elle se sort de la liste")
            dire(propositions.compter() == 0, "elle n'attend plus rien")
            # « Déjà tranché » est la place des décisions de Mathieu. Y relire un tri
            # automatique lui ferait croire qu'il a écarté quelque chose lui-même.
            dire(propositions.tranchees(session="ici") == [],
                 "et elle n'est pas dans « déjà tranché » : ce n'est pas un geste de "
                 "Mathieu, c'est un tri")
            # LE garde-fou : le bilan du tour suivant répète la phrase mot pour mot. Sans
            # la clé gardée au fichier, elle reviendrait à chaque tour, pour toujours.
            dire(propositions.enregistrer([constat], session="ici") == [],
                 "le bilan du tour suivant la répète : elle ne revient pas")
        finally:
            propositions.FICHIER = ancien


# --- TI : l'agent écrit les fiches, et vide ce qui n'en était pas ------------------------
async def l_agent_fiche_ce_qu_il_a_retenu():
    print("\n=== l'agent met en fiche ce qu'il a retenu, et sort le reste de la liste ===")
    import agent as A
    import porte_parole as PP

    class AgentMinimal:
        conv = None

        def __init__(self):
            self.vus = []

        def _voir(self, genre, **d):
            self.vus.append((genre, d))

        _ficher = A.Voix._ficher

    with tempfile.TemporaryDirectory() as d:
        ancien, ancien_q = propositions.FICHIER, PP.qualifier
        propositions.FICHIER = Path(d) / "propositions.json"
        try:
            neuves = propositions.enregistrer(
                ["Borner l'attente de la liaison à trois secondes.",
                 "Noter que le connecteur n'expose pas HandleMatrixPollEnd."],
                session="ici")
            dire(len(neuves) == 2, "deux lignes retenues par l'extraction")

            vu = {}

            async def fausse(reponse, textes):
                # Aucun appel de modèle : une suite par défaut ne dépense pas d'argent.
                vu["reponse"], vu["textes"] = reponse, textes
                return [{"genre": "correction", "texte": "Borner l'attente de la liaison.",
                         "pourquoi": "la socket revient après l'appui.",
                         "effet": "le micro répond du premier coup."},
                        {"rien": True}]

            PP.qualifier = fausse
            a = AgentMinimal()
            await a._ficher(neuves, "le compte rendu entier")

            dire(vu.get("reponse") == "le compte rendu entier",
                 "la réponse entière part au modèle, pas la phrase toute seule")
            restent = propositions.ouvertes(session="ici")
            dire(len(restent) == 1, f"une seule ligne reste dans la liste → {len(restent)}")
            dire(restent[0]["genre"] == "correction" and restent[0].get("effet"),
                 "et elle porte sa fiche : genre, pourquoi, effet")
            dire(any(g == "propositions" for g, _ in a.vus),
                 "la page relit sa liste : des lignes viennent de changer de texte et "
                 "d'autres ont disparu — rien d'autre ne le lui dirait")

            # Le repli total : le modèle n'a rien rendu. La liste reste celle d'avant —
            # des titres bruts — plutôt que de se vider.
            async def muette(reponse, textes):
                return []

            PP.qualifier = muette
            autres = propositions.enregistrer(["Un filet pour les lignes de fin."],
                                              session="ici")
            await a._ficher(autres, "peu importe")
            dire(propositions.compter(session="ici") == 2,
                 "un modèle muet ne vide pas la liste : le texte d'origine fait foi")

            # Et une fiche qui lève ne doit pas emporter les autres.
            async def mauvaise(reponse, textes):
                return [{"rien": True}, {"genre": "correction", "texte": "ok"}]

            PP.qualifier = mauvaise
            await a._ficher(autres, "peu importe")
            dire(propositions.compter(session="ici") == 1,
                 "et une fiche de trop ne fait rien tomber")
        finally:
            propositions.FICHIER, PP.qualifier = ancien, ancien_q


# --- TF : je lis la liste, et je sais quoi en faire --------------------------------------
def je_lis_la_liste_et_je_sais_quoi_en_faire():
    print("\n=== je lis une ligne, et je sais ce que je lance en l'envoyant ===")
    page = (Path(__file__).parent / "tableau.py").read_text(encoding="utf-8")
    dire('class="g ' in page and "nouveauté" in page and "correction" in page,
         "la carte porte une pastille qui dit de quoi il s'agit, avant même le titre")
    dire('class="pq"' in page and 'class="ef"' in page,
         "et les deux phrases qui manquaient : pourquoi, et ce que ça change")
    dire("p.pourquoi ?" in page and "p.effet ?" in page,
         "posées seulement si la ligne les porte : le registre d'avant n'en a pas, et "
         "une ligne vide sous le titre ferait croire à un défaut d'affichage")
    # Ce qui PART quand on appuie sur « lancer ». C'etait tout le probleme cote tableau de
    # bord : la ligne arrivait nue dans la conversation, et il fallait deviner.
    dire('s += "\\n\\nPourquoi : "' in page and 'Effet attendu : ' in page,
         "et ce qu'on envoie porte le pourquoi et l'effet : le développement n'a plus "
         "à deviner de quoi la ligne parle")
    dire("↑ lancer" in page, "le geste se dit « lancer » — c'est ce qu'il fait")

    # Le parcours entier, du texte d'une reponse a ce qui reste affiche.
    with tempfile.TemporaryDirectory() as d:
        ancien = propositions.FICHIER
        propositions.FICHIER = Path(d) / "propositions.json"
        try:
            reponse = (
                "C'est fait, 2818 vertes, poussé en v1.45.5.\n\n"
                "Il faudrait maintenant borner l'attente de la liaison à trois secondes.\n\n"
                "À noter : le connecteur n'expose pas HandleMatrixPollEnd.")
            lignes = propositions.extraire(reponse)
            neuves = propositions.enregistrer(lignes, session="ici", reponse=reponse)
            dire(len(neuves) >= 1, f"l'extraction retient {len(neuves)} ligne(s)")
            # Le tri : la premiere est une correction, la seconde un constat.
            propositions.preciser(neuves[0]["cle"], {
                "genre": "correction", "texte": "Borner l'attente de la liaison à 3 s.",
                "pourquoi": "au retour sur la page la socket met un dixième de seconde "
                            "à revenir, et l'appui arrive avant : le micro refuse.",
                "effet": "le micro répond du premier coup quand je reviens sur la page."})
            for p in neuves[1:]:
                propositions.sans_tache(p["cle"])

            liste = propositions.ouvertes(session="ici")
            dire(len(liste) == 1, "il ne reste que ce qui se lance")
            une = liste[0]
            dire(une["genre"] in ("correction", "fonctionnalite"),
                 "elle dit si c'est une correction ou une nouveauté")
            dire(une["pourquoi"] and une["effet"],
                 "elle dit pourquoi elle existe et ce qu'elle change")
            dire(une.get("contexte"), "et le passage d'où elle vient reste à un doigt")
        finally:
            propositions.FICHIER = ancien


# --- TI : l'amorce depuis les transcripts ------------------------------------------------
def l_amorce_relit_l_historique_une_seule_fois():
    print("\n=== la liste ne naît pas vide : ce qui a été proposé ces jours-ci y est déjà ===")
    with tempfile.TemporaryDirectory() as d:
        dossier = Path(d)
        anciens = propositions.FICHIER, config.JOURNAL_DIR
        propositions.FICHIER = dossier / "propositions.json"
        config.JOURNAL_DIR = str(dossier)
        try:
            (dossier / "2026-11-20_0900_palier.md").write_text(
                "# Conversation — palier\n"
                "- **session** `acf34942`\n"
                "## 09:00 — toi\n"
                "Il faudrait qu'on scinde les cartes à cinq réponses, tu peux voir ?\n"
                "## 09:02 — claude\n"
                "C'est fait, les cartes se scindent.\n"
                "Je propose ensuite de replier les en-têtes quand on descend dans la liste.\n",
                encoding="utf-8")
            vieux = dossier / "2026-10-01_0900_oublie.md"
            vieux.write_text(
                "# Conversation — oublie\n"
                "## 09:00 — claude\n"
                "On pourrait aussi passer la veille en deux temps, dis-moi si j'enchaîne.\n",
                encoding="utf-8")
            os.utime(vieux, (time.time() - 40 * 86400,) * 2)

            n = propositions.amorcer()
            textes = [p["texte"] for p in propositions.ouvertes()]
            dire(n == 1 and len(textes) == 1,
                 f"une proposition retrouvée dans les transcripts récents → {textes}")
            dire(textes and "replier les en-têtes" in textes[0],
                 "c'est bien ce que Claude a proposé, pas ce que j'ai demandé moi-même")
            dire(propositions.ouvertes()[0]["projet"] == "palier",
                 "et elle sait de quel projet elle vient : le nom du fichier le dit")
            dire(propositions.ouvertes()[0]["session"] == "acf34942",
                 "et à quelle conversation : l'en-tête du transcrit porte la session, et "
                 "sans elle l'amorce écrirait des lignes que le panneau ne montre nulle part")
            dire(abs(propositions.ouvertes()[0]["quand"]
                     - (dossier / "2026-11-20_0900_palier.md").stat().st_mtime) < 2,
                 "datée du jour où elle a été faite, pas du jour où on l'a relue")
            dire(all("veille en deux temps" not in t for t in textes),
                 "au-delà de dix jours, on laisse dormir : ça a sûrement été fait ou oublié")

            # Le piège qui ferait détester la liste : on écarte dix propositions à la main,
            # on relance l'agent le lendemain, et elles sont toutes revenues.
            propositions.marquer(propositions.ouvertes()[0]["cle"], "ecartee")
            dire(propositions.amorcer() == 0 and propositions.compter() == 0,
                 "l'amorce ne repasse jamais : ce qui a été écarté reste écarté")
        finally:
            propositions.FICHIER, config.JOURNAL_DIR = anciens


def l_amorce_se_plafonne():
    print("\n=== et elle se plafonne : une liste de quatre-vingts lignes ne se traite pas ===")
    with tempfile.TemporaryDirectory() as d:
        dossier = Path(d)
        anciens = propositions.FICHIER, config.JOURNAL_DIR
        propositions.FICHIER = dossier / "propositions.json"
        config.JOURNAL_DIR = str(dossier)
        try:
            for i in range(20):
                (dossier / f"2026-11-{i + 1:02d}_0900_projet{i}.md").write_text(
                    "## 09:00 — claude\n"
                    f"Je propose de reprendre le chantier numéro {i} des pastilles de mesure.\n",
                    encoding="utf-8")
            n = propositions.amorcer(plafond=5)
            dire(n == 5, f"cinq au plus, pas vingt → {n}")
            # Les PLUS RÉCENTES : le dernier bilan non lu est celui qui compte encore.
            textes = " ".join(p["texte"] for p in propositions.ouvertes())
            dire("numéro 19" in textes and "numéro 0" not in textes,
                 "et ce sont les dernières, pas les premières trouvées")
        finally:
            propositions.FICHIER, config.JOURNAL_DIR = anciens


def l_agent_amorce_au_demarrage():
    print("\n=== et l'agent la déclenche au lancement, sans attendre quoi que ce soit ===")
    source = (Path(__file__).parent / "agent.py").read_text(encoding="utf-8")
    dire("propositions.amorcer" in source,
         "l'amorce est branchée dans l'agent — sinon elle n'arrive jamais")
    debut = source.index("async def entrypoint")
    avant = source[debut:source.index("await worker.start()", debut)]
    dire("propositions.amorcer" in avant,
         "et avant le lancement du worker : la page lit la liste bien avant lui")


async def principal():
    on_reconnait_ce_qui_propose()
    une_proposition_a_un_etat()
    ce_qui_est_tranche_reste_consultable()
    demander_une_proposition_la_solde()
    un_compte_rendu_dit_ce_qu_il_a_fait()
    une_ligne_d_un_seul_mot_ne_se_ferme_pas_toute_seule()
    ce_que_le_tour_a_fait_quitte_la_liste()
    on_ne_ferme_pas_la_proposition_du_projet_d_a_cote()
    un_tour_qui_ne_fait_rien_ne_ferme_rien()
    l_arbitre_lit_les_verdicts_par_leur_numero()
    l_agent_ferme_ce_que_son_tour_vient_de_faire()
    await l_arbitre_ferme_ce_qu_il_reconnait_et_garde_le_reste()
    await une_feature_developpee_disparait_de_la_liste()
    une_ligne_dit_la_tache_et_pas_le_recit()
    une_ligne_se_reecrit_sans_changer_d_identite()
    la_reecriture_ne_reattribue_jamais_une_ligne_a_une_autre()
    chaque_conversation_a_sa_liste()
    chaque_ligne_garde_le_passage_d_ou_elle_vient()
    ce_qui_est_retenu_se_rattache_a_la_conversation_reprise()
    une_question_sans_reponse_se_reconnait()
    une_question_gardee_porte_son_genre()
    await le_serveur_sert_la_liste_et_la_tranche()
    l_agent_note_et_solde_sans_jamais_tomber()
    l_agent_garde_la_question_qu_on_n_a_pas_honoree()
    une_ligne_est_une_fiche_ou_n_est_pas_une_tache()
    une_fiche_s_ecrit_sans_changer_d_identite()
    ce_qui_n_etait_pas_une_tache_quitte_la_liste_sans_revenir()
    await l_agent_fiche_ce_qu_il_a_retenu()
    je_lis_la_liste_et_je_sais_quoi_en_faire()
    la_page_surligne_ce_que_le_registre_retient()
    l_amorce_relit_l_historique_une_seule_fois()
    l_amorce_se_plafonne()
    l_agent_amorce_au_demarrage()
    print(f"\n{'TOUT VERT' if ok else 'DES ECHECS'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(principal()))
