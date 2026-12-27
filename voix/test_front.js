// Tests du front du tableau de bord, sans navigateur.
//
// Pourquoi ce fichier existe : `node --check` valide la syntaxe, pas l'exécution. Il n'a pas
// vu qu'un `champ.addEventListener` placé avant la déclaration de `champ` tuait tout le
// script au chargement — page blanche, sans rien dans le flux pour l'expliquer. Il a aussi
// fallu ce harnais pour trouver qu'un indicateur éteint par un garde-fou ne se rallumait
// jamais, et que le tirage des mots bégayait à la jointure des sacs.
//
// Le principe : on extrait le <script> de tableau.py, on lui donne un DOM minimal, et on
// vérifie le comportement. On ne teste pas le rendu — on teste les invariants qui, quand ils
// cassent, mentent à l'utilisateur.
//
//   node voix/test_front.js

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const source = fs.readFileSync(path.join(__dirname, "tableau.py"), "utf8");
const bloc = /<script>([\s\S]*?)<\/script>/.exec(source);
if (!bloc) { console.error("  script introuvable dans tableau.py"); process.exit(1); }
// brancher() ouvre une WebSocket : hors sujet ici, et ça laisserait le process en vie.
// Le marqueur de version est substitue PAR LE SERVEUR au moment de servir la page. Le test
// doit donc le substituer aussi, sinon il verifie une page que personne ne recoit jamais.
const page = bloc[1].replace(/^brancher\(\);$/m, "").replace(/__VERSION_PAGE__/g, "1000");

