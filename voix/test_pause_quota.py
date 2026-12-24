#!/usr/bin/env python3
"""Mettre des tâches à la suite d'une conversation que le quota a mise en pause.

Demandé le 24 décembre 2026. Ce qui se passait avant : pendant l'attente, `occupe` est faux,
donc la conversation avait l'air libre. Le message « à la suite » partait dans la seconde,
contre le mur ou à la place de la tâche coupée — et la reprise programmée, voyant un tour
vivant, s'effaçait. On perdait la tâche interrompue en voulant en ajouter une.

Le vrai Worker et le vrai Voix sont branchés l'un à l'autre ; seul Claude Code est doublé.
"""

import asyncio
import sys
import time

# Pose VOIX_ATTENTE dans un bac AVANT tout import du projet.
import test_file_attente as F
from test_jusqu_au_bout import ClientScenarise, QuotaFactice, TableauFactice
from test_jusqu_au_bout import attendre, parole, resultat

import journal
import worker as W

ok = True


def dire(bon, texte):
    global ok
    ok = ok and bool(bon)
    print(f"  {'OK  ' if bon else 'ECHEC'} {texte}")


MUR = [parole("je commence"), resultat("success", api=429)]


def fini(texte):
    return [parole(texte), resultat("success")]


class Banc:
    """Une conversation entière, sans réseau. `attente` : combien dure la fermeture."""

    def __init__(self, scenes, sid, attente=0.5):
        self.tab = TableauFactice()
        self.w = W.Worker(tableau=self.tab)
        self.w.session_id = sid
        self.w._sid_vivant = lambda: sid
        self.w.quota = QuotaFactice([])
        if attente is not None:
            self.w._attente_de_mur = lambda j: attente if W.mur_de_quota(j) else None
        self.w.client = self.client = ClientScenarise(scenes)
        self.v, _ = F.agent_qui_parle(sid=sid)
        self.v.worker = self.w
        self.w.a_la_pause = self.v.file_pause
        self.fins = []
        self.sess = self.v._session_directe
        self.sess.generate_reply = self._generer
        self.taches = []

    def _generer(self, user_input="", input_modality="text"):
        self.taches.append(asyncio.create_task(F.dire_a(self.v, user_input)))

    async def _oreille(self):
        while True:
            genre, quoi = await self.w.events.get()
            if genre == "fin":
                self.fins.append(quoi)
                await self.v.file_partir()

    async def __aenter__(self):
        self.fond = [asyncio.create_task(self.w._drainer()), asyncio.create_task(self._oreille())]
        return self

    async def __aexit__(self, *_):
        reveil = self.w._reveil
        for t in [*self.fond, *self.taches, *([reveil] if reveil else [])]:
            t.cancel()
        await asyncio.sleep(0)

    async def en_pause(self):
        return await attendre(lambda: self.w.en_pause and not self.w.occupe)


async def tf_autant_de_taches_que_je_veux():
    print("\n=== TF : quota plein, j'ajoute des tâches, tout repart dans l'ordre ===")
    taches = [f"tâche {i}" for i in range(1, 13)]
    async with Banc([MUR, fini("compilé"), *[fini(t) for t in taches]], "tf") as b:
        await b.w.envoyer("compile le projet")
        dire(await b.en_pause(), "le mur met la conversation en pause")
        for t in taches:
            b.v.file_ajouter(t)
            await b.v.file_partir()
        dire(len(b.v._file) == 12, "douze tâches acceptées : le plafond d'avant était à dix")
        dire(len(b.client.envoyes) == 1, "rien ne part pendant la pause")
        dit = F.etats(b.v)[-1]
        dire("la tâche en pause reprend à" in dit["blocage"] and dit["total"] == 12,
             f"la page dit l'ordre et l'heure — « {dit['blocage']} »")
        await attendre(lambda: len(b.fins) == 13, limite=8.0)
        e = b.client.envoyes
        dire(len(e) == 14 and e[2:] == taches,
             f"la tâche coupée d'abord, puis les douze dans l'ordre ({len(e)} envois)")
        dire(b.fins and b.fins[0].question == "compile le projet",
             "le premier bilan est celui de la tâche interrompue")
        dire([j.question for j in b.fins[1:]] == taches, "chaque tâche a son propre tour")
        dire(not b.v._file and journal.file_gardee("tf") is None, "et rien ne reste derrière")


