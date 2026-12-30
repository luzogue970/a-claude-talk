#!/usr/bin/env python3
"""Le garde-fou des crédits : ce qu'on ne peut pas choisir, et quand on s'arrête pour demander.

Ce qui serait cassé pour moi si ces tests tombaient : je poserais « Fable » et « ultracode »
ensemble sans que rien ne m'arrête, et une poignée de tours videraient des crédits que le
forfait ne plafonne pas — Fable se paie à part, ultracode lance plusieurs agents sur le même
tour. Le compte serait à sec avant que la première carte du tableau ne vire au rouge.

La règle vit en double, ici en Python et dans `server/src/reglages-talk.js` côté tableau,
parce que les portes sont indépendantes : la voix et la page de conversation passent par
`config.refus_du_couple`, le fichier de réglages généraux passe par le tableau. `test-reglages`
vérifie que les deux disent la même chose, en appelant vraiment ce fichier-ci.
"""

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

# La reprise automatique coupee dans mes vrais reglages ne doit pas faire rougir cette suite.
os.environ["VOIX_REPRISE_AUTO"] = "1"

ok = True


def dire(bon, texte):
    global ok
    ok = ok and bon
    print(f"  {'OK  ' if bon else 'ECHEC'} {texte}")


class TableauMuet:
    """Retient ce que l'agent aurait publié, pour qu'on puisse lire ce qu'il a dit."""

    def __init__(self):
        self.lignes = []

    def publier(self, genre, **donnees):
        self.lignes.append((genre, donnees))

    def textes(self):
        return " | ".join(str(d.get("texte", "")) for _, d in self.lignes)


class ClientDouble:
    def __init__(self):
        self.modeles = []

    async def set_model(self, identifiant):
        self.modeles.append(identifiant)


class ClientQuiRefuse(ClientDouble):
    """Un SDK qui refuse la bascule elle-même, comme le vrai le fait quand le compte est
    à sec : la demande part, l'autre bout répond 429, rien n'a changé."""

    def __init__(self, message):
        super().__init__()
        self.message = message

    async def set_model(self, identifiant):
        self.modeles.append(identifiant)
        raise Exception(self.message)


async def changer_effort_sans_sdk(w, cle, construits=None, panne=""):
    """Changer d'effort reconstruit le client : on double le SDK, pas la regle.

    `panne` fait echouer la reconnexion, comme le vrai SDK le fait quand Claude Code ne
    retrouve pas la session a reprendre."""
    import worker as module_worker

    class ClientReconstruit(ClientDouble):
        def __init__(self, options):
            super().__init__()
            if construits is not None:
                construits.append(options)

        async def connect(self):
            if panne:
                raise Exception(panne)

        async def disconnect(self):
            pass

    ancien = module_worker.ClaudeSDKClient
    module_worker.ClaudeSDKClient = ClientReconstruit
    try:
        return await w.changer_effort(cle)
    finally:
        module_worker.ClaudeSDKClient = ancien


# ─── TU : la règle, sans session ni réseau ──────────────────────────────────

def le_couple_qui_vide_le_compte_est_nomme():
    import config
    print("\n=== Fable en ultracode : refusé, et dit en clair ===")
    refus = config.refus_du_couple("fable", "ultracode")
    dire(bool(refus), "le couple est refusé")
    dire("crédits" in refus, "le refus dit POURQUOI — sinon on le prend pour une panne")
    dire(config.refus_du_couple("claude-fable-5-2", "ultracode") == refus,
         "refusé aussi sous son identifiant complet : les réglages généraux l'écrivent ainsi")

    print("\n=== tout le reste passe : on refuse un couple, pas un modèle ===")
    dire(not config.refus_du_couple("fable", "max"),
         "Fable au maximum d'effort reste possible — c'est un seul agent")
    dire(not config.refus_du_couple("fable", "xhigh"), "Fable en très élevé aussi")
    dire(not config.refus_du_couple("opus", "ultracode"),
         "ultracode sur Opus reste possible — Opus se paie dans le forfait")
    dire(not config.refus_du_couple("haiku", "ultracode"), "… et sur Haiku")
    dire(not config.refus_du_couple("", ""), "deux cases vides ne refusent rien")
    dire(not config.refus_du_couple("modele-inventé", "effort-inventé"),
         "ce qu'on ne connaît pas ne déclenche pas un refus au hasard")


