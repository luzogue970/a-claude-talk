"""Mettre a jour une conversation, vu du telephone, dans un VRAI navigateur.

Mathieu, le 28 decembre 2026 : « la mise a jour semble ne pas marcher, etre longue, zero info
pour voir l'avancement ». Ici l'agent ne se simule pas : son serveur s'arrete vraiment, un
autre demarre sur le meme port, et on regarde ce que l'ecran dit a chaque etape.

    ../.venv/bin/python voix/test_maj_navigateur.py

Sans Chrome, le test s'abstient au lieu d'echouer.
"""

import asyncio
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import aiohttp

import deploiement
import test_micro_navigateur as nav
from tableau import Tableau

PORT = 7919
ECRAN = """(() => {
  const t = id => (document.getElementById(id) || {}).textContent || "";
  const z = document.getElementById("maj-bande");
  return { vu: !!z && z.getBoundingClientRect().height > 0, titre: t("majb-titre"),
           dit: t("majb-dit"), etat: t("etat"),
           panne: document.getElementById("liaison").getBoundingClientRect().height > 0,
           ici: (document.querySelector(".majb-ici") || {}).textContent || "" };
})()"""


def servir(depuis, version, disque):
    """Un agent : sa date de demarrage et sa version sont ce qui le distingue du suivant."""
    d = {"version": version, "version_disque": disque, "commit": "abc", "depuis": depuis,
         "retard": 0 if version == disque else 2, "a_jour": version == disque}
    deploiement.etat = lambda: d


async def parcours():
    binaire = nav.chrome()
    if not binaire:
        print("  Chrome introuvable — parcours ignore")
        return
    ordres = []

    async def commande(nom, donnees):
        ordres.append(nom)

    servir(time.time() - 9000, "1.61.1", "1.62.0")
    ancien = Tableau(port=PORT, ouvrir=False, on_commande=commande)
    url = await ancien.demarrer()
    ancien.publier("etat", vers="listening")
    neuf = None
    profil = tempfile.mkdtemp(prefix="voix-maj-chrome-")
    proc = subprocess.Popen(
        [binaire, "--headless=new", "--no-sandbox", "--disable-gpu", "--no-first-run",
         "--mute-audio", "--remote-debugging-port=0", "--password-store=basic",
         "--use-mock-keychain", f"--user-data-dir={profil}", "about:blank"],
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
                          deviceScaleFactor=3, mobile=True)
                await cdp("Page.navigate", url=url + "/")
                await cdp.attendre("typeof suiviMaj !== 'undefined' && !!deploie && liaisonSaine()")

                await cdp.js("document.getElementById('deploie').click();"
                             "document.querySelector('#choix-deploie .maj').click()", geste=True)
                e = await cdp.js(ECRAN)
                nav.dire(e["vu"] and "1.62.0" in e["titre"],
                         f"j'appuie : l'écran répond tout de suite ({e['titre']})")
                await asyncio.sleep(0.3)
                nav.dire("redeployer" in ordres, "et l'agent reçoit bien la demande")

                ancien.publier("maj", voulue=True, attend="tour", quoi="", echec="",
                               depuis=time.time())
                await cdp.attendre("suiviMaj.attend === 'tour'")
                e = await cdp.js(ECRAN)
                nav.dire(e["ici"] == "Fin du travail" and "fini ce tour" in e["dit"],
                         f"pendant le tour, je sais ce qu'elle attend : {e['dit']}")

                ancien.publier("maj", voulue=True, attend="", quoi="", echec="",
                               depuis=time.time())
                await cdp.attendre("suiviMaj.phase === 'fermeture'")
                await ancien.arreter()
                nav.dire(await cdp.attendre("suiviMaj.phase === 'coupee'"),
                         "l'agent s'arrête : la page sait que c'est la mise à jour")
                await asyncio.sleep(4)
                e = await cdp.js(ECRAN)
                nav.dire(e["ici"] == "Réouverture" and "mise à jour" in e["etat"]
                         and not e["panne"],
                         f"pendant la coupure, aucune alarme de panne ({e['etat']})")

                # L'agent neuf, et une page plus recente que celle qu'on tient. La marque
                # disparait si la page se relit vraiment.
                await cdp.js("window.__ancienne = true;"
                             "const avant = suivreAgent; suivreAgent = (d, b) =>"
                             " avant({ ...d, version: 'une-autre' }, b)")
                servir(time.time(), "1.62.0", "1.62.0")
                neuf = Tableau(port=PORT, ouvrir=False, on_commande=commande)
                neuf.publier("maj", voulue=False)
                await neuf.demarrer()
                debut = time.monotonic()
                vu = await cdp.attendre("!!suiviMaj && suiviMaj.phase === 'demarrage'", 5)
                nav.dire(vu and time.monotonic() - debut < 3,
                         f"l'agent neuf est retrouvé en {time.monotonic() - debut:.1f} s")
                neuf.publier("etat", vers="listening")
                nav.dire(await cdp.attendre(
                    "!window.__ancienne && typeof suiviMaj !== 'undefined' && !!suiviMaj"
                    " && suiviMaj.phase === 'finie'"),
                    "la page se relit d'elle-même : elle aussi est à jour")
                e = await cdp.js(ECRAN)
                nav.dire(e["vu"] and "Conversation à jour" in e["titre"] and "1.62.0" in e["titre"],
                         f"et elle me dit que c'est fait ({e['titre']})")
                neuf.publier("toi", texte="après la mise à jour")
                nav.dire(await cdp.attendre("document.getElementById('flux').textContent"
                                            ".includes('après la mise à jour')", 4),
                         "la conversation reprend : ce que dit l'agent neuf s'affiche")
                nav.dire(await cdp.attendre("!suiviMaj && document.getElementById('maj-bande')"
                                            ".hidden", 10),
                         "puis le bandeau s'efface tout seul")
    finally:
        proc.terminate()
        proc.wait(10)
        if neuf:
            await neuf.arreter()
        shutil.rmtree(profil, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(parcours())
    print("TOUT VERT" if nav.ok else "DES ECHECS")
    raise SystemExit(0 if nav.ok else 1)
