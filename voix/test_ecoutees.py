"""Ce qui a été écouté reste écouté, et ce qui ne l'a jamais été se voit encore demain.

Ce qui serait cassé pour moi si ces tests tombaient : j'ai enchaîné plusieurs demandes, je
ne sais plus où j'en suis, je rouvre la page — et soit tout est vert, y compris ce que j'ai
déjà entendu, soit plus rien ne l'est, y compris ce que je n'ai jamais écouté. Dans les deux
cas le signal ne vaut plus rien, et je recommence à tout relire.

Demandé le 23 décembre 2026 : « que j'aie une petite info visuelle sur qu'est-ce qui a été
écouté ou pas écouté, que ce soit du coup sauvegardé ».

    ../.venv/bin/python voix/test_ecoutees.py
"""

import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Avant tout import du projet : jamais le vrai dossier des conversations.
BOITE = Path(tempfile.mkdtemp(prefix="ecoutees-"))
os.environ["VOIX_JOURNAL"] = str(BOITE)

import ecoutees  # noqa: E402

PORT = 7911
ok = True


def dire(bon: bool, texte: str):
    global ok
    ok = ok and bool(bon)
    print(f"  {'OK  ' if bon else 'ECHEC'} {texte}")


def neuf(nom: str) -> Path:
    """Un fichier à part, et un agent qui n'a encore rien lu."""
    ecoutees.FICHIER = BOITE / nom / "ecoutees.jsonl"
    ecoutees._connus.clear()
    return ecoutees.FICHIER


def relancer():
    """L'agent redémarre : sa mémoire part, le disque reste."""
    ecoutees._connus.clear()


# ─── TU ── le carnet ───────────────────────────────────────────────────────────────────
def tu_carnet():
    print("\n=== TU — le carnet des écoutes ===")
    f = neuf("simple")
    ecoutees.preparer()
    dire(f.exists() and "naissance" in f.read_text(),
         "ouvert au lancement, et daté : c'est cette date qui sépare « jamais écoutée » de "
         "« on n'en sait rien »")
    dire(ecoutees.noter(["msg_1", "msg_2"]) == ["msg_1", "msg_2"], "deux écoutes notées")
    dire(ecoutees.noter(["msg_2", "msg_3", "msg_3"]) == ["msg_3"],
         "la même écoute redite ne compte qu'une fois — la page redit tant qu'on n'a pas "
         "confirmé")
    relancer()
    dire(all(ecoutees.est_ecoutee(i) for i in ("msg_1", "msg_2", "msg_3")),
         "et l'agent relancé s'en souvient")
    dire(not ecoutees.est_ecoutee("msg_4"), "sans inventer celles qui n'ont pas eu lieu")

    print("\n=== TU — ce qui arrive d'une page n'est pas digne de confiance ===")
    avant = f.read_text()
    absurdes = [None, 12, "msg_1", {"id": "x"}, [None, 3, "", "a b", "x" * 101, "é/..", "l\nl", {}]]
    dire(all(ecoutees.noter(a) == [] for a in absurdes) and f.read_text() == avant,
         "un ordre sans queue ni tête ne lève pas et n'écrit rien")
    dire(len(ecoutees.noter([f"n{i}" for i in range(900)])) == ecoutees.MAX_PAR_ORDRE,
         "un ordre démesuré est borné")
    dire(not ecoutees.est_ecoutee(None) and not ecoutees.est_ecoutee(["msg_1"]),
         "et demander l'état de n'importe quoi répond non, sans tomber")