def au_demarrage_la_session_s_ouvre_quand_meme():
    """Une session qui refuse de démarrer coûte plus cher qu'une session un cran plus bas."""
    import subprocess
    print("\n=== le couple posé au lancement redescend l'effort, il n'empêche pas de démarrer ===")
    code = ("import sys; sys.path.insert(0, 'voix'); import config; "
            "print(config.WORKER_EFFORT)")
    lance = lambda env: subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True,
        cwd=str(Path(__file__).parent.parent), env=env).stdout.strip()
    import os
    base = dict(os.environ)
    base.pop("VOIX_WORKER_MODEL", None)
    base.pop("VOIX_WORKER_EFFORT", None)
    pire = dict(base, VOIX_WORKER_MODEL="claude-fable-5-2", VOIX_WORKER_EFFORT="ultracode")
    dire(lance(pire) == "xhigh",
         "Fable + ultracode au lancement : l'effort redescend à très élevé, la session s'ouvre")
    garde = dict(base, VOIX_WORKER_MODEL="claude-opus-5-6", VOIX_WORKER_EFFORT="ultracode")
    dire(lance(garde) == "ultracode", "ultracode sur Opus au lancement n'est pas touché")
    autre = dict(base, VOIX_WORKER_MODEL="claude-fable-5-2", VOIX_WORKER_EFFORT="max")
    dire(lance(autre) == "max", "Fable au maximum n'est pas touché non plus")


# ─── TI : les deux portes de la session refusent vraiment ───────────────────

def les_deux_portes_refusent():
    import config
    from worker import Worker

    async def essai():
        print("\n=== la porte du modèle : on est en ultracode, on demande Fable ===")
        w = Worker.__new__(Worker)
        w.client = ClientDouble()
        w._tableau = TableauMuet()
        w.refus_credits = ""
        w.effort = "ultracode"
        w.modele = config.MODELES["opus"][0]
        w._modele_base = w.modele
        w._rendre_apres_tour = False
        dit = await w.changer_modele("fable")
        dire(dit == "", "le changement est refusé")
        dire(w.modele == config.MODELES["opus"][0], "le modèle courant n'a pas bougé")
        dire(w.client.modeles == [], "et rien n'est parti au SDK")
        dire("crédits" in w.refus_credits, "la raison est gardée, pour que la voix la dise")
        dire("crédits" in w._tableau.textes(), "… et écrite dans le journal de la page")

        print("\n=== la même porte laisse passer ce qui est légitime ===")
        w.refus_credits = ""
        dit = await w.changer_modele("haiku")
        dire(dit.startswith("Haiku"), "Haiku en ultracode passe")
        dire(w.client.modeles == [config.MODELES["haiku"][0]], "et part bien au SDK")

        print("\n=== la porte de l'effort : on est sur Fable, on demande ultracode ===")
        w = Worker.__new__(Worker)
        w.client = ClientDouble()
        w._tableau = TableauMuet()
        w.refus_credits = ""
        w.effort = "medium"
        w.modele = config.MODELES["fable"][0]
        w.occupe = False
        dit = await w.changer_effort("ultracode")
        dire(dit == "", "le changement est refusé")
        dire(w.effort == "medium", "le niveau courant n'a pas bougé")
        dire("crédits" in w.refus_credits, "la raison est gardée")

        print("\n=== et l'effort se juge sur le nom du niveau, pas sur ce qu'il envoie au SDK ===")
        dire(config.effort_sdk("ultracode") == "xhigh",
             "ultracode s'envoie en xhigh — d'où le piège")
        w.refus_credits = ""
        w._pompe = None
        w.session_id = None
        w.reprise = None
        w._can_use_tool = None
        dit = await changer_effort_sans_sdk(w, "xhigh")
        dire(dit != "", "« très élevé » sur Fable passe : c'est un seul agent")
        dire(w.effort == "xhigh", "et le niveau est bien posé")

    asyncio.run(essai())


def ultracode_reste_ultracode():
    """Un bug trouvé en posant ce garde-fou : `self.effort` retenait le niveau SDK.

    Mesuré en lisant le code : `changer_effort` écrivait `self.effort = niveau`, donc passer
    en ultracode y rangeait « xhigh ». Invisible sur les cinq autres niveaux, où la clé vaut
    le niveau. Conséquences réelles : les consignes ultracode ne partaient jamais au worker,
    le sélecteur de la page retombait sur « très élevé » tout seul — et ce garde-fou-ci
    n'aurait rien vu, puisqu'il demande à self.effort si on est en ultracode.
    """
    import config
    from worker import Worker

    async def essai():
        print("\n=== rester en ultracode, c'est le savoir ===")
        w = Worker.__new__(Worker)
        w.client = ClientDouble()
        w._tableau = TableauMuet()
        w._pompe = None
        w.refus_credits = ""
        w.effort = "medium"
        w.modele = config.MODELES["opus"][0]
        w.occupe = False
        w.session_id = None
        w.reprise = None
        w._can_use_tool = None
        construits = []
        dit = await changer_effort_sans_sdk(w, "ultracode", construits)
        dire(dit != "", "le passage en ultracode est accepté sur Opus")
        dire(w.effort == "ultracode",
             "et l'agent SAIT qu'il y est — il retenait « xhigh », donc il l'oubliait")
        dire(bool(construits) and getattr(construits[0], "effort", "") == "xhigh",
             "ce qui part au SDK reste « xhigh » : lui ne connaît pas ultracode")
        dire(bool(config.refus_du_couple(config.cle_du_modele(w.modele), w.effort)) is False
             and bool(config.refus_du_couple("fable", w.effort)),
             "et le garde-fou peut enfin voir qu'on y est")

    asyncio.run(essai())



