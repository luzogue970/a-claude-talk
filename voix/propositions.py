"""Les propositions faites en passant, pour qu'elles ne tombent pas dans le flux.

Le defaut qu'on corrige, dit tel quel : « regulierement je dev quelque chose, le dev est
fini, et en fait je ne regarde pas le message de reponse — je renvoie un message pour une
nouvelle chose ». Or la fin d'une reponse est precisement l'endroit ou l'on ecrit « ce qui
reste », « on pourrait aussi », « je ferais ensuite ». Ces phrases-la sont les seules de
toute la conversation qui proposent quelque chose, et ce sont celles qu'on lit le moins :
elles arrivent quand la tache est finie, donc quand l'attention est deja partie ailleurs.

Elles ne se perdent pas faute d'etre ecrites. Elles se perdent parce qu'elles vivent dans
un flux qui defile, et qu'un flux n'a pas d'etat : rien ne distingue une proposition qu'on
a traitee d'une proposition qu'on n'a jamais lue. Ce module leur donne cet etat, et un
endroit ou le lire — ouverte, faite, ecartee.

Volontairement sans modele, meme raison que `question_en_plan` : un appel de plus par tour
couterait chaque jour ce que la liste fait gagner, et une heuristique se teste — on sait
exactement ce qu'elle rate.

En cas de doute, on GARDE. Les deux erreurs ne coutent pas pareil : une proposition de trop
s'ecarte d'un doigt, une proposition manquee ne se rattrape jamais — c'est le symptome de
depart.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from pathlib import Path

import config

log = logging.getLogger("voix.propositions")

FICHIER = Path(config.JOURNAL_DIR) / "propositions.json"

# Ce qui PROPOSE. Au conditionnel ou au futur proche, presque toujours : une proposition se
# reconnait a ce qu'elle parle d'un travail qui n'a pas eu lieu. Les formes au passe
# (« il fallait », « j'ai propose ») decrivent ce qui est deja fait et n'engagent rien.
# La page porte la MEME liste (voix/tableau.py, MARQUEURS_PROP), parce qu'elle surligne sans
# attendre l'agent. Les deux ne peuvent pas etre partagees — l'une est en Python, l'autre dans
# du JavaScript servi en dur — alors `test_propositions.py` verifie qu'elles ne divergent pas :
# une phrase surlignee en jaune qui n'est PAS dans la liste fait chercher pendant dix minutes.
# Pas de \b devant un caractere accentue : JavaScript ne tient pas « à » pour un caractere de
# mot, et le motif n'y matcherait jamais.
MARQUEURS = [
    r"\bje (te )?propose\b",
    r"\bje sugg[èe]re\b",
    r"\bon (pourrait|devrait|gagnerait)\b",
    r"\bil (faudrait|faudra|resterait)\b",
    r"\bil reste [àa]\b",
    r"\breste [àa] faire\b",
    r"\bce qui reste\b",
    r"\bprochaine[s]? [ée]tape[s]?\b",
    r"[àa] faire (ensuite|plus tard|un jour)\b",
    r"\bje ferais (ensuite|bien)?\b",
    r"\bsi tu veux,? je (peux|pourrais)\b",
    r"\bje peux (aussi|ensuite|le faire)\b",
    r"(ça|cela|ca) m[ée]riterait\b",
    r"\bm[ée]riterait (d'|de |un|une)\b",
    r"\bune piste\b",
    r"\bpiste[s]? ([àa] creuser|possible)\b",
    r"\bla suite logique\b",
    r"\bl'[ée]tape d'apr[èe]s\b",
    r"\bje n'ai pas (trait[ée]|fait|couvert|touch[ée])\b",
    r"\bnon trait[ée]\b",
    r"\bpas (encore )?trait[ée]\b",
    r"\bun cran plus loin\b",
    r"\bam[ée]lioration[s]? (possible|[àa] faire)\b",
    r"\bdis-?\s?moi si j'(enchaîne|enchaine|y vais|attaque)\b",
    r"\bveux-tu que je\b",
    r"\btu veux que je\b",
]
_MARQUEURS = re.compile("|".join(MARQUEURS), re.IGNORECASE)

# Ce qui ANNULE un marqueur dans la meme phrase. « Il faudrait » precede d'une negation ou
# suivi d'un constat passe ne propose rien : « il aurait fallu », « on ne pourrait pas ».
_ANNULE = re.compile(r"\b(aurait fallu|ne pourrait pas|n'aurait|il fallait|j'ai propos[ée])\b",
                     re.IGNORECASE)

# Bornes de ce qu'on retient. En dessous, c'est un bout de phrase sans sujet (« à faire
# ensuite. ») qui ne veut plus rien dire hors de son contexte ; au-dessus, c'est un
# paragraphe entier, illisible dans une liste faite pour etre balayee du pouce.
MINI = 25
MAXI = 320
# Combien d'une seule reponse. Un bilan bavard en contient cinq ou six, et une liste de
# cinquante lignes est une liste que personne n'ouvre. Les premieres gagnent : une reponse
# annonce ce qui compte avant de deriver.
PAR_TOUR = 3


def _nettoyer(texte: str) -> str:
    """Oter les blocs de code et les URL, GARDER le code en ligne sans ses accents graves.

    La difference avec `question_en_plan` est voulue : la il s'agissait d'oter des « ? »
    parasites, ici il s'agit de lire une phrase. « 94 conversations n'ont pas de ligne
    `_fin` » perd son objet si on efface `_fin`, et la proposition devient illisible dans
    une liste ou elle est seule, sans le message autour.
    """
    t = re.sub(r"```.*?```", " ", texte, flags=re.S)
    t = re.sub(r"```.*", " ", t, flags=re.S)
    t = re.sub(r"`([^`\n]*)`", r"\1", t)
    t = re.sub(r"https?://\S+", " ", t)
    t = re.sub(r"\*\*([^*\n]+)\*\*", r"\1", t)        # le gras n'ajoute rien a une liste
    return "\n".join(l for l in t.splitlines() if not l.lstrip().startswith(">"))


def _phrases(texte: str) -> list[str]:
    """Phrase par phrase, mais une puce est une phrase meme sans point final.

    Les propositions s'ecrivent en liste une fois sur deux — « Ce qui reste : » puis trois
    tirets. Decouper sur la seule ponctuation collerait les trois en un seul bloc, et la
    liste afficherait un pave au lieu de trois choses a traiter separement.
    """
    out = []
    for ligne in texte.splitlines():
        ligne = re.sub(r"^\s*([-*+•]|\d+[.)])\s+", "", ligne).strip()
        if not ligne:
            continue
        out.extend(m.strip() for m in re.split(r"(?<=[.!?…])\s+", ligne) if m.strip())
    return out


def _cle(texte: str) -> str:
    """L'identite d'une proposition, insensible a la ponctuation et a la casse.

    Sert a ne pas empiler dix fois la meme : une proposition non traitee revient souvent
    dans le bilan du tour suivant, mot pour mot ou presque."""
    mots = re.findall(r"\w+", texte.lower())
    return hashlib.sha1(" ".join(mots).encode("utf-8")).hexdigest()[:12]


def _mots(texte: str) -> set[str]:
    """Les mots qui PORTENT du sens. Les outils grammaticaux sont partout, donc ne
    distinguent rien : deux phrases sans rapport partagent « que », « de », « le »."""
    return {m for m in re.findall(r"\w{4,}", texte.lower())
            if m not in {"dans", "pour", "avec", "sans", "cette", "plus", "tout", "tous",
                         "faire", "fait", "mettre", "chose", "choses", "quand", "donc",
                         "mais", "elle", "elles", "leur", "comme", "aussi", "bien"}}


# Le CADRE NARRATIF, et c'est la premiere chose qu'on ote. Une reponse de fin de tour
# emballe ce qu'elle propose dans la facon dont elle le raconte : « Ce que je ferais
# ensuite : », « Ce qui reste, et c'est ton geste : », « Il reste a ». Garde tel quel, le
# registre affiche des lignes qui parlent de la reponse au lieu de dire la chose a faire —
# « on n'a pas des informations du meta-discours du type "je vais faire ca mais il y a
# cette fonctionnalite-la plutot" : pour moi, directement la fonctionnalite ».
#
# Borne a quatre-vingts caracteres avant les deux-points : au-dela, ce n'est plus une
# amorce, c'est une phrase entiere dont les deux-points introduisent une explication, et la
# decapiter perdrait le sujet.
_CADRE = re.compile(
    r"^\s*(ce (que|qui)\b|il (reste|restera|resterait)\b|la suite\b|prochaine [ée]tape\b|"
    r"ensuite\b|apr[èe]s (ça|cela)\b|[àa] faire\b|reste\b)[^:]{0,80}:\s*",
    re.IGNORECASE)

# La meme chose SANS deux-points, parce que la tournure la plus courante n'en a pas : « Il
# reste à appuyer sur Mettre à jour » annonce la tache dans la foulee. Liste etroite et
# ancree au debut de phrase : « il reste » au milieu d'un raisonnement ne se touche pas.
_CADRE_DIRECT = re.compile(
    r"^\s*(il (reste|resterait|restera|faudrait|faut)\s+(encore\s+)?([àa]\s+)?|"
    r"reste\s+[àa]\s+|ensuite,?\s+|la suite,?\s+c'est\s+|"
    r"ce qu'il (reste|faut|faudrait)\s+([àa]\s+)?(faire\s+)?,?\s*)", re.IGNORECASE)

# Ce qui demande une permission plutot que de nommer une tache. « Dis-moi si tu veux que
# je monte la version » n'est pas une fonctionnalite : c'est le cadre, et la tache est
# derriere le « que je ».
_PERMISSION = re.compile(
    r"^\s*(dis-?\s?moi si tu veux que (je|j')|tu veux que (je|j')|veux-tu que (je|j')|"
    r"je peux\b|on peut\b|si tu veux,? (je|j'))\s*", re.IGNORECASE)


# Un pronom en tete de phrase n'a plus d'antecedent : il pointe vers ce que le decapage
# vient justement d'oter.
_CLITIQUE = re.compile(r"^(le|la|les|l'|te|t'|me|m'|lui|leur|y|en|se|s')\b", re.IGNORECASE)


def sans_cadre(phrase: str) -> str:
    """La phrase debarrassee de la facon dont elle etait racontee.

    Deux decapages, dans cet ordre, parce qu'ils s'enchainent : « Ce qui reste : dis-moi
    si tu veux que je monte la version » perd d'abord son cadre, puis sa demande de
    permission, et il reste « monte la version ».

    Le repli est toujours la phrase d'origine : un decapage qui ne laisserait que trois
    caracteres a mange le sujet, et une ligne vide dans la liste est pire qu'une ligne
    bavarde.
    """
    avant = (phrase or "").strip()
    apres = _CADRE.sub("", avant).strip()
    apres = _CADRE_DIRECT.sub("", apres).strip()
    # La demande de permission ne s'ote QUE si ce qui reste tient debout tout seul. « Dis-moi
    # si tu veux que je le pousse quand même » decapite donne « Le pousse quand même » : le
    # pronom n'a plus d'antecedent, et la ligne est moins lisible qu'avant. Mesure sur les
    # quinze entrees du registre du 26 novembre 2026 — trois sur quatre tombaient dans ce
    # cas. On laisse alors la phrase entiere : la reecriture par le modele la reprendra.
    sans_permission = _PERMISSION.sub("", apres).strip()
    if sans_permission != apres and not _CLITIQUE.match(sans_permission):
        apres = sans_permission
    if len(apres) < 12:
        return avant
    # La majuscule se perd au decapage : « Ce qui reste : créer le raccourci » donnait
    # « créer le raccourci », en minuscule au milieu d'une liste de lignes capitalisees.
    return apres[0].upper() + apres[1:]


def extraire(texte: str) -> list[str]:
    """Les propositions de ce texte, dans l'ordre ou elles sont ecrites.

    On balaie TOUT le texte, pas seulement la fin — l'inverse exact de `question_en_plan`,
    et pour une raison dite telle quelle : « des fois elles sont au milieu du message, je ne
    les regarde pas ». Une question engage la suite de la conversation, donc elle se tient a
    la fin ; une proposition se glisse ou elle veut.
    """
    if not texte or not texte.strip():
        return []
    trouvees: list[str] = []
    vues: set[str] = set()
    for ph in _phrases(_nettoyer(texte)):
        if not _MARQUEURS.search(ph) or _ANNULE.search(ph):
            continue
        ph = sans_cadre(ph.strip(" -—•\t"))
        if not MINI <= len(ph) <= MAXI:
            continue
        cle = _cle(ph)
        if cle in vues:
            continue
        vues.add(cle)
        trouvees.append(ph)
        if len(trouvees) >= PAR_TOUR:
            break
    return trouvees


# Ce qu'on garde du message autour. Mesure du 30 novembre 2026, dite telle quelle :
# « des fois je n'arrive pas a comprendre de quoi ca parle ». Une tache nue — « Trancher le
# pont vers Sante » — est parfaitement claire le jour ou on l'ecrit et parfaitement opaque
# trois semaines apres : elle a perdu le paragraphe qui disait POURQUOI.
#
# Ce plafond-la est un compromis tenu : assez pour le paragraphe entier d'ou la phrase
# vient et celui qui l'annonce, trop peu pour faire du registre une copie de la
# conversation. Au-dela, le fichier grossit sans fin et le panneau devient illisible sur un
# telephone — on remplacerait une ligne qu'on ne comprend pas par un pave qu'on ne lit pas.
CONTEXTE_MAX = 900
# En dessous, le paragraphe trouve ne dit rien a lui seul (« Et ensuite : ») : on remonte
# d'un cran pour attraper celui qui l'annonce.
CONTEXTE_MINI = 220
# Ce qu'il faut de mots communs pour tenir un paragraphe pour celui d'ou vient la phrase.
# La phrase a ete DECAPEE de son cadre avant d'arriver ici, donc on ne peut pas la
# retrouver telle quelle : on la reconnait a ses mots, pas a ses caracteres.
SEUIL_CONTEXTE = 0.45


def contexte_de(texte: str, phrase: str, plafond: int = CONTEXTE_MAX) -> str:
    """Le passage de la reponse d'ou cette phrase vient, ou "" si on ne le retrouve pas.

    On ne cherche PAS la phrase telle quelle : `sans_cadre` l'a reecrite avant
    l'enregistrement, et une recherche litterale echouerait precisement sur les lignes qui
    en avaient le plus besoin. On cherche le paragraphe qui partage le plus de mots avec
    elle — insensible au decapage, a la ponctuation et aux majuscules.
    """
    if not texte or not phrase:
        return ""
    siens = _mots(phrase)
    if not siens:
        return ""
    blocs = [b.strip() for b in re.split(r"\n\s*\n", _nettoyer(texte)) if b.strip()]
    if not blocs:
        return ""
    scores = [len(siens & _mots(b)) / len(siens) for b in blocs]
    i = max(range(len(blocs)), key=lambda k: scores[k])
    if scores[i] < SEUIL_CONTEXTE:
        return ""
    morceau = blocs[i]
    # Le paragraphe qui ANNONCE la liste. « Ce qui reste : » suivi de trois tirets met la
    # raison dans le bloc d'avant — meme forme que `question_en_plan._queue`, et meme
    # raison : ne regarder que le bloc trouve ratait la moitie des cas.
    if len(morceau) < CONTEXTE_MINI and i > 0:
        avant = blocs[i - 1]
        if len(avant) + len(morceau) + 2 <= plafond:
            morceau = avant + "\n\n" + morceau
    if len(morceau) > plafond:
        morceau = morceau[:plafond].rsplit(" ", 1)[0] + "…"
    return morceau.strip()


# --- le registre ---------------------------------------------------------------------
def _lire() -> list[dict]:
    try:
        donnees = json.loads(FICHIER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return donnees if isinstance(donnees, list) else []


def _ecrire(tout: list[dict]) -> None:
    try:
        FICHIER.parent.mkdir(parents=True, exist_ok=True)
        FICHIER.write_text(json.dumps(tout, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        log.debug("propositions non enregistrees", exc_info=True)


def enregistrer(textes: list[str], projet: str = "", session: str = "",
                conversation: str = "", quand: float | None = None,
                genre: str = "", reponse: str = "") -> list[dict]:
    """Ajouter ce qui est neuf, et rendre ce qui vient d'etre ajoute.

    Une proposition deja connue n'est PAS re-ouverte : l'ecarter puis la voir revenir au
    tour suivant parce que le bilan l'a répétée serait la meilleure facon de faire fermer
    la liste pour de bon.
    """
    if not textes:
        return []
    tout = _lire()
    connues = {p.get("cle") for p in tout}
    neuves = []
    for texte in textes:
        cle = _cle(texte)
        if cle in connues:
            continue
        connues.add(cle)
        neuve = {"cle": cle, "texte": texte, "projet": projet, "session": session,
                 "conversation": conversation, "quand": quand or time.time(),
                 "etat": "ouverte"}
        # Le passage d'ou la phrase vient. Ecrit MAINTENANT ou jamais : c'est le seul
        # instant ou la reponse complete existe encore ailleurs que dans le flux, et une
        # ligne qu'on relit trois semaines apres n'a plus rien autour d'elle.
        autour = contexte_de(reponse, texte) if reponse else ""
        if autour and autour != texte:
            neuve["contexte"] = autour
        # Le genre n'est ecrit que s'il y en a un : les enregistrements d'avant la 0.43.0
        # n'en ont pas, et une proposition reste le cas par defaut. Un champ absent se lit
        # donc comme « proposition » des deux cotes, sans migration du fichier.
        if genre:
            neuve["genre"] = genre
        neuves.append(neuve)
    if neuves:
        _ecrire(tout + neuves)
    return neuves


def ouvertes(projet: str = "", session: str = "") -> list[dict]:
    """Ce qui attend encore DANS CETTE CONVERSATION, la plus RÉCENTE d'abord.

    L'ordre compte : une proposition d'il y a trois semaines a de bonnes chances d'etre
    perimee, et la liste se lit par le haut sur un telephone.

    Le filtre par session est la correction du 26 novembre 2026 : « j'ai ouvert deux
    conversations differentes et la liste etait la meme ». Le registre reste commun — une
    proposition se solde depuis n'importe ou, et c'est voulu — mais ce qu'on MONTRE est ce
    qui a ete propose ici. Une liste qui melange quatre projets ne se traite pas : on ne
    sait pas de quoi chaque ligne parle, donc on n'en tranche aucune.

    Sans session demandee, tout est rendu : c'est ce dont vivent `compter()` sans
    argument, l'amorce et les tests.
    """
    tout = [p for p in _lire() if p.get("etat") == "ouverte"]
    if projet:
        tout = [p for p in tout if p.get("projet") == projet]
    if session:
        tout = [p for p in tout if p.get("session") == session]
    return sorted(tout, key=lambda p: p.get("quand") or 0, reverse=True)


def compter(projet: str = "", session: str = "") -> int:
    return len(ouvertes(projet, session))


# Ce qu'on garde a l'ecran de ce qui est deja tranche. Assez pour retrouver « le truc d'hier
# que j'ai ecarte trop vite », pas assez pour que la liste devienne une archive qu'on fait
# defiler.
TRANCHEES_VUES = 12


def tranchees(limite: int = TRANCHEES_VUES, session: str = "") -> list[dict]:
    """Ce qui a ete fait ou ecarte, le plus RECEMMENT tranche d'abord.

    Sans ça, le panneau est vide des que tout est traite — et un bouton qui n'ouvre rien
    cesse d'etre appuye. Surtout : ecarter est le geste le plus rapide des trois, donc
    celui qu'on rate ; il faut pouvoir revenir dessus, et c'est le seul endroit ou le
    texte de la proposition existe encore.
    """
    faits = [p for p in _lire() if p.get("etat") in ("faite", "ecartee")]
    if session:
        faits = [p for p in faits if p.get("session") == session]
    faits.sort(key=lambda p: p.get("repondu") or p.get("quand") or 0, reverse=True)
    return faits[:max(0, limite)]


# Les deux genres d'une ligne, et il n'y en a que deux. « Je veux vraiment qu'il y ait des
# fonctionnalites qui soient proposees... et la j'ai l'impression que c'est pas clairement
# des fonctionnalites proposees ou des corrections proposees. » Le registre les ecrit sous
# ces deux cles exactes : la page et le tableau de bord lisent le meme fichier, et un mot
# traduit d'un cote serait un mot que l'autre ne reconnait pas.
FONCTIONNALITE = "fonctionnalite"
CORRECTION = "correction"

# L'etat de ce qui n'etait pas une tache. Pas « ecartee » : ecarter est un GESTE, celui de
# Mathieu, et le relire dans « deja tranche » doit vouloir dire « j'ai dit non ». Pas
# supprime non plus — la cle reste dans le fichier, et c'est elle qui empeche la phrase de
# revenir au tour suivant quand le bilan la repete mot pour mot.
SANS_TACHE = "sans_tache"


def preciser(cle: str, fiche: dict) -> bool:
    """Ecrire la FICHE d'une proposition : son genre, son titre, pourquoi, et ce que ça change.

    La cle ne bouge PAS : elle est le hachage de la phrase d'origine, et c'est elle qui
    empeche la meme proposition de s'empiler quand le bilan du tour suivant la repete mot
    pour mot. La recalculer sur le titre ferait revenir, sous un autre nom, ce qu'on vient
    d'ecarter — et une reecriture n'est pas deterministe, donc deux fois la meme phrase
    donneraient deux cles.

    L'original part dans `source` : c'est lui que `resoudre` reconnait quand on redemande
    la chose avec les mots de la reponse d'origine.

    Chaque champ est pose SEULEMENT s'il vaut quelque chose. Une fiche partielle — un
    titre sans pourquoi, parce que le modele n'a pas tenu la forme — ne doit pas effacer ce
    qui etait deja la.
    """
    if not isinstance(fiche, dict):
        return False
    tout = _lire()
    touche = False
    for p in tout:
        if p.get("cle") != cle:
            continue
        titre = (fiche.get("texte") or "").strip()
        if titre and p.get("texte") != titre:
            p.setdefault("source", p.get("texte", ""))
            p["texte"] = titre
            touche = True
        for champ in ("genre", "pourquoi", "effet"):
            valeur = (fiche.get(champ) or "").strip()
            if valeur and p.get(champ) != valeur:
                p[champ] = valeur
                touche = True
    if touche:
        _ecrire(tout)
    return touche


def reformuler(cle: str, enonce: str) -> bool:
    """Remplacer le seul texte affiche. Un `preciser` qui ne porte que le titre."""
    enonce = (enonce or "").strip()
    return preciser(cle, {"texte": enonce}) if enonce else False


def sans_tache(cle: str) -> bool:
    """Sortir de la liste une phrase qui n'etait pas une tache — sans l'oublier.

    Le tri qui manquait. L'extraction attrape une TOURNURE (« il faudrait », « on
    pourrait ») ; elle ne sait pas distinguer une chose a faire d'un constat, d'une
    information, ou d'une question qui n'appelle aucun travail. Trois lignes sur quatre du
    registre reel etaient dans ce cas, et c'est ce qui faisait fermer la liste : « je ne
    sais meme pas ce que ça ferait en envoyant le dev ».

    Elle disparait de la liste ET de « deja tranche » : la relire n'apprendrait rien, et la
    place sous le trait est celle des decisions qu'on peut vouloir reprendre.
    """
    return marquer(cle, SANS_TACHE)


def marquer(cle: str, etat: str) -> bool:
    """Changer l'etat d'une proposition. Vrai si elle existait."""
    tout = _lire()
    touche = False
    for p in tout:
        if p.get("cle") == cle:
            p["etat"] = etat
            p["repondu"] = time.time()
            touche = True
    if touche:
        _ecrire(tout)
    return touche


# Ce qu'il faut de mots communs pour dire « c'est de ça qu'il parle ». Mesure a la main sur
# les propositions du dossier : en dessous, deux phrases du meme projet se ressemblent
# toujours un peu — elles parlent des memes fichiers — et tout se fermerait tout seul.
SEUIL_REPRISE = 0.55


def resoudre(message: str) -> list[str]:
    """Fermer les propositions que CE message reprend, et dire lesquelles.

    « Tant que je n'ai pas dit : ce truc-là, mets-le en place » — c'est le moment ou une
    proposition cesse d'attendre. On le reconnait au recouvrement des mots qui portent du
    sens : demander la mise en place d'une proposition, c'est presque toujours la citer.

    On penche vers GARDER : une proposition fermee a tort disparait sans bruit, alors qu'une
    proposition gardee a tort se voit, et s'ecarte d'un doigt.
    """
    mots = _mots(message or "")
    if len(mots) < 3:
        return []
    fermees = []
    for p in ouvertes():
        # L'enonce ET la phrase d'origine : apres reformulation, redemander la chose avec
        # les mots de la reponse qui l'avait proposee ne reconnaitrait plus rien.
        candidats = [m for m in (_mots(p.get("texte", "")), _mots(p.get("source", ""))) if m]
        if not candidats:
            continue
        if max(len(s & mots) / len(s) for s in candidats) >= SEUIL_REPRISE:
            marquer(p["cle"], "faite")
            fermees.append(p["texte"])
    return fermees


# Ce qui, dans un compte rendu, annonce une chose FAITE.
#
# Premiere forme : une liste blanche de verbes (« j'ai ajoute », « j'ai corrige »...). Elle
# avait le defaut des listes de chemins que `version-projet` evitait deja cote socle : elle
# a toujours un verbe de retard, et le verbe qui manque est exactement celui du chantier du
# jour. « J'ai borne l'attente de la liaison a trois secondes » n'y etait pas, donc la ligne
# restait ouverte pour toujours.
#
# On part donc de la FORME — premiere personne, passe compose, participe — et on retranche
# ce qui, sous cette forme, ne dit rien d'une action : une intention (« j'ai pense »,
# « j'ai voulu », « j'ai essaye »), un constat (« j'ai vu », « j'ai remarque »), et surtout
# « j'ai propose », qui est la proposition elle-meme et la fermerait en la posant.
#
# Ce n'est pas l'etroitesse du verbe qui protege d'une fermeture a tort, c'est le
# RECOUVREMENT exige plus bas : une phrase qui reprend la moitie des mots d'une proposition
# parle de cette proposition-la, quel que soit le verbe qui la porte.
_PAS_UN_FAIT = (
    r"(?!(?:propos|sugg[ée]r|envisag|pens|essay|tent|h[ée]sit|souhait|"
    r"remarqu|constat|compris|oubli)\w*\b"
    r"|(?:vu|cru|voulu|pu|d[ûu])\b)"
)
_PARTICIPE = r"\w{2,}(?:[ée]e?s?|ies?|is|it|ue?s?|erte?s?|eints?)\b"

_ACCOMPLI = re.compile(
    r"\bc'est (fait|corrig[ée]e?|r[ée]gl[ée]e?|en place|livr[ée]e?|pos[ée]e?)\b"
    r"|\b(?:j'ai|je l'ai|je les ai|on a|on l'a|nous avons)\s+(?:\w+ment\s+)?"
    + _PAS_UN_FAIT + _PARTICIPE +
    r"|\b(est|sont) (d[ée]sormais |maintenant |d[ée]j[àa] )?"
    r"(fait|faite|faits|faites|corrig[ée]e?s?|r[ée]gl[ée]e?s?|en place|livr[ée]e?s?|"
    r"branch[ée]e?s?|ajout[ée]e?s?|pos[ée]e?s?|[ée]crite?s?)\b"
    r"|\btout est (commit[ée]|pouss[ée]|livr[ée]|en place|vert)\b",
    re.IGNORECASE)

SEUIL_ACCOMPLI = 0.45
SEUIL_CANDIDAT = 0.30


def accomplies(reponse: str) -> list[str]:
    """Les phrases de ce compte rendu qui annoncent une chose FAITE.

    Phrase par phrase, jamais la reponse entiere : un compte rendu de fin de tour recouvre
    a peu pres n'importe quelle proposition du meme projet — c'est le meme fichier, les
    memes noms propres — et tout se fermerait d'un coup.

    La ligne de bilan des taches de fond (« 77 action(s) : lance... ») est ecartee : elle
    porte des verbes d'accompli par construction et ne parle d'aucune proposition.
    """
    gardees = []
    for phrase in _phrases(_nettoyer(reponse or "")):
        if phrase.startswith("*") or " action(s)" in phrase:
            continue
        if _ACCOMPLI.search(phrase):
            gardees.append(phrase)
    return gardees


# Combien de mots il faut a une proposition pour qu'un recouvrement veuille dire quelque
# chose. Mesure le 12 decembre 2026 sur le registre reel : « Dis-moi si j'y vais. » n'a
# qu'un seul mot significatif, donc n'importe quel compte rendu qui le prononce la recouvre
# A CENT POUR CENT. Une ligne courte se fermerait sur une coincidence, et c'est exactement
# la fermeture a tort qui disparait sans bruit. Sous ce plancher, on ne ferme pas — la
# ligne se trie d'un doigt, ce qui est le geste que ces lignes-la appellent de toute facon.
MOTS_POUR_TRANCHER = 2


def _recouvrement(p: dict, phrases: list[set[str]]) -> float:
    """Quelle part de cette proposition une phrase d'accompli reprend, au mieux."""
    siens = [m for m in (_mots(p.get("texte", "")), _mots(p.get("source", "")))
             if len(m) >= MOTS_POUR_TRANCHER]
    if not siens or not phrases:
        return 0.0
    return max(len(s & m) / len(s) for s in siens for m in phrases)


