"""Rien ne se teleporte : ce qui bouge glisse, mesure image par image dans un VRAI navigateur.

Mathieu, le 28 decembre 2026 : « le bouton suivre, quand il apparait, fait tout se decaler de
maniere brute ». Le bouton passait de `display:none` a visible et levait toute la pile de
notes de 36 px en une image, meme la pastille de gauche qu'il ne touchait pas.

    ../.venv/bin/python voix/test_mouvement_navigateur.py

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

import test_micro_navigateur as nav      # noqa: E402
from tableau import Tableau              # noqa: E402

# Releve une valeur a chaque image pendant `ms`, juste apres avoir provoque le changement.
OUTILS = """
window.film = async (lire, agir, ms = 500) => {
  const v = [lire()]; agir();
  const t0 = performance.now();
  while (performance.now() - t0 < ms) {
    await new Promise(r => requestAnimationFrame(r)); v.push(lire());
  }
  let saut = 0; for (let i = 1; i < v.length; i++) saut = Math.max(saut, Math.abs(v[i] - v[i - 1]));
  return { de: v[0], a: v[v.length - 1], total: Math.abs(v[v.length - 1] - v[0]), saut,
           etapes: new Set(v.map(x => Math.round(x * 10))).size,
           ampleur: Math.max(...v) - Math.min(...v) };
};
window.dodo = ms => new Promise(r => setTimeout(r, ms));
window.fond = () => document.documentElement.scrollHeight - innerHeight;
window.haut = el => el.getBoundingClientRect().top;
window.ligne = texte => ajouter({ genre: "texte", texte, quand: "10:00:00" });
window.lecteurFond = el => () => parseFloat(getComputedStyle(el).opacity);
"""

SCENES = """(async () => {
  const r = {}, note = document.getElementById("cogitation"), bas = document.getElementById("bas");
  const enTete = document.querySelector("header");
  // « rebranche » passe quelques secondes a l'ouverture : ici on veut la pastille seule.
  document.getElementById("note-barre").hidden = true;
  scrollTo(0, fond()); await dodo(500);
  r.noteVue = note.offsetHeight;
  r.pastille = await film(() => haut(note), () => scrollTo(0, fond() - 900));
  await dodo(300);
  // La cible du pouce deborde le dessin : on touche a 5 px au-dessus et on doit tomber dessus.
  { const b = bas.getBoundingClientRect(), n = note.getBoundingClientRect();
    const la = y => document.elementFromPoint(b.left + b.width / 2, y) === bas;
    r.cible = la(b.top - 5) && la(b.bottom + 5) ? Math.round(b.height + 10) : 0;
    r.rang = [Math.round(b.top - n.top), Math.round(b.bottom - n.bottom), Math.round(b.left - n.right)]; }
  // 28 decembre 2026 : « relis, puis envoie », l'etat et « suivre » en escalier sur trois lignes.
  { const vues = () => ["cogitation", "note-barre"].filter(i => document.getElementById(i).offsetHeight).join();
    noteBarre("relis, puis envoie"); r.passagere = vues();
    noteBarre("une erreur", true); r.erreur = vues();
    noteBarre(null); r.rendue = vues(); await dodo(300); }
  scrollTo(0, fond()); await dodo(500);
  r.bouton = await film(lecteurFond(bas), () => scrollTo(0, fond() - 900));

  // Un bandeau pleine largeur passe sous le bouton : lui doit s'ecarter — en glissant.
  const large = document.getElementById("jointes"), etat = zoneCogite;
  etat.hidden = true; large.style.cssText = "align-self:stretch;height:36px";
  scrollTo(0, fond()); await dodo(500);
  large.textContent = "une note qui arrive jusqu'au bord droit"; large.hidden = false; await dodo(500);
  r.large = await film(() => haut(large), () => scrollTo(0, fond() - 900));
  const rl = large.getBoundingClientRect(), rb = bas.getBoundingClientRect();
  r.recouvre = rl.bottom > rb.top && rl.right > rb.left;
  large.hidden = true; large.style.cssText = ""; large.textContent = ""; etat.hidden = false; await dodo(300);

  r.retour = await film(() => scrollY, () => bas.click(), 900);
  r.reste = fond() - scrollY; r.suit = suivre;

  // Une reponse qui arrive pendant qu'on suit.
  r.ligne = await film(() => scrollY, () => ligne("Une reponse. ".repeat(40)), 900);
  r.resteLigne = fond() - scrollY; r.suitLigne = suivre;

  // Et elle s'ecrit en rafale : on reste accroche au bas.
  for (let i = 0; i < 12; i++) { ligne("Encore une phrase. ".repeat(6)); await dodo(40); }
  await dodo(900); r.rafale = fond() - scrollY;

  // Mon doigt l'emporte sur la poursuite.
  scrollTo(0, fond() - 700); await dodo(400);
  bas.click(); await dodo(60);
  flux.dispatchEvent(new Event("touchmove", { bubbles: true }));
  const y = scrollY; await dodo(400);
  r.doigt = [Math.abs(scrollY - y), fond() - scrollY, suivre];

  scrollTo(0, fond()); await dodo(500);
  let doc = new Set();
  r.entete = await film(() => { doc.add(document.documentElement.scrollHeight);
    return enTete.getBoundingClientRect().height; }, () => scrollTo(0, fond() - 900));
  r.docs = [...doc];

  const bloc = [...document.querySelectorAll(".bloc-tete")].pop();
  if (bloc) { bloc.scrollIntoView({ block: "center" }); await dodo(500);
    r.bloc = await film(() => bloc.closest(".ev").getBoundingClientRect().height, () => bloc.click()); }

  const champ = document.getElementById("saisie");
  r.champ = await film(() => champ.offsetHeight, () => {
    champ.value = "une dictee assez longue pour plusieurs lignes ".repeat(5); ajusterHauteur(); });
  champ.value = ""; ajusterHauteur(); await dodo(300);
  return JSON.stringify(r);
})()"""

SANS = """(async () => {
  scrollTo(0, fond()); await dodo(200);
  ligne("Une reponse. ".repeat(40));
  return JSON.stringify([fond() - scrollY, document.getAnimations().filter(a => !a.effect
    || a.effect.getTiming().iterations !== Infinity).length]);
})()"""


def glisse(m, part=0.6):
    """Un vrai trajet : des images intermediaires, et aucune qui fait l'essentiel du chemin."""
    return m["total"] > 0 and m["etapes"] >= 4 and m["saut"] <= m["total"] * part


