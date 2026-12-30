// Verifie la MISE EN PAGE, dans un vrai navigateur.
//
// Pourquoi ce fichier existe : test_front.js stub le DOM, donc il ne mesure aucune
// geometrie. Il a laisse passer un bug ou `.ev.passe .pip{display:none}` retirait
// l'indicateur du flux de la grille — le corps du message glissait dans la colonne de 14 px
// prevue pour lui, et 563 caracteres dans 14 px donnaient UN CARACTERE PAR LIGNE, sur des
// lignes de 7 454 px de haut. L'historique rejoue etait illisible, et aucun test ne le
// voyait.
//
// On rend donc la page dans Chrome, on injecte un script qui releve les geometries reelles,
// et on affirme dessus.
//
//   node voix/test_rendu.js
//
// Sans Chrome installe, le test s'abstient au lieu d'echouer : il ne doit pas bloquer une
// machine qui n'en a pas.

const fs = require("fs");
const os = require("os");
const path = require("path");
const { execFileSync } = require("child_process");

const CHROMES = ["google-chrome", "chromium", "chromium-browser", "google-chrome-stable"];
function trouverChrome() {
  for (const c of CHROMES) {
    try {
      execFileSync("which", [c], { stdio: "pipe" });
      return c;
    } catch (_) { /* suivant */ }
  }
  return null;
}

const chrome = trouverChrome();
if (!chrome) {
  console.log("  Chrome introuvable — test de mise en page ignore");
  process.exit(0);
}

// --- la page, avec un historique synthetique et une sonde ------------------------------
const source = fs.readFileSync(path.join(__dirname, "tableau.py"), "utf8");
const page = /<!doctype html>[\s\S]*?<\/html>/i.exec(source)[0];

const LONG = "Oui, c'est faisable, mais le vrai obstacle n'est pas le langage : c'est "
  + "l'acces aux messages. L'API officielle exige de convertir le compte et ne permet que "
  + "de repondre dans les vingt-quatre heures, donc elle ne remplace pas une messagerie "
  + "personnelle ; le pont non officiel donne tout mais viole les conditions d'utilisation.";

// Les selecteurs DOIVENT etre remplis : mesurer la largeur d'un select vide passerait
// l'assertion sans rien verifier, et c'est ce qui est arrive a la premiere version du test.
const LISTES = [
  // `defaut` : le reglage avec lequel la session a demarre. C'est la reference de la
  // surbrillance — sans lui, les deux selecteurs restent eteints quoi qu'il arrive.
  { n: 1, genre: "modeles", actuel: "opus", defaut: "opus", liste: [
      { cle: "opus", libelle: "Opus 5 — le plus capable" },
      { cle: "sonnet", libelle: "Sonnet 5 — équilibré" }] },
  { n: 2, genre: "efforts", actuel: "xhigh", defaut: "xhigh", liste: [
      { cle: "xhigh", libelle: "très élevé — défaut" },
      { cle: "max", libelle: "maximum — le plus fouillé, le plus lent" }] },
  { n: 3, genre: "delais", actuel: 5, plafond: 12.5,
    paliers: [{ s: 3 }, { s: 5 }, { s: 10 }] },
  // Les PANNEAUX doivent etre remplis pour la meme raison que les selecteurs : mesurer la
  // largeur d'un panneau vide passe l'assertion sans rien verifier. Le debordement de 124 px
  // venait justement du panneau plein, avec ses neuf moteurs et leurs notes.
  { n: 4, genre: "moteurs_stt", actif: "assemblyai", direct: true,
    chaine: ["assemblyai", "deepgram", "speechmatics", "gladia", "local"],
    liste: [
      { cle: "assemblyai", libelle: "AssemblyAI", dispo: true, rang: 0, streaming: true,
        gratuit: "50 $ de credits a l'inscription (~300 h)",
        note: "MESURE le meilleur ici : 3,0 % d'erreur en 2,9 s, le plus rapide en ligne" },
      { cle: "deepgram", libelle: "Deepgram", dispo: true, rang: 1, streaming: true,
        gratuit: "200 $ de credits a l'inscription",
        note: "nova-3 ; mesure a 3,0 % d'erreur, aussi bon qu'AssemblyAI mais deux fois plus lent" },
      { cle: "speechmatics", libelle: "Speechmatics", dispo: true, rang: 2, streaming: true,
        gratuit: "8 h/mois, renouvele, sans carte",
        note: "bon sur les bancs publics (6,4 %), mais ici il tronque ses phrases ou reste muet" },
      { cle: "google", libelle: "Google Cloud", dispo: false, rang: null, streaming: true,
        gratuit: "60 min/mois a vie", note: "le palier a vie est petit" },
      { cle: "local", libelle: "local (faster-whisper)", dispo: true, rang: 4, streaming: false,
        gratuit: "illimite, hors ligne",
        note: "4 a 7 s par phrase, et AUCUN texte en direct ; l'audio ne quitte pas la machine" },
    ] },
  { n: 5, genre: "consommation", moteurs: [
      { cle: "assemblyai", libelle: "AssemblyAI", dispo: true, consomme_s: 1200,
        palier_s: 1188000, reste_s: 1186800, part: 0.001, renouvelable: false,
        gratuit: "50 $ de credits", epuise: false },
      { cle: "speechmatics", libelle: "Speechmatics", dispo: true, consomme_s: 28800,
        palier_s: 28800, reste_s: 0, part: 1, renouvelable: true, epuise: true,
        gratuit: "8 h/mois", motif: "Quota exceeded for this month" },
    ] },
  // Un titre volontairement long : il est genere par un modele, donc sa longueur echappe au
  // controle de la page. Sans borne il elargissait l'en-tete et poussait les pastilles de
  // quota hors de vue.
  { n: 6, genre: "conversations", dossier: "/home/x/dev/insnap", courante: "sid-a", liste: [
      { session_id: "sid-a", projet: "insnap", ici: true, tours: 59, reprises: 7,
        titre: "refonte complete du parcours d'inscription et des notifications differees",
        maj: new Date(Date.now() - 300000).toISOString(), etat: "en cours",
        apercu: "l inscription whatsapp sur l appli semble ne pas marcher et l ux ui a ce niveau non plus" },
      { session_id: "sid-b", projet: "echec", tours: 38, reprises: 5, sous: "claudesque/echec",
        maj: new Date(Date.now() - 10800000).toISOString(), etat: "fermée",
        apercu: "tkt rien a faire pour l instant, on verra ça demain matin tranquillement" },
    ] },
];

const MARKDOWN = "**Trois choses** ont bouge, et la troisieme explique les deux autres :\n\n"
  + "- le garde-temps d'ouverture, qui manquait\n"
  + "- la veille de liaison, toutes les 15 s\n"
  + "- le diagnostic `etat.json`, qui distingue un agent arrete d'un reseau coupe\n\n"
  + "## Ce qui reste\n\n"
  + "Rien de bloquant. Le detail tient dans une ligne de commande un peu longue :\n\n"
  + "```bash\n"
  + "git log --oneline --graph --decorate --all --since='2 weeks ago' -- voix/tableau.py\n"
  + "```\n\n"
  + "Voir aussi le [journal](https://example.org/journal) si besoin.";

const EVENEMENTS = [
  { n: 11, genre: "toi",    texte: LONG, passe: true,  h: "14:30:00", t: 1 },
  // La reponse ECRITE, telle qu'elle arrive vraiment maintenant : mise en forme. C'est le
  // seul endroit ou l'on peut verifier qu'une liste et un bloc de code tiennent dans la
  // colonne du flux au lieu d'elargir la page — un `pre` ne se replie pas tout seul, et sur
  // un ecran de telephone un debordement lateral cache la moitie du texte.
  { n: 12, genre: "texte",  texte: MARKDOWN, passe: true,  h: "14:30:01", t: 2 },
  { n: 13, genre: "tour",   actions: 5, texte: "Bash ls, Bash cat", passe: true, h: "14:30:02", t: 3 },
  { n: 14, genre: "toi",    texte: LONG, h: "14:30:03", t: 4 },
  { n: 15, genre: "outil",  nom: "Read", cible: "config.py", id: "x1", h: "14:30:04", t: 5 },
  { n: 16, genre: "voix",   texte: LONG, h: "14:30:05", t: 6 },
];

