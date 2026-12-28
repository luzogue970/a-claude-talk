"""La barre d'ecoute avance sans a-coups, dans un VRAI navigateur, avec un vrai son.

Mathieu, le 28 decembre 2026 : « ça avance pixel par pixel, on voit des mini
teleportations ». La barre n'etait repeinte qu'a chaque `timeupdate`, quatre fois par seconde.
Aucun test de decision ne peut voir ça : il faut regarder ou est la poignee a CHAQUE image.

    ../.venv/bin/python voix/test_rail_navigateur.py

Sans Chrome, le test s'abstient au lieu d'echouer.
"""

import asyncio
import shutil
import subprocess
import tempfile
from pathlib import Path

import aiohttp

import test_micro_navigateur as nav
from tableau import Tableau

# Un son de douze secondes, fabrique dans la page, joue par le lecteur de la page.
LANCER = """(async () => {
  const n = 8000 * 12, b = new DataView(new ArrayBuffer(44 + n));
  const mot = (o, s) => [...s].forEach((c, i) => b.setUint8(o + i, c.charCodeAt(0)));
  mot(0, "RIFF"); b.setUint32(4, 36 + n, true); mot(8, "WAVEfmt "); b.setUint32(16, 16, true);
  b.setUint16(20, 1, true); b.setUint16(22, 1, true); b.setUint32(24, 8000, true);
  b.setUint32(28, 8000, true); b.setUint16(32, 1, true); b.setUint16(34, 8, true);
  mot(36, "data"); b.setUint32(40, n, true);
  for (let i = 0; i < n; i++) b.setUint8(44 + i, 128);
  lectureLocale = true; lectureParAzure = true; lectureEnPause = false;
  lecteur.src = URL.createObjectURL(new Blob([b.buffer], { type: "audio/wav" }));
  await lecteur.play();
  majBarreLecture();
  const debut = Date.now();
  while (lecteur.currentTime < 0.8 && Date.now() - debut < 5000)
    await new Promise(r => setTimeout(r, 50));
  return lecteur.currentTime >= 0.8;
})()"""

# Ou est la poignee, image par image. `ecart` : entre ce qu'on voit et ce qu'on entend.
RELEVER = """(async (ms) => {
  const j = document.getElementById("lecture-jauge");
  const larg = j.getBoundingClientRect().width, x0 = j.getBoundingClientRect().left;
  const pos = () => j.querySelector("b").getBoundingClientRect().left - x0;
  const xs = [], t0 = performance.now(); let ecart = 0;
  while (performance.now() - t0 < ms) {
    await new Promise(requestAnimationFrame);
    xs.push([performance.now(), pos()]);
    ecart = Math.max(ecart, Math.abs(pos() / larg * lecteur.duration - lecteur.currentTime));
  }
  let saut = 0, bouge = 0, recul = 0;
  for (let i = 1; i < xs.length; i++) {
    const d = xs[i][1] - xs[i - 1][1];
    if (d > 0.001) bouge++;
    recul = Math.max(recul, -d);
    // Une image sautee par une machine chargee n'est pas un a-coup de la barre : on ramene
    // le deplacement a la duree d'une image.
    saut = Math.max(saut, d * 16.7 / Math.max(16.7, xs[i][0] - xs[i - 1][0]));
  }
  return { images: xs.length - 1, bouge, saut, recul, ecart,
           parcouru: xs[xs.length - 1][1] - xs[0][1], larg };
})(%d)"""


async def parcours():
    binaire = nav.chrome()
    if not binaire:
        print("  Chrome introuvable — parcours ignore")
        return
    t = Tableau(port=7918, ouvrir=False)
    url = await t.demarrer()
    profil = tempfile.mkdtemp(prefix="voix-rail-chrome-")
    proc = subprocess.Popen(
        [binaire, "--headless=new", "--no-sandbox", "--disable-gpu", "--no-first-run",
         "--mute-audio", "--autoplay-policy=no-user-gesture-required",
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
                          deviceScaleFactor=3, mobile=True)
                await cdp("Page.navigate", url=url + "/")
                await cdp.attendre("typeof majBarreLecture === 'function' && !!lecteur")
                nav.dire(await cdp.js(LANCER, geste=True), "le son joue dans la page")

                m = await cdp.js(RELEVER % 2500)
                print("      " + str(m))
                pas = m["parcouru"] / max(1, m["images"])
                nav.dire(m["bouge"] >= m["images"] * 0.9,
                         f"la barre avance a chaque image, pas par a-coups "
                         f"({m['bouge']} images sur {m['images']})")
                nav.dire(m["saut"] <= max(1.0, pas * 2.5) and m["recul"] < 0.05,
                         f"aucune teleportation (plus grand saut {m['saut']:.2f} px)")
                nav.dire(m["ecart"] < 0.35,
                         f"et elle dit toujours ou en est le son ({m['ecart']:.2f} s d'ecart)")

                await cdp.js("vitesseLecture = 2; lecteur.playbackRate = 2; majJaugeLecture()")
                await asyncio.sleep(0.5)
                m = await cdp.js(RELEVER % 1200)
                nav.dire(m["bouge"] >= m["images"] * 0.9 and m["ecart"] < 0.5,
                         f"en lecture acceleree aussi ({m['ecart']:.2f} s d'ecart)")

                await cdp.js("basculerPauseLecture()")
                await asyncio.sleep(0.2)
                m = await cdp.js(RELEVER % 400)
                nav.dire(m["bouge"] == 0 and m["ecart"] < 0.1,
                         "en pause, la barre s'arrete avec le son")

                await cdp.js("allerA(0.25); basculerPauseLecture()")
                await asyncio.sleep(0.4)
                m = await cdp.js(RELEVER % 500)
                nav.dire(m["bouge"] >= m["images"] * 0.9 and m["ecart"] < 0.5,
                         f"apres un saut ailleurs, elle repart du bon endroit "
                         f"({m['ecart']:.2f} s d'ecart)")
    finally:
        proc.terminate()
        proc.wait(10)
        await t.arreter()
        shutil.rmtree(profil, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(parcours())
    print("TOUT VERT" if nav.ok else "DES ECHECS")
    raise SystemExit(0 if nav.ok else 1)