def tu_fichier_abime():
    print("\n=== TU — un carnet abîmé ne coûte pas la conversation ===")
    f = neuf("abime")
    f.parent.mkdir(parents=True)
    f.write_bytes(b'{"naissance": 1000}\n{"id": "bon1"}\npas du json\n[1]\n"x"\n\xff\xfe\n'
                  b'{"id": 4}\n{"id": "bon2", "quand": 1}\n{"id": "cou')
    dire(ecoutees.est_ecoutee("bon1") and ecoutees.est_ecoutee("bon2"),
         "les lignes lisibles comptent encore, les autres sont sautées")

    f = neuf("bouche")
    f.parent.parent.mkdir(exist_ok=True)
    f.parent.write_text("un fichier là où il faudrait un dossier")
    dire(ecoutees.noter(["m1"]) == ["m1"] and ecoutees.est_ecoutee("m1"),
         "disque qui refuse : l'écoute tient au moins le temps de la session")
    dire(ecoutees.etat("m2", time.time() + 5) == {}, "et la page continue de recevoir ses réponses")


def tu_etat():
    print("\n=== TU — ce que la page reçoit d'une réponse relue ===")
    f = neuf("etat")
    f.parent.mkdir(parents=True)
    f.write_text('{"naissance": 1000000}\n{"id": "vue"}\n')
    dire(ecoutees.etat("vue", 5) == {"vue": True}, "écoutée : elle le dit, quelle que soit sa date")
    dire(ecoutees.etat("jamais", 1000001) == {}, "répondue depuis, jamais écoutée : à signaler")
    dire(ecoutees.etat("vieille", 999999) == {"ancienne": True},
         "répondue avant ce suivi : neutre — sinon des mois de réponses s'allument d'un coup")
    dire(ecoutees.etat("iso", "1970-01-13T00:00:00.000Z") == {}
         and ecoutees.etat("iso", "1970-01-01T00:00:00Z") == {"ancienne": True},
         "les dates du transcript, au format texte, se lisent")
    dire(all(ecoutees.etat("x", q) == {"ancienne": True}
             for q in (None, "", "hier", True, [], "9999-99-99")),
         "une date illisible ne fait pas tomber la reprise, et n'affirme rien")
    dire(ecoutees.etat("", 1000001) == {"ancienne": True}, "sans identifiant, pas d'affirmation non plus")


# ─── TI ── deux agents, un carnet ──────────────────────────────────────────────────────
def ti_deux_agents():
    print("\n=== TI — plusieurs conversations ouvertes écrivent le même carnet ===")
    f = neuf("deux")
    ecoutees.preparer()
    ecoutees.noter(["ici"])
    with f.open("a") as autre:      # un autre processus, au même moment
        autre.write('{"id": "ailleurs", "quand": 1}\n')
    dire(ecoutees.est_ecoutee("ailleurs"), "ce qu'un autre agent a noté se voit sans relancer celui-ci")
    ecoutees.noter(["encore"])
    relancer()
    dire(all(ecoutees.est_ecoutee(i) for i in ("ici", "ailleurs", "encore")),
         "et aucun des deux n'efface ce que l'autre a écrit")


# ─── TI ── le transcript, le carnet et ce qui part vers la page ────────────────────────
def ti_rejeu():
    print("\n=== TI — une conversation reprise dit ce qui a été écouté ===")
    import journal

    f = neuf("rejeu")
    f.parent.mkdir(parents=True)
    f.write_text('{"naissance": 1700000000}\n{"id": "msg_vue"}\n')

    def ligne(genre, uid, contenu, quand, mid=None):
        m = {"role": genre, "content": contenu}
        if mid:
            m["id"] = mid
        return json.dumps({"type": genre, "uuid": uid, "timestamp": quand, "message": m})

    texte = lambda t: [{"type": "text", "text": t}]  # noqa: E731
    transcript = BOITE / "sessions" / "-un-projet" / "sess-ecoutees.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("\n".join([
        ligne("user", "u1", "avant le suivi ?", "2020-01-01T10:00:00.000Z"),
        ligne("assistant", "a1", texte("Vieille réponse."), "2020-01-01T10:00:05.000Z", "msg_vieille"),
        ligne("user", "u2", "la deux ?", "2026-12-23T10:00:00.000Z"),
        ligne("assistant", "a2", texte("Réponse entendue."), "2026-12-23T10:00:05.000Z", "msg_vue"),
        ligne("user", "u3", "la trois ?", "2026-12-23T10:01:00.000Z"),
        ligne("assistant", "a3", texte("Réponse jamais entendue."), "2026-12-23T10:01:05.000Z", "msg_jamais"),
    ]) + "\n", encoding="utf-8")

    vrai, journal.SESSIONS = journal.SESSIONS, BOITE / "sessions"
    try:
        evenements, _ = journal.rejouer_session("sess-ecoutees")
    finally:
        journal.SESSIONS = vrai
    par_rid = {e.get("rid"): e for e in evenements if e["genre"] == "texte"}
    dire(set(par_rid) == {"msg_vieille", "msg_vue", "msg_jamais"},
         f"chaque réponse relue porte son identifiant, le même qu'en direct ({sorted(map(str, par_rid))})")
    for e in par_rid.values():
        e.update(ecoutees.etat(e.get("rid"), e.pop("quand", None)))
    dire(par_rid["msg_vue"].get("vue") is True, "celle que j'ai entendue le dit")
    dire(not par_rid["msg_jamais"].get("vue") and not par_rid["msg_jamais"].get("ancienne"),
         "celle que je n'ai jamais entendue m'appellera")
    dire(par_rid["msg_vieille"].get("ancienne") is True, "celle d'avant le suivi reste neutre")


