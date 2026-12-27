"""Ce que Claude fait, en phrases qu'on comprend.

Ce que ce fichier protège : **ouvrir la page et savoir ce qui se passe**, sans lire une
commande ni deviner la fin d'une phrase coupée.

La demande, du 27 décembre 2026 : « il y a marqué outils, des trucs illisibles, et trois
petits points, donc je vois même pas la tâche en entier ». Mesuré le même jour sur trente
conversations : 232 actions sur 242 s'appelaient « Bash », et 78 % des lignes étaient coupées
à la largeur d'un téléphone — dont 23 % dès l'agent, à 64 caractères.

    ../.venv/bin/python voix/test_recit.py
"""

import asyncio
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Avant les imports : `config` lit l'environnement au chargement, et un historique d'essai
# n'a rien à faire à côté des vraies conversations.
BAC = tempfile.TemporaryDirectory(prefix="recit-")
os.environ["VOIX_JOURNAL"] = os.environ["VOIX_ATTENTE"] = BAC.name
os.environ.pop("VOIX_UI_PORTFILE", None)

import recit

ok = True


def dire(bon: bool, texte: str):
    global ok
    ok = ok and bool(bon)
    print(f"  {'OK  ' if bon else 'ECHEC'} {texte}")


def bash(commande, description=None):
    args = {"command": commande}
    if description is not None:
        args["description"] = description
    return recit.decrire("Bash", args)


# --- TU : la phrase ----------------------------------------------------------------------

def la_phrase_se_lit_en_entier():
    print("\n=== la phrase arrive entière ===")
    longue = ("Vérifier que le bandeau des quotas tient sur le téléphone quand la "
              "conversation est en pause et que trois messages attendent leur tour")
    d = bash("node voix/test_rendu.js", longue)
    dire(len(longue) > 64 and d["dit"] == longue,
         f"une phrase de {len(longue)} caractères n'est plus coupée à 64")
    dire("…" not in d["dit"], "et ne finit pas par trois petits points")
    roman = bash("ls", "mot " * 400)
    dire(len(roman["dit"]) <= recit.DIT_MAX and roman["dit"].endswith("mot…"),
         "un paragraphe entier, lui, est borné — et coupé entre deux mots")
    dire(bash("ls", "compter les lignes")["dit"] == "Compter les lignes",
         "la phrase commence par une majuscule, comme une phrase")
    dire(bash("ls", "  deux\n  lignes ")["dit"] == "Deux lignes",
         "un retour à la ligne ne casse pas la rangée")


def sans_description_on_dit_quand_meme_quelque_chose():
    # 56 commandes sur 450 n'en avaient pas, et c'étaient les plus longues.
    print("\n=== une commande que personne n'a décrite ===")
    cas = [
        ("cat voix/tableau.py | head -20", "Lit tableau.py"),
        ("git status", "Regarde l'état du dépôt Git"),
        ("git commit -m 'x' && git push", "Enregistre le travail, pousse sur le dépôt"),
        ("version-projet min && git push --follow-tags",
         "Monte le numéro de version, pousse sur le dépôt"),
        ("sed -i 's/a/b/' voix/config.py", "Modifie config.py"),
        ("node voix/test_front.js", "Lance les tests (test_front.js)"),
        ("python3 - <<'EOF'\nprint(1)\nEOF", "Lance un script Python"),
    ]
    for commande, attendu in cas:
        dit = bash(commande)["dit"]
        dire(dit == attendu, f"« {commande.splitlines()[0][:44]} » se lit « {dit} »")
    d = bash(r"grep -n '\bmajBloc\b\|cloreBloc(' tableau.py")
    dire(d["dit"] == "Cherche « majBloc », « cloreBloc » dans tableau.py",
         f"une expression régulière se lit comme des mots : {d['dit']}")


def les_autres_outils_parlent_francais():
    print("\n=== les autres outils ===")
    cas = [
        ("Read", {"file_path": "/x/voix/worker.py"}, "Lit worker.py", "lecture"),
        ("Read", {"file_path": "/x/a.py", "offset": 10, "limit": 40},
         "Lit a.py, lignes 10 à 50", "lecture"),
        ("Read", {"file_path": "/tmp/p1.png"}, "Regarde p1.png", "lecture"),
        ("Edit", {"file_path": "/x/a.css"}, "Modifie a.css", "modification"),
        ("Write", {"file_path": "/x/a.md"}, "Écrit a.md", "modification"),
        ("Grep", {"pattern": "titre", "path": "/x/voix"}, "Cherche « titre » dans voix",
         "recherche"),
        ("WebSearch", {"query": "météo"}, "Cherche sur le web : météo", "web"),
        ("WebFetch", {"url": "https://exemple.fr/a?b=c"}, "Consulte exemple.fr", "web"),
        ("Agent", {"description": "relire le code"},
         "Confie à un agent : Relire le code", "délégation"),
        ("TodoWrite", {"todos": []}, "Met à jour sa liste de tâches", "commande"),
        ("mcp__wiki__search_pages", {"q": "ports"}, "Utilise search pages : ports", "commande"),
    ]
    for nom, args, dit, sorte in cas:
        d = recit.decrire(nom, args)
        dire(d["dit"] == dit and d["sorte"] == sorte,
             f"{nom} se lit « {d['dit']} » ({d['sorte']})")


