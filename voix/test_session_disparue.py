#!/usr/bin/env python3
"""Une conversation a reprendre qui n'existe plus ne doit pas condamner le projet.

Le defaut, tel qu'il s'est vecu : on clique sur la conversation « echec » depuis le
tableau. Le bouton dit « ouverture… ». Au bout d'une minute et demie, rien. On recommence,
rien. Pendant six jours.

Ce qui s'etait passe, reconstitue le 14 decembre 2026 : le 8 a 11 h 01, le demarrage de
l'agent est mort sur

    ResultError: Claude Code process failed with exit code 1
    … No conversation found with session ID: f940f22d-…

— le carnet retenait une session que Claude Code avait effacee de son cote. Le travail
LiveKit est tombe. Mais `tableau.demarrer()` avait DEJA pris le port 7801, et le rappel qui
le rend n'est pose qu'apres `worker.start()` : le processus est donc reste six jours en
ecoute sur ce port, sans jamais y repondre. Le lanceur voyait un port occupe et attendait.

Deux regles, donc, et ce fichier les tient :

1. **Une session disparue fait repartir a neuf**, elle ne fait pas tomber le demarrage.
   C'est exactement ce que `_a_reprendre` aurait decide s'il avait su ; on l'apprend ici.
2. **Un demarrage rate rend le port.** Sinon chaque plantage au demarrage, quelle qu'en
   soit la cause, condamne la conversation pour toujours.

Et une regle de prudence, aussi importante que les deux autres : on ne repart a neuf QUE
sur cette phrase-la. Un mur de quota ou une panne reseau se presentent avec la meme
exception ; les prendre pour une session manquante, ce serait jeter la conversation au
moment precis ou elle est encore recuperable.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

ok = True


def dire(bon, texte, detail=""):
    global ok
    ok = ok and bool(bon)
    print(f"  {'OK  ' if bon else 'ECHEC'} {texte}" + (f"\n        {detail}" if detail and not bon else ""))


# ─── TU — reconnaitre LA phrase, et elle seule ──────────────────────────────────────

def tu(worker):
    print("=== TU — « cette session n'existe plus », et rien d'autre ===")
    from claude_agent_sdk import ResultError

    vrai = ResultError(
        "Claude Code process failed with exit code 1: "
        "No conversation found with session ID: f940f22d-7c51-4a0e-9b1e-2d8a0c1f6b33")
    dire(worker.session_introuvable(vrai),
         "le message exact du 8 decembre est reconnu")
    dire(worker.session_introuvable(Exception("No conversation found with session id: abc")),
         "… y compris ecrit « session id », que le CLI emploie aussi")

    # Ce qui ne doit JAMAIS faire repartir a neuf : la conversation est encore la, et
    # c'est l'ouvrir une deuxieme fois qui la perdrait.
    for texte in ("Claude AI usage limit reached|1797283200",
                  "fetch failed: ECONNRESET",
                  "Error: credit balance is too low",
                  ""):
        dire(not worker.session_introuvable(Exception(texte)),
             f"« {texte[:40] or '(vide)'} » n'est pas une session disparue")


# ─── TI — le worker reconstruit son client, sans la reprise ─────────────────────────

class FauxClient:
    """Le SDK, reduit a ce dont `start()` se sert : construire, brancher, fermer."""
    construits: list = []
    fermes: list = []

    def __init__(self, options):
        self.options = options
        FauxClient.construits.append(options)

    async def connect(self):
        if getattr(self.options, "resume", None):
            from claude_agent_sdk import ResultError
            raise ResultError("No conversation found with session ID: "
                              + str(self.options.resume))

    async def disconnect(self):
        FauxClient.fermes.append(self.options)


def _worker_de_poche(worker, sid):
    """Un Worker sans `__init__` : on eprouve `start()`, pas la vraie connexion."""
    import config
    w = worker.Worker.__new__(worker.Worker)
    w.session_id = None
    w.reprise = {"session_id": sid} if sid else None
    w.effort = "moyen"
    w.modele = config.WORKER_MODEL
    w._can_use_tool = None
    w._a_reprendre = lambda: sid
    w.vu = []
    w._voir = lambda genre, **d: w.vu.append((genre, d))

    async def _rien():
        await asyncio.sleep(0)

    w._drainer = _rien
    w._balayer_le_fond = _rien
    w._fond_publier = lambda: None
    w._agents_publier = lambda: None
    return w


async def ti(worker):
    print("\n=== TI — le demarrage repart a neuf au lieu de tomber ===")
    import journal
    attente = journal.attendre_transcript
    journal.attendre_transcript = lambda *_a, **_k: None
    ancien_client = worker.ClaudeSDKClient
    worker.ClaudeSDKClient = FauxClient
    sid = "f940f22d-7c51-4a0e-9b1e-2d8a0c1f6b33"
    try:
        FauxClient.construits.clear(); FauxClient.fermes.clear()
        w = _worker_de_poche(worker, sid)
        leve = None
        try:
            await w.start()
        except BaseException as souci:                       # noqa: BLE001
            leve = souci
        dire(leve is None, "le demarrage ne tombe plus sur une session disparue", repr(leve))
        dire(len(FauxClient.construits) == 2,
             "le client est reconstruit une fois, pas davantage",
             f"{len(FauxClient.construits)} client(s)")
        if len(FauxClient.construits) == 2:
            dire(getattr(FauxClient.construits[0], "resume", None) == sid,
                 "le premier essai demandait bien la reprise")
            dire(getattr(FauxClient.construits[1], "resume", None) is None,
                 "le second repart sans reprise — donc sur une conversation neuve")
        dire(FauxClient.fermes, "et le client mort-ne est referme, pas laisse en l'air")
        dire(w.reprise is None,
             "la reprise est oubliee, sinon la reconstruction suivante la redemanderait")
        dire(any("n'existe plus" in d.get("texte", "") for _g, d in w.vu),
             "la page le dit, au lieu de laisser croire a une reprise",
             str(w.vu))
        for t in (w._pompe, w._balayeur):
            t.cancel()

        # L'autre moitie de la regle : une panne recuperable ne doit PAS faire repartir a
        # neuf. On perdrait la conversation juste quand elle peut encore etre reprise.
        print("\n=== TI — un mur de quota, lui, remonte intact ===")

        class ClientMur(FauxClient):
            async def connect(self):
                from claude_agent_sdk import ResultError
                raise ResultError("Claude AI usage limit reached|1797283200")

        FauxClient.construits.clear()
        worker.ClaudeSDKClient = ClientMur
        w2 = _worker_de_poche(worker, sid)
        leve = None
        try:
            await w2.start()
        except BaseException as souci:                       # noqa: BLE001
            leve = souci
        dire(leve is not None and "usage limit" in str(leve),
             "le mur de quota remonte tel quel", repr(leve))
        dire(len(FauxClient.construits) == 1,
             "et surtout : aucune conversation neuve n'a ete ouverte a sa place",
             f"{len(FauxClient.construits)} client(s)")
    finally:
        worker.ClaudeSDKClient = ancien_client
        journal.attendre_transcript = attente


# ─── TF — j'ouvre la conversation du lendemain ──────────────────────────────────────

def tf():
    print("\n=== TF — un demarrage rate rend le port, il ne le garde pas six jours ===")
    # Le parcours ne se joue pas ici : il demande LiveKit, un micro et une vraie session.
    # Ce qu'on peut tenir sans rien lancer, c'est l'ORDRE dans `entrypoint`, et c'est
    # exactement lui qui a coute les six jours : le port est pris avant `worker.start()`,
    # et le rappel qui le rend est pose apres. Entre les deux, il n'y avait personne.
    source = (Path(__file__).parent / "agent.py").read_text()
    demarre = source.find("url = await tableau.demarrer()")
    start = source.find("await worker.start()")
    rappel = source.find("ctx.add_shutdown_callback(fermer)")
    dire(0 < demarre < start < rappel,
         "le port est bien pris avant le demarrage, et rendu seulement tout en bas")

    enveloppe = source[start - 400:rappel]
    dire("try:" in source[max(0, start - 200):start],
         "le demarrage du worker est sous enveloppe")
    secours = source[start:start + 1600]
    dire("await tableau.arreter()" in secours and "raise" in secours,
         "un demarrage qui leve rend le port AVANT de remonter l'erreur")
    dire("inscription.liberer()" in secours,
         "… et rend aussi le pupitre, sinon les autres conversations restent sourdes")
    dire(secours.index("await tableau.arreter()") < secours.index("\n    agent = Voix("),
         "le secours est bien devant la suite du demarrage, pas apres")
    del enveloppe


def principal():
    import worker
    tu(worker)
    asyncio.run(ti(worker))
    tf()
    print(f"\n{'TOUT VERT' if ok else 'DES ECHECS'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(principal())