async def ti_maintenant():
    print("\n=== TI : « maintenant » pendant la pause ne perd pas la tâche coupée ===")
    async with Banc([MUR, fini("ok"), fini("suite")], "maint", attente=60) as b:
        await b.w.envoyer("compile le projet")
        await b.en_pause()
        b.v.file_ajouter("puis range")
        b.v.marquer_tape()
        await F.dire_a(b.v, "sans les tests")
        await attendre(lambda: len(b.fins) == 2)
        dire("sans les tests" in b.client.envoyes[1] and "eprends" in b.client.envoyes[1],
             "mon mot part avec la reprise de la tâche coupée")
        dire(b.fins and b.fins[0].question == "compile le projet / sans les tests"
             and b.fins[0].murs == 0, "le bilan parle des deux, et un nouveau mur s'attendra")
        dire(b.client.envoyes[2:] == ["puis range"], "la file suit, une seule reprise a eu lieu")


async def ti_arreter():
    print("\n=== TI : arrêter pendant la pause ===")
    async with Banc([MUR, fini("rangé")], "arret", attente=0.4) as b:
        async def interrupt():
            pass
        b.client.interrupt = interrupt
        await b.w.envoyer("compile le projet")
        await b.en_pause()
        b.v.file_ajouter("puis range")
        await b.w.interrompre()
        dire(len(b.client.envoyes) == 1 and "la file part à" in F.etats(b.v)[-1]["blocage"],
             "la file attend toujours l'heure, elle ne part pas contre le mur")
        await attendre(lambda: b.fins)
        dire(b.client.envoyes[1:] == ["puis range"],
             "à la réouverture elle part, et la tâche arrêtée ne revient pas")


async def ti_voix():
    print("\n=== TI : dicter pendant la pause ===")
    async with Banc([MUR], "voix", attente=60) as b:
        await b.w.envoyer("compile le projet")
        await b.en_pause()
        avant, W.config.RETENIR_SI_OCCUPE = W.config.RETENIR_SI_OCCUPE, True
        try:
            await F.dire_a(b.v, "ajoute un bouton")
            dire(F.etats(b.v, "dictee") and not b.v._file, "la phrase se relit dans la barre")
            W.config.RETENIR_SI_OCCUPE = False
            await F.dire_a(b.v, "ajoute un bouton")
            dire([m["texte"] for m in b.v._file] == ["ajoute un bouton"],
                 "sans relecture, elle prend son rang dans la file")
            dire(len(b.client.envoyes) == 1, "jamais contre le mur")
        finally:
            W.config.RETENIR_SI_OCCUPE = avant


async def ti_heure_inconnue():
    print("\n=== TI : un 429 dont on ignore l'heure ne vide pas la file ===")
    avant, W.ATTENTES_RELANCE = W.ATTENTES_RELANCE, (0.01, 0.01, 0.01)
    try:
        async with Banc([MUR] * 4 + [fini("ok"), fini("rangé")], "inconnu", attente=None) as b:
            await b.w.envoyer("compile le projet")
            b.v.file_ajouter("puis range")
            await attendre(lambda: b.fins)
            await asyncio.sleep(0.05)
            dire(len(b.client.envoyes) == 4 and len(b.v._file) == 1,
                 f"trois reprises, puis la file reste ({len(b.client.envoyes)} envois)")
            dire("heure de retour inconnue" in F.etats(b.v)[-1]["blocage"],
                 "et la page dit quoi faire")
            await b.w.envoyer("reprends")
            await attendre(lambda: len(b.fins) == 3)
            dire(b.client.envoyes[5:] == ["puis range"], "un mot de moi, et tout repart dans l'ordre")
    finally:
        W.ATTENTES_RELANCE = avant


