"""Ce qu'une action de Claude fait, dit pour quelqu'un qui regarde un telephone.

Le flux affichait le NOM de l'outil et un bout de sa cible. Mesure du 27 decembre 2026 sur
30 conversations reelles : 232 actions sur 242 s'appellent « Bash » — le nom n'apprend donc
rien — et 78 % des lignes etaient coupees par « … » a la largeur d'un telephone, dont 23 %
des l'agent, avant meme d'atteindre la page.

Ce module en tire quatre choses, et rien d'autre :

- `dit`      : la phrase ENTIERE, sans coupure a 64 caracteres ;
- `sorte`    : lecture, recherche, modification, test, livraison, web, delegation, commande ;
- `fichiers` : ce que l'action touche, par leur nom ;
- `langues`  : dans quels langages, d'apres ces fichiers.

Comme presque tout passe par le shell, la sorte se devine sur la commande. Une devinette qui
se trompe ment a l'ecran : dans le doute on rend « commande » et aucun fichier, jamais
« modification » d'un fichier qu'on n'a pas vu ecrire.

Aucune dependance, et c'est voulu : le direct (worker) et l'historique (journal) doivent raconter la meme
action avec les memes mots.
"""
import re
from pathlib import PurePosixPath

DIT_MAX = 240           # une phrase, pas un paragraphe : au-dela ce n'est plus une action
FICHIERS_MAX = 8

LANGUES = {
    "py": "Python", "js": "JavaScript", "mjs": "JavaScript", "cjs": "JavaScript",
    "jsx": "JavaScript", "ts": "TypeScript", "tsx": "TypeScript", "html": "HTML",
    "css": "CSS", "scss": "CSS", "sh": "Shell", "bash": "Shell", "sql": "SQL",
    "rs": "Rust", "go": "Go", "c": "C", "h": "C", "cpp": "C++", "hpp": "C++",
    "java": "Java", "kt": "Kotlin", "swift": "Swift", "php": "PHP", "rb": "Ruby",
    "vue": "Vue", "svelte": "Svelte", "dart": "Dart", "lua": "Lua",
}
_AUTRES = ("md", "json", "jsonl", "yml", "yaml", "toml", "txt", "ini", "cfg", "conf", "env",
           "lock", "log", "csv", "xml", "svg", "png", "jpg", "jpeg", "webp", "gif", "pdf",
           "ipynb", "service", "timer", "path", "plist", "tex", "docx", "xlsx", "pptx")
_IMAGES = {"png", "jpg", "jpeg", "webp", "gif", "svg"}
_EXT = "|".join(sorted([*LANGUES, *_AUTRES], key=len, reverse=True))
_FICHIER = re.compile(rf"(?<![\w*])[\w./~@+-]*[\w-]\.(?:{_EXT})(?![\w/])")

# Le corps d'un « <<EOF » est du code ou du texte, pas une commande : y chercher des verbes
# ferait passer un script qui PARLE de git push pour une livraison.
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n(.*?)(?:\n[ \t]*\2[ \t]*(?=\n|$|\))|\Z)",
                      re.S)
_EN_LIGNE = re.compile(r"\b(?:python3?|node|bun|perl|ruby)\b[^\n|;&]*?\s-(?:c|e|p)\s+"
                       r"(?:'([^']*)'|\"((?:[^\"\\]|\\.)*)\")", re.S)
_CHAINES = re.compile(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"", re.S)
_ECRIT_CODE = re.compile(r"\.write_(?:text|bytes)\(|writeFileSync\(|appendFileSync\("
                         r"|open\([^)\n]*,\s*(?:mode\s*=\s*)?['\"][wax]b?\+?['\"]")
_CHEMIN_CODE = re.compile(rf"(?:Path|open|readFileSync|writeFileSync|appendFileSync)\(\s*"
                          rf"[rfb]?['\"]([^'\"\n]+\.(?:{_EXT}))['\"]"
                          rf"|(?:^|;)\s*\w+\s*=\s*[rfb]?['\"]([^'\"\s]+\.(?:{_EXT}))['\"]\s*(?:;|$)"
                          rf"|^\s*\w+\(\s*[rfb]?['\"]([^'\"\s]+\.(?:{_EXT}))['\"]\s*,", re.M)
