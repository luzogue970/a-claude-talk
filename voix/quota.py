"""Rate-limit windows as percentages, the way Claude Code's /usage shows them.

Dollars are meaningless on a company seat, so the header reports what actually constrains
the work: how much of the 5-hour window and of the week is spent.

The SDK's own RateLimitEvent does not carry a percentage — measured: `utilization` comes
back None and the payload holds only status, resetsAt and overage flags. The numbers live
behind `/api/oauth/usage`, which the CLI itself calls with the OAuth token from
~/.claude/.credentials.json.

That endpoint is internal and undocumented: it can change shape or disappear without
notice. Everything here therefore degrades to silence rather than breaking the voice — a
missing percentage is an inconvenience, a crashed agent is not.
"""

import asyncio
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import aiohttp

URL = "https://api.anthropic.com/api/oauth/usage"
CREDENTIALS = Path.home() / ".claude" / ".credentials.json"

# Le releve partage, ecrit par le tableau de bord du socle toutes les cinq minutes.
#
# Le point d'usage du compte est severement limite : deux appels en un quart d'heure
# suffisent a decrocher un 429. Le 17 octobre 2026 nous etions CINQ a l'interroger
# toutes les cinq minutes — le tableau et quatre agents — soit soixante appels par
# heure. Resultat : 429 permanent, et un chiffre fige a 100 % affiche pendant des
# heures alors que le compte etait a 6 %. Chaque agent avait raison tout seul et
# l'ensemble avait tort.
#
# On lit donc ce que le tableau a deja paye. L'appel direct reste, en repli : sans
# tableau allume, un agent doit pouvoir se debrouiller.
PARTAGE = Path.home() / ".cache" / "socle-usage.json"
PARTAGE_FRAIS = 420.0   # sept minutes : le tableau releve toutes les cinq
PARTAGE_RYTHME = 60.0   # le fichier se relit pour rien : aucune raison d'attendre cinq minutes

# Le tableau nomme les fenetres comme l'API les nomme aujourd'hui ; l'agent les nomme
# comme l'API les nommait hier. La correspondance vit ici, en un seul endroit.
GENRES = {
    "session": ("session", "fenêtre glissante de 5 heures"),
    "weekly_all": ("semaine", "fenêtre glissante de 7 jours"),
    "weekly_scoped": ("semaine", "fenêtre de 7 jours, un modèle seulement"),
}


def _passee(iso, maintenant: float | None = None) -> bool:
    """L'heure de remise a zero est-elle derriere nous ? Une date illisible ne dit rien."""
    try:
        return datetime.fromisoformat(iso or "").timestamp() <= (maintenant or time.time())
    except (TypeError, ValueError):
        return False


def fenetres_du_partage(brut: dict, maintenant_ms: float, frais_s: float = PARTAGE_FRAIS):
    """Les fenetres lisibles dans le releve partage, ou None s'il ne sert a rien.

    Fonction pure : c'est la regle, et elle se teste sans fichier ni reseau.
    Un releve plus vieux que la fenetre qu'il decrit ne dit plus rien de vrai — c'est
    exactement ce qui affichait « 100 % » deux heures apres une remise a zero.
    """
    if not isinstance(brut, dict):
        return None
    horodatage = brut.get("horodatage")
    if not isinstance(horodatage, (int, float)):
        return None
    if maintenant_ms - horodatage > frais_s * 1000:
        return None
    fenetres = []
    for limite in brut.get("limites") or []:
        if not isinstance(limite, dict):
            continue
        libelle, taille = GENRES.get(limite.get("genre"), (limite.get("genre"), ""))
        if not libelle:
            continue
        if limite.get("modele"):
            libelle = f"{libelle} {limite['modele']}"
        reset_iso = limite.get("remiseAZero") or ""
        # La fenetre s'est-elle deja remise a zero depuis ce releve ? Alors son chiffre
        # est faux, et se taire vaut mieux que mentir.
        if _passee(reset_iso, maintenant_ms / 1000):
            continue
        fenetres.append({
            "cle": libelle,
            "pct": float(limite.get("pourcent") or 0),
            "reset": _quand(reset_iso),
            "reset_iso": reset_iso,
            "taille": taille,
        })
    return fenetres or None