def solder_accomplies(reponse: str, projet: str = "") -> tuple[list[str], list[dict]]:
    """Fermer ce que CE tour vient de faire, et dire ce qui reste a arbitrer.

    Le defaut qu'on corrige, dit tel quel : « la feature est dev, et la question continue
    d'exister dans socle ». `resoudre` ne regarde que la DEMANDE — il ferme ce que Mathieu
    vient de reclamer. Mais une proposition est aussi faite quand personne ne l'a demandee :
    elle tombe en cours de chantier, l'agent la fait au passage, et rien ne la ferme. La
    carte du tableau continue alors de proposer de lancer un travail deja livre.

    Deux etages, et chacun est honnete tout seul :

    - le premier FERME, sur un recouvrement fort avec une phrase qui annonce la chose
      faite. Il est gratuit, synchrone, et mesure a zero fermeture a tort ;
    - le second ne fait que DESIGNER. En dessous de ce seuil le crible ne sait plus, et
      c'est un modele qui tranche — en tache de fond, et seulement quand il y a de quoi.

    Mesure du 12 decembre 2026, le crible passe sur le registre reel (78 lignes) croise
    avec les soixante derniers transcripts : DIX propositions fermees, et les dix etaient
    deja tranchees a la main. Aucune ouverte touchee. C'est cette mesure-la, et pas
    l'etroitesse d'une liste de verbes, qui autorise le premier etage a fermer tout seul.

    On filtre par PROJET, pas par session : une session se reprend et change
    d'identifiant, alors qu'un compte rendu ne parle jamais du depot d'a cote. Fermer la
    proposition d'un autre projet parce que les mots se recouvrent serait exactement la
    fermeture a tort qu'on refuse.
    """
    phrases = [m for m in (_mots(p) for p in accomplies(reponse)) if m]
    if not phrases:
        return [], []
    fermees: list[str] = []
    candidates: list[dict] = []
    for p in ouvertes(projet):
        score = _recouvrement(p, phrases)
        if score >= SEUIL_ACCOMPLI:
            marquer(p["cle"], "faite")
            fermees.append(p.get("texte", ""))
        elif score >= SEUIL_CANDIDAT:
            candidates.append(p)
    return fermees, candidates