# ═══════════════════════════════════════════════════════════════════════════
# Des crédits épuisés n'arrêtent pas la conversation : elle repart en Opus.
#
# Ce qui serait cassé pour moi : je dicte une demande sur Fable, les crédits tombent à sec
# au milieu, et la conversation s'arrête net. Je ne m'en aperçois qu'en reprenant le
# téléphone — une demi-journée plus tard — devant un tour mort qui ne dit rien d'autre que
# « je me suis arrêté avant d'avoir fini ».
#
# C'est une panne DIFFÉRENTE du mur de quota traité en 1.50, et l'écart est tout le sujet :
# une fenêtre de forfait se rouvre à une heure écrite, donc attendre a un sens. Des crédits
# achetés ne se rechargent pas tout seuls — attendre, c'est attendre pour toujours.
# ═══════════════════════════════════════════════════════════════════════════


def fausse_limite(**champs):
    """Ce que le SDK publie quand une limite bouge. Doublé ici, parce qu'on vérifie une
    LECTURE : les noms de champs viennent de `RateLimitInfo`, pas d'une supposition."""
    class Info:
        pass
    info = Info()
    for cle, valeur in champs.items():
        setattr(info, cle, valeur)

    class Evenement:
        rate_limit_info = info
    return Evenement()


# ─── TU : reconnaître la panne, et elle seule ───────────────────────────────

def des_credits_a_sec_ne_se_confondent_pas_avec_un_quota_plein():
    import worker as W
    print("\n=== reconnaître « plus de crédits » et ne pas le prendre pour un 429 ===")
    dire(W.credits_a_sec(W.Journal(credits="le dépassement est désactivé")),
         "ce que le CLI a dit lui-même du dépassement suffit — c'est le signe le plus sûr")
    dire(W.credits_a_sec(W.Journal(api_statut=402)),
         "un 402 ne veut dire qu'une chose : la facturation a refusé")
    dire(W.credits_a_sec(W.Journal(erreurs=["Insufficient credit balance"])),
         "et l'erreur en texte est rattrapée : la panne du 429 est déjà arrivée ainsi")
    dire(W.credits_a_sec(W.Journal(erreurs=["crédits épuisés"])),
         "en français aussi, accents compris")
    dire(not W.credits_a_sec(W.Journal(api_statut=429)),
         "mais un 429 n'en est PAS un : lui se rouvre à une heure connue, on l'attend")
    dire(not W.credits_a_sec(W.Journal(fin="error_during_execution",
                                       erreurs=["connection reset by peer"])),
         "ni une liaison coupée : elle se reprend telle quelle")
    dire(not W.credits_a_sec(W.Journal(fin="success")), "ni un tour qui a réussi")


def le_sdk_annonce_le_depassement_et_on_le_lit():
    import worker as W
    print("\n=== ce que le SDK publie du hors-forfait est lu, pas deviné ===")
    w = W.Worker.__new__(W.Worker)
    w.journal, w._tableau = W.Journal(), TableauMuet()
    w._credits_vus = ""

    dire(w._lire_les_credits(fausse_limite(status="allowed", resets_at=0).rate_limit_info) == "",
         "une fenêtre qui va bien ne déclenche rien")
    raison = w._lire_les_credits(
        fausse_limite(overage_status="rejected",
                      overage_disabled_reason="Overage is disabled for this organization"
                      ).rate_limit_info)
    dire("crédits" in raison and "Overage is disabled" in raison,
         f"le refus est dit en français, avec le détail du SDK entre parenthèses — "
         f"« {raison} » : cette phrase-là finit dite à voix haute")
    dire(w.journal.credits == raison and w._credits_vus == raison,
         "posé sur le tour ET sur la session : l'événement arrive souvent un tour trop tôt")
    dire("crédits" in w._tableau.textes(),
         "et ça part dans le journal, au lieu d'arriver comme une panne sans nom")

    w2 = W.Worker.__new__(W.Worker)
    w2.journal, w2._tableau, w2._credits_vus = W.Journal(), TableauMuet(), ""
    autre = w2._lire_les_credits(
        fausse_limite(status="rejected", rate_limit_type="overage").rate_limit_info)
    dire(bool(autre),
         "l'autre forme — un refus dont le type est « overage » — dit la même nouvelle")
    dire("crédit" in autre,
         f"et sans raison fournie, on en met une qui se comprend — « {autre} »")