def ti_le_direct_porte_le_meme_identifiant():
    print("\n=== TI — en direct, la réponse porte l'identifiant du transcript ===")
    from types import SimpleNamespace

    from worker import Journal, Worker

    w = Worker.__new__(Worker)
    w.journal = Journal(question="q")
    vus = []
    w._voir = lambda genre, **d: vus.append((genre, d))
    w._publier_jetons = lambda **k: None

    def recu(parent=None, **event):
        w._delta(SimpleNamespace(event=event, parent_tool_use_id=parent))

    def mot(t, parent=None):
        recu(parent, type="content_block_delta", delta={"type": "text_delta", "text": t})

    recu(type="message_start", message={"id": "msg_a"})
    mot("un")
    recu("agent-1", type="message_start", message={"id": "msg_delegue"})
    mot("dit par un délégué", "agent-1")
    mot("deux")
    recu(type="message_start", message={"id": "msg_b"})
    mot("trois")
    dire([d.get("rid") for g, d in vus if g == "texte"] == ["msg_a", "", "msg_a", "msg_b"],
         "sinon ce que j'écoute ce soir serait « jamais écouté » demain matin")

    fusion = Journal(textes=["x"], reponses=["r1"]).enchainer(Journal(textes=["y"], reponses=["r2"]))
    dire(fusion.reponses == ["r1", "r2"],
         "deux tours dits en un seul bilan gardent les deux, dans l'ordre")


def ti_entendue_ou_seulement_lancee():
    print("\n=== TI — le PC ne prétend pas qu'on l'a écouté quand il n'a rien dit ===")
    from test_debrief import neuve

    def fin_de_lecture(audio, coupee=False):
        v = neuve()
        v._session_directe.output = type("S", (), {"audio": audio})()
        v._paroles = {"p1": "la première.", "p2": "la seconde."}
        v._id_parole = "p2"

        async def jouer():
            await v.relire("p1")
            poignee = v._session_directe.derniere_poignee
            poignee.interrupted = coupee
            poignee.terminer()
        asyncio.run(jouer())
        return [d for g, d in v.tableau.publies if g == "lecture"]

    debut, fin = fin_de_lecture(object())
    dire(fin["entendue"] is True, "lue jusqu'au bout dans un haut-parleur : entendue")
    dire(debut["id"] == fin["id"] == "p1", "et c'est la réponse relue qui s'allume, pas la dernière")
    dire(fin_de_lecture(object(), coupee=True)[-1]["entendue"] is False, "coupée en route : non")
    dire(fin_de_lecture(None)[-1]["entendue"] is False,
         "sans haut-parleur, ce que fait l'agent lancé par le tableau de bord : non plus")