const SONDE = `
<script>
setTimeout(async () => {
  const cs = el => getComputedStyle(el);
  // Les hauteurs des barres ont une transition CSS : mesurer juste apres avoir change la
  // classe donne un etat A MI-CHEMIN, et on ne sait plus si « coupe » s'aplatit vraiment ou
  // si c'est l'animation qu'on a photographiee. On laisse le style se poser.
  const poser = () => new Promise(r => setTimeout(r, 250));
  const releve = { lignes: [] };
  const flux = document.querySelector("main");
  releve.page = { hauteur: document.body.scrollHeight, largeur: document.body.clientWidth };

  // Le debordement HORIZONTAL, panneaux ouverts. C'est la seule facon de l'attraper : ferme,
  // un panneau ne mesure rien ; ouvert, un panneau trop large elargit la page entiere et
  // cache une partie du contenu derriere un defilement lateral qu'on ne cherche pas.
  const ouverts = ["choix-moteur", "choix-conv"];
  releve.panneaux = {};
  // Remplir avant de mesurer : c'est le panneau PLEIN qui debordait.
  try { dessinerChoix(); } catch (e) {}
  try { dessinerConvs(); } catch (e) {}
  for (const id of ouverts) {
    const el = document.getElementById(id);
    if (!el) continue;
    el.hidden = false;
    // Comme a l'ouverture reelle : c'est le placement mesure qui empeche le panneau de sortir,
    // pas le CSS seul. Ne pas l'appeler ici testerait un etat que l'utilisateur ne voit jamais.
    if (typeof placerPanneau === "function") placerPanneau(el);
    const r = el.getBoundingClientRect();
    releve.panneaux[id] = { l: Math.round(r.left), d: Math.round(r.right),
                            w: Math.round(r.width) };
  }
  // Les barres du micro : sont-elles VISIBLES ? « le rond est juste vide » — un indicateur
  // qui ne se voit pas ne vaut rien, et une largeur en fraction de pixel peut disparaitre
  // au rendu. On mesure la boite reelle de chaque barre, dans les trois etats.
  const mb = document.getElementById("micro-bas");
  releve.ondes = {};
  if (mb) {
    // Transitions et animations neutralisees le temps de la mesure. Sans ça on photographie
    // un etat A MI-CHEMIN et on ne mesure pas la regle mais l'instant : la version precedente
    // rendait « 4px 11px 14px 11px 6px » sur l'etat coupe, alors que la meme feuille de style
    // isolee donne bien « 4px » partout. Une mesure qui depend du moment ou elle tombe ne dit
    // rien de ce qu'on voulait verifier.
    const gel = document.createElement("style");
    gel.textContent = "*{transition:none !important;animation:none !important}";
    document.head.appendChild(gel);
    for (const etat of ["micro-rond ouvert", "micro-rond ouvert parle", "micro-rond coupe"]) {
      mb.className = etat;
      const barres = [...mb.querySelectorAll(".ondes i")].map(i => {
        const r = i.getBoundingClientRect();
        const c = cs(i);
        return { w: +r.width.toFixed(2), h: +r.height.toFixed(2),
                 // La hauteur CALCULEE par le CSS, distincte de la boite rendue : elle dit ce
                 // que la regle a resolu, sans dependre d'une transition en cours ni d'une
                 // animation que le rendu sans fenetre n'avance pas.
                 hCalc: c.height, anim: c.animationName,
                 fond: c.backgroundColor, aff: c.display, opac: +c.opacity };
      });
      releve.ondes[etat] = { n: barres.length, barres };
    }
    // L'animation se lit sur une feuille NON gelee : c'est la seule chose que le gel cache.
    gel.remove();
    mb.className = "micro-rond ouvert parle";
    releve.animeQuandParle = [...mb.querySelectorAll(".ondes i")]
      .map(i => cs(i).animationName).join(",");
    mb.className = "micro-rond ouvert";
  }

  // La pile au-dessus de la barre : ses trois elements ne doivent JAMAIS se recouvrir. Ils
  // etaient tous ancres au meme « bottom:100% » et se dessinaient l'un sur l'autre — visible
  // seulement avec des textes assez longs, donc au pire moment.
  {
    const pile = document.getElementById("pile-barre");
    const cog = document.getElementById("cogitation");
    const att = document.getElementById("en-attente");
    const nb = document.getElementById("note-barre");
    const lia = document.getElementById("liaison");
    if (pile && cog && att && nb) {
      cog.hidden = att.hidden = nb.hidden = false;
      cog.querySelector("#mot").textContent = "solutionnage";
      att.innerHTML = '<span class="quoi">2 messages a la fin de la lecture</span>'
        + '<span class="dit">' + "un texte deliberement long ".repeat(6) + '</span>';
      nb.textContent = "message 2 sur 7 · ↑↓ pour naviguer, Echap pour revenir";
      const r = e => { const b = e.getBoundingClientRect();
        return { t: Math.round(b.top), b: Math.round(b.bottom),
                 l: Math.round(b.left), d: Math.round(b.right) }; };
      releve.pile = { cog: r(cog), att: r(att), note: r(nb), boite: r(pile),
                      barre: r(document.getElementById("saisie-barre")) };
      // Le panneau de liaison, seul de son espece : il est PLEINE LARGEUR et porte des
      // boutons, donc c'est lui qui risque de sortir de la fenetre ou de passer sous la
      // barre de saisie. Il remplace un texte de placeholder qui, lui, ne pouvait rien
      // casser — et ne se lisait pas non plus.
      if (lia) {
        lia.hidden = false;
        lia.querySelector("#l-titre").textContent = "Conversation fermée";
        lia.querySelector("#l-dit").textContent =
          "plus personne ne répond sur cette conversation. Le tableau de bord ferme celles "
          + "qui restent sans activité — rien n'est perdu, l'historique est sur le disque.";
        lia.querySelector("#l-cause").textContent =
          ["coupée depuis 312 s · essai 9", "fermée (code 1006)",
           "socle:7788 · /talk/palier/"].join(String.fromCharCode(10));
        for (const mot of ["Rouvrir la conversation", "Réessayer", "Tableau de bord"]) {
          const b = document.createElement("button");
          b.type = "button"; b.textContent = mot;
          lia.querySelector("#l-actions").appendChild(b);
        }
        const bs = [...lia.querySelectorAll("#l-actions button")].map(b => {
          const q = b.getBoundingClientRect();
          return { l: Math.round(q.left), d: Math.round(q.right),
                   h: Math.round(q.height) };
        });
        releve.liaison = { boite: r(lia), boutons: bs };
        lia.querySelector("#l-actions").innerHTML = "";
        lia.hidden = true;
      }
      // La mise a jour, dans son etat le plus charge : une tache de fond au nom long.
      const mb = document.getElementById("maj-bande");
      if (mb && typeof poserSuivi === "function") {
        poserSuivi({ phase: "attente", t0: Date.now() - 754000, agent: 1, vers: "1.162.10",
          recu: true, annulable: true, attend: "fond",
          quoi: "relire toutes les captures du rendu et refaire la suite complete" });
        const police = e => parseFloat(getComputedStyle(e).fontSize);
        releve.majBande = { boite: r(mb), barre: r(document.getElementById("saisie-barre")),
          etapes: [...mb.querySelectorAll("#majb-etapes span")].map(r),
          polices: [...mb.querySelectorAll("strong,span,#majb-dit,button")].map(police),
          bouton: r(mb.querySelector("#majb-actions button")) };
        poserSuivi(null);
        releve.majBande.apres = mb.getBoundingClientRect().height;
      }
      cog.hidden = att.hidden = nb.hidden = true;
    }
  }

  // --- « a la suite » : le bandeau de la file, et les trois gestes du champ ------------
  //
  // Un panneau qui ne s'ouvre qu'au doigt ne se mesure dans aucune page au repos : il faut
  // l'OUVRIR ici, rempli d'un contenu long, sinon l'assertion passe sur un bandeau vide et
  // ne protege rien. Et c'est a 390 px que ca se joue : la rangee du pouce tenait deja
  // quatre ronds et « envoyer », elle gagne « maintenant » pendant un tour.
  {
    const bd = document.getElementById("file");
    const barre = document.getElementById("saisie-barre");
    const saisie = document.getElementById("saisie");
    const r = e => { const b = e.getBoundingClientRect();
      return { t: Math.round(b.top), b: Math.round(b.bottom), l: Math.round(b.left),
               d: Math.round(b.right), w: Math.round(b.width), h: Math.round(b.height) }; };
    if (bd && typeof majFile === "function") {
      file = [{ texte: "reprends le panneau des quotas : a 390 px la ligne du pourcentage "
                     + "passe sous la pastille et on ne lit plus ni l'un ni l'autre",
                quand: Date.now() / 1000, images: 2 },
               { texte: "puis range les imports de tableau.py", quand: Date.now() / 1000,
                 images: 0 }];
      fileBlocage = "Claude attend ta reponse — la file part apres";
      majFile();
      await poser();
      const q = bd.querySelector(".quoi");
      const dit = bd.querySelector(".dit");
      const bl = bd.querySelector(".bloque");
      const bt = [...bd.querySelectorAll("button")].map(b => r(b));
      releve.file = {
        boite: r(bd), barre: r(barre),
        quoi: q ? { police: cs(q).fontSize, w: Math.round(q.getBoundingClientRect().width) } : null,
        dit: dit ? { police: cs(dit).fontSize, w: Math.round(dit.getBoundingClientRect().width),
                     h: Math.round(dit.getBoundingClientRect().height),
                     ligne: cs(dit).lineHeight } : null,
        bloque: bl ? { police: cs(bl).fontSize, texte: (bl.textContent || "").trim() } : null,
        boutons: bt,
      };
      file = []; fileBlocage = ""; majFile();
      await poser();
    }
    // Les trois gestes, visibles de force : ils vivent dans le coin du champ et ne doivent
    // ni se superposer, ni sortir, ni passer SOUS le texte qu'on ecrit.
    if (saisie) {
      saisie.value = "un texte assez long pour remplir la premiere ligne du champ et "
        + "venir buter contre le coin ou vivent les trois boutons";
      const g = {};
      for (const id of ["vider-barre", "histo-prec", "histo-suiv"]) {
        const el = document.getElementById(id);
        if (!el) continue;
        el.hidden = false;
        g[id] = r(el);
      }
      saisie.classList.add("a-gestes-2");
      await poser();
      for (const id of Object.keys(g)) g[id] = r(document.getElementById(id));
      const rs = saisie.getBoundingClientRect();
      releve.gestes = { boutons: g, champ: r(saisie),
                        padD: cs(saisie).paddingRight,
                        texteD: Math.round(rs.right - parseFloat(cs(saisie).paddingRight)) };
      for (const id of Object.keys(g)) document.getElementById(id).hidden = true;
      saisie.classList.remove("a-gestes-2");
      saisie.value = "";
    }
    // La rangee du pouce PENDANT un tour : « maintenant » s'ajoute a tout le reste. Si elle
    // passe a une seconde ligne de boutons, la barre de saisie occupe trois lignes sur un
    // ecran ou la conversation n'a deja que le cinquieme de la hauteur.
    const dep = document.getElementById("depart");
    const mnt = document.getElementById("maintenant");
    if (dep && mnt) {
      for (const id of ["lire-ici", "dicter-ici"]) {
        const e = document.getElementById(id);
        if (e) e.hidden = false;
      }
      document.getElementById("envoyer").disabled = false;
      await poser();
      const sans = r(barre);
      mnt.hidden = false;
      await poser();
      releve.pouce = {
        sansMaintenant: sans, avecMaintenant: r(barre), rangee: r(dep),
        boutons: [...dep.children].filter(b => !b.hidden).map(b => (
          { id: b.id, ...r(b) })),
      };
      mnt.hidden = true;
    }
  }

  releve.deborde = {
    page: document.documentElement.scrollWidth - document.documentElement.clientWidth,
    corps: document.body.scrollWidth - document.body.clientWidth,
    vue: innerWidth,
  };
  for (const id of ouverts) {
    const el = document.getElementById(id);
    if (el) el.hidden = true;
  }
  for (const l of flux.children) {
    if (!l.dataset.g) continue;
    const corps = l.querySelector(".corps");
    releve.lignes.push({
      genre: l.dataset.g,
      // Ce que le markdown a produit, pour affirmer dessus : une liste rendue, un bloc de
      // code, et surtout leur largeur reelle dans la colonne.
      balises: [...l.querySelectorAll("strong,ul,li,h4,pre,code,a")].map(x => x.tagName).join(","),
      largeurMax: Math.max(0, ...[...l.querySelectorAll("*")].map(x => Math.ceil(x.getBoundingClientRect().right))),
      passe: l.className.split(" ").includes("passe"),
      hauteur: l.offsetHeight,
      largeur: l.offsetWidth,
      colonnes: cs(l).gridTemplateColumns,
      // La casse du nom de qui parle, et la couleur du texte : les deux marques qui
      // faisaient ressembler une conversation a un fichier de log.
      badgeCasse: (() => { const b = l.querySelector(".badge");
                           return b ? cs(b).textTransform : ""; })(),
      corpsCouleur: corps ? cs(corps).color : "",
      corpsLargeur: corps ? corps.offsetWidth : -1,
      corpsHauteur: corps ? corps.offsetHeight : -1,
      opacite: parseFloat(cs(l).opacity),
      // Masquee par un filtre, une ligne mesure zero partout. La mesurer quand meme, c'est
      // faire tomber une verification de mise en page sur une ligne que personne ne voit.
      visible: cs(l).display !== "none",
    });
  }
  // Le bloc de code est le seul objet d'une reponse qu'on ne lit pas : on le PREND. On
  // verifie donc qu'il tient dans la colonne, que son bouton est une cible au pouce, et
  // surtout que le clic ARRIVE — l'ecouteur est delegue au flux, parce que chaque morceau
  // recu re-rend le corps ; une faute de selecteur le rendrait muet sans rien casser.
  {
    const fig = flux.querySelector(".bloc");
    const bco = fig ? fig.querySelector(".copier") : null;
    if (fig && bco) {
      const pere = fig.closest(".corps");
      const rb = bco.getBoundingClientRect();
      // On intercepte le presse-papier. Sans fenetre, le vrai est absent ou refuse — et ce
      // qu'on veut verifier n'est pas qu'il marche, c'est que LE TEXTE ENVOYE est celui du
      // bloc, pas le libelle de la barre ni le bouton lui-meme.
      let copie = null;
      try {
        Object.defineProperty(window, "isSecureContext", { configurable: true, value: true });
        Object.defineProperty(navigator, "clipboard", { configurable: true,
          value: { writeText: t => { copie = t; return Promise.resolve(); } } });
      } catch (e) {}
      releve.code = {
        langue: (fig.querySelector(".langue") || {}).textContent || "",
        largeur: fig.offsetWidth,
        deborde: Math.ceil(fig.getBoundingClientRect().right)
                 - Math.ceil((pere || fig).getBoundingClientRect().right),
        boutonHauteur: Math.round(rb.height),
        avant: bco.textContent,
      };
      bco.click();
      await new Promise(r => setTimeout(r, 120));
      releve.code.apres = bco.textContent;
      releve.code.copie = copie;
    }
  }

  const champ = document.getElementById("saisie");
  const bcc = champ.getBoundingClientRect();
  releve.champ = {
    hauteur: champ.offsetHeight, debordement: cs(champ).overflowY,
    // La respiration sous le champ : colle au bord, la barre donne l'impression d'une
    // fenetre coupee, et c'est la zone la moins accessible d'un portable.
    souffleBas: Math.round(innerHeight - bcc.bottom),
  };
  const b = s => { const e = document.querySelector(s); if (!e) return null;
    const r = e.getBoundingClientRect();
    return { t: Math.round(r.top), b: Math.round(r.bottom), l: Math.round(r.left),
             w: Math.round(r.width), h: Math.round(r.height) }; };
  // Un tour EN COURS avant de mesurer : la pastille « travaille » ne se voit que la, et
  // c'est precisement ce qui l'a laissee invisible si longtemps — au repos, tout allait bien.
  debutTravail = Date.now() - 185000;
  majTravail();
  // Un debrief tel qu'il arrive VRAIMENT : en morceaux successifs. Le stub de test_front.js
  // ne parse pas le contenu initial d'une balise, donc il ne pouvait pas voir que
  // l'accumulation ecrasait le corps entier — boutons compris — ni que le libelle des
  // boutons se recollait dans le message. Ici, c'est un vrai navigateur qui repond.
  [["Le bouton est de retour. ", true], ["Le texte reste entier. ", true],
   ["Et rien ne s'y recolle.", true]].forEach(([t], i) => {
    recevoir({ n: 900 + i, genre: "voix", texte: t, id: "M1", suite: true, h: "14:31:0" + i });
  });
  recevoir({ n: 910, genre: "parole_fin", id: "M1", h: "14:31:04" });
  recevoir({ n: 911, genre: "voix", texte: "D'accord, j'y vais.", h: "14:31:05" });
  const voixRendues = [...document.querySelectorAll(".ev.g-voix")].slice(-2);
  releve.messages = voixRendues.map((l) => {
    const zone = l.querySelector(".lecture");
    const propos = l.querySelector(".propos");
    return { bouton: zone ? zone.textContent.trim() : "",
             texte: propos ? propos.textContent : "(pas de .propos)" };
  });

  // Les deux cotes de la conversation, et l unique bulle de la reponse. On MESURE la
  // page rendue : une regle CSS peut etre juste et finir ecrasee par une autre, et c est
  // l atterrissage de la bulle qui se voit sur un telephone, pas la feuille de style.
  {
    const avantVoix = document.querySelectorAll(".ev.g-voix").length;
    recevoir({ n: 940, genre: "toi", texte: "court", h: "14:32:00" });
    const q = [...document.querySelectorAll(".ev.g-toi")].pop();
    recevoir({ n: 941, genre: "texte", texte: "La reponse ecrite du tour.", suite: true,
               h: "14:32:01" });
    const rep = [...document.querySelectorAll(".ev.g-texte")].pop();
    recevoir({ n: 942, genre: "voix", texte: "La version dite du tour.", id: "Z9",
               suite: true, h: "14:32:02" });
    await poser();
    const bq = q.getBoundingClientRect();
    const br = rep.getBoundingClientRect();
    const bf = flux.getBoundingClientRect();
    const be = rep.querySelector(".lecture button.ecouter");
    const bbe = be ? be.getBoundingClientRect() : null;
    releve.cotes = {
      qG: Math.round(bq.left - bf.left), qD: Math.round(bf.right - bq.right),
      rG: Math.round(br.left - bf.left), rD: Math.round(bf.right - br.right),
      qW: Math.round(bq.width), fW: Math.round(bf.width),
      voixEnPlus: document.querySelectorAll(".ev.g-voix").length - avantVoix,
      parle: (rep.texteParle || "").trim(),
      ecoute: bbe ? { w: Math.round(bbe.width), h: Math.round(bbe.height) } : null
    };
  }

  // --- jamais ecoutee, deja ecoutee : ce qui se voit en faisant defiler -------------
  // Deux reponses jumelles, l une entendue et l autre pas. La question posee a l ecran :
  // est-ce qu on les distingue SANS lire, et est-ce que le bouton se touche du premier coup.
  {
    const evs = [
      { genre: "toi", texte: "une" },
      { genre: "texte", texte: "La reponse deja entendue. ".repeat(12), rid: "rv1", vue: true },
      { genre: "toi", texte: "deux" },
      { genre: "texte", texte: "La reponse jamais entendue. ".repeat(12), rid: "rv2" },
      { genre: "toi", texte: "trois" },
      { genre: "texte", texte: "La reponse d avant ce suivi.", rid: "rv3", ancienne: true },
    ];
    recevoir({ genre: "_histoire", evenements: evs.map((e, i) =>
      Object.assign({ n: 943 + i, h: "14:33:00", passe: true }, e)) });
    await poser();
    const mesurer = (rid) => {
      const l = lignesRid.get(rid), b = l.querySelector(".lecture button.ecouter");
      const r = b.getBoundingClientRect(), s = cs(b);
      const pt = getComputedStyle(l.querySelector(".lecture"), "::after");
      const pr = l.querySelector(".propos").getBoundingClientRect();
      return { mot: b.textContent.trim(), h: Math.round(r.height), w: Math.round(r.width),
               px: parseFloat(s.fontSize), fondB: s.backgroundColor, encre: s.color,
               fond: cs(l).backgroundColor, bord: cs(l).borderLeftColor,
               bordPx: parseFloat(cs(l).borderLeftWidth),
               point: pt.content !== "none" ? parseFloat(pt.width) : 0,
               droite: Math.round(r.right), sous: Math.round(r.top - pr.bottom) };
    };
    releve.ecoutees = { vue: innerWidth, deja: mesurer("rv1"), jamais: mesurer("rv2"),
                        neutre: mesurer("rv3") };
  }

  // --- l air entre les blocs, mesure a l ecran -------------------------------------
  // « des choses que j ai dites et des reponses qui se font un peu collees ». Ce qui se
  // voit est l ECART REEL entre deux boites : une marge peut etre ecrite dans la feuille
  // de style et perdue, ecrasee par une regle plus forte ou mangee par un margin negatif
  // herite des lignes de journal. On mesure donc l atterrissage, pas la declaration.
  {
    const qa = [...document.querySelectorAll(".ev.g-toi")].pop();
    const ra = [...document.querySelectorAll(".ev.g-texte")].pop();
    recevoir({ n: 950, genre: "toi", texte: "et le tour suivant", h: "14:34:00" });
    const qb = [...document.querySelectorAll(".ev.g-toi")].pop();
    await poser();
    const A = qa.getBoundingClientRect(), B = ra.getBoundingClientRect();
    const C = qb.getBoundingClientRect();
    releve.air = {
      repond: Math.round(B.top - A.bottom),
      tour: Math.round(C.top - B.bottom),
      bordD: Math.round(innerWidth - A.right),
      bordG: Math.round(B.left),
    };
  }

  // --- mon message parti de la file, avec le bilan d avant qui se dit apres lui --------
  {
    const mots = "Passe ensuite au panneau des quotas, et verifie qu il tient sur le telephone. ";
    [{ genre: "texte", texte: "Le bandeau est en place. ".repeat(20), rid: "rs1", suite: true },
     { genre: "tour", actions: 2, texte: "" },
     { genre: "toi", texte: mots.repeat(3), tape: true, a_la_suite: true },
     { genre: "travail", actif: true },
     { genre: "voix", texte: "c'est parti." },
     { genre: "voix", texte: "Le bandeau, dit. ".repeat(30), id: "ZS", reponse: "rs1", suite: true },
     { genre: "outil", nom: "Read", cible: "quotas.py", id: "os1" },
    ].forEach((e, i) => recevoir(Object.assign({ n: 951 + i, h: "14:35:00" }, e)));
    await poser();
    const moi = [...document.querySelectorAll(".ev.g-toi")].pop();
    const m = moi.querySelector(".parti-suite"), c = moi.querySelector(".corps");
    const travail = [...document.querySelectorAll(".ev.g-outil")].pop();
    const R = moi.getBoundingClientRect(), T = travail.getBoundingClientRect();
    const M = m ? m.getBoundingClientRect() : null;
    releve.suite = {
      mot: m ? m.textContent.trim() : "", px: m ? parseFloat(cs(m).fontSize) : 0,
      lignes: m ? Math.round(M.height / parseFloat(cs(m).lineHeight)) : 0,
      encre: m ? cs(m).color : "", fond: cs(moi).backgroundColor,
      dedans: !!M && M.left >= R.left && M.right <= R.right && M.bottom <= R.bottom,
      sous: M ? Math.round(M.top - c.getBoundingClientRect().top) : 0,
      hauteur: Math.round(R.height), ecart: Math.round(T.top - R.bottom), vue: innerHeight,
    };
  }

  // --- ce que Claude FAIT, range sous la phrase qui annonce la tache ------------------
  {
    const phrase = "Verifier que le bandeau des quotas tient sur le telephone quand la "
      + "conversation est en pause et que trois messages attendent leur tour, TERMINE";
    const act = (i, d) => Object.assign({ genre: "outil", nom: "Bash", cible: "tronque", id: "ta" + i,
      dit: phrase, sorte: "lecture", fichiers: [], langues: [], args: { command: "x".repeat(900) } }, d);
    [{ genre: "toi", texte: "le bandeau deborde", tape: true },
     { genre: "travail", actif: true },
     { genre: "texte", texte: "Je regarde pourquoi le bandeau deborde sur le telephone.", rid: "rt1", suite: true },
     act(1), act(2, { sorte: "recherche" }),
     act(3, { sorte: "modification", langues: ["Python", "JavaScript"],
              fichiers: ["un_nom_de_fichier_vraiment_long_pour_un_telephone.py", "tableau.py",
                         "test_front_cas.js", "worker.py", "journal.py"] }),
     act(4, { sorte: "test" }),
     { genre: "resultat", id: "ta4", texte: "y".repeat(900), echec: true },
     { genre: "resultat", id: "ta1", texte: "ok" },
     act(5, { nom: "Agent", sorte: "délégation" }),
     act(51, { parent: "ta5" }), act(52, { parent: "ta5", sorte: "recherche" }),
     act(6, { fond: true }),
    ].forEach((e, i) => recevoir(Object.assign({ n: 971 + i, h: "14:36:00", t: 100 + i }, e)));
    await poser();
    const blocs = [...document.querySelectorAll(".ev.g-outil.bloc")];
    const bloc = blocs.filter(x => !x.className.includes("delegue")).pop();
    const agent = blocs.filter(x => x.className.includes("delegue")).pop();
    const tete = bloc.querySelector(".bloc-tete");
    const lignes = [...bloc.querySelector(".bloc-lignes").children];
    const vues = () => lignes.filter(l => l.offsetHeight > 0).length;
    const boite = (el) => { const x = el.getBoundingClientRect();
      return { l: Math.round(x.left), d: Math.round(x.right), h: Math.round(x.height),
               haut: Math.round(x.top), px: parseFloat(cs(el).fontSize) }; };
    // Une phrase est entiere si rien ne la coupe : ni ellipse, ni boite plus petite qu elle.
    const entiere = (el) => el.textContent.endsWith("TERMINE") && cs(el).textOverflow !== "ellipsis"
      && el.scrollWidth <= el.clientWidth + 1 && el.scrollHeight <= el.clientHeight + 1
      && cs(el).whiteSpace !== "nowrap";
    const etape = [...document.querySelectorAll(".ev.g-texte.etape")].pop();
    const t = {
      vue: innerWidth, repliees: vues(), total: lignes.length,
      titre: etape ? { dit: etape.querySelector(".corps").textContent.trim(),
                       ...boite(etape.querySelector(".corps")) } : null,
      sousTitre: etape ? Math.round(bloc.getBoundingClientRect().top
                                    - etape.getBoundingClientRect().bottom) : -1,
      tete: { dit: tete.innerText, ...boite(tete), encre: cs(tete).color },
    };
    tete.click();
    await poser();
    t.depliees = vues();
    t.phrases = lignes.map(l => { const p = l.querySelector(".bloc-phrase");
      return { entiere: entiere(p), encre: cs(p).color, ...boite(p) }; });
    t.boutons = lignes.map(l => boite(l.querySelector("button")));
    t.agent = { dedans: bloc.contains(agent), ...boite(agent) };
    lignes[3].querySelector("button").click();
    await poser();
    t.detail = [...lignes[3].querySelectorAll(".bloc-detail pre")].map(boite);
    t.fond = cs(document.body).backgroundColor;
    t.page = document.documentElement.scrollWidth;
    // On remonte lire autre chose : la tache suit, contre la barre de saisie.
    const z = document.getElementById("cogite-tache");
    window.scrollTo(0, 0); window.dispatchEvent(new Event("scroll"));
    const cogitCache = zoneCogite.hidden;
    zoneCogite.hidden = false;
    majMesureCogitation();
    await poser();
    t.bandeauAuRepos = z.hidden;
    t.pastille = Math.round(zoneCogite.getBoundingClientRect().height);
    zoneCogite.click();
    await poser();
    t.bandeau = { cache: z.hidden, dit: z.innerText, entiere: z.scrollWidth <= z.clientWidth + 1,
                  hautVue: innerHeight, ...boite(z) };
    window.scrollTo(0, document.body.scrollHeight); window.dispatchEvent(new Event("scroll"));
    await poser();
    t.bandeauEnBas = z.hidden;
    // Une page qu'on regarde sans rien ecrire : la reserve posee par la saisie n'y est pas.
    const reserve = flux.style.paddingBottom;
    flux.style.paddingBottom = "";
    window.scrollTo(0, document.body.scrollHeight);
    await poser();
    t.sousPastille = Math.round(zoneCogite.getBoundingClientRect().top - boite(bloc).haut - boite(bloc).h);
    flux.style.paddingBottom = reserve;
    zoneCogite.hidden = cogitCache;
    releve.taches = t;
  }

  // --- vingt taches mises a la suite pendant une pause de quota ------------------------
  {
    const dit = "Reprends le panneau des quotas et verifie qu il tient sur le telephone. ".repeat(3);
    file = Array.from({ length: 20 }, () => ({ texte: dit, images: 0 }));
    fileBlocage = "quota plein — la tâche en pause reprend à 18 h 42, la file part après";
    majFile();
    await poser();
    const z = document.getElementById("file"), Z = z.getBoundingClientRect();
    const b = z.querySelector(".bloque"), B = b.getBoundingClientRect();
    const btns = [...z.querySelectorAll("button")].map(x => x.getBoundingClientRect());
    const c = document.getElementById("envoyer").getBoundingClientRect();
    releve.pileSuite = { h: Math.round(Z.height), vue: innerHeight, defile: z.scrollHeight > z.clientHeight,
      dansLargeur: z.scrollWidth <= z.clientWidth + 1 && Z.right <= innerWidth,
      motifVu: B.top >= Z.top && B.bottom <= Z.bottom, px: parseFloat(cs(b).fontSize),
      bouton: Math.round(Math.min(...btns.map(x => x.height))),
      envoyerVu: c.bottom <= innerHeight && c.height > 0 };
    file = []; fileBlocage = ""; majFile();
    await poser();
  }

  // --- l en-tete repliee : ce qui survit au defilement ------------------------------
  // Sur telephone, la classe compact arrive des 160 px de defilement, c est-a-dire des
  // qu on entre dans une conversation. Tout ce qu elle emporte est, en pratique, absent.
  {
    const hd = document.querySelector("header");
    // Dans une page servie, l etiquette est posee au demarrage par chargerProps(). Ici il n y
    // a pas de serveur, donc pas de /propositions.json : le bouton resterait VIDE, et on
    // mesurerait 22x6 px d un creux de 4 px de padding au lieu du bouton qu on voit.
    if (typeof majPastilleProps === "function") majPastilleProps();
    // Meme raison pour la version en service : sans pouls, elle serait vide. On lui donne
    // l etat qu un pouls apporte, sinon on mesure un bouton sans texte.
    if (typeof majDeploiement === "function") {
      majDeploiement({ version: "0.45.1", version_disque: "0.45.1", commit: "abc12345",
                       depuis: Date.now() / 1000 - 5400, retard: 0, a_jour: true });
    }
    const repliAvant = __replie, suivaitAvant = suivre, docPlein = document.documentElement.scrollHeight;
    __replie = true; suivre = true; poserEntete();
    await poser();
    const bp = document.getElementById("props");
    const rp = bp ? bp.getBoundingClientRect() : null;
    const cs = bp ? getComputedStyle(bp) : null;
    const bd = document.getElementById("deploie");
    const rd = bd ? bd.getBoundingClientRect() : null;
    const csd = bd ? getComputedStyle(bd) : null;
    const num = bd ? bd.querySelector(".num") : null;
    const qd = bd ? bd.querySelector(".quand") : null;
    const visible = el => {
      if (!el) return false;
      const s = getComputedStyle(el);
      const r = el.getBoundingClientRect();
      return s.display !== "none" && s.visibility !== "hidden"
             && Number(s.opacity) > 0 && r.width > 0 && r.height > 0;
    };
    releve.replie = {
      // La version en service, telle qu on peut la LIRE une fois l en-tete repliee :
      // c est le seul etat dans lequel on la regarde vraiment.
      deploie: rd ? {
        w: Math.round(rd.width), h: Math.round(rd.height),
        opacite: csd ? Number(csd.opacity) : 0,
        sousLentete: Math.round(hd.getBoundingClientRect().bottom - rd.bottom),
        dansLecran: Math.ceil(rd.right) <= document.body.clientWidth + 1,
        bordD: Math.round(document.body.clientWidth - rd.right),
        num: num && visible(num) ? (num.textContent || "").trim() : "",
        numPx: num ? parseFloat(getComputedStyle(num).fontSize) : 0,
        quand: qd && visible(qd) ? (qd.textContent || "").trim() : "",
        quandPx: qd ? parseFloat(getComputedStyle(qd).fontSize) : 0,
      } : null,
      props: rp ? { w: Math.round(rp.width), h: Math.round(rp.height) } : null,
      clic: cs ? cs.pointerEvents : "absent",
      opacite: cs ? Number(cs.opacity) : 0,
      sousLentete: rp ? Math.round(hd.getBoundingClientRect().bottom - rp.bottom) : -999,
    };
    // --- et le panneau que la pastille ouvre, dans son cas le plus long --------------
    // Il ne s ouvre qu au doigt : mesure sur une page au repos, il serait vide et
    // l assertion ne protegerait rien. On le remplit de l etat qui a le plus a dire —
    // du code ecrit depuis, donc une ligne de plus et le bouton de mise a jour.
    const pv = document.getElementById("choix-deploie");
    // Enveloppe : une exception ici ne produisait AUCUN releve, et le test ne disait que
    // « la sonde n a rien releve, le script de la page a casse au chargement » — faux, et
    // il envoie chercher le bug dans la page au lieu du banc. Mesure du 1er decembre
    // 2026 : « lignesDe is not defined » a coute deux passages de Chrome a trouver.
    try {
    if (pv && typeof majDeploiement === "function") {
      majDeploiement({ version: "1.45.2", version_disque: "1.46.0", commit: "abc12345",
                       depuis: Date.now() / 1000 - 9000, retard: 4, a_jour: false });
      pv.hidden = false;
      if (typeof dessinerDeploiement === "function") dessinerDeploiement();
      await poser();
      const rv = pv.getBoundingClientRect();
      const maj = [...pv.children].filter(c => c.className === "maj")[0] || null;
      // selectNodeContents ne RETOURNE rien : c est le Range qu on interroge ensuite.
      let majL = 0;
      if (maj) { const rg = document.createRange(); rg.selectNodeContents(maj);
                 majL = rg.getClientRects().length; }
      const rm = maj ? maj.getBoundingClientRect() : null;
      releve.replie.panVersion = {
        w: Math.round(rv.width), h: Math.round(rv.height),
        px: parseFloat(getComputedStyle(pv).fontSize),
        deborde: Math.max(0, Math.ceil(rv.right) - document.body.clientWidth)
               + Math.max(0, -Math.floor(rv.left)),
        majH: rm ? Math.round(rm.height) : 0,
        majPx: maj ? parseFloat(getComputedStyle(maj).fontSize) : 0,
        majLignes: majL,
        texte: (pv.textContent || "").replace(/\s+/g, " ").trim(),
      };
      pv.hidden = true;
      majDeploiement({ version: "1.45.2", version_disque: "1.45.2", commit: "abc12345",
                       depuis: Date.now() / 1000 - 5400, retard: 0, a_jour: true });
      await poser();
    }
    } catch (e) { releve.replie.panVersion = { err: String(e && e.message || e) }; }
    // --- l interrupteur de la reprise automatique, dans son cas le plus long ----------
    try {
      const br = document.getElementById("reprise"), pr = document.getElementById("choix-reprise");
      repriseAuto = { active: false, ici: false, generale: false };
      majReprise();
      if (pr.hidden) br.onclick({ stopPropagation() {} });
      // Le panneau eclot a 97 % de sa taille : mesure en route, 44 px en font 43.
      pr.style.animation = "none";
      await poser();
      const b = br.getBoundingClientRect(), p = pr.getBoundingClientRect();
      const i = pr.querySelector(".inter").getBoundingClientRect();
      const rail = pr.querySelector(".rail").getBoundingClientRect();
      releve.replie.reprise = {
        w: Math.round(b.width), h: Math.round(b.height), pw: Math.round(p.width),
        px: Math.min(...[...pr.querySelectorAll("div,.lib")].map(
          x => parseFloat(getComputedStyle(x).fontSize))),
        deborde: Math.max(0, Math.ceil(p.right) - document.body.clientWidth)
               + Math.max(0, -Math.floor(p.left)) + Math.max(0, Math.ceil(rail.right - p.right)),
        interH: Math.round(i.height),
      };
      pr.hidden = true;
      repriseAuto = { active: true, ici: true, generale: true };
      majReprise();
      await poser();
    } catch (e) { releve.replie.reprise = { err: String(e && e.message || e) }; }
    // Ce que l en-tete prend vraiment, le jour ou la version a du retard : c est l etat ou la
    // fleche de retour gardait une ligne pour elle seule.
    majDeploiement({ version: "1.62.0", version_disque: "1.62.1", commit: "abc12345",
                     depuis: Date.now() / 1000 - 9000, retard: 2, a_jour: false });
    const ou = document.getElementById("ou"), avantOu = [ou.textContent, ou.hidden];
    ou.textContent = "nouvelle conversation"; ou.hidden = false;
    await new Promise(r => setTimeout(r, 300));
    const h = () => Math.round(hd.getBoundingClientRect().height);
    const doc = () => document.documentElement.scrollHeight;
    const l = releve.lecture = { bas: h(), docAvant: doc() };
    suivre = false; poserEntete();
    l.haut = h(); l.docApres = doc();
    l.retour = Math.round(document.getElementById("retour").getBoundingClientRect().height);
    l.titre = [ou.clientWidth, ou.scrollWidth];
    l.bordD = Math.round(document.body.clientWidth - bd.getBoundingClientRect().right);
    suivre = true; poserEntete();
    l.revenu = h(); l.docFin = doc(); l.docPlein = docPlein;
    __replie = repliAvant; suivre = suivaitAvant;
    [ou.textContent, ou.hidden] = avantOu;
    majDeploiement({ version: "1.45.2", version_disque: "1.45.2", commit: "abc12345",
                     depuis: Date.now() / 1000 - 5400, retard: 0, a_jour: true });
    poserEntete();
    await poser();
  }

  // --- le panneau des choses en attente, OUVERT, sur un vrai telephone ---------------
  // Jamais mesure : il ne s ouvre qu au doigt, donc jamais dans une page au repos. C est
  // ainsi qu une question longue et son contexte ont pu s y tasser en colonnes de deux mots
  // — « tout est sur deux lignes au lieu d avoir un truc lisible sur telephone ».
  {
    const pan = document.getElementById("choix-prop");
    props = [{
      cle: "q1", genre: "question", projet: "home-sweet-home",
      quand: Date.now() / 1000 - 3600,
      texte: "Tu veux que je branche le pont vers Sante maintenant, ou que je finisse "
        + "d abord la veille des capteurs de presence du salon ?",
      contexte: "Le pont vers Sante lit deja les pas du telephone, mais rien ne les ecrit "
        + "cote maison : la carte reste vide tant qu un capteur ne pousse pas la valeur. "
        + "La veille des capteurs, elle, est ecrite mais jamais branchee — elle tournerait "
        + "des ce soir si on lui donnait son creneau.",
    }, {
      cle: "p1", projet: "home-sweet-home", quand: Date.now() / 1000 - 7200,
      genre: "fonctionnalite",
      texte: "Poser une prise Zigbee en amont de la lampe du couloir.",
      // Les deux phrases ajoutees en 1.46.0, dans leur cas le plus long : ce sont elles
      // qui poussent les boutons vers le bas, et sur un telephone ce qui passe sous la
      // ligne de flottaison n est pas presse.
      pourquoi: "la lampe du couloir ne repond plus a la commande depuis la passerelle, "
        + "et rien ne dit si c est l ampoule ou le pont qui ne suit plus.",
      effet: "la lampe s allume et s eteint depuis le telephone, et on sait laquelle des "
        + "deux pieces etait en cause.",
    }];
    propsFaites = [{ cle: "f1", etat: "ecartee", projet: "home-sweet-home",
                     texte: "Colorer les propositions du flux.",
                     quand: Date.now() / 1000 - 90000 }];
    if (typeof majPastilleProps === "function") majPastilleProps();
    if (typeof ctxOuverts !== "undefined") ctxOuverts.add("q1");
    pan.hidden = false;
    dessinerProps();
    if (typeof placerPanneau === "function") placerPanneau(pan);
    await poser();
    const rp = pan.getBoundingClientRect();
    const st = el => (el ? getComputedStyle(el) : null);
    const mesure = el => {
      const s = st(el);
      if (!s) return null;
      const b = el.getBoundingClientRect();
      return { px: parseFloat(s.fontSize), ligne: parseFloat(s.lineHeight),
               h: Math.round(b.height), w: Math.round(b.width),
               // Combien de lignes le texte occupe reellement : c est ca qui dit
               // « etouffe », pas la largeur du bloc.
               lignes: Math.round(b.height / (parseFloat(s.lineHeight) || 1)) };
    };
    // Combien de lignes le texte occupe VRAIMENT. h/line-height ne marche pas sur un
    // bouton : sa line-height vaut « normal », donc NaN, et la division rendait la
    // hauteur en pixels comme si c etaient des lignes.
    const lignesDe = el => {
      try {
        const g = document.createRange();
        g.selectNodeContents(el);
        return g.getClientRects().length || 1;
      } catch (e) { return 1; }
    };
    const actes = [...pan.querySelectorAll(".actes button")];
    releve.panneau = {
      w: Math.round(rp.width), h: Math.round(rp.height),
      page: document.body.clientWidth, vue: innerHeight,
      // Un panneau qui sort de l ecran par la gauche ou par la droite : les deux arrivent,
      // selon le bord sur lequel il s ancre.
      deborde: Math.max(0, Math.ceil(rp.right) - document.body.clientWidth)
             + Math.max(0, -Math.floor(rp.left)),
      quoi: mesure(pan.querySelector(".quoi")),
      ctx: mesure(pan.querySelector(".ctx")),
      meta: mesure(pan.querySelector(".meta")),
      // La fiche : la pastille du genre, puis les deux phrases. Jamais mesurees — elles
      // n existent que dans un panneau ouvert, sur une ligne qui a ete triee.
      g: mesure(pan.querySelector(".g")),
      pq: mesure(pan.querySelector(".pq")),
      ef: mesure(pan.querySelector(".ef")),
      genres: [...pan.querySelectorAll(".g")].map(x => (x.textContent || "").trim()),
      actes: actes.map(x => {
        const b = x.getBoundingClientRect();
        return { w: Math.round(b.width), h: Math.round(b.height),
                 // Le libelle tient-il sur UNE ligne dans le bouton qu on lui donne ?
                 lignes: lignesDe(x),
                 coupe: x.scrollWidth > Math.ceil(x.clientWidth) + 1,
                 mot: (x.textContent || "").trim() };
      }),
    };
    pan.hidden = true;
    props = []; propsFaites = [];
    if (typeof ctxOuverts !== "undefined") ctxOuverts.clear();
    if (typeof majPastilleProps === "function") majPastilleProps();
    await poser();
  }

  // --- le workflow qui tourne, panneau OUVERT et REMPLI -----------------------------------
  // Un panneau ferme ne mesure rien : l assertion passe sur du vide et ne protege personne.
  // Celui-la ne s ouvre qu au doigt, et c est precisement celui qu on vient lire quand on se
  // demande ce qui se passe. On l ouvre donc, avec un workflow de six agents et le sommaire
  // long qu un vrai workflow produit.
  {
    const zf = document.getElementById("fond-detail");
    if (zf && typeof tachesFond !== "undefined") {
      const t0 = Date.now() / 1000;
      const agent = (nom, phase, etat, dep, n, fait) =>
        ({ id: nom, nom, phase, etat, depuis: t0 - dep, combien: n, fait });
      tachesFond = [{
        id: "wf1", nom: "Workflow", depuis: t0 - 740,
        cible: "Revue du dernier commit en six angles, chaque trouvaille verifiee "
             + "par un agent qui ne connait pas celui qui l a trouvee",
        agents: [
          agent("review:bugs", "Review", "fini", 740, 48,
                "Bash · lancer la suite complete et garder la sortie"),
          agent("review:perf", "Review", "fini", 738, 31, "Read · tableau.py"),
          agent("review:secu", "Review", "échoué", 735, 4, "Grep · token dans voix"),
          agent("verify:tableau.py", "Verify", "en cours", 320, 17,
                "Bash · relire la ligne 1004 et ses alentours dans voix/tableau.py"),
          agent("verify:worker.py", "Verify", "en cours", 300, 9, "Read · worker.py"),
          agent("verify:index.html", "Verify", "en cours", 12, 0, ""),
        ],
      }];
      fondOuvert = true;
      majActivite();
      await poser();
      const bf = zf.getBoundingClientRect();
      const m = el => {
        if (!el) return null;
        const s = getComputedStyle(el), b = el.getBoundingClientRect();
        return { px: parseFloat(s.fontSize), h: Math.round(b.height),
                 w: Math.round(b.width),
                 lignes: Math.round(b.height / (parseFloat(s.lineHeight) || 1)) };
      };
      releve.fond = {
        affiche: !zf.hidden, w: Math.round(bf.width), h: Math.round(bf.height),
        page: document.body.clientWidth, vue: innerHeight,
        deborde: Math.max(0, Math.ceil(bf.right) - document.body.clientWidth)
               + Math.max(0, -Math.floor(bf.left)),
        nom: m(zf.querySelector(".tache > b")),
        cible: m(zf.querySelector(".cible")),
        compte: m(zf.querySelector(".compte")),
        // La barre d avancement : elle doit avoir une LARGEUR, sinon elle ne dit rien.
        barre: m(zf.querySelector(".avance")),
        plein: m(zf.querySelector(".avance i")),
        phase: (zf.querySelector(".compte .phase") || {}).textContent || "",
        resume: (zf.querySelector(".compte") || {}).textContent || "",
        // Chaque agent : son nom, et ce qu il fait. Les deux doivent se lire dans la main.
        agents: [...zf.querySelectorAll("li")].map(li => {
          const b2 = li.querySelector("b"), f = li.querySelector(".fait");
          return { nom: m(b2), fait: m(f), mot: (b2 ? b2.textContent : "").trim(),
                   // Un texte coupe par ellipse n est pas un echec — c est le choix —,
                   // mais il ne doit jamais etre coupe a deux mots.
                   faitLarge: f ? Math.round(f.getBoundingClientRect().width) : 0 };
        }),
        pastille: m(document.querySelector("#activite .act.fond")),
      };
      // Ou il EST dans la page, et pas seulement de quoi il a l air. C est tout l objet du
      // correctif du 7 decembre : pose sous l en-tete, il vivait en haut du document, donc
      // hors de l ecran des qu on lisait le dernier message — c est-a-dire toujours.
      // On se place donc la ou l on vit, tout en bas, et on verifie qu il s y voit en entier.
      const zflux = document.getElementById("flux");
      const avant = scrollY;
      window.scrollTo(0, document.body.scrollHeight);
      await poser();
      const bf2 = zf.getBoundingClientRect();
      const bsaisie = document.getElementById("saisie-barre");
      const hb = bsaisie ? bsaisie.getBoundingClientRect().top : innerHeight;
      releve.fond.apresFlux = !!(zflux
        && (zflux.compareDocumentPosition(zf) & Node.DOCUMENT_POSITION_FOLLOWING));
      // Negatif ou nul : le panneau finit AU-DESSUS de la barre de saisie, donc rien de lui
      // n est couvert a l endroit meme ou l on arrive.
      releve.fond.couvert = Math.round(bf2.bottom - hb);
      releve.fond.hautVisible = Math.round(bf2.top);
      window.scrollTo(0, avant);
      await poser();
      tachesFond = []; fondOuvert = false;
      majActivite();
      await poser();
    }
  }

  // La surbrillance des reglages REMPLACE une ligne du flux : si elle ne se voit pas, ou si
  // elle pousse l'en-tete sur un rang de plus a 390 px, elle n'a rien remplace du tout. On
  // passe donc par « recevoir », comme le serveur, et on mesure avant / pendant / apres.
  {
    // Transitions neutralisees le temps de la mesure. La feuille de style fait fondre
    // « color » et « border-color » en 120 ms sur TOUS les controles ; une transition en vol bat
    // meme une declaration « !important », donc sans ce gel on photographie la couleur de
    // DEPART et la surbrillance passe pour absente. Deux heures perdues dessus : la regle
    // CSS etait juste, c'est la mesure qui mentait.
    const gel = document.createElement("style");
    gel.textContent = "*{transition:none !important;animation:none !important}";
    document.head.appendChild(gel);
    const sm = document.getElementById("modele"), se = document.getElementById("effort");
    const avantH = document.querySelector("header").offsetHeight;
    const avantC = getComputedStyle(sm).color;
    const avantLignes = document.querySelector("main").children.length;
    recevoir({ n: 900001, genre: "modele", cle: "sonnet", temporaire: false,
               libelle: "Sonnet 5 — équilibré", h: "12:00:00" });
    recevoir({ n: 900002, genre: "effort", cle: "max", h: "12:00:00",
               libelle: "maximum — le plus fouillé, le plus lent" });
    await poser();
    releve.reglages = {
      classeM: sm.className, classeE: se.className,
      couleurM: getComputedStyle(sm).color, couleurAvant: avantC,
      pxM: parseFloat(getComputedStyle(sm).fontSize),
      boiteM: b("#modele"), boiteE: b("#effort"),
      enteteAvant: avantH, enteteApres: document.querySelector("header").offsetHeight,
      titreM: sm.title, titreE: se.title,
      // La ligne est posee mais masquee : c'est tout l'objet du changement. L'effort, lui,
      // reste visible — une bascule automatique dit POURQUOI elle a lieu, et ca se lit.
      lignesEnPlus: document.querySelector("main").children.length - avantLignes,
      modeleAffiche: [...document.querySelectorAll("main > .g-modele")]
        .filter(el => getComputedStyle(el).display !== "none").length,
      effortAffiche: [...document.querySelectorAll("main > .g-effort")]
        .filter(el => getComputedStyle(el).display !== "none").length,
    };
    recevoir({ n: 900003, genre: "modele", cle: "opus", temporaire: false,
               libelle: "Opus 5 — le plus capable", h: "12:00:00" });
    recevoir({ n: 900004, genre: "effort", cle: "xhigh", h: "12:00:00",
               libelle: "très élevé — défaut" });
    await poser();
    releve.reglages.eteintM = sm.className;
    releve.reglages.eteintE = se.className;
    // On rend la page telle qu'on l'a trouvee : tout ce qui se mesure apres (l'en-tete, la
    // barre de saisie, la hauteur de la page) se mesure sur une page au repos.
    for (const el of [...document.querySelectorAll("main > .g-modele, main > .g-effort")]) {
      el.remove();
    }
    gel.remove();
  }

  releve.entete = document.querySelector("header").offsetHeight;
  // Dicter et lire sont caches tant que le navigateur n'a pas dit qu'il savait enregistrer
  // ou parler. On les decouvre pour les mesurer : c'est l'etat dans lequel un telephone les
  // voit, donc le seul qui nous interesse ici.
  for (const id of ["dicter-ici", "lire-ici"]) {
    const el = document.getElementById(id);
    if (el) el.hidden = false;
  }
  releve.entete = document.querySelector("header").offsetHeight;
  // Le bandeau de lecture ne se montre QUE pendant une lecture, donc jamais dans une page
  // au repos — c'est ainsi qu'il a pu rester six boutons serrés sur une rangée sans que
  // personne le mesure. On le met dans l'état où un téléphone le voit : une lecture d'ici,
  // par Azure, celle qui ouvre tout (rail, flèches, vitesse).
  lectureLocale = true; lectureParAzure = true;
  majBarreLecture();
  releve.boites = { barre: b("#saisie-barre"), cogit: b("#cogitation"),
                    modele: b("#modele"), effort: b("#effort"), direct: b(".zone-direct"),
                    microBas: b("#micro-bas"), champBoite: b("#saisie"),
                    depart: b("#depart"), envoi: b("#envoyer"), forme: b("#composer"),
                    travail: b("#travail"), dicter: b("#dicter-ici"), lire: b("#lire-ici"),
                    joindre: b("#joindre"),
                    lecBarre: b("#lecture-barre"), lecRail: b("#lecture-jauge"),
                    lecTemps: b("#lecture-temps"), lecCmds: b("#lecture-cmds"),
                    lecRecul: b("#lec-recul"), lecPause: b("#lec-pause"),
                    lecAvance: b("#lec-avance"), lecVitesse: b("#lec-vitesse"),
                    lecCouper: b("#lec-couper"),
                    // Les deux barres de la pause, peintes : c'est le trait de 2,6 px qui
                    // les grossit, donc seule la mesure a l'ecran dit ce qu'on voit.
                    pauseG: b("#lec-pause .si-pause rect:nth-of-type(1)"),
                    pauseD: b("#lec-pause .si-pause rect:nth-of-type(2)"),
                    convs: b("#convs") };
  releve.vue = { w: innerWidth, h: innerHeight };
  const pre = document.createElement("pre");
  pre.id = "releve";
  pre.textContent = JSON.stringify(releve);
  document.body.appendChild(pre);
  if (parent !== window) parent.postMessage(pre.textContent, "*");
}, 500);
</script>`;