# --- TU : la sorte, les fichiers, les langages -------------------------------------------

def la_sorte_ne_ment_pas():
    print("\n=== ce qu'on compte est ce qui s'est passé ===")
    cas = [
        ("grep \"git push\" notes.md", "recherche", "chercher les mots « git push » ne livre rien"),
        ("cat <<'EOF'\ngit push\nrm -rf x\nEOF", "lecture",
         "un texte qui PARLE de git push n'est pas une livraison"),
        ("grep -n x voix/test_front.js", "recherche", "relire un fichier de test n'est pas le lancer"),
        ("./tests.py --rapide", "test", "la commande des tests est une vérification"),
        ("node --check a.js", "test", "vérifier la syntaxe aussi"),
        ("git tag", "lecture", "lister les étiquettes n'est pas livrer"),
        ("git tag v1.2.3", "livraison", "en poser une, si"),
        ("git -C /x log --oneline", "lecture", "« git -C dossier log » reste une lecture"),
        ("echo a > /tmp/essai.txt", "commande",
         "un brouillon dans /tmp n'est pas une modification du projet"),
        ("sed -i 's/a/b/' a.py && cat a.py", "modification",
         "relire après avoir modifié reste une modification"),
        ("curl -s https://exemple.fr", "web", "aller sur internet se voit"),
        ("curl -s http://localhost:7888/etat.json", "commande",
         "interroger sa propre machine n'est pas aller sur le web"),
        ("$OUTIL --tout", "commande", "ce qu'on ne sait pas nommer reste une commande"),
    ]
    for commande, sorte, texte in cas:
        d = bash(commande)
        dire(d["sorte"] == sorte, f"{texte} ({d['sorte']})")


def les_fichiers_et_les_langages():
    print("\n=== quels fichiers, dans quel langage ===")
    d = recit.decrire("Edit", {"file_path": "/x/voix/tableau.py"})
    dire(d["fichiers"] == ["tableau.py"] and d["langues"] == ["Python"],
         f"un fichier modifié donne son nom et son langage : {d['fichiers']} {d['langues']}")
    d = bash("python3 - <<'EOF'\np='voix/page.js'; s=open(p).read()\nopen(p,'w').write(s)\nEOF")
    dire(d["sorte"] == "modification" and d["fichiers"] == ["page.js"]
         and d["langues"] == ["JavaScript"],
         f"un script qui réécrit un fichier du projet le dit : {d['sorte']} {d['fichiers']}")
    d = bash("python3 - <<'EOF'\nimport x\nx.sauver().write_text('a')\nEOF")
    dire(d["sorte"] == "commande" and d["fichiers"] == [],
         "un script qui écrit on ne sait où ne prétend pas avoir modifié un fichier")
    d = bash("cat a.py b.py && sed -i 's/x/y/' c.css")
    dire(d["fichiers"] == ["c.css"] and d["langues"] == ["CSS"],
         f"seul le fichier modifié est annoncé, pas ceux qu'on a lus : {d['fichiers']}")
    d = bash("cat " + " ".join(f"f{i}.py" for i in range(40)))
    dire(len(d["fichiers"]) == recit.FICHIERS_MAX and d["langues"] == ["Python"],
         "quarante fichiers ne noient pas la page")


def une_entree_absurde_ne_casse_pas_le_tour():
    print("\n=== les entrées absurdes ===")
    absurdes = [
        ("Bash", None), ("Bash", {}), ("Bash", {"command": None}), ("Bash", {"command": 12}),
        ("Bash", {"command": "'\"<<EOF"}), ("Bash", {"command": "((((|||&&&;;;"}),
        ("Read", {"file_path": 3, "offset": "x", "limit": "y"}), ("Edit", []), (None, None),
        ("", {}), ("WebFetch", {"url": "://"}), ("Grep", {"pattern": None}),
        ("Agent", {"prompt": ["a"]}), ("mcp__", {"a": {"b": 1}}),
    ]
    casse = []
    for nom, args in absurdes:
        try:
            d = recit.decrire(nom, args)
            if set(d) != {"dit", "sorte", "fichiers", "langues"} or not isinstance(d["dit"], str):
                casse.append((nom, args, d))
        except Exception as e:                                    # noqa: BLE001
            casse.append((nom, args, repr(e)))
    dire(not casse, f"{len(absurdes)} entrées absurdes, aucune n'arrête la conversation {casse}")
    import time
    t = time.monotonic()
    bash("echo '" + "a|b;c " * 40000)
    bash("python3 - <<'EOF'\n" + "x = 'y.py'; open(\n" * 8000)
    dire(time.monotonic() - t < 2,
         f"une commande énorme ne fige pas la conversation ({time.monotonic() - t:.2f} s)")