_REDIRECTION = re.compile(r"(?<![<>\d&=-])(?:1)?>{1,2}\s*([^\s;|&<>()]+)")

_NEUTRES = {"cd", "source", ".", "pushd", "popd", "echo", "printf", "sleep", "wait", "true",
            "false", "export", "set", "unset", "do", "done", "then", "else", "fi", "for", "if",
            "while", "until", "case", "esac", "{", "}", "(", ")", "[", "[[", "test", "read",
            "exit", "local", "return", "kill", "trap", "ulimit", "date", "break", "continue"}
_PREFIXES = {"sudo", "env", "time", "nohup", "exec", "command", "nice", "ionice", "xargs", "!",
             "do", "then", "else", "if", "while", "until", "(", "{"}
_LIT = {"cat", "head", "tail", "less", "sed", "awk", "jq", "wc", "ls", "stat", "file", "nl",
        "diff", "tree", "bat", "cut", "sort", "uniq", "du", "df", "md5sum", "sha256sum", "cmp",
        "ps", "pgrep", "ss", "journalctl", "strings", "column", "tac", "od", "xxd", "free"}
_CHERCHE = {"grep", "rg", "find", "fd", "ack", "ag", "locate", "which", "zgrep", "egrep"}
_CHANGE = {"tee", "mv", "cp", "rm", "mkdir", "touch", "chmod", "ln", "patch", "rmdir", "rsync"}
_VERIFIE = {"pytest", "jest", "vitest", "tox", "eslint", "tsc", "ruff", "mypy", "pyflakes",
            "flake8", "shellcheck"}
_TEST = re.compile(r"(?:^|[\s/])(?:tests?\.py|tests?\.sh|run[-_]tests?\S*|test[-_][\w.-]+\.(?:py|js|mjs|ts|sh)"
                   r"|[\w.-]+[._-]test\.(?:py|js|mjs|ts|tsx)|tests?/[\w./-]+\.(?:py|js|mjs|ts|sh))(?=\s|$)")
_GIT_LIT = {"log", "show", "diff", "status", "blame", "ls-files", "branch", "describe", "remote",
            "rev-parse", "rev-list", "shortlog", "fetch", "config", "for-each-ref", "cat-file"}
_GIT_LIVRE = {"commit", "push", "tag", "merge", "pull", "add", "rebase", "cherry-pick"}

# Quand une commande enchaine plusieurs gestes, celui qui compte est celui qui laisse une
# trace : relire un fichier APRES l'avoir modifie reste une modification.
_RANG = ("livraison", "modification", "test", "web", "commande", "recherche", "lecture")


def court(texte, limite: int = DIT_MAX) -> str:
    texte = " ".join(str(texte or "").split())
    if len(texte) <= limite:
        return texte
    coupe = texte[:limite - 1]
    return (coupe.rsplit(" ", 1)[0] or coupe).rstrip(" ,;:") + "…"


def _majuscule(texte: str) -> str:
    return texte[:1].upper() + texte[1:]


def _noms(chemins) -> list[str]:
    sortie = []
    for chemin in chemins:
        nom = PurePosixPath(str(chemin)).name
        if nom and nom not in sortie:
            sortie.append(nom)
    return sortie[:FICHIERS_MAX]


def _enumerer(noms: list[str], maxi: int = 3) -> str:
    if len(noms) <= maxi:
        return ", ".join(noms)
    return ", ".join(noms[:maxi]) + f" et {len(noms) - maxi} autre{'s' if len(noms) - maxi > 1 else ''}"


def _de_passage(chemin: str) -> bool:
    """Un fichier de travail, pas du projet : l'ecrire n'est pas « modifier » quoi que ce soit."""
    return str(chemin).startswith(("/tmp/", "/dev/", "/var/tmp/", "$TMP", "${TMP", "&"))


def _mots(segment: str) -> list[str]:
    mots = segment.split()
    while mots:
        tete = mots[0]
        if tete in _PREFIXES or re.match(r"^[A-Za-z_]\w*=", tete):
            mots.pop(0)
        elif tete == "timeout":
            mots.pop(0)
            while mots and (mots[0].startswith("-") or re.match(r"^\d+[smh]?$", mots[0])):
                mots.pop(0)
        else:
            break
    if mots:
        mots[0] = mots[0].lstrip("({").rsplit("/", 1)[-1]
    return mots