// L'appel de niveau superieur, pas ceux imbriques dans reconnecter() ou le setTimeout :
// remplacer le premier venu injectait le code la ou il ne s'executait jamais.
const html = page.replace(/^brancher\(\);$/m,
  // recevoir() est le point d'entree reel du serveur : passer par ajouter() sauterait
  // tout le routage, et c'est ainsi qu'un apercu montrait des selecteurs vides.
  `const __l = ${JSON.stringify(LISTES)};\n__l.forEach(recevoir);\n`
  + `const __e = ${JSON.stringify(EVENEMENTS)};\n__e.forEach(recevoir);\n`
  + `zoneMot.textContent = "Emberlificotage"; zoneCogite.hidden = false;\n`
  + `window.scrollTo(0, 0);`)
  // La page servie par le tableau de bord porte une fleche de retour ; sans elle on mesurait
  // un en-tete que personne n'a sous les yeux.
  .replace("<!--RETOUR-->", '<a id="retour" href="/">&#8592;</a>')
  // Ici on mesure ou les choses ARRIVENT, et en temps virtuel une animation n'avance pas. Le
  // trajet se mesure en temps reel, dans test_mouvement_navigateur.py.
  .replace("<head>", "<head><script>Element.prototype.animate = undefined;</script>") + SONDE;