def tableau_aux_commandes(brut, maintenant_ms: float) -> bool:
    """Le tableau de bord s'occupe-t-il du releve en ce moment, meme s'il n'y arrive pas ?

    Le trou mesure le 30 decembre 2026 : quand le compte repond 429, le tableau se tait un
    quart d'heure et son fichier vieillit. Au bout de sept minutes, CHAQUE conversation le
    jugeait perime et appelait le compte elle-meme — neuf appels la ou le compte venait de
    demander le silence, donc un nouveau 429, donc un quart d'heure de plus. Le tableau
    ecrit maintenant ses tentatives, reussies ou non : s'il a essaye recemment, ou s'il a
    dit jusqu'a quand il se taisait, on se tait avec lui.
    """
    if not isinstance(brut, dict):
        return False

    def date(cle):
        v = brut.get(cle)
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0

    age = maintenant_ms - date("tentative")
    # Bornes des deux cotes : une horloge qui recule laisserait des dates dans le futur, et
    # l'agent se tairait en attendant un tableau qui n'existe plus.
    return 0 <= age <= PARTAGE_FRAIS * 1000 or 0 < date("recul") - maintenant_ms <= 3_600_000


class Instantane(dict):
    """Des pourcentages, et le releve dont ils viennent : sans lui, comparer deux fois le
    meme releve donnait un « ±0 pt » qui avait l'air d'une mesure."""

    releve: float | None = None


# Only the windows worth a glance. seven_day_opus is null on a Team seat — the weekly
# bucket covers every model there — so it is shown only when the account reports it.
# Le libelle dit la FONCTION de la fenetre, pas sa taille. « 5h » laissait croire qu'il
# restait cinq heures, alors que c'est la largeur du seau glissant : mesure faite, la fenetre
# affichee « 5h » se reinitialisait dans 1 h 10. Le temps restant se lit maintenant a cote.
FENETRES = [
    ("five_hour", "session", "fenêtre glissante de 5 heures"),
    ("seven_day", "semaine", "fenêtre glissante de 7 jours"),
    ("seven_day_opus", "semaine Opus", "fenêtre de 7 jours, Opus seulement"),
]
JOURS = ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."]
PALIERS = (50, 75, 90)


def _jeton() -> str | None:
    """Re-read every poll: Claude Code refreshes this file, so a cached token goes stale."""
    try:
        return json.loads(CREDENTIALS.read_text(encoding="utf-8"))["claudeAiOauth"]["accessToken"]
    except Exception:
        return None