async def parcours():
    binaire = nav.chrome()
    if not binaire:
        print("  Chrome introuvable — parcours ignore")
        return
    t = Tableau(port=7923, ouvrir=False)
    url = await t.demarrer()
    t.publier("session", id="s1", titre="Mise a jour conversation")
    for i in range(10):
        t.publier("toi", texte=f"Question {i}, assez longue pour deux lignes sur un telephone.")
        t.publier("texte", texte="Une reponse. " * 40)
    t.publier("travail", actif=True)
    phrase = "Mesurer la place que prennent l'en-tete et le rappel de tache sur un telephone"
    t.publier("texte", texte=phrase, etape=True)
    t.publier("outil", id="o1", nom="Bash", cible=phrase, dit=phrase, sorte="commande")
    for i in range(2, 7):
        t.publier("outil", id=f"o{i}", nom="Bash", cible=phrase, dit=phrase, sorte="commande")
    for i in range(1, 7):
        t.publier("resultat", id=f"o{i}", texte="fait")
    profil = tempfile.mkdtemp(prefix="voix-mouvement-chrome-")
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
                await cdp.js(OUTILS)
                m = json.loads(await cdp.js(SCENES))
                for nom, v in m.items():
                    print(f"      {nom} : {v}")
                nav.dire(m["noteVue"] > 0 and m["pastille"]["ampleur"] < 1,
                         "« suivre » apparait : la pastille de gauche ne bouge pas d'un pixel")
                nav.dire(glisse(m["bouton"]) and m["bouton"]["a"] == 1,
                         "et lui arrive en fondu")
                nav.dire(m["cible"] >= 40, f"il se touche du pouce ({m['cible']} px)")
                nav.dire(m["rang"][:2] == [0, 0] and m["rang"][2] >= 8,
                         f"l'etat et la fleche tiennent sur la meme ligne ({m['rang']})")
                nav.dire(m["passagere"] == "note-barre" and m["rendue"] == "cogitation",
                         "une note passagere prend la place de l'etat, puis la lui rend")
                nav.dire(m["erreur"] == "cogitation,note-barre", "une erreur ne cache pas l'etat")
                nav.dire(glisse(m["large"]) and not m["recouvre"],
                         f"un bandeau large s'ecarte en glissant ({m['large']['total']:.0f} px)")
                nav.dire(m["retour"]["etapes"] >= 6 and abs(m["reste"]) < 2 and m["suit"],
                         "un appui ramene en bas en glissant")
                nav.dire(glisse(m["ligne"]) and abs(m["resteLigne"]) < 2 and m["suitLigne"],
                         "une reponse qui arrive pousse le fil en douceur, et on suit toujours")
                nav.dire(abs(m["rafale"]) < 2, "quand elle s'ecrit vite, on reste au bas")
                nav.dire(m["doigt"][0] < 1 and m["doigt"][1] > 60 and not m["doigt"][2],
                         "mon doigt arrete la glisse, elle ne me tire pas vers le bas")
                nav.dire(glisse(m["entete"]) and len(m["docs"]) == 1,
                         "l'en-tete se replie en glissant, sans deplacer le texte")
                nav.dire("bloc" in m and glisse(m["bloc"]), "une tache se deplie en glissant")
                nav.dire(glisse(m["champ"]), "le champ grandit en glissant")

                await cdp("Emulation.setEmulatedMedia",
                          features=[{"name": "prefers-reduced-motion", "value": "reduce"}])
                reste, animations = json.loads(await cdp.js(SANS))
                nav.dire(abs(reste) < 2 and animations == 0,
                         "« reduire les animations » sur le telephone : tout est immediat")
    finally:
        proc.terminate()
        proc.wait(10)
        await t.arreter()
        shutil.rmtree(profil, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(parcours())
    print("TOUT VERT" if nav.ok else "DES ECHECS")
    raise SystemExit(0 if nav.ok else 1)