def on_ne_bascule_que_quand_ca_repare_quelque_chose():
    import config
    import worker as W
    print("\n=== la bascule ne part que là où elle peut servir ===")

    def agent(modele, credits_vus="", bascules=0, **journal):
        w = W.Worker.__new__(W.Worker)
        w.modele = config.MODELES[modele][0]
        w._credits_vus = credits_vus
        return w, W.Journal(bascules=bascules, **journal)

    w, mort = agent("fable", credits=" plus de crédits")
    dire(w._bascule_de_credits(mort) == W.MODELE_DE_SECOURS,
         f"sur Fable, crédits à sec : on repart en {W.MODELE_DE_SECOURS}")

    w, mort = agent("fable", credits_vus="plus de crédits")
    dire(w._bascule_de_credits(mort) == W.MODELE_DE_SECOURS,
         "entendu au tour d'AVANT, ça compte encore : le refus précède souvent la mort")

    w, mort = agent("opus", credits_vus="plus de crédits", api_statut=402)
    dire(w._bascule_de_credits(mort) is None,
         "sur Opus, rien à faire : le forfait le paie, changer de modèle ne répare rien — "
         "et c'est CE test qui empêche la boucle infinie")

    w, mort = agent("fable", credits="plus de crédits", bascules=W.BASCULES_MAX)
    dire(w._bascule_de_credits(mort) is None,
         f"une seule bascule par demande ({W.BASCULES_MAX}), sinon on tourne en rond")

    w, mort = agent("fable", api_statut=429)
    dire(w._bascule_de_credits(mort) is None,
         "un mur de quota sur Fable n'est pas une panne de crédits : il s'attend")

    dire(W.MODELE_DE_SECOURS in config.MODELES
         and not config.cle_de_modele_hors_forfait(W.MODELE_DE_SECOURS),
         "et le modèle de secours est bien dans le forfait — sinon il manquerait aussi")


def on_repart_haut_et_jamais_plus_bas():
    import config
    import worker as W
    print("\n=== « à un niveau élevé », et ce que ça veut dire exactement ===")

    def a(effort, ultracode=False):
        w = W.Worker.__new__(W.Worker)
        w.effort, w._ultracode_voulu = effort, ultracode
        return w._effort_de_secours()

    dire(a("medium") == W.EFFORT_DE_SECOURS,
         f"on remonte à « {W.EFFORT_DE_SECOURS} » : une panne de facturation ne doit pas "
         "se payer d'une réponse moins bonne")
    dire(a("low") == W.EFFORT_DE_SECOURS, "depuis le plus bas aussi")
    dire(a("max") == "max",
         "mais on ne REDESCEND pas quelqu'un qui avait choisi le maximum")
    dire(a("xhigh") == W.EFFORT_DE_SECOURS, "déjà au bon niveau, on n'y touche pas")
    dire(a("medium", ultracode=True) == config.ULTRACODE,
         "ultracode seulement s'il avait été demandé — et c'est Fable qui l'avait fait "
         "refuser, donc le souhait devient exauçable en partant")
    dire(config.EFFORT_AUTO is not None
         and config.ULTRACODE in __import__("complexite").JAMAIS_AUTO,
         "l'ajustement automatique, lui, ne peut jamais le poser tout seul")


def en_ultracode_on_tranche_au_lieu_de_demander():
    """Un ultracode lancé le soir ne doit pas être arrêté par une question.

    Mesuré le 8 décembre 2026 sur osu : un chantier lancé en ultracode s'était arrêté sur
    des questions posées à quelqu'un qui dormait — le travail reprenait le lendemain à la
    main. Une question au milieu d'un travail autonome coûte une nuit ; une hypothèse écrite
    dans le commit coûte une relecture. La retenue ne porte donc plus que sur ce qui est
    vraiment destructeur et difficile à défaire, et même là on ne DEMANDE pas : on fait le
    reste et on le signale à la fin."""
    import config
    from worker import Worker

    print("\n=== en ultracode, on avance : une question, c'est le chantier arrêté ===")
    w = Worker.__new__(Worker)
    w.effort, w.modele = "ultracode", config.MODELES["opus"][0]
    w.session_id = w.reprise = w._can_use_tool = None

    consignes = w._consignes("ultracode")
    dire("poser une question" in consignes,
         "l'agent sait qu'il ne doit pas s'arrêter pour demander")
    dire("DESTRUCTRICE" in consignes,
         "et il sait ce qui l'arrête vraiment : l'action destructrice, pas l'ambiguïté")
    dire("poser une question" not in w._consignes("xhigh"),
         "hors ultracode, rien ne change : quelqu'un est devant l'écran")

    # TI : la consigne doit atteindre le SDK, pas seulement exister dans la classe.
    ajout = w._options("ultracode").system_prompt["append"]
    dire("poser une question" in ajout,
         "la consigne part vraiment dans le prompt système du client")
    dire("poser une question" not in w._options("xhigh").system_prompt["append"],
         "et seulement en ultracode")


