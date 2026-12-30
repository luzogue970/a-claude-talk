"""Repartir tout seul quand la fenêtre de quota se rouvre : en a-t-on le droit ?

Demandé le 30 décembre 2026. Une tâche coupée par la limite de cinq heures repart d'elle-même
à la remise à zéro — très bien la nuit, très mal le jour où ce quota doit servir au travail :
il était entamé avant même qu'on s'assoie devant.

Deux interrupteurs, allumés par défaut, et **un seul « non » suffit** :

- le général, dans les réglages du tableau de bord (`reprise_auto`, `reglages.json`) ;
- celui de la conversation, dans sa page.

Tout se RELIT au moment de décider, c'est-à-dire à l'heure de la remise à zéro et non au
moment du mur : cinq heures les séparent, et c'est entre les deux qu'on change d'avis.
"""

import json
import logging
import os
import re
from pathlib import Path

import config
import reglages

log = logging.getLogger("relance")

CLE = "reprise_auto"
VARIABLE = reglages.VARIABLES[CLE]

# Un fichier par projet, et non un registre commun : neuf agents écrivent en même temps.
# Par PROJET et non par session : « nouvelle conversation » rallumerait sinon en silence ce
# qu'on a coupé, et c'est du quota qui partirait sans qu'on l'ait redemandé.
DOSSIER = Path(os.environ.get("VOIX_REPRISE") or Path(config.JOURNAL_DIR) / "reprise")

_NON = ("0", "non", "false", "off")
# Le choix que le disque a refuse : il vaut au moins tant que l'agent vit.
_en_memoire: bool | None = None


def _fichier() -> Path:
    projet = str(Path(config.WORKDIR).resolve())
    return DOSSIER / (re.sub(r"[^\w-]+", "-", projet).strip("-")[-120:] + ".json")


def generale() -> bool:
    """L'interrupteur du tableau de bord. Une variable posée à la main gagne sur lui.

    Le fichier est lu en direct : l'ordre diffusé par le tableau peut se perdre — agent en
    train de redémarrer, port recalé — et ce réglage-là ne doit pas dépendre d'un message."""
    a_la_main = (os.environ.get(VARIABLE) or "").strip().lower()
    if a_la_main:
        return a_la_main not in _NON
    valeur = reglages.lire().get(CLE, True)
    return valeur.strip().lower() not in _NON if isinstance(valeur, str) else valeur is not False


def ici() -> bool:
    """L'interrupteur de cette conversation. Allumé tant qu'on n'a pas dit non."""
    if _en_memoire is not None:
        return _en_memoire
    try:
        lu = json.loads(_fichier().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    return not (isinstance(lu, dict) and lu.get("actif") is False)


def choisir_ici(actif: bool) -> bool:
    """Retenir le choix de cette conversation. Faux si le disque l'a refusé."""
    global _en_memoire
    fichier = _fichier()
    _en_memoire = None
    try:
        if actif:
            fichier.unlink(missing_ok=True)
            return True
        fichier.parent.mkdir(parents=True, exist_ok=True)
        neuf = fichier.with_suffix(".neuf")
        neuf.write_text(json.dumps({"actif": False}), encoding="utf-8")
        os.replace(neuf, fichier)
        return True
    except OSError:
        log.warning("choix de reprise non enregistre", exc_info=True)
        _en_memoire = actif
        return False


def permise() -> bool:
    return generale() and ici()


def etat() -> dict:
    """Ce que la page et le tableau affichent."""
    g, i = generale(), ici()
    return {"active": g and i, "ici": i, "generale": g}
