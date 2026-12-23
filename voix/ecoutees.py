"""Ce qui a deja ete ecoute, garde sur le disque.

« Si j'ai envoye plusieurs messages et que je ne sais plus ou j'en suis » : la page doit
pouvoir dire, reponse par reponse, laquelle n'a jamais ete entendue. Et le dire encore
apres un rechargement, une reconnexion, ou un agent relance — donc ni dans la page, ni dans
la memoire du processus.

La cle est l'identifiant que l'API donne a chaque message (`msg_…`). C'est le seul qui
existe a la fois en direct et dans le transcript qu'on relit a la reprise : le `p{n}` d'un
debrief repart de 1 a chaque processus.

Un fichier d'ajout, une ligne par reponse. Pas un JSON qu'on reecrit : plusieurs agents
tournent en meme temps sur le meme dossier, et deux reecritures concurrentes s'effacent
l'une l'autre, alors que deux ajouts d'une ligne se suivent.

La premiere ligne date la NAISSANCE du fichier. Tout ce qui a ete repondu avant n'a aucune
trace d'ecoute, et « pas de trace » n'est pas « jamais ecoute » : sans cette date, la mise en
service allumerait d'un coup des mois de reponses deja entendues.
"""

import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path

import config

log = logging.getLogger("voix.ecoutees")

FICHIER = Path(config.JOURNAL_DIR) / "ecoutees.jsonl"

# Ce qui arrive d'une page n'est pas digne de confiance : borne en forme et en longueur,
# pour qu'aucun texte ne finisse dans ce fichier a la place d'un identifiant.
_FORME = re.compile(r"[\w.:-]{1,100}")
MAX_PAR_ORDRE = 200

# Ce qu'on a deja lu, par chemin : (reponses ecoutees, naissance, taille du fichier lu).
# La taille dit s'il faut relire : un autre agent a pu noter une ecoute depuis, et une
# conversation passe de l'un a l'autre.
_connus: dict[str, tuple[set[str], float, int]] = {}


def _valide(rid) -> bool:
    return isinstance(rid, str) and bool(_FORME.fullmatch(rid))


def _ajouter(lignes: list[dict]) -> None:
    FICHIER.parent.mkdir(parents=True, exist_ok=True)
    with FICHIER.open("a", encoding="utf-8") as f:
        f.write("".join(json.dumps(d, ensure_ascii=False) + "\n" for d in lignes))


def _charger() -> tuple[set[str], float]:
    """L'ensemble des reponses ecoutees, et la date a partir de laquelle on sait.

    Rien ici ne leve : une ligne abimee est sautee, un disque plein laisse la page marcher
    sans memoire. Une reponse qu'on ne peut plus ouvrir parce que son temoin d'ecoute est
    illisible serait un tres mauvais echange.
    """
    cle = str(FICHIER)
    try:
        taille = FICHIER.stat().st_size
    except OSError:
        taille = 0
    connu = _connus.get(cle)
    if connu and connu[2] == taille:
        return connu[:2]
    # On repart de ce qu'on savait : une ecoute que le disque a refusee doit survivre a la
    # relecture, au moins le temps du processus.
    ids: set[str] = set(connu[0]) if connu else set()
    naissance = 0.0
    try:
        with FICHIER.open(encoding="utf-8", errors="replace") as f:
            for brut in f:
                try:
                    d = json.loads(brut)
                except ValueError:
                    continue
                if not isinstance(d, dict):
                    continue
                if _valide(d.get("id")):
                    ids.add(d["id"])
                n = d.get("naissance")
                if isinstance(n, (int, float)) and not isinstance(n, bool) and not naissance:
                    naissance = float(n)
    except FileNotFoundError:
        pass
    except OSError as erreur:
        log.warning("ecoutes illisibles : %s", erreur)
    if not naissance:
        naissance = connu[1] if connu else time.time()
        try:
            _ajouter([{"naissance": naissance}])
            taille = FICHIER.stat().st_size
        except OSError as erreur:
            log.warning("ecoutes non enregistrables : %s", erreur)
    _connus[cle] = (ids, naissance, taille)
    return ids, naissance


def preparer() -> None:
    """Dater la naissance du fichier AVANT la premiere reponse.

    Appele au lancement de l'agent. Sans ca, une conversation neuve n'ouvrirait le fichier
    qu'a la premiere ecoute, et tout ce qui a ete repondu avant passerait pour « d'avant ».
    """
    _charger()


def noter(ids) -> list[str]:
    """Retient ces reponses comme ecoutees. Rend celles qui ne l'etaient pas encore."""
    if not isinstance(ids, (list, tuple)):
        return []
    connus, _ = _charger()
    neufs = []
    for rid in ids[:MAX_PAR_ORDRE]:
        if _valide(rid) and rid not in connus and rid not in neufs:
            neufs.append(rid)
    if not neufs:
        return []
    connus.update(neufs)
    maintenant = time.time()
    try:
        _ajouter([{"id": rid, "quand": maintenant} for rid in neufs])
    except OSError as erreur:
        # Garde au moins pour la duree du processus, et dit au journal.
        log.warning("ecoute non enregistree : %s", erreur)
    return neufs


def est_ecoutee(rid) -> bool:
    return _valide(rid) and rid in _charger()[0]


def _horodate(quand) -> float | None:
    if isinstance(quand, (int, float)) and not isinstance(quand, bool):
        return float(quand)
    if not isinstance(quand, str) or not quand:
        return None
    try:
        return datetime.fromisoformat(quand.replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def etat(rid, quand=None) -> dict:
    """Ce que la page doit savoir d'une reponse REJOUEE, a poser dans son evenement.

    `vue` : ecoutee. `ancienne` : on ne peut pas savoir — sans identifiant, sans date, ou
    d'avant la naissance du fichier. Rien : jamais ecoutee, et ca merite d'etre montre.
    """
    if est_ecoutee(rid):
        return {"vue": True}
    t = _horodate(quand)
    if not _valide(rid) or t is None or t < _charger()[1]:
        return {"ancienne": True}
    return {}