def _sorte_segment(mots: list[str], dans_tube: bool) -> str | None:
    """La nature d'UN morceau de commande, ou None quand il n'apprend rien."""
    tete, suite = mots[0], mots[1:]
    ligne = " ".join(mots)
    if not tete or tete in _NEUTRES:
        return None
    if tete == "git":
        while suite and suite[0].startswith("-"):
            # `git -C dossier log` : l'option emporte son argument.
            del suite[:2 if suite[0] in ("-C", "-c") else 1]
        ordre = suite[0] if suite else ""
        if ordre in _GIT_LIVRE:
            # `git tag` et `git branch` seuls enumerent ; `git tag v1` ecrit.
            return "lecture" if ordre == "tag" and not suite[1:] else "livraison"
        if ordre == "grep":
            return "recherche"
        if ordre in _GIT_LIT:
            return "lecture"
        return "commande"
    if tete == "version-projet" or (tete == "gh" and suite[:1] in (["pr"], ["release"])):
        return "livraison"
    if tete == "sed":
        return "modification" if any(re.match(r"^-[a-zA-Z]*i", m) for m in suite) else "lecture"
    if tete in _VERIFIE or _TEST.search(" " + ligne):
        # `grep x test_front.js` lit un fichier de test, il ne le lance pas.
        if tete not in _LIT | _CHERCHE | _CHANGE:
            return "test"
    if tete in ("npm", "pnpm", "yarn", "bun", "cargo", "go", "make", "npx") and any(
            m == "test" or m.startswith("test:") or m in _VERIFIE for m in suite[:3]):
        return "test"
    if (tete == "node" and "--check" in suite) or (tete.startswith("python") and "py_compile" in suite):
        return "test"
    if tete in _CHERCHE:
        return "recherche"
    if tete in _LIT:
        return "lecture"
    if tete in _CHANGE:
        cibles = [m for m in suite if not m.startswith("-")]
        if cibles and all(_de_passage(c) for c in cibles[-1:]):
            return None
        return "modification"
    if tete in ("curl", "wget"):
        adresses = [m for m in suite if "://" in m]
        if adresses and not re.search(r"://(?:localhost|127\.|0\.0\.0\.0|\[::1\])", adresses[0]):
            return "web"
        return "commande"
    return None if dans_tube else "commande"


def _shell(commande: str) -> dict:
    """Ce qu'une commande fait : sa sorte, ce qu'elle ecrit, ce qu'elle lit."""
    corps = [m.group(4) for m in _HEREDOC.finditer(commande)]
    nue = _HEREDOC.sub(lambda m: " " + m.group(3) + "\n", commande)
    corps += [a or b for a, b in _EN_LIGNE.findall(nue)]
    scripts = bool(corps)
    # Une chaine entre guillemets est un argument, jamais une commande ni un fichier touche :
    # `grep "git push" notes.md` ne pousse rien.
    nue = _CHAINES.sub(" _ ", nue)
    nue = nue.replace("\\\n", " ")

    sortes, ecrits, lancees = set(), [], []
    for bloc in re.split(r"&&|\|\||;|\n|(?<![>&])&(?![>&\d])", nue):
        for i, segment in enumerate(re.split(r"\|&?", bloc)):
            cibles = [c for c in _REDIRECTION.findall(segment) if not _de_passage(c)]
            if cibles:
                sortes.add("modification")
                ecrits += [c for c in cibles if _FICHIER.fullmatch(c)]
            mots = _mots(re.sub(r"\d?>{1,2}&?\s*\S+|<\s*\S+", " ", segment))
            if not mots:
                continue
            sorte = _sorte_segment(mots, i > 0)
            if sorte:
                sortes.add(sorte)
            if sorte == "commande":
                lancees.append(" ".join(m for m in mots[:6] if m != "_"))
            if sorte == "modification":
                trouves = [f for f in _FICHIER.findall(" ".join(mots[1:])) if not _de_passage(f)]
                ecrits += trouves[-1:] if mots[0] in ("cp", "mv") else trouves
    for code in corps:
        if _ECRIT_CODE.search(code):
            # Un script qui ecrit on ne sait ou reste un script : l'annoncer comme une
            # modification sans pouvoir dire de quoi serait inventer.
            vrais = [c for trois in _CHEMIN_CODE.findall(code) for c in trois
                     if c and not _de_passage(c)]
            if vrais:
                sortes.add("modification")
                ecrits += vrais
    sorte = next((s for s in _RANG if s in sortes), "commande")
    lus = [f for f in _FICHIER.findall(nue) if not _de_passage(f)]
    return {"sorte": sorte, "ecrits": _noms(ecrits), "lus": _noms(lus), "script": scripts,
            "lancees": lancees, "nue": nue}