if (!html.includes("animate = undefined;</script>")) {
  console.error("  ECHEC la page n'a plus de <head> ou couper les animations");
  process.exit(1);
}

if (!html.includes("__l.forEach")) {
  console.error("  ECHEC l'injection n'a pas trouve l'appel de niveau superieur a brancher()");
  process.exit(1);
}

const dossier = fs.mkdtempSync(path.join(os.tmpdir(), "rendu-"));
const fichier = path.join(dossier, "page.html");
fs.writeFileSync(fichier, html);

// Chrome refuse une fenêtre de moins de 500 px : jusqu'au 27 décembre 2026, « 390 px » en
// mesurait 500, et un débordement propre au téléphone passait. Un cadre, lui, a la largeur
// qu'on lui donne, et les règles `@media` de la page suivent la sienne.
const cadre = path.join(dossier, "cadre.html");
fs.writeFileSync(cadre, `<!doctype html><body style="margin:0"><script>
addEventListener("message", (e) => {
  const pre = document.createElement("pre");
  pre.id = "releve"; pre.textContent = e.data; document.body.appendChild(pre);
});
const f = document.createElement("iframe");
const [l, h] = location.hash.slice(1).split(",");
f.style.cssText = "border:0;width:" + l + "px;height:" + h + "px";
f.src = "page.html"; document.body.appendChild(f);
</script></body>`);