def les_trois_compteurs_ne_se_melangent_pas():
    import worker as W
    print("\n=== trois pannes, trois budgets : les mélanger, c'est ne jamais s'arrêter ===")

    async def essai():
        w = W.Worker.__new__(W.Worker)
        w.client, w.occupe, w.arret_demande = ClientQuiRecoit(), False, False
        w.pompe_morte, w._tableau = False, TableauMuet()
        w._veilleur, w._dernier_signe = None, 0.0
        w.journal = W.Journal()
        w._paliers_dits = set()

        mort = W.Journal(question="compile le projet", relances=1, murs=0, bascules=0)
        await w.envoyer("(reprise)", reprise=mort, bascule=True)
        dire(w.journal.bascules == 1, "la bascule a son propre compteur")
        dire(w.journal.relances == 1,
             "et elle ne mange PAS une reprise rapide : la coupure suivante en aura besoin")
        dire(w.journal.murs == 0, "ni une attente de mur")
        dire(w.journal.question == "compile le projet",
             "le bilan parlera toujours de ce que j'ai demandé")

    asyncio.run(essai())


# ─── TI : la bascule agit vraiment sur la session ───────────────────────────

class ClientQuiRecoit(ClientDouble):
    def __init__(self):
        super().__init__()
        self.recus = []

    async def query(self, texte):
        self.recus.append(texte)

    async def connect(self):
        pass

    async def disconnect(self):
        pass


def la_bascule_change_vraiment_de_modele_et_repart():
    import config
    import worker as W
    print("\n=== la conversation repart toute seule, sur un autre modèle ===")

    async def essai():
        w = W.Worker.__new__(W.Worker)
        w.client = ClientQuiRecoit()
        w._tableau = TableauMuet()
        w.modele = config.MODELES["fable"][0]
        w._modele_base = config.MODELES["fable"][0]
        w._rendre_apres_tour = True
        w.effort, w._ultracode_voulu = "medium", False
        w.occupe, w.arret_demande, w.pompe_morte = False, False, False
        w._credits_vus = "les crédits hors forfait sont épuisés"
        w.journal, w.events = W.Journal(), asyncio.Queue()
        w._veilleur, w._dernier_signe, w._paliers_dits = None, 0.0, set()
        w.refus_credits = ""
        w.session_id, w.reprise, w._can_use_tool = None, None, None
        w._fond, w._agents, w._fond_du_tour, w._attente_fond = {}, {}, set(), {}
        w._suivis = {}
        w._pompe = None

        mort = W.Journal(question="corrige le bug de reprise",
                         credits="les crédits hors forfait sont épuisés",
                         fin="error_during_execution")

        async def sans_sdk():
            import worker as module_worker

            class Reconstruit(ClientQuiRecoit):
                def __init__(self, options):
                    super().__init__()

            ancien = module_worker.ClaudeSDKClient
            module_worker.ClaudeSDKClient = Reconstruit
            try:
                await w._changer_et_reprendre(mort, W.MODELE_DE_SECOURS)
            finally:
                module_worker.ClaudeSDKClient = ancien

        await sans_sdk()

        dire(w.modele == config.MODELES["opus"][0],
             "la session tourne maintenant sur Opus, sans que j'aie touché à rien")
        dire(w._modele_base == w.modele,
             "et Opus devient la BASE : sinon le premier emprunt temporaire suivant "
             "rendrait la main à Fable, c'est-à-dire au mur qu'on vient de contourner")
        dire(w._rendre_apres_tour is False, "rien n'est prévu pour y revenir en fin de tour")
        dire(w.effort == W.EFFORT_DE_SECOURS,
             f"et on repart à « {W.EFFORT_DE_SECOURS} », pas au niveau d'avant")
        dire(w.occupe is True and w.journal.bascules == 1,
             "le tour est reparti, et il sait que c'est sa bascule")
        dire(w.journal.question == "corrige le bug de reprise",
             "sur MA demande, pas sur la phrase technique de reprise")
        reprises = [d for g, d in w._tableau.lignes if g == "reprise_auto"]
        dire(len(reprises) == 1 and reprises[0].get("bascule") is True,
             "la page le montre comme une bascule, pas comme une énième reprise")
        dit = reprises[0].get("texte", "") if reprises else ""
        dire("Opus" in dit and "crédit" in dit.lower(),
             f"et la ligne dit pourquoi ET sur quoi on repart — « {dit} »")
        dire(reprises and reprises[0].get("attente") == 0,
             "sans annoncer d'heure : il n'y a rien à attendre, c'est tout l'écart "
             "avec le mur de quota")
        dire(bool(w.client.recus), "la demande est effectivement repartie vers Claude")

    asyncio.run(essai())