# ─── TF ── j'écoute, tout redémarre, et la page s'en souvient ──────────────────────────
async def _lire_jusquau_bonjour(ws):
    recus = []
    while True:
        m = await asyncio.wait_for(ws.receive(), timeout=5)
        d = json.loads(m.data)
        recus.extend(d["evenements"] if d.get("genre") == "_histoire" else [d])
        if d.get("genre") == "_bonjour":
            return recus


async def _attendre(ws, condition):
    fin = time.monotonic() + 5
    while time.monotonic() < fin:
        m = await asyncio.wait_for(ws.receive(), timeout=5)
        d = json.loads(m.data)
        if condition(d):
            return d
    return None


async def tf_jecoute_puis_tout_redemarre():
    print("\n=== TF — j'écoute au téléphone, le PC le sait, et il le sait encore demain ===")
    import aiohttp
    from tableau import Tableau

    neuf("parcours")
    ecoutees.preparer()
    ordres = []

    async def recu(nom, valeur):
        ordres.append(nom)

    tab = Tableau(port=PORT, ouvrir=False, on_commande=recu)
    url = (await tab.demarrer()).rstrip("/") + "/flux"
    try:
        tab.publier("toi", texte="une question")
        tab.publier("texte", texte="Une réponse.", rid="msg_r1", suite=True)
        tab.publier("toi", texte="une autre")
        tab.publier("texte", texte="Une autre réponse.", rid="msg_r2", suite=True)
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(url) as tel, s.ws_connect(url) as pc:
                await _lire_jusquau_bonjour(tel)
                await _lire_jusquau_bonjour(pc)
                await tel.send_str(json.dumps({"cmd": "ecoutee", "ids": ["msg_r1"]}))
                accuse = await _attendre(tel, lambda d: d.get("accuse"))
                dire(accuse and accuse["ids"] == ["msg_r1"] and "n" not in accuse,
                     "le téléphone reçoit confirmation : il peut cesser de le redire")
                vu = await _attendre(pc, lambda d: d.get("genre") == "ecoutee")
                dire(vu and vu["ids"] == ["msg_r1"], "la page ouverte sur le PC s'éteint aussi")

                await tel.send_str(json.dumps({"cmd": "ecoutee", "ids": ["msg_r1"]}))
                encore = await _attendre(tel, lambda d: d.get("accuse"))
                dire(bool(encore), "redite après une coupure, elle est confirmée encore — sinon la "
                                   "page la redirait à chaque connexion")
                await tel.send_str(json.dumps({"cmd": "ecoutee", "ids": "n'importe quoi"}))
                bizarre = await _attendre(tel, lambda d: d.get("accuse"))
                dire(bizarre is not None and bizarre["ids"] == [],
                     "un ordre absurde ne coupe pas la liaison")
            async with s.ws_connect(url) as retour:
                recus = await _lire_jusquau_bonjour(retour)
                notes = [e for e in recus if e.get("genre") == "ecoutee"]
                dire(len(notes) == 1 and notes[0]["ids"] == ["msg_r1"],
                     "une page qui se recharge retrouve l'écoute dans le flux, une seule fois")
        dire("ecoutee" not in ordres, "et l'agent n'est jamais dérangé pour ça")
    finally:
        await tab.arreter()

    # Demain : autre processus, l'historique se relit du transcript.
    relancer()
    hier = time.time() + 1
    dire(ecoutees.etat("msg_r1", hier) == {"vue": True} and ecoutees.etat("msg_r2", hier) == {},
         "l'agent relancé distingue encore celle que j'ai écoutée de l'autre")


def main():
    try:
        tu_carnet()
        tu_fichier_abime()
        tu_etat()
        ti_deux_agents()
        ti_rejeu()
        ti_le_direct_porte_le_meme_identifiant()
        ti_entendue_ou_seulement_lancee()
        asyncio.run(tf_jecoute_puis_tout_redemarre())
    finally:
        shutil.rmtree(BOITE, ignore_errors=True)
    print("\n" + ("TOUT VERT" if ok else "DES ECHECS"))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