def _quand(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        t = datetime.fromisoformat(iso).astimezone()
    except ValueError:
        return ""
    maintenant = datetime.now(timezone.utc).astimezone()
    if t.date() == maintenant.date():
        return t.strftime("%H:%M")
    return f"{JOURS[t.weekday()]} {t.strftime('%d/%m')}"


# Five minutes: the windows move slowly, and this endpoint has a rate limit of its own —
# polling it every minute earned a 429 during development, which is exactly the failure that
# leaves the header blank when you most want the number.
INTERVALLE = 300.0
ECART_MINIMUM = 60.0   # even a post-turn refresh will not call more often than this
REPLI_MAX = 1800.0
RELANCE_DEBUT = 15.0   # tant qu'on n'a rien lu du tout, on reessaie a ce rythme


class Quota:
    def __init__(self, tableau=None, intervalle: float = INTERVALLE):
        self.tableau = tableau
        self.intervalle = intervalle
        self.fenetres: list[dict] = []
        self._franchi: dict[str, int] = {}
        self._session: aiohttp.ClientSession | None = None
        self._pas_avant = 0.0
        self._echecs = 0
        self._plainte = False
        # Jusqu'a quand le compte nous a demande de nous taire. A part de `_pas_avant`, parce
        # que `force` a le droit de passer outre un simple delai, jamais outre un 429.
        self._recul = 0.0
        self._appele_a: float | None = None
        # La date du releve affiche, en temps d'horloge : c'est elle qui dit l'age du chiffre.
        # `_lu_a` ne dit que quand NOUS l'avons lu, et le fichier peut avoir cinq minutes.
        self.releve_a: float | None = None
        self._publie = None
        # Quand la derniere lecture reussie a eu lieu. Mesurer le cout d'un tour avec une
        # lecture vieille de cinq minutes donnerait un chiffre qui ne veut rien dire.
        self._lu_a: float | None = None

    def _reporter(self, secondes: float):
        self._pas_avant = time.monotonic() + secondes

    def _garder(self, fenetres: list[dict], releve_a: float):
        """Retenir un releve et le montrer — une seule fois s'il n'a pas change : on relit le
        fichier chaque minute, et republier le meme chiffre reveillerait la page pour rien."""
        self.fenetres = fenetres
        self.releve_a = releve_a
        for f in fenetres:
            self._alerter(f["cle"], f["pct"])
        vu = (releve_a, [(f["cle"], f["pct"], f["reset_iso"]) for f in fenetres])
        if self.tableau and vu != self._publie:
            self._publie = vu
            self.tableau.publier("quota", fenetres=fenetres, releve=releve_a)

    async def rafraichir(self, force: bool = False) -> bool:
        """Self-throttling: callers may ask as often as they like. On failure the last known
        reading is kept rather than cleared — a slightly stale percentage beats a blank."""
        # Ce que le tableau a deja paye, d'abord. Voir PARTAGE : a cinq interrogateurs
        # pour un point d'usage qui en tolere un, personne n'obtenait plus rien. Le lire ne
        # coute rien, donc aucun delai ne s'y applique.
        brut, maintenant = self._lire_partage(), time.time() * 1000
        partage = fenetres_du_partage(brut, maintenant)
        aux_commandes = tableau_aux_commandes(brut, maintenant)
        if partage is None and aux_commandes:
            # Trop vieux pour etre dit frais, mais c'est le dernier chiffre connu et quelqu'un
            # s'en occupe : on le montre avec son age plutot que d'appeler par-dessus.
            partage = fenetres_du_partage(brut, maintenant, float("inf"))
        if partage is not None:
            self._echecs = 0
            self._lu_a = time.monotonic()
            self._garder(partage, brut["horodatage"] / 1000)
            return True
        if aux_commandes:
            # Plus rien de vrai dans le fichier : ce qu'on affichait n'est pas plus vrai.
            self._garder([f for f in self.fenetres if not _passee(f["reset_iso"])],
                         self.releve_a)
            return bool(self.fenetres)
        horloge = time.monotonic()
        if horloge < self._recul or (not force and horloge < self._pas_avant):
            return bool(self.fenetres)
        # Meme presse, un appelant n'obtient pas deux appels dans la meme minute : chaque fin
        # de tour en demande un, et une rafale de tours courts suffisait a decrocher un 429.
        if self._appele_a is not None and horloge - self._appele_a < ECART_MINIMUM:
            return bool(self.fenetres)
        jeton = _jeton()
        if not jeton:
            self._reporter(ECART_MINIMUM)
            return False
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        self._appele_a = horloge
        try:
            async with self._session.get(URL, timeout=aiohttp.ClientTimeout(total=20), headers={
                "Authorization": f"Bearer {jeton}",
                "anthropic-beta": "oauth-2025-04-20",
                "anthropic-version": "2023-06-01",
                "Accept": "application/json",
            }) as r:
                if r.status == 429:
                    self._echecs += 1
                    self._reporter(min(ECART_MINIMUM * 2 ** self._echecs, REPLI_MAX))
                    self._recul = self._pas_avant
                    self._signaler("quota limité par l'API, nouvelle tentative plus tard")
                    return False
                if r.status != 200:
                    self._echecs += 1
                    self._reporter(min(ECART_MINIMUM * 2 ** self._echecs, REPLI_MAX))
                    self._signaler(f"quota indisponible (HTTP {r.status})")
                    return False
                donnees = await r.json()
        except Exception:
            self._echecs += 1
            self._reporter(min(ECART_MINIMUM * 2 ** self._echecs, REPLI_MAX))
            return False

        self._echecs = 0
        self._plainte = False
        self._lu_a = time.monotonic()
        # Le rythme de fond bat chaque minute pour relire le fichier ; l'appel, lui, garde
        # le sien. Un cheveu de moins que l'intervalle, sinon un battement sur deux tomberait
        # juste trop tot — c'est ce qui etalait le releve du tableau sur dix minutes.
        self._reporter(max(ECART_MINIMUM, self.intervalle - PARTAGE_RYTHME / 2))

        # Mesure par test : une charge qui n'est PAS un objet (liste, chaine) levait une
        # AttributeError et faisait tomber l'agent. L'endpoint est interne et non documente :
        # il a le droit de changer de forme, nous n'avons pas le droit de tomber.
        if not isinstance(donnees, dict):
            self._signaler("quota : reponse inattendue de l'API")
            return False

        fenetres = []
        for cle, libelle, taille in FENETRES:
            bloc = donnees.get(cle)
            if not isinstance(bloc, dict) or bloc.get("utilization") is None:
                continue
            pct = float(bloc["utilization"])
            fenetres.append({
                "cle": libelle, "pct": pct,
                "reset": _quand(bloc.get("resets_at")),
                # L'horodatage ABSOLU part au navigateur : il peut alors decompter tout seul,
                # sans un seul appel reseau de plus. Une echeance connue n'a pas besoin d'etre
                # redemandee pour etre affichee en temps reel.
                "reset_iso": bloc.get("resets_at") or "",
                "taille": taille,
            })
        if fenetres:
            self._garder(fenetres, time.time())
        return bool(fenetres)

    def _lire_partage(self):
        """Ce que le tableau a ecrit, tel quel. Jamais une exception : il peut ne pas exister."""
        try:
            return json.loads(PARTAGE.read_text())
        except Exception:
            return None

    def _signaler(self, message: str):
        """Complain once, not on every retry: the dashboard is for signal."""
        if self.tableau and not self._plainte:
            self._plainte = True
            self.tableau.publier("log", niveau="WARNING", source="quota", texte=message)

    def _alerter(self, libelle: str, pct: float):
        """One line in the stream each time a window crosses a threshold, so a run that ate
        the quota leaves a trace instead of only a header that silently moved."""
        atteint = max((p for p in PALIERS if pct >= p), default=0)
        if atteint > self._franchi.get(libelle, 0):
            self._franchi[libelle] = atteint
            if self.tableau:
                self.tableau.publier(
                    "quota_seuil", texte=f"{libelle} : {pct:.0f} % de la fenêtre consommés"
                )

    # --- ce qu'un tour a coute -----------------------------------------------
    # L'utilisation revient en POINTS ENTIERS (mesure : 30.0, 11.0 — jamais 30.4). La
    # granularite est donc d'un point de pourcentage, ce qui a deux consequences qu'il faut
    # assumer plutot que masquer :
    #
    # - un tour court affichera souvent « ±0 » : ce n'est pas une panne de mesure, c'est que
    #   le tour a coute moins d'un point ;
    # - la fenetre est PARTAGEE. Une autre session Claude Code, ou l'extension VS Code,
    #   consomme la meme. Ce qu'on mesure est donc « de combien la fenetre a bouge pendant ce
    #   tour », pas « ce que ce tour a coute ». Le libelle dit « fenetre », pas « cout », et
    #   c'est deliberé.
    AGE_MAX = 20.0   # au-dela, on relit avant de conclure

    def instantane(self) -> Instantane:
        """Les pourcentages actuels, par libelle de fenetre — et le releve qui les porte."""
        photo = Instantane((f["cle"], f["pct"]) for f in self.fenetres)
        photo.releve = self.releve_a
        return photo

    async def mesurer(self, depart: dict[str, float]) -> list[dict]:
        """De combien les fenetres ont bouge depuis `depart`.

        Relit si la derniere lecture est trop vieille — mais en passant par rafraichir(), qui
        garde son propre garde-fou anti-429 : mieux vaut un ecart non mesure qu'un endpoint
        qui nous ferme la porte et une en-tete vide pour le reste de la session.

        Aucun nouveau releve depuis le depart : rien n'a ete mesure, et on ne rend rien. Le
        tableau releve toutes les cinq minutes, donc un tour plus court se comparait a
        lui-meme et affichait « session ±0 pt » — un zero fabrique, sur un tour qui avait
        parfois coute trois points.
        """
        if not depart:
            return []
        vieux = self._lu_a is None or (time.monotonic() - self._lu_a) > self.AGE_MAX
        if vieux:
            await self.rafraichir(force=True)
        arrivee = self.instantane()
        releve = getattr(depart, "releve", None)
        if releve is not None and releve == arrivee.releve:
            return []
        ecarts = []
        for cle, avant in depart.items():
            apres = arrivee.get(cle)
            if apres is None:
                continue
            ecarts.append({"cle": cle, "delta": round(apres - avant, 1), "pct": apres})
        return ecarts

    @staticmethod
    def dire_ecarts(ecarts: list[dict]) -> str:
        """« 5h +1 pt (31 %) ». Une fenetre qui n'a pas bouge le dit aussi : savoir qu'un tour
        n'a rien coute est une information, pas un vide."""
        bouts = []
        for e in ecarts:
            d = e["delta"]
            signe = f"+{d:g}" if d > 0 else ("±0" if d == 0 else f"{d:g}")
            bouts.append(f"{e['cle']} {signe} pt ({e['pct']:.0f} %)")
        return " · ".join(bouts)

    @staticmethod
    def reste(iso: str | None) -> str:
        """Le temps qui reste avant reinitialisation, dit comme on le dirait."""
        if not iso:
            return ""
        try:
            t = datetime.fromisoformat(iso)
        except ValueError:
            return ""
        secondes = (t - datetime.now(timezone.utc)).total_seconds()
        if secondes <= 0:
            return "à l'instant"
        minutes = int(secondes // 60)
        if minutes < 60:
            return f"{minutes} min"
        heures, mins = divmod(minutes, 60)
        if heures < 24:
            return f"{heures} h {mins:02d}"
        return f"{heures // 24} j {heures % 24} h"

    @classmethod
    def reste_parle(cls, iso: str | None) -> str:
        """Le meme delai, mais dit correctement. Lu par une synthese vocale : « 1 h 09 »
        s'entend « un h zero neuf »."""
        if not iso:
            return ""
        try:
            t = datetime.fromisoformat(iso)
        except ValueError:
            return ""
        minutes = int((t - datetime.now(timezone.utc)).total_seconds() // 60)
        if minutes <= 0:
            return ""
        if minutes < 60:
            return f"{minutes} minute" + ("s" if minutes > 1 else "")
        heures, mins = divmod(minutes, 60)
        if heures >= 24:
            jours, h = divmod(heures, 24)
            dit = f"{jours} jour" + ("s" if jours > 1 else "")
            return dit + (f" et {h} heure" + ("s" if h > 1 else "") if h else "")
        dit = "une heure" if heures == 1 else f"{heures} heures"
        if mins:
            dit += f" et {mins} minute" + ("s" if mins > 1 else "")
        return dit

    def resume(self) -> str:
        if not self.fenetres:
            return "indisponible"
        return " · ".join(
            f"{f['cle']} {f['pct']:.0f} %"
            + (f" ({self.reste(f.get('reset_iso'))})" if f.get("reset_iso") else "")
            for f in self.fenetres)

    def resume_parle(self) -> str:
        """"5h 1 %" reads badly out loud; spell it."""
        if not self.fenetres:
            return "je n'arrive pas à lire le quota"
        dits = {"session": "la fenêtre de session", "semaine": "la semaine",
                "semaine Opus": "la semaine Opus"}
        bouts = []
        for f in self.fenetres:
            bout = f"{dits.get(f['cle'], f['cle'])} est à {f['pct']:.0f} pour cent"
            # Le temps restant est ce qui decide s'il faut lever le pied maintenant ou non :
            # il a plus de valeur parle que le pourcentage seul. Formate a part, parce que
            # « dans 1 heures 09 » n'est pas du francais — et c'est lu a voix haute.
            r = self.reste_parle(f.get("reset_iso"))
            if r:
                bout += f", elle se renouvelle dans {r}"
            bouts.append(bout)
        return " et ".join(bouts) + "."

    async def boucle(self):
        """Le rythme de fond.

        Tant qu'AUCUNE lecture n'a abouti, on reessaie vite : la lecture de demarrage peut
        echouer (429, jeton en cours de rafraichissement, reseau), et attendre cinq minutes
        laissait l'en-tete vide sans que rien ne l'explique — c'est ce qui donnait
        l'impression que les pastilles ne s'affichaient « pas tout le temps ».
        """
        while not self.fenetres:
            await asyncio.sleep(RELANCE_DEBUT)
            if await self.rafraichir(force=True):
                break
        while True:
            await asyncio.sleep(min(PARTAGE_RYTHME, self.intervalle))
            await self.rafraichir()

    async def fermer(self):
        if self._session and not self._session.closed:
            await self._session.close()