def le_choix_entre_attendre_et_changer_se_fait_dans_le_bon_ordre():
    import config
    import worker as W
    print("\n=== crédits d'abord, mur ensuite : un tour Fable mort porte souvent les deux ===")

    async def essai():
        w = W.Worker.__new__(W.Worker)
        w.modele = config.MODELES["fable"][0]
        w._credits_vus, w.arret_demande, w.quota = "", False, None
        w._tableau = TableauMuet()

        lances = []

        async def bascule(mort, cle):
            lances.append(("bascule", cle))

        async def attendre(mort, attente=None, decidee=False):
            lances.append(("attendre", attente))

        w._changer_et_reprendre, w._reprendre = bascule, attendre

        import time as _t
        deux = W.Journal(question="x", fin="error_during_execution", api_statut=429,
                         credits="plus de crédits", remise_a_zero=_t.time() + 3600)
        dire(w._relancer_ou_finir(deux, False) is True, "on repart, dans les deux cas")
        await asyncio.sleep(0)  # la reprise part en tâche : il faut la laisser démarrer
        dire(lances and lances[0][0] == "bascule",
             "mais c'est la BASCULE qui part : attendre la réouverture d'une fenêtre "
             "ne rendrait pas les crédits")

        lances.clear()
        w2 = W.Worker.__new__(W.Worker)
        w2.modele = config.MODELES["opus"][0]
        w2._credits_vus, w2.arret_demande, w2.quota = "", False, None
        w2._tableau = TableauMuet()
        w2._changer_et_reprendre, w2._reprendre = bascule, attendre
        mur = W.Journal(question="x", fin="error_during_execution", api_statut=429,
                        remise_a_zero=_t.time() + 3600)
        dire(w2._relancer_ou_finir(mur, False) is True, "un vrai mur repart aussi")
        await asyncio.sleep(0)
        dire(lances and lances[0][0] == "attendre",
             "et lui ATTEND : rien n'a changé pour la panne de 1.50")

    asyncio.run(essai())


def revenir_a_fable_a_la_main_oublie_le_refus():
    import config
    import worker as W
    print("\n=== un compte rechargé n'est pas condamné pour le reste de la session ===")

    async def essai():
        w = W.Worker.__new__(W.Worker)
        w.client = ClientQuiRecoit()
        w._tableau = TableauMuet()
        w.modele = config.MODELES["opus"][0]
        w._modele_base = config.MODELES["opus"][0]
        w.effort, w.refus_credits = "xhigh", ""
        w._credits_vus = "les crédits hors forfait sont épuisés"
        await w.changer_modele("fable", temporaire=False)
        dire(w._credits_vus == "",
             "y revenir à la main efface le refus entendu tout à l'heure : sans ça, la "
             "première panne venue rebasculerait sur Opus sans raison")

    asyncio.run(essai())


# ─── TF : le parcours tel que je le vis ─────────────────────────────────────