def les_arguments_de_l_historique_sont_legers():
    print("\n=== l'historique reste léger ===")
    a = recit.abreger({"file_path": "/x/a.py", "content": "z" * 90000, "description": "d",
                       "edits": [1, 2], "vide": ""})
    dire(len(json.dumps(a)) < 400 and a["file_path"] == "/x/a.py",
         f"écrire un fichier de 90 000 caractères en renvoie {len(json.dumps(a))} au téléphone")
    dire(a["content"].endswith("…") and "edits" not in a and "vide" not in a,
         "le reste est abrégé ou laissé de côté")
    dire(recit.abreger(None) == {}, "et sans argument, il n'y a rien")


# --- TI : le direct et l'historique racontent la même chose --------------------------------

LONGUE = "Relire la fin du transcript pour savoir à quel moment la réponse a perdu son bouton"
ACTIONS = [
    ("Bash", {"command": "tail -c 9000 s.jsonl", "description": LONGUE}),
    ("Edit", {"file_path": "/x/voix/tableau.py", "old_string": "a", "new_string": "b" * 5000}),
    ("Bash", {"command": "cd voix && node test_front.js"}),
]


def direct_et_historique_disent_la_meme_chose():
    """Rouvrir une conversation ne doit pas la raconter avec d'autres mots."""
    print("\n=== en direct, puis en rouvrant ===")
    import unittest.mock as mock

    import journal
    import test_fond as f

    w = f.neuf()
    f.drainer(w, [f.AssistantMessage(content=[
        f.ToolUseBlock(id=f"t{i}", name=nom, input=args)
        for i, (nom, args) in enumerate(ACTIONS)], model="opus"), f.fin()])
    direct = w._tableau.tous("outil")

    class M:
        def __init__(self, d):
            self.message = d

    faux = [M({"role": "user", "content": "vas-y"}),
            M({"role": "assistant", "content": [
                {"type": "tool_use", "id": f"t{i}", "name": nom, "input": args}
                for i, (nom, args) in enumerate(ACTIONS)]})]
    with mock.patch("claude_agent_sdk.get_session_messages", return_value=faux):
        evs, _ = journal.rejouer_session("sid-factice", "/x")
    rejoue = [e for e in evs if e["genre"] == "outil"]

    dire(len(direct) == len(rejoue) == len(ACTIONS), "les trois actions sont là des deux côtés")
    for a, b in zip(direct, rejoue):
        memes = all(a.get(c) == b.get(c) for c in ("dit", "sorte", "fichiers", "langues"))
        dire(memes and a["dit"], f"même phrase, même compte : « {b.get('dit')} » ({b.get('sorte')})")
    dire(direct[0]["dit"] == LONGUE, "et la longue phrase est entière des deux côtés")
    dire(len(json.dumps(rejoue)) < 2500,
         f"l'historique ne renvoie pas les 5000 caractères écrits ({len(json.dumps(rejoue))} octets)")


# --- TF : je regarde le tableau de bord pendant que ça travaille ---------------------------

async def le_tableau_de_bord_lit_la_meme_phrase():
    print("\n=== depuis le tableau de bord ===")
    import aiohttp

    from tableau import Tableau

    t = Tableau(port=7917, ouvrir=False)
    url = await t.demarrer()
    try:
        async with aiohttp.ClientSession() as s:
            async def activite():
                async with s.get(url + "/etat.json") as r:
                    return json.loads(await r.text())["activite"]

            t.publier("travail", actif=True)
            for i, (nom, args) in enumerate(ACTIONS):
                t.publier("outil", nom=nom, cible="tronqué…", id=f"t{i}", **recit.decrire(nom, args))
            a = await activite()
            dire(a["quoi"] == "Lance les tests (test_front.js)",
                 f"la carte dit ce qu'il fait, pas la commande : « {a['quoi']} »")
            t.publier("outil", nom="Bash", cible="x", id="t9", **recit.decrire(
                "Bash", {"command": "ls", "description": "mot " * 200}))
            a = await activite()
            dire(len(a["quoi"]) <= 120 and a["quoi"].endswith("mot…"),
                 f"une phrase interminable y est coupée entre deux mots ({len(a['quoi'])})")
            t.publier("outil", nom="Bash", cible="Compter les lignes", id="t10")
            a = await activite()
            dire(a["quoi"] == "Compter les lignes",
                 "une action sans phrase garde sa cible au lieu d'un blanc")
    finally:
        await t.arreter()


def main():
    la_phrase_se_lit_en_entier()
    sans_description_on_dit_quand_meme_quelque_chose()
    les_autres_outils_parlent_francais()
    la_sorte_ne_ment_pas()
    les_fichiers_et_les_langages()
    une_entree_absurde_ne_casse_pas_le_tour()
    les_arguments_de_l_historique_sont_legers()
    direct_et_historique_disent_la_meme_chose()
    asyncio.run(le_tableau_de_bord_lit_la_meme_phrase())
    print("\n  TOUT VERT" if ok else "\n  DES ECHECS")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