# Ce qui, en tete d'un message, REPOND sans rien reprendre de la question. « oui »,
# « vas-y », « le second » : trois caracteres qui tranchent, et aucun mot commun avec ce
# qui a ete demande. Sans cette liste, la reponse la plus frequente — celle qu'on dit a la
# voix en deux syllabes — serait comptee comme un changement de sujet, et la question
# qu'elle vient de regler atterrirait dans la liste des choses en attente.
_ACQUIESCE = re.compile(
    r"^\s*\W*(oui|ouais|ok|okay|yes|non|nan|d'accord|daccord|parfait|nickel|impec|"
    r"carr[ée]ment|exact|exactement|c'est [cs]a|voil[àa]|vas-?y|allez|go|fonce|"
    r"le (premier|second|deuxi[èe]me|troisi[èe]me|dernier)|la (premi[èe]re|seconde|"
    r"deuxi[èe]me|derni[èe]re)|les deux|aucun|aucune|ni l'un|peu importe|comme tu (veux|"
    r"le sens)|je te laisse|[àa] toi de|plut[ôo]t|fais-?le|fais ce que|laisse tomber|"
    r"oublie|pas (la peine|besoin|grave))\b", re.IGNORECASE)


def repond_a(message: str, question: str) -> bool:
    """Est-ce que CE message repond a la question qui attendait ?

    Appele au moment ou quelqu'un parle alors qu'une question etait posee. Trois facons de
    repondre, et on les accepte toutes les trois :

    - **acquiescer** — « oui », « vas-y », « le second ». Deux syllabes, zero mot commun
      avec la question : aucune mesure de recouvrement ne les reconnaitrait.
    - **reprendre la question** — c'est `SEUIL_REPRISE`, la meme mesure que `resoudre`,
      pour la meme raison : repondre a une question, c'est presque toujours la citer.
    - **ne rien avoir a garder** — pas de question, ou pas de message.

    On penche ici vers REPONDRE, l'inverse exact de `resoudre`, et c'est voulu : une
    question gardee a tort revient a l'ecran alors qu'elle est reglee, et fait douter de
    tout le reste de la liste. Une question lachee a tort, elle, a au moins ete posee a
    quelqu'un qui etait devant l'ecran.
    """
    m = (message or "").strip()
    q = (question or "").strip()
    if not m or not q:
        return True
    if _ACQUIESCE.match(m):
        return True
    siens = _mots(q)
    if not siens:
        return True
    return len(siens & _mots(m)) / len(siens) >= SEUIL_REPRISE