def je_dicte_sur_fable_les_credits_lachent_et_ca_continue():
    """« Je dicte, les crédits tombent à sec, et la conversation continue toute seule. »

    Le parcours entier dans la vraie pompe : un tour qui meurt sur un refus de dépassement,
    la bascule, et le tour suivant qui aboutit. Ce que je dois constater : UN seul bilan,
    celui de la réponse — pas un échec suivi d'un silence.
    """
    import config
    import worker as W
    from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock
    try:
        from claude_agent_sdk import RateLimitEvent
    except ImportError:
        print("\n(le SDK installé ne publie pas RateLimitEvent — parcours sauté)")
        return

    print("\n=== fonctionnel : je dicte sur Fable, et ça finit sur Opus ===")

    class ClientScenarise:
        def __init__(self, scenes):
            self.scenes = [list(s) for s in scenes]
            self.envoyes, self.file = [], asyncio.Queue()

        async def connect(self):
            pass

        async def disconnect(self):
            pass

        async def set_model(self, identifiant):
            pass

        async def query(self, texte):
            self.envoyes.append(texte)
            for m in (self.scenes.pop(0) if self.scenes else []):
                await self.file.put(m)

        async def receive_messages(self):
            while True:
                yield await self.file.get()

    def fin(subtype="success", api=None, texte=None):
        return ResultMessage(subtype=subtype, duration_ms=10, duration_api_ms=5,
                             is_error=subtype != "success", num_turns=1, session_id="s",
                             total_cost_usd=0.0, errors=([texte] if texte else []),
                             api_error_status=api)

    async def parcours():
        tab = TableauMuet()
        w = W.Worker(tableau=tab)
        w.modele = config.MODELES["fable"][0]
        w._modele_base = config.MODELES["fable"][0]
        w.effort = "medium"
        limite = RateLimitEvent(
            rate_limit_info=type("I", (), {
                "status": "rejected", "resets_at": 0, "rate_limit_type": "overage",
                "overage_status": "rejected",
                "overage_disabled_reason": "Overage limit reached"})(),
            uuid="u-1", session_id="s")
        client = ClientScenarise([
            [limite, fin("error_during_execution", texte="overage rejected")],
            [AssistantMessage(content=[TextBlock(text="voilà, c'est corrigé")], model="opus"),
             fin("success")],
        ])
        w.client = client

        import worker as module_worker
        ancien = module_worker.ClaudeSDKClient
        module_worker.ClaudeSDKClient = lambda options: client
        pompe = asyncio.create_task(w._drainer())
        recu = []

        async def ecouter():
            while True:
                recu.append(await w.events.get())

        oreille = asyncio.create_task(ecouter())
        try:
            await w.envoyer("corrige le bug de reprise")
            fini = asyncio.get_running_loop().time() + 5.0
            while asyncio.get_running_loop().time() < fini:
                if any(g == "fin" for g, _ in recu):
                    break
                await asyncio.sleep(0.01)
        finally:
            oreille.cancel()
            pompe.cancel()
            module_worker.ClaudeSDKClient = ancien

        fins = [j for g, j in recu if g == "fin"]
        dire(len(fins) == 1,
             f"je n'entends qu'UN bilan, pas un échec puis plus rien ({len(fins)})")
        dire(fins and fins[0].fin == "success",
             "et c'est celui du tour qui a abouti — la conversation est allée au bout")
        dire(fins and fins[0].question == "corrige le bug de reprise",
             "il parle de ma demande, pas de la phrase technique de reprise")
        dire(fins and fins[0].bascules == 1, "il garde la trace qu'on a changé de modèle")
        dire(w.modele == config.MODELES["opus"][0],
             "la conversation tourne maintenant sur Opus, sans un geste de ma part")
        dire(w.effort == W.EFFORT_DE_SECOURS,
             f"et à « {W.EFFORT_DE_SECOURS} » : un niveau élevé, comme demandé")
        genres = [g for g, _ in tab.lignes]
        dire("reprise_auto" in genres,
             "la page montre la bascule au lieu de la subir en silence")
        dire("attente_quota" not in genres,
             "et SURTOUT elle n'annonce aucun rendez-vous : des crédits ne se rouvrent pas")
        dire(len(client.envoyes) == 2, "Claude a bien reçu une deuxième demande")

    asyncio.run(parcours())