const STUB = `
const __cache = {};
function elem(nom) {
  const noeud = {
    nom, className: "", _texte: "", innerHTML: "", title: "", value: "",
    disabled: false, hidden: false, placeholder: "", style: {}, children: [],
    dataset: {}, _q: {},
    // Poser un noeud deja dans la page le DEPLACE : sans ça, un bloc qui redescend sous une
    // reflexion se comptait deux fois, et le test voyait une page que personne ne voit.
    appendChild(c) {
      const i = this.children.indexOf(c);
      if (i >= 0) this.children.splice(i, 1);
      this.children.push(c); return c;
    },
    insertBefore(c, r) {
      const i = this.children.indexOf(r);
      this.children.splice(i < 0 ? this.children.length : i, 0, c); return c;
    },
    append(...cs) { for (const c of cs) this.children.push(c); },
    // Les panneaux de la page se dessinent en posant innerHTML, puis rebranchent leurs
    // gestionnaires avec querySelectorAll("[data-...]"). Le talon rendait [] pour tout
    // selecteur d attribut : les clics n etaient donc JAMAIS branches, et aucun test ne
    // pouvait verifier qu un bouton fait ce qu il annonce — ni ici, ni sur le choix du
    // moteur. On modelise donc la lecture des attributs dans le HTML pose.
    // Les panneaux de la page se dessinent en posant innerHTML, puis rebranchent leurs
    // gestionnaires avec querySelectorAll("[data-...]"). Le talon rendait [] pour tout
    // selecteur d attribut : les clics n etaient donc JAMAIS branches, et aucun test ne
    // pouvait verifier qu un bouton fait ce qu il annonce — ni ici, ni sur le choix du
    // moteur. On lit donc les attributs dans le HTML pose.
    //
    // Sans une seule barre oblique inverse, deliberement : ce fichier est evalue depuis un
    // litteral de gabarit, qui mange les echappements une seconde fois. Une expression
    // reguliere ecrite ici perd ses \\w et ses \\[ en silence — c est deja arrive.
    querySelectorAll(sel) {
      if (sel === "details[open]") return this.children.filter(c => c.open);
      // Un selecteur de classe, cherche dans les enfants REELLEMENT ajoutes. Sans lui,
      // querySelector inventait un element pour toute classe absente : une page qui ne
      // pose aucune pastille rendait donc le meme resultat qu une page qui en pose une,
      // et le test ne pouvait pas faire la difference.
      if (sel.startsWith(".") && sel.indexOf(" ") < 0 && sel.indexOf("[") < 0) {
        const vise = sel.slice(1);
        const trouves = [];
        const descendre = n => {
          for (const c of n.children || []) {
            if (String(c.className || "").split(" ").indexOf(vise) >= 0) trouves.push(c);
            descendre(c);
          }
        };
        descendre(this);
        return trouves;
      }
      if (sel.startsWith("[") && sel.endsWith("]") && this.innerHTML) {
        // Les deux formes que la page utilise reellement : [data-sid] pour tout rebrancher,
        // et [data-sid="x"] pour en viser un. Elles doivent rendre les MEMES objets, sinon
        // un gestionnaire pose par la premiere serait introuvable par la seconde.
        const dedans = sel.slice(1, -1);
        const eq = dedans.indexOf("=");
        if (eq < 0) return this._balises(dedans);
        const attr = dedans.slice(0, eq);
        const vise = dedans.slice(eq + 1).replace(/["']/g, "");
        return this._balises(attr).filter(b => b.getAttribute(attr) === vise);
      }
      return [];
    },
    _balises(attr) {
      // Cache lie au HTML courant : sans lui, deux appels rendraient deux objets differents
      // et un onclick pose sur le premier ne serait pas trouve sur le second.
      if (this._cacheHtml !== this.innerHTML) {
        this._cacheHtml = this.innerHTML;
        this._cacheBalises = {};
      }
      if (this._cacheBalises[attr]) return this._cacheBalises[attr];
      const sortie = [];
      for (const morceau of this.innerHTML.split("<").slice(1)) {
        const bout = morceau.split(">")[0];
        const cherche = attr + '="';
        const i = bout.indexOf(cherche);
        if (i < 0) continue;
        const reste = bout.slice(i + cherche.length);
        const valeur = reste.slice(0, reste.indexOf('"'));
        const balise = elem("<" + bout.split(" ")[0] + " " + attr + "=" + valeur + ">");
        balise.disabled = bout.includes("disabled");
        balise.getAttribute = nom => {
          const c = nom + '="';
          const j = bout.indexOf(c);
          if (j < 0) return null;
          const r = bout.slice(j + c.length);
          return r.slice(0, r.indexOf('"'));
        };
        sortie.push(balise);
      }
      return (this._cacheBalises[attr] = sortie);
    },
    contains(n) { return n === this || this.children.some(c => c.contains && c.contains(n)); },
    // Les attributs poses par le code, par opposition a ceux lus dans le HTML plus haut.
    // L attribut aria-pressed porte l etat d un bouton a bascule : sans stockage, le test
    // ne pouvait pas distinguer « allume » de « eteint ».
    setAttribute(n, v) { (this._attrs ||= {})[n] = String(v); },
    getAttribute(n) { return (this._attrs || {})[n] ?? null; },
    removeAttribute(n) { if (this._attrs) delete this._attrs[n]; },
    // Une LISTE par type : le DOM reel garde tous les ecouteurs, et n'en garder qu'un
    // masquait le fait que le champ en a deux sur keydown (Echap et Entree).
    addEventListener(t, f) { ((this._ev = this._ev || {})[t] ||= []).push(f); },
    _declenche(t, ev) { for (const f of (this._ev || {})[t] || []) f(ev); },
    focus() {}, blur() {},
    // Le curseur du champ. Les fleches ne prennent la main que si le curseur ne peut PAS
    // bouger — premiere ou derniere ligne — donc sans ces trois proprietes le test ne
    // verifiait rien de ce comportement, qui est justement le plus delicat.
    // La geometrie : sans navigateur il n'y a pas de mise en page, mais le CODE l'interroge —
    // le placement des panneaux mesure leur position pour ne pas sortir de l'ecran. Rendre des
    // zeros est honnete : le talon ne sait rien de la geometrie, et c'est test_rendu, dans un
    // vrai Chrome, qui la verifie. Ne pas la modeliser du tout faisait planter tout le script.
    getBoundingClientRect() {
      return { top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0, x: 0, y: 0 };
    },
    selectionStart: 0, selectionEnd: 0,
    setSelectionRange(d, f) { this.selectionStart = d; this.selectionEnd = f; },
    // Un vrai textarea sait se selectionner. Sans ça, le repli du presse-papier — le seul
    // chemin qui marche sur un telephone en http — levait avant d'avoir rien tente.
    select() { this.setSelectionRange(0, (this.value || "").length); },
    // scrollHeight simule : ~48 caracteres par ligne de 21 px, plus le rembourrage. Sans ca
    // ajusterHauteur() n'aurait rien a mesurer et le test ne verifierait rien.
    get scrollHeight() {
      const n = Math.max(1, Math.ceil((this.value || "").length / 48));
      return 15 + n * 21;
    },
    // La barre entoure le champ : sa hauteur suit celle du champ plus son rembourrage.
    // C'est la relation reelle du navigateur, modelisee pour que reserverPlace() ait
    // quelque chose a mesurer.
    get offsetHeight() {
      if (this.nom === "#saisie-barre") {
        return (parseInt(__cache["saisie"]?.style.height) || 36) + 22;
      }
      return parseInt(this.style.height) || 36;
    },
    querySelector(sel) {
      // Une vraie correspondance d abord : inventer un element pour un selecteur qui DEVRAIT
      // matcher rendait un objet sans gestionnaire, et le test echouait sur le talon plutot
      // que sur la page.
      const trouves = this.querySelectorAll(sel);
      if (trouves.length) return trouves[0];
      // L element invente devient un vrai ENFANT. Sans ça, une page qui cherche le corps
      // d une ligne puis y ajoute une pastille la posait dans un noeud flottant, et la
      // meme ligne interrogee ensuite ne la retrouvait jamais : le talon cassait la
      // chaine parent/enfant que la page tient pour acquise.
      if (!this._q[sel]) {
        this._q[sel] = elem(nom + sel);
        this._q[sel].className = sel.startsWith(".") ? sel.slice(1) : "";
        this.children.push(this._q[sel]);
      }
      return this._q[sel];
    },
    // Dans un vrai DOM, LIRE textContent concatene le texte des descendants et l ECRIRE
    // remplace tous les enfants. Le talon le gardait comme une chaine ordinaire : vider un
    // conteneur ne vidait rien, et chercher un mot dans un flux ne trouvait jamais ce que
    // les lignes portaient. Deux tests passaient donc pour de mauvaises raisons.
    get textContent() {
      // Poser innerHTML cree de vrais noeuds de texte dans un navigateur : leur contenu est
      // donc lisible par textContent. Sans ce depouillement, chercher un mot dans le flux ne
      // trouvait jamais rien — toutes les lignes de la page sont construites en innerHTML.
      const depuisHtml = this.innerHTML
        ? this.innerHTML.split("<").map(m => m.slice(m.indexOf(">") + 1)).join("")
        : "";
      return this._texte + depuisHtml
        + this.children.map(c => c.textContent || "").join("");
    },
    set textContent(v) {
      this._texte = v == null ? "" : String(v);
      if (this._texte === "") this.children.length = 0;
    },
    classList: {
      _s: new Set(),
      add(c) { this._s.add(c); }, remove(c) { this._s.delete(c); },
      contains(c) { return this._s.has(c); },
      toggle(c, v) { v === undefined ? (this._s.has(c) ? this._s.delete(c) : this._s.add(c))
                                     : (v ? this._s.add(c) : this._s.delete(c)); },
    },
  };
  return noeud;
}
// Les ids reellement presents dans le balisage. Un getElementById qui inventait un element
// pour n'importe quel id masquait les chemins de creation paresseuse : le code croyait avoir
// deja son panneau et ne l'initialisait jamais.
globalThis.__ids = new Set((globalThis.__html || "").match(/id="[^"]+"/g)
  ? (globalThis.__html.match(/id="[^"]+"/g) || []).map(s => s.slice(4, -1)) : []);
globalThis.document = {
  getElementById: id => __cache[id]
    || (__ids.has(id) ? (__cache[id] = elem("#" + id)) : null),
  createElement: t => elem("<" + t + ">"),
  createTextNode: t => ({ nom: "#texte", textContent: t, children: [] }),
  // Un vrai element : la boite de diagnostic s y accroche, et le test doit pouvoir
  // constater qu elle n y est PAS la plupart du temps — c est tout l enjeu.
  body: elem("<body>"),
  // La racine porte les variables CSS que le code pose — la hauteur du bouton « suivre »,
  // notamment. Sans elle, tout appel a setProperty levait.
  documentElement: Object.assign(elem("<html>"), {
    style: { proprietes: {}, setProperty(n, v) { this.proprietes[n] = v; },
             getPropertyValue(n) { return this.proprietes[n] ?? ""; } },
  }),
};
// Ce qu on cree et qu on accroche au corps devient trouvable par son id, et redevient
// introuvable quand on le retire. Sans ça, un element cree dynamiquement etait invisible au
// test : on ne pouvait affirmer ni sa presence ni son absence.
(() => {
  const corps = globalThis.document.body;
  // Le corps de page n est pas un champ de texte : sa hauteur ne se deduit pas d une valeur
  // saisie. Le getter simule des elements la calculait a 36 px, et rien ne pouvait etre
  // affirme sur la distance au bas — c est justement ce que « suivre » mesure.
  let hauteurCorps = 0;
  Object.defineProperty(corps, "scrollHeight", {
    get: () => hauteurCorps,
    set: (v) => { hauteurCorps = Number(v) || 0; },
    configurable: true,
  });
  const posee = corps.appendChild.bind(corps);
  corps.appendChild = (n) => {
    if (n && n.id) { __ids.add(n.id); __cache[n.id] = n; }
    const r = posee(n);
    if (n) n.remove = () => { __ids.delete(n.id); delete __cache[n.id];
                              corps.children = corps.children.filter(c => c !== n); };
    return r;
  };
  corps.prepend = corps.appendChild;
})();
// Une fenetre qu on peut DEPLACER : le bouton « suivre » se decide sur la distance au bas
// du document, et un test qui ne peut pas changer cette distance ne verifie rien.
globalThis.window = {
  innerHeight: 800, scrollY: 0,
  scrollTo(x, y) { globalThis.window.scrollY = y || 0; },
};
globalThis.innerHeight = 800;
globalThis.scrollY = 0;
// La page utilise requestAnimationFrame pour ne declencher une transition CSS qu'apres que
// l'element est dans le flux. Le talon l'execute TOUT DE SUITE : ce qui est asynchrone dans
// un navigateur doit rester observable dans un test, sinon on ne verifie que le premier
// etat. Ne pas le modeliser du tout faisait planter tout le script — un talon incomplet ne
// donne pas un test moins precis, il donne un test qui n'existe pas.
// Le stockage local, modelise. La page y garde l'historique des messages : sans lui, le
// try/catch avalait tout et l'historique n'etait jamais teste — un test vert sur une
// fonctionnalite absente. On modelise aussi le cas du stockage REFUSE (navigation privee),
// parce que la page doit continuer de marcher sans.
globalThis.__stockage = {};
globalThis.localStorage = {
  getItem(c) { return Object.prototype.hasOwnProperty.call(__stockage, c) ? __stockage[c] : null; },
  setItem(c, v) { __stockage[c] = String(v); },
  removeItem(c) { delete __stockage[c]; },
  clear() { for (const c of Object.keys(__stockage)) delete __stockage[c]; },
};
globalThis.requestAnimationFrame = f => { f(); return 1; };
globalThis.cancelAnimationFrame = () => {};
globalThis.document.querySelector = () => elem("main");
// Les ecouteurs de fenetre etaient JETES (() => {}), donc tout ce que la page fait au retour
// de veille, au retour du reseau ou a la restauration depuis le cache etait hors de portee
// des tests — precisement la partie qu'on ne peut pas verifier a la main sur un telephone.
// On les garde, et on les declenche.
globalThis.__ecouteurs = {};
globalThis.addEventListener = (nom, f) => { (globalThis.__ecouteurs[nom] ||= []).push(f); };
globalThis.declencher = (nom, ev) => {
  for (const f of globalThis.__ecouteurs[nom] || []) f(ev || {});
};
// Le micro, tel que le navigateur le donne. Le compteur retient les fois ou l autorisation
// a REELLEMENT ete reclamee : c est tout l enjeu, la question n etait jamais posee.
// Les alertes fortes : on est en train de PARLER, donc on ne regarde pas l ecran. Le test
// verifie qu on est prevenu autrement que par un texte.
globalThis.vibrations = [];
globalThis.microDemandes = 0;
globalThis.microAccorde = true;
// Les deux façons dont un micro peut etre la sans rien capter — et c est le defaut le plus
// couteux de tout le relais vocal : on parle trente secondes et on l apprend a l arrivee.
globalThis.microMuet = false;     // la piste existe mais elle est coupee
globalThis.microFini = false;     // la piste est morte (retour de veille)
// Le niveau que le micro « entend », sur l echelle de getByteTimeDomainData (128 = silence).
globalThis.niveauMicro = 40;
// Les notes jouees par les petits sons du micro, dans l ordre. C est tout ce qu on veut
// verifier : qu un son part au bon moment, et qu il MONTE a l ouverture, descend a la
// fermeture — le reste (l enveloppe, le timbre) ne ment a personne.
globalThis.notes = [];
// L etat d un contexte audio se regle : WebKit en cree « suspended » hors d un geste, et
// les laisse « interrupted » apres un passage en arriere-plan. contexteBloque dit que
// resume() ne le remet PAS en route — c est le cas qui faisait jeter un bon enregistrement.
globalThis.etatContexteAudio = "running";
globalThis.contexteBloque = false;
globalThis.contextesAudio = [];
globalThis.AudioContext = function () {
  const self = this;
  this.state = globalThis.etatContexteAudio;
  this.currentTime = 0;
  this.destination = { nom: "sortie" };
  this.close = () => { self.state = "closed"; return Promise.resolve(); };
  this.resume = () => {
    if (!globalThis.contexteBloque && self.state !== "closed") self.state = "running";
    return Promise.resolve();
  };
  globalThis.contextesAudio.push(this);
  this.createMediaStreamSource = () => ({ connect: () => {} });
  this.createOscillator = () => ({
    type: "", frequency: { setValueAtTime: (hz) => globalThis.notes.push(hz) },
    connect: () => {}, start: () => {}, stop: () => {},
  });
  this.createGain = () => ({
    gain: { setValueAtTime: () => {}, exponentialRampToValueAtTime: () => {} },
    connect: () => {},
  });
  this.createAnalyser = () => ({
    fftSize: 512,
    getByteTimeDomainData: (tampon) => {
      for (let i = 0; i < tampon.length; i++) tampon[i] = 128;
      if (globalThis.niveauMicro) tampon[0] = 128 + globalThis.niveauMicro;
    },
  });
};
// Ce que le navigateur emporte quand la page meurt. sendBeacon est le SEUL envoi qui
// survive a un depart, et c est ce qui rend a la parole sa derniere chance : le test retient
// ce qui est parti par la, et sait le faire refuser.
globalThis.balises = [];
globalThis.beaconRefuse = false;
// Combien de fois d affilee getUserMedia echoue avant d accepter, et avec quel nom d erreur.
// WebKit rend OverconstrainedError sur { audio: true } — qui ne contraint rien — quand sa
// session de capture n est pas revenue d un passage en arriere-plan.
globalThis.microRatesDAbord = 0;
globalThis.erreurMicro = "OverconstrainedError";
globalThis.navigator = {
  onLine: true,
  vibrate: (motif) => { globalThis.vibrations.push(motif); return true; },
  sendBeacon: (url, corps) => {
    globalThis.balises.push({ url, corps });
    return !globalThis.beaconRefuse;
  },
  mediaDevices: {
    getUserMedia: () => {
      globalThis.microDemandes++;
      if (globalThis.microRatesDAbord > 0) {
        globalThis.microRatesDAbord--;
        const e = new Error("Invalid constraint"); e.name = globalThis.erreurMicro;
        return Promise.reject(e);
      }
      if (!globalThis.microAccorde) {
        const e = new Error("refus"); e.name = "NotAllowedError";
        return Promise.reject(e);
      }
      // iOS, apres un aller-retour hors de l application, repond parfois ni oui ni non.
      if (globalThis.microSuspendu) return new Promise(() => {});
      // Une piste porte son etat : iOS rend un micro deja « muted » quand une autre
      // application le tient, et c est exactement le cas qu on veut pouvoir reproduire.
      // stop() le note : un flux qu on a abandonne doit avoir ete RENDU, pas oublie.
      const piste = { stop() { this.arretee = true; }, arretee: false,
                      muted: !!globalThis.microMuet,
                      readyState: globalThis.microFini ? "ended" : "live" };
      // Retenues : l'OS peut reprendre le micro APRES l'ouverture — c'est exactement ce qui
      // arrive quand le telephone passe sur une autre application — et un test doit pouvoir
      // tuer la piste en cours de route, pas seulement a l'ouverture.
      globalThis.pistesMicro.push(piste);
      const flux = { getTracks: () => [piste], getAudioTracks: () => [piste] };
      // Differe : le systeme rend le micro quand le test le decide — apres qu on a quitte la
      // page, par exemple, ce qui est exactement l enchainement a verifier.
      if (globalThis.microDiffere) {
        return new Promise(res => globalThis.microResolveurs.push(() => res(flux)));
      }
      return Promise.resolve(flux);
    },
  },
};
globalThis.document.visibilityState = "visible";
globalThis.envoyes = [];
// Chaque socket ouverte est retenue : un test de reconnexion doit pouvoir verifier
// COMBIEN ont ete ouvertes, pas seulement que la derniere existe.
globalThis.sockets = [];
globalThis.socketMuette = false;

// La synthese du navigateur. Stub volontairement bete : il ENREGISTRE ce qu'on lui demande
// de dire, parce que c'est la seule chose qu'on veuille verifier — qu'une phrase coupee en
// deux par le flux ne parte pas en deux morceaux incomprehensibles.
// Enregistrer ICI, transcrire LA-BAS. Les talons retiennent ce qui compte : le micro a-t-il
// ete reclame, l enregistreur a-t-il demarre et rendu un fichier, ce fichier est-il parti
// vers /audio — et ce que la page fait de la reponse.
globalThis.isSecureContext = true;
globalThis.enregistreurs = [];
globalThis.pistesMicro = [];
// recorderZombie reproduit l'onglet gele : l'enregistreur accepte stop() et ne rappelle
// JAMAIS onstop. C'est le cas qui bloquait le micro jusqu'au rechargement de la page, et
// aucun talon ne savait le produire — d'ou un bug invisible aux tests.
// (Pas d'accent grave dans ce fichier : le talon vit dans un template literal.)
globalThis.recorderZombie = false;
globalThis.microSuspendu = false;
globalThis.microDiffere = false;
globalThis.microResolveurs = [];
// start() peut jeter — flux deja inactif, session audio refusee. Il jetait hors de tout try.
globalThis.startEchoue = false;
globalThis.MediaRecorder = function (flux, opts) {
  const self = this;
  this.mimeType = (opts && opts.mimeType) || "audio/webm";
  // state et pas etat : c'est le nom du vrai MediaRecorder, et le code s'en sert pour
  // savoir si l'enregistrement tient encore debout.
  this.state = "inactive";
  this.start = () => {
    if (globalThis.startEchoue) { const e = new Error("flux inactif"); e.name = "InvalidStateError"; throw e; }
    self.state = "recording";
  };
  // Une tranche par seconde, a la demande du test. C est ce que fait start(1000) dans la
  // vraie vie, et c est ce qui permet a la page d avoir deja de quoi envoyer au moment ou
  // elle meurt — sans ça, le filet du depart n aurait rien a sauver et le test le louperait.
  this.tranche = (taille) => {
    if (self.ondataavailable) self.ondataavailable({ data: { size: taille || 50000, type: self.mimeType } });
  };
  this.stop = () => {
    if (globalThis.recorderZombie) return;        // gele : ni etat, ni donnees, ni onstop
    self.state = "inactive";
    if (self.ondataavailable) self.ondataavailable({ data: { size: 1234, type: self.mimeType } });
    if (self.onstop) self.onstop();
  };
  globalThis.enregistreurs.push(this);
};
globalThis.MediaRecorder.isTypeSupported = (t) => /webm/.test(t);
globalThis.Blob = function (parts, opts) {
  this.size = (parts || []).reduce((n, p) => n + ((p && p.size) || 0), 0);
  this.type = (opts && opts.type) || "";
};
globalThis.FormData = function () { this.champs = []; this.append = (n, v, f) => this.champs.push({ n, v, f }); };
// fetch : la page envoie, le test decide de la reponse. La liste requetes garde chaque appel.
globalThis.requetes = [];
globalThis.reponseAudio = { ok: true, status: 200, corps: { texte: "ok" } };
globalThis.audioEchoue = false;
// Quand il est vrai, l envoi ne repond pas tout de suite : le test a le temps d appuyer sur
// annuler, comme on le fait vraiment.
globalThis.audioLent = false;
// Le depot d'image : ce que le serveur rend, et les deux façons dont il peut ne pas le rendre.
globalThis.imagesRecues = [];
globalThis.imageEchoue = false;      // refus net, tout de suite
globalThis.imageMuette = false;      // la requete part et ne revient jamais
globalThis.cheminImage = "/home/x/.cache/claude-talk/images/20260101-120000-001.jpg";
globalThis.AbortController = function () {
  const self = this;
  this.signal = { aborted: false, ecouteurs: [] };
  this.abort = () => {
    self.signal.aborted = true;
    self.signal.ecouteurs.forEach((f) => f());
  };
};
// La synthese Azure, servie par /parler. Le drapeau azureMarche a false simule l absence de
// cle ou un service injoignable : la page doit se rabattre sur la voix du navigateur.
globalThis.azureMarche = true;
// Les deux façons dont /parler/preparer peut repondre 200 sans rien donner d exploitable.
// Derriere le proxy du tableau de bord, une session expiree rend une PAGE DE CONNEXION avec
// un 200 et du HTML : donnee telle quelle a l element audio, elle ne joue rien et la page
// reste muette sans jamais se rabattre sur la voix du navigateur.
globalThis.parlerRedirige = false;   // 200, mais redirige — ce n est plus notre serveur
globalThis.parlerSansCle = false;    // JSON valide, et pas de cle dedans
// La sonde de sante : la page demande au serveur HTTP s il est encore la quand la WebSocket
// n aboutit pas. C est ce qui distingue « l agent est arrete » de « je n ai plus de reseau ».
globalThis.santeHS = false;
// La reouverture d une conversation fermee par le tableau de bord. C est LE geste qui
// manquait : la session est fermee au bout de trente minutes sans activite, la page
// l ignore et boucle sur « connexion refusee » pendant que la reponse tient en un bouton.
globalThis.relanceRefuse = false;
// Les propositions en attente, telles que le serveur les rendrait, et ce que la page
// tranche dessus. Sans ce talon, ouvrir le panneau partait chercher un serveur absent.
globalThis.listeProps = [];
// Ce qui est deja tranche : le panneau le montre sous un trait, parce qu'ecarter prend un
// dixieme de seconde et se regrette la minute d'apres.
globalThis.traiteesProps = [];
globalThis.tranchees = [];
globalThis.fetch = (url, opts) => {
  globalThis.requetes.push({ url, opts });
  if (String(url).indexOf("/propositions.json") >= 0) {
    return Promise.resolve({ ok: true, status: 200, redirected: false,
                             headers: { get: () => "application/json" },
                             json: () => Promise.resolve({ liste: globalThis.listeProps,
                                                           traitees: globalThis.traiteesProps }) });
  }
  if (String(url).endsWith("/proposition")) {
    try { globalThis.tranchees.push(JSON.parse((opts || {}).body || "{}")); } catch (e) {}
    return Promise.resolve({ ok: true, status: 200, redirected: false,
                             headers: { get: () => "application/json" },
                             json: () => Promise.resolve({ ok: true, total: 0 }) });
  }
  if (String(url).indexOf("/api/talk/") >= 0) {
    return globalThis.relanceRefuse
      ? Promise.resolve({ ok: false, status: 500, redirected: false,
                          headers: { get: () => "application/json" },
                          json: () => Promise.resolve({ erreur: "trop de sessions ouvertes" }) })
      : Promise.resolve({ ok: true, status: 200, redirected: false,
                          headers: { get: () => "application/json" },
                          json: () => Promise.resolve({ ok: true, port: 7801 }) });
  }
  if (String(url).indexOf("sante=") >= 0) {
    return globalThis.santeHS
      ? Promise.reject(new Error("injoignable"))
      : Promise.resolve({ ok: true, status: 200, redirected: false,
                          headers: { get: () => "text/html" } });
  }
  // endsWith et pas une expression reguliere : ce stub vit dans un template literal, ou
  // chaque antislash est mange une fois de plus — /\/parler$/ y devenait un commentaire.
  if (String(url).endsWith("/parler/preparer") || String(url).endsWith("/parler")) {
    if (!globalThis.azureMarche) {
      return Promise.resolve({ ok: false, status: 503, redirected: false,
                               headers: { get: () => "application/json" },
                               json: () => Promise.resolve({ erreur: "pas de clé Azure" }) });
    }
    if (globalThis.parlerRedirige) {
      return Promise.resolve({ ok: true, status: 200, redirected: true,
                               headers: { get: () => "text/html; charset=utf-8" },
                               json: () => Promise.reject(new Error("ce n est pas du JSON")) });
    }
    if (globalThis.parlerSansCle) {
      return Promise.resolve({ ok: true, status: 200, redirected: false,
                               headers: { get: () => "application/json; charset=utf-8" },
                               json: () => Promise.resolve({ octets: 0 }) });
    }
    return Promise.resolve({ ok: true, status: 200, redirected: false,
                             headers: { get: () => "application/json; charset=utf-8" },
                             json: () => Promise.resolve({ cle: "abc123", octets: 9792, cache: false }),
                             blob: () => Promise.resolve({ size: 9792, type: "audio/mpeg" }) });
  }
  // Le depot d'une photo. imageMuette est le cas qu'on veut vraiment couvrir : une requete
  // qui ne revient JAMAIS. Sans delai maximum cote page, elle gele le composeur pour de bon —
  // c'est le defaut, et un test qui se contente d'une erreur franche ne le verrait pas.
  if (String(url).endsWith("/image")) {
    globalThis.imagesRecues.push(opts);
    if (globalThis.imageMuette) {
      const sig = opts && opts.signal;
      return new Promise((resoudre, rejeter) => {
        if (sig) sig.ecouteurs.push(() => {
          const e = new Error("abandon"); e.name = "AbortError"; rejeter(e);
        });
        // et rien d autre : aucune resolution n est jamais programmee.
      });
    }
    if (globalThis.imageEchoue) return Promise.reject(new Error("reseau coupe"));
    return Promise.resolve({ ok: true, status: 200, redirected: false,
                             headers: { get: () => "application/json; charset=utf-8" },
                             json: () => Promise.resolve({ chemin: globalThis.cheminImage }) });
  }
  if (String(url).endsWith("/audio") && globalThis.audioEchoue) {
    return Promise.reject(new Error("reseau coupe"));
  }
  if (String(url).endsWith("/audio") && globalThis.audioLent) {
    const sig = opts && opts.signal;
    return new Promise((resoudre, rejeter) => {
      const fin = setTimeout(() => resoudre({
        ok: true, status: 200, redirected: false,
        headers: { get: () => "application/json; charset=utf-8" },
        json: () => Promise.resolve(globalThis.reponseAudio.corps),
      }), 200);
      if (sig) sig.ecouteurs.push(() => {
        clearTimeout(fin);
        const e = new Error("abandon"); e.name = "AbortError"; rejeter(e);
      });
    });
  }
  const r = globalThis.reponseAudio;
  // Une reponse a des en-tetes et sait si elle a ete redirigee : c est ainsi que la page
  // distingue un vrai succes d une page de connexion rendue avec un 200.
  return Promise.resolve({
    ok: r.ok, status: r.status, redirected: !!r.redirige,
    headers: { get: (n) => (n.toLowerCase() === "content-type"
      ? (r.type || "application/json; charset=utf-8") : null) },
    json: () => Promise.resolve(r.corps),
  });
};
globalThis.URL = { createObjectURL: () => "blob:faux", revokeObjectURL: () => {} };
// L element audio. Il retient ce qu on lui donne a jouer — c est la seule chose a verifier :
// que le son vient bien d Azure et pas de la synthese du navigateur.
globalThis.joues = [];
// Tout ce qu on a DEMANDE de jouer, que le son soit sorti ou non. joues ne garde que ce qui
// est reellement parti dans le haut-parleur : la difference entre les deux listes est
// exactement le defaut que l utilisateur decrit — « j appuie, et rien ».
globalThis.tentatives = [];
// Chaque load(). Rendre la session audio sur iOS, c est vider le src PUIS recharger ; sans
// cette trace, un test ne distingue pas une session rendue d une session seulement oubliee.
globalThis.audioCharges = [];
// Les trois pannes d un element audio sur un telephone. Le talon ne savait que reussir, donc
// aucune des trois n etait testable — et ce sont elles qu on voit en vrai.
globalThis.audioRefuse = false;    // play() REJETE : le geste utilisateur est perime (iOS)
globalThis.audioUrlMorte = false;  // la source ne charge pas : onerror, et jamais onended
globalThis.audioSansFin = false;   // le son part et ne finit jamais : un flux qui cale
globalThis.Audio = function (src) {
  const self = this;
  this.src = src || "";
  this.ended = false;
  // paused, currentTime, duration : ce qu il faut pour que le bandeau de lecture existe
  // vraiment. Un talon ou pause() ne fait rien laisserait passer un bouton pause decoratif.
  this.paused = true;
  this.currentTime = 0;
  this.duration = 12;
  this.pause = () => { self.paused = true; };
  // Rendre la session audio : sur iOS, un element en pause avec une source chargee garde la
  // categorie « lecture », et le micro ouvert par-dessus capte du silence. Le talon doit donc
  // savoir se vider, sinon le test ne verrait pas la difference.
  this.removeAttribute = (n) => { if (n === "src") self.src = ""; };
  this.load = () => { globalThis.audioCharges.push(self.src); };
  this.play = () => {
    // Ce qu on joue est le src DU MOMENT : l element est reutilise, son src change.
    globalThis.tentatives.push(self.src);
    // Hors de la foulee d un geste, Safari REJETTE la promesse. Le code qui ne regarde que
    // onerror ne voit rien passer : c est a la promesse qu il faut s accrocher.
    if (globalThis.audioRefuse) {
      const e = new Error("play() hors geste utilisateur");
      e.name = "NotAllowedError";
      return Promise.reject(e);
    }
    // Une cle expiree rend un 404 : l element leve onerror et ne jouera jamais rien.
    if (globalThis.audioUrlMorte) {
      setTimeout(() => { if (self.onerror) self.onerror(new Error("404")); }, 0);
      return Promise.resolve();
    }
    globalThis.joues.push(self.src);
    self.paused = false;
    // Un flux qui cale : la lecture a commence, et onended n arrivera jamais. Tout ce qui
    // attend la fin de la lecture pour repartir reste alors bloque pour de bon.
    if (globalThis.audioSansFin) return Promise.resolve();
    // Un son en pause ne se termine pas tout seul : sans ce garde-fou, le talon declarerait
    // la lecture finie une boucle plus tard et le bandeau disparaitrait sous le doigt.
    setTimeout(() => {
      if (self.paused) return;
      self.ended = true; if (self.onended) self.onended();
    }, 0);
    return Promise.resolve();
  };
};
// localStorage : ce qui survit a la page. Un simple dictionnaire suffit.
globalThis.__stock = {};
// Un quota plein, et c est le point : localStorage tient environ cinq megaoctets, et une
// fois plein il LEVE a chaque ecriture suivante. Le talon ne savait que reussir, donc un
// historique gele pour de bon n etait pas testable.
globalThis.stockPlein = 0;   // 0 = illimite ; sinon, refuse au-dela de N caracteres
globalThis.localStorage = {
  getItem: (k) => (k in globalThis.__stock ? globalThis.__stock[k] : null),
  setItem: (k, v) => {
    if (globalThis.stockPlein && String(v).length > globalThis.stockPlein) {
      const e = new Error("quota depasse"); e.name = "QuotaExceededError"; throw e;
    }
    globalThis.__stock[k] = String(v);
  },
  removeItem: (k) => { delete globalThis.__stock[k]; },
  clear: () => { globalThis.__stock = {}; },
  key: (i) => Object.keys(globalThis.__stock)[i] ?? null,
  get length() { return Object.keys(globalThis.__stock).length; },
};

globalThis.dit = [];
globalThis.SpeechSynthesisUtterance = function (t) { this.text = t; };
globalThis.speechSynthesis = {
  getVoices: () => [{ lang: "fr-FR", name: "Amelie", localService: true },
                    { lang: "en-US", name: "Samantha", localService: true }],
  addEventListener: () => {},
  speak(u) {
    if ((u.text || "").trim()) globalThis.dit.push(u.text.trim());
    globalThis.__enFile.push(u);
  },
  // cancel() declenche onend sur ce qui etait en file — c est le vrai navigateur, et c est
  // le piege : relancer une lecture annonçait la fin de la precedente, donc rangeait le
  // bandeau a l instant meme ou le son repartait.
  cancel() {
    globalThis.dit.push("[coupe]");
    const file = globalThis.__enFile.splice(0);
    file.forEach(u => { if (u.onend) u.onend(); });
  },
  // La synthese du navigateur sait se suspendre : le bandeau doit s en servir quand Azure
  // est muet, sinon le bouton pause ne marcherait que la moitie du temps.
  pause() { globalThis.synthEtat.push("pause"); },
  resume() { globalThis.synthEtat.push("reprise"); },
};
globalThis.synthEtat = [];
globalThis.__enFile = [];
globalThis.WebSocket = function () {
  // CONNECTING, comme dans un navigateur : une socket neuve n'est pas immediatement
  // utilisable. Le test la promeut explicitement en OPEN quand il veut simuler la reussite
  // de la connexion — sinon on testerait un comportement impossible.
  this.readyState = 0;
  // Une socket qui MENT : readyState a OPEN, et pourtant rien ne part. C'est le cas reel —
  // telephone verrouille, reseau qui bascule — et send() ne jette pas : il remplit un
  // tampon. bufferedAmount est la seule chose qui le dise.
  this.bufferedAmount = 0;
  this.send = (d) => {
    if (this.readyState !== 1) throw new Error("socket fermee");
    if (globalThis.socketMuette) { this.bufferedAmount += d.length; return; }
    globalThis.envoyes.push(JSON.parse(d));
  };
  this.close = () => { this.readyState = 3; };
  this.addEventListener = () => {};
  globalThis.sockets.push(this);
};
globalThis.WebSocket.OPEN = 1;
// hostname, et pas seulement host : le code s'en sert pour savoir si l'on est ASSIS devant
// la machine qui parle. Les cas forcent « socle » quand ils veulent l'autre situation.
globalThis.recharges = 0;
globalThis.location = { host: "socle:7788", hostname: "socle",
                        protocol: "https:", pathname: "/",
                        reload: () => { globalThis.recharges++; } };
`;

const CAS = fs.readFileSync(path.join(__dirname, "test_front_cas.js"), "utf8");


// Le HTML brut est expose au contexte : l'etat initial des elements (attribut `hidden`,
// classes) vit dans le balisage, pas dans le stub, et c'est la qu'il faut le verifier.
globalThis.__html = source;
vm.runInThisContext(STUB + page + CAS, { filename: "test_front.js" });
