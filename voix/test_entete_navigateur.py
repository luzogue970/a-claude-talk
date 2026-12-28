"""Remonter le fil pour lire : l'en-tete se fait oublier, dans un VRAI navigateur.

Mathieu, le 28 decembre 2026 : « on est passe sur trois lignes au lieu de deux », et « ça
cache une grande partie de la conversation ». Mesure a 390 px : 161 px d'en-tete repliee,
fleche de retour comprise, et un rappel de tache de trois lignes par-dessus le texte.
Le defilement reel est le seul a montrer un en-tete qui bat ou un texte qui saute.

    ../.venv/bin/python voix/test_entete_navigateur.py

Sans Chrome, le test s'abstient au lieu d'echouer.
"""

import asyncio
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import aiohttp

os.environ["VOIX_UI_RETOUR"] = "/"      # la fleche de retour, comme depuis le tableau

import test_micro_navigateur as nav      # noqa: E402
from tableau import Tableau              # noqa: E402

DEFILER = """(async () => {
  const h = document.querySelector("header"), doc = () => document.documentElement.scrollHeight;
  const image = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  // L'air de la ligne du titre : le plus petit ecart entre deux voisins, et le vide au-dessus
  // et en dessous de ce qui s'y LIT.
  // La fleche se compte a son dessin (18 px) : sa cible, invisible, va jusqu'au titre.
  const air = () => {
    const b = ["retour", "ou", "etat", "deploie"].map(i => document.getElementById(i).getBoundingClientRect());
    const t = document.querySelector("#deploie").getBoundingClientRect(), e = h.getBoundingClientRect();
    return { entre: Math.round(Math.min(b[1].left - b[0].left - 18, b[2].left - b[1].right, b[3].left - b[2].right)),
      bord: Math.round(Math.min(t.top - e.top, e.bottom - t.bottom)),
      droite: Math.round(innerWidth - b[3].right) }; };
  const vu = () => ({ air: air(), haut: h.offsetHeight, arreter: document.getElementById("arreter").offsetHeight,
    tache: document.getElementById("cogite-tache").offsetHeight });
  noteBarre(null);   // « rebranche », a l'ouverture, tient la place de la pastille
  scrollTo(0, doc()); await new Promise(r => setTimeout(r, 400));
  const r = { bas: vu(), docs: [doc()], bascules: 0 };
  let der = h.className;
  const pas = async (y) => { scrollTo(0, y); await image();
    if (h.className !== der) { r.bascules++; der = h.className; }
    if (!r.docs.includes(doc())) r.docs.push(doc()); };
  const fond = scrollY;
  for (let y = fond; y > fond - 900; y -= 20) await pas(y);
  r.lit = vu();
  document.getElementById("cogitation").click(); await image();
  r.touche = vu();
  document.getElementById("cogitation").click(); await image();
  for (let y = fond - 900; y > 0; y -= 40) await pas(y);
  await pas(0);
  r.sommet = vu();
  scrollTo(0, doc()); await new Promise(r => setTimeout(r, 400));
  r.revenu = vu();
  return JSON.stringify(r);
})()"""


async def parcours():
    binaire = nav.chrome()
    if not binaire:
        print("  Chrome introuvable — parcours ignore")
        return
    t = Tableau(port=7922, ouvrir=False)
    url = await t.demarrer()
    t.publier("session", id="s1", titre="Mise a jour conversation")
    for i in range(10):
        t.publier("toi", texte=f"Question {i}, assez longue pour deux lignes sur un telephone.")
        t.publier("texte", texte="Une reponse. " * 40)
    t.publier("travail", actif=True)
    phrase = "Mesurer la place que prennent l'en-tete et le rappel de tache sur un telephone"
    t.publier("texte", texte=phrase, etape=True)
    t.publier("outil", id="o1", nom="Bash", cible=phrase, dit=phrase, sorte="commande")
    profil = tempfile.mkdtemp(prefix="voix-entete-chrome-")
    proc = subprocess.Popen(
        [binaire, "--headless=new", "--no-sandbox", "--disable-gpu", "--no-first-run",
         "--remote-debugging-port=0", "--password-store=basic", "--use-mock-keychain",
         f"--user-data-dir={profil}", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        fichier = Path(profil) / "DevToolsActivePort"
        for _ in range(100):
            if fichier.exists() and fichier.read_text().strip():
                break
            await asyncio.sleep(0.1)
        port = int(fichier.read_text().split()[0])
        async with aiohttp.ClientSession() as s:
            async with s.put(f"http://127.0.0.1:{port}/json/new") as r:
                cible = await r.json()
            async with s.ws_connect(cible["webSocketDebuggerUrl"], max_msg_size=0) as ws:
                cdp = nav.Cdp(s, ws)
                await cdp("Page.enable")
                await cdp("Emulation.setDeviceMetricsOverride", width=390, height=844,
                          deviceScaleFactor=1, mobile=True)
                await cdp("Page.navigate", url=url + "/")
                await cdp.attendre("typeof poserEntete === 'function' && "
                                   "document.querySelectorAll('.ev').length > 15")
                m = json.loads(await cdp.js(DEFILER))
                print("      " + str(m))
                nav.dire(m["bas"]["haut"] <= 100 and m["bas"]["arreter"] >= 40,
                         f"en bas, deux lignes, et « arreter » sous le doigt ({m['bas']['haut']} px)")
                nav.dire(m["lit"]["haut"] <= 54,
                         f"je remonte lire : il n'en reste qu'une ({m['lit']['haut']} px)")
                for ou in ("bas", "lit"):
                    a = m[ou]["air"]
                    nav.dire(a["entre"] >= 10 and a["bord"] >= 4 and a["droite"] >= 10,
                             f"et la ligne du titre respire, rien n'y est colle ({ou} : {a})")
                nav.dire(m["lit"]["tache"] == 0, "et la tache en cours ne couvre plus le texte")
                nav.dire(m["touche"]["tache"] > 0, "un appui sur la pastille la montre")
                nav.dire(len(m["docs"]) == 1,
                         f"le texte ne saute jamais sous le doigt ({m['docs']} px)")
                nav.dire(m["bascules"] <= 2,
                         f"l'en-tete ne bat pas pendant que je defile ({m['bascules']} bascules)")
                nav.dire(m["sommet"]["haut"] > m["bas"]["haut"], "tout en haut, il est entier")
                nav.dire(m["revenu"]["haut"] == m["bas"]["haut"] and m["revenu"]["arreter"] >= 40,
                         "revenu en bas, les commandes sont la")
    finally:
        proc.terminate()
        proc.wait(10)
        await t.arreter()
        shutil.rmtree(profil, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(parcours())
    print("TOUT VERT" if nav.ok else "DES ECHECS")
    raise SystemExit(0 if nav.ok else 1)