def le_refus_du_sdk_se_dit_au_lieu_de_tomber():
    """Mesuré le 19 décembre 2026 : demander Fable depuis la page d'une conversation a rendu
    « Exception: API error: 429 Usage credits are required for this model · model not
    changed », remontée brute jusqu'au répartiteur de commandes. Ce qui serait cassé pour
    moi : je touche le sélecteur de modèle, rien ne change, et rien ne me dit pourquoi —
    « commande « modele » en echec » et une trace, ou le silence complet côté voix.
    """
    import config
    from worker import Worker

    async def essai():
        print("\n=== le SDK refuse la bascule : on le DIT, on ne tombe pas ===")
        w = Worker.__new__(Worker)
        w.client = ClientQuiRefuse(
            "API error: 429 Usage credits are required for this model · model not changed")
        w._tableau = TableauMuet()
        w.refus_credits = ""
        w._credits_vus = ""
        w.effort = "medium"
        w.modele = config.MODELES["opus"][0]
        w._modele_base = w.modele
        w._rendre_apres_tour = False
        dit = await w.changer_modele("fable", temporaire=False)
        dire(dit == "", "le changement ne rend aucun libellé : il n'a pas eu lieu")
        dire(w.modele == config.MODELES["opus"][0],
             "la conversation tourne toujours sur le modèle d'avant")
        dire("crédits" in w.refus_credits,
             "la raison parle de crédits, pas de « modèle inconnu »")
        dire("Fable" in w.refus_credits, "… et nomme le modèle que je venais de demander")
        dire("crédits" in w._tableau.textes(),
             "la page le lit dans son journal au lieu d'une trace Python")
        genres = [g for g, _ in w._tableau.lignes]
        dire("modele" not in genres,
             "et SURTOUT rien n'annonce une bascule qui n'a pas eu lieu")

        print("\n=== une panne qui n'est pas un refus de crédits se dit aussi ===")
        w.client = ClientQuiRefuse("API error: 500 internal")
        w._tableau = TableauMuet()
        w.refus_credits = ""
        dit = await w.changer_modele("haiku")
        dire(dit == "", "pas de libellé non plus")
        dire(w.refus_credits and "crédits" not in w.refus_credits,
             "la raison est dite, mais elle n'invente pas une histoire de crédits")
        dire("500" in w.refus_credits, "elle porte ce que l'autre bout a répondu")

        print("\n=== et quand le SDK accepte, rien de tout ça ne se déclenche ===")
        w.client = ClientDouble()
        w._tableau = TableauMuet()
        w.refus_credits = ""
        dit = await w.changer_modele("haiku")
        dire(dit.startswith("Haiku"), "le libellé revient")
        dire(w.refus_credits == "", "aucun refus en mémoire")
        dire(w.modele == config.MODELES["haiku"][0], "et le modèle courant a bien bougé")

    asyncio.run(essai())



def une_reconstruction_ratee_ne_tue_pas_le_tour():
    """Mesuré le 19 décembre 2026, suite `boucle`, en plein tour : l'ajustement automatique
    de l'effort a reconstruit la liaison, Claude Code a répondu « No conversation found with
    session ID », et l'exception est remontée jusqu'au nœud qui produit la réponse. Ce qui
    serait cassé pour moi : je pose une demande, l'agent décide tout seul de monter d'un
    cran, et ma demande meurt — pas de réponse, pas d'explication, juste une trace.
    """
    import config
    from worker import Worker

    async def essai():
        print("\n=== la liaison refuse de se reconstruire : on reste au niveau d'avant ===")
        w = Worker.__new__(Worker)
        ancien = ClientDouble()
        w.client = ancien
        w._tableau = TableauMuet()
        w._pompe = None
        w.refus_credits = ""
        w.effort = "medium"
        w.modele = config.MODELES["opus"][0]
        w.occupe = False
        w.session_id = None
        w.reprise = None
        w._can_use_tool = None
        w._ultracode_voulu = False
        dit = await changer_effort_sans_sdk(
            w, "high", panne="No conversation found with session ID: aeca87c7")
        dire(dit == "", "aucun libellé : le changement n'a pas eu lieu")
        dire(w.effort == "medium", "le niveau courant n'a pas bougé")
        dire(w.client is ancien, "et la conversation parle toujours au client d'avant")
        dire("effort" in w._tableau.textes() or "inchangé" in w._tableau.textes(),
             "la page l'apprend par son journal, pas par une trace Python")
        dire("aeca87c7" in w._tableau.textes(),
             "… avec ce que l'autre bout a dit, pour qu'on sache quoi chercher")

    asyncio.run(essai())


def main():
    le_couple_qui_vide_le_compte_est_nomme()
    au_demarrage_la_session_s_ouvre_quand_meme()
    les_deux_portes_refusent()
    le_refus_du_sdk_se_dit_au_lieu_de_tomber()
    ultracode_reste_ultracode()
    une_reconstruction_ratee_ne_tue_pas_le_tour()
    des_credits_a_sec_ne_se_confondent_pas_avec_un_quota_plein()
    le_sdk_annonce_le_depassement_et_on_le_lit()
    on_ne_bascule_que_quand_ca_repare_quelque_chose()
    on_repart_haut_et_jamais_plus_bas()
    en_ultracode_on_tranche_au_lieu_de_demander()
    les_trois_compteurs_ne_se_melangent_pas()
    la_bascule_change_vraiment_de_modele_et_repart()
    le_choix_entre_attendre_et_changer_se_fait_dans_le_bon_ordre()
    revenir_a_fable_a_la_main_oublie_le_refus()
    je_dicte_sur_fable_les_credits_lachent_et_ca_continue()
    print("\nTOUT VERT" if ok else "\nDES ECHECS")
    sys.exit(0 if ok else 1)


main()