function rendre(largeur, hauteur) {
  const etroit = largeur < 500;
  return execFileSync(chrome, [
    "--headless", "--disable-gpu", "--no-sandbox", "--virtual-time-budget=12000",
    `--window-size=${etroit ? 500 : largeur},${hauteur + (etroit ? 100 : 0)}`, "--dump-dom",
    "file://" + (etroit ? `${cadre}#${largeur},${hauteur}` : fichier),
  ], { encoding: "utf8", stdio: ["pipe", "pipe", "pipe"], maxBuffer: 40 * 1024 * 1024 });
}

function lire(dom, ou) {
  const brut = /<pre id="releve">([\s\S]*?)<\/pre>/.exec(dom);
  if (!brut) {
    require("fs").writeFileSync("/tmp/rendu-dom-" + ou + ".html", dom);
    console.error("  ECHEC la sonde n'a rien releve (" + ou
                  + ") : le script de la page a casse au chargement");
    process.exit(1);
  }
  return JSON.parse(brut[1].replace(/&quot;/g, '"').replace(/&amp;/g, "&")
                           .replace(/&lt;/g, "<").replace(/&gt;/g, ">"));
}

let dom, domTel;
try {
  dom = rendre(1280, 900);
  // Et la MEME page a la largeur ou elle sert vraiment. Tout ce qui decide de l allure sur
  // un telephone vit sous `@media (max-width: 760px)` : mesure a 1280 px, ce bloc n est tout
  // simplement pas applique. Une suite entierement verte ne disait donc rien du seul ecran
  // sur lequel cette page est lue — et c est ainsi qu un bouton replie a `max-height:0` a pu
  // rester invisible pendant deux versions sans qu une seule mesure s en apercoive.
  domTel = rendre(390, 844);
} catch (e) {
  console.log("  Chrome n'a pas rendu la page — test ignore (" + (e.message || "").slice(0, 60) + ")");
  process.exit(0);
}

const r = lire(dom, "large");
const rt = lire(domTel, "telephone");

// --- les affirmations -------------------------------------------------------------------
let ok = true;
const dire = (bon, texte) => { ok = ok && bon; console.log(`  ${bon ? "OK  " : "ECHEC"} ${texte}`); };

console.log("=== mise en page, mesuree dans Chrome ===");
// Un message vert doit TOUJOURS pouvoir être écouté, qu'il arrive en un morceau ou en dix.
const [enMorceaux, dUnSeulBloc] = r.messages || [];
if (enMorceaux && dUnSeulBloc) {
  dire(enMorceaux.bouton === "écouter",
       `une réponse arrivée en trois morceaux garde son bouton (${enMorceaux.bouton || "AUCUN"})`);
  dire(enMorceaux.texte === "Le bouton est de retour. Le texte reste entier. Et rien ne s'y recolle.",
       `et son texte entier : ${JSON.stringify(enMorceaux.texte)}`);
  dire(!/écouter/.test(enMorceaux.texte),
       "sans que le libellé du bouton s'y soit recollé");
  dire(dUnSeulBloc.bouton === "écouter",
       `une réponse d'un seul morceau en a un aussi (${dUnSeulBloc.bouton || "AUCUN"})`);
}

dire(r.entete > 30, `l'en-tête est rendu (${r.entete} px)`);
dire(r.lignes.length >= EVENEMENTS.length,
     `${r.lignes.length} lignes rendues, au moins les ${EVENEMENTS.length} du jeu d'essai`);

const avecCorps = r.lignes.filter(l => l.corpsLargeur >= 0 && l.visible);
const pire = avecCorps.reduce((a, b) => (b.corpsLargeur < a.corpsLargeur ? b : a));
dire(pire.corpsLargeur > 400,
     `la colonne de texte est large partout — la plus étroite : ${pire.corpsLargeur} px `
     + `(${pire.genre}${pire.passe ? ", passée" : ""})`);

// Le plafond est passe de 300 a 560 le 22 novembre 2026, et pas parce qu'une ligne a
// grossi toute seule : le texte qu'on lit est desormais BORNE par la mesure (72 caracteres),
// donc le meme paragraphe occupe une fois et demie plus de lignes sur un ecran large. C'est
// l'effet recherche. Le plafond continue de servir a ce pour quoi il a ete pose : attraper
// une ligne qui avale l'ecran — un bloc de code qui ne se replie pas, une image sans taille.
const haute = r.lignes.reduce((a, b) => (b.hauteur > a.hauteur ? b : a));
dire(haute.hauteur < 560,
     `aucune ligne n'avale l'écran — la plus haute : ${haute.hauteur} px (${haute.genre})`);

// La reponse ECRITE est mise en forme, et elle tient dans la colonne. Un `pre` ne se replie
// pas tout seul : sans `overflow-x` sur lui, une ligne de commande un peu longue elargit la
// page entiere, et sur un telephone la moitie du texte passe derriere un defilement lateral
// qu'on ne pense pas a chercher.
const ecrit = r.lignes.find(l => l.genre === "texte");
dire(!!ecrit && /STRONG/.test(ecrit.balises) && /UL/.test(ecrit.balises)
     && /PRE/.test(ecrit.balises) && /H4/.test(ecrit.balises),
     `la réponse écrite porte sa mise en forme (${ecrit ? ecrit.balises : "ligne absente"})`);
dire(!!ecrit && ecrit.largeurMax <= r.page.largeur,
     `et rien n'en déborde : ${ecrit ? ecrit.largeurMax : "?"} px pour une page de `
     + `${r.page.largeur} px`);

// ── La grammaire du flux : une conversation, pas un journal ────────────────────────────
// C'etait « la grille garde ses quatre colonnes » — heure, genre, pastille, texte — et ce
// test protegeait donc exactement la forme dont on voulait sortir : celle d'un fichier de
// log, ou un appel de grep et une reponse de six paragraphes pesaient pareil. Ce qu'on tient
// desormais, c'est ce qui rend une conversation lisible.
const lToi = r.lignes.find(l => l.genre === "toi" && l.visible);
const lTexte = r.lignes.find(l => l.genre === "texte" && l.visible);

// 1. Le message prend toute la largeur de sa ligne : son en-tete est AU-DESSUS, pas a cote.
dire(!!lToi && lToi.corpsLargeur > lToi.largeur * 0.82,
     `le message occupe toute sa ligne (${lToi ? lToi.corpsLargeur : "?"} px `
     + `sur ${lToi ? lToi.largeur : "?"} px)`);

// 2. Mais pas plus que la mesure. Sans borne, la page large etalait une reponse sur plus de
//    mille pixels, soit ~140 caracteres par ligne : au retour a la ligne, l'oeil ne retrouve
//    plus le debut de la suivante. L'optimum connu est 60-75 caracteres.
dire(!!lTexte && lTexte.corpsLargeur > 380 && lTexte.corpsLargeur < 780,
     `et le texte qu'on lit reste dans la mesure : ${lTexte ? lTexte.corpsLargeur : "?"} px `
     + `sur une page de ${r.page.largeur} px`);

// 3. Le nom de qui parle ne crie plus. Les CAPITALES donnaient au mot « VOIX » deux fois le
//    poids de la phrase en dessous, qui est ce qu'on vient lire.
dire(r.lignes.every(l => l.badgeCasse !== "uppercase" || l.genre === "reprise"),
     "le nom de qui parle s'écrit en minuscules, comme un nom");

// 4. Le TEXTE n'est plus teinte par locuteur. Trois cents mots en vert pastel se lisent mal,
//    et la couleur n'apprend rien que le nom juste au-dessus ne dise deja.
const dits = r.lignes.filter(l => ["toi", "voix", "texte"].includes(l.genre) && l.visible);
dire(dits.length >= 2 && new Set(dits.map(l => l.corpsCouleur)).size === 1,
     `ce qui se dit partage une seule couleur de lecture (${dits[0]?.corpsCouleur})`);

// 5. La machinerie, elle, reste une ligne de journal : nom, pastille et texte cote a cote.
const lOutil = r.lignes.find(l => l.genre === "outil" && l.visible);
dire(!!lOutil && lOutil.hauteur < 46,
     `une action courte tient sur une ligne (${lOutil ? lOutil.hauteur : "?"} px)`);

// 6. Le bloc de code : un cadre qui tient dans la colonne, et un bouton qui repond.
const bc = r.code;
dire(!!bc, "la réponse écrite rend bien son bloc de code dans un cadre à lui");
dire(!!bc && bc.langue === "bash",
     `le cadre dit la langue du bloc (« ${bc ? bc.langue : "?"} ») : on sait ce qu'on copie`);
dire(!!bc && bc.deborde <= 1,
     `et il ne déborde pas de la colonne (${bc ? bc.deborde : "?"} px de débord) — un débord `
     + "latéral cache la moitié du texte sur un téléphone");
dire(!!bc && bc.boutonHauteur >= 30,
     `« copier » est une cible qu'un pouce atteint sans viser (${bc ? bc.boutonHauteur : "?"} px)`);
dire(!!bc && bc.avant === "copier" && bc.apres !== "copier",
     `cliquer le dit (« ${bc ? bc.avant : "?"} » → « ${bc ? bc.apres : "?"} ») : l'écouteur est `
     + "délégué au flux, donc un sélecteur faux le rendrait muet sans bruit");
dire(!!bc && typeof bc.copie === "string" && bc.copie.startsWith("git log --oneline"),
     "et c'est le CONTENU du bloc qui part au presse-papier, pas le libellé de la barre");

// Le passe n'est PAS grise : c'est la meme conversation, on la reprend. Un affaiblissement
// visuel donnait l'impression de lire une archive alors qu'on relit son propre travail.
const passees = r.lignes.filter(l => l.passe);
dire(passees.length > 0 && passees.every(l => l.opacite === 1),
     `les lignes rejouées ont la même intensité que le direct (opacité ${passees[0]?.opacite})`);

// le champ ne montre pas de barre de defilement quand il n'en a pas besoin
dire(r.champ.debordement === "hidden",
     `le champ vide n'affiche aucune barre de défilement (overflow-y: ${r.champ.debordement})`);

dire(r.page.hauteur < 6000, `la page garde une hauteur saine (${r.page.hauteur} px)`);

// --- ergonomie : ce qui se degrade sans qu'on s'en apercoive -----------------------------
dire(r.champ.souffleBas >= 12,
     `le champ respire sous lui : ${r.champ.souffleBas} px jusqu'au bas de l'écran`);

// Mesure du 30 novembre 2026, au large : 124 px, soit trois rangs — le titre et les
// controles ensemble, le direct dessous, la barre du bas en dernier. Le seuil tenait a
// 110 px tant que #deploie restait VIDE dans le test ; la page servie, elle, y a toujours
// ecrit sa version. Verifie en remettant tableau.py a HEAD : 124 px la aussi, des que la
// pastille porte son texte. On mesure donc ce qu'on voit, et le nombre monte d'autant.
dire(r.entete <= 130, `l'en-tête tient en trois rangs (${r.entete} px)`);
// Et sur l'ecran de reference, celui ou la hauteur de l'en-tete se paie en flux perdu :
// 244 px tant que la version vivait dans la zone du direct, 237 depuis qu'elle est montee
// au bord droit du rang du titre. Elle n'a donc rien coute — elle a rendu sept pixels.
// Le 27 decembre 2026, la mesure est passee de 500 px (le minimum de Chrome) a 390 vrais : le
// meme en-tete y fait 263 px, avant comme apres ce jour-la. Le seuil suit la mesure, pas la page.
{
  const l = rt.lecture;
  dire(l.bas <= 100, `au téléphone, l'en-tête replié tient en deux lignes (${l.bas} px)`);
  dire(l.haut <= 54 && l.retour >= 40,
       `quand je remonte lire, il n'en reste qu'une (${l.haut} px), la flèche se touche toujours`);
  dire(l.docAvant === l.docApres && l.docFin === l.docAvant
       && Math.abs(l.docPlein - l.docAvant) <= 1,
       `et le texte ne saute pas sous le doigt (${l.docPlein} → ${l.docAvant} → ${l.docApres} px)`);
  dire(l.revenu === l.bas, "en bas, arrêter, modèle et effort sont revenus");
  dire(l.titre[1] <= l.titre[0] + 1 && l.bordD >= 0,
       `le nom de la conversation se lit en entier (${l.titre.join(" / ")} px)`);
}
dire(rt.entete <= 264, `sur téléphone l'en-tête ne grossit pas (${rt.entete} px)`);

const bo = r.boites;
if (bo.modele && bo.effort) {
  dire(bo.modele.w < 140 && bo.effort.w < 140,
       `les sélecteurs restent compacts (modèle ${bo.modele.w} px, effort ${bo.effort.w} px)`);
}
if (bo.direct) {
  // Le seuil etait a 0.5 tant que le bouton des propositions disparaissait a zero. Devenu
  // permanent, il coute ~110 px a cette zone une fois pour toutes : mesure du 22 novembre
  // 2026, x=637 sur 1280, soit 49,8 %. Ce qu'on protege ne change pas — cette zone ne
  // deborde pas sur la moitie gauche, ou vivent le modele et l'effort.
  dire(bo.direct.l > r.vue.w * 0.45,
       `la zone « ce qui se passe » reste à droite (x=${bo.direct.l} sur ${r.vue.w})`);
}
// --- la conversation a deux cotes, et une seule bulle par reponse -----------------------
// Demande le 23 novembre 2026 : « moi je parle a droite, toi tu reponds a gauche » — et
// « j ai une premiere petite reponse puis la suite dans une autre reponse ».
if (r.cotes) {
  const c = r.cotes;
  dire(c.qD < c.qG,
       `ma question est posée à droite (${c.qG} px à gauche, ${c.qD} px à droite)`);
  dire(c.rG < c.rD,
       `et la réponse de Claude à gauche (${c.rG} px à gauche, ${c.rD} px à droite)`);
  dire(c.qW < c.fW * 0.75,
       `une question courte ne prend pas toute la largeur (${c.qW} px sur ${c.fW})`);
  dire(c.voixEnPlus === 0,
       `le débrief parlé ne s'ouvre pas une bulle à part (${c.voixEnPlus} ligne en plus)`);
  dire(/version dite/.test(c.parle),
       `il vit dans la réponse écrite, comme sa version audio : ${JSON.stringify(c.parle)}`);
  // 11 px gris sans fond, c'etait le geste principal du tour avec l'allure d'une mention
  // legale. On ne mesure pas la couleur, on mesure la CIBLE : un bouton qu'on rate deux fois
  // sur un telephone est un bouton qu'on n'utilise pas.
  dire(c.ecoute && c.ecoute.h >= 20 && c.ecoute.w >= 60,
       `« écouter » est une vraie cible (${c.ecoute ? c.ecoute.w + "x" + c.ecoute.h : "absent"} px)`);
}