def _motif(brut: str) -> str:
    """Une expression reguliere, rendue lisible : les mots cherches, sans leur ponctuation."""
    mots = []
    for bout in re.split(r"\\?\|", brut):
        mot = re.sub(r"\\[bBswdSWD]|\\(?=.)|\.\*|^\^|\$$", "", bout).strip(" ()[]\"'")
        if mot and mot not in mots:
            mots.append(mot)
    if not mots:
        return "un motif"
    return ", ".join(f"« {court(m, 60)} »" for m in mots[:3]) + (
        f" et {len(mots) - 3} autre{'s' if len(mots) > 4 else ''}" if len(mots) > 3 else "")


def _phrase_shell(commande: str, vu: dict) -> str:
    """Une commande que Claude n'a pas decrite. Mesure : 56 sur 450 — et ce sont les plus
    longues, celles dont la premiere ligne est « python3 - <<'EOF' »."""
    sorte = vu["sorte"]
    if sorte == "modification":
        return "Modifie " + (_enumerer(vu["ecrits"]) or "des fichiers")
    if sorte == "livraison":
        gestes = []
        if re.search(r"\bgit\b[^\n;&|]*\bcommit\b", vu["nue"]):
            gestes.append("enregistre le travail")
        if "version-projet" in vu["nue"]:
            gestes.append("monte le numéro de version")
        if re.search(r"\bgit\b[^\n;&|]*\bpush\b", vu["nue"]):
            gestes.append("pousse sur le dépôt")
        return _majuscule(", ".join(gestes)) or "Met à jour le dépôt Git"
    if sorte == "test":
        return "Lance les tests" + (f" ({_enumerer(vu['lus'])})" if vu["lus"] else "")
    if sorte == "recherche":
        motif = re.search(r"\b(?:e?grep|rg|ag|ack)\b[^'\"\n|;&]*(?:'([^']+)'|\"((?:[^\"\\]|\\.)+)\")",
                          commande)
        quoi = "Cherche " + _motif(motif.group(1) or motif.group(2)) if motif else "Cherche"
        ou = _enumerer(vu["lus"])
        return quoi + (f" dans {ou}" if ou else "" if motif else " des fichiers")
    if sorte == "lecture":
        if vu["lus"]:
            return "Lit " + _enumerer(vu["lus"])
        return "Regarde l'état du dépôt Git" if re.search(r"\bgit\b", vu["nue"]) else "Regarde des fichiers"
    if vu["script"]:
        langue = "Node" if re.search(r"\bnode\b", vu["nue"]) else (
            "Python" if "python" in vu["nue"] else "")
        return f"Lance un script {langue}".strip()
    return "Lance " + (court(vu["lancees"][0], 100) if vu["lancees"] else "une commande")


_MODIFIE = {"Edit": "Modifie", "MultiEdit": "Modifie", "Write": "Écrit",
            "NotebookEdit": "Modifie"}
_FIXES = {
    "TodoWrite": "Met à jour sa liste de tâches", "AskUserQuestion": "Te pose une question",
    "ExitPlanMode": "Propose son plan", "EnterPlanMode": "Prépare un plan",
    "ToolSearch": "Cherche un outil", "BashOutput": "Relit une tâche de fond",
    "TaskOutput": "Relit une tâche de fond", "KillShell": "Arrête une tâche de fond",
    "TaskStop": "Arrête une tâche de fond",
}