# --- l'amorce ---------------------------------------------------------------------------
# Combien de jours en arriere, et combien au plus. Les deux bornes servent la meme chose :
# une liste de quatre-vingts lignes heritees de trois semaines ne se traite pas, elle se
# ferme. Dix jours, c'est l'horizon ou une proposition a encore des chances d'etre d'actualite.
JOURS_AMORCE = 10
PLAFOND_AMORCE = 25


def _blocs_de_claude(texte: str) -> list[str]:
    """Ce que Claude a ECRIT dans ce transcript, section par section.

    Les sections « toi » sont ecartees : une demande n'est pas une proposition, et les
    reprendre ferait proposer a quelqu'un ce qu'il vient de demander lui-meme.
    """
    blocs = []
    for bloc in re.split(r"\n## ", "\n" + texte):
        entete, _, corps = bloc.partition("\n")
        if "claude" in entete and corps.strip():
            blocs.append(corps)
    return blocs


def amorcer(jours: int = JOURS_AMORCE, plafond: int = PLAFOND_AMORCE) -> int:
    """Remplir la liste avec ce qui a deja ete propose, UNE SEULE FOIS.

    Sans ça, la liste naît vide et le bouton reste invisible jusqu'à la prochaine réponse
    qui propose quelque chose — alors que les propositions à traiter, elles, existent déjà :
    elles sont dans les transcripts des derniers jours, et c'est précisément là qu'elles ont
    été perdues. « Rappelle-moi dans l'historique toutes les choses qui ont été proposées »
    a déjà été demandé à la main ; c'est ce travail-là qu'on fait une fois pour toutes.

    Ne s'exécute que si le registre n'existe pas encore : relancer l'amorce ferait revenir
    tout ce qui a été écarté entre-temps.
    """
    if FICHIER.exists():
        return 0
    racine = Path(config.JOURNAL_DIR)
    limite = time.time() - jours * 86400
    try:
        fichiers = [f for f in racine.glob("*.md") if f.stat().st_mtime >= limite]
    except OSError:
        return 0
    # Le nom porte la date de DÉBUT, le mtime celle de la dernière écriture : on classe
    # sur le second, et le premier départage. Sans ce départage, deux transcripts écrits
    # dans la même seconde s'ordonnent au hasard du système de fichiers, et le plafond
    # coupe alors n'importe où.
    fichiers.sort(key=lambda f: (f.stat().st_mtime, f.name))
    trouvees: list[tuple] = []
    for f in fichiers:
        try:
            texte = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        # Le nom porte la date et le projet : 2026-11-22_1219_claude-talk.md
        projet = f.stem.split("_", 2)[-1]
        quand = f.stat().st_mtime
        # La conversation. L'entete du transcrit la porte, et sans elle l'amorce ecrirait
        # des lignes rattachees a rien — donc invisibles partout, puisque le panneau ne
        # montre que la conversation courante. C'est le meme identifiant que celui que
        # l'agent pose en direct : une session reprise le garde d'une relance a l'autre.
        m = re.search(r"\*\*session\*\* `([^`]+)`", texte)
        session = m.group(1) if m else ""
        for bloc in _blocs_de_claude(texte):
            for t in extraire(bloc):
                trouvees.append((t, projet, f.name, quand, session, bloc))
    # Les plus RÉCENTES : une proposition de la semaine derniere a de bonnes chances d'avoir
    # ete faite depuis, et c'est le dernier bilan qu'on n'a pas lu qui compte.
    trouvees = trouvees[-plafond:]
    n = 0
    for t, projet, fichier, quand, session, bloc in trouvees:
        n += len(enregistrer([t], projet=projet, conversation=fichier, quand=quand,
                             session=session, reponse=bloc))
    # Le fichier doit exister meme vide, sinon l'amorce recommence a chaque demarrage.
    if not FICHIER.exists():
        _ecrire([])
    log.info("propositions : %d retenues dans les %d derniers jours", n, jours)
    return n