if (bo.cogit && bo.barre) {
  dire(bo.cogit.b <= bo.barre.t + 1,
       `le bandeau de cogitation ne recouvre pas la barre (${bo.cogit.b} <= ${bo.barre.t})`);
}

// --- le micro du bas : atteignable sans viser -------------------------------------------
// 40 px est la cible confortable au pouce comme a la souris. Un bouton de 24 px se rate, et
// celui-la sert precisement dans un geste rapide : couper pour corriger, rouvrir pour dicter.
if (bo.microBas && bo.champBoite) {
  dire(bo.microBas.w >= 38 && bo.microBas.h >= 38,
       `le micro du bas est atteignable (${bo.microBas.w}x${bo.microBas.h} px)`);
  // Le champ est SEUL sur sa ligne, les boutons viennent dessous. C'est le point de la
  // barre a deux lignes : partage avec eux, le champ reculait a mesure qu'on ajoutait un
  // controle, et sur un ecran etroit les libelles finissaient par se chevaucher.
  dire(bo.microBas.t >= bo.champBoite.b - 1,
       `le micro est SOUS le champ, pas a cote (${bo.microBas.t} >= ${bo.champBoite.b})`);
  dire(bo.microBas.l <= bo.champBoite.l + 1,
       `et il ouvre la ligne, du cote ou va la main (${bo.microBas.l} vs ${bo.champBoite.l})`);
}
// --- la zone du pouce : mesuree, pas supposee ---------------------------------------------
// Un telephone se tient d'une main, et l'arc confortable du pouce est le coin bas-droit. Les
// deux gestes de CHAQUE tour — dicter, envoyer — doivent donc etre a droite, et dicter doit
// etre la plus grande cible de la barre : c'est celle qu'on cherche en premier, et la loi de
// Fitts dit que le temps pour l'atteindre depend de sa taille autant que de sa distance.
if (bo.dicter && bo.lire && bo.joindre && bo.envoi) {
  dire(bo.dicter.l > bo.joindre.l,
       `dicter est a DROITE de joindre (${bo.dicter.l} > ${bo.joindre.l})`);
  dire(bo.lire.l > bo.joindre.l,
       `lire aussi (${bo.lire.l} > ${bo.joindre.l})`);
  dire(bo.dicter.l > bo.lire.l && bo.envoi.l > bo.dicter.l,
       `et l'ordre sous le pouce est lire · dicter · envoyer `
       + `(${bo.lire.l} < ${bo.dicter.l} < ${bo.envoi.l})`);
  // 44 px est le plancher pose par Apple comme par Google. La barre etait a 40 sur telephone,
  // en dessous des deux — et c'est exactement ce que « le bouton est un peu petit » decrit.
  dire(bo.lire.w >= 44 && bo.joindre.w >= 44,
       `les ronds tiennent le plancher tactile de 44 px (${bo.lire.w}, ${bo.joindre.w})`);
  dire(bo.dicter.w > bo.lire.w,
       `et dicter est plus gros que les autres (${bo.dicter.w} > ${bo.lire.w} px)`);
  // Deborder coute une rangee entiere sous le champ, donc un tiers de la hauteur de la barre,
  // pris sur la conversation. C'est la raison pour laquelle ces tailles ont ete rabotees une
  // premiere fois : si les agrandir fait repasser la barre a trois lignes, on a recule.
  dire(bo.envoi.l + bo.envoi.w <= bo.forme.l + bo.forme.w + 1
       && bo.dicter.t >= bo.champBoite.b - 1,
       `et la rangee tient toujours sur UNE ligne sous le champ `
       + `(${bo.envoi.l + bo.envoi.w} <= ${bo.forme.l + bo.forme.w})`);
}

// --- le bandeau de lecture : six cibles sur une rangee, et un rail qu'on doit pouvoir viser -
// Le rail faisait 3 px de haut. Sur un ecran tactile, 3 px n'est pas une cible : c'est un
// trait. Et les commandes etaient des boutons a texte serres, qu'on manquait une fois sur
// trois en marchant — exactement le moment ou l'on ecoute une reponse.
if (bo.lecRail && bo.lecPause && bo.lecCouper) {
  const cmds = [bo.lecRecul, bo.lecPause, bo.lecAvance, bo.lecVitesse, bo.lecCouper];
  dire(bo.lecRail.h >= 24,
       `le rail offre une vraie zone au doigt, pas un trait (${bo.lecRail.h} px de haut)`);
  dire(cmds.every(c => c && c.h >= 44),
       `et chaque commande tient le plancher tactile de 44 px `
       + `(${cmds.map(c => c && c.h).join(", ")})`);
  // Une rangee qui passe a deux lignes mange la conversation, et le bandeau flotte par-dessus
  // le flux : ce qu'il prend, personne ne le lit.
  dire(cmds.every(c => c && c.t === bo.lecPause.t),
       `la rangee des commandes tient sur UNE ligne (${cmds.map(c => c && c.t).join(", ")})`);
  dire(bo.lecCouper.l + bo.lecCouper.w <= bo.lecCmds.l + bo.lecCmds.w + 1,
       `et rien n'en deborde a droite `
       + `(${bo.lecCouper.l + bo.lecCouper.w} <= ${bo.lecCmds.l + bo.lecCmds.w})`);
  // La pause est le geste qu'on fait en urgence — le telephone sonne, quelqu'un parle. Elle
  // doit etre la plus grosse cible de la rangee, sans avoir a viser.
  dire(bo.lecPause.w > bo.lecCouper.w,
       `la pause est la plus grosse cible de la rangee (${bo.lecPause.w} > ${bo.lecCouper.w} px)`);
  // Le rail au-DESSUS des commandes : un doigt qui vise le rail ne doit pas tomber sur
  // « couper » s'il descend d'un cheveu.
  dire(bo.lecRail.b <= bo.lecPause.t,
       `le rail est au-dessus des commandes, pas melange a elles `
       + `(${bo.lecRail.b} <= ${bo.lecPause.t})`);
  // Les deux barres de la pause, mesurees PEINTES. Elles portaient le trait commun des
  // formes pleines — 2,6 px, donc 1,3 de chaque cote — et dessinees a 1,6 px d'ecart elles
  // se touchaient a l'ecran : la pause se lisait comme un bloc sombre, sur le bouton qu'on
  // vise du pouce sans regarder. La geometrie du source ne pouvait pas le dire, le trait
  // vient d'une feuille de style ecrite ailleurs.
  if (bo.pauseG && bo.pauseD) {
    const ecart = bo.pauseD.l - (bo.pauseG.l + bo.pauseG.w);
    dire(ecart >= 1.5,
         `les deux barres de la pause se voient comme deux barres (${ecart.toFixed(2)} px entre elles)`);
    dire(bo.pauseG.w >= 2.5 && bo.pauseG.h >= 10,
         `et chacune a de quoi se voir (${bo.pauseG.w.toFixed(1)} x ${bo.pauseG.h.toFixed(1)} px)`);
  }
  dire(bo.lecTemps && bo.lecTemps.w > 0 && bo.lecTemps.l > bo.lecRail.l,
       `et le temps restant se lit au bout du rail (${bo.lecTemps && bo.lecTemps.w} px)`);
  dire(bo.lecBarre.b <= bo.forme.t + 1,
       `le bandeau se pose au-dessus de la barre de saisie, sans la recouvrir `
       + `(${bo.lecBarre.b} <= ${bo.forme.t})`);
}

// Le champ prend TOUTE la largeur de la barre : c'est la mesure qui dit que rien ne partage
// sa ligne. Un controle revenu a cote de lui la ferait retomber sous la largeur du formulaire.
if (bo.champBoite && bo.forme) {
  dire(bo.champBoite.w >= bo.forme.w - 1,
       `le champ occupe toute la largeur de la barre (${bo.champBoite.w} sur ${bo.forme.w})`);
}
// « envoyer » reste cale a droite, avec le delai et « retenir » : le geste qui fait partir le
// message ne doit pas se retrouver melange aux ronds du micro et de la photo.
if (bo.depart && bo.forme && bo.microBas) {
  dire(bo.depart.l + bo.depart.w >= bo.forme.l + bo.forme.w - 2,
       `le groupe du depart est cale a droite (${bo.depart.l + bo.depart.w} vs ${bo.forme.l + bo.forme.w})`);
  dire(bo.depart.l > bo.microBas.l + bo.microBas.w,
       `et il ne touche pas les ronds de gauche (${bo.depart.l} > ${bo.microBas.l + bo.microBas.w})`);
}
// La pastille du travail en cours. Elle porte `display:none` dans la feuille de style, donc
// la reveler demande une valeur EXPLICITE : lui rendre "" rend la main au CSS, qui cache.
// Ecrit comme ca, le code se lit comme s'il montrait, et ne montrait rien — sur aucun tour.
if (bo.travail) {
  dire(bo.travail.w > 40 && bo.travail.h > 10,
       `la pastille « travaille » se VOIT pendant un tour (${bo.travail.w}x${bo.travail.h} px)`);
}
if (bo.convs) {
  dire(bo.convs.w > 0 && bo.convs.w < 300,
       `le bouton des conversations reste borné malgré un titre long (${bo.convs.w} px)`);
}

// --- rien ne doit deborder sur le cote --------------------------------------------------
// Un panneau qui elargit la page ne se voit pas comme un bug : on croit que l'interface est
// « comme ça », on defile lateralement sans raison, et une partie du contenu reste cachee.
dire(r.deborde.page <= 0,
     `la page ne déborde pas horizontalement, panneaux ouverts (${r.deborde.page} px)`);
dire(r.deborde.corps <= 0,
     `le corps non plus (${r.deborde.corps} px)`);
for (const [id, b2] of Object.entries(r.panneaux || {})) {
  dire(b2.w > 200, `#${id} est bien REMPLI quand on le mesure (${b2.w} px)`);
  dire(b2.d <= r.deborde.vue,
       `#${id} tient dans la fenêtre (bord droit ${b2.d} <= ${r.deborde.vue})`);
  dire(b2.l >= 0, `#${id} ne sort pas à gauche (${b2.l})`);
}

// --- et en fenetre ETROITE ---------------------------------------------------------------
// Corriger un debordement a 1280 px ne prouve rien pour un portable a 1366, une fenetre en
// demi-ecran, ou un panneau lateral d'editeur ouvert a cote. C'est precisement la que les
// largeurs minimales se retournent contre l'interface : elles ne peuvent plus retrecir, donc
// c'est la page qui s'elargit.
try {
  const domEtroit = rendre(860, 780);
  const brutE = /<pre id="releve">([\s\S]*?)<\/pre>/.exec(domEtroit);
  if (brutE) {
    const re = JSON.parse(brutE[1].replace(/&quot;/g, '"').replace(/&amp;/g, "&")
                                  .replace(/&lt;/g, "<").replace(/&gt;/g, ">"));
    dire(re.deborde.page <= 0,
         `en 860 px de large, la page ne déborde toujours pas (${re.deborde.page} px)`);
    for (const [id, b2] of Object.entries(re.panneaux || {})) {
      dire(b2.d <= re.deborde.vue && b2.l >= 0,
           `#${id} tient encore (${b2.l} → ${b2.d} dans ${re.deborde.vue})`);
    }
    dire(re.champ.souffleBas >= 12,
         `et le champ respire encore sous lui (${re.champ.souffleBas} px)`);
  }
} catch (e) {
  console.log("  ~     seconde mesure en fenêtre étroite impossible — ignorée");
}

// --- les barres du micro doivent SE VOIR ------------------------------------------------
for (const [etat, o] of Object.entries(r.ondes || {})) {
  dire(o.n === 5, `${etat} : les cinq barres existent (${o.n})`);
  const visibles = o.barres.filter(b3 => b3.w >= 2 && b3.h >= 2 && b3.opac > 0.2);
  dire(visibles.length === o.n,
       `${etat} : les ${o.n} barres sont visibles (${visibles.length} le sont — `
       + `${o.barres.map(b3 => `${b3.w}x${b3.h}`).join(" ")})`);
  const transparent = o.barres.filter(b3 => /rgba\(0, 0, 0, 0\)|transparent/.test(b3.fond));
  dire(!transparent.length, `${etat} : aucune barre sans fond`);
}
const O = r.ondes || {};
if (O["micro-rond ouvert"]) {
  // Au REPOS, un profil d'égaliseur plutôt que cinq traits identiques : la forme dit « micro »
  // avant même qu'on ait parlé. C'est ce qui manquait — cinq traits de 5 px se lisaient comme
  // un rond vide.
  const h = O["micro-rond ouvert"].barres.map(b3 => parseFloat(b3.hCalc));
  dire(new Set(h).size >= 3, `au repos, les barres dessinent un profil varié (${h.join(" ")})`);
  dire(Math.max(...h) >= 12, `et la plus haute se voit vraiment (${Math.max(...h)} px)`);
}
if (O["micro-rond coupe"]) {
  const h = O["micro-rond coupe"].barres.map(b3 => parseFloat(b3.hCalc));
  dire(new Set(h).size === 1,
       `coupé, TOUTES les barres s'aplatissent à la même hauteur (${h.join(" ")})`);
  dire(h[0] <= 5, `et à plat (${h[0]} px) : la forme dit l'état sans dépendre de la couleur`);
}
if (r.animeQuandParle) {
  const noms = r.animeQuandParle.split(",");
  dire(noms.every(n => n && n !== "none"),
       `parole détectée : les cinq barres sont animées (${r.animeQuandParle})`);
}
{
}

// --- la pile ne se recouvre pas -----------------------------------------------------------
if (r.pile) {
  const { cog, att, note, barre } = r.pile;
  const chevauche = (a2, b2) => a2.b > b2.t + 1 && b2.b > a2.t + 1
                             && a2.d > b2.l + 1 && b2.d > a2.l + 1;
  dire(!chevauche(cog, att), `cogitation et attente ne se recouvrent pas `
       + `(${cog.t}..${cog.b} vs ${att.t}..${att.b})`);
  dire(!chevauche(att, note), `attente et note d'historique non plus `
       + `(${att.t}..${att.b} vs ${note.t}..${note.b})`);
  dire(!chevauche(cog, note), "cogitation et note non plus");
  dire(att.b <= barre.t + 1,
       `et la pile reste AU-DESSUS de la barre (${att.b} <= ${barre.t})`);
  dire(note.d <= r.deborde.vue && att.d <= r.deborde.vue,
       "aucun element de la pile ne sort de la fenêtre");
}

// --- le panneau de liaison tient dans l'ecran, boutons compris ----------------------------
// Il remplace un texte de placeholder : celui-ci ne pouvait rien casser — et ne se lisait pas
// non plus. Le panneau, lui, est pleine largeur et porte des boutons ; s'il deborde ou passe
// sous la barre de saisie, l'information qu'on vient de rendre visible redevient inaccessible.
//
// Le bandeau de la mise a jour : c'est lui qu'on regarde pendant les dix secondes ou la
// conversation est fermee. Quatre etapes sur une ligne, a 390 px comme au large.
for (const [ou, p] of [["au large", r], ["au téléphone", rt]]) {
  const m = p.majBande;
  if (!m) { dire(false, `le bandeau de mise à jour se mesure ${ou}`); continue; }
  dire(m.boite.l >= 0 && m.boite.d <= p.deborde.vue && m.boite.b <= m.barre.t + 1,
       `${ou}, la mise à jour se suit dans l'écran, au-dessus de la barre de saisie (`
       + `${m.boite.l}..${m.boite.d} pour ${p.deborde.vue} px)`);
  dire(m.etapes.length === 4 && m.etapes.every(e => Math.abs(e.t - m.etapes[0].t) <= 1
         && e.l >= m.boite.l && e.d <= m.boite.d),
       `${ou}, ses quatre étapes tiennent sur une ligne`);
  dire(Math.min(...m.polices) >= 13, `${ou}, tout s'y lit (${Math.min(...m.polices)} px)`);
  dire(m.bouton.b - m.bouton.t >= 40, `${ou}, « Annuler » se touche (${m.bouton.b - m.bouton.t} px)`);
  dire(m.apres === 0, `${ou}, une fois finie elle ne prend plus de place`);
}
if (r.liaison) {
  const { boite, boutons } = r.liaison;
  dire(boite.d <= r.deborde.vue && boite.l >= 0,
       `le panneau de liaison tient dans la fenêtre (${boite.l}..${boite.d} pour `
       + `${r.deborde.vue} px)`);
  dire(boite.b <= (r.pile ? r.pile.barre.t : boite.b) + 1,
       "et reste au-dessus de la barre de saisie");
  dire(boutons.length === 3 && boutons.every(b => b.d <= r.deborde.vue && b.l >= 0),
       `ses trois boutons restent dans l'écran (${boutons.map(b => b.l + ".." + b.d).join(" · ")})`);
  // La cible tactile recommandee est de 44 px. On mesure ici la feuille LARGE, ou le pointeur
  // est une souris ; la feuille etroite donne des boutons plus hauts. En dessous de 32 px on
  // rate le bouton deux fois sur trois — au moment precis ou l'on est le moins patient.
  dire(boutons.every(b => b.h >= 32),
       `et se touchent au pouce (hauteurs : ${boutons.map(b => b.h).join(", ")} px)`);
}

