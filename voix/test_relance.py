#!/usr/bin/env python3
"""Repartir tout seul au retour du quota : les deux interrupteurs, et ce qu'ils valent.

Demandé le 30 décembre 2026 : « on doit faire en sorte que ça ne soit pas utilisé à outrance
malgré moi ». Le défaut est allumé, un seul « non » suffit, et un « non » ne se rallume pas
en silence. Ce que la conversation en fait est dans test_pause_quota.py.
"""

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

BAC = tempfile.TemporaryDirectory(prefix="claude-talk-reprise-")
os.environ["VOIX_REPRISE"] = os.path.join(BAC.name, "reprise")
os.environ["VOIX_REGLAGES"] = os.path.join(BAC.name, "reglages.json")
os.environ.pop("VOIX_REPRISE_AUTO", None)

import config  # noqa: E402
import reglages  # noqa: E402
import relance  # noqa: E402

ok = True


def dire(bon, texte):
    global ok
    ok = ok and bool(bon)
    print(f"  {'OK  ' if bon else 'ECHEC'} {texte}")


def general(contenu):
    Path(os.environ["VOIX_REGLAGES"]).write_text(contenu, encoding="utf-8")


def tu_general():
    print("\n=== TU : l'interrupteur du tableau de bord ===")
    dire(relance.permise(), "sans aucun réglage, ça repart tout seul comme avant")
    for contenu, attendu, quoi in (
            ('{"reprise_auto": false}', False, "coupé dans les réglages : plus rien ne repart"),
            ('{"reprise_auto": true}', True, "rallumé : ça repart"),
            ('{"reprise_auto": "0"}', False, "« 0 » écrit à la main vaut non"),
            ('{"modele": "opus"}', True, "un fichier d'avant l'option vaut oui"),
            ("{abîmé", True, "un fichier illisible vaut le défaut, sans planter")):
        general(contenu)
        dire(relance.generale() is attendu, quoi)

    general('{"reprise_auto": true}')
    os.environ[relance.VARIABLE] = "0"
    dire(not relance.permise(), "la variable posée à la main gagne sur le fichier")
    os.environ[relance.VARIABLE] = ""
    dire(relance.permise(), "vide, elle ne vaut pas un choix")
    os.environ.pop(relance.VARIABLE)

    # Le piege : un agent relance herite de l'environnement du precedent. Figee la, la valeur
    # d'hier passerait pour un choix fait a la main, et rallumer n'aurait aucun effet.
    general('{"reprise_auto": false}')
    reglages.appliquer()
    dire(relance.VARIABLE not in os.environ,
         "le lancement ne fige pas ce réglage dans l'environnement de la conversation")
    general('{"reprise_auto": true}')
    dire(relance.permise(), "un changement vaut tout de suite, sans relancer l'agent")


def tu_ici():
    print("\n=== TU : l'interrupteur de la conversation ===")
    general("{}")
    dire(relance.choisir_ici(False) and not relance.permise(), "coupé ici : rien ne repart")
    dire(relance.etat() == {"active": False, "ici": False, "generale": True},
         "et la page sait lequel des deux est coupé")
    general('{"reprise_auto": true}')
    dire(not relance.permise(), "le général allumé ne passe pas par-dessus ce choix")

    avant, config.WORKDIR = config.WORKDIR, os.path.join(BAC.name, "autre")
    dire(relance.permise(), "la conversation d'un autre projet n'est pas touchée")
    config.WORKDIR = avant
    dire(not relance.ici(), "celle-ci reste coupée")

    dire(relance.choisir_ici(True) and relance.permise() and not relance._fichier().exists(),
         "rallumé : le défaut revient, et rien ne traîne sur le disque")
    general('{"reprise_auto": false}')
    dire(relance.etat() == {"active": False, "ici": True, "generale": False},
         "allumé ici mais coupé partout : ça reste coupé")
    general("{}")


def tu_disque_refuse():
    print("\n=== TU : le disque refuse ===")
    avant, relance.DOSSIER = relance.DOSSIER, Path("/proc/interdit")
    try:
        dire(relance.choisir_ici(False) is False, "le refus se sait, pour qu'on le dise")
        dire(not relance.permise(), "et la conversation reste coupée tant qu'elle est ouverte")
        dire(relance.choisir_ici(True) in (True, False) and relance.permise(),
             "rallumer marche quand même")
    finally:
        relance.DOSSIER, relance._en_memoire = avant, None
    relance._fichier().parent.mkdir(parents=True, exist_ok=True)
    for abime in ("", "[]", json.dumps({"actif": "peut-être"})):
        relance._fichier().write_text(abime, encoding="utf-8")
        dire(relance.ici(), f"un choix illisible ({abime!r}) vaut le défaut")
    relance._fichier().unlink()


if __name__ == "__main__":
    tu_general()
    tu_ici()
    tu_disque_refuse()
    print(f"\n{'TOUT VERT' if ok else 'DES ECHECS'}")
    sys.exit(0 if ok else 1)
