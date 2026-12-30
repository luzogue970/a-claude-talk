#!/usr/bin/env python3
"""Toutes les suites, en une commande. À passer avant chaque fusion.

    ./tests.py              # tout
    ./tests.py -k tableau   # les suites dont le nom contient « tableau »
    ./tests.py --liste      # ce qui existe, et ce que ça couvre

Le tableau final dit ce qui est couvert PAR DOMAINE, pas seulement combien de tests passent :
un compte global rassure sans informer, alors qu'un domaine à zéro test se voit.

Certaines suites ont des exigences externes et s'abstiennent proprement plutôt que d'échouer :
`test_rendu` a besoin de Chrome, `test_noyau` et `test_boucle` appellent le vrai Claude Code
(donc consomment du quota), `test_conversation` synthétise de l'audio via Azure. Une suite
absente est signalée comme telle, jamais confondue avec une suite verte.
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parent
VOIX = RACINE / "voix"
PYTHON = RACINE / ".venv" / "bin" / "python"

# domaine -> ce qu'il protège. L'ordre va du plus isolé au plus intégré : une erreur de base
# se lit mieux avant les échecs en cascade qu'elle provoque.
SUITES = [
    ("intentions", "test_intentions.py", "py", "ordres locaux : toute formulation, et ce qui n'en est PAS un", False),
    ("journal", "test_journal.py", "py", "historique : portée par dossier, états, reprise", False),
    ("rejeu", "test_rejeu.py", "py",
     "relecture d'une conversation : une ligne signée « toi » vient vraiment de toi", False),
    ("historique-tot", "test_historique_tot.py", "py",
     "l'historique est là quand la page arrive, pas après le démarrage de « claude »", False),
    ("ecoutees", "test_ecoutees.py", "py",
     "une réponse jamais écoutée se voit, et ça survit au redémarrage", False),
    ("rejeu-gros", "test_rejeu_gros.py", "py",
     "une conversation de 334 Mo s'ouvre aussi vite qu'une petite", False),
    ("reglages", "test_reglages.py", "py",
     "réglages généraux : un seul endroit, les sessions neuves et celles qui tournent", False),
    ("reprise", "test_reprise_effort.py", "py",
     "reconstruire le client (effort, modèle) sans perdre la conversation", False),
    ("session-disparue", "test_session_disparue.py", "py",
     "une conversation a reprendre qui n'existe plus repart a neuf, et rend son port", False),
    ("attente", "test_attente_reponse.py", "py",
     "une question attend sa réponse : sans délai, visible, et elle survit", False),
    ("effort-cache", "test_effort_cache.py", "py",
     "l'effort ne bascule plus quand la bascule coûte plus qu'elle ne rapporte", False),
    ("contexte", "test_contexte.py", "py",
     "poids d'une conversation : paliers dits une fois, compactage annoncé", False),
    ("pompe", "test_pompe.py", "py",
     "liaison morte : la panne se dit, le tour se relâche, « débloque » repart", False),
    ("consommation", "test_consommation.py", "py",
     "quotas des moteurs : ce qui est compté, ce qui prime dessus", False),
    ("fenetre", "test_fenetre.py", "py",
     "fenêtre avant envoi : décompte, retenue, ordres immédiats", False),
    ("fusion", "test_fusion.py", "py",
     "regroupement des transcrits d'une même conversation", False),
    ("micro", "test_micro_coupe.py", "py",
     "micro coupé = plus un octet vers le nuage (et la veille)", False),
    ("sentinelle", "test_sentinelle.py", "py",
     "l'oreille écoute vraiment : panne silencieuse de la reconnaissance, et reprise", False),
    ("fil", "test_fil.py", "py",
     "les moteurs se construisent depuis le fil de travail", False),
    ("pupitre", "test_pupitre.py", "py", "conversations parallèles : baux micro et parole", False),
    # Quatre suites existaient sans jamais être lancées par cette commande : elles passaient,
    # mais elles ne protégeaient rien — un test qu'on ne lance pas est un test qui n'existe pas.
    ("assistant", "test_assistant.py", "py",
     "« Hey Claude » : les verrous qui empechent la facture de monter", False),
    ("porte-parole", "test_porte_parole.py", "py",
     "le débrief parlé : rien d'inventé n'atteint le haut-parleur", False),
    ("quota", "test_quota.py", "py",
     "les fenêtres de quota : lisibles, prononçables, et jamais fatales", False),
    ("ordres", "test_ordres.py", "py",
     "les ordres locaux : ce qui répond même quand tout le reste est bloqué", False),
    ("debrief", "test_debrief.py", "py",
     "le débrief : ce qu'on lit et ce qu'on entend sortent du même flux", False),
    ("fond", "test_fond.py", "py",
     "le travail qui continue après la réponse, et qui finit toujours par finir", False),
    ("delegues", "test_delegues.py", "py",
     "les agents délégués : qui travaille, et sur quoi, pendant que ça travaille", False),
    ("permission", "test_permission.py", "py",
     "ce qui passe sans demander, ce qui demande, et ce qui bascule", False),
    ("hey-claude", "test_assistant_conversation.py", "py",
     "« Hey Claude » : une conversation qui traîne facture la pièce entière", False),
    ("credits", "test_credits.py", "py",
     "les crédits hors forfait : garde-fou, alerte, et reprise seule en Opus", False),
    ("modele-courant", "test_modele_courant.py", "py",
     "sur quoi une conversation tourne EN CE MOMENT, lisible sans l'ouvrir", False),
    ("complexite", "test_complexite.py", "py",
     "l'effort choisi d'après la demande, et la décision rendue visible", False),
    ("recit", "test_recit.py", "py",
     "ce que Claude fait se lit en phrases entières, les mêmes en direct et en rouvrant", False),
    ("actions", "test_actions.py", "py", "ce que la page peut commander à l'agent", False),
    ("question", "test_question.py", "py", "les questions posées à voix haute, et leurs réponses", False),
    ("vocal", "test_vocal.py", "py",
     "le relais audio d'un autre appareil, et les photos jointes à la phrase", False),
    ("tableau", "test_tableau.py", "py", "serveur du tableau : état, commandes, rejeu, retenue", False),
    ("demarrage-visible", "test_demarrage_visible.py", "py",
     "entrer dans la conversation pendant que l'agent démarre, sans rien perdre", False),
    ("audio", "test_audio.py", "py",
     "un lancement de son qui n'échoue pas : texte, plages d'octets, pannes d'Azure", False),
    ("jusqu-au-bout", "test_jusqu_au_bout.py", "py",
     "une conversation va jusqu'au bout : reprise seule des pannes, tour figé repéré",
     False),
    ("une-seule-ecoute", "test_une_seule_ecoute.py", "py",
     "une demande, une seule écoute — même quand le travail se fait en plusieurs tours",
     False),
    ("question-en-plan", "test_question_en_plan.py", "py",
     "distinguer une réponse qui attend MA réponse d'un simple compte rendu", False),
    ("propositions", "test_propositions.py", "py",
     "ce qu'une réponse propose ne tombe pas dans le flux : repéré, listé, tranché", False),
    ("jointes", "test_jointes.py", "py",
     "les photos envoyées se voient après coup, et la route qui les sert ne sort pas du dossier", False),
    ("relance", "test_relance.py", "py",
     "reprise automatique au retour du quota : deux interrupteurs, un seul « non » suffit", False),
    ("pause-quota", "test_pause_quota.py", "py",
     "quota plein : les tâches ajoutées passent après celle qui a été interrompue", False),
    ("file-attente", "test_file_attente.py", "py",
     "« à la suite » : la tâche suivante part dans un tour NEUF, pas dans celui qui tourne",
     False),
    ("front", "test_front.js", "node", "interface, sans navigateur : dictée, filtres, indicateurs", False),
    ("micro-retour", "test_micro_retour.py", "py",
     "le micro après un aller-retour : la page raconte, l'agent écrit, rien ne devient un ordre", False),
    ("rail-navigateur", "test_rail_navigateur.py", "py",
     "la barre d'écoute glisse avec le son, sans à-coups, dans un vrai navigateur", False),
    ("entete-navigateur", "test_entete_navigateur.py", "py",
     "remonter le fil : l'en-tête tient en une ligne, sans que le texte saute", False),
    ("mouvement-navigateur", "test_mouvement_navigateur.py", "py",
     "rien ne se téléporte : bouton, notes, fil, en-tête et tâches glissent, image par image", False),
    ("maj-navigateur", "test_maj_navigateur.py", "py",
     "dans Chrome : je mets à jour, je vois chaque étape, et la page revient à jour", False),
    ("micro-navigateur", "test_micro_navigateur.py", "py",
     "dans Chrome : je dicte, je quitte, je reviens, je redicte — et le PC reçoit tout", False),
    ("rendu", "test_rendu.js", "node", "mise en page réelle, mesurée dans Chrome", True),
    ("tampon", "test_tampon.py", "py",
     "une grosse image ne coupe plus la liaison (coûte du quota)", True),
    ("noyau", "test_noyau.py", "py", "worker et porte-parole, avec le vrai Claude (coûte du quota)", True),
    ("boucle", "test_boucle.py", "py", "boucle vocale complète via AgentSession.run()", True),
    ("conversation", "test_conversation.py", "py", "assistant « Hey Claude » (désactivé) — audio via Azure", True),
]


def environnement(bac: str) -> dict:
    """Ce qu'une suite reçoit, lancée depuis un terminal ou depuis une conversation.

    Une conversation prête à tout ce qu'elle lance son port et le fichier où il est écrit :
    les tableaux d'essai y écrivaient le leur, et le tableau de bord allait frapper chez eux.
    Les files d'essai vont dans un bac : au vrai endroit, elles reviendraient dans une vraie
    conversation.

    Et toujours une conversation NEUVE : le 23 décembre 2026, quatre consignes d'essai ont été
    envoyées au vrai Claude dans la conversation ouverte, et s'y sont affichées sous « toi ».
    `VOIX_REPRENDRE`, héritée, passe devant `VOIX_NOUVELLE` : il faut l'ôter ET poser l'autre."""
    env = {**os.environ, "VOIX_ATTENTE": bac, "VOIX_NOUVELLE": "1",
           # Mes vrais reglages ne decident pas du resultat d'un test : la reprise
           # automatique coupee sur la machine ferait rougir une suite qui n'a rien.
           "VOIX_REPRISE": os.path.join(bac, "reprise"),
           "VOIX_REGLAGES": os.path.join(bac, "reglages.json")}
    for heritee in ("VOIX_UI_PORT", "VOIX_UI_PORTFILE", "VOIX_REPRENDRE",
                    "VOIX_REPRISE_AUTO"):
        env.pop(heritee, None)
    return env


def lancer(fichier: str, genre: str) -> tuple[int, str, float]:
    debut = time.monotonic()
    cmd = [str(PYTHON), fichier] if genre == "py" else ["node", fichier]
    try:
        with tempfile.TemporaryDirectory(prefix="claude-talk-attente-") as bac:
            r = subprocess.run(cmd, cwd=VOIX, capture_output=True, text=True, timeout=900,
                               env=environnement(bac))
        return r.returncode, (r.stdout + r.stderr), time.monotonic() - debut
    except subprocess.TimeoutExpired:
        return 124, "délai dépassé (900 s)", time.monotonic() - debut
    except FileNotFoundError as e:
        return 127, f"outil manquant : {e}", time.monotonic() - debut


# Les suites n'ont pas toutes le meme dialecte : certaines ecrivent « OK ... », d'autres
# « ok    ... », intentions ne rend qu'un bilan « 49/49 ». Un compteur qui n'en comprend
# qu'un seul affichait « VERTE 0 verif. » — un vert sur rien, la pire des sorties : il dit
# que c'est verifie alors qu'il n'a rien su lire.
import re as _re
_BILAN = _re.compile(r"^\s*[\w' ]+\s*:\s*(\d+)/(\d+)\s*$")


def compter(sortie: str) -> tuple[int, int]:
    """Combien de vérifications ont passé, combien ont échoué."""
    ok = ko = 0
    for l in sortie.splitlines():
        nu = l.lstrip()
        if nu.startswith(("OK", "ok ", "ok\t")):
            ok += 1
        elif nu.startswith(("ECHEC", "echec", "ÉCHEC")):
            ko += 1
        else:
            m = _BILAN.match(l)
            if m:
                passe, total = int(m.group(1)), int(m.group(2))
                ok += passe
                ko += total - passe
    return ok, ko


def main() -> int:
    ap = argparse.ArgumentParser(add_help=True, description=__doc__)
    ap.add_argument("-k", metavar="MOTIFS",
                    help="ne lancer que les suites correspondantes ; plusieurs motifs "
                         "séparés par des virgules (« -k front,tableau »)")
    ap.add_argument("--liste", action="store_true", help="lister sans rien lancer")
    ap.add_argument("--rapide", action="store_true",
                    help="sauter les suites qui coûtent du quota ou exigent Chrome")
    ap.add_argument("-v", "--verbeux", action="store_true", help="tout afficher")
    a = ap.parse_args()

    if not PYTHON.exists():
        print(f"venv introuvable : {PYTHON}", file=sys.stderr)
        print("  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt",
              file=sys.stderr)
        return 2

    # Plusieurs motifs, parce que « -k front,tableau » est ce qu'on tape naturellement — et
    # qu'avant, cette forme ne correspondait a rien et rendait un vert sur zero test.
    motifs = [m.strip() for m in (a.k or "").split(",") if m.strip()]
    choisies = [s for s in SUITES
                if (not motifs or any(m in s[0] or m in s[1] for m in motifs))
                and not (a.rapide and s[4])]

    if a.liste:
        print(f"\n  {len(SUITES)} suites, par domaine :\n")
        for nom, fichier, genre, quoi, lourde in SUITES:
            marque = " (lourde)" if lourde else ""
            print(f"  {nom:<13} {quoi}{marque}")
        print()
        return 0

    # Un feu vert sur zero test est le pire resultat possible : il dit « rien de casse »
    # alors que rien n'a ete verifie. On refuse plutot que de rassurer a tort.
    if not choisies:
        connues = ", ".join(s[0] for s in SUITES)
        print(f"\n  Aucune suite ne correspond à « {a.k} ».\n  Suites : {connues}\n",
              file=sys.stderr)
        return 2

    print(f"\n  {len(choisies)} suite(s) — « ./tests.py --liste » pour le détail\n")
    resultats, total_ok, total_ko = [], 0, 0
    for nom, fichier, genre, quoi, lourde in choisies:
        if not (VOIX / fichier).exists():
            resultats.append((nom, "ABSENTE", 0, 0, 0.0, quoi))
            continue
        code, sortie, duree = lancer(fichier, genre)
        ok, ko = compter(sortie)
        total_ok += ok
        total_ko += ko
        # Une suite qui s'abstient (Chrome absent, pas de clé) n'est pas une suite verte :
        # la confondre donnerait une couverture imaginaire.
        if code == 0 and ok == 0 and ("ignore" in sortie or "abstient" in sortie):
            etat = "IGNORÉE"
        elif code == 0 and ok == 0:
            # Sortie zero mais rien de compte : soit la suite ne verifie plus rien, soit elle
            # parle un dialecte que `compter` ne lit pas. Dans les deux cas ce n'est pas une
            # preuve, et l'appeler VERTE serait mentir sur la couverture.
            etat = "MUETTE"
        elif code == 0:
            etat = "VERTE"
        else:
            etat = "ROUGE"
        resultats.append((nom, etat, ok, ko, duree, quoi))
        signe = {"VERTE": "·", "ROUGE": "!", "IGNORÉE": "~", "MUETTE": "?"}[etat]
        print(f"  {signe} {nom:<13} {etat:<8} {ok:>4} vérif."
              + (f"  {ko} ÉCHEC" if ko else "") + f"   {duree:5.1f} s")
        if etat == "ROUGE" or a.verbeux:
            for l in sortie.splitlines():
                if a.verbeux or l.lstrip().startswith(("ECHEC", "Traceback", "  File", "    ")):
                    print(f"        {l}")

    print(f"\n  ── couverture par domaine ──\n")
    for nom, etat, ok, ko, duree, quoi in resultats:
        print(f"  {nom:<13} {etat:<8} {quoi}")

    muettes = [r for r in resultats if r[1] == "MUETTE"]
    if muettes:
        print("\n  MUETTE : " + ", ".join(r[0] for r in muettes)
              + " — sortie verte mais aucune vérification comptée.")
    rouges = [r for r in resultats if r[1] == "ROUGE"]
    absentes = [r for r in resultats if r[1] == "ABSENTE"]
    print(f"\n  {total_ok} vérifications passées, {total_ko} en échec, "
          f"{len(rouges)} suite(s) rouge(s)"
          + (f", {len(absentes)} absente(s)" if absentes else ""))
    if rouges:
        print("  ROUGE : " + ", ".join(r[0] for r in rouges))
        print("\n  Ne pas fusionner tant qu'une suite est rouge.")
    elif total_ok == 0:
        # Meme garde-fou une couche plus bas : des suites choisies mais toutes ignorees
        # (Chrome absent, aucune cle) ne prouvent rien non plus.
        print("\n  Aucune vérification n'a tourné — rien n'est prouvé. "
              "Vérifier Chrome et les clés.")
        return 2
    else:
        print("\n  Rien de cassé. Bon pour la fusion.")
    return 1 if rouges or absentes or muettes else 0


if __name__ == "__main__":
    sys.exit(main())