def decrire(nom: str, args: dict | None) -> dict:
    """Ce qu'il faut savoir d'une action. Ne leve jamais : c'est de l'affichage, et une entree
    absurde ne doit pas emporter le tour qui l'a produite."""
    try:
        return _decrire(str(nom or ""), args if isinstance(args, dict) else {})
    except Exception:
        return {"dit": _majuscule(court(nom)), "sorte": "commande", "fichiers": [], "langues": []}


def _decrire(nom: str, args: dict) -> dict:
    description = _majuscule(court(args.get("description")))
    chemin = str(args.get("file_path") or args.get("notebook_path") or "")
    fichiers, sorte, dit = [], "commande", description

    if nom == "Bash" or (not chemin and isinstance(args.get("command"), str)):
        commande = str(args.get("command") or "")
        vu = _shell(commande)
        sorte = vu["sorte"]
        dit = description or _phrase_shell(commande, vu)
        fichiers = vu["ecrits"] if sorte == "modification" else (
            vu["lus"] if sorte in ("lecture", "recherche") else [])
    elif nom in _MODIFIE:
        sorte, fichiers = "modification", _noms([chemin] if chemin else [])
        dit = description or f"{_MODIFIE[nom]} {_enumerer(fichiers) or 'un fichier'}"
    elif nom in ("Read", "NotebookRead"):
        sorte, fichiers = "lecture", _noms([chemin] if chemin else [])
        image = chemin.rsplit(".", 1)[-1].lower() in _IMAGES
        dit = description or f"{'Regarde' if image else 'Lit'} {_enumerer(fichiers) or 'un fichier'}"
        debut, combien = args.get("offset"), args.get("limit")
        if not description and debut and combien:
            dit += f", lignes {int(debut)} à {int(debut) + int(combien)}"
    elif nom in ("Grep", "Glob"):
        sorte = "recherche"
        ou = PurePosixPath(str(args.get("path") or args.get("glob") or "")).name
        quoi = "les fichiers " if nom == "Glob" else ""
        cherche = f"« {court(args.get('pattern'), 100)} »" if nom == "Glob" else _motif(
            str(args.get("pattern") or ""))
        dit = description or f"Cherche {quoi}{cherche}" + (
            f" dans {ou}" if ou else "")
        fichiers = _noms(f for f in [ou] if _FICHIER.fullmatch(f))
    elif nom == "WebSearch":
        sorte, dit = "web", f"Cherche sur le web : {court(args.get('query'), 160)}"
    elif nom == "WebFetch":
        sorte = "web"
        url = str(args.get("url") or "")
        dit = "Consulte " + (url.split("/")[2] if "://" in url else url or "une page web")
    elif nom in ("Task", "Agent", "Workflow"):
        sorte = "délégation"
        quoi = description or court(args.get("prompt") or args.get("name"), 160)
        dit = f"Confie à un agent : {quoi}" if quoi else "Confie une partie du travail à un agent"
    elif nom == "Skill":
        dit = f"Suit la méthode « {args.get('skill') or '?'} »"
    elif nom in _FIXES:
        dit = _FIXES[nom]
    elif not description:
        # `mcp__serveur__outil` : le dernier morceau est le seul qui dise quelque chose.
        propre = nom.split("__")[-1].replace("_", " ") if nom.startswith("mcp__") else nom
        cible = next((v for v in args.values() if isinstance(v, str) and v.strip()), "")
        dit = f"Utilise {propre}" + (f" : {court(cible, 120)}" if cible else "")

    langues = []
    for fichier in fichiers:
        langue = LANGUES.get(fichier.rsplit(".", 1)[-1].lower())
        if langue and langue not in langues:
            langues.append(langue)
    return {"dit": court(dit), "sorte": sorte, "fichiers": fichiers, "langues": langues}


def abreger(args: dict | None, limite: int = 240) -> dict:
    """Les arguments d'une action PASSEE : de quoi reconnaitre la commande, pas la relire.

    L'historique est renvoye au telephone a chaque reconnexion. Une seule ecriture de fichier
    y pesait autant que cent actions."""
    sortie = {}
    for cle, valeur in (args or {}).items():
        if cle == "description" or isinstance(valeur, (dict, list)) or valeur in (None, ""):
            continue
        if isinstance(valeur, str) and len(valeur) > limite:
            valeur = valeur[:limite] + "…"
        sortie[cle] = valeur
    return sortie