// --- l air entre les blocs : il se mesure, il ne se declare pas -------------------------
// Demande le 23 novembre 2026 : « l espace entre certains blocs [...] des choses que j ai
// dites et des reponses qui se font un peu collees ». Ce qui porte le sens n est pas la
// valeur d une marge, c est l ORDRE des trois : un tour doit respirer plus qu une reponse,
// sinon rien ne dit, en defilant vite, ou commence ce qu on vient de demander.
// --- jamais ecoutee / deja ecoutee ------------------------------------------------------
// Demande le 23 decembre 2026 : « elles sont peut-etre plus vertes, ou elles ont un truc qui
// permet de notifier qu'elles n'ont jamais ete ecoutees ».
{
  const clarte = (c) => {
    const [a, b, d] = (c.match(/[\d.]+/g) || []).map(Number)
      .map(v => (v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
    return 0.2126 * a + 0.7152 * b + 0.0722 * d;
  };
  const contraste = (x, y) => {
    const [h, l] = [clarte(x), clarte(y)].sort((p, q) => q - p);
    return (h + 0.05) / (l + 0.05);
  };
  // Mon message parti de la file. Avant le 23 decembre 2026, 755 px de bilan le separaient du
  // travail qu'il venait de lancer : on voyait Claude finir, puis repartir sans raison.
  for (const [ou, x] of [["au large", r.suite], ["sur téléphone", rt.suite]]) {
    dire(!!x && /envoyé à la suite/.test(x.mot) && x.px >= 13 && x.lignes === 1,
         `${ou} : « ${x && x.mot} » se lit sous mon message, sur une ligne `
         + `(${x && x.px} px, ${x && x.lignes} ligne)`);
    dire(!!x && x.dedans && x.sous > 20 && contraste(x.encre, x.fond) >= 4.5,
         `${ou} : dans la bulle, sous le texte, assez contrasté `
         + `(${x && contraste(x.encre, x.fond).toFixed(1)})`);
    dire(!!x && x.ecart >= 0 && x.hauteur + x.ecart < x.vue / 2,
         `${ou} : mon message et le travail qu'il lance tiennent ensemble à l'écran `
         + `(${x && x.hauteur} px de message, ${x && x.ecart} px avant le travail)`);
  }
  // « Je vois meme pas la tache en entier. » Avant le 27 decembre 2026, 78 % des actions etaient
  // coupees par « … » a 390 px, et l'ecran disait « Bash » 232 fois sur 242.
  for (const [ou, x] of [["au large", r.taches], ["sur téléphone", rt.taches]]) {
    dire(!!x, `${ou} : le travail en cours a été mesuré`);
    if (!x) continue;
    dire(x.phrases.every(p => p.entiere),
         `${ou} : chaque action se lit jusqu'à son dernier mot, sans « … »`);
    dire(x.phrases.every(p => p.px >= 13 && contraste(p.encre, x.fond) >= 4.5),
         `${ou} : assez grosse et assez contrastée pour être lue `
         + `(${x.phrases[0].px} px, ${contraste(x.phrases[0].encre, x.fond).toFixed(1)})`);
    dire(!!x.titre && /^Je regarde pourquoi/.test(x.titre.dit) && x.titre.px >= 14
         && x.sousTitre >= 0 && x.sousTitre < 24,
         `${ou} : la tâche est écrite juste au-dessus de ses actions `
         + `(${x.titre && x.titre.px} px, ${x.sousTitre} px d'écart)`);
    dire(/6 actions/.test(x.tete.dit) && /1 échec/.test(x.tete.dit) && /Python, JavaScript/.test(x.tete.dit)
         && x.tete.px >= 13 && contraste(x.tete.encre, x.fond) >= 4.5,
         `${ou} : combien d'actions, combien ratées, dans quel langage : « ${x.tete.dit.replace(/\s+/g, " ")} »`);
    dire(x.repliees < x.total && x.depliees === x.total,
         `${ou} : replié il en montre ${x.repliees}, un appui montre les ${x.total}`);
    dire(x.agent.dedans && x.agent.d <= x.vue && x.page <= x.vue,
         `${ou} : le travail d'un agent reste sous l'action qui l'a lancé, dans la largeur `
         + `(${x.agent.d} px sur ${x.vue})`);
    dire(x.detail.length === 2 && x.detail.every(p => p.d <= x.vue && p.px >= 13),
         `${ou} : une commande de 900 caractères et sa sortie passent à la ligne au lieu de déborder`);
    dire(!x.bandeau.cache && x.bandeau.h > 30 && x.bandeau.px >= 13 && x.bandeau.entiere
         && /Je regarde pourquoi/.test(x.bandeau.dit) && /TERMINE/.test(x.bandeau.dit)
         && x.bandeau.haut + x.bandeau.h <= x.bandeau.hautVue,
         `${ou} : en remontant la conversation, on garde la tâche en cours sous les yeux `
         + `(${x.bandeau.h} px)`);
    dire(x.sousPastille >= 0,
         `${ou} : la dernière action ne passe pas sous la pastille du bas (${x.sousPastille} px d'air)`);
    dire(x.bandeauEnBas, `${ou} : revenu en bas, elle ne se lit pas deux fois`);
    dire(x.bandeauAuRepos && x.pastille <= 38,
         `${ou} : remonté pour lire, il ne reste qu'une pastille (${x.pastille} px)`);
  }
  dire(rt.taches && rt.taches.boutons.every(b => b.h >= 40) && rt.taches.tete.h >= 40,
       `sur téléphone, chaque action et le bilan s'ouvrent au pouce `
       + `(${rt.taches && Math.min(...rt.taches.boutons.map(b => b.h))} px au moins)`);
  // Une pause de quota dure des heures : la pile de taches ne doit pas chasser le reste.
  for (const [ou, x] of [["au large", r.pileSuite], ["sur téléphone", rt.pileSuite]]) {
    dire(!!x && x.h <= x.vue * 0.36 && x.defile && x.dansLargeur && x.envoyerVu,
         `${ou} : vingt tâches à la suite défilent dans leur cadre, la barre reste là `
         + `(${x && x.h} px sur ${x && x.vue})`);
    dire(!!x && x.motifVu && x.px >= 13,
         `${ou} : et l'heure de la reprise se lit sans défiler (${x && x.px} px)`);
  }
  dire(rt.pileSuite && rt.pileSuite.bouton >= 40,
       `sur téléphone, ses boutons se pressent au pouce (${rt.pileSuite && rt.pileSuite.bouton} px)`);
  dire(r.ecoutees && rt.ecoutees, "les trois allures d'une réponse ont été mesurées");
  for (const [ou, x] of [["au large", r.ecoutees], ["sur téléphone", rt.ecoutees]]) {
    if (!x) continue;
    const { deja, jamais, neutre } = x;
    dire(jamais.bord !== deja.bord && jamais.fond !== deja.fond && jamais.fondB !== deja.fondB,
         `${ou} : une réponse jamais écoutée se distingue par le bord, le fond et le bouton `
         + `(${jamais.bord} contre ${deja.bord})`);
    dire(jamais.point >= 8 && !deja.point && !neutre.point,
         `${ou} : elle seule porte le point vert (${jamais.point} px)`);
    dire(neutre.fondB !== jamais.fondB && neutre.fond !== jamais.fond,
         `${ou} : une réponse d'avant ce suivi ne se fait pas passer pour « à écouter »`);
    dire(jamais.mot === "écouter" && deja.mot === "réécouter",
         `${ou} : le mot change aussi, pour qui voit mal le vert (${jamais.mot} / ${deja.mot})`);
    dire(contraste(jamais.encre, jamais.fondB) >= 4.5,
         `${ou} : « écouter » se lit sur son fond vert (contraste `
         + `${contraste(jamais.encre, jamais.fondB).toFixed(1)})`);
    dire(jamais.droite <= x.vue && deja.droite <= x.vue && jamais.sous >= 0,
         `${ou} : le bouton reste à l'écran, sous le texte`);
  }
  if (rt.ecoutees) {
    for (const [nom, b] of Object.entries(rt.ecoutees)) {
      if (nom === "vue") continue;
      dire(b.h >= 40 && b.px >= 13,
           `sur téléphone, « ${b.mot} » se touche et se lit (${b.w}x${b.h} px, ${b.px} px)`);
    }
  }
}

for (const [ou, a] of [["au large", r.air], ["sur téléphone", rt.air]]) {
  if (!a) continue;
  dire(a.repond >= 8,
       `${ou} : ma question et la réponse ne se touchent pas (${a.repond} px)`);
  dire(a.tour > a.repond + 6,
       `${ou} : un nouveau tour respire plus que la réponse (${a.tour} > ${a.repond} px)`);
}
// Et les bords de l ecran. `.ev` remonte de 9 px dans la marge des deux cotes — reste des
// lignes de journal pleine largeur — ce qui laissait UN pixel entre une bulle et le bord a
// 760 px, et moins que zero en dessous de 420 : la bulle sortait de la page.
if (rt.air) {
  dire(rt.air.bordD >= 9,
       `sur téléphone, ma bulle ne touche pas le bord droit (${rt.air.bordD} px)`);
  dire(rt.air.bordG >= 9,
       `ni la réponse le bord gauche (${rt.air.bordG} px)`);
}

// --- le bouton des propositions survit au defilement -------------------------------------
// Il est permanent depuis la 0.40.0, a cote des conversations — et il n a jamais ete trouve
// une seule fois : « on n a toujours pas ce bouton-la sur l interface ». Sa zone entiere est
// repliee a `max-height:0` des 160 px de defilement, donc exactement pendant les seuls
// moments ou on le cherche. Un bouton qu on ne voit qu en haut de la page n est pas permanent.
for (const [ou, x] of [["au large", r.replie], ["sur téléphone", rt.replie]]) {
  if (!x) continue;
  dire(x.props && x.props.h >= 20 && x.props.w >= 20,
       `${ou} : en-tête repliée, « propositions » est encore là `
       + `(${x.props ? x.props.w + "x" + x.props.h : "effacé"} px)`);
  dire(x.clic !== "none" && x.opacite > 0.5,
       `${ou} : et il se presse encore (pointer-events ${x.clic}, opacité ${x.opacite})`);
  dire(x.sousLentete >= -1,
       `${ou} : et il reste dans l en-tête (${x.sousLentete} px sous lui)`);
}
if (rt.replie && rt.replie.props) {
  dire(rt.replie.props.h >= 36,
       `sur téléphone c est une vraie cible au pouce (${rt.replie.props.h} px de haut)`);
}

// --- quelle version je tiens, et depuis quand --------------------------------------------
// « Quand j ouvre des conversations, je n arrive pas a savoir si je suis sur la derniere
// version ou non. » Le numero etait masque sous 420 px (il ne restait qu une puce de 6 px)
// et sa zone entiere se repliait des 160 px de defilement. Deux facons de disparaitre, sur
// le seul ecran ou la question se pose.
for (const [ou, x] of [["au large", r.replie], ["sur téléphone", rt.replie]]) {
  const d = x && x.deploie;
  if (!d) { dire(false, `${ou} : la version en service n a pas pu être mesurée`); continue; }
  dire(d.num !== "" && d.opacite > 0.5,
       `${ou} : en-tête repliée, la version en service se lit encore `
       + `(« ${d.num || "effacée"} », opacité ${d.opacite})`);
  dire(d.quand !== "",
       `${ou} : et la date de mise en service est là, sans rien ouvrir `
       + `(« ${d.quand || "absente"} »)`);
  dire(d.sousLentete >= -1,
       `${ou} : et elle reste dans l en-tête (${d.sousLentete} px sous lui)`);
  dire(d.dansLecran,
       `${ou} : sans sortir par la droite (${d.bordD} px de marge)`);
}
for (const [ou, x] of [["au large", r.replie], ["sur téléphone", rt.replie]]) {
  const v = x && x.panVersion;
  if (!v || v.err) { dire(false, `${ou} : panneau de la version non mesuré (${v && v.err})`); continue; }
  dire(v.deborde === 0, `${ou} : le panneau de la version ne déborde pas (${v.deborde} px)`);
  dire(/mettre à jour/.test(v.texte),
       `${ou} : et il propose de prendre le code écrit depuis`);
  dire(!/abc12345/.test(v.texte), `${ou} : sans le hash du commit, qui ne se compare pas`);
}
for (const [ou, x] of [["au large", r.replie], ["sur téléphone", rt.replie]]) {
  const v = x && x.reprise;
  if (!v || v.err) { dire(false, `${ou} : reprise automatique non mesurée (${v && v.err})`); continue; }
  dire(v.deborde === 0 && v.pw >= 200,
       `${ou} : le panneau de la reprise automatique tient dans l écran `
       + `(${v.pw} px, ${v.deborde} dehors)`);
  if (ou !== "sur téléphone") continue;
  dire(v.w >= 40 && v.h >= 40, `${ou} : son bouton se presse au doigt (${v.w} × ${v.h} px)`);
  dire(v.interH >= 44, `${ou} : l interrupteur aussi (${v.interH} px de haut)`);
  dire(v.px >= 13, `${ou} : et l explication se lit (${v.px} px)`);
}
if (rt.replie && rt.replie.panVersion) {
  const v = rt.replie.panVersion;
  dire(v.px >= 13, `sur téléphone le panneau de la version se lit (${v.px} px)`);
  dire(v.w >= 240, `et il prend une vraie largeur (${v.w} px)`);
  dire(v.majH >= 40, `« mettre à jour » se presse au doigt (${v.majH} px de haut)`);
  dire(v.majPx >= 13 && v.majLignes === 1,
       `et son libellé se lit sur une ligne (${v.majPx} px, ${v.majLignes})`);
}
if (rt.replie && rt.replie.deploie) {
  const d = rt.replie.deploie;
  dire(d.h >= 36, `sur téléphone elle se presse au doigt (${d.h} px de haut)`);
  // « En petit, en haut a droite » : lisible, mais elle ne prend pas le pas sur ce qu on
  // pilote. Au-dessous de 10 px ce n est plus petit, c est illisible.
  dire(d.numPx >= 11 && d.numPx <= 13,
       `le numéro reste petit sans devenir illisible (${d.numPx} px)`);
  dire(d.quandPx >= 10 && d.quandPx <= d.numPx,
       `et la date se tient un cran en dessous (${d.quandPx} px)`);
  dire(d.bordD <= 24,
       `elle est bien calée à droite (${d.bordD} px du bord)`);
}

// --- ce qui attend, ouvert sur un telephone : ca doit se LIRE --------------------------
// Le 30 novembre 2026 : « la question de base est plus longue et le contexte est plus long,
// et du coup tout est sur deux lignes au lieu d avoir un truc lisible sur telephone, tous
// les textes sont un peu etouffes ». Mesure a 390 px : le texte de la question tenait dans
// une colonne de 70 px et descendait sur 13 lignes, dans un panneau de 460 px de large. La
// ligne voisine, elle, en faisait 404 — une seule des deux portait la classe « q », celle
// de la pastille de quota de l en-tete, avec son display:inline-flex et son nowrap.
{
  const b = rt.panneau;
  if (!b) {
    dire(false, "le panneau des choses en attente n a pas pu être mesuré sur téléphone");
  } else {
    dire(b.deborde === 0,
         `sur téléphone, ce qui attend tient dans l écran (${b.w} px dans ${b.page}, `
         + `${b.deborde} px dehors)`);
    dire(b.w >= b.page * 0.9,
         `et il prend la largeur au lieu de se serrer (${b.w} px sur ${b.page})`);
    dire(b.h <= b.vue * 0.9,
         `sans manger l écran en hauteur (${b.h} px sur ${b.vue})`);
    // Le coeur du defaut : un bloc de texte large de deux mots.
    for (const [quoi, m, mini] of [["la phrase qui attend", b.quoi, 13],
                                   ["le passage d où elle vient", b.ctx, 12]]) {
      if (!m) { dire(false, `${quoi} : introuvable dans le panneau`); continue; }
      dire(m.w >= b.w * 0.75,
           `${quoi} occupe la largeur du panneau (${m.w} px sur ${b.w})`);
      dire(m.px >= mini,
           `et elle se lit dans la main (${m.px} px, ${mini} minimum)`);
      dire(m.lignes <= 8,
           `sans tomber en colonne (${m.lignes} lignes)`);
    }
    if (b.meta) {
      dire(b.meta.lignes <= 2,
           `la ligne de dessous ne se replie pas en escalier (${b.meta.lignes} lignes)`);
    }
    // La fiche, a 390 px. « Je veux vraiment qu en voyant le truc, je sache de quoi parle
    // le sujet, qu est-ce que je fais en envoyant le dev la-dessus » : ces deux phrases
    // sont la reponse, et elles ne valent que si elles se LISENT dans la main.
    for (const [quoi, m] of [["le pourquoi", b.pq], ["l effet attendu", b.ef]]) {
      if (!m) { dire(false, `${quoi} : absent de la carte`); continue; }
      dire(m.px >= 13, `${quoi} se lit dans la main (${m.px} px, 13 minimum)`);
      dire(m.w >= b.w * 0.75,
           `et prend la largeur de la carte (${m.w} px sur ${b.w})`);
      dire(m.lignes <= 5, `sans tomber en colonne (${m.lignes} lignes)`);
    }
    if (b.g) {
      dire(b.g.px >= 11, `la pastille du genre reste lisible (${b.g.px} px)`);
      dire(b.g.lignes === 1, `et tient sur une ligne (${b.g.lignes})`);
    } else {
      dire(false, "la pastille du genre est absente de la carte");
    }
    dire((b.genres || []).join(" ").includes("nouveauté"),
         `une ligne triee dit ce qu elle est, avant son titre (${(b.genres || []).join(", ")})`);
    for (const x of b.actes || []) {
      dire(x.h >= 40, `« ${x.mot} » se presse au doigt (${x.h} px de haut)`);
      dire(!x.coupe && x.lignes === 1,
           `et son libellé tient sur une ligne (${x.w} px de large, ${x.lignes})`);
    }
  }
}

// --- un workflow qui tourne, lu dans la main ---------------------------------------------
// « Je dois pouvoir voir quel workflow tourne, ce qu il fait, simplement dans la
// conversation. » Ce panneau est la reponse, et il ne vaut que s il se LIT a 390 px : six
// agents, leurs phases, ce que chacun fait a cette seconde, et un sommaire de cent soixante
// caracteres — tout ce qu il faut pour tomber en colonne si on ne mesure pas.
{
  const f = rt.fond;
  if (!f) {
    dire(false, "le panneau du travail de fond n a pas pu être mesuré sur téléphone");
  } else {
    dire(f.affiche, "le panneau s ouvre et montre ce qui tourne");
    dire(f.deborde === 0,
         `il tient dans l écran (${f.w} px dans ${f.page}, ${f.deborde} px dehors)`);
    dire(f.w >= f.page * 0.9,
         `et prend la largeur au lieu de se serrer (${f.w} px sur ${f.page})`);
    dire(f.h <= f.vue * 0.75,
         `sans manger l écran en hauteur (${f.h} px sur ${f.vue})`);
    // « Il s affiche tout en haut de la conversation, derriere l historique, alors que je
    // veux le voir quand j arrive au plus recent. » Deux faits, et il faut les deux : il
    // vient apres le flux dans le document, ET il se voit en entier une fois en bas.
    dire(f.apresFlux,
         "il est posé après la conversation, pas au-dessus de l historique");
    dire(typeof f.couvert === "number" && f.couvert <= 0,
         `et au dernier message il se voit en entier, la barre de saisie n en couvre rien `
         + `(${f.couvert} px)`);
    dire(typeof f.hautVisible === "number" && f.hautVisible >= 0,
         `son début aussi est dans l écran (${f.hautVisible} px du haut)`);
    for (const [quoi, x, mini, max] of [["le nom du workflow", f.nom, 13, 1],
                                        ["ce qu il fait", f.cible, 13, 4],
                                        ["son avancement", f.compte, 12, 2]]) {
      if (!x) { dire(false, `${quoi} : absent du panneau`); continue; }
      dire(x.px >= mini, `${quoi} se lit dans la main (${x.px} px, ${mini} minimum)`);
      dire(x.lignes <= max, `${quoi} ne tombe pas en colonne (${x.lignes} lignes)`);
    }
    dire(f.cible && f.cible.w >= f.w * 0.75,
         `le sommaire prend la largeur du panneau (${f.cible ? f.cible.w : 0} px sur ${f.w})`);
    // L avancement, en trois faits : la barre existe, elle est remplie aux deux tiers de
    // ce qui est fini, et le texte dit la meme chose en chiffres.
    dire(f.barre && f.barre.w >= f.w * 0.8 && f.barre.h >= 3,
         `la barre d avancement se voit (${f.barre ? f.barre.w + "x" + f.barre.h : "absente"})`);
    dire(f.plein && f.plein.w > 0 && f.plein.w < f.barre.w,
         `et elle est remplie en proportion (${f.plein ? f.plein.w : 0} px sur ${f.barre.w})`);
    dire(/2 finis/.test(f.resume) && /3 en cours/.test(f.resume)
         && /1 échoué/.test(f.resume) && /6 agents/.test(f.resume),
         `le compte dit où en est l orchestration (${f.resume.trim()})`);
    dire(f.phase === "Verify",
         `et quelle phase travaille en ce moment (${JSON.stringify(f.phase)})`);
    dire(f.agents.length === 6, `les six agents sont là (${f.agents.length})`);
    for (const a of f.agents) {
      if (!a.nom) { dire(false, "un agent sans nom lisible"); continue; }
      dire(a.nom.px >= 13, `« ${a.mot} » se lit (${a.nom.px} px)`);
      if (a.fait) {
        dire(a.fait.px >= 12, `ce que fait « ${a.mot} » se lit (${a.fait.px} px)`);
        dire(a.faitLarge >= f.w * 0.6,
             `et prend la largeur plutôt que deux mots (${a.faitLarge} px sur ${f.w})`);
      }
    }
    // La pastille de l en-tete, elle, reste une pastille : c est elle qui se voit du coin
    // de l oeil, et une pastille sur deux lignes pousse tout l en-tete vers le bas.
    if (f.pastille) {
      dire(f.pastille.lignes <= 1,
           `la pastille de l en-tête tient sur une ligne (${f.pastille.lignes})`);
    }
  }
}

// --- un reglage qui change se lit en haut, et nulle part ailleurs -------------------------
// « Je ne veux pas cette information dans le chat ; a la limite, mets le modele en
// surbrillance en haut. » Le marche n est tenu que si la surbrillance se VOIT — une couleur
// qui ne change pas, ou un en-tete qui gagne un rang a 390 px, et on a retire la ligne sans
// rien mettre a la place.
for (const [ou, x] of [["au large", r.reglages], ["sur téléphone", rt.reglages]]) {
  if (!x) { dire(false, `${ou} : les sélecteurs de réglage n ont pas pu être mesurés`); continue; }
  dire(x.classeM === "ecart",
       `${ou} : un modèle changé allume le sélecteur (classe « ${x.classeM} »)`);
  dire(x.couleurM !== x.couleurAvant,
       `${ou} : et la couleur change vraiment (${x.couleurAvant} → ${x.couleurM})`);
  dire(x.classeE === "ecart",
       `${ou} : l effort aussi (classe « ${x.classeE} »)`);
  dire(x.enteteApres === x.enteteAvant,
       `${ou} : sans pousser l en-tête sur un rang de plus (${x.enteteAvant} → ${x.enteteApres} px)`);
  dire(x.modeleAffiche === 0,
       `${ou} : et AUCUNE ligne « modèle » ne s affiche dans le flux (${x.modeleAffiche})`);
  dire(x.lignesEnPlus === 2,
       `${ou} : la ligne est posée quand même, recochable dans les filtres (${x.lignesEnPlus})`);
  dire(x.effortAffiche === 1,
       `${ou} : l effort, lui, reste lisible — il dit POURQUOI il bascule (${x.effortAffiche})`);
  dire(/Opus 5/.test(x.titreM),
       `${ou} : l infobulle nomme le modèle de départ (« ${x.titreM} »)`);
  dire(x.eteintM === "" && x.eteintE === "",
       `${ou} : revenu au réglage de départ, tout s éteint `
       + `(« ${x.eteintM} », « ${x.eteintE} »)`);
}
if (rt.reglages) {
  dire(rt.reglages.boiteM && rt.reglages.boiteM.h >= 22,
       `sur téléphone : le sélecteur du modèle reste attrapable (${rt.reglages.boiteM.h} px)`);
  dire(rt.reglages.pxM >= 12,
       `sur téléphone : et son texte se lit (${rt.reglages.pxM} px)`);
}

// --- « a la suite » : le bandeau, les gestes du champ, et la rangee du pouce --------------
//
// Mesure a 390 px, panneau OUVERT et rempli : un bandeau mesure vide ne protege rien. C'est
// la lecon du 30 novembre 2026 — la ligne question du panneau des choses en attente portait
// la classe `q`, deja prise par la pastille de quota et son `white-space:nowrap`. Le texte
// tombait a 70 px de large sur 13 lignes pendant que la ligne voisine en faisait 404. Rien
// ne debordait, rien ne levait d'erreur : c'etait juste illisible.
for (const [ou, x] of [["large", r.file], ["téléphone", rt.file]]) {
  if (!x) continue;
  dire(x.boite.w <= x.barre.w + 2,
       `${ou} : le bandeau de la file prend la largeur de la barre, pas celle de son `
       + `contenu (${x.boite.w} px pour ${x.barre.w})`);
  dire(x.dit && parseFloat(x.dit.police) >= 13,
       `${ou} : le texte de ce qui attend se lit (${x.dit && x.dit.police})`);
  dire(x.quoi && parseFloat(x.quoi.police) >= 11,
       `${ou} : et son etiquette aussi (${x.quoi && x.quoi.police})`);
  // Le piege exact de la classe `q` : un texte etrangle tient sur quinze lignes sans rien
  // faire deborder. On compte donc les LIGNES, pas la largeur.
  const lignes = x.dit ? Math.round(x.dit.h / (parseFloat(x.dit.ligne) || 18)) : 0;
  dire(lignes > 0 && lignes <= 3,
       `${ou} : et il tient en ${lignes} ligne(s), pas en colonne etranglee `
       + `(${x.dit && x.dit.w} px de large)`);
  dire(x.boutons.length === 4,
       `${ou} : chaque message garde ses deux sorties (${x.boutons.length} boutons)`);
  dire(x.boutons.every(b => b.h >= 34),
       `${ou} : qui s attrapent au doigt (${x.boutons.map(b => b.h).join(", ")} px)`);
  dire(x.boutons.every(b => b.d <= x.barre.d + 2),
       `${ou} : sans sortir de la barre`);
  dire(x.bloque && /attend ta reponse/.test(x.bloque.texte),
       `${ou} : la raison du blocage est ecrite en toutes lettres`);
}

for (const [ou, x] of [["large", r.gestes], ["téléphone", rt.gestes]]) {
  if (!x) continue;
  const b = Object.entries(x.boutons);
  dire(b.length === 3, `${ou} : les trois gestes du champ sont la (${b.length})`);
  dire(b.every(([, g]) => g.h >= 40),
       `${ou} : chacun fait au moins 40 px de haut (${b.map(([, g]) => g.h).join(", ")})`);
  dire(b.every(([, g]) => g.d <= x.champ.d + 1 && g.l >= x.champ.l),
       `${ou} : et aucun ne sort du champ`);
  // Le vrai danger du placement en absolu : deux boutons au MEME endroit. Ils sont tous
  // ancres au meme bord, et seule la paire croix / « revenir au brouillon » a le droit de
  // se superposer — justement parce qu'elle ne s'affiche jamais ensemble.
  const croix = x.boutons["vider-barre"], suiv = x.boutons["histo-suiv"],
        prec = x.boutons["histo-prec"];
  dire(croix && suiv && croix.l === suiv.l,
       `${ou} : la croix et « revenir au brouillon » partagent un emplacement fixe `
       + `(${croix && croix.l} / ${suiv && suiv.l}) — sans ca un bouton glisserait sous le doigt`);
  dire(prec && croix && prec.d <= croix.l,
       `${ou} : « remonter » a le sien, sans recouvrement (${prec && prec.d} ≤ ${croix && croix.l})`);
  // Et le texte ne passe pas DESSOUS : c'est la raison d'etre du rembourrage.
  dire(x.texteD <= (prec ? prec.l : x.champ.d) + 1,
       `${ou} : le texte s arrete avant eux (${x.texteD} ≤ ${prec && prec.l})`);
}

if (rt.pouce) {
  // 390 px : la rangee tenait deja joindre, lire, dicter et « envoyer ». Trois boutons de
  // plus l'auraient fait passer a une seconde ligne — c'est-a-dire une barre de saisie sur
  // trois lignes, sur l'ecran ou la conversation n'a que le cinquieme de la hauteur. D'ou
  // les gestes poses EN ABSOLU dans le coin du champ : ils ne coutent rien a ce budget.
  dire(rt.pouce.avecMaintenant.h <= rt.pouce.sansMaintenant.h,
       `sur téléphone : « maintenant » ne fait pas grandir la barre `
       + `(${rt.pouce.sansMaintenant.h} → ${rt.pouce.avecMaintenant.h} px)`);
  // Les CENTRES, pas les bords hauts : la rangee centre verticalement des boutons de
  // hauteurs differentes, donc des `top` qui different de quelques pixels ne disent rien.
  // Un retour a la ligne, lui, les ecarte d'une hauteur de bouton entiere.
  const centres = rt.pouce.boutons.map(b => (b.t + b.b) / 2);
  dire(Math.max(...centres) - Math.min(...centres) < 10,
       `sur téléphone : la rangee du pouce reste sur UNE ligne, « maintenant » compris `
       + `(${rt.pouce.boutons.map(b => b.id + ":" + Math.round((b.t + b.b) / 2)).join(" ")})`);
  const mnt = rt.pouce.boutons.find(b => b.id === "maintenant");
  dire(mnt && mnt.h >= 36,
       `sur téléphone : et il reste attrapable (${mnt && mnt.h} px)`);
}

fs.rmSync(dossier, { recursive: true, force: true });
console.log(`\n${r.lignes.length} lignes mesurées — ${ok ? "TOUT VERT" : "DES ECHECS"}`);
process.exit(ok ? 0 : 1);