async def tf_fermee_pendant_la_pause():
    print("\n=== TF : l'agent se ferme pendant la pause, je rouvre ===")
    async with Banc([MUR], "ferme", attente=60) as b:
        await b.w.envoyer("compile le projet")
        await b.en_pause()
        b.v.file_ajouter("puis range")
        b.w._reveil.cancel()   # ce que fait la fermeture de la boucle
        await asyncio.sleep(0.02)
    garde = journal.file_gardee("ferme") or {}
    dire((garde.get("pause") or {}).get("coupee") and len(garde["messages"]) == 1,
         "la tâche coupée et la file sont toutes les deux sur le disque")

    # Neuf heures de fermeture, dont huit de pause : la file n'est pas « oubliée ».
    garde["ecrit"] = time.time() - 9 * 3600
    garde["pause"]["quand"] = time.time() - 3600
    journal.garder_file("ferme", garde)
    dormir, W.Worker._patienter = W.Worker._patienter, lambda self, s: asyncio.sleep(0.05)
    try:
        async with Banc([fini("compilé"), fini("rangé")], "ferme") as b:
            b.v.file_reprendre("ferme")
            dire(not await b.v.file_partir(), "rouverte, la file ne double pas la tâche coupée")
            dire(not b.v._file[0]["retenu"], "et ne se fait pas passer pour oubliée")
            await attendre(lambda: len(b.fins) == 2)
            dire([j.question for j in b.fins] == ["compile le projet", "puis range"],
                 "la tâche interrompue d'abord, la mienne ensuite")
    finally:
        W.Worker._patienter = dormir


async def ti_changer_de_conversation():
    print("\n=== TI : aller voir une autre conversation pendant la pause ===")
    async with Banc([MUR], "un", attente=0.4) as b:
        await b.w.envoyer("compile le projet")
        await b.en_pause()
        b.v.file_ajouter("puis range")
        dire(b.v.file_quitter() == 1 and not b.w.en_pause, "la pause reste avec sa conversation")
        garde = journal.file_gardee("un") or {}
        dire(garde.get("pause") and [m["texte"] for m in garde.get("messages", [])] == ["puis range"],
             "la file et la tâche coupée l'attendent sur le disque")
        b.w.session_id = "deux"
        await asyncio.sleep(0.6)
        dire(len(b.client.envoyes) == 1, "à l'heure dite, rien ne part dans l'autre")
        b.v.file_reprendre("un")
        dire(b.w.en_pause and len(b.v._file) == 1, "j'y reviens : la pause et la file aussi")


def tu_reposer():
    print("\n=== TU : une pause relue de travers ne casse rien ===")
    w = W.Worker()
    dire(w.pause_a_garder() is None, "pas de pause, rien à garder")
    dire(w.reposer_la_pause({"mur": True, "coupee": True, "quand": "n'importe quoi"})
         and w.en_pause, "une heure illisible vaut une heure inconnue")
    w = W.Worker()
    w.reposer_la_pause({"mur": True, "coupee": True, "quand": time.time() + 3 * 86400})
    dire(w.en_pause and w._reveil is None,
         "trois jours : on retient la file, sans tenir l'agent éveillé jusque-là")


async def principal():
    tu_reposer()
    # Ce qui dure est de l'attente, pas du calcul.
    for t in (tf_autant_de_taches_que_je_veux, ti_maintenant, ti_arreter, ti_voix,
              ti_heure_inconnue, tf_fermee_pendant_la_pause, ti_changer_de_conversation):
        await t()
    print(f"\n{'TOUT VERT' if ok else 'DES ECHECS'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(principal()))
