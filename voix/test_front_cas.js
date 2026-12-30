// Un compteur unique pour les evenements de test. Les numeros ecrits a la main rendaient
// chaque section dependante de l'ordre des autres : `dejaVu` rejette un numero deja depasse,
// donc inserer une section avec de gros numeros cassait silencieusement toutes celles d'apres.
// Toujours au-dessus de ce que la page a deja vu : sinon `dejaVu` rejette l'evenement et la
// section echoue pour une raison qui n'a rien a voir avec ce qu'elle teste.
let __n = 0;
const emettre = e => {
  __n = Math.max(__n + 1, (typeof vuJusqua === 'number' ? vuJusqua : 0) + 1);
  return recevoir(Object.assign({ n: __n, h: '12:00:00' }, e));
};

// Les cas de test du front. Fichier separe, et c'est le point : tant qu'ils vivaient dans
// un template literal de test_front.js, chaque antislash y etait mange une fois de plus —
// `\b` devenait un retour arriere, `\/` une simple barre oblique, et une regex parfaitement
// correcte se transformait en erreur de syntaxe. Ca s'est produit quatre fois.
//
// Ici, c'est du JavaScript ordinaire : ce qu'on ecrit est ce qui s'execute.
//
// Charge et concatene par test_front.js — ne pas lancer directement.


let ok = true, faits = 0;
const dire = (bon, texte) => {
  faits++; ok = ok && bon;
  console.log('  ' + (bon ? 'OK  ' : 'ECHEC') + ' ' + texte);
};
const titre = t => console.log('\n=== ' + t + ' ===');
const restants = () => JSON.stringify([...encours.keys()]);

// ---- cycle de vie des indicateurs -------------------------------------------------------
titre('cycle de vie : rien ne doit rester a tourner');
const suite = (nom, evs, attendu) => {
  encours.clear();
  for (const k in echeances) clearTimeout(echeances[k]);
  evs.forEach(e => ajouter(Object.assign({ t: 0, h: '12:00:00' }, e)));
  dire(restants() === JSON.stringify(attendu),
       nom + ' -> ' + restants() + (restants() === JSON.stringify(attendu)
         ? '' : ' (attendu ' + JSON.stringify(attendu) + ')'));
};
suite('tour nominal complet', [
  { genre: 'partiel', texte: 'renomme la' },
  { genre: 'partiel', texte: 'renomme la variable' },
  { genre: 'toi', texte: 'renomme la variable' },
  { genre: 'pensee', texte: 'voyons', suite: true },
  { genre: 'outil', nom: 'Read', cible: 'config.py', id: 't1' },
  { genre: 'resultat', texte: '...', id: 't1' },
  { genre: 'texte', texte: 'fait', suite: true },
  { genre: 'tour', actions: 1 },
], []);
suite('outil en echec', [
  { genre: 'outil', nom: 'Bash', cible: 'npm test', id: 't1' },
  { genre: 'resultat', texte: 'exit 1', id: 't1', echec: true },
  { genre: 'tour', actions: 1 },
], []);
suite('interruption : outil sans resultat', [
  { genre: 'outil', nom: 'Bash', cible: 'sleep 300', id: 't1' },
  { genre: 'arret', texte: 'arrete' },
], []);
suite('reflexion reprise entre deux outils', [
  { genre: 'pensee', texte: 'a', suite: true },
  { genre: 'outil', nom: 'Read', cible: 'a.py', id: 't1' },
  { genre: 'resultat', texte: 'x', id: 't1' },
  { genre: 'pensee', texte: 'b', suite: true },
  { genre: 'outil', nom: 'Read', cible: 'b.py', id: 't2' },
  { genre: 'resultat', texte: 'y', id: 't2' },
  { genre: 'tour', actions: 2 },
], []);
suite('outil encore en vol : doit tourner', [
  { genre: 'outil', nom: 'Bash', cible: 'npm test', id: 't1' },
], ['outil:t1']);

// ---- filtres regroupes en familles ------------------------------------------------------
titre('filtres par famille');
dire(GROUPES.length === 4, GROUPES.length + ' familles : '
     + GROUPES.map(f => f.nom).join(', '));
dire(barre.children.length === GROUPES.length,
     'une liste deroulante par famille (' + barre.children.length + ')');

// chaque genre declare porte un libelle ET une explication
const tousGenres = GROUPES.flatMap(f => f.genres);
dire(tousGenres.every(e => e.lib && e.quoi),
     tousGenres.length + ' genres, tous avec libelle et explication');
dire(tousGenres.every(e => LIB[e.g] === e.lib),
     'les libelles de badge derivent des familles (source unique)');
dire(new Set(tousGenres.map(e => e.g)).size === tousGenres.length,
     'aucun genre declare dans deux familles');

// Le defaut : les genres qui repetent ou qui bruitent sont decoches.
const caches = tousGenres.filter(e => e.cache).map(e => e.g).sort();
// Dix genres, et chacun pour une raison differente : le journal technique et l etat du micro
// changent souvent sans rien raconter de la conversation ; la transcription en cours et le
// texte retenu sont deja SOUS LES YEUX dans la barre de saisie, donc la ligne du flux ne fait
// que les repeter au moment le plus charge ; la sortie des outils est simplement enorme.
// Puis la machinerie : le bilan chiffre d un tour, les ordres executes ici (« micro mis en
// veille apres 20 min de silence »), et ce que le harnais s insere a lui-meme.
// Les deux derniers sont des RECITS DE LA MACHINE SUR ELLE-MEME, et c est pire : « modele »
// raconte un reglage que le selecteur du haut porte deja (et dont le cas le plus frequent,
// l emprunt d un tour, se rend tout seul — une ligne pour un changement que personne n avait
// demande), « attente_fond » raconte la decision de ne pas parler tout de suite, alors que ce
// qu elle attend est deja dans le panneau des taches de fond, en plus detaille.
// « attente_quota » est du meme bois : un etat publie pour le superviseur du dehors, redit
// toutes les cinq minutes pendant une attente qui peut durer trois heures — et la ligne
// « reprise auto » du flux l annonce deja, en francais et avec l heure.
// Sur un telephone ils s intercalent entre deux choses a lire sans rien apprendre a qui ecoute.
// Tous restent disponibles dans les filtres, pour relire apres coup.
dire(JSON.stringify(caches) === JSON.stringify(
       ['attente_fond', 'attente_quota', 'dictee', 'log', 'micro', 'modele', 'ordre',
        'partiel', 'resultat', 'systeme', 'tour']),
     'decoches par defaut : ' + caches.join(', '));
dire(!actifs.has('dictee'), 'le texte retenu n apparait pas dans le flux au demarrage');
dire(tousGenres.some(e => e.g === 'dictee'),
     'mais il reste proposé dans les filtres : decoche n est pas supprime');
dire(caches.every(g => !actifs.has(g)), 'et ils ne sont effectivement pas actifs');

// Un filtre masque le ROUTINIER, jamais l anormal. Le bilan d un tour est decoche par defaut,
// mais c est aussi la seule ligne qui porte « pourquoi ca s est arrete » : la masquer rendrait
// un tour coupe parfaitement muet, la panne meme qu on vient de faire parler.
flux.children.length = 0; dernier = null; vuJusqua = 0;
ajouter({ n: 650, genre: 'tour', actions: 3, duree: 12, h: '12:00:00' });
const tourNormal = flux.children[flux.children.length - 1];
dire(tourNormal.style.display === 'none',
     'le bilan d un tour qui s est bien passe ne s affiche plus de lui-meme');
ajouter({ n: 651, genre: 'tour', actions: 0, duree: 0, h: '12:00:01',
          pourquoi: "je n ai rien produit du tout" });
const tourCoupe = flux.children[flux.children.length - 1];
dire(tourCoupe.style.display === '',
     'mais un tour qui dit POURQUOI il s est arrete reste visible, filtre ou pas');
ajouter({ n: 652, genre: 'tour', actions: 1, h: '12:00:02', erreurs: ['429'] });
dire(flux.children[flux.children.length - 1].style.display === '',
     'et un tour qui porte une erreur aussi');
appliquerFiltres();
dire(tourCoupe.style.display === '' && tourNormal.style.display === 'none',
     'et cela tient quand on retouche les filtres, pas seulement a la creation');
flux.children.length = 0; dernier = null; vuJusqua = 0;

// le compteur de la famille se lit sans l ouvrir.
// Le total est DEDUIT de la declaration, jamais ecrit a la main : ajouter un genre a la
// famille faisait echouer quatre verifications qui ne parlaient pas de lui, et le vrai
// defaut — un compteur qui ne suit pas — disparaissait dans ce bruit.
const famTravail = barre.children[1];
const resumeTravail = famTravail.children[0];
const nTravail = GROUPES[1].genres.length;
const masquesTravail = GROUPES[1].genres.filter(e => e.cache).length;
dire(resumeTravail.children[1].textContent === (nTravail - masquesTravail) + '/' + nTravail,
     'compteur de « Travail » : ' + resumeTravail.children[1].textContent
     + ' (resultat masque)');

// decocher une case masque les lignes du flux
flux.children.length = 0; dernier = null; vuJusqua = 0;
ajouter({ n: 700, genre: 'outil', nom: 'Read', cible: 'a.py', h: '12:00:00' });
const ligneOutil = flux.children[flux.children.length - 1];
dire(ligneOutil.style.display === '', 'une ligne « outil » est visible au depart');
const panneauTravail = famTravail.children[1];
const caseOutil = panneauTravail.children.find(
  c => c.children.some(x => x.textContent === 'actions')).children[0];
caseOutil.checked = false; caseOutil.onchange();
dire(ligneOutil.style.display === 'none', 'decochee, la ligne disparait');
dire(resumeTravail.children[1].textContent === (nTravail - masquesTravail - 1) + '/' + nTravail,
     'et le compteur suit : ' + resumeTravail.children[1].textContent);
caseOutil.checked = true; caseOutil.onchange();
dire(ligneOutil.style.display === '', 'recochee, elle revient');

// tout / rien
const [btnTout, btnRien] = panneauTravail.children[panneauTravail.children.length - 1].children;
btnRien.onclick();
dire(resumeTravail.children[1].textContent === '0/' + nTravail, '« rien » coupe la famille entiere');
dire(resumeTravail.classList.contains('vide'), 'et la pastille se marque vide');
btnTout.onclick();
dire(resumeTravail.children[1].textContent === nTravail + '/' + nTravail, '« tout » la rallume entiere');
dire(resumeTravail.classList.contains('pleine'), 'et la pastille se marque pleine');
btnRien.onclick(); btnTout.onclick();

// ---- l'heure de l'horloge ---------------------------------------------------------------
titre('colonne de gauche');
ajouter({ genre: 'toi', texte: 'salut', t: 812.4, h: '14:23:07' });
const dern = flux.children[flux.children.length - 1].innerHTML;
dire(dern.includes('14:23:07'), 'affiche l heure de l horloge');
dire(!dern.includes('812.4</div>'), 'n affiche plus les secondes depuis le lancement');
dire(dern.includes('812.4 s apres le lancement')
     || dern.includes('812.4 s après le lancement'), 'garde l ecoule en infobulle');
ajouter({ genre: 'log', source: 'x', texte: 'y', t: 1 });
dire(!/undefined/.test(flux.children[flux.children.length - 1].innerHTML),
     'pas de undefined quand l heure manque');

// ---- les mots ---------------------------------------------------------------------------
titre('bandeau de cogitation');
dire(MOTS.length >= 30, MOTS.length + ' mots (30 demandes au minimum)');
dire(new Set(MOTS).size === MOTS.length, 'aucun doublon dans la liste');
dire(MOTS.every(m => m.length <= 17), 'aucun mot trop long pour le bandeau');
sac = [];
const tour = [];
for (let i = 0; i < MOTS.length; i++) tour.push(motSuivant());
dire(new Set(tour).size === MOTS.length, 'un tour de sac passe les ' + MOTS.length + ' mots');
let repet = 0, prec = null;
for (let i = 0; i < 20000; i++) { const m = motSuivant(); if (m === prec) repet++; prec = m; }
dire(repet === 0, '0 repetition immediate sur 20000 tirages (obtenu ' + repet + ')');

// ---- la fin de la parole ne commet rien -------------------------------------------------
titre('finir de parler ne declenche aucun envoi');
socket = new WebSocket(); socket.readyState = 1; envoyes.length = 0;
champ.value = ''; fermerDictee(null);
emettre({ genre: 'ecoute', actif: false, parle: true });
emettre({ genre: 'partiel', texte: 'relis ce fichier', final: true });
emettre({ genre: 'ecoute', actif: true, delai: 5, fin: Date.now() + 5000, min: 5, max: 12 });
dire(envoyes.length === 0,
     'le silence qui suit la parole n envoie rien : ' + JSON.stringify(envoyes));
dire(champ.value === 'relis ce fichier',
     'ce qui a ete dit attend dans la barre : ' + JSON.stringify(champ.value));
dire(!document.getElementById('compte'),
     'et aucune pastille ne promet un envoi qui n aura pas lieu');
fermerDictee(null); champ.value = '';

// ---- selecteur d effort -----------------------------------------------------------------
titre('selecteur d effort');
remplirEfforts([{ cle: 'low', libelle: 'minimal' }, { cle: 'xhigh', libelle: 'tres eleve' },
                { cle: 'max', libelle: 'maximum' }], 'xhigh');
dire(/value="max"/.test(selEffort.innerHTML), 'les niveaux sont proposes');
dire(selEffort.value === 'xhigh', 'le niveau courant est preselectionne');
ajouter({ genre: 'effort', cle: 'max', libelle: 'maximum', h: '12:00:00' });
dire(selEffort.value === 'max', 'un changement annonce par le serveur met a jour');
debutTravail = Date.now(); majTravail();
dire(selEffort.disabled === true, 'tache en cours : selecteur verrouille');
debutTravail = null; majTravail();
dire(selEffort.disabled === false, 'tache finie : selecteur rendu');

// ---- un reglage se lit EN HAUT, il ne s intercale pas dans la lecture ---------------------
// Ce qui serait casse pour moi : je relis une conversation et je tombe, en bas d un echange,
// sur une ligne « Opus 5 » que je n ai jamais demandee — c est un emprunt d un tour qui s est
// rendu tout seul. Elle ne m apprend rien au moment ou elle passe, et elle prend la place
// d une chose a lire. L information reste, mais la ou elle dure : le selecteur du haut.
titre('modele et effort : en surbrillance en haut, pas une ligne dans le chat');
remplirModeles([{ cle: 'opus', libelle: 'Opus 5' }, { cle: 'haiku', libelle: 'Haiku 5.5' },
                { cle: 'fable', libelle: 'Fable 5.2' }], 'opus', 'opus');
dire(selModele.className === '',
     'au demarrage le modele est celui de la session : rien ne s allume');

emettre({ genre: 'modele', cle: 'haiku', libelle: 'Haiku 5.5', temporaire: true });
dire(selModele.value === 'haiku', 'le selecteur du haut porte le modele courant');
dire(selModele.className === 'temporaire', 'un emprunt d un tour s allume en « temporaire »');
dire(/revient à Opus 5/.test(selModele.title),
     'et l infobulle dit vers quoi ca revient : ' + selModele.title);

const ligneModele = dernier;
dire(ligneModele.dataset.g === 'modele', 'la ligne existe toujours dans le flux');
dire(!actifs.has('modele') && ligneModele.style.display === 'none',
     'mais elle n est pas affichee : decoche n est pas supprime, et le chat reste propre');

emettre({ genre: 'modele', cle: 'opus', libelle: 'Opus 5', temporaire: false });
dire(selModele.className === '',
     'le modele rendu a la fin du tour eteint la surbrillance — rien a lire, rien a faire');

emettre({ genre: 'modele', cle: 'fable', libelle: 'Fable 5.2', temporaire: false });
dire(selModele.className === 'ecart',
     'un changement qui DURE s allume autrement : lui ne se rendra pas tout seul');
dire(/Opus 5/.test(selModele.title),
     'et dit sur quoi la session avait demarre : ' + selModele.title);

// L effort : meme reference, meme surbrillance. La liste garde les quatre cles des sections
// suivantes — une option absente ferait retomber `value` a vide, et le test d apres echouerait
// pour une raison qui n a rien a voir avec lui.
remplirEfforts([{ cle: 'low', libelle: 'minimal' }, { cle: 'high', libelle: 'eleve' },
                { cle: 'xhigh', libelle: 'tres eleve' }, { cle: 'max', libelle: 'maximum' }],
               'high', 'high');
dire(selEffort.className === '', 'l effort de depart ne s allume pas non plus');
emettre({ genre: 'effort', cle: 'max', libelle: 'maximum' });
dire(selEffort.className === 'ecart', 'un effort qui s ecarte du depart s allume');
dire(/eleve/.test(selEffort.title), 'et nomme le niveau de depart : ' + selEffort.title);
emettre({ genre: 'effort', cle: 'high', libelle: 'eleve' });
dire(selEffort.className === '', 'revenu au depart, il s eteint');

// Le verrou pendant un tour passe devant l ecart : c est la reponse a « pourquoi ce menu ne
// s ouvre pas », et elle est plus urgente qu une couleur.
emettre({ genre: 'effort', cle: 'max', libelle: 'maximum' });
debutTravail = Date.now(); majTravail();
dire(/tâche en cours/.test(selEffort.title),
     'pendant un tour, l infobulle explique d abord le verrou : ' + selEffort.title);
dire(selEffort.className === 'ecart', 'sans eteindre l ecart, qui reste vrai');
debutTravail = null; majTravail();
emettre({ genre: 'effort', cle: 'high', libelle: 'eleve' });

// ---- cout d un tour ---------------------------------------------------------------------
titre('ecart de fenetre accroche au tour');
ajouter({ genre: 'tour', actions: 3, duree: 42, jetons: 12400, h: '18:50:01' });
const cTour = ligneTour.querySelector('.corps');
const n0 = cTour.children.length;
completerTour({ ecarts: [{ cle: '5h', delta: 1, pct: 31 }], texte: '5h +1 pt (31 %)' });
dire(cTour.children.length === n0 + 1, 'un seul element ajoute a la ligne existante');
completerTour({ ecarts: [{ cle: '5h', delta: 5, pct: 36 }], texte: 'x' });
dire(cTour.children.length === n0 + 1, 'une seconde mesure ne double pas l affichage');
ajouter({ genre: 'tour', actions: 1, h: '18:51:00' });
completerTour({ ecarts: [{ cle: '5h', delta: 0, pct: 31 }], texte: '5h +-0 pt (31 %)' });
dire(ligneTour.querySelector('.corps').children[0].className === 'fenetre nul',
     'un ecart nul est grise, pas cache');
ligneTour = null;
let leve = false;
try { completerTour({ ecarts: [], texte: 'x' }); } catch (e) { leve = true; }
dire(!leve, 'sans ligne de tour, la mesure se perd sans exception');

// ---- dictee dans la barre ---------------------------------------------------------------
titre('dictee dans la barre de saisie');
// Une dictee doit etre OUVERTE pour ecrire : c'est ce qui permet d'ignorer une transcription
// arrivant apres l'envoi du tour. Ecrire hors dictee ne doit rien faire.
champ.value = ''; champ.oninput();
poserDictee('perdu dans le vide', false);
dire(champ.value === '', 'hors dictee, rien ne s ecrit : ' + JSON.stringify(champ.value));

ouvrirDictee();
poserDictee('renomme la vari', false);
dire(champ.value === 'renomme la vari', 'le texte s ecrit a mesure');
poserDictee('renomme la variable', false);
dire(champ.value === 'renomme la variable',
     'les partielles se remplacent, elles ne s empilent pas');
poserDictee('renomme la variable.', true);
dire(champ.value === 'renomme la variable.' && dicteeOuverte === true,
     'un segment final se fige mais NE clot PAS la dictee : la phrase peut continuer');
poserDictee(' et lance les tests', false);
dire(champ.value === 'renomme la variable. et lance les tests',
     'la suite s ecrit derriere le segment fige : ' + champ.value);

champ.value = 'corrige a la main'; champ.oninput();
ouvrirDictee();
poserDictee('et ajoute un test', false);
dire(champ.value === 'corrige a la main et ajoute un test',
     'une dictee s ajoute a une correction tapee, elle ne l ecrase pas');
viderDictee();
dire(champ.value === 'corrige a la main', 'envoi direct : la barre retrouve la correction');

// ---- pas de duplication au rejeu d histoire ---------------------------------------------
titre('rejeu d histoire : aucune duplication');
flux.children.length = 0; dernier = null; vuJusqua = 0;
const histoire = [
  { n: 1, genre: 'config', valeurs: { projet: '/x' }, h: '12:00:00' },
  { n: 2, genre: 'micro', actif: true, h: '12:00:01' },
  { n: 3, genre: 'toi', texte: 'ma phrase', h: '12:00:02' },
  { n: 4, genre: 'tour', actions: 1, h: '12:00:03' },
];
histoire.filter(ev => !dejaVu(ev)).forEach(ajouter);
const apres1 = flux.children.length;
// Une de moins que l histoire : « config » ne pose plus de carte, il ne fait plus que
// nommer la fenetre. Le compte qui suit est celui qui compte — aucune duplication.
dire(apres1 === histoire.length - 1, 'premier rendu : ' + apres1 + ' lignes');
// la page se rebranche : le serveur renvoie TOUTE l histoire
histoire.filter(ev => !dejaVu(ev)).forEach(ajouter);
dire(flux.children.length === apres1, 'reconnexion : aucune ligne ajoutee');
// et une troisieme fois, comme dans le bug rapporte
histoire.filter(ev => !dejaVu(ev)).forEach(ajouter);
dire(flux.children.length === apres1, 'troisieme reconnexion : toujours rien');
// un evenement neuf passe bien
histoire.push({ n: 5, genre: 'voix', texte: 'c est parti', h: '12:00:04' });
histoire.filter(ev => !dejaVu(ev)).forEach(ajouter);
dire(flux.children.length === apres1 + 1, 'un evenement neuf est bien affiche');
// deux sockets vivantes envoyant le meme evenement
dire(dejaVu({ n: 5, genre: 'voix' }) === true, 'un evenement deja vu est rejete');

// ---- lignes rejouees du passe -----------------------------------------------------------
titre('historique rejoue a la reprise');
flux.children.length = 0; dernier = null; encours.clear(); actionsTour = 0;
ajouter({ n: 10, genre: 'reprise', texte: '382 lignes rechargees', h: '12:00:00' });
ajouter({ n: 11, genre: 'outil', nom: 'Bash', cible: 'ls', passe: true, h: '12:00:00' });
ajouter({ n: 12, genre: 'toi', texte: 'une vieille phrase', passe: true, h: '12:00:00' });
const lPasse = flux.children[1];
dire(lPasse.className.split(' ').includes('passe'),
     'une ligne rejouee est marquee passe (' + lPasse.className + ')');
dire(restants() === '[]', 'un outil rejoue n allume aucun indicateur');
dire(actionsTour === 0, 'les outils du passe ne gonflent pas le compteur d actions');
ajouter({ n: 13, genre: 'outil', nom: 'Read', cible: 'a.py', id: 'vif', h: '12:00:01' });
dire(actionsTour === 1, 'un outil en direct compte, lui');
dire(restants() === '["outil:vif"]', 'et il allume bien son indicateur');

// ---- le champ suit ce qu on y met -------------------------------------------------------
titre('hauteur du champ de saisie');
const hauteur = () => parseInt(champ.style.height);

champ.value = ''; ajusterHauteur();
const vide = hauteur();
dire(vide === HAUTEUR_MINI,
     'vide : hauteur minimale (' + vide + ' px, constante ' + HAUTEUR_MINI + ')');
dire(champ.classList.contains('une-ligne'), 'et la pastille est ronde');

champ.value = 'renomme la variable qui gere le silence';
ajusterHauteur();
dire(hauteur() === HAUTEUR_MINI, 'une phrase courte tient sur une ligne (' + hauteur() + ' px)');

// une longue dictee, comme quand on parle trop longtemps
champ.value = 'a'.repeat(400);
ajusterHauteur();
const grand = hauteur();
dire(grand > vide, 'un long texte fait grandir le champ (' + grand + ' px)');
dire(!champ.classList.contains('une-ligne'), 'et le coin devient sobre');

// Le plafond : 55 % de 800 px = 440 px. Releve de 40 a 55 % — une longue dictee doit se
// relire sans naviguer, et c est exactement ce qu on fait juste avant d envoyer.
champ.value = 'a'.repeat(20000);
ajusterHauteur();
dire(hauteur() === 440, 'plafonne a 55 % de la fenetre (' + hauteur() + ' px)');
dire(champ.style.overflowY === 'auto',
     'et au plafond la gouttiere apparait : le texte reste atteignable au defilement');

// et il redescend, ce que « height:auto » d abord rend possible
champ.value = 'court';
ajusterHauteur();
dire(hauteur() === HAUTEUR_MINI, 'efface : il redescend a sa taille d origine (' + hauteur() + ' px)');
dire(champ.classList.contains('une-ligne'), 'la pastille redevient ronde');

// la barre grandit : le flux doit reculer, sinon elle recouvre les dernieres lignes
champ.value = 'a'.repeat(400); ajusterHauteur();
const recul = parseInt(zoneFlux.style.paddingBottom);
champ.value = ''; ajusterHauteur();
const recul0 = parseInt(zoneFlux.style.paddingBottom);
dire(recul > recul0, 'le flux recule quand la barre grandit (' + recul0 + ' -> ' + recul + ' px)');

// la dictee ecrit sans oninput : elle doit ajuster quand meme
champ.value = ''; champ.oninput(); ajusterHauteur();
ouvrirDictee();
poserDictee('a'.repeat(300), false);
dire(hauteur() > 36, 'une dictee longue fait grandir le champ (' + hauteur() + ' px)');
viderDictee();
dire(hauteur() === HAUTEUR_MINI, 'et l envoi le remet a plat (' + hauteur() + ' px)');

// Entree envoie au lieu d inserer un retour a la ligne
let soumis = false;
const vraiSubmit = composer.onsubmit;
composer.requestSubmit = () => { soumis = true; };
let empeche = false;
champ._declenche('keydown', { key: 'Enter', shiftKey: false, preventDefault: () => { empeche = true; } });
dire(soumis && empeche, 'Entree envoie et n insere pas de retour a la ligne');
soumis = false;
champ._declenche('keydown', { key: 'Enter', shiftKey: true, preventDefault: () => {} });
dire(!soumis, 'Maj+Entree passe a la ligne sans envoyer');

// ---- rien ne part sans l appui ----------------------------------------------------------
// Le vrai defaut vecu : on dicte, et la phrase s envoie toute seule pendant qu on se relit.
// « retenir » etait le pansement — une case a cocher qu il fallait penser a cocher AVANT de
// parler. On l a retiree en retirant ce qu elle protegeait : plus aucun chemin n envoie.
titre('une phrase dictee attend l appui sur « envoyer »');
socket = new WebSocket(); socket.readyState = 1;
envoyes.length = 0; enAttente = []; champ.value = '';

dire(!/id="retenir"/.test(__html), 'le bouton « retenir » a quitte le balisage');
dire(!/id="delai"/.test(__html), 'le reglage « quand partir » aussi : il ne reglait plus rien');
dire(!/id="compte"|id="reste"|id="envoi-vite"/.test(__html),
     'et le decompte « envoyer ... », qui s affichait la ou on appuie pour envoyer');

emettre({ genre: 'dictee', texte: 'une phrase que je veux relire' });
dire(champ.value === 'une phrase que je veux relire', 'la dictee se depose dans la barre');
dire(envoyes.filter(o => o.cmd === 'texte').length === 0 && enAttente.length === 0,
     'et RIEN n est parti : ni au serveur, ni en file');

// Meme apres la fin de la fenetre d ecoute — c est la que l envoi automatique se declenchait.
emettre({ genre: 'ecoute', actif: false });
dire(envoyes.filter(o => o.cmd === 'texte').length === 0,
     'finir de parler ne declenche aucun envoi');
dire(champ.value === 'une phrase que je veux relire', 'et le texte est toujours la, intact');

// Le seul geste qui envoie, et il envoie bien.
composer.onsubmit({ preventDefault() {} });
const partiesApresAppui = envoyes.filter(o => o.cmd === 'texte');
dire(partiesApresAppui.length === 1
     && partiesApresAppui[0].texte === 'une phrase que je veux relire',
     'l appui sur « envoyer » envoie, lui, et envoie le texte entier');
dire(champ.value === '', 'et la barre se vide');

// ---- cycle de vie de la dictee ----------------------------------------------------------
// Deux bugs reproduits avant correction, et ce sont les cas les plus couteux du systeme :
// un texte deja envoye qui revient dans la barre et repart au message suivant, et une
// phrase coupee par une pause dont le debut disparait.
titre('dictee : rien ne revient, rien ne se perd');
const val = () => champ.value;

// 1. une phrase coupee par une pause : deux transcriptions finales, chacune partielle
champ.value = ''; brouillon = null; segments = ''; dicteeOuverte = false;
emettre({ genre: 'ecoute', actif: false, parle: true });
emettre({ genre: 'partiel', texte: 'renomme la variable', final: false });
dire(val() === 'renomme la variable', 'le direct s ecrit : ' + val());
emettre({ genre: 'partiel', texte: 'renomme la variable', final: true });
emettre({ genre: 'partiel', texte: 'qui gere le silence', final: false });
dire(val() === 'renomme la variable qui gere le silence',
     'le second segment s AJOUTE au premier : ' + val());
emettre({ genre: 'partiel', texte: 'qui gere le silence', final: true });
dire(val() === 'renomme la variable qui gere le silence',
     'et le final ne le duplique pas : ' + val());

// 2. le tour part : la barre se vide
emettre({ genre: 'toi', texte: 'renomme la variable qui gere le silence' });
dire(val() === '', 'apres envoi, la barre est vide : ' + JSON.stringify(val()));
dire(dicteeOuverte === false, 'et la dictee est fermee');

// 3. LE bug : une transcription qui arrive APRES l envoi
emettre({ genre: 'partiel', texte: 'qui gere le silence', final: true });
dire(val() === '', 'une transcription tardive ne remet RIEN dans la barre');
emettre({ genre: 'partiel', texte: 'encore du retard', final: false });
dire(val() === '', 'ni une partielle tardive');

// 4. le tour suivant repart propre
emettre({ genre: 'ecoute', actif: false, parle: true });
emettre({ genre: 'partiel', texte: 'lance les tests', final: false });
dire(val() === 'lance les tests', 'le tour suivant ne traine pas l ancien : ' + val());
emettre({ genre: 'toi', texte: 'lance les tests' });

// 5. un brouillon tape SURVIT a l envoi de la dictee : c est ton texte, pas celui du micro
champ.value = 'note pour moi'; champ.oninput();
emettre({ genre: 'ecoute', actif: false, parle: true });
emettre({ genre: 'partiel', texte: 'et corrige le test', final: false });
dire(val() === 'note pour moi et corrige le test',
     'la dictee s ajoute derriere le brouillon : ' + val());
emettre({ genre: 'toi', texte: 'et corrige le test' });
dire(val() === 'note pour moi',
     'la dictee partie, le brouillon reste : ' + JSON.stringify(val()));

// 6. retenu : le texte consolide du serveur reste dans la barre
champ.value = ''; champ.oninput();
emettre({ genre: 'ecoute', actif: false, parle: true });
emettre({ genre: 'partiel', texte: 'ajoute un export', final: false });
emettre({ genre: 'dictee', texte: 'ajoute un export CSV', auto: true });
dire(val() === 'ajoute un export CSV',
     'retenu : le texte du serveur fait autorite : ' + val());
dire(dicteeOuverte === false, 'et la dictee est fermee');
emettre({ genre: 'partiel', texte: 'du retard encore', final: true });
dire(val() === 'ajoute un export CSV',
     'une transcription tardive ne le pollue pas : ' + val());

// 7. taper pendant une dictee reprend la main
champ.value = ''; champ.oninput();
emettre({ genre: 'ecoute', actif: false, parle: true });
emettre({ genre: 'partiel', texte: 'mauvaise transcription', final: false });
champ.value = 'ma correction'; champ.oninput();
emettre({ genre: 'partiel', texte: 'mauvaise transcription encore', final: false });
dire(val() === 'ma correction',
     'la transcription n ecrase pas une correction tapee : ' + val());

// ---- l attente de transcription est visible ---------------------------------------------
titre('transcription : l attente ne doit pas etre muette');
encours.clear();          // une section ne doit pas heriter de l'activite d'une autre
majActivite();
for (const k in echeances) clearTimeout(echeances[k]);
sttDirect = true;

emettre({ genre: 'transcrit', actif: true, direct: true });
dire(encours.has('stt'), 'la pastille de transcription s allume a la fin de la parole');
dire(/transcription</.test(zoneActivite.innerHTML),
     'et elle dit « transcription » : ' + zoneActivite.innerHTML.replace(/<[^>]*>/g, ' ').trim());

// un moteur sans direct : le libelle doit dire POURQUOI rien ne s ecrit
emettre({ genre: 'transcrit', actif: false });
dire(!encours.has('stt'), 'la transcription finie, la pastille s eteint');
emettre({ genre: 'transcrit', actif: true, direct: false });
dire(/fin de phrase/.test(zoneActivite.innerHTML),
     'sans direct, elle annonce que le texte arrivera a la fin : '
     + zoneActivite.innerHTML.replace(/<[^>]*>/g, ' ').trim());

// le garde-fou doit couvrir la latence reelle du moteur local (4 a 7 s)
dire(GARDE.stt >= 10000,
     'le garde-fou laisse le temps a un moteur batch (' + GARDE.stt / 1000 + ' s)');
emettre({ genre: 'transcrit', actif: false });

// ---- la pastille du moteur dit s il y a du direct ---------------------------------------
titre('pastille du moteur : le direct se lit d un coup d oeil');
emettre({ genre: 'moteurs_stt',
  liste: [{ cle: 'local', libelle: 'local (faster-whisper)', gratuit: 'illimite',
            renouvelable: true, streaming: true, direct: false, note: '', dispo: true, rang: 0 }],
  chaine: ['local'], actif: 'local', direct: false, impose: false });
dire(/sans direct/.test(pastilleMoteur.textContent),
     'un moteur sans direct est marque : « ' + pastilleMoteur.textContent + ' »');
dire(/d un coup|d'un coup/.test(pastilleMoteur.title),
     'et l infobulle dit la consequence : le texte arrive d un coup, pas au fil des mots');

emettre({ genre: 'moteurs_stt',
  liste: [{ cle: 'azure', libelle: 'Azure', gratuit: '5 h/mois', renouvelable: true,
            streaming: true, direct: true, note: '', dispo: true, rang: 0 }],
  chaine: ['azure'], actif: 'azure', direct: true, impose: false });
dire(pastilleMoteur.textContent === 'Azure',
     'avec du direct, aucune mention parasite : « ' + pastilleMoteur.textContent + ' »');
dire(!/d un coup|d'un coup/.test(pastilleMoteur.title), 'et pas d avertissement inutile');

// ---- quel moteur transcrit --------------------------------------------------------------
titre('choix du moteur de reconnaissance');
socket = new WebSocket(); socket.readyState = 1; envoyes.length = 0;

const INV = [
  { cle: 'speechmatics', libelle: 'Speechmatics', gratuit: '8 h/mois, renouvele',
    renouvelable: true, streaming: true, note: 'meilleur WER', dispo: true, rang: 0 },
  { cle: 'azure', libelle: 'Azure', gratuit: '5 h/mois au palier F0',
    renouvelable: true, streaming: true, note: '', dispo: true, rang: 1 },
  { cle: 'groq', libelle: 'Groq', gratuit: 'palier gratuit',
    renouvelable: true, streaming: false, note: '', dispo: false, rang: null },
  { cle: 'local', libelle: 'local (faster-whisper)', gratuit: 'illimite, hors ligne',
    renouvelable: true, streaming: false, note: '', dispo: true, rang: 2 },
];
emettre({ genre: 'moteurs_stt', liste: INV,
           chaine: ['speechmatics', 'azure', 'local'], actif: 'speechmatics', impose: false });
dire(pastilleMoteur.className === 'montre', 'la pastille apparait');
dire(pastilleMoteur.textContent === 'Speechmatics',
     'et nomme le moteur en tete : ' + pastilleMoteur.textContent);
dire(!/repli/.test(pastilleMoteur.title), 'sans mention de repli au depart');

// une bascule : la pastille doit suivre, sinon elle annonce le moteur du demarrage a vie
emettre({ genre: 'moteur_actif', cle: 'azure', libelle: 'Azure',
           tombes: ['Speechmatics'] });
dire(pastilleMoteur.textContent === 'Azure', 'apres bascule, elle nomme le nouveau');
dire(pastilleMoteur.className.split(' ').includes('replie'),
     'et se marque comme un repli');
dire(/repli/.test(pastilleMoteur.title), 'l infobulle explique pourquoi');

// la liste de choix
const boite = document.getElementById('choix-moteur');
boite.hidden = true;                       // ce que porte l attribut hidden du balisage
pastilleMoteur.onclick({ stopPropagation: () => {} });
dire(boite.hidden === false, 'le clic ouvre la liste');
dire(/8 h\/mois/.test(boite.innerHTML) && /5 h\/mois/.test(boite.innerHTML),
     'chaque moteur annonce son palier gratuit');
dire(/sans streaming/.test(boite.innerHTML), 'et les moteurs batch sont signales');
dire(/pas de cl/.test(boite.innerHTML), 'un moteur sans cle est marque comme tel');
dire(/prochain lancement/.test(boite.innerHTML),
     'le pied dit que le choix vaut au prochain lancement');

// La regle qui compte, testee directement plutot qu'a travers un bouton construit par
// innerHTML : mettre un moteur en tete ne doit pas jeter les autres.
dire(ordreAvecTete('local') === 'local,speechmatics,azure',
     'en tete : ' + ordreAvecTete('local'));
dire(ordreAvecTete('speechmatics') === 'speechmatics,azure,local',
     'le moteur deja en tete ne bouge pas : ' + ordreAvecTete('speechmatics'));
dire(ordreAvecTete('inconnu') === 'inconnu,speechmatics,azure,local',
     'un moteur hors chaine s ajoute devant sans rien perdre');
dire(ordreAvecTete('') === '', 'sans moteur, aucun ordre');
dire(/data-tete=/.test(boite.innerHTML), 'un bouton par moteur disponible est propose');
dire(/moteur-defaut/.test(boite.innerHTML), 'et un retour a l ordre par defaut');

// VOIX_STT impose : le dire, sinon on cliquerait sans effet
emettre({ genre: 'moteurs_stt', liste: INV,
           chaine: ['azure', 'local'], actif: 'azure', impose: true });
dessinerChoix();
dire(/VOIX_STT est pos/.test(document.getElementById('choix-moteur').innerHTML),
     'une variable d environnement imposee est signalee');

// ---- conversations en parallele ---------------------------------------------------------
titre('pupitre : plusieurs conversations, un seul micro');
socket = new WebSocket(); socket.readyState = 1; envoyes.length = 0;

majPupitre({ moi: 1001, sessions: [{ pid: 1001, projet: 'seule', port: 7788, micro: true }] });
dire(zonePupitre.innerHTML === '',
     'seul, aucun selecteur : arbitrer une conversation unique serait du bruit');

majPupitre({ moi: 1001, sessions: [
  { pid: 1001, projet: 'claude-talk', chemin: '/x/ct', port: 7788, micro: false },
  { pid: 1002, projet: 'insnap', chemin: '/x/is', port: 7789, micro: true, parle: true },
  { pid: 1003, projet: 'cyna', chemin: '/x/cy', port: 7790, micro: false },
]});
const hp = zonePupitre.innerHTML;
dire(/claude-talk/.test(hp) && /insnap/.test(hp) && /cyna/.test(hp),
     'les trois conversations sont listees');
dire(/class="sess muette moi"/.test(hp), 'celle qu on regarde est marquee « moi »');
dire(/class="sess ecoute parle"/.test(hp), 'celle qui ecoute ET lit est marquee comme telle');
dire(hp.includes('href="http://127.0.0.1:7789/"'),
     'les autres sont des liens vers leur propre tableau');
dire(!hp.includes('href="http://127.0.0.1:7788'), 'la sienne n est pas un lien vers soi-meme');
dire(/prendre-micro/.test(hp), 'un bouton « ecouter ici » puisque le micro est ailleurs');

document.getElementById('prendre-micro').onclick();
dire(envoyes.some(o => o.cmd === 'prendre_micro'), 'le bouton demande le micro au serveur');

majPupitre({ moi: 1001, sessions: [
  { pid: 1001, projet: 'ct', port: 7788, micro: true },
  { pid: 1002, projet: 'is', port: 7789, micro: false },
]});
dire(!/prendre-micro/.test(zonePupitre.innerHTML),
     'deja en ecoute : pas de bouton pour prendre ce qu on a');

// ---- couper et relire UNE reponse -------------------------------------------------------
titre('boutons de lecture, accroches a leur reponse');
// DEVANT la machine : ces deux boutons pilotent ses haut-parleurs, et c est la qu ils ont un
// sens. Sur un appareil distant, la ligne porte « écouter » a la place — verifie plus bas.
const hoteReel = location.hostname;
location.hostname = '127.0.0.1';
flux.children.length = 0; dernier = null; lignesVoix.clear(); lectureEnCours = null;
ajouter({ n: 800, genre: 'voix', id: 'p1', texte: 'premiere reponse', h: '12:00:00' });
dire(lignesVoix.has('p1'), 'la ligne de la reponse est retenue par son identifiant');

outillerParole({ id: 'p1', mots: 12 });
const zl = lignesVoix.get('p1').zoneLecture;
dire(!!zl && zl.children.length === 2, 'deux boutons ajoutes a la ligne');
dire(zl.children[0].textContent === 'couper' && zl.children[1].textContent === 'relire',
     'couper et relire');

outillerParole({ id: 'p1', mots: 12 });
dire(lignesVoix.get('p1').zoneLecture.children.length === 2,
     'appele deux fois, les boutons ne doublent pas');

lectureEnCours = null; majBoutonsLecture();
dire(zl.children[0].style.display === 'none',
     'aucune lecture en cours : « couper » est cache');
dire(zl.children[1].classList.contains('vif'), 'et « relire » est mis en avant');
lectureEnCours = 'p1'; majBoutonsLecture();
dire(zl.children[0].style.display === '', 'lecture en cours : « couper » apparait');
dire(!zl.children[1].classList.contains('vif'), 'et « relire » redevient discret');

envoyes.length = 0;
zl.children[0].onclick();
dire(envoyes.some(o => o.cmd === 'couper_lecture'), 'couper envoie la bonne commande');
location.hostname = hoteReel;      // de retour sur le telephone

// Depuis un appareil distant, la MEME reponse porte « écouter », et pas les deux boutons du
// PC : trois boutons de treize pixels cote a cote, dont deux qui commandent une autre piece.
flux.children.length = 0; dernier = null; lignesVoix.clear();
ajouter({ n: 810, genre: 'voix', id: 'p2', texte: 'reponse vue du telephone', h: '12:00:01' });
const ligneTel = lignesVoix.get('p2');
dire(!!ligneTel.zoneEcoute, 'sur un telephone, la reponse porte « écouter » des son arrivee');
outillerParole({ id: 'p2', mots: 12 });
dire(!ligneTel.zoneLecture, 'et pas « couper »/« relire », qui pilotent le PC');

// LE bug : une phrase courte que l agent dit lui-meme n a pas d identifiant, donc pas de
// parole_fin derriere elle. Elle n avait aucun bouton — d ou « il apparait sur le premier
// message et pas sur le second », selon lequel des deux etait une interjection.
ajouter({ n: 811, genre: 'voix', texte: "d'accord, j'y vais.", h: '12:00:02' });
dire(!!dernier.zoneEcoute,
     'une phrase sans identifiant porte « écouter » elle aussi — c etait le bug');
globalThis.__zoneRelire = ligneTel.zoneEcoute;

// Assis DEVANT la machine, l inverse : elle parle deja, la doubler serait absurde.
const hoteVrai = location.hostname;
location.hostname = '127.0.0.1';
envoyes.length = 0; dit.length = 0;
zl.children[1].onclick();
const rl = envoyes.find(o => o.cmd === 'relire');
dire(rl && rl.id === 'p1',
     'en local, relire vise CETTE reponse cote serveur : ' + JSON.stringify(rl));
location.hostname = hoteVrai;
lectureEnCours = null; majBoutonsLecture();

lignesVoix.clear();
let leve2 = false;
try { outillerParole({ id: 'inconnu' }); } catch (e) { leve2 = true; }
dire(!leve2, 'une reponse sans ligne ne leve pas d exception');

// ---- fenetres de quota : le temps restant, pas la taille -------------------------------
titre('pastilles de quota');
const zoneQ = document.getElementById('compteurs');

quota = []; majCompteurs();
dire(/quota…/.test(zoneQ.innerHTML),
     'aucune lecture encore : on le dit au lieu de laisser un vide');

const dans = min => new Date(Date.now() + min * 60000 + 5000).toISOString();
quota = [
  { cle: 'session', pct: 47, reset: '15:19', reset_iso: dans(69),
    taille: 'fenêtre glissante de 5 heures' },
  { cle: 'semaine', pct: 78, reset: 'mar. 26/08', reset_iso: dans(710),
    taille: 'fenêtre glissante de 7 jours' },
];
majCompteurs();
dire(!/jeton|action/.test(zoneQ.innerHTML), 'l en-tete ne compte plus ni jetons ni actions');
dire(!/quota…/.test(zoneQ.innerHTML), 'des donnees : le marqueur d attente disparait');
dire(/session/.test(zoneQ.innerHTML) && /47 %/.test(zoneQ.innerHTML),
     'la pastille nomme la fenetre et son pourcentage');
dire(/1 h 09/.test(zoneQ.innerHTML),
     'et le TEMPS RESTANT, pas la taille de la fenetre');
dire(/11 h 50/.test(zoneQ.innerHTML), 'idem pour la semaine');
dire(!/>5h</.test(zoneQ.innerHTML), 'plus aucune trace du libelle trompeur « 5h »');
dire(/renouvelée dans 1 h 09/.test(zoneQ.innerHTML),
     'l infobulle explique ce que le chiffre veut dire');
dire(/glissante de 5 heures/.test(zoneQ.innerHTML),
     'et rappelle la taille reelle de la fenetre');
// Deux paliers : tiede a 70, chaud a 90. Une pastille qui change de couleur trop tot
// devient un bruit qu'on apprend a ignorer.
dire(/class="q tiede"/.test(zoneQ.innerHTML), 'a 78 % la fenetre est tiede');
quota[1].pct = 92; majCompteurs();
dire(/class="q chaud"/.test(zoneQ.innerHTML), 'a 92 % elle devient chaude');
quota[1].pct = 40; majCompteurs();
dire(!/tiede|chaud/.test(zoneQ.innerHTML), 'a 40 % aucune alerte');
quota[1].pct = 78; majCompteurs();

// « Souvent je trouve que la lecture des tokens ne fonctionne pas » (30 decembre 2026) : un
// compte qui ne repondait plus laissait un vieux pourcentage a l ecran, sans rien en dire.
dire(!/relevé il y a/.test(zoneQ.innerHTML), 'aucune date connue : pas d age invente');
quotaReleve = Date.now() / 1000 - 6 * 60; majCompteurs();
dire(!/relevé il y a/.test(zoneQ.innerHTML), 'un releve de six minutes est dans son rythme');
quotaReleve = Date.now() / 1000 - 25 * 60; majCompteurs();
dire(/relevé il y a 25 min/.test(zoneQ.innerHTML) && /47 %/.test(zoneQ.innerHTML),
     'le compte ne repond plus : le dernier chiffre reste, avec son age');
quotaReleve = Date.now() / 1000 - 3 * 3600 - 60; majCompteurs();
dire(/relevé il y a 3 h/.test(zoneQ.innerHTML), 'et l age se lit en heures quand il s allonge');
quotaReleve = 0; majCompteurs();

// le formatage sur toute la plage
const cas = [[3, '3 min'], [59, '59 min'], [60, '1 h 00'], [125, '2 h 05'],
             [1500, '1 j 1 h'], [-5, 'maintenant']];
let bon = true, detail = [];
for (const [min, attendu] of cas) {
  const obtenu = resteAvant(dans(min));
  if (obtenu !== attendu) bon = false;
  detail.push(min + '->' + obtenu);
}
dire(bon, 'formatage du delai : ' + detail.join(', '));
dire(resteAvant('') === '' && resteAvant('pas une date') === '',
     'une echeance absente ou illisible ne casse rien');

// aucun appel reseau pour decompter : c est tout l interet
socket = new WebSocket(); socket.readyState = 1; envoyes.length = 0;
majCompteurs(); majCompteurs();
dire(envoyes.length === 0, 'le decompte n envoie aucune requete');

// ---- les etats de l ancien envoi automatique ne tombent plus dans le flux --------------
titre('delai et retenue : avales, pas affiches');
// Une session ouverte avant cette version continue de les publier. Non traites, ils
// creaient une ligne vide, sans libelle ni badge — un trou dans la conversation.
{
  const avant = flux.children.length;
  emettre({ genre: 'delais', paliers: [{ s: 3 }, { s: 5 }], actuel: 5, plafond: 12 });
  emettre({ genre: 'delai', secondes: 10, plafond: 12 });
  emettre({ genre: 'retenir', actif: true });
  dire(flux.children.length === avant,
       'trois etats d une version precedente n ajoutent aucune ligne');
}

// ---- aucun clic perdu quand la socket est morte -----------------------------------------
titre('un clic ne doit jamais disparaitre');
socket = new WebSocket(); socket.readyState = 1;
envoyes.length = 0; enAttente = []; microActif = true; reconnexionPrevue = false;
basculerMicro();
dire(envoyes.length === 1 && envoyes[0].cmd === 'micro' && envoyes[0].actif === false,
     'socket vivante : la commande part immediatement');
dire(!microBas.classList.contains('attente'), 'aucune attente affichee');

socket.readyState = 3; envoyes.length = 0; enAttente = []; reconnexionPrevue = false;
basculerMicro();
dire(envoyes.length === 0, 'socket morte : rien n est parti (attendu)');
dire(enAttente.length === 1 && enAttente[0].actif === false,
     'mais la commande est en file, pas perdue');
dire(microBas.classList.contains('attente'), 'le bouton montre qu il attend');

basculerMicro(); basculerMicro();
dire(enAttente.length === 1,
     'trois clics hors ligne = une seule commande en file (le dernier etat gagne)');

socket = new WebSocket(); socket.readyState = 1;   // la connexion aboutit
envoyes.length = 0;
viderFile();
dire(envoyes.length === 1 && envoyes[0].cmd === 'micro',
     'a la reconnexion, la commande part enfin');
dire(enAttente.length === 0, 'la file est videe');

socket.readyState = 3; enAttente = []; reconnexionPrevue = false;
envoyerCmd({ cmd: 'texte', texte: 'premier' });
envoyerCmd({ cmd: 'texte', texte: 'second' });
dire(enAttente.length === 2, 'deux messages ecrits restent deux messages');
envoyerCmd({ cmd: 'micro', actif: true });
envoyerCmd({ cmd: 'micro', actif: false });
dire(enAttente.filter(o => o.cmd === 'micro').length === 1,
     'mais deux bascules micro se reduisent a une');

// ---- reconnexion vs deconnexion ---------------------------------------------------------
titre('une coupure brieve n est pas une panne');
const pastille = document.getElementById('etat');
echecs = 0;
const fermer = () => { echecs++; const perdu = echecs >= 3;
  pastille.textContent = perdu ? 'deconnecte' : 'reconnexion...'; };
fermer();
dire(/reconnexion/.test(pastille.textContent),
     'premiere coupure : "' + pastille.textContent + '"');
fermer(); fermer();
dire(pastille.textContent === 'deconnecte',
     'apres trois echecs : "' + pastille.textContent + '"');

// ---- la fenetre d ecoute n arme plus rien -----------------------------------------------
titre('la fin d une fenetre d ecoute n envoie pas');
// Avant : la page tenait un decompte, l agent tenait le sien, et au bout du compte le
// message partait. Le defaut classique etait la divergence des deux horloges — on lisait
// « encore 4 s » alors que c'etait deja parti. Il n y a plus d horloge du tout, donc plus
// de divergence possible : c est l appui qui envoie, et rien d autre.
envoyes.length = 0; enAttente = []; champ.value = '';
emettre({ genre: 'ecoute', actif: true, min: 5, max: 12.5, fin: Date.now() + 5000 });
dire(!document.getElementById('compte'), 'aucun decompte ne s affiche, meme avec une echeance');
emettre({ genre: 'dictee', texte: 'je parle pendant la fenetre' });
emettre({ genre: 'ecoute', actif: false });
dire(envoyes.filter(o => o.cmd === 'texte').length === 0 && enAttente.length === 0,
     'la fenetre se ferme sans rien envoyer');
dire(champ.value === 'je parle pendant la fenetre', 'et la phrase reste a relire dans la barre');

// ---- ce qui se depose dans la barre le DIT --------------------------------------------
titre('un texte depose sous la barre dit ou il est alle');
const note = document.getElementById('note-barre');
champ.value = '';
emettre({ genre: 'dictee', texte: 'une phrase a relire' });
dire(!note.hidden && /relis|envoie/.test(note.textContent),
     'la note dit quoi faire : "' + note.textContent + '"');
dire(champ.value === 'une phrase a relire',
     'et le texte est bien depose dans la barre, en entier');
// Mesure du 28 decembre 2026 : « relis, puis envoie » restait douze secondes au-dessus d une
// barre vide, une fois le message parti.
{
  const formulaire = document.getElementById('composer');
  const gardes = envoyes.length;
  socket = new WebSocket(); socket.readyState = 1;
  formulaire.onsubmit({ preventDefault() {} });
  dire(champ.value === '' && note.hidden,
       'le message parti, la note s en va avec lui (' + champ.value + '|' + note.textContent + ')');
  envoyes.length = gardes;
  champ.value = 'une phrase a relire';
}
// Le cas qui compte encore : un ajout a un brouillon existant. C'est le seul ou l on peut
// croire qu on a perdu ce qu on avait ecrit — donc le seul qui merite sa propre phrase.
emettre({ genre: 'dictee', texte: 'une phrase a relire et une suite', raison: 'attente' });
dire(/attendait deja|attendait déjà/.test(note.textContent),
     'un ajout a du texte en attente le dit : "' + note.textContent + '"');
dire(/attendait deja|attendait déjà/.test(
       corps({ genre: 'dictee', texte: 'x', raison: 'attente' })),
     'et la ligne du flux le dit aussi, pour qui relit l historique');
dire(/barre/.test(corps({ genre: 'dictee', texte: 'x' })),
     'sans raison particuliere, la ligne dit simplement ou le texte est alle');

// Une explication qui survit a son objet devient fausse : parler ou envoyer l efface.
emettre({ genre: 'ecoute', actif: false, parle: true });
dire(note.hidden, 'reparler efface la note : la situation a change');
emettre({ genre: 'dictee', texte: 'encore' });
dire(!note.hidden, 'elle revient au depot suivant');
emettre({ genre: 'toi', texte: 'encore' });
dire(note.hidden, 'et un message reellement parti l efface aussi');
// Le brouillon TAPE survit deliberement a l envoi d une dictee : on peut avoir ecrit une
// phrase, parle ensuite, et le tour vocal parti ne doit pas emporter ce qu on avait ecrit.
champ.value = 'un brouillon tape'; champ.oninput();
ouvrirDictee();
poserDictee('et une dictee', false);
emettre({ genre: 'toi', texte: 'et une dictee' });
dire(champ.value === 'un brouillon tape',
     'un envoi vocal ne retire que la dictee, jamais le brouillon tape : "' + champ.value + '"');

// ---- le selecteur de conversations -------------------------------------------------------
titre('une ligne = une conversation, reconnaissable');
emettre({ genre: 'conversations', dossier: '/a/projet', courante: 'sid-en-cours', liste: [
  { session_id: 'sid-en-cours', projet: 'insnap', tours: 59, reprises: 7, ici: true,
    maj: new Date(Date.now() - 5 * 60000).toISOString(), etat: 'en cours',
    apercu: "l inscription whatsapp ne marche pas" },
  { session_id: 'sid-autre', projet: 'echec', tours: 38, reprises: 5, sous: 'claudesque/echec',
    maj: new Date(Date.now() - 3 * 3600000).toISOString(), etat: 'fermée',
    apercu: "tkt rien a faire pour l instant" },
  { session_id: 'sid-ailleurs', projet: 'piano', tours: 11, reprises: 3, etat: 'en cours',
    maj: new Date(Date.now() - 26 * 3600000).toISOString(), apercu: "continue" },
  { session_id: null, projet: 'abandonnee', tours: 0, reprises: 1, etat: 'fermée', apercu: '' },
]});
// Le bouton nomme la conversation COURANTE, le compte vient en second : ce qu on veut savoir
// d un coup d oeil est « ou suis-je », pas « combien y en a-t-il ».
dire(/insnap/.test(btnConvs.textContent),
     'le bouton nomme la conversation courante : "' + btnConvs.textContent + '"');
dire(/\+2/.test(btnConvs.textContent),
     'et compte les autres reprenables, sans le lancement sans session');
dire(!/\+3/.test(btnConvs.textContent),
     'le lancement sans session_id n est pas compte : il n y a rien a y reprendre');

dessinerConvs();
const panneau = document.getElementById('choix-conv');
dire(/l inscription whatsapp/.test(panneau.innerHTML),
     'la derniere phrase dite est affichee : c est a ça qu on reconnait une conversation');
dire(/↻ 7/.test(panneau.innerHTML),
     'le nombre de reprises est visible — 59 tours en 7 lancements, pas 7 conversations');
// Une icone qu il faut deviner ne vaut pas mieux qu une absence d icone : chaque pastille
// porte son explication en toutes lettres, et le pied explique le symbole une fois.
dire(/class="etat vit"/.test(panneau.innerHTML),
     'la conversation courante porte une pastille pleine');
dire(/celle que tu utilises en ce moment/.test(panneau.innerHTML),
     'et son infobulle dit ce que la pastille signifie');
dire(/on ne peut pas y etre a deux|on ne peut pas y être à deux/.test(panneau.innerHTML),
     'celle tenue ailleurs explique POURQUOI elle est desactivee');
dire(/= nombre de fois/.test(panneau.innerHTML),
     'et le symbole des reprises est explique une fois, en bas');
dire(/abandonnee/.test(panneau.innerHTML) === false,
     'une conversation sans session_id n est pas proposee : la reprendre repartirait de zero');
dire(/1 lancement\(s\) sans session/.test(panneau.innerHTML),
     'mais on DIT qu elle existe, plutot que de la faire disparaitre en silence');
dire(/il y a 5 min/.test(panneau.innerHTML), 'les dates sont relatives, pas des horodatages');

// Celle qui tourne ailleurs ne doit pas etre cliquable : deux agents sur la MEME session
// Claude s ecriraient par-dessus.
dire(/data-sid="sid-ailleurs"[^>]*disabled/.test(panneau.innerHTML),
     'une conversation ouverte par un autre agent est desactivee');
dire(/data-sid="sid-en-cours"[^>]*disabled/.test(panneau.innerHTML) === false,
     'mais la conversation COURANTE reste marquee active, pas desactivee');

// Cliquer envoie l ordre de reprise, et rien d autre.
// La liaison doit etre ouverte : une section precedente l a fermee pour tester la
// reconnexion, et une commande envoyee liaison fermee part dans la file d attente, pas dans
// `envoyes`. Sans ce rappel le test mesurerait l etat laisse par un autre test.
socket.readyState = 1;
envoyes.length = 0;
panneau.querySelector('[data-sid="sid-autre"]').onclick();
const ordre = envoyes.find(o => o.cmd === 'reprendre');
dire(ordre && ordre.session_id === 'sid-autre',
     'cliquer demande la reprise de CETTE conversation');
dire(panneau.hidden, 'et le panneau se referme');

// ---- le titre, et la conversation neuve --------------------------------------------------
// Le defaut : la liste nommait les conversations d apres le DOSSIER. Quatre conversations sur
// le meme projet s appelaient toutes « insnap » et il fallait lire la derniere phrase de
// chacune pour deviner laquelle etait laquelle.
emettre({ genre: 'conversations', dossier: '/a/insnap', courante: 'sid-t1', liste: [
  { session_id: 'sid-t1', projet: 'insnap', titre: 'refonte du parcours d inscription',
    tours: 12, reprises: 2, ici: true, etat: 'en cours',
    maj: new Date(Date.now() - 6e4).toISOString(), apercu: 'reprends sur le SMS' },
  { session_id: 'sid-t2', projet: 'insnap', tours: 4, reprises: 1, ici: true, etat: 'fermée',
    maj: new Date(Date.now() - 9e5).toISOString(), apercu: 'sans titre celle-ci' },
]});
dessinerConvs();
dire(/refonte du parcours d inscription/.test(panneau.innerHTML),
     'le titre remplace le nom du dossier quand il existe');
dire(/insnap · 12 tours/.test(panneau.innerHTML),
     'et le dossier reste visible en second : deux sujets peuvent vivre dans deux dossiers');
dire(/insnap<\/span>/.test(panneau.innerHTML) || /insnap/.test(panneau.innerHTML),
     'une conversation sans titre garde le nom du dossier');
dire(/refonte du parcours/.test(btnConvs.textContent),
     'et le bouton de l en-tete porte le titre courant : "' + btnConvs.textContent + '"');

// La conversation neuve est une ACTION, distincte des entrees de liste.
dire(/data-neuve="1"/.test(panneau.innerHTML), 'le panneau propose d en ouvrir une neuve');
dire(/conservées et restent reprenables/.test(panneau.innerHTML),
     'et dit ce qui arrive aux autres — sinon on n ose pas cliquer');
dire(panneau.innerHTML.indexOf('data-neuve') < panneau.innerHTML.indexOf('data-sid'),
     'elle est EN HAUT, avant la liste');
socket.readyState = 1; envoyes.length = 0;
panneau.querySelector('[data-neuve="1"]').onclick();
dire(envoyes.some(o => o.cmd === 'nouvelle_conversation'),
     'cliquer demande bien une conversation neuve');
dire(panneau.hidden, 'et le panneau se referme');

// Liste vide : l action doit RESTER proposee, sinon on ne peut jamais en creer une.
emettre({ genre: 'conversations', dossier: '/a/vide', courante: null, liste: [] });
dessinerConvs();
dire(/data-neuve="1"/.test(panneau.innerHTML),
     'liste vide : on peut toujours en ouvrir une neuve');
socket.readyState = 1; envoyes.length = 0;
panneau.querySelector('[data-neuve="1"]').onclick();
dire(envoyes.some(o => o.cmd === 'nouvelle_conversation'),
     'et le clic est branche la aussi — les deux branches du dessin doivent l armer');

// ---- le micro du bas ---------------------------------------------------------------------
titre('le micro du PC n a plus qu un bouton, et il est en bas');
// Le geste que ça sert : couper le micro pour corriger le texte, le rouvrir pour continuer.
// Il y a eu DEUX boutons pour ça, un dans l en-tete et un dans la barre. Celui du haut est
// parti : depuis un telephone on n est pas dans la piece ou ce micro se trouve, et le seul
// micro qu on y ouvre est celui de l appareil (#dicter-ici). Deux boutons pour un seul etat,
// c etaient surtout deux mises a jour qui finissent par se contredire — et le symptome
// serait le pire possible : croire qu on est ecoute alors qu on ne l est pas.
dire(!/id="micro"/.test(__html),
     'plus de bouton micro dans l en-tete — il ne pilotait rien d atteignable d ici');
const microBasEl = document.getElementById('micro-bas');
emettre({ genre: 'micro', actif: true, voulu: true, bail: true });
dire(/ouvert/.test(microBasEl.className),
     'micro ouvert : le bouton de la barre le dit (' + microBasEl.className + ')');
emettre({ genre: 'micro', actif: false, voulu: false, bail: true });
dire(/coupe/.test(microBasEl.className),
     'micro coupe : il le dit aussi (' + microBasEl.className + ')');
dire(/rouvrir/.test(microBasEl.title) && /corriger le texte/.test(microBasEl.title),
     'et son infobulle dit le geste, pas seulement l etat');

// L animation ne bouge QUE sur une parole reellement detectee par le VAD. Une animation qui
// bouge sans raison donnerait une fausse confirmation d etre entendu — on parlerait dans le
// vide en croyant que tout va bien.
emettre({ genre: 'micro', actif: true, voulu: true, bail: true });
dire(!/parle/.test(microBasEl.className), 'micro ouvert mais silence : les ondes sont au repos');
emettre({ genre: 'ecoute', actif: false, parle: true });
dire(/parle/.test(microBasEl.className), 'parole detectee : les ondes bougent');
dire(/t entend|entend/.test(microBasEl.title.replace(/'/g, ' ')),
     'et l infobulle le dit : "' + microBasEl.title.split(String.fromCharCode(10))[0] + '"');
emettre({ genre: 'ecoute', actif: true, min: 5, max: 12.5, fin: Date.now() + 5000 });
dire(!/parle/.test(microBasEl.className),
     'le silence commence : les ondes s arretent, le decompte prend le relais');

socket.readyState = 1;
envoyes.length = 0;
microBasEl.onclick();
dire(envoyes.some(o => o.cmd === 'micro'), 'le bouton du bas envoie bien l ordre micro');

// ---- la zone du pouce --------------------------------------------------------------------
titre('ce qu on presse a chaque tour est du cote du pouce');
// Un telephone se tient d une main : l arc confortable du pouce droit est le coin bas-droit.
// Le bas-GAUCHE est presque aussi penible a atteindre que le haut de l ecran. Dicter et
// envoyer sont les deux gestes de CHAQUE tour — ils doivent donc etre a droite, et dicter
// doit etre la plus grosse cible des deux, parce que c est celui qu on cherche en premier.
// Joindre une photo est un geste de circonstance : il reste a gauche, et c est voulu.
// Mesure sur le BALISAGE, pas sur le DOM : la doublure de ce harnais est plate, elle ne
// construit pas d arbre. C est de toute façon l ordre de la source qui decide ce que la main
// rencontre, puisque #depart est le dernier enfant du formulaire et qu il le ferme.
const ouDansBarre = (id) => __html.indexOf('id="' + id + '"');
dire(ouDansBarre('depart') > 0 && ouDansBarre('dicter-ici') > ouDansBarre('depart'),
     'dicter est dans la zone de droite, sous le pouce');
dire(ouDansBarre('lire-ici') > ouDansBarre('depart'),
     'lire aussi — on le presse pour ecouter la reponse, pas une fois par jour');
dire(ouDansBarre('joindre') > 0 && ouDansBarre('joindre') < ouDansBarre('depart'),
     'joindre reste a gauche : situationnel, il ne vole pas la place du pouce');
dire(ouDansBarre('micro-bas') > 0 && ouDansBarre('micro-bas') < ouDansBarre('depart'),
     'le micro du PC reste a gauche : masque sur telephone, inutile sous le pouce');
// « couper la lecture » apparait et disparait. Place a droite il decalerait le micro sous le
// pouce en pleine phrase, et un bouton qui bouge se rate plus surement qu un bouton un peu
// loin. C est la seule raison pour laquelle il n y est pas, malgre son urgence.
dire(ouDansBarre('couper-lecture') > 0 && ouDansBarre('couper-lecture') < ouDansBarre('depart'),
     'couper la lecture reste a gauche : il va et vient, il ne doit rien decaler');
dire(ouDansBarre('envoyer') > ouDansBarre('dicter-ici') && ouDansBarre('dicter-ici') > ouDansBarre('lire-ici'),
     'et l ordre sous le pouce est lire · dicter · envoyer — « envoyer » ferme la marche, '
     + 'la ou toutes les messageries le mettent');

// ---- la sequence REELLE du moteur de tete ------------------------------------------------
titre('la dictee suit AssemblyAI, mesure sur une vraie phrase');
// Sequence relevee le 27/08 sur AssemblyAI, moteur de tete de la chaine. Le point qui compte :
// il SEGMENTE. Chaque intermediaire repart de zero au lieu de grandir, donc un affichage qui
// « remplace » perdrait tout le debut de la phrase a chaque nouveau segment. Trois segments
// ici, et la barre doit finir par les porter tous les trois.
champ.value = ''; champ.oninput();
ouvrirDictee();
const segs = [
  'Renomme la variable qui gère le silence dans config.',
  'Puis ajoute un test.',
  'qui vérifie que la chaîne de repli garde le vocabulaire du projet.',
];
for (const seg of segs) {
  poserDictee(seg, false);   // l intermediaire du segment
  poserDictee(seg, true);    // puis sa finale
}
dire(champ.value.includes(segs[0]) && champ.value.includes(segs[1]) && champ.value.includes(segs[2]),
     'les trois segments sont tous la : "' + champ.value.slice(0, 96) + '"');
dire(champ.value.indexOf(segs[0]) < champ.value.indexOf(segs[2]),
     'et dans l ordre ou ils ont ete dits');
dire((champ.value.match(/Renomme la variable/g) || []).length === 1,
     'chaque segment n apparait qu une fois : l intermediaire ne double pas sa finale');

// Deepgram, lui, fait grandir ses intermediaires DANS un segment. Les deux comportements
// doivent aboutir au meme texte, sinon changer de moteur changerait ce qu on lit.
champ.value = ''; champ.oninput();
ouvrirDictee();
poserDictee('Renomme la variable', false);
poserDictee('Renomme la variable qui', false);
poserDictee('Renomme la variable qui', true);
poserDictee('gère le silence', false);
poserDictee('gère le silence dans config', true);
dire(champ.value === 'Renomme la variable qui gère le silence dans config',
     'intermediaires grandissants : aucune repetition non plus — "' + champ.value + '"');

// ---- reprendre une conversation recharge son historique ----------------------------------
titre('changer de conversation vide le flux avant de recharger');
// Sans le vidage, les deux conversations s empilent dans le meme flux : on ne sait plus
// laquelle on lit, ni a laquelle appartient un message qu on relit trois jours plus tard.
// Et les compteurs additionneraient les deux.
emettre({ genre: 'toi', texte: 'un message de la conversation precedente' });
champ.value = 'un brouillon qui appartient a l ancienne'; champ.oninput();
dire(flux.children.length > 0, 'le flux porte des lignes avant la bascule');
emettre({ genre: 'vider' });
dire(flux.children.length === 0, 'le vidage efface tout le flux');
dire(champ.value === '', 'et la barre aussi : son brouillon appartenait a l autre conversation');

// Puis l historique de la NOUVELLE arrive, marque comme du passe.
emettre({ genre: 'reprise', texte: '↑ historique rechargé — 763 lignes' });
emettre({ genre: 'toi', texte: 'une question de la conversation reprise', passe: true });
emettre({ genre: 'voix', texte: 'et sa reponse', passe: true });
emettre({ genre: 'reprise', texte: '↓ ici commence le direct' });
dire(flux.children.length >= 3, 'l historique de la nouvelle conversation est rejoue');
dire(/historique rechargé/.test(flux.textContent),
     'et une ligne dit combien de lignes ont ete rechargees');
dire(/ici commence le direct/.test(flux.textContent),
     'avec une frontiere claire entre le passe et maintenant');

// ---- un message ecrit ne se perd jamais, liaison coupee comprise -------------------------
titre('le clavier et le bouton font la meme chose');
// Le defaut trouve en REGARDANT la page : le bouton dependait de l etat de la liaison, Entree
// non. Deux chemins pour la meme intention, deux comportements. Pire, onsubmit sortait AVANT
// d appeler envoyerCmd — qui sait pourtant mettre en file et reconnecter — donc liaison
// coupee, on tapait, on faisait Entree, et rien ne se passait. Sans un mot. Le commentaire de
// la ligne disait « jamais perdu » pendant que le code le jetait.
socket.readyState = 1;
champ.value = 'un message ecrit en ligne'; champ.oninput();
dire(btnEnvoyer.disabled === false, 'en ligne, avec du texte : le bouton est actif');

// Liaison coupee : le bouton reste ACTIF, parce que le message sera mis en file.
socket.readyState = 3; enAttente = [];
champ.value = 'un message ecrit hors ligne'; champ.oninput();
dire(btnEnvoyer.disabled === false,
     'hors ligne, il reste actif : le message sera mis en file, pas jete');
dire(btnEnvoyer.classList.contains('attente'),
     'mais l attente se voit — on ne fait pas croire a un envoi immediat');
dire(/reconnexion/.test(btnEnvoyer.title), 'et l infobulle dit ce qui va se passer');

// Et le geste aboutit : le message part en file, la barre se vide, une note l explique.
composer.onsubmit({ preventDefault() {} });
const enFile = enAttente.filter(o => o.cmd === 'texte');
dire(enFile.length === 1 && enFile[0].texte === 'un message ecrit hors ligne',
     'le message est bien en file : ' + JSON.stringify(enFile[0] || null));
dire(champ.value === '', 'la barre est videe : le message est pris en charge');
const noteHL = document.getElementById('note-barre');
dire(!noteHL.hidden && /hors ligne/.test(noteHL.textContent),
     'et on le DIT : "' + noteHL.textContent + '"');

// Champ vide : le bouton reste desactive, en ligne comme hors ligne. Envoyer du vide n a
// aucun sens et le bouton doit le refuser.
champ.value = ''; champ.oninput();
dire(btnEnvoyer.disabled === true, 'champ vide : le bouton refuse, hors ligne aussi');
socket.readyState = 1;
champ.value = ''; champ.oninput();
dire(btnEnvoyer.disabled === true, 'et en ligne aussi');

// ---- ce qui est consomme se lit, et se voit tourner --------------------------------------
titre('le consomme passe devant le restant');
// Le defaut rapporte : « il me reste encore 329 h 59 alors que j ai claque plus d une minute ».
// Sur un palier de 330 h, une minute d usage est invisible dans le restant. Le chiffre qu on
// vient verifier est ce qu on a DEPENSE.
emettre({ genre: 'moteurs_stt', actif: 'assemblyai', direct: true,
  chaine: ['assemblyai', 'local'],
  liste: [{ cle: 'assemblyai', libelle: 'AssemblyAI', dispo: true, rang: 0, streaming: true,
            gratuit: '50 $ de credits', note: 'le meilleur mesure' },
          { cle: 'local', libelle: 'local', dispo: true, rang: 1, streaming: false,
            gratuit: 'illimite', note: 'hors ligne' }] });
emettre({ genre: 'consommation', moteurs: [
  { cle: 'assemblyai', libelle: 'AssemblyAI', dispo: true, consomme_s: 114, palier_s: 1188000,
    reste_s: 1187886, part: 0.0001, renouvelable: false, gratuit: '50 $', en_cours_s: 12 },
  { cle: 'local', libelle: 'local', dispo: true, consomme_s: 0, palier_s: null, reste_s: null,
    part: null, renouvelable: true, gratuit: 'illimite', en_cours_s: 0 },
]});
dessinerChoix();
const pm = document.getElementById('choix-moteur');
dire(/<b>1 min<\/b>/.test(pm.innerHTML),
     'le consomme est en evidence : 1 min, et non noye dans 329 h de restant');
dire(/reste 329 h/.test(pm.innerHTML), 'le restant reste affiche, en second');
// On vise le MARQUEUR, pas la chaine : le pied du panneau contient deja « ne peut pas changer
// en cours de session », et chercher « en cours » y matchait toujours — un test vert par
// accident, qui aurait laisse passer la disparition du marqueur.
dire(/class="vif"[^>]*>· en cours/.test(pm.innerHTML),
     'et « en cours » dit que ce moteur consomme MAINTENANT — sinon un chiffre qui monte '
     + 'tout seul ressemble a une erreur');
dire(/illimité/.test(pm.innerHTML), 'un moteur sans palier reste marque illimite');

// La pastille dit aussi le consomme, pas seulement le reste.
dire(/utilisées sur/.test(pastilleMoteur.title),
     'la pastille annonce le consomme au survol : "' + pastilleMoteur.title.split(String.fromCharCode(10))[0] + '"');
dire(/20 s/.test(pastilleMoteur.title),
     'et dit a quel rythme le chiffre se rafraichit');

// Moteur au repos : pas de mention « en cours », sinon elle ne voudrait plus rien dire.
emettre({ genre: 'consommation', moteurs: [
  { cle: 'assemblyai', libelle: 'AssemblyAI', dispo: true, consomme_s: 114, palier_s: 1188000,
    reste_s: 1187886, part: 0.0001, renouvelable: false, gratuit: '50 $', en_cours_s: 0 },
]});
dessinerChoix();
dire(!/class="vif"/.test(document.getElementById('choix-moteur').innerHTML),
     'micro ferme : plus de marqueur « en cours »');

// ---- l historique aux fleches ------------------------------------------------------------
titre('remonter dans ce qu on a ecrit');
function fleche(touche, curseur) {
  champ.selectionStart = champ.selectionEnd = curseur === undefined ? champ.value.length : curseur;
  champ._declenche('keydown', { key: touche, preventDefault() {}, metaKey: false,
                                ctrlKey: false, altKey: false });
}
// Etat propre : on repart d une page vierge.
localStorage.clear(); histo = []; histoPos = -1; histoBrouillon = '';
socket.readyState = 1;
for (const t of ['premier message', 'deuxieme message', 'troisieme message']) {
  champ.value = t; champ.oninput();
  composer.onsubmit({ preventDefault() {} });
}
dire(histo.length === 3 && histo[0] === 'troisieme message',
     'les envois entrent dans l historique, le plus recent en tete');
dire(champ.value === '', 'et la barre est videe apres chaque envoi');

// On tape un brouillon, puis on remonte : le brouillon doit survivre.
champ.value = 'un brouillon en cours'; champ.oninput();
fleche('ArrowUp');
dire(champ.value === 'troisieme message',
     'fleche haut : le dernier message revient (' + champ.value + ')');
fleche('ArrowUp'); fleche('ArrowUp');
dire(champ.value === 'premier message', 'on remonte jusqu au plus ancien');
fleche('ArrowUp');
dire(champ.value === 'premier message', 'et on ne depasse pas : pas de champ vide surprise');
fleche('ArrowDown'); fleche('ArrowDown'); fleche('ArrowDown');
dire(champ.value === 'un brouillon en cours',
     'redescendre rend le BROUILLON intact : naviguer ne detruit pas ce qu on ecrivait');

// Le curseur garde la priorite dans un texte multiligne : c est ce qui rend la correction
// d un long message supportable.
champ.value = 'ligne une\nligne deux'; champ.oninput();
fleche('ArrowUp', 15);          // curseur sur la deuxieme ligne
dire(champ.value === 'ligne une\nligne deux',
     'fleche haut au milieu d un texte : le curseur bouge, l historique ne s en mele pas');
fleche('ArrowUp', 3);           // curseur sur la premiere ligne
dire(champ.value === 'troisieme message',
     'mais sur la PREMIERE ligne, elle navigue');

// Taper sort de la navigation : on modifie une copie, jamais l historique.
champ.value = 'troisieme message corrige'; champ.oninput();
dire(histoPos === -1, 'editer sort de la navigation');
dire(histo[0] === 'troisieme message',
     'et l historique n est pas reecrit : ' + histo[0]);

// Echap annule la navigation avant de rendre le clavier.
champ.value = 'brouillon deux'; champ.oninput();
fleche('ArrowUp');
dire(champ.value === 'troisieme message', 'on remonte');
champ._declenche('keydown', { key: 'Escape', preventDefault() {} });
dire(champ.value === 'brouillon deux', 'Echap ramene au brouillon plutot que de quitter');

// Deux fois le meme message n occupe qu une entree.
const avant = histo.length;
champ.value = 'troisieme message'; champ.oninput();
histoAjouter('troisieme message');
dire(histo.length === avant, 'le meme message deux fois de suite n est pas duplique');

// Et ça survit au rechargement : c est tout l interet quand « il y a eu un bug ».
dire(/troisieme message/.test(localStorage.getItem('claude-talk:historique') || ''),
     'l historique est ecrit dans le stockage local');
histo = [];
histoCharger();
dire(histo.length >= 3 && histo[0] === 'troisieme message',
     'et se recharge tel quel : ' + histo.length + ' messages retrouves');

// ---- un message envoye pendant une lecture ne disparait pas ------------------------------
// (suite du bloc precedent : toujours devant la machine)
titre('ce qui attend la fin de la lecture');
// Le defaut : le message PART bien, mais LiveKit le met en file derriere la parole en cours.
// La barre se vidait aussitot et aucune ligne n apparaissait avant plusieurs secondes : le
// texte semblait s etre evapore, et on ne savait pas s il fallait le retaper.
socket.readyState = 1;
enAttenteLecture = []; majEnAttente();
// Etat de repos explicite : une section precedente a teste les boutons de lecture et a laisse
// une lecture en cours. Sans cette remise a zero, on mesurerait l etat laisse par un autre
// test et non celui qu on decrit.
emettre({ genre: 'lecture', actif: false });
const zoneAttente = document.getElementById('en-attente');
const btnCouper = document.getElementById('couper-lecture');
// Ce bouton coupe la lecture DU PC : il n existe que devant la machine. Sur un telephone, le
// haut-parleur de la barre coupe deja ce qui joue ici, et un bouton de plus ne rentre pas.
const hoteAvantLecture = location.hostname;
location.hostname = '127.0.0.1';

dire(zoneAttente.hidden, 'au repos, rien n attend');
dire(btnCouper.hidden, 'et le bouton de coupure est cache : il ne servirait a rien');

emettre({ genre: 'lecture', actif: true, id: 'v1' });
dire(!btnCouper.hidden,
     'une lecture commence : le bouton de coupure apparait dans la barre');

champ.value = 'coupe et fais autre chose'; champ.oninput();
composer.onsubmit({ preventDefault() {} });
dire(!zoneAttente.hidden, 'un message envoye pendant la lecture reste VISIBLE');
dire(/coupe et fais autre chose/.test(zoneAttente.textContent),
     'avec son texte : "' + zoneAttente.textContent.slice(0, 70) + '"');
dire(/fin de la lecture/.test(zoneAttente.textContent),
     'et la raison pour laquelle il ne part pas tout de suite');
dire(champ.value === '', 'la barre est quand meme videe : le message est pris en charge');

// Un second message s ajoute, il ne remplace pas le premier.
champ.value = 'et aussi ceci'; champ.oninput();
composer.onsubmit({ preventDefault() {} });
dire(enAttenteLecture.length === 2, 'deux messages en attente restent deux');
dire(/2 messages/.test(zoneAttente.textContent),
     'et on le dit : "' + zoneAttente.textContent.slice(0, 40) + '"');

// La ligne « toi » atteste la prise en compte : c est le seul signal qui le dit.
emettre({ genre: 'toi', texte: 'coupe et fais autre chose', tape: true });
dire(enAttenteLecture.length === 1,
     'le message pris en compte quitte l attente, l autre reste');
emettre({ genre: 'toi', texte: 'et aussi ceci', tape: true });
dire(zoneAttente.hidden, 'les deux traites : la zone disparait');

// Cliquer coupe la lecture.
envoyes.length = 0;
btnCouper.onclick();
dire(envoyes.some(o => o.cmd === 'couper_lecture'),
     'le bouton de la barre coupe bien la lecture');
emettre({ genre: 'lecture', actif: false });
dire(btnCouper.hidden, 'la lecture finie, le bouton se retire');

location.hostname = hoteAvantLecture;   // fin du bloc « devant la machine »

// ---- rejeu de l etat a la connexion --------------------------------------------------------
titre('un agent neuf renumerote depuis 1 : la page restee ouverte l entend quand meme');
// 28 decembre 2026 : apres une mise a jour, la page ignorait tout ce que disait l'agent neuf
// — ses numeros etaient plus petits que les siens — et la conversation semblait morte.
{
  suivreSerie('ancien');
  recevoir({ genre: 'toi', n: vuJusqua + 5000, texte: 'avant la mise a jour', h: '12:00:00' });
  champ.value = 'mon brouillon';
  const avant = flux.children.length;
  suivreSerie('ancien');
  dire(flux.children.length === avant, 'une simple reconnexion au meme agent ne vide rien');
  suivreSerie(undefined);
  dire(flux.children.length === avant, 'un agent d avant, qui ne se nomme pas, non plus');
  suivreSerie('neuf');
  recevoir({ genre: 'etat', n: 1, vers: 'listening' }, true);
  recevoir({ genre: '_histoire', evenements: [
    { genre: 'toi', n: 2, texte: 'avant la mise a jour', h: '12:00:00' }] });
  dire(flux.children.length === 1 && vuJusqua === 2,
       'l agent neuf est entendu, et la conversation n est pas affichee deux fois ('
       + flux.children.length + ' ligne)');
  dire(champ.value === 'mon brouillon', 'le brouillon de la barre reste');
  champ.value = '';
}

titre('rejeu de l etat : les listes se remplissent quel que soit l ordre des numeros');
// Le bug, reproduit : le serveur rejoue l'etat dans l'ordre de son dictionnaire, donc le quota
// (numero eleve, republie a chaque tour) arrive AVANT les modeles (numero bas, publies au
// demarrage). La page prenait ces derniers pour du deja-vu — listes vides, historique muet,
// sur toute page ouverte apres les premieres minutes. Un etat n'est pas un evenement : il ne
// passe pas par le compteur monotone.
{
  const base = vuJusqua + 1000;
  selModele.innerHTML = ''; selEffort.innerHTML = '';
  const avant = flux.children.length;
  recevoir({ genre: 'quota', n: base + 116, fenetres: [] }, true);
  recevoir({ genre: 'modeles', n: base + 9, liste: [{ cle: 'opus', libelle: 'Opus 5' }], actuel: 'opus' }, true);
  recevoir({ genre: 'efforts', n: base + 12, liste: [{ cle: 'xhigh', libelle: 'tres eleve' }], actuel: 'xhigh' }, true);
  recevoir({ genre: 'config', n: base + 8, valeurs: { projet: '/x' }, h: '12:00:00' }, true);
  dire(selModele.innerHTML.includes('Opus 5'),
       'les modeles rejoues apres un quota plus recent remplissent bien la liste');
  dire(selEffort.innerHTML.includes('tres eleve'), 'les efforts aussi');
  const apresEtat = flux.children.length;
  dire(apresEtat === avant, 'la configuration ne pose plus de carte dans le flux');
  dire(/claude-talk/.test(document.title) && /x/.test(document.title),
       'mais elle nomme toujours la fenetre : "' + document.title + '"');

  // Puis l'historique, qui contient les MEMES evenements : rien en double, le reste s'affiche.
  recevoir({ genre: '_histoire', evenements: [
    { genre: 'config', n: base + 8, valeurs: { projet: '/x' }, h: '12:00:00' },
    { genre: 'modeles', n: base + 9, liste: [{ cle: 'opus', libelle: 'Opus 5' }], actuel: 'opus', h: '12:00:00' },
    { genre: 'toi', n: base + 10, texte: 'bonjour', h: '12:00:00' },
    { genre: 'quota', n: base + 116, fenetres: [], h: '12:00:00' },
  ] });
  const ajoutees = flux.children.length - apresEtat;
  dire(ajoutees === 1, 'l historique n ajoute que ce qui n a pas ete rejoue comme etat ('
       + ajoutees + ' ligne ajoutee, 1 attendue)');
  dire(vuJusqua >= base + 10, 'et le compteur avance avec l historique (' + vuJusqua + ')');

  // Une reconnexion rejoue le meme etat : la carte ne se dedouble pas, la liste reste pleine.
  const n2 = flux.children.length;
  recevoir({ genre: 'config', n: base + 8, valeurs: { projet: '/x' }, h: '12:00:00' }, true);
  recevoir({ genre: 'modeles', n: base + 9, liste: [{ cle: 'opus', libelle: 'Opus 5' }], actuel: 'opus' }, true);
  dire(flux.children.length === n2, 'une reconnexion ne dedouble pas la carte de configuration');
  dire(selModele.innerHTML.includes('Opus 5'), 'et la liste des modeles est toujours la');
  __n = Math.max(__n, base + 200);
}

// ---- images jointes ---------------------------------------------------------------------
titre('images jointes');
// Ce qui part reellement : une piece prete, un message, et ce que la socket recoit. Les
// chemins ne sont plus colles au texte par la page mais DECLARES a l agent : c est lui qui
// les accole au moment de l envoi, donc une photo suit aussi une phrase DITE — avant, joindre
// puis parler envoyait la phrase sans l image, sans un mot.
socket = new WebSocket(); socket.readyState = 1; envoyes.length = 0;
jointes.length = 0;
jointes.push({ chemin: '/home/x/.cache/claude-talk/images/maquette.png', url: 'blob:fantome' });
majJointes();
const decl = envoyes.filter(o => o.cmd === 'jointes').pop();
dire(!!decl && decl.chemins.length === 1 && decl.chemins[0].endsWith('/maquette.png'),
     'la piece prete est declaree a l agent des qu elle est la');
dire(!!decl && !JSON.stringify(decl).includes('blob:'),
     'et jamais l adresse locale de la vignette, qui ne veut rien dire sur la machine');
champ.value = 'voici la maquette';
composer.onsubmit({ preventDefault() {} });
const envoiImage = envoyes.find(o => o.cmd === 'texte');
dire(!!envoiImage && envoiImage.texte === 'voici la maquette',
     'le message dit ce qu on a ecrit, les chemins ne l encombrent plus');
dire(jointes.length === 0, 'les pieces sont retirees apres l envoi');
const apres = envoyes.filter(o => o.cmd === 'jointes').pop();
dire(!!apres && apres.chemins.length === 0, 'et l agent sait que plus rien n attend');
dire(imagesPretes === 0 && btnEnvoyer.disabled, 'et le bouton retombe au repos');

// Une photo SANS phrase part quand meme : c est « regarde ca », et l agent met les mots.
envoyes.length = 0; champ.value = ''; champ.oninput();
jointes.push({ chemin: '/home/x/.cache/claude-talk/images/erreur.png', url: 'blob:fantome' });
majJointes();
dire(btnEnvoyer.disabled === false, 'une photo seule suffit a activer l envoi');
composer.onsubmit({ preventDefault() {} });
dire(!!envoyes.find(o => o.cmd === 'texte'), 'et le message part sans qu on ait rien ecrit');
jointes.length = 0; majJointes();

// ---- ce qui est parti mais pas encore pris en compte ------------------------------------
titre('messages en vol : visibles jusqu a l echo, rendus en cas d echec');
socket = new WebSocket(); socket.readyState = 1; envoyes.length = 0; enVol.length = 0;
noteBarre(null);
champ.value = 'corrige le titre de la page';
composer.onsubmit({ preventDefault() {} });
dire(enVol.length === 1 && enVol[0].texte === 'corrige le titre de la page',
     'le message envoye est en vol');
dire(!document.getElementById('en-vol').hidden, 'et la barre le montre');
dire(champ.value === '', 'le champ est vide : il est parti');
emettre({ genre: 'toi', texte: 'corrige le titre de la page', tape: true });
dire(enVol.length === 0, 'l echo « toi » du serveur le retire');
dire(document.getElementById('en-vol').hidden, 'et la barre se referme');

champ.value = 'deploie en prod';
composer.onsubmit({ preventDefault() {} });
emettre({ genre: 'erreur', commande: 'texte', message: 'deploie en prod',
          texte: 'la commande « texte » a echoue — details dans les logs' });
dire(champ.value === 'deploie en prod', 'un echec du serveur remet le message dans le champ');
dire(enVol.length === 0, 'et il n est plus en vol');
const noteEchec = document.getElementById('note-barre');
dire(!noteEchec.hidden && /echoue/.test(noteEchec.textContent),
     'la raison est affichee : ' + noteEchec.textContent);
dire(noteEchec.classList.contains('collante'), 'et elle reste tant qu on n ecrit pas');
champ.oninput();
dire(noteEchec.hidden, 'ecrire la fait disparaitre');

champ.value = 'autre message'; composer.onsubmit({ preventDefault() {} });
emettre({ genre: 'erreur', texte: 'quota Azure de transcription épuisé' });
dire(enVol.length === 1 && champ.value === '',
     'une erreur sans rapport avec un message ne le rend pas');
dire(!noteEchec.hidden, 'mais elle se lit dans la barre');
emettre({ genre: 'toi', texte: 'autre message' });
dire(enVol.length === 0, 'et le message suit son cours');


// ---- la liaison : une veille du telephone n'est pas une panne ---------------------------
titre('liaison : veille, reseau, socket zombie');
// Le symptome de depart : on verrouille son telephone pendant que Claude travaille, on
// revient, et la page dit « deconnecte » sans rien tenter de visible. Le reseau n'a jamais
// bronche — c'est l'onglet qui a ete gele, et la page comptait ca comme un echec.
const etatEl = document.getElementById('etat');
const ouvrirSock = () => {
  const s = sockets[sockets.length - 1];
  s.readyState = 1; socket.readyState = 1;
  if (socket.onopen) socket.onopen();
  return s;
};
const fermerSock = (code, raison) => { socket.readyState = 3; socket.onclose({ code, reason: raison }); };

sockets.length = 0;
brancher();
ouvrirSock();
const sockOuvertes = sockets.length;
dire(sockOuvertes === 1, 'une seule socket a l ouverture (' + sockOuvertes + ')');

// 1. Coupure SUBIE en arriere-plan : pas un echec, et rien a tenter tout de suite.
document.visibilityState = 'hidden';
fermerSock(1006);
dire(echecs === 0, 'une coupure en arriere-plan ne compte pas comme un echec (' + echecs + ')');
dire(sockets.length === 1, 'et rien n est rebranche tant que la page est cachee');
dire(!/deconnect|déconnect/.test(etatEl.textContent),
     'l etat ne dit pas « deconnecte » : ' + etatEl.textContent);

// 2. Le retour sur la page rebranche IMMEDIATEMENT.
document.visibilityState = 'visible';
declencher('visibilitychange');
dire(sockets.length === 2, 'revenir sur la page rebranche tout de suite (' + sockets.length + ' sockets)');
dire(/veille|arrière-plan/.test(etatEl.title || ''),
     'et l infobulle dit pourquoi la liaison etait tombee : ' + etatEl.title);
ouvrirSock();
dire(echecs === 0, 'la reconnexion reussie repart de zero');

// 3. Une socket VIVANTE ne se fait pas rebrancher pour rien : c est ce qui coupait la
//    liaison alors qu elle allait bien.
const avantVis = sockets.length;
declencher('visibilitychange');
dire(sockets.length === avantVis, 'revenir sur une liaison saine ne la coupe pas');

// 4. La socket zombie : « ouverte » mais plus aucun signe du serveur depuis longtemps.
//    Sans le pouls, cette page restait morte en ayant l air vivante.
dernierPouls = Date.now() - 120000;
declencher('visibilitychange');
dire(sockets.length === avantVis + 1, 'une socket ouverte mais muette depuis 2 min est rebranchee');
ouvrirSock();

// 5. Le pouls du serveur : signe de vie ET information.
socket.onmessage({ data: JSON.stringify({ genre: '_pouls', depuis: 630, clients: 2,
                                          travail: true, pret: true, en_attente: 0,
                                          evenements: 412 }) });
dire(serveur && serveur.evenements === 412, 'le pouls est retenu');
dire(/tour est en cours/.test(motDuServeur()) && /412/.test(motDuServeur()),
     'et il se raconte : ' + motDuServeur());

// 6. Le bonjour de reprise : ce qu on vient de retrouver, dit une fois.
socket.onmessage({ data: JSON.stringify({ genre: '_bonjour', rejoue: 128, travail: true,
                                          pret: true, depuis: 630, evenements: 412 }) });
const noteRep = document.getElementById('note-barre');
dire(!noteRep.hidden && /128/.test(noteRep.textContent) && /en cours/.test(noteRep.textContent),
     'la reprise dit ce qu elle a retrouve : ' + noteRep.textContent);

// 7. Une vraie coupure, page visible : la, on compte, on espace, et on le DIT.
document.visibilityState = 'visible';
fermerSock(1006);
dire(echecs === 1, 'une coupure page ouverte compte comme un echec');
dire(/reconnexion/.test(etatEl.textContent), 'l etat annonce la tentative : ' + etatEl.textContent);
dire(/coupure réseau/.test(etatEl.title || ''),
     'et l infobulle traduit le code de fermeture : ' + etatEl.title);
const attente1 = prochaineTentative - Date.now();
echecs = 5; fermerSock(1006);
const attente2 = prochaineTentative - Date.now();
dire(attente2 > attente1, 'les tentatives s espacent (' + Math.round(attente1) + ' ms puis '
     + Math.round(attente2) + ' ms)');
// La pastille reste COURTE : elle partage sa ligne avec le titre de la conversation, et
// chaque caractere qu elle prend est pris a lui. Elle dit l essentiel — deconnecte, et dans
// combien de temps — et sa couleur fait le reste. Le detail vit dans le panneau de liaison.
dire(/déconnecté/.test(etatEl.textContent) && etatEl.textContent.length < 22,
     'apres plusieurs echecs, une pastille courte qui dit deconnecte : ' + etatEl.textContent);
dire(etatEl.className.includes('e-perdu'),
     'et sa couleur change — le rouge de la liaison perdue, pas le bleu de l ecoute');
// Le placeholder ne porte plus que ce qui concerne CE champ : ce qui arrive au texte qu on
// y ecrit. Le reste — cause, numero d essai, geste a faire — est dans le panneau, qui a la
// largeur et les boutons pour le porter.
dire(/partira/.test(champ.placeholder) && champ.placeholder.length < 70,
     'la barre ne dit plus que le sort du texte en cours : ' + champ.placeholder);
coupeDepuis = Date.now() - 30000;
direLiaison();
dire(/essai \d+/.test(document.getElementById('l-cause').textContent),
     'le numero d essai est dans le panneau : '
     + document.getElementById('l-cause').textContent.split('\n')[0]);

// 8. Hors ligne : ce n est pas la meme chose qu une panne du serveur, et ca se dit autrement.
navigator.onLine = false;
declencher('offline');
dire(/hors ligne/.test(etatEl.textContent), 'hors ligne se distingue de deconnecte : '
     + etatEl.textContent);
navigator.onLine = true;
const avantReseau = sockets.length;
declencher('online');
dire(sockets.length === avantReseau + 1, 'le retour du reseau rebranche tout de suite');
ouvrirSock();

// 8b. Marteler ne doit pas etre possible : pendant qu'une tentative est en vol, cliquer
//     encore ne doit pas la fermer pour en rouvrir une — c'est un serveur qui redemarre
//     qu'on frappe, au pire moment.
fermerSock(1006);
const sockEnVol = sockets.length;
socket.readyState = 0;
reconnecter(); reconnecter(); reconnecter();
dire(sockets.length === sockEnVol, 'trois clics pendant une tentative en vol n en ouvrent pas trois');
ouvrirSock();

// 8c. LE cas du telephone : la socket se dit OUVERTE mais elle est morte. Revenir sur la
//     page ne doit pas se contenter de regarder `readyState` — il ment, et c'est pour ca
//     qu'un message envoye juste avant la veille partait dans le vide, avec une page qui
//     avait l'air branchee. On pose la question, et on croit la reponse.
dernierPouls = Date.now();          // fraiche en apparence : la peremption ne verra rien
envoyes.length = 0;
declencher('visibilitychange');
dire(envoyes.some(o => o.cmd === 'ping'),
     'revenir sur une socket qui a l air saine envoie une sonde au serveur');
const avantSonde = sockets.length;
dire(sockets.length === avantSonde, 'et ne la coupe pas avant d avoir la reponse');
// Le serveur repond : rien ne bouge, la liaison etait bonne.
socket.onmessage({ data: JSON.stringify({ genre: '_pouls', pret: true, evenements: 9 }) });

// 9. L'infobulle ne doit pas rester bloquee sur la derniere panne : sur une pastille verte,
//    lire « coupure reseau » en survolant est exactement le genre d'information fausse qu'on
//    cherche a supprimer ici.
emettre({ genre: 'etat', vers: 'thinking' });
dire(!/coupure/.test(etatEl.title || ''),
     'une liaison revenue efface le motif de la derniere coupure : ' + etatEl.title);
dire(/agent prêt|signe du serveur/.test(etatEl.title || ''),
     'et dit ce que le serveur raconte de lui-meme');

// ---- la reponse ecrite se lit, la reponse parlee s ecoute ---------------------------------
// Le defaut : l ecrit etait contraint a la prose continue, sans markdown, pour que la
// synthese vocale sonne juste. Or la synthese ne lit pas ce texte — un second modele en
// fabrique une version parlee. On payait donc une contrainte orale sur le seul contenu qui
// se lit avec les yeux : un bloc gris sans relief, sur un telephone, au milieu d un flux.
titre('reponse ecrite : du markdown rendu, pas un pave');
dire(md('**gras**') === '<p><strong>gras</strong></p>', 'le gras est du gras : ' + md('**gras**'));
dire(/<em>/.test(md('un mot *en italique* ici')), 'l italique aussi');
dire(md('- un\n- deux') === '<ul><li>un</li><li>deux</li></ul>', 'une liste est une liste');
dire(/<ol><li>premier/.test(md('1. premier\n2. second')), 'une liste numerotee garde son ordre');
dire(/<h4>Titre<\/h4>/.test(md('## Titre')),
     'les titres tiennent dans le flux : toujours h4, jamais une banniere plus grosse que l en-tete');
dire(/<code>fichier\.py<\/code>/.test(md('vois `fichier.py`')), 'le code reste du code');
dire(/<pre><code>const a = 1 &lt; 2;<\/code><\/pre>/.test(md('```\nconst a = 1 < 2;\n```')),
     'un bloc de code est rendu ET echappe');
dire(/<blockquote>/.test(md('> cite')), 'une citation se distingue');
dire(md('a\nb') === '<p>a<br>b</p>',
     'un retour a la ligne simple reste une coupe : elle porte du sens sur un ecran etroit');
dire(md('un\n\ndeux') === '<p>un</p><p>deux</p>', 'une ligne vide separe deux paragraphes');

// La securite, et elle n est pas theorique : ce texte vient d un modele qui vient de lire
// des fichiers et des pages web. On echappe D ABORD, on balise ensuite — rien de ce qui
// arrive ne peut devenir une balise.
dire(!/<script>/.test(md('<script>alert(1)</script>')),
     'une balise dans la reponse reste du texte : ' + md('<script>alert(1)</script>'));
dire(!/<img/.test(md('<img src=x onerror=alert(1)>')), 'une image piegee aussi');
dire(/href="https:\/\/x\.fr"/.test(md('[lien](https://x.fr)')), 'un vrai lien est cliquable');
dire(!/href/.test(md('[piege](javascript:alert(1))')),
     'un lien javascript: redevient du texte — on tape au doigt sans reflechir : '
     + md('[piege](javascript:alert(1))'));
dire(md('code avec `a ** b` dedans') === '<p>code avec <code>a ** b</code> dedans</p>',
     'ce qui est dans du code n est plus interprete : ' + md('code avec `a ** b` dedans'));

// ---- le bloc de code : un objet qu on prend, pas du texte qu on lit ----------------------
// Sur un telephone, selectionner un bloc a la main veut dire viser le premier caractere,
// tenir, et faire glisser jusqu au bout sans que la page defile. Personne ne le fait deux
// fois : le bloc sort donc du paragraphe, avec une barre qui dit la langue et un bouton.
titre('bloc de code : un cadre, une langue, un bouton');
const figBash = md('```bash\nls -la\n```');
dire(/<figure class="bloc">/.test(figBash), 'le bloc a son propre cadre : ' + figBash);
dire(/<span class="langue">bash<\/span>/.test(figBash),
     'la langue du fence devient l etiquette du cadre');
dire(/class="copier"/.test(figBash) && /<button type="button"/.test(figBash),
     'et un vrai bouton, pas une zone cliquable devinee');
dire(/<span class="langue">texte<\/span>/.test(md('```\nsans langue\n```')),
     'un fence nu dit « texte » plutot que de laisser l etiquette vide');
dire(!/<script>alert/.test(md('```js\n<script>alert(1)</script>\n```')),
     'et ce qu il contient reste echappe : ' + md('```js\n<script>alert(1)</script>\n```'));
// Le fence non ferme arrive a CHAQUE reponse en cours de frappe : le bloc doit se rendre
// quand meme, sinon le code apparait en clair puis saute dans son cadre a la derniere ligne.
dire(/<figure class="bloc">/.test(md('```py\nx = 1')),
     'un bloc encore ouvert se rend deja dans son cadre');

titre('copier un bloc : le presse-papier, et le repli qui sert vraiment');
async function testerCopie() {
  const vraiSecure = window.isSecureContext;
  const vraiPresse = navigator.clipboard;
  let recu = null;
  window.isSecureContext = true;
  navigator.clipboard = { writeText: (t) => { recu = t; return Promise.resolve(); } };
  await copierTexte('ls -la');
  dire(recu === 'ls -la', 'en contexte securise, le texte part au presse-papier du navigateur');

  // Le cas qui compte : la page est servie en http sur l IP de la machine, donc depuis le
  // telephone — l usage principal — navigator.clipboard n existe PAS. Sans ce repli, le
  // bouton ne marcherait que sur le PC qui n en a pas besoin.
  window.isSecureContext = false;
  let copiee = null;
  document.execCommand = (c) => {
    if (c !== 'copy') return false;
    const z = document.body.children[document.body.children.length - 1];
    copiee = z ? z.value : null;
    return true;
  };
  const avant = document.body.children.length;
  await copierTexte('git status');
  dire(copiee === 'git status', 'hors contexte securise, le repli copie le meme texte');
  dire(document.body.children.length === avant,
       'et il ne laisse pas son champ cache derriere lui dans la page');

  let refus = false;
  document.execCommand = () => false;
  await copierTexte('rien').catch(() => { refus = true; });
  dire(refus, 'un refus se SAIT : le bouton pourra le dire au lieu de ne rien faire');

  window.isSecureContext = vraiSecure;
  navigator.clipboard = vraiPresse;
  delete document.execCommand;
}

// Ce qui arrive en MORCEAUX. Une liste a moitie arrivee n est pas du markdown valide : on
// garde le brut et on re-rend l ensemble, au lieu d empiler des fragments rendus.
async function testerEcritEnMorceaux() {
  titre('reponse ecrite : les morceaux se re-rendent, ils ne s empilent pas');
  flux.children.length = 0; dernier = null; enRejeu = true;
  nouveauTour();          // sinon la ligne ecrite du cas precedent recueille ces morceaux
  actifs.add('texte');
  ajouter({ genre: 'texte', n: 9100, h: '10:00', texte: '**voila** ce que j ai fait :\n' });
  ajouter({ genre: 'texte', n: 9101, h: '10:00', texte: '- un point\n', suite: true });
  ajouter({ genre: 'texte', n: 9102, h: '10:00', texte: '- un autre', suite: true });
  const ligneTexte = flux.children[flux.children.length - 1];
  dire(flux.children.length === 1, 'les morceaux restent une seule ligne');
  dire(ligneTexte.brutMd === '**voila** ce que j ai fait :\n- un point\n- un autre',
       'le texte brut est conserve entier, pour pouvoir re-rendre');
  await new Promise(r => setTimeout(r, 30));
  const rendu = ligneTexte.querySelector('.propos').innerHTML;
  dire(/<strong>voila<\/strong>/.test(rendu)
       && /<ul><li>un point<\/li><li>un autre<\/li><\/ul>/.test(rendu),
       'et le rendu porte le gras ET la liste complete : ' + rendu);
  enRejeu = false;
}

// ---- la connexion qui n aboutit jamais ----------------------------------------------------
// LE defaut du telephone, et le plus couteux parce qu il ne se voit pas : une socket peut
// rester en CONNECTING indefiniment — le navigateur a lance le handshake, les paquets partent
// dans le vide (bascule wifi/4G, passerelle qui avale la connexion) — et il n emet NI `open`
// NI `close`. Or tout le rebranchement est accroche a `onclose`. Sans fermeture, rien ne
// reprogramme rien : « reconnexion… » reste a l ecran pour toujours, et seul le fait de
// quitter l application et d y revenir reveille la page.
async function testerLiaisonQuiNAboutitPas() {
  const pause = (ms) => new Promise(r => setTimeout(r, ms));
  const etatEl = document.getElementById('etat');
  titre('liaison : une tentative qui n aboutit pas doit en relancer une autre');

  const gardeOuverture = DELAI_OUVERTURE, gardeVeille = DELAI_VEILLE;
  const attentes = ATTENTES.slice();
  for (let i = 0; i < ATTENTES.length; i++) ATTENTES[i] = 20;   // pas d attente reelle ici
  DELAI_OUVERTURE = 30;
  document.visibilityState = 'visible';
  navigator.onLine = true;
  globalThis.santeHS = false;

  sockets.length = 0; echecs = 0; serveurRepond = null;
  brancher();
  dire(sockets.length === 1 && sockets[0].readyState === 0,
       'la tentative part et reste en cours de connexion');
  await pause(120);
  dire(sockets.length > 1,
       'une socket qui n aboutit pas est jetee et une autre est tentee ('
       + sockets.length + ' tentatives)');
  dire(echecs > 0, 'et ca compte comme un echec, donc les tentatives vont s espacer');
  dire(/ouverture|réponse/.test(etatEl.title || ''),
       'la cause est dite : ' + etatEl.title);

  // Le diagnostic : apres quelques essais, on demande au serveur HTTP s il est la. Repondre
  // « reconnexion » sans savoir laisse fixer un ecran pendant que plus personne n ecoute.
  globalThis.santeHS = true;
  requetes.length = 0;
  echecs = 4; serveurRepond = null; coupeDepuis = Date.now() - 60000;
  programmerRebranche();
  dire(requetes.some(r => String(r.url).indexOf('sante=') >= 0),
       'apres plusieurs echecs, la page demande au serveur HTTP s il repond encore');
  await pause(5);
  dire(serveurRepond === false, 'et retient que la machine ne repond plus du tout');
  dire(/agent arrêté/.test(etatEl.textContent),
       'l etat le DIT au lieu de promettre une reconnexion : ' + etatEl.textContent);
  dire(/fermée/.test(document.getElementById('l-titre').textContent),
       'et le panneau NOMME ce qui se passe : ' + document.getElementById('l-titre').textContent);
  dire(document.getElementById('l-actions').children.length >= 1,
       'avec le geste qui repare, a portee de pouce — pas une phrase a lire');

  // La machine repond mais le flux ne s etablit pas : ce n est pas la meme panne, ni le meme
  // geste. Confondre les deux envoie relancer un agent qui tourne tres bien.
  globalThis.santeHS = false;
  serveurRepond = null; diagEnCours = false;
  diagnostiquerPanne();
  await pause(5);
  dire(serveurRepond === true && !/agent arrêté/.test(etatEl.textContent),
       'une machine qui repond en HTTP ne se dit pas « arretee » : ' + etatEl.textContent);
  dire(/flux/.test(document.getElementById('l-dit').textContent),
       'et le panneau dit ou est le probleme : ' + document.getElementById('l-dit').textContent);

  // Un appui sur l etat REESSAYE. C est le geste qu on fait devant un compte a rebours en se
  // demandant s il sert a quelque chose ; le faire attendre vingt secondes de plus pour rien
  // etait la pire reponse possible.
  const avantAppui = sockets.length;
  etatEl.onclick();
  dire(sockets.length === avantAppui + 1, 'appuyer sur l etat relance une tentative tout de suite');

  // Le constructeur qui JETTE — contexte mixte, trop de sockets. L exception traversait
  // brancher() : plus de minuterie, plus de socket, donc plus jamais de tentative.
  const vraiWS = globalThis.WebSocket;
  globalThis.WebSocket = function () { throw new Error('refus du navigateur'); };
  globalThis.WebSocket.OPEN = 1;
  echecs = 0;
  brancher();
  globalThis.WebSocket = vraiWS;
  dire(reconnexionPrevue === true && echecs === 1,
       'une ouverture qui jette ne tue pas la page : une tentative reste programmee');
  dire(/refus du navigateur/.test(etatEl.title || ''),
       'et on sait pourquoi : ' + etatEl.title);

  // La surveillance continue, page ouverte sous les yeux. `perimee()` existait mais rien ne
  // la consultait tant qu on ne revenait pas sur la page : une socket zombie restait donc
  // invisible exactement dans le cas ou l on regarde l ecran en attendant une reponse.
  arreterRebranche();
  sockets.length = 0;
  brancher();
  const z = sockets[sockets.length - 1];
  z.readyState = 1; socket.readyState = 1; if (socket.onopen) socket.onopen();
  dernierPouls = Date.now() - 120000;        // plus un signe depuis deux minutes
  DELAI_VEILLE = 20;
  surveillerLiaison();
  await pause(60);
  dire(sockets.length > 1,
       'une socket muette est remplacee SANS qu on ait a quitter la page ('
       + sockets.length + ' tentatives)');

  // ---- la reconnexion sans fin, et sans un mot ------------------------------------------
  // Le defaut vecu : on quitte l application, on revient, « reconnexion… » et trois points
  // pour toujours. Aucune information : ni depuis quand, ni pourquoi, ni si l agent est
  // encore la. La cause etait ici — chaque retour sur la page appelle rebrancherMaintenant,
  // qui remettait le compteur d echecs a zero. Or tous les seuils qui RENSEIGNENT sont
  // accroches a ce compteur : interroger le serveur en HTTP, dire « deconnecte », ouvrir la
  // boite de diagnostic. Un telephone qu on reprend toutes les trente secondes ne les
  // atteignait donc jamais.
  if (veilleLiaison) { clearInterval(veilleLiaison); veilleLiaison = null; }
  arreterRebranche();
  sockets.length = 0; echecs = 0; coupeDepuis = 0; serveurRepond = null;
  brancher();
  await pause(120);                       // quelques tentatives qui n aboutissent pas
  const apresEchecs = echecs;
  dire(apresEchecs >= 2, 'les echecs s accumulent (' + apresEchecs + ')');
  rebrancherMaintenant('retour sur la page', true);
  dire(echecs >= apresEchecs,
       'revenir sur la page n EFFACE pas le compteur d echecs (' + echecs + ') — sinon on '
       + 'reessaie eternellement sans jamais franchir le seuil qui informe');
  coupeDepuis = Date.now() - 60000;
  direLiaison();
  const pan = document.getElementById('liaison');
  dire(!!pan && !pan.hidden,
       'et au bout d une minute la page DIT ce qu elle sait, au lieu des trois points');
  const sockAvant = sockets.length;
  await pause(120);
  dire(sockets.length > sockAvant, 'tout en continuant d essayer : rien n est abandonne');

  // Une ouverture reussie, elle, repart vraiment de zero : c est la seule preuve qu il n y a
  // plus d echec a compter.
  arreterRebranche();
  sockets.length = 0; brancher();
  const bonne = sockets[sockets.length - 1];
  bonne.readyState = 1; socket.readyState = 1; if (socket.onopen) socket.onopen();
  dire(echecs === 0 && !document.getElementById('diag-ws'),
       'une ouverture reussie remet le compteur a zero et retire le diagnostic');

  // ---- le filet qui se desarmait tout seul ----------------------------------------------
  // Une socket fermee pendant que la page etait en arriere-plan laisse `reconnexionPrevue`
  // a vrai SANS aucune minuterie : la reprise est confiee au retour sur la page. Quand ce
  // retour n emet pas `visibilitychange` — page gelee puis restauree — plus personne ne
  // rebranchait, et la surveillance refusait d intervenir a cause de ce drapeau. Page morte,
  // affichant « reconnexion… », pour toujours.
  arreterRebranche();
  sockets.length = 0;
  document.visibilityState = 'hidden';
  brancher();
  const enFond = sockets[sockets.length - 1];
  enFond.readyState = 1; socket.readyState = 1; if (socket.onopen) socket.onopen();
  fermerSock(1006);
  dire(reconnexionPrevue === true && !minuterieRebranche,
       'coupure en arriere-plan : la reprise est differee, aucune minuterie ne tourne');
  document.visibilityState = 'visible';     // on revient, mais sans visibilitychange
  const avantFilet = sockets.length;
  DELAI_VEILLE = 20;
  surveillerLiaison();
  await pause(60);
  dire(sockets.length > avantFilet,
       'la surveillance rattrape le cas et rebranche d elle-meme ('
       + (sockets.length - avantFilet) + ' tentative(s))');
  if (veilleLiaison) { clearInterval(veilleLiaison); veilleLiaison = null; }

  // ---- une socket ouverte qui ne dit jamais rien -----------------------------------------
  // Le dernier chemin vers « reconnexion… » eternel : le navigateur a ouvert la liaison —
  // donc ni `onclose` ni le garde-temps d ouverture ne parlent — mais le serveur n envoie
  // pas un octet. On attendait les 70 s de perimee() pour s en apercevoir.
  arreterRebranche();
  const gardeBonjour = DELAI_BONJOUR;
  DELAI_BONJOUR = 30;
  DELAI_OUVERTURE = 5000;     // sinon c est LUI qui tire, et on testerait l autre garde
  sockets.length = 0;
  brancher();
  const muette = sockets[sockets.length - 1];
  muette.readyState = 1; socket.readyState = 1; if (socket.onopen) socket.onopen();
  const avantMuette = sockets.length;
  await pause(80);
  dire(sockets.length > avantMuette,
       'une socket ouverte qui ne rejoue rien est jetee au lieu d etre attendue');
  dire(/rejoué/.test(causeCoupure), 'et la cause est nommee : ' + causeCoupure);
  DELAI_BONJOUR = gardeBonjour; DELAI_OUVERTURE = 30;

  DELAI_VEILLE = gardeVeille; DELAI_OUVERTURE = gardeOuverture;
  for (let i = 0; i < attentes.length; i++) ATTENTES[i] = attentes[i];
  if (veilleLiaison) { clearInterval(veilleLiaison); veilleLiaison = null; }
  arreterRebranche();
  echecs = 0; serveurRepond = null; coupeDepuis = 0; causeCoupure = '';
  sockets.length = 0; brancher();
  const fin = sockets[sockets.length - 1];
  fin.readyState = 1; socket.readyState = 1; if (socket.onopen) socket.onopen();
}

// ---- une page qui se sait perimee ---------------------------------------------------------
titre('version : developper l application depuis l application');
const btnMaj = document.getElementById('maj-page');
brancher(); ouvrirSock();      // il faut une socket branchee pour recevoir un pouls
dire(btnMaj.hidden, 'rien a proposer tant que les versions concordent');

// Le piege : le serveur gardait la page en memoire au demarrage. Modifier le code, recharger
// l onglet, ne rien voir changer — et chercher un bug dans un correctif absent.
socket.onmessage({ data: JSON.stringify({ genre: '_pouls', version: 999, pret: true }) });
dire(!btnMaj.hidden, 'une version plus recente cote serveur fait apparaitre le bouton');
dire(typeof btnMaj.onclick === 'function', 'et il sait recharger');

socket.onmessage({ data: JSON.stringify({ genre: '_pouls', version: MA_VERSION, pret: true }) });
dire(btnMaj.hidden, 'la meme version le fait disparaitre');

// Un serveur muet sur sa version ne doit rien declencher : mieux vaut ne rien proposer que
// proposer un rechargement sans raison.
socket.onmessage({ data: JSON.stringify({ genre: '_pouls', pret: true }) });
dire(btnMaj.hidden, 'et une version absente ne propose rien');

// ---- reprendre une conversation, c est ne PAS en ouvrir une neuve -------------------------
titre('titre de l en-tete : le projet, et l identite de la conversation');
recevoir({ genre: 'conversations', n: 8600, h: '10:00', dossier: '/p/claude-talk',
  courante: 'sess-abc',
  liste: [{ session_id: 'sess-abc', titre: 'la barre du bas', projet: 'claude-talk',
            tours: 42, ici: true },
          { session_id: 'sess-xyz', titre: 'autre sujet', projet: 'claude-talk',
            tours: 3, ici: true }] });
const zoneOu = document.getElementById('ou');
// Ce qu on cherche en levant les yeux, c est OU l on est. Le sujet, on le lit dans le flux
// juste en dessous : il prenait la place d une information qu on ne demandait pas.
dire(zoneOu.textContent === 'claude-talk',
     'le titre porte le projet, et lui seul : ' + JSON.stringify(zoneOu.textContent));
dire(/la barre du bas/.test(zoneOu.title),
     'le sujet reste en infobulle, ou il ne coute aucune place : ' + zoneOu.title);

// Le defaut repare : la liste part AVANT que le SDK ait rendu son identifiant, donc
// « courante » arrivait vide. Le projet, lui, est connu des le depart.
recevoir({ genre: 'conversations', n: 8601, h: '10:00', dossier: '/p/claude-talk',
  courante: null,
  liste: [{ session_id: 'sess-abc', titre: 'la barre du bas', projet: 'claude-talk',
            tours: 42, ici: true }] });
dire(zoneOu.textContent === 'claude-talk',
     'sans conversation courante, le projet reste juste — on est bien dedans');
dire(/nouvelle conversation/.test(zoneOu.title),
     'et l infobulle dit qu on n a pas encore identifie laquelle : ' + zoneOu.title);

// L identifiant confirme arrive ensuite, et recale l identite.
emettre({ genre: 'session', id: 'sess-abc', repris: true, tours: 42 });
dire(/la barre du bas/.test(zoneOu.title),
     'l evenement session recale la conversation : ' + zoneOu.title);

// Et s il DEMENT la reprise — Claude Code ouvre une neuve sans rien dire — l infobulle suit.
emettre({ genre: 'session', id: 'sess-neuve', repris: false, tours: 0 });
dire(/nouvelle conversation/.test(zoneOu.title),
     'une reprise qui echoue ne ment pas non plus');
dire(zoneOu.textContent === 'claude-talk', 'et le projet, lui, n a pas change');

// ---- une reconnexion n est pas une erreur -------------------------------------------------
titre('le panneau de liaison : ce qui se passe, et le geste qui repare');
// L etat de la liaison etait dit dans le PLACEHOLDER du champ de saisie : gris pale, une
// ligne, tronque sur un telephone, efface des qu on tape. L information la plus importante
// du moment etait celle qu on lisait le moins bien. Elle a maintenant un panneau, et des
// boutons — devant une panne on veut le geste qui repare, pas sa description.
const panneauLiaison = () => document.getElementById('liaison');
const diagLa = () => { const p = panneauLiaison(); return !!p && !p.hidden; };

brancher(); ouvrirSock();
dire(!diagLa(), 'liaison etablie : aucune boite');

// Le cas de tous les jours : le telephone part en veille, la socket tombe, ça rebranche.
// C est ici que le bandeau rouge s affichait — par-dessus l en-tete, pour dire que tout
// allait bien. Un avertissement qui masque la conversation pour annoncer une reprise.
fermerSock(1006);
dire(!diagLa(), 'une coupure ordinaire n affiche AUCUNE boite');
dire(/reconnexion/.test(document.getElementById('etat').textContent),
     'l etat dit calmement ce qui se passe : ' + document.getElementById('etat').textContent);
dire(document.getElementById('etat').className.includes('e-reprise'),
     'en ambre : une reprise en cours se repare seule, ce n est pas une panne');

// Quelques echecs d affilee, mais recents : toujours rien. Une coupure de trois secondes
// se repare toute seule, et un panneau qui parait pour l annoncer est pire que le silence.
echecs = 5;
coupeDepuis = Date.now() - 3000;
direLiaison();
dire(!diagLa(), 'cinq echecs mais trois secondes : encore rien');

// La coupure s installe. LA, il y a quelque chose a dire, et quelque chose a faire.
coupeDepuis = Date.now() - 60000;
serveurRepond = null;
direLiaison();
dire(diagLa(), 'passe une douzaine de secondes, le panneau parait');
dire(/Reconnexion/.test(document.getElementById('l-titre').textContent),
     'avec un titre qui se lit d un coup d oeil : ' + document.getElementById('l-titre').textContent);
dire(/partira/.test(document.getElementById('l-dit').textContent),
     'une phrase qui rassure sur ce qu on a ecrit : ' + document.getElementById('l-dit').textContent);
dire(/coupée depuis 60 s/.test(document.getElementById('l-cause').textContent),
     'la cause technique, a sa place : ' + document.getElementById('l-cause').textContent.split('\n')[0]);
dire(document.getElementById('l-actions').children.length >= 1,
     'et au moins un bouton : on ne decrit pas une panne sans offrir le geste');

// La machine ne repond plus du tout : ce n est plus « ca reconnecte », c est « c est ferme ».
serveurRepond = false;
direLiaison();
dire(/fermée/.test(document.getElementById('l-titre').textContent),
     'quand plus rien ne repond, le panneau le NOMME : ' + document.getElementById('l-titre').textContent);
dire(panneauLiaison().classList.contains('perdu'), 'et il passe au rouge');

// ---- rouvrir la conversation depuis la page --------------------------------------------
// LE cas vecu, et celui qu on ne savait pas nommer : le tableau de bord ferme les
// conversations restees sans activite pour rendre la memoire. La page ouverte sur le
// telephone ne l apprenait jamais — elle bouclait sur « connexion refusee », a l infini,
// pendant que la seule chose a faire etait de relancer la session. Depuis un autre appareil
// et un autre ecran, parce que la page n offrait pas le geste.
{
  const cheminAvant = location.pathname;
  location.pathname = '/talk/palier/';
  serveurRepond = false; coupeDepuis = Date.now() - 60000; echecs = 5;
  ouvertureEnCours = false; ouvertureDit = '';
  direLiaison();
  const boutons = [...document.getElementById('l-actions').children].map(b => b.textContent);
  dire(boutons.some(t => /Rouvrir/.test(t)),
       'servie derriere le tableau de bord, la page offre de ROUVRIR : ' + boutons.join(' · '));
  dire(/ferme celles/.test(document.getElementById('l-dit').textContent),
       'et elle dit pourquoi c est ferme, au lieu de laisser croire a une panne');

  requetes.length = 0;
  globalThis.relanceRefuse = false;
  document.getElementById('l-actions').children.find(b => /Rouvrir/.test(b.textContent)).onclick();
  dire(requetes.some(r => String(r.url).indexOf('/api/talk/palier') >= 0
                       && r.opts && r.opts.method === 'POST'),
       'le bouton demande la reouverture au tableau de bord');
  dire(ouvertureEnCours === true, 'et la page le dit tout de suite, sans attendre la reponse');
  dire(/Relance/.test(document.getElementById('l-titre').textContent),
       'le panneau passe a l etat « relance » : ' + document.getElementById('l-titre').textContent);
  // On arrete d insister ici : la minuterie de relance force des reconnexions toutes les
  // deux secondes, et elle ecraserait la cause de coupure des cas qui suivent.
  finirOuverture('');
  location.pathname = cheminAvant;
}

// Et il repart des que la liaison revient.
brancher(); ouvrirSock();
dire(!diagLa(), 'la reconnexion le fait disparaitre');
dire(coupeDepuis === 0, 'et remet l horloge de coupure a zero');
echecs = 0; serveurRepond = null;

// ---- la bascule d effort se lit d un coup -------------------------------------------------
titre('effort : voir que le modele change de regime, et pourquoi');
emettre({ genre: 'effort', cle: 'high', niveau: 'high', libelle: 'élevé', auto: true,
          de: 'moyen', vers: 'élevé', pourquoi: 'il faut chercher avant de savoir' });
const ligneEffort = dernier;
dire(/moyen/.test(ligneEffort.innerHTML) && /élevé/.test(ligneEffort.innerHTML),
     'la ligne dit d ou l on vient et ou l on va');
dire(/il faut chercher/.test(ligneEffort.innerHTML),
     'et POURQUOI — « élevé » seul passerait pour un caprice');
dire(/class="bascule"/.test(ligneEffort.innerHTML), 'sous une forme compacte, sur une ligne');

// Le selecteur suit, sinon il afficherait un niveau qui n est plus celui du tour.
dire(document.getElementById('effort').value === 'high',
     'le selecteur de l en-tete se cale sur le niveau retenu');

// Un reglage fait a la main n a pas de « de → vers » : il ne raconte rien, il applique.
emettre({ genre: 'effort', cle: 'low', niveau: 'low', libelle: 'minimal — réponse immédiate' });
dire(!/class="bascule"/.test(dernier.innerHTML),
     'un reglage manuel s affiche simplement, sans mise en scene');
toutClore('fin du cas');

// ---- ce que le bandeau raconte : des chiffres, pas des mots -------------------------------
titre('cogitation : mesurer plutot que meubler');
const mesure = document.getElementById('cogite-mesure');
const motDeco = document.getElementById('mot');
toutClore('remise a zero');
emettre({ genre: 'travail', actif: false });

// 1. Le message part. Entre cet instant et la premiere reponse de l API, il n y avait
//    RIEN — et c est precisement la qu on se demande si quelque chose est parti.
emettre({ genre: 'travail', actif: true });
dire(!document.getElementById('cogitation').hidden, 'le bandeau s ouvre des que le tour commence');
dire(/envoyé/.test(mesure.textContent), 'et il dit « envoyé » tant que Claude n a pas repondu : ' + mesure.textContent);
dire(mesure.className === 'attente', 'dans le ton de l attente, pas de la confirmation');

// 2. L API repond : « message_start » est la PREUVE que le message est arrive.
emettre({ genre: 'jetons', contexte: 24000, sortie: 0, echanges: 1, recu: true });
dire(/^travaille · \d+ s$/.test(mesure.textContent) && mesure.className === 'recu',
     'la premiere reponse de l API le dit : Claude travaille : ' + mesure.textContent);

// 3. Le temps, et rien d autre. Le 28 decembre 2026 il affichait « 10 s · 127 k jetons ·
//    +530 · 2 actions » : quatre chiffres dont trois n aidaient a rien decider.
emettre({ genre: 'jetons', contexte: 26000, sortie: 7500, echanges: 3 });
dire(!/jeton|\+|échange|action|élevé/.test(mesure.textContent),
     'ni jetons, ni echanges, ni actions au-dessus de la barre : ' + mesure.textContent);

// 4. Les mots tires au sort existent encore, mais ils ne pretendent plus informer.
dire(motDeco.textContent.length > 0, 'le mot decoratif est toujours la');
const styleMot = document.getElementById('mot');
dire(styleMot !== mesure, 'mais il est distinct de la mesure, qui tient la premiere place');

// 5. Un tour qui se termine puis un autre qui commence : le compteur repart de zero, et
//    « reçu » redevient faux — sinon le tour suivant naitrait deja confirme.
emettre({ genre: 'travail', actif: false });
emettre({ genre: 'travail', actif: true });
dire(/envoyé/.test(mesure.textContent) && mesure.className === 'attente',
     'le tour suivant repart en attente : ' + mesure.textContent);
emettre({ genre: 'travail', actif: false });
toutClore('fin du cas');

// 6. HORS tour, ce bandeau ne parle PAS d un envoi. Il s allume aussi pour la parole du
//    debrief, une transcription, les outils d un tour deja clos — et il ecrivait « envoyé… »
//    dans tous ces cas. On lisait donc « envoyé… », trois points clignotants compris, en
//    PERMANENCE pendant qu on tapait un message que personne n avait encore envoye.
marquer('voix', document.createElement('span'));
majCogitation(); majMesureCogitation();
dire(!document.getElementById('cogitation').hidden,
     'la parole du debrief allume le bandeau, tour fini ou pas');
dire(!/envoyé/.test(mesure.textContent),
     'mais elle n annonce AUCUN envoi : rien ne part a cet instant-la');
dire(/parole/.test(mesure.textContent), 'elle dit ce qui tourne vraiment : ' + mesure.textContent);
resoudre('voix', 'ok');
marquer('outil:z1', document.createElement('span'));
majMesureCogitation();
dire(/1 action/.test(mesure.textContent) && !/envoyé/.test(mesure.textContent),
     'une action qui traine se nomme aussi, au lieu de se dire « envoyé » : ' + mesure.textContent);
toutClore('fin du cas');

// 7. L audio du telephone, lui, part VRAIMENT — en HTTP vers le PC, et ça peut durer
//    plusieurs secondes sur un reseau mobile. C est le seul envoi reel de ce cote, donc le
//    seul qui doive etre annonce ; il l etait dans l infobulle d un bouton, qu on ne lit pas
//    sur un telephone.
vocalEnvoi = true;
majBoutonDictee();
dire(!document.getElementById('cogitation').hidden,
     'un vocal qui part vers le PC se voit au-dessus de la barre, pas seulement au survol');
dire(/vocal/.test(mesure.textContent) && /PC/.test(mesure.textContent),
     'et il dit OU il va : ' + mesure.textContent);
vocalEnvoi = false;
majBoutonDictee();
dire(document.getElementById('cogitation').hidden,
     'et il se range des que l envoi est revenu : plus rien ne tourne, plus rien ne clignote');

// ---- « suivre » : on peut s eloigner du bas sans bouger le petit doigt ---------------------
titre('bouton « suivre » : la distance au bas, pas le geste');
const btnSuivre = document.getElementById('bas');

// Un document qui tient dans la fenetre : il n y a pas de bas a rejoindre.
document.body.scrollHeight = 500; window.scrollY = 0; window.innerHeight = 800;
majSuivre();
dire(!btnSuivre.classList.contains('vu'), 'page courte : aucun bouton, il n y a nulle part ou aller');

// Une longue conversation s ouvre. L historique arrive par paquets, le document gagne des
// milliers de pixels — et AUCUN evenement « scroll » n est emis, puisque personne n a touche
// l ecran. C est precisement le cas ou le bouton manquait.
document.body.scrollHeight = 12000;
majSuivre();
dire(btnSuivre.classList.contains('vu'),
     'la page grandit sous nos pieds : le bouton apparait sans qu on ait fait defiler');
dire(suivre === false, 'et le suivi automatique se coupe : on n est plus en bas');

// On le touche : retour en bas, bouton range.
window.scrollTo(0, 12000 - 800);
majSuivre();
dire(!btnSuivre.classList.contains('vu') && suivre === true,
     'revenu en bas, le bouton disparait et le suivi reprend');

// La tolerance : a quelques pixels du bas, on EST en bas. Sans elle, une barre d adresse qui
// se retracte suffirait a faire clignoter le bouton.
window.scrollTo(0, 12000 - 800 - 30);
majSuivre();
dire(!btnSuivre.classList.contains('vu'), 'a trente pixels du bas, on est encore en bas');
window.scrollTo(0, 12000 - 800 - 300);
majSuivre();
dire(btnSuivre.classList.contains('vu'), 'a trois cents, non');

// Il ne pousse que ce qu il recouvrirait : la pastille de gauche sautait de 40 px pour rien.
dire(doitMonter(280, 48, [{ droite: 170, bas: 0 }]) === false,
     'une petite pastille a gauche ne bouge pas quand « suivre » arrive');
dire(doitMonter(280, 48, [{ droite: 374, bas: 0 }]) === true,
     'une note qui traverse l ecran lui laisse la place');
dire(doitMonter(280, 48, [{ droite: 374, bas: 60 }, { droite: 170, bas: 0 }]) === false,
     'une note large mais plus haute que lui n est pas genee');
dire(doitMonter(280, 48, []) === false, 'aucune note, rien a pousser');

// Remise en etat pour les blocs suivants.
document.body.scrollHeight = 0; window.scrollTo(0, 0); majSuivre();

// ---- une commande qui ne part pas doit le dire -------------------------------------------
titre('liaison morte : un appui ne doit pas disparaitre en silence');
const sockAvant = socket;
socket = new WebSocket();          // jamais ouverte : readyState reste a 0
noteBarre(null);
enAttente = [];
const partie = envoyerCmd({ cmd: 'micro', actif: false });
dire(partie === false, 'la commande ne part pas');
dire(enAttente.some(o => o.cmd === 'micro'), 'mais elle est gardee pour la reconnexion');
dire(/liaison perdue/.test(document.getElementById('note-barre').textContent || ''),
     'et on le DIT : ' + document.getElementById('note-barre').textContent);
// Le defaut repare : le bouton micro ne bouge pas tant que le serveur n a pas confirme, et
// le serveur n est plus la. Sans un mot, la page a l air d ignorer les appuis.
noteBarre(null); enAttente = [];
socket = sockAvant;
brancher(); ouvrirSock();

// ---- lire une reponse : la voix d Azure, celle du PC ---------------------------------------
// Asynchrone : la lecture demande l ADRESSE du MP3 au serveur, puis l element audio le joue.
const versParler = () => requetes.filter(r => /\/parler\/preparer$/.test(r.url));
const jouesAzure = () => joues.filter(x => /\/parler\/abc123$/.test(x));
async function testerLecture() {
  const tick = () => new Promise(r => setTimeout(r, 0));
  titre('lecture : la voix d Azure, a la demande, et JAMAIS toute seule');
  const btnLire = document.getElementById('lire-ici');
  couperLectureLocale(); noteBarre(null);
  dire(!btnLire.hidden, 'le bouton apparait sur un appareil distant');
  dire(btnLire.getAttribute('aria-pressed') === 'false', 'et rien ne se lit au chargement');

  // Un telephone ne doit pas se mettre a parler parce qu une reponse arrive.
  dit.length = 0; joues.length = 0; requetes.length = 0;
  emettre({ genre: 'voix', texte: 'La barre du bas tient sur une ligne. ', id: 'L1' });
  emettre({ genre: 'voix', texte: 'Et les boutons sont touchables. ', id: 'L1', suite: true });
  recevoir({ genre: 'parole_fin', id: 'L1' });
  await tick();
  dire(dit.length === 0 && joues.length === 0, 'une reponse qui arrive ne declenche AUCUN son');

  // L appui. Le point qui fait marcher iPhone : l element audio est DEBLOQUE dans l appui
  // lui-meme, de facon synchrone, AVANT qu on demande quoi que ce soit au serveur. Sans ça,
  // une reponse longue a synthetiser arrivait apres l expiration du geste et Safari refusait
  // de la jouer — la petite reponse passait, la vraie non.
  azureMarche = true; requetes.length = 0; joues.length = 0; dit.length = 0;
  btnLire.onclick();
  dire(joues.length === 1 && /^data:audio/.test(joues[0]),
       'le deblocage (un silence) est joue DANS l appui, avant tout await');
  await tick(); await tick(); await tick();
  dire(versParler().length === 1, 'puis la page demande l adresse du son au serveur');
  const envoye = versParler()[0] && JSON.parse(versParler()[0].opts.body);
  dire(envoye && /barre du bas/.test(envoye.texte),
       'avec le texte de la derniere reponse : ' + JSON.stringify((envoye || {}).texte || ''));
  dire(jouesAzure().length === 1, 'et l element debloque joue l adresse rendue');
  dire(dit.length === 0, 'la synthese du navigateur n est PAS utilisee quand Azure repond');

  // Azure indisponible : la voix du navigateur prend le relais plutot que de laisser un
  // bouton muet. Elle aussi a ete amorcee dans l appui.
  azureMarche = false; joues.length = 0; dit.length = 0; requetes.length = 0;
  couperLectureLocale();
  btnLire.onclick();
  await tick(); await tick(); await tick();
  dire(jouesAzure().length === 0, 'sans Azure, aucune adresse n est jouee');
  dire(dit.some(x => /barre du bas/.test(x)), 'mais le navigateur prend le relais : ' + JSON.stringify(dit.slice(0, 3)));
  azureMarche = true;

  // Un second appui coupe.
  couperLectureLocale(); joues.length = 0; dit.length = 0;
  btnLire.onclick(); await tick(); await tick(); await tick();
  couperLectureLocale();
  dire(btnLire.getAttribute('aria-pressed') === 'false', 'un second appui coupe et remet le bouton');

  // Rien a lire : le dire plutot que rester inerte.
  const memoire = texteReponse; texteReponse = ''; noteBarre(null);
  btnLire.onclick(); await tick();
  dire(/rien à lire/.test(document.getElementById('note-barre').textContent || ''),
       'sans reponse, le bouton explique au lieu de ne rien faire');
  texteReponse = memoire; noteBarre(null);

  // « relire » d une ligne, depuis un appareil distant : du son ICI, pas au PC.
  joues.length = 0; envoyes.length = 0;
  couperLectureLocale();
  __zoneRelire.children[0].onclick();
  await tick(); await tick(); await tick();
  dire(jouesAzure().length === 1, 'depuis un telephone, « écouter » lit sur CET appareil');
  dire(!envoyes.some(o => o.cmd === 'relire'), 'et ne reveille pas les haut-parleurs du PC');
  couperLectureLocale();

  // ---- deux reponses d affilee : deux lignes, deux jeux de boutons ------------------------
  titre('deux reponses d affilee ne se fondent pas en une');
  // La courte, puis la vraie. Chaque debrief dit « suite » des son premier morceau : sans
  // l identifiant, la seconde s ajoutait a la ligne de la premiere, et n avait ni boutons ni
  // existence propre — impossible a reecouter seule.
  emettre({ genre: 'voix', texte: 'Compris, je regarde. ', id: 'R1', suite: true });
  recevoir({ genre: 'parole_fin', id: 'R1' });
  const ligneCourte = dernier;
  emettre({ genre: 'voix', texte: 'La cause est le raccourci en http. ', id: 'R2', suite: true });
  emettre({ genre: 'voix', texte: 'Ouvre le socle en https. ', id: 'R2', suite: true });
  recevoir({ genre: 'parole_fin', id: 'R2' });
  const ligneLongue = dernier;
  dire(ligneCourte !== ligneLongue, 'la seconde reponse a SA ligne');
  dire(ligneCourte.texteBrut.trim() === 'Compris, je regarde.'
       && /raccourci en http/.test(ligneLongue.texteBrut),
       'et chacune garde son texte : ' + JSON.stringify([ligneCourte.texteBrut.trim(), ligneLongue.texteBrut.trim()]));
  dire(!!ligneCourte.zoneEcoute && !!ligneLongue.zoneEcoute,
       'les deux portent leur bouton « écouter »');
  dire(/raccourci en http/.test(derniereReponse()) && !/Compris/.test(derniereReponse()),
       'et « la derniere reponse » est bien la seconde, seule : ' + JSON.stringify(derniereReponse()));
  // Une interjection sans identifiant ne vient pas se coller au dernier debrief.
  emettre({ genre: 'voix', texte: "d'accord, j'y vais." });
  dire(dernier !== ligneLongue, 'une phrase courte sans identifiant fait sa propre ligne');
  dire(!/j'y vais/.test(derniereReponse()), 'et ne s ajoute pas a la derniere reponse');
  // Relire la seconde, depuis sa ligne, ne lit QUE la seconde.
  joues.length = 0; requetes.length = 0; couperLectureLocale();
  ligneLongue.zoneEcoute.children[0].onclick();
  await tick(); await tick(); await tick();
  const demande = versParler()[0] && JSON.parse(versParler()[0].opts.body);
  dire(demande && /raccourci en http/.test(demande.texte) && !/Compris/.test(demande.texte),
       'relire la seconde envoie son texte a elle seule');
  couperLectureLocale();

  // ---- une reponse en plusieurs morceaux garde son bouton -----------------------------------
  titre('un message vert sans bouton : le defaut le plus tenace');
  // Un debrief arrive TOUJOURS en plusieurs morceaux. L accumulation reecrivait le corps
  // entier en texte pur : elle effacait les boutons deja poses, et recollait leur libelle
  // dans le message. Une reponse d un seul morceau y survivait, les autres non — d ou des
  // messages verts sans moyen de les ecouter, sans regle apparente.
  emettre({ genre: 'voix', texte: 'Premier morceau. ', id: 'M1', suite: true });
  const ligneM = dernier;
  dire(!!ligneM.zoneEcoute, 'le premier morceau pose le bouton');
  emettre({ genre: 'voix', texte: 'Deuxieme morceau. ', id: 'M1', suite: true });
  emettre({ genre: 'voix', texte: 'Et le troisieme.', id: 'M1', suite: true });
  dire(dernier === ligneM, 'les morceaux suivants rejoignent la meme ligne');
  dire(!!ligneM.zoneEcoute && ligneM.zoneEcoute.children.length === 1,
       'et le bouton est TOUJOURS la apres trois morceaux');
  // Le texte s accumule dans SON element. Le talon ne lit pas le contenu initial d une
  // balise, donc le premier morceau lui echappe : c est test_rendu.js, dans un vrai
  // navigateur, qui verifie le texte entier — et c est precisement cette lacune qui avait
  // laisse passer le defaut.
  const lu = ligneM.querySelector('.propos').textContent;
  dire(/Deuxieme morceau\. Et le troisieme\./.test(lu),
       'les morceaux s accumulent dans leur propre element : ' + JSON.stringify(lu));
  dire(!/écouter/.test(lu), 'et le libelle du bouton ne s y recolle pas');
  // Ce qu on fait prononcer ne doit contenir que le message.
  dire(!/écouter/.test(texteDeLigne(ligneM)) && /Et le troisieme/.test(texteDeLigne(ligneM)),
       'ce qu on lit a voix haute est le message, entier et seul');

  // ---- la version, toujours visible ---------------------------------------------------------
  titre('version : toujours affichee, et juste');
  const badge = document.getElementById('version');
  socket.onmessage({ data: JSON.stringify({ genre: '_pouls', version: MA_VERSION,
                                            libelle: 'v22 · 2026-09-30 · abc1234', pret: true }) });
  dire(badge.textContent === 'v22 · 2026-09-30', 'le badge montre la version du serveur, sans le hash : ' + badge.textContent);
  dire(!badge.classList.contains('perimee'), 'et reste sobre quand la page est a jour');
  socket.onmessage({ data: JSON.stringify({ genre: '_pouls', version: 999,
                                            libelle: 'v23 · 2026-10-01 · def5678', pret: true }) });
  dire(badge.classList.contains('perimee'), 'il passe en ambre quand la page est en retard');
  dire(/v23/.test(document.getElementById('maj-page').textContent), 'et le bouton nomme la version qui attend : ' + document.getElementById('maj-page').textContent);
  noteBarre(null); badge.onclick();
  dire(/serveur : v23/.test(document.getElementById('note-barre').textContent || ''), 'un appui donne le detail : ' + document.getElementById('note-barre').textContent);
  socket.onmessage({ data: JSON.stringify({ genre: '_pouls', version: MA_VERSION, libelle: 'v22 · 2026-09-30 · abc1234', pret: true }) });
  noteBarre(null);
}

// ---- reecouter l historique, pas seulement le dernier message -----------------------------
async function testerEcouteHistorique() {
  const tick = () => new Promise(r => setTimeout(r, 0));
  titre('historique : reprendre une conversation et pouvoir la reecouter');
  couperLectureLocale(); noteBarre(null);

  // Reprendre une conversation rejoue ce que Claude a ECRIT — le debrief parle n est pas
  // garde par Claude Code. Ces lignes n ont donc pas de « parole_fin » derriere elles, et
  // rien ne les outillait : on pouvait lire le dernier message, pas ceux d avant.
  recevoir({ genre: '_histoire', evenements: [
    { genre: 'texte', texte: 'La barre du bas tient desormais sur une ligne.',
      n: 20000, h: '09:00', passe: true },
  ] });
  const ligneTexte = dernier;
  dire(!!ligneTexte.zoneEcoute,
       'une reponse rejouee porte un bouton « écouter »');

  joues.length = 0; requetes.length = 0;
  azureMarche = true;
  const boutonEcoute = ligneTexte.zoneEcoute.children[0];
  boutonEcoute.onclick();
  await tick(); await tick(); await tick();
  const dem = requetes.filter(r => /\/parler\/preparer$/.test(r.url));
  dire(dem.length === 1, 'l appuyer demande la synthese de CETTE ligne');
  const quoi = dem[0] && JSON.parse(dem[0].opts.body);
  dire(quoi && /desormais sur une ligne/.test(quoi.texte),
       'avec son texte a elle : ' + JSON.stringify((quoi || {}).texte || ''));
  dire(joues.some(x => /\/parler\/abc123$/.test(x)), 'et elle est lue par l element debloque');

  // Le texte vient de ce qui est ARRIVE, pas du DOM : les libelles des boutons ne doivent
  // jamais se retrouver dans ce qu on fait prononcer.
  dire(!/écouter/.test((quoi || {}).texte || ''),
       'le libelle du bouton ne part pas dans la synthese');
  couperLectureLocale();

  // --- ce qui est ecrit puis depasse est une ETAPE, pas une reponse ----------------------
  // Mesure sur une vraie session : un tour produit de deux a onze lignes ecrites, parce que
  // Claude ecrit, lance un outil, et reprend. Chacune portait son bouton vert, donc la
  // reponse s ecoutait en morceaux — et les morceaux du milieu racontent le travail, pas la
  // reponse. « Tant que c est pas fini, on n a pas besoin d ecouter ca. »
  recevoir({ genre: 'toi', texte: 'et la suite ?', n: 20100, h: '09:01' });
  recevoir({ genre: 'texte', texte: 'Premier bout de la reponse.', n: 20101, h: '09:01' });
  const bout1 = dernier;
  recevoir({ genre: 'outil', texte: 'Read fichier.py', n: 20102, h: '09:01' });
  recevoir({ genre: 'texte', texte: 'Second bout, apres l outil.', n: 20103, h: '09:01' });
  const bout2 = dernier;
  dire(bout1 !== bout2, 'un outil au milieu ouvre bien deux lignes dans le flux');
  dire(bout1.classList.contains('etape'),
       'le bout que l outil a depasse devient une etape du travail');
  dire(bout1.querySelector('.badge').textContent === 'étape',
       'et son badge le dit : ' + bout1.querySelector('.badge').textContent);
  dire(bout1.zoneEcoute && bout1.zoneEcoute.hidden === true,
       'une etape ne s ecoute pas : son bouton s efface');
  dire(!!bout2.zoneEcoute && bout2.zoneEcoute.hidden !== true,
       'et c est la derniere ligne ecrite — la reponse — qui porte le seul bouton');
  dire(!bout2.classList.contains('etape'),
       'elle, n est pas une etape : rien ne l a depassee');

  joues.length = 0; requetes.length = 0;
  bout2.zoneEcoute.children[0].onclick();
  await tick(); await tick(); await tick();
  const dem2 = requetes.filter(r => /\/parler\/preparer$/.test(r.url));
  const lu = dem2[0] && JSON.parse(dem2[0].opts.body).texte;
  dire(/Second bout/.test(lu || '') && !/Premier bout/.test(lu || ''),
       'et il lit la reponse, pas le recit du travail : ' + JSON.stringify(lu || ''));
  couperLectureLocale();

  // Une question neuve ouvre un tour neuf : la reponse d avant ne se recolle pas a celle
  // qui arrive.
  recevoir({ genre: 'toi', texte: 'autre chose', n: 20110, h: '09:02' });
  recevoir({ genre: 'texte', texte: 'Reponse du tour suivant.', n: 20111, h: '09:02' });
  const neuf = dernier;
  joues.length = 0; requetes.length = 0;
  neuf.zoneEcoute.children[0].onclick();
  await tick(); await tick(); await tick();
  const lu2 = requetes.filter(r => /\/parler\/preparer$/.test(r.url))[0];
  const texte2 = lu2 && JSON.parse(lu2.opts.body).texte;
  dire(!/Premier bout/.test(texte2 || ''),
       'le tour precedent ne se recolle pas au suivant : ' + JSON.stringify(texte2 || ''));
  couperLectureLocale();
}

// ---- dicter avec le telephone : enregistrer ici, transcrire au PC -------------------------
// Asynchrone : l envoi attend fetch. La fonction est appelee juste avant le tally, qui l attend.
// Le micro du PC sonne lui aussi — c est le meme fait, « on est ecoute ou on ne l est
// plus ». Mais il arrive par le flux d evenements, qui rejoue l histoire a chaque
// connexion : sans garde-fous, ouvrir la page declencherait une rafale de bips pour des
// ouvertures de micro vieilles de deux jours.
function testerSonMicroPC() {
  titre('micro du PC : un son sur un vrai changement, et sur rien d autre');

  notes.length = 0;
  recevoir({ genre: 'micro', actif: false, n: 90001, h: '12:00:00' }, true);
  dire(notes.length === 0,
       'l etat renvoye a la connexion ne sonne pas : on vient d ouvrir la page');

  notes.length = 0;
  recevoir({ genre: '_histoire', evenements: [
    { genre: 'micro', actif: true, n: 90002, h: '12:00:01' },
    { genre: 'micro', actif: false, n: 90003, h: '12:00:02' },
  ] });
  dire(notes.length === 0, 'et le rejeu de l historique non plus, quoi qu il contienne');

  notes.length = 0;
  emettre({ genre: 'micro', actif: true });
  dire(notes.length === 2 && notes[1] > notes[0],
       'une ouverture confirmee par le serveur, elle, sonne et MONTE');

  notes.length = 0;
  emettre({ genre: 'micro', actif: true });
  dire(notes.length === 0, 'le meme etat repete ne sonne pas : ce n est pas un changement');

  notes.length = 0;
  emettre({ genre: 'micro', actif: false });
  dire(notes.length === 2 && notes[1] < notes[0], 'et la coupure DESCEND');
}

async function testerRelaisVocal() {
  testerSonMicroPC();
  const tick = () => new Promise(r => setTimeout(r, 0));
  // Un envoi traverse fetch : les microtaches ne suffisent pas a le voir retomber,
  // et un envoi en retard ecrase la note du cas suivant.
  const pause = () => new Promise(r => setTimeout(r, 40));
  titre('vocal : le telephone enregistre, le PC transcrit');
  const btnDicter = document.getElementById('dicter-ici');
  dire(!btnDicter.hidden, 'le bouton apparait quand l appareil sait enregistrer');
  dire(btnDicter.getAttribute('aria-pressed') === 'false', 'et il n enregistre pas de lui-meme');

  // Appuyer : le micro est RECLAME — c est ce qui fait apparaitre la demande d autorisation,
  // et c est ce que la version precedente ne faisait jamais.
  microDemandes = 0; microAccorde = true; enregistreurs.length = 0; requetes.length = 0;
  noteBarre(null); champ.value = '';
  DELAI_SESSION_AUDIO = 0;        // l ordre se verifie, le repit ne se dort pas
  DELAI_SECONDE_CHANCE = 5;       // une ouverture ratee est reessayee : pas la peine d attendre
  lecteur.src = 'https://exemple/une-reponse.mp3';   // une lecture tenait la session audio
  // `pause()` et pas `tick()` : l ouverture du micro attend desormais que la session audio
  // d iOS soit rendue avant de la reclamer. Sans ce repit, le micro ouvert par-dessus une
  // lecture rend un flux parfaitement valide et parfaitement MUET.
  notes.length = 0;
  btnDicter.onclick(); await pause();
  dire(microDemandes === 1, 'un appui reclame le micro pour de vrai');
  // On appuie, puis on regarde ailleurs — c est tout l interet de parler. Le son est donc
  // la seule confirmation qui arrive vraiment, et il part quand ca ENREGISTRE, pas quand on
  // a cliqué : entre les deux il y a l autorisation, le flux et le MediaRecorder.
  dire(notes.length === 2 && notes[1] > notes[0],
       'l ouverture fait un petit son qui MONTE : ' + JSON.stringify(notes));
  dire(lecteur.src === '', 'et la lecture a rendu la session audio AVANT le micro : '
       + 'sinon, sur iOS, le micro capte du silence sans rien signaler');
  dire(enregistreurs.length === 1 && enregistreurs[0].state === 'recording', 'et l enregistrement demarre');
  dire(btnDicter.getAttribute('aria-pressed') === 'true', 'le bouton le montre');
  dire(/j.écoute/.test(document.getElementById('note-barre').textContent || ''),
       'et la barre dit quoi faire : ' + document.getElementById('note-barre').textContent);

  // Appuyer encore : l enregistrement s arrete et PART vers le PC.
  notes.length = 0;
  btnDicter.onclick(); await pause();
  dire(enregistreurs[0].state === 'inactive', 'un second appui arrete l enregistrement');
  dire(notes.length === 2 && notes[1] < notes[0],
       'la fermeture fait le meme son a l envers, qui DESCEND : ' + JSON.stringify(notes));
  dire(requetes.length === 1 && /\/audio$/.test(requetes[0].url),
       'et le fichier part vers /audio : ' + (requetes[0] && requetes[0].url));
  const corps = requetes[0] && requetes[0].opts.body;
  dire(corps && corps.champs.some(ch => ch.n === 'audio' && /vocal\.webm$/.test(ch.f)),
       'dans le champ « audio », nomme d apres son format');
  dire(btnDicter.getAttribute('aria-pressed') === 'false', 'le bouton redevient normal');

  // Le TEXTE n arrive pas par la reponse HTTP mais par le flux, comme une dictee du PC :
  // c est ce chemin qui remplit la barre — et rien d autre : il n y a plus d envoi a armer.
  dire(champ.value === '', 'la reponse HTTP n ecrit rien dans la barre');
  emettre({ genre: 'ecoute', actif: false, parle: true, source: 'téléphone' });
  emettre({ genre: 'partiel', texte: 'corrige la barre du bas', final: true, source: 'téléphone' });
  dire(champ.value === 'corrige la barre du bas',
       'le texte transcrit arrive par le flux, dans la barre : ' + JSON.stringify(champ.value));
  emettre({ genre: 'ecoute', actif: true, delai: 5, fin: Date.now() + 5000, min: 5, max: 12 });
  dire(champ.value === 'corrige la barre du bas',
       'et rien ne part : le texte reste dans la barre, comme au PC');
  fermerDictee(null); champ.value = '';

  // Le PC a REPONDU qu il n a rien compris. Ce n est pas une panne de liaison : le renvoyer
  // donnerait exactement le meme verdict. On ne le garde donc pas — et surtout le micro reste
  // LIBRE. Garde, il mettait le bouton en mode « renvoyer » : l appui suivant relancait le
  // vieux vocal au lieu d en commencer un neuf, donc on croyait enregistrer et rien ne
  // partait. C est le symptome exact qu on a vu a l ecran.
  reponseAudio = { ok: false, status: 422, corps: { erreur: 'rien compris dans l enregistrement' } };
  requetes.length = 0; noteBarre(null);
  btnDicter.onclick(); await pause();
  btnDicter.onclick(); await pause();
  dire(/rien compris/.test(document.getElementById('note-barre').textContent || ''),
       'un echec de transcription se lit dans la barre : ' + document.getElementById('note-barre').textContent);
  dire(!btnDicter.classList.contains('envoi'), 'et le bouton n est pas reste en « envoi »');
  dire(!vocalEnAttente && !btnDicter.classList.contains('garde'),
       'un refus DEFINITIF ne garde rien : le micro est libre pour un nouvel enregistrement');
  dire(/recommencer/.test(document.getElementById('note-barre').textContent || ''),
       'et la barre nomme le geste suivant : ' + document.getElementById('note-barre').textContent);

  // LE defaut que l'utilisateur voit : le micro est la, il enregistre, et il ne capte RIEN.
  // iOS n'a qu'une session audio par page — tant qu'une lecture la tient, le micro ouvert
  // par-dessus rend un flux valide et muet, sans la moindre erreur. On parlait trente
  // secondes et le PC repondait « rien compris ». Maintenant on ECOUTE ce qu'on enregistre.
  reponseAudio = { ok: true, status: 200, corps: { texte: 'ok' } };
  requetes.length = 0; noteBarre(null); vibrations.length = 0;
  niveauMicro = 0;                       // le micro ne rend que du silence numerique
  DELAI_NIVEAU_MS = 5; MESURES_MIN = 3; DELAI_SILENCE_MS = 40;
  btnDicter.onclick(); await pause();
  await new Promise(r => setTimeout(r, 90));
  dire(/ne capte rien/.test(document.getElementById('note-barre').textContent || ''),
       'on est prevenu PENDANT qu on parle, pas apres : '
       + document.getElementById('note-barre').textContent);
  dire(vibrations.length > 0, 'et autrement que par un texte : on ne regarde pas l ecran');
  btnDicter.onclick(); await pause();
  dire(requetes.length === 0,
       'un enregistrement entierement muet ne part pas : le PC repondrait « rien compris »');
  dire(/rien n.a été capté/.test(document.getElementById('note-barre').textContent || ''),
       'et la cause est nommee : ' + document.getElementById('note-barre').textContent);
  dire(!vocalEnAttente, 'rien n est garde : le renvoyer donnerait le meme silence');

  // Mais on ne jette RIEN sur une presomption : trop peu de mesures, on envoie quand meme.
  requetes.length = 0; noteBarre(null);
  DELAI_NIVEAU_MS = 5000; MESURES_MIN = 5;      // aucune mesure n aura le temps de tomber
  btnDicter.onclick(); await pause();
  btnDicter.onclick(); await pause();
  dire(requetes.length === 1,
       'un enregistrement trop court pour avoir ete observe part quand meme : on ne jette '
       + 'pas de la parole sur une presomption');
  niveauMicro = 40; DELAI_NIVEAU_MS = 100; MESURES_MIN = 5; DELAI_SILENCE_MS = 3000;

  // Le micro deja pris par une autre application : la piste existe mais elle est muette.
  // Le dire AVANT de laisser parler vaut mieux que de le decouvrir a l arrivee.
  // Une piste muette a l ouverture a droit a un delai pour se reveiller (iOS rend souvent
  // le micro muet une demi-seconde au retour dans l application) : on le raccourcit, le
  // delai lui-meme se verifie plus loin.
  DELAI_DEMUTE = 10;
  microMuet = true; noteBarre(null); requetes.length = 0;
  btnDicter.onclick(); await pause();
  microMuet = false;
  dire(/occupé par une autre application/.test(document.getElementById('note-barre').textContent || ''),
       'un micro deja muet est refuse tout de suite : '
       + document.getElementById('note-barre').textContent);
  dire(btnDicter.getAttribute('aria-pressed') === 'false',
       'et aucun enregistrement ne demarre pour rien');

  // Une coupure de TRANSPORT, elle, garde tout : quelqu un vient de parler, et reperdre ça
  // parce que le reseau a hoquete serait le pire service a lui rendre.
  reponseAudio = { ok: true, status: 200, corps: { texte: 'ok' } };
  audioEchoue = true; noteBarre(null);
  btnDicter.onclick(); await pause();
  btnDicter.onclick(); await pause();
  audioEchoue = false;
  dire(!!vocalEnAttente && btnDicter.classList.contains('garde'),
       'un reseau qui lache garde l enregistrement, lui, et le bouton le porte');
  dire(/GARDÉ/.test(document.getElementById('note-barre').textContent || ''),
       'et le dit : ' + document.getElementById('note-barre').textContent);
  vocalEnAttente = null; majBoutonDictee();
  vocalEnAttente = null; majBoutonDictee();   // le cas suivant part d une ardoise propre
  reponseAudio = { ok: true, status: 200, corps: { texte: 'ok' } };

  // La session du socle est tombee : le proxy redirige vers sa page de connexion, fetch la
  // suit et rend un 200 avec du HTML. Pris pour un succes, le vocal partait dans le vide.
  reponseAudio = { ok: true, status: 200, redirige: true, type: "text/html; charset=utf-8", corps: {} };
  requetes.length = 0; noteBarre(null);
  btnDicter.onclick(); await tick();
  btnDicter.onclick(); await pause();
  dire(/session du socle/.test(document.getElementById('note-barre').textContent || ''),
       'une redirection vers la connexion est nommee, pas prise pour un succes : '
       + document.getElementById('note-barre').textContent);
  dire(!!vocalEnAttente, 'la aussi, ce qui a ete dit attend au lieu d etre perdu');
  vocalEnAttente = null; majBoutonDictee();
  reponseAudio = { ok: true, status: 200, corps: { texte: 'ok', moteur: 'deepgram', secondes: 3.9 } };

  // Et un succes se DIT : un vocal qui reussit sans un mot ressemble a un vocal perdu.
  noteBarre(null);
  btnDicter.onclick(); await tick();
  btnDicter.onclick(); await pause();
  dire(/transcrit par deepgram/.test(document.getElementById('note-barre').textContent || ''),
       'le succes nomme le moteur, en clair : ' + document.getElementById('note-barre').textContent);

  // Micro refuse : la raison, tout de suite — pas un bouton allume sur du vide. Elle a
  // change de mot : « refuse par le systeme » et non plus « autorise le micro dans les
  // reglages », parce que la mesure a montre que l autorisation etait accordee.
  microAccorde = false; noteBarre(null); enregistreurs.length = 0;
  btnDicter.onclick(); await pause();
  dire(/refusé le micro/.test(document.getElementById('note-barre').textContent || ''),
       'un refus d autorisation est dit : ' + document.getElementById('note-barre').textContent);
  dire(enregistreurs.length === 0 && btnDicter.getAttribute('aria-pressed') === 'false',
       'et rien ne demarre');
  microAccorde = true;

  // Sans https, Safari refuse le micro en silence : on le dit AVANT d essayer.
  isSecureContext = false; noteBarre(null); microDemandes = 0;
  btnDicter.onclick(); await tick();
  dire(microDemandes === 0 && /https/.test(document.getElementById('note-barre').textContent || ''),
       'en http, on explique au lieu de tenter : ' + document.getElementById('note-barre').textContent);
  isSecureContext = true; noteBarre(null);

  // ---- le micro survit a un aller-retour hors de la page ----------------------------------
  // Le defaut vecu : on parle, on bascule sur une autre application du telephone, on revient
  // sur la meme conversation — et le micro ne repond plus. Il fallait QUITTER la conversation
  // et y revenir, c est-a-dire recharger la page, pour le retrouver. Trois cas, trois portes.
  titre('micro : partir de la page et revenir');
  brancher(); ouvrirSock(); await pause();
  DELAI_GARDE_ARRET = 10;        // le deblocage se verifie, le delai ne se dort pas

  // 1. PARTIR pendant qu on parle : l enregistrement s arrete tout seul et PART. Ce qu on a
  //    dit avant de basculer est sauve, et il ne reste aucun enregistreur derriere.
  recorderZombie = false;
  noteBarre(null); enregistreurs.length = 0; requetes.length = 0;
  btnDicter.onclick(); await tick();
  dire(vocalEnCours === true, 'on parle');
  document.visibilityState = 'hidden';
  declencher('visibilitychange'); await pause();
  dire(vocalEnCours === false, 'basculer ailleurs ferme l enregistrement au lieu de le geler');
  dire(requetes.length === 1 && /\/audio$/.test(requetes[0].url),
       'et ce qui a ete dit part quand meme vers le PC');
  document.visibilityState = 'visible';
  declencher('visibilitychange'); await pause();
  dire(btnDicter.getAttribute('aria-pressed') === 'false',
       'au retour, le bouton est pret — sans rien recharger');

  // 2. L onglet est TUE sans preavis : pas de `hidden`, donc la sortie propre n a pas eu lieu.
  //    Au retour, un enregistrement se croit en cours alors que l OS a repris le micro. C est
  //    LE cas qui bloquait tout : `onstop` ne viendra jamais, et le bouton proposait
  //    « arreter » sur un enregistreur mort.
  noteBarre(null); enregistreurs.length = 0; requetes.length = 0; pistesMicro.length = 0;
  btnDicter.onclick(); await tick();
  dire(vocalEnCours === true, 'un enregistrement est en cours quand on part');
  pistesMicro.forEach(t => { t.readyState = 'ended'; });   // l OS a repris le micro
  recorderZombie = true;                                   // et l enregistreur ne rend rien
  declencher('visibilitychange'); await pause();           // on revient, visible
  dire(vocalEnCours === false,
       'au retour, un enregistrement mort est solde au lieu de bloquer le bouton');
  dire(btnDicter.getAttribute('aria-pressed') === 'false', 'le bouton redevient utilisable');
  dire(/de nouveau prêt/.test(document.getElementById('note-barre').textContent || ''),
       'et on dit pourquoi : ' + document.getElementById('note-barre').textContent);

  // 3. Et surtout : on doit pouvoir REPARLER tout de suite. Un deblocage qui laisse le micro
  //    inutilisable n a rien debloque.
  recorderZombie = false; microDemandes = 0; noteBarre(null);
  btnDicter.onclick(); await pause();
  dire(microDemandes === 1 && vocalEnCours === true,
       'et on repart aussitot : le micro se rouvre sans recharger la page');
  btnDicter.onclick(); await pause();

  // 4. Un enregistreur qui accepte `stop()` et ne rappelle jamais. Sans garde-temps, le
  //    bouton restait sur « arreter » pour toujours — meme en restant sur la page.
  noteBarre(null); enregistreurs.length = 0; recorderZombie = false;
  btnDicter.onclick(); await tick();
  recorderZombie = true;                  // il gele juste avant qu on relache
  btnDicter.onclick(); await pause();
  dire(vocalEnCours === false,
       'un enregistreur qui ne rend pas la main est abandonne au bout du garde-temps');
  dire(/réinitialisé/.test(document.getElementById('note-barre').textContent || ''),
       'et le dit : ' + document.getElementById('note-barre').textContent);
  recorderZombie = false; noteBarre(null); DELAI_GARDE_ARRET = 1500;

  // ---- une transcription partie va jusqu au bout ------------------------------------------
  // L appui pendant l envoi ANNULAIT. Deux defauts, et le second explique le premier :
  // ça ne marchait pas — le serveur finissait souvent de transcrire avant de voir la
  // coupure, son texte remontait par le flux, et il fallait une fenetre de refus de dix
  // secondes pour le rattraper. Et personne ne voulait de ce geste : un texte qu on
  // regrette s efface dans la barre, en le voyant, pas en courant apres un aller-retour.
  titre('vocal : une transcription partie va jusqu au bout');
  brancher(); ouvrirSock();
  await pause();
  noteBarre(null); enregistreurs.length = 0; champ.value = ''; envoyes.length = 0;
  audioLent = true;                       // l envoi traine : on a le temps d appuyer
  btnDicter.onclick(); await tick();      // micro ouvert
  btnDicter.onclick(); await tick();      // relache : l envoi part
  dire(vocalEnvoi === true, 'l envoi est en cours');
  dire(!/annuler/.test(document.getElementById('note-barre').textContent || ''),
       'et la barre ne propose plus de l annuler : '
       + document.getElementById('note-barre').textContent);
  dire(btnDicter.classList.contains('envoi'), 'le bouton pulse pendant l envoi');

  // Le geste qui annulait. Il ne doit plus rien jeter.
  btnDicter.onclick(); await tick();
  dire(vocalEnvoi === true, 'un appui pendant la transcription ne la jette pas');
  dire(!envoyes.some(o => o.cmd === 'barre_vide'),
       'et ne vide la barre ni ici ni chez l agent');
  // Le cas est evalue dans le meme contexte que la page : si la fonction existait encore,
  // `typeof` la verrait. Un `typeof` sur un nom jamais declare ne jette pas, il rend
  // 'undefined' — c est exactement ce qu on veut lire ici.
  dire(typeof annulerVocal === 'undefined', 'il n y a plus de chemin d annulation du tout');

  // Et le texte arrive, comme pour n importe quelle dictee : par le flux. La doublure de
  // l envoi lent repond au bout de 200 ms REELLES — des microtaches ne suffisent pas.
  await new Promise(r => setTimeout(r, 300));
  dire(vocalEnvoi === false, 'l envoi se termine de lui meme');
  emettre({ genre: 'ecoute', actif: false, parle: true, source: 'téléphone' });
  emettre({ genre: 'partiel', texte: 'ce que je viens de dire', final: true,
            source: 'téléphone' });
  dire(/ce que je viens de dire/.test(champ.value),
       'la transcription remplit la barre : ' + JSON.stringify(champ.value));
  fermerDictee(null);
  audioLent = false; noteBarre(null); champ.value = ''; vocalEnAttente = null;
  majBoutonDictee();

  // ---- parler dans le vide : jamais -------------------------------------------------------
  // Le cas vecu : micro ouvert, on parle trente secondes, et on apprend a l arret que la
  // liaison etait tombee depuis longtemps. Trente secondes de parole et d energie perdues.
  titre('vocal : ne jamais laisser parler dans le vide');
  brancher(); ouvrirSock();
  // Le bloc precedent a laisse un envoi en vol : on le laisse retomber avant de mesurer,
  // sinon sa note d arrivee ecraserait celle qu on veut lire. Une vraie pause, pas des
  // microtaches : l envoi traverse fetch, donc plusieurs tours de boucle.
  await new Promise(r => setTimeout(r, 60));
  noteBarre(null); enregistreurs.length = 0; vibrations.length = 0;

  // 1. Liaison deja morte : on refuse d ouvrir le micro, et on le dit AVANT.
  // (Une liaison absente a l appui a droit a un delai pour revenir ; ce delai se verifie
  // dans « micro : revenir sur la page ». Ici on veut le refus, tout de suite.)
  DELAI_ATTENTE_LIAISON = 0; DELAI_TOLERANCE_LIAISON = 0;
  fermerSock(1006);
  btnDicter.onclick(); await tick();
  dire(enregistreurs.length === 0, 'liaison morte : le micro ne s ouvre meme pas');
  dire(/inutile de parler/.test(document.getElementById('note-barre').textContent || ''),
       'et on le dit avant, pas apres : ' + document.getElementById('note-barre').textContent);
  dire(vibrations.length >= 1, 'avec une alerte qu on sent sans regarder l ecran');

  // 2. La liaison tombe PENDANT qu on parle : on coupe court au lieu de laisser continuer.
  brancher(); ouvrirSock();
  noteBarre(null); enregistreurs.length = 0; vibrations.length = 0;
  btnDicter.onclick(); await tick();
  dire(enregistreurs.length === 1 && btnDicter.getAttribute('aria-pressed') === 'true',
       'liaison vivante : l enregistrement demarre');
  audioEchoue = true;                             // le reseau est coupe : l envoi echouera
  fermerSock(1006);
  await new Promise(r => setTimeout(r, 700));     // la veille bat toutes les 500 ms
  dire(btnDicter.getAttribute('aria-pressed') === 'false',
       'la liaison tombe : l enregistrement s arrete tout seul, en moins d une seconde');
  // Un seul message, qui dit la cause ET le sort de la parole : « arrête de parler » est la
  // phrase qui compte, puisqu on est en train de parler quand elle arrive.
  const note = document.getElementById('note-barre').textContent || '';
  dire(/arrête de parler/.test(note) && /liaison est tombée/.test(note),
       'on te dit d arreter, et pourquoi : ' + note);
  dire(vibrations.length >= 1, 'la aussi, une alerte qui se sent');

  // 3. Ce qui a ete dit n est PAS jete : il attend et repart a la reconnexion.
  dire(/GARDÉ/.test(document.getElementById('note-barre').textContent || ''),
       'et que ce qui a ete dit est garde — dans le meme message, pas ecrase par le suivant');
  await pause();
  dire(!!vocalEnAttente, 'un enregistrement attend bien la liaison');
  dire(btnDicter.classList.contains('garde'), 'et le bouton le porte, pour qu on ne l oublie pas');
  requetes.length = 0;
  audioEchoue = false;                            // le reseau revient
  brancher(); ouvrirSock();
  socket.onmessage({ data: JSON.stringify({ genre: '_bonjour', rejoue: 0, pret: true }) });
  await pause();
  dire(requetes.some(r => /\/audio$/.test(r.url)),
       'et il repart TOUT SEUL des que la liaison revient');
  dire(!vocalEnAttente, 'une fois parti, il n attend plus');
  noteBarre(null);

  // 4. La socket ZOMBIE — celle qui dit OPEN alors qu elle est morte. C est le cas qui
  //    restait : on part, on revient, le telephone a tue la liaison sans que le navigateur
  //    l admette, et `readyState` repond toujours OPEN. Les trois protections ci-dessus
  //    s appuyaient dessus : elles laissaient donc parler dans le vide, precisement dans la
  //    situation qu elles etaient censees couvrir.
  brancher(); ouvrirSock();
  noteBarre(null); enregistreurs.length = 0; vibrations.length = 0;
  dire(socket.readyState === 1, 'la socket se declare ouverte');
  dernierPouls = Date.now() - 120000;              // deux minutes sans le moindre pouls
  dire(perimee() && !liaisonVivante(),
       'mais sans pouls depuis deux minutes, elle est tenue pour morte malgre OPEN');
  btnDicter.onclick(); await tick();
  dire(enregistreurs.length === 0,
       'le micro ne s ouvre pas sur une socket zombie — c est ça, ne pas parler dans le vide');

  // 5. Et quand rien ne permet de conclure, on DEMANDE au serveur au lieu de le croire.
  brancher(); ouvrirSock();
  noteBarre(null); enregistreurs.length = 0; envoyes.length = 0;
  btnDicter.onclick(); await tick();
  dire(enregistreurs.length === 1, 'liaison saine : le micro s ouvre');
  dire(envoyes.some(o => o.cmd === 'ping'),
       'et une verification part avec l ouverture, au lieu de faire confiance a readyState');
  envoyes.length = 0;
  // Un serveur qui repond : sans lui, la premiere sonde resterait sans reponse, la page
  // rebrancherait — a juste titre — et l enregistrement s arreterait avant la seconde sonde.
  // Ce qu on veut mesurer ici est le contraire : liaison SAINE, et verifiee quand meme.
  const repond = setInterval(() => { dernierPouls = Date.now(); }, 200);
  await new Promise(r => setTimeout(r, 5400));     // la sonde periodique bat toutes les 5 s
  clearInterval(repond);
  dire(envoyes.some(o => o.cmd === 'ping'),
       'la verification se repete pendant qu on parle : une socket qui meurt en cours est vue '
       + 'en secondes, pas apres l enregistrement');
  dire(btnDicter.getAttribute('aria-pressed') === 'true',
       'et tant que le serveur repond, elle ne derange rien : on parle toujours');
  btnDicter.onclick(); await pause();              // relacher proprement
  noteBarre(null);

}

// ---- le micro apres un aller-retour hors de l application ---------------------------------
// Le defaut vecu, ENCORE, apres les trois portes de « partir de la page et revenir » : on
// dicte une fois, on quitte l application, on revient, et le micro ne repond plus. Il n y a
// pas une cause mais une famille — chaque cas ci-dessous en est une, et chacune a ete lue
// dans le code avant d etre reproduite ici. Le critere est toujours le meme : apres le cas,
// un appui ouvre le micro et ça enregistre.
async function testerMicroApresRetour() {
  const tick = () => new Promise(r => setTimeout(r, 0));
  const pause = () => new Promise(r => setTimeout(r, 40));
  const dormir = ms => new Promise(r => setTimeout(r, ms));
  const note = () => document.getElementById('note-barre').textContent || '';
  const btnDicter = document.getElementById('dicter-ici');
  const derniere = () => pistesMicro[pistesMicro.length - 1];
  const propre = () => {
    noteBarre(null); enregistreurs.length = 0; requetes.length = 0; envoyes.length = 0;
    vibrations.length = 0; microDemandes = 0; recorderZombie = false; microSuspendu = false;
    microDiffere = false; microResolveurs.length = 0; startEchoue = false; microMuet = false;
    microAccorde = true; audioEchoue = false; audioLent = false; vocalEnAttente = null;
    echecsMicro = 0; recharges = 0; champ.value = ''; majBoutonDictee();
    balises.length = 0; beaconRefuse = false; microRatesDAbord = 0;
    erreurMicro = 'OverconstrainedError'; niveauMicro = 40;
  };
  DELAI_SESSION_AUDIO = 0; DELAI_GARDE_ARRET = 10; DELAI_DEMUTE = 10;
  DELAI_OUVERTURE_MICRO = 30; DELAI_ATTENTE_LIAISON = 0; DELAI_TOLERANCE_LIAISON = 0;
  DELAI_RECHARGE_MICRO = 5; DELAI_NIVEAU_MS = 10; MESURES_MIN = 5; niveauMicro = 40;
  DELAI_SECONDE_CHANCE = 5;
  etatContexteAudio = 'running'; contexteBloque = false;

  titre('micro : le systeme ne repond ni oui ni non');
  brancher(); ouvrirSock(); await pause(); propre();
  // Apres un aller-retour, iOS laisse parfois getUserMedia en suspens. Avant : bouton inerte,
  // pas un mot, et chaque appui redemandait dans le vide — c est-a-dire « ne marche plus ».
  microSuspendu = true;
  btnDicter.onclick(); await tick();
  dire(ouvertureVocal === true && btnDicter.classList.contains('ouverture'),
       'pendant l ouverture, le bouton le montre au lieu d avoir l air mort');
  dire(/s'ouvre/.test(btnDicter.title), 'et le dit : ' + btnDicter.title);
  btnDicter.onclick(); await tick();
  dire(microDemandes === 1, 'un second appui pendant l ouverture n en lance pas une deuxieme');
  dire(/un instant/.test(note()), 'il dit ou on en est : ' + note());
  await dormir(110);
  dire(ouvertureVocal === false && vocalEnCours === false,
       'un micro qui ne repond pas est abandonne au bout du delai, le bouton est rendu');
  dire(/ne répond pas/.test(note()) && /réessayer/.test(note()),
       'et on dit quoi faire : ' + note());
  dire(vibrations.length >= 1, 'avec une alerte qu on sent');
  microSuspendu = false; noteBarre(null);
  btnDicter.onclick(); await pause();
  dire(vocalEnCours === true && enregistreurs.length === 1,
       'l appui suivant ouvre le micro et enregistre : rien a recharger');
  dire(echecsMicro === 0, 'un succes remet le compte des echecs a zero');
  btnDicter.onclick(); await pause();

  titre('micro : deux echecs de suite, la page se repare elle-meme');
  propre(); microSuspendu = true;
  btnDicter.onclick(); await dormir(110);
  btnDicter.onclick(); await dormir(110);
  dire(echecsMicro === 2, 'deux ouvertures ratees d affilee sont comptees');
  dire(/se recharge/.test(note()), 'et on annonce le rechargement : ' + note());
  await dormir(20);
  dire(recharges === 1, 'la page se recharge toute seule : c est ce qui rend le micro');
  // Mais jamais sur un brouillon : ce qui est dans la barre vaut plus que le micro.
  propre(); microSuspendu = true; champ.value = 'un brouillon pas encore parti';
  btnDicter.onclick(); await dormir(110);
  btnDicter.onclick(); await dormir(130);
  dire(recharges === 0, 'avec un brouillon dans la barre, on ne recharge pas');
  dire(/recharge la page/.test(note()) && /perdu/.test(note()),
       'on dit de le faire a la main, et ce que ça couterait : ' + note());
  // Un « refus » d autorisation, lui, N EST PAS un refus — et c est une mesure qui l a dit.
  // Sur 301 appuis reels, l autorisation etait accordee 275 fois ; les NotAllowedError
  // arrivent toutes juste apres un retour dans l application, la ou la session de capture de
  // WebKit n est pas encore revenue. L ancienne version ne les comptait pas, donc le seul
  // filet qui rend vraiment le micro — le rechargement — ne se declenchait jamais, et le
  // message accusait quelqu un d un refus qu il n avait pas donne.
  propre(); microAccorde = false;
  btnDicter.onclick(); await dormir(40);
  dire(microDemandes === 2, 'un refus a droit a une seconde chance avant d etre cru');
  dire(!/dans les réglages/.test(note()) && /réessayer/.test(note()),
       'et on n accuse plus l autorisation sans preuve : ' + note());
  btnDicter.onclick(); await dormir(40);
  dire(echecsMicro === 2, 'deux refus d affilee sont comptes comme une panne de capture');
  await dormir(20);
  dire(recharges === 1, 'et la page se recharge : c est ce qui rend le micro');
  microAccorde = true;

  titre('micro : partir pendant que le systeme reflechit');
  // On appuie, on quitte l application avant que le micro soit rendu, on revient. Avant : le
  // flux arrivait apres coup, un enregistrement demarrait dans une page que personne n avait
  // sollicitee — ou restait ouvert sans preneur, et tenait le micro jusqu au rechargement.
  propre(); microDiffere = true;
  btnDicter.onclick(); await tick();
  dire(ouvertureVocal === true && microResolveurs.length === 1, 'le micro est demande');
  document.visibilityState = 'hidden'; declencher('visibilitychange');
  document.visibilityState = 'visible'; declencher('visibilitychange');
  microResolveurs.shift()(); await pause();
  dire(vocalEnCours === false && enregistreurs.length === 0,
       'un micro rendu APRES le depart ne demarre rien');
  dire(derniere().arretee === true, 'et le flux est rendu au systeme, pas oublie');
  dire(/interrompue par le départ/.test(note()), 'on dit ce qui s est passe : ' + note());
  microDiffere = false; noteBarre(null);
  btnDicter.onclick(); await pause();
  dire(vocalEnCours === true, 'et l appui suivant enregistre');
  btnDicter.onclick(); await pause();

  titre('micro : une piste muette a l ouverture a le temps de se reveiller');
  // iOS rend souvent le micro « muted » au retour, le temps de remettre sa session audio
  // d aplomb, puis le reveille dans la demi-seconde. Avant : refus immediat, « occupe par une
  // autre application », a quelqu un qui n en avait ouvert aucune.
  propre(); DELAI_DEMUTE = 200; microMuet = true;
  btnDicter.onclick(); await pause();
  dire(ouvertureVocal === true && !/occupé/.test(note()),
       'une piste muette n est pas refusee sur-le-champ');
  derniere().muted = false; if (derniere().onunmute) derniere().onunmute();
  await pause();
  dire(vocalEnCours === true && enregistreurs.length === 1,
       'elle se reveille : ça enregistre, sans deuxieme appui');
  btnDicter.onclick(); await pause();
  // Et si elle ne se reveille pas, LA, c est un micro occupe — dit apres le delai, pas avant.
  propre(); microMuet = true;
  btnDicter.onclick(); await pause();
  dire(!/occupé/.test(note()), 'avant le delai, pas de verdict');
  await dormir(250);
  dire(/occupé par une autre application/.test(note()) && vocalEnCours === false,
       'apres le delai, le verdict : ' + note());
  dire(derniere().arretee === true, 'et le flux muet est rendu, pas garde ouvert');
  microMuet = false; DELAI_DEMUTE = 10;

  titre('micro : le systeme COUPE la piste pendant qu on parle');
  // Le defaut le plus couteux, et celui qu on vit : le petit son a sonne — il part apres
  // start(), donc il ne ment pas —, on parle, et le systeme reprend le micro sans tuer la
  // piste : il la rend seulement « muted ». Avant, c etait NOTE et rien d autre. On finissait
  // sa phrase dans le vide et on l apprenait a l arrivee, par un message rouge. Douze fois
  // dans les journaux reels.
  propre(); DELAI_DEMUTE = 60; notes.length = 0;
  btnDicter.onclick(); await pause();
  dire(vocalEnCours === true && notes.length === 2 && notes[1] > notes[0],
       'le son de confirmation a sonne : on croit, a juste titre, qu on est entendu');
  derniere().muted = true; derniere().onmute();
  dire(vocalEnCours === true, 'une coupure d une seconde ne coupe pas : iOS en fait tout le temps');
  derniere().muted = false; derniere().onunmute();
  await dormir(90);
  dire(vocalEnCours === true, 'la piste revient : rien ne s est passe, et on n a rien dit');
  btnDicter.onclick(); await pause();
  // Mais une piste qui NE revient pas est un micro perdu, et se taire dessus est la faute.
  propre(); DELAI_DEMUTE = 60; vibrations.length = 0;
  btnDicter.onclick(); await pause();
  enregistreurs[0].tranche(50000);          // une seconde de parole est deja dans la boite
  derniere().muted = true; derniere().onmute();
  await dormir(120);
  dire(vocalEnCours === false, 'une piste qui reste muette arrete la dictee au lieu de la laisser courir');
  dire(/coupé le micro/.test(note()), 'et le DIT, au lieu de laisser « transcrit par… » '
       + 'ecraser la cause : ' + note());
  dire(vibrations.length > 0, 'avec une alerte qu on sent : on ne regarde pas l ecran');
  dire(requetes.some(r => /\/audio$/.test(r.url)),
       'et ce qui a ete dit AVANT la coupure part quand meme : on ne le jette pas');
  await pause();
  dire(/coupé le micro/.test(note()) && /transcrit par/.test(note()),
       'et la cause SURVIT au verdict : sinon on ne saurait jamais que la phrase est '
       + 'tronquee, ni pourquoi Claude repond a cote : ' + note());
  DELAI_DEMUTE = 10;

  titre('micro : un enregistrement qui pese ne se jette pas sur une mesure');
  // Mesure, sur les journaux reels : 141 Ko en 8 s et 115 Ko en 7 s ont ete mis a la poubelle
  // avec « rien n a été capté ». Dans les deux cas la piste avait ete coupee en route — la
  // mesure, qui demarre « suspended » sur iOS, ne s est reveillee que pendant la partie
  // muette et a conclu sur elle. Un fichier qui pese n est pas un silence.
  propre(); niveauMicro = 0; DELAI_NIVEAU_MS = 5; MESURES_MIN = 3; DELAI_SILENCE_MS = 5000;
  btnDicter.onclick(); await pause();
  enregistreurs[0].tranche(120000);         // de la parole, en quantite
  await dormir(60);                         // le temps que la mesure conclue au silence
  btnDicter.onclick(); await pause();
  dire(requetes.some(r => /\/audio$/.test(r.url)),
       'cent vingt kilo-octets declares muets partent quand meme : c est le PC qui tranche');
  dire(/coupé en route/.test(note()), 'et on dit pourquoi on doute de la mesure : ' + note());
  niveauMicro = 40; DELAI_NIVEAU_MS = 10; MESURES_MIN = 5; DELAI_SILENCE_MS = 3000;

  titre('micro : une ouverture ratee a droit a une seconde chance');
  // WebKit rend « OverconstrainedError Invalid constraint » sur { audio: true } — qui ne
  // contraint RIEN — quand sa session de capture n est pas revenue d un passage en arriere-
  // plan. Vu deux fois dans les journaux, les deux apres un aller-retour. Ce n est pas la
  // demande qui est refusee : il n y a rien a corriger, il y a a redemander.
  propre(); microRatesDAbord = 1; erreurMicro = 'OverconstrainedError';
  btnDicter.onclick(); await dormir(40);
  dire(microDemandes === 2, 'le micro est redemande une fois avant qu on declare forfait');
  dire(vocalEnCours === true && enregistreurs.length === 1,
       'et la seconde demande aboutit : l appui a bien enregistre, sans rien demander de plus');
  dire(echecsMicro === 0, 'un essai rattrape ne compte pas comme un echec');
  btnDicter.onclick(); await pause();
  // Deux fois de suite, en revanche, c est un vrai refus du systeme, et on le dit.
  propre(); microRatesDAbord = 2;
  btnDicter.onclick(); await dormir(40);
  dire(vocalEnCours === false && /micro indisponible/.test(note()),
       'deux essais rates : on nomme la panne au lieu d inventer une cause : ' + note());

  titre('micro : partir en pleine dictee n emporte plus la phrase');
  // Mesure, sur 301 appuis reels : 9 pertes ou le micro avait bien demarre et ou PLUS RIEN
  // n est trace ensuite — ni arret, ni envoi — dont cinq finissent sur « pagehide — en
  // pleine dictée ». arreterVocal attend onstop, envoyerVocal attend un fetch : une page
  // qu iOS range dans son cache arriere n a ni l un ni l autre. sendBeacon, si.
  propre();
  btnDicter.onclick(); await pause();
  enregistreurs[0].tranche(60000);          // une seconde de parole, deja rendue par start(1000)
  requetes.length = 0;
  document.visibilityState = 'hidden'; declencher('visibilitychange');
  dire(balises.length === 1 && /\/audio$/.test(balises[0].url),
       'la parole part par sendBeacon AU MOMENT du depart, pas apres : '
       + JSON.stringify(balises.map(b => b.url)));
  dire(balises[0].corps && balises[0].corps.champs
       && balises[0].corps.champs.some(ch => ch.n === 'audio'),
       'dans le meme champ « audio » que l envoi normal : le PC ne voit pas la difference');
  await pause();
  dire(requetes.filter(r => /\/audio$/.test(r.url)).length === 0,
       'et onstop, s il finit par venir, n envoie pas une seconde fois : '
       + 'Claude recevrait deux messages pour une parole');
  document.visibilityState = 'visible'; declencher('visibilitychange');
  // Rien a sauver : on n envoie pas un entete de conteneur pour faire repondre « rien compris ».
  propre();
  btnDicter.onclick(); await pause();
  document.visibilityState = 'hidden'; declencher('visibilitychange');
  dire(balises.length === 0, 'une dictee qui n a encore rien capte ne declenche pas de balise');
  document.visibilityState = 'visible'; declencher('visibilitychange');
  await pause();

  titre('micro : une trace perdue se voit, au lieu de se taire');
  // socket.send() sur une socket morte-mais-OPEN ne jette pas : il remplit un tampon que
  // personne ne videra. L etape etait perdue SANS TRACE DE SA PERTE — trois fois dans les
  // journaux reels, un « getUserMedia a échoué » sans l appui qui l avait demande. Un numero
  // qui saute se voit ; un trou ne se voit pas.
  propre(); envoyes.length = 0; tracesEnAttente.length = 0;
  tracerMicro('un essai');
  tracerMicro('un autre');
  const traces = envoyes.filter(o => o && o.cmd === 'trace').map(o => o.texte);
  dire(traces.length === 2 && /#\d+$/.test(traces[1]),
       'chaque trace porte son numero : ' + JSON.stringify(traces));
  const nums = traces.map(t => Number(t.match(/#(\d+)$/)[1]));
  dire(nums[1] === nums[0] + 1, 'et les numeros se suivent : un trou dans le journal se lit');
  // Et la socket qui ment : OPEN, send() ne jette pas, et rien n arrive. Sans bufferedAmount
  // l etape etait perdue en croyant etre partie.
  envoyes.length = 0; socketMuette = true;
  tracerMicro('pendant que la socket ment');
  socketMuette = false;
  dire(envoyes.length === 0 && tracesEnAttente.length === 1,
       'une trace qui n est pas vraiment partie est GARDEE pour la liaison suivante');
  dire(/#\d+$/.test(tracesEnAttente[0].texte),
       'avec son numero, pour qu on sache a quel moment elle manquait');
  tracesEnAttente.length = 0;

  titre('micro : le systeme reprend le micro pendant qu on parle');
  // Appel entrant, Siri, autre application : la piste se termine sans que la page change de
  // visibilite. Avant : on parlait dans un micro mort jusqu a l appui suivant.
  propre();
  btnDicter.onclick(); await tick();
  dire(vocalEnCours === true, 'on parle');
  derniere().readyState = 'ended'; derniere().onended();
  dire(vocalEnCours === false, 'la piste se termine : l enregistrement s arrete');
  await pause();
  dire(requetes.some(r => /\/audio$/.test(r.url)), 'et ce qui a ete dit part vers le PC');
  dire(/transcrit par/.test(note()), 'reseau sain : le PC a le dernier mot : ' + note());
  // Reseau coupe au meme moment : la CAUSE reste lisible, avec le sort de la parole.
  propre(); audioEchoue = true;
  btnDicter.onclick(); await tick();
  derniere().readyState = 'ended'; derniere().onended();
  await pause();
  dire(/repris le micro/.test(note()) && /GARDÉ/.test(note()) && !!vocalEnAttente,
       'reseau coupe : on dit pourquoi, et que ce qui est dit est garde : ' + note());
  audioEchoue = false; vocalEnAttente = null; majBoutonDictee();
  // Sans meme l evenement : la veille regarde l enregistrement et le voit mort.
  propre();
  btnDicter.onclick(); await tick();
  derniere().readyState = 'ended'; recorderZombie = true;
  await dormir(600);
  dire(vocalEnCours === false && btnDicter.getAttribute('aria-pressed') === 'false',
       'un enregistrement mort sans evenement est solde par la veille, sans retour sur la page');
  dire(/arrêté tout seul/.test(note()) && /de nouveau prêt/.test(note()), 'et le dit : ' + note());
  recorderZombie = false;
  // Et appuyer sur un enregistrement mort veut dire « parler », pas « arreter » : on rouvre.
  propre();
  btnDicter.onclick(); await tick();
  derniere().readyState = 'ended'; recorderZombie = true; microDemandes = 0;
  btnDicter.onclick(); recorderZombie = false; await pause();
  dire(microDemandes === 1 && vocalEnCours === true && enregistreurs.length === 2,
       'appuyer sur un enregistrement mort le solde ET rouvre le micro dans la foulee');
  btnDicter.onclick(); await pause();

  titre('micro : un enregistreur qui refuse de demarrer rend le micro');
  // start() jetait hors de tout try : flux ouvert, micro pris, aucun message, et l appui
  // suivant refaisait pareil. Une des portes du « ne marche plus apres un aller-retour ».
  propre(); startEchoue = true;
  btnDicter.onclick(); await pause();
  dire(vocalEnCours === false && fluxMicro === null && derniere().arretee === true,
       'le flux est rendu quand l enregistreur refuse de demarrer');
  dire(/refuse de démarrer/.test(note()), 'et on le dit : ' + note());
  startEchoue = false; noteBarre(null);
  btnDicter.onclick(); await pause();
  dire(vocalEnCours === true, 'l appui suivant enregistre');
  btnDicter.onclick(); await pause();

  titre('micro : un contexte audio qui ne tourne pas n est pas un silence');
  // Apres un passage en arriere-plan, WebKit laisse le contexte de mesure « interrupted » :
  // tous les echantillons valent 128, le silence parfait. Avant : « rien n a ete capte », et
  // un enregistrement parfaitement bon etait JETE.
  propre(); etatContexteAudio = 'suspended'; contexteBloque = true; niveauMicro = 0;
  btnDicter.onclick(); await tick(); await dormir(120);
  btnDicter.onclick(); await pause();
  dire(requetes.some(r => /\/audio$/.test(r.url)),
       'un enregistrement mesure sur un contexte arrete part quand meme vers le PC');
  dire(!/resté muet/.test(note()), 'et n est pas declare muet : ' + note());
  // Le contraste, pour que ça veuille dire quelque chose : contexte qui tourne et vrai
  // silence, l enregistrement est bien jete.
  propre(); etatContexteAudio = 'running'; contexteBloque = false; niveauMicro = 0;
  btnDicter.onclick(); await tick(); await dormir(120);
  btnDicter.onclick(); await pause();
  dire(!requetes.some(r => /\/audio$/.test(r.url)) && /resté muet/.test(note()),
       'un VRAI silence, lui, est toujours jete : ' + note());
  niveauMicro = 40;

  titre('micro : le son de confirmation survit a un aller-retour');
  // Le contexte des sons revient « interrupted » d un passage en arriere-plan et n en sort
  // pas toujours : le petit son qui dit « ça enregistre » ne partait plus — et c est ce son
  // qu on ecoute au lieu de regarder l ecran.
  propre(); notes.length = 0;
  btnDicter.onclick(); await tick();
  dire(notes.length >= 1, 'le son part a l ouverture');
  const ctxAvant = ctxSons;
  document.visibilityState = 'hidden'; declencher('visibilitychange'); await pause();
  dire(ctxSons === null && ctxAvant.state === 'closed',
       'partir rend le contexte des sons au lieu de le garder');
  document.visibilityState = 'visible'; declencher('visibilitychange'); await pause();
  notes.length = 0; noteBarre(null);
  btnDicter.onclick(); await tick();
  dire(notes.length >= 1 && ctxSons && ctxSons !== ctxAvant && ctxSons.state === 'running',
       'au retour, un contexte neuf joue le son');
  btnDicter.onclick(); await pause();
  // Et un contexte « interrupted » — pas « suspended », le seul etat qu on reprenait — est
  // repris lui aussi.
  ctxSons.state = 'interrupted'; reveillerSons();
  dire(ctxSons.state === 'running', 'un contexte « interrupted » est repris, pas seulement « suspended »');

  titre('micro : une liaison qui revient n est pas une liaison coupee');
  // Au retour sur la page, la socket se rebranche en un dixieme de seconde ; l appui arrive
  // souvent avant. Avant : « liaison coupee — inutile de parler », a quelqu un dont la
  // liaison etait revenue avant qu il ait fini de lire.
  propre(); DELAI_ATTENTE_LIAISON = 500;
  fermerSock(1006);
  btnDicter.onclick(); await tick();
  dire(enregistreurs.length === 0 && /liaison revient/.test(note()),
       'liaison absente a l appui : on attend en le disant : ' + note());
  ouvrirSock(); await dormir(150);
  dire(vocalEnCours === true && enregistreurs.length === 1,
       'elle revient dans le delai : le micro s ouvre sans deuxieme appui');
  btnDicter.onclick(); await pause();
  // Pendant qu on parle, une coupure breve est toleree : l audio part en HTTP de toute façon.
  propre(); DELAI_TOLERANCE_LIAISON = 1000;
  btnDicter.onclick(); await tick();
  fermerSock(1006); await dormir(300);
  dire(vocalEnCours === true, 'une liaison tombee depuis 300 ms ne coupe pas la parole');
  brancher(); ouvrirSock(); await dormir(700);
  dire(vocalEnCours === true && !/liaison est tombée/.test(note()),
       'revenue dans la tolerance, elle n a rien interrompu');
  btnDicter.onclick(); await pause();
  DELAI_ATTENTE_LIAISON = 0; DELAI_TOLERANCE_LIAISON = 0;

  titre('micro : un envoi qui ne revient jamais ne bloque pas le bouton');
  // Page gelee en plein transfert : le bouton restait sur « transcription en cours » pour
  // toujours, et l appui suivant ANNULAIT au lieu d enregistrer.
  propre(); DELAI_ENVOI_VOCAL = 50; audioLent = true;
  btnDicter.onclick(); await tick();
  btnDicter.onclick(); await tick();
  dire(vocalEnvoi === true, 'l envoi est en vol');
  await dormir(120);
  dire(vocalEnvoi === false && !!vocalEnAttente,
       'passe le delai, l envoi est tenu pour echoue et la parole est GARDEE');
  dire(/n'a pas abouti/.test(note()) && /GARDÉ/.test(note()), 'et on le dit : ' + note());
  audioLent = false; DELAI_ENVOI_VOCAL = 120000; vocalEnAttente = null; majBoutonDictee();

  titre('micro : revenir par le cache arriere-avant repare aussi');
  // Certains retours ne passent pas par visibilitychange : pageshow avec persisted.
  propre();
  btnDicter.onclick(); await tick();
  derniere().readyState = 'ended'; recorderZombie = true;
  declencher('pageshow', { persisted: true }); await tick();
  dire(vocalEnCours === false && /de nouveau prêt/.test(note()),
       'un retour par pageshow solde l enregistrement mort : ' + note());
  recorderZombie = false;

  titre('micro : la page raconte son micro a l agent');
  // Quand « le micro ne marche plus » arrive sur un telephone, personne n est devant la
  // console. Chaque etape part au journal de l agent — et ce qui est dit socket fermee
  // attend l ouverture suivante au lieu de se perdre.
  propre();
  btnDicter.onclick(); await tick();
  dire(envoyes.some(o => o.cmd === 'trace' && /appui/.test(o.texte))
       && envoyes.some(o => o.cmd === 'trace' && /enregistre/.test(o.texte)),
       'l appui et le demarrage sont racontes a l agent');
  btnDicter.onclick(); await pause();
  dire(envoyes.some(o => o.cmd === 'trace' && /arrêt/.test(o.texte)),
       'et l arret aussi, avec la taille et le niveau');
  fermerSock(1006); tracesEnAttente.length = 0; envoyes.length = 0;
  tracerMicro('essai', 'hors ligne');
  dire(tracesEnAttente.length === 1 && envoyes.length === 0,
       'socket fermee, la trace attend au lieu de se perdre');
  brancher(); ouvrirSock(); await tick();
  dire(envoyes.some(o => o.cmd === 'trace' && /essai/.test(o.texte)) && tracesEnAttente.length === 0,
       'et part a la reconnexion');
  propre();
}

// ---- une photo qui ne part pas ne gele pas la conversation -------------------------------
// Le defaut vecu, en trois morceaux qui se tiennent : une requete qui ne revient jamais laisse
// la vignette en « envoi », donc le bouton refuse de partir pour toujours ; une vignette en
// echec n a pas de croix, donc on ne peut pas s en debarrasser ; et le message part quand meme
// sans la photo, sans un mot, si bien que Claude repond qu il ne voit rien et qu on cherche le
// defaut chez lui.
async function testerPiecesJointes() {
  const tick = () => new Promise(r => setTimeout(r, 0));
  const pause = () => new Promise(r => setTimeout(r, 40));
  titre('images : un depot qui ne revient pas devient une erreur');
  brancher(); ouvrirSock();
  await pause();
  jointes.length = 0; majJointes(); noteBarre(null);
  imagesRecues.length = 0;

  // 1. Le cas normal, pour que le reste veuille dire quelque chose.
  await joindre({ name: 'maquette.png', size: 240000 });
  dire(jointes.length === 1 && !!jointes[0].chemin,
       'une photo qui part rend son chemin');
  dire(imagesPretes === 1, 'et elle compte comme prete');
  const opts = imagesRecues[0] || {};
  dire(!!(opts.signal), 'le depot est abandonnable : une requete sans issue doit pouvoir etre coupee');
  jointes.length = 0; majJointes();

  // 2. La requete qui ne revient JAMAIS. Sans delai maximum, ce test ne finirait pas.
  const base = IMAGE_DELAI_BASE, parMo = IMAGE_DELAI_PAR_MO;
  IMAGE_DELAI_BASE = 40; IMAGE_DELAI_PAR_MO = 0;    // 40 ms au lieu de 30 s
  imageMuette = true;
  const enVolImage = joindre({ name: 'photo.jpg', size: 3 * 1048576 });
  await tick();
  dire(jointes.length === 1 && !jointes[0].chemin && !jointes[0].rate,
       'pendant le depot, la vignette est en cours d envoi');
  await enVolImage;
  imageMuette = false;
  IMAGE_DELAI_BASE = base; IMAGE_DELAI_PAR_MO = parMo;
  dire(!!jointes[0].rate,
       'une requete qui ne revient pas devient une ERREUR : ' + jointes[0].rate);
  dire(/reessaie/.test(jointes[0].rate || ''),
       'et elle dit quoi faire, pas seulement que ça a rate');
  dire(imagesPretes === 0, 'rien n est annonce comme pret');

  // 3. La croix, qui n existait pas sur les vignettes en echec.
  const boutons = zoneJointes.querySelectorAll('[data-jointe]');
  dire(boutons.length === 1,
       'une vignette en echec porte une croix de retrait (' + boutons.length + ')');

  // 4. Le coeur du defaut : le message ne doit PAS partir en parlant d une photo absente.
  socket = new WebSocket(); socket.readyState = 1; envoyes.length = 0; noteBarre(null);
  champ.value = 'regarde cette capture';
  composer.onsubmit({ preventDefault() {} });
  dire(!envoyes.some(o => o.cmd === 'texte'),
       'le message ne part pas tant qu une piece a echoue');
  dire(champ.value === 'regarde cette capture',
       'et ce qu on avait ecrit est intact : rien n est perdu, c est un refus, pas un echec');
  const refus = document.getElementById('note-barre').textContent || '';
  dire(/n'est pas partie|ne sont pas parties/.test(refus) && /croix/.test(refus),
       'on dit pourquoi, et par ou sortir : ' + refus);

  // 5. La croix retire vraiment, et le message repart alors.
  boutons[0].onclick();
  dire(jointes.length === 0, 'la croix retire la piece en echec');
  envoyes.length = 0;
  composer.onsubmit({ preventDefault() {} });
  const parti = envoyes.find(o => o.cmd === 'texte');
  dire(!!parti && parti.texte === 'regarde cette capture',
       'et le message part enfin, sans pretendre montrer quoi que ce soit');
  dire(!/images jointes/.test((parti && parti.texte) || ''),
       'sans la liste des pieces, puisqu il n y en a plus');

  // 6. Un refus net du serveur se lit pareil, et se retire pareil.
  noteBarre(null); champ.value = '';
  imageEchoue = true;
  await joindre({ name: 'photo.jpg', size: 120000 });
  imageEchoue = false;
  dire(!!jointes[0].rate && zoneJointes.querySelectorAll('[data-jointe]').length === 1,
       'un refus du serveur donne aussi une vignette retirable');
  jointes.length = 0; majJointes(); noteBarre(null);

  // 7. Le budget suit le poids : une grosse photo a droit a plus de temps qu une vignette,
  //    et aucune n a droit a l infini.
  dire(delaiImage(0) === IMAGE_DELAI_BASE, 'un fichier minuscule a le delai de base');
  dire(delaiImage(4 * 1048576) > delaiImage(1048576),
       'une photo plus lourde a plus de temps');
  dire(delaiImage(500 * 1048576) === IMAGE_DELAI_MAX,
       'mais jamais plus que le plafond : attendre sans fin est precisement le defaut');
}

// ---- une question de Claude attend, puis cesse d attendre --------------------------------
titre('question : la machine attend l utilisateur, et le montre');
toutClore('remise a zero');
emettre({ genre: 'question', id: 'q1', texte: 'Je remplace ou je cree un nouveau fichier ?',
          questions: [{ question: 'Je remplace ou je cree ?', entete: 'Fichier',
                        options: ['Remplacer', 'Nouveau fichier'] }] });
dire(encours.has('question:q1'),
     'une question sans reponse est la seule chose qui attend VRAIMENT quelqu un');
dire(/Remplacer/.test(dernier.innerHTML),
     'les options sont affichees meme si la reponse sera libre');
emettre({ genre: 'question', id: 'q1', texte: 'Je remplace ou je cree un nouveau fichier ?',
          questions: [{ question: 'Je remplace ou je cree ?', entete: 'Fichier',
                        options: ['Remplacer', 'Nouveau fichier'] }],
          reponse: 'un nouveau, et garde l ancien a cote' });
dire(!encours.has('question:q1'), 'la reponse eteint l attente de SA question : ' + restants());
dire(/un nouveau, et garde l ancien/.test(dernier.innerHTML),
     'et la reponse libre est celle qui s affiche, pas un intitule');

// Le cas qui compte : sans reponse, ca ne doit pas tourner eternellement. La cloture de fin
// de tour et la reprise l eteignent, comme tout le reste.
emettre({ genre: 'question', id: 'q2', texte: 'Autre chose ?', questions: [] });
dire(encours.has('question:q2'), 'une seconde question attend a son tour');
toutClore('fin de tour');
dire(!encours.has('question:q2'), 'et la cloture de fin de tour ne la laisse pas tourner');

// ---- rien ne doit tourner quand rien ne tourne ------------------------------------------
titre('indicateurs : ce qui tourne doit correspondre a ce qui se passe');
const zoneAct = document.getElementById('activite');
const bandeau = document.getElementById('cogitation');

// 1. « parole » n avait aucun garde-fou : elle s allumait au premier morceau du debrief et
//    n avait qu UNE sortie, l etat suivant de l agent. Coupure, agent tue, reprise : elle
//    tournait pour toujours — et le bandeau de cogitation avec elle.
toutClore('remise a zero');
emettre({ genre: 'voix', texte: 'j ai refait la barre du bas.', id: 'p1' });
dire(encours.has('voix'), 'la parole allume bien son indicateur');
dire(typeof echeances.voix !== 'undefined', 'et elle arme un garde-fou, comme la reflexion');
emettre({ genre: 'etat', vers: 'listening' });
dire(!encours.has('voix'), 'l etat suivant l eteint quand il arrive');

// 2. Le cas qui se produisait a CHAQUE reconnexion : le rejeu rallume un vieux « voix »,
//    et l etat de l agent est passe AVANT lui. Sans le mot de la fin, la pastille restait.
toutClore('remise a zero');
recevoir({ genre: '_histoire', evenements: [
  { genre: 'voix', texte: 'un debrief d il y a deux heures', id: 'vieux', n: 9001, h: '10:00:00' },
  { genre: 'outil', nom: 'Bash', cible: 'pytest', id: 'o9', n: 9002, h: '10:00:01' },
] });
dire(encours.size > 0, 'le rejeu rallume bien les indicateurs du passe (' + restants() + ')');
socket.onmessage({ data: JSON.stringify({ genre: '_bonjour', rejoue: 2, travail: false,
                                          etat: 'listening', pret: true }) });
dire(encours.size === 0, 'mais la fin de reprise les eteint quand le serveur ne fait rien : '
     + restants());
dire(zoneAct.innerHTML === '', 'l en-tete ne liste plus rien');
dire(bandeau.hidden, 'et le bandeau de cogitation est refermé');

// 2b. Perdre la liaison pendant une lecture laissait « couper la lecture » visible et
//     clignotant pour toujours — un bouton qui ne couperait rien si on le pressait.
//     Devant la machine, seul endroit ou ce bouton existe.
const hoteAvantCoupe = location.hostname;
location.hostname = '127.0.0.1';
emettre({ genre: 'lecture', actif: true, id: 'p7' });
const btnCoupe = document.getElementById('couper-lecture');
dire(!btnCoupe.hidden, 'une lecture en cours montre le bouton qui la coupe');
socket.onmessage({ data: JSON.stringify({ genre: '_bonjour', rejoue: 1, travail: false,
                                          etat: 'listening', pret: true }) });
dire(btnCoupe.hidden && lectureEnCours === null,
     'et il disparait quand la reprise dit que plus personne ne parle');
location.hostname = hoteAvantCoupe;

// 3. L inverse doit rester vrai : si le serveur travaille VRAIMENT, on n eteint rien.
recevoir({ genre: '_histoire', evenements: [
  { genre: 'outil', nom: 'Bash', cible: 'npm test', id: 'o10', n: 9200, h: '10:00:02' },
] });
socket.onmessage({ data: JSON.stringify({ genre: '_bonjour', rejoue: 1, travail: true,
                                          etat: 'thinking', pret: true }) });
dire(encours.has('outil:o10'), 'un outil qui tourne vraiment reste allume a la reconnexion');
toutClore('fin du cas');

// 4. Pendant une coupure, la page ne peut RIEN affirmer : le compteur du tour montait
//    depuis l horloge locale, donc il grimpait aussi sur un agent mort.
emettre({ genre: 'travail', actif: true });
dire(!bandeau.hidden, 'un tour en cours ouvre le bandeau');
const avantGel = pilTravail.textContent;
fermerSock(1006);
dire(liaisonPerdue, 'la coupure est enregistree');
dire(bandeau.hidden, 'le bandeau se referme : on ne sait plus si la machine vit');
dire(/liaison perdue/.test(pilTravail.textContent),
     'et la pastille le dit au lieu de compter : ' + pilTravail.textContent);
dire(/compteur est arrêté/.test(pilTravail.title),
     'l infobulle donne le detail que la pastille n a pas la place de porter');
dire(pilTravail.classList.contains('fige'), 'son animation est coupee');
brancher(); ouvrirSock();
dire(!liaisonPerdue && !pilTravail.classList.contains('fige'),
     'la reconnexion lui rend son compteur');
emettre({ genre: 'travail', actif: false });

// ---- un tour coupe ne se lit pas comme un tour fini -------------------------------------
titre('bilan de tour : pourquoi ca s est arrete');
emettre({ genre: 'tour', actions: 12, duree: 930.5, jetons: 240000, tours: 42,
          fin: 'error_max_turns', erreurs: ['Reached maximum number of turns (42)'],
          pourquoi: "je me suis arrêté avantVis d'avoir fini : la limite de tours est atteinte (42 tours)" });
const ligneCoupee = document.getElementById('flux').children.slice(-1)[0].innerHTML;
// Le nombre de tours modele a ete retire : il repondait a une question que personne ne se
// pose. Ce qu on veut d un tour fini, c est ce qu il a fait et ce qu il a coute.
dire(!/tours? modèle/.test(ligneCoupee), 'le nombre de tours modele ne parasite plus le bilan');
dire(/12 actions/.test(ligneCoupee), 'ce qui reste est ce qu on lit : les actions');
dire(/limite de tours/.test(ligneCoupee), 'et la raison de l arret aussi');
dire(/error_max_turns/.test(ligneCoupee), 'le detail technique reste en infobulle');

emettre({ genre: 'tour', actions: 3, duree: 12.0, jetons: 4200, tours: 5 });
const ligneNette = document.getElementById('flux').children.slice(-1)[0].innerHTML;
dire(!/⚠/.test(ligneNette), 'un tour normal ne porte aucun avertissement');

// ---- la relance d une conversation fermee, jusqu au bout --------------------------------
// Appuyer sur le bouton ne suffit pas : ce qui compte est ce qu on voit ENSUITE. Une relance
// qui echoue en silence remettrait la page dans l etat qu on cherche a supprimer — une
// attente sans fin dont on ignore la cause.
async function testerReouverture() {
  const pause = (ms) => new Promise(r => setTimeout(r, ms));
  titre('rouvrir une conversation fermee : ce qu on voit apres le clic');
  const cheminAvant = location.pathname;
  location.pathname = '/talk/palier/';
  const bouton = () => [...document.getElementById('l-actions').children]
    .find(b => /Rouvrir|relance/.test(b.textContent));

  // 1. Le tableau de bord refuse — plafond de sessions, projet inconnu. On le DIT.
  // La socket est FERMEE pour de bon : ce panneau n'a de sens que sans liaison, et un cas
  // precedent peut en laisser une ouverte. Sans cette ligne le test mesurait un panneau que
  // la page a desormais raison de ne pas peindre.
  if (socket) socket.readyState = 3;
  finirOuverture('');
  globalThis.relanceRefuse = true;
  serveurRepond = false; coupeDepuis = Date.now() - 60000; echecs = 5;
  direLiaison();
  bouton().onclick();
  await pause(10);
  dire(ouvertureEnCours === false, 'un refus ne laisse pas la page en « relance… » pour toujours');
  direLiaison();
  dire(/trop de sessions/.test(document.getElementById('l-cause').textContent),
       'et il est dit, mot pour mot : '
       + document.getElementById('l-cause').textContent.split('\n').slice(-2)[0]);

  // 2. Le tableau de bord accepte : la page insiste jusqu a ce que l agent ouvre son port.
  globalThis.relanceRefuse = false;
  finirOuverture('');
  direLiaison();
  const avant = sockets.length;
  bouton().onclick();
  await pause(10);
  dire(sockets.length > avant,
       'acceptee, la relance retente tout de suite au lieu d attendre le compte a rebours');
  dire(ouvertureEnCours === true, 'et la page reste en « relance » tant que rien ne repond');

  // 3. L agent ouvre son port : tout se range, et on arrete d insister.
  ouvrirSock();
  dire(ouvertureEnCours === false && insisterOuverture === null,
       'des que la liaison s ouvre, on cesse d insister');
  dire(document.getElementById('liaison').hidden, 'et le panneau disparait');
  location.pathname = cheminAvant;
}

// ---- ce qui ne se verifie qu'apres une echeance -----------------------------------------
// Deux comportements ne sont vrais QUE dans le temps : une sonde sans reponse, et le renvoi
// d'un message apres le rejeu. Les verifier en synchrone reviendrait a tester autre chose.
// ---- les taches de fond se detaillent au toucher ----------------------------------------
// Mesure du 13 octobre 2026 : un workflow de six agents tournait sur insnap, et la page du
// telephone n'en disait rien — le detail n'existait qu'au survol, qui n'existe pas au doigt.
titre('tâches de fond : le téléphone voit QUOI tourne, pas seulement QUE ça tourne');
encours.clear();
tachesFond = [];
fondOuvert = false;
emettre({ genre: 'fond', taches: [{ id: 'wf9', nom: 'Workflow', cible: 'Veille terrain',
  depuis: Date.now() / 1000 - 90,
  agents: [
    { id: 'a1', nom: 'veille:snapchat', phase: 'Veille', etat: 'fini' },
    { id: 'a2', nom: 'veille:discord', phase: 'Veille', etat: 'en cours' },
    { id: 'a3', nom: 'mesure:snap', phase: 'Mesure', etat: 'en cours' } ] }] });
const pastilleFond = zoneActivite.innerHTML.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
dire(/1 en arrière-plan/.test(pastilleFond), 'la pastille dit qu une tâche tourne : ' + pastilleFond);
dire(/2\/3 agents/.test(pastilleFond),
     'et compte les agents encore en cours sur le total : ' + pastilleFond);
const panneauFond = document.getElementById('fond-detail');
// Il s OUVRE tout seul, et c est le correctif du 7 décembre 2026. La pastille seule dit QUE
// quelque chose tourne ; il fallait la toucher pour savoir QUOI — or on ne touche pas ce
// qu on n a pas remarqué, et « je lance la revue, je te préviens » suivi d une pastille
// muette est exactement la situation où l on ne sait pas ce qui se passe.
dire(panneauFond.hidden === false, 'une tâche qui démarre ouvre le panneau d elle-même');
const texteFond = panneauFond.textContent.replace(/\s+/g, ' ').trim();
dire(/veille:snapchat/.test(texteFond) && /veille:discord/.test(texteFond) && /mesure:snap/.test(texteFond),
     'et il nomme chaque agent : ' + texteFond);
dire(/Mesure/.test(texteFond) && /fini/.test(texteFond) && /en cours/.test(texteFond),
     'avec sa phase et son état');
dire(/Veille terrain/.test(texteFond) && /depuis 2 min/.test(texteFond),
     'la tâche elle-même est nommée, avec son âge');
dire(/<li class="fini">/.test(panneauFond.innerHTML) && /<li class="encours">/.test(panneauFond.innerHTML),
     'un agent fini se distingue de ceux qui tournent');
emettre({ genre: 'fond', taches: [] });
dire(panneauFond.hidden === true && !/arrière-plan/.test(zoneActivite.innerHTML),
     'plus rien ne tourne : la pastille et le panneau disparaissent ensemble');
emettre({ genre: 'fond', taches: [{ id: 'b1', nom: 'Bash', cible: 'npm test', depuis: Date.now() / 1000 }] });
dire(/1 en arrière-plan/.test(zoneActivite.innerHTML) && !/agent/.test(zoneActivite.innerHTML),
     'une commande en fond sans agent ne parle pas d agents');
dire(panneauFond.hidden === false && /npm test/.test(panneauFond.textContent),
     'et le panneau se rouvre avec la tâche suivante');
// Fermé à la main, il reste fermé tant que ce lot-là tourne. La liste entière revient à
// chaque agent qui avance — toutes les deux secondes pendant un workflow —, et un panneau
// qui se rouvre à cette cadence est pire que pas de panneau du tout.
basculerFond();
dire(panneauFond.hidden === true, 'un toucher le referme');
emettre({ genre: 'fond', taches: [{ id: 'b1', nom: 'Bash', cible: 'npm test',
  depuis: Date.now() / 1000 }, { id: 'b2', nom: 'Bash', cible: 'npm run build',
  depuis: Date.now() / 1000 }] });
dire(panneauFond.hidden === true,
     'et une tâche de plus ne le rouvre pas : je venais de le fermer');
emettre({ genre: 'fond', taches: [] });
dire(panneauFond.hidden === true, 'plus rien ne tourne, le panneau est fermé');
emettre({ genre: 'fond', taches: [{ id: 'w2', nom: 'Workflow', cible: 'Revue en six angles',
  depuis: Date.now() / 1000, agents: [] }] });
dire(panneauFond.hidden === false,
     'et le workflow suivant, lui, rouvre le panneau : le refus portait sur l autre');
fondOuvert = false; fondRefuse = false; tachesFond = []; majActivite();

// ---- une fiche doit dire CE QU ELLE EST, et prouver qu elle vit -------------------------
// « Il y a marqué qu il y a des trucs en cours en arrière-plan, mais rien n avance — je ne
// suis pas sûr qu il y ait réellement des choses en cours. » Mesure du 8 décembre 2026 : la
// fiche n affichait que « Bash depuis 4,9 h », c est-à-dire l âge de la FICHE. Une tâche
// tuée par le mur du quota et un workflow qui écrit sans arrêt donnaient la même ligne.
titre('une fiche de fond dit sa sorte et son dernier signe de vie');
dire(sorteDeTache('Bash') === 'commande en arrière-plan'
     && sorteDeTache('Agent') === 'sous-agent délégué'
     && sorteDeTache('Workflow') === 'workflow',
     'les trois sortes se nomment : une suite de tests lancée en fond n est pas un agent');
dire(sorteDeTache('Mystere') === '', 'et une sorte inconnue ne raconte rien plutôt que faux');
dire(signeDeVie(12) === 'elle écrit encore', 'ce qui écrit encore le dit : ' + signeDeVie(12));
dire(signeDeVie(300) === 'dernier signe il y a 5 min', signeDeVie(300));
dire(signeDeVie(3000) === 'silencieuse depuis 50 min', signeDeVie(3000));
dire(signeDeVie(17640) === 'silencieuse depuis 4,9 h'.replace(',', '.'), signeDeVie(17640));
dire(signeDeVie(null) === '' && signeDeVie(undefined) === '',
     'et sans preuve on se tait : « on ne sait pas » n est pas « c est mort »');
tachesFond = []; fondOuvert = false; fondRefuse = false;
emettre({ genre: 'fond', taches: [
  { id: 'bviv', nom: 'Bash', cible: 'npm test', depuis: Date.now() / 1000 - 17000, vu: 8 },
  { id: 'bmor', nom: 'Bash', cible: 'npm run build', depuis: Date.now() / 1000 - 17000,
    vu: 17640 },
  { id: 'ag1', nom: 'Agent', cible: 'cherche les usages', depuis: Date.now() / 1000 }] });
const fiches = document.getElementById('fond-detail');
const texteFiches = fiches.textContent.replace(/\s+/g, ' ').trim();
dire(/commande en arrière-plan/.test(texteFiches) && /sous-agent délégué/.test(texteFiches),
     'la fiche dit ce qu elle est : ' + texteFiches);
dire(/elle écrit encore/.test(texteFiches) && /silencieuse depuis 4.9 h/.test(texteFiches),
     'et on distingue enfin la vivante de la morte');
dire(/class="signe muette"/.test(fiches.innerHTML)
     && (fiches.innerHTML.match(/class="signe muette"/g) || []).length === 1,
     'seule la silencieuse est marquée : c est elle qui demande un geste');
dire(!/undefined|null/.test(texteFiches),
     'la tâche sans preuve ne dit rien du tout : ' + texteFiches);
emettre({ genre: 'fond', taches: [] });
fondOuvert = false; fondRefuse = false; tachesFond = []; majActivite();

// ---- le panneau vit SOUS le dernier message, plus au-dessus de l historique -------------
// « Il s affiche tout en haut de la conversation, derriere l historique, alors que je veux
// le voir quand j arrive au plus recent. » Pose sous l en-tete, il etait en haut du
// DOCUMENT : hors de l ecran des qu on lisait autre chose que le debut de la conversation.
// Deplace apres le flux, il pousse le bas du document — et il faut donc l y suivre, sinon
// il s ouvre SOUS l ecran et on ne voit rien de ce qui vient d arriver.
titre('le panneau du fond s ouvre en bas, et la page l y suit');
const demarrer = (id) => emettre({ genre: 'fond', taches: [{ id, nom: 'Workflow',
  cible: 'Revue en six angles', depuis: Date.now() / 1000, agents: [] }] });
tachesFond = []; fondOuvert = false; majActivite();
document.body.scrollHeight = 4000; window.scrollTo(0, 0); suivre = true;
demarrer('w3');
dire(window.scrollY === 4000,
     'un workflow qui démarre ramène au bas, là où le panneau s ouvre (scrollY ' + window.scrollY + ')');
// Mais pas si je suis remonte dans l historique : me ramener de force au bas pendant que je
// relis est pire que de laisser le panneau hors de l ecran.
emettre({ genre: 'fond', taches: [] });
tachesFond = []; fondOuvert = false; majActivite();
window.scrollTo(0, 120); suivre = false;
demarrer('w4');
dire(window.scrollY === 120,
     'mais pas pendant que je relis l historique (scrollY ' + window.scrollY + ')');
suivre = true;
emettre({ genre: 'fond', taches: [] });
tachesFond = []; fondOuvert = false; majActivite();

// ---- la page se recale sur ce que le SERVEUR publie -------------------------------------
// Mesure du 7 decembre 2026 a 17 h : « 1 en arriere-plan » affiche depuis SEPT HEURES sur
// une conversation au repos. Rien ne tournait cote serveur. `tachesFond` est volontairement
// hors de la cloture de fin de tour — une tache de fond survit au tour, c'est tout son
// interet — donc elle ne se referme QUE sur la notification de fin. Workflow tue, agent
// interrompu, page rechargee au mauvais moment : cette notification n'arrive jamais, et
// « jamais » etait une duree possible.
//
// Le pouls porte maintenant deux comptes, toutes les 25 s. L'etat est juste, c'est
// l'affichage qui derive : on croit le serveur.
titre('ce que la page affiche en fond se recale sur le serveur');
tachesFond = []; agentsEnCours = []; agentsDeplies.clear(); fondOuvert = false;
emettre({ genre: 'fond', taches: [{ id: 'zombi', nom: 'Workflow', cible: 'revue en six angles',
  depuis: Date.now() / 1000 - 7 * 3600, agents: [] }] });
emettre({ genre: 'agents', liste: [{ id: 'ag9', nom: 'review:bugs', depuis: Date.now() / 1000 }] });
dire(/arrière-plan/.test(zoneActivite.innerHTML),
     'la pastille est la — c est l etat d ou partait le defaut');

// Un agent d AVANT cette version ne publie pas ces comptes. Ne rien savoir n est pas savoir
// que rien ne tourne : effacer ici effacerait la verite.
socket.onmessage({ data: JSON.stringify({ genre: '_pouls', pret: true }) });
dire(tachesFond.length === 1 && agentsEnCours.length === 1,
     'un pouls sans les comptes ne touche a rien : un vieil agent ne doit pas tout effacer');

socket.onmessage({ data: JSON.stringify({ genre: '_pouls', pret: true, fond: 1, delegues: 1 }) });
dire(tachesFond.length === 1 && agentsEnCours.length === 1,
     'un pouls qui confirme ne change rien non plus');

socket.onmessage({ data: JSON.stringify({ genre: '_pouls', pret: true, fond: 0, delegues: 0 }) });
dire(tachesFond.length === 0 && agentsEnCours.length === 0,
     'le serveur dit que rien ne tourne : la page le croit et vide sa liste');
dire(!/arrière-plan/.test(zoneActivite.innerHTML) &&
     document.getElementById('fond-detail').hidden === true,
     'la pastille et le panneau s eteignent — apres sept heures, c est tout ce qu on demande');

// Et seulement vers le BAS. Un pouls qui annonce deux taches n'a pas de quoi en fabriquer :
// la liste vient de l'evenement `fond`, qui porte les noms. Croire le serveur ici ferait
// apparaitre des lignes vides.
socket.onmessage({ data: JSON.stringify({ genre: '_pouls', pret: true, fond: 2, delegues: 3 }) });
dire(tachesFond.length === 0 && agentsEnCours.length === 0,
     'un pouls qui en annonce plus n invente rien : les noms viennent de l evenement');

// Le `_bonjour` porte les memes comptes, et c est lui qui compte apres une reconnexion :
// c est l instant ou la page a repose les etats du serveur et ou les deux se comparent.
tachesFond = [{ id: 'zombi', nom: 'Workflow', cible: 'revue', depuis: Date.now() / 1000 }];
agentsEnCours = []; fondOuvert = false; majActivite();
socket.onmessage({ data: JSON.stringify({ genre: '_bonjour', rejoue: 0, fond: 0, delegues: 0 }) });
dire(tachesFond.length === 0,
     'au retour sur la page, la liste repart de ce que le serveur dit, pas de ce qu on avait');
tachesFond = []; agentsEnCours = []; fondOuvert = false; majActivite();

// ---- et le cas qui restait : le serveur en a ferme DEUX sur trois ------------------------
// Le compte seul ne tranche que le tout-ou-rien. Entre « trois » et « zero », la page gardait
// ses trois lignes tant que l'evenement `fond` n'arrivait pas — et il n'arrive pas toujours :
// page en arriere-plan, liaison qui hoquete, trame tombee. On lisait alors le nom de deux
// taches finies depuis des heures, ce qui est exactement le mensonge qu'on vient d'eteindre
// un cran plus haut. Le pouls porte donc les CLES ouvertes, pas seulement leur nombre.
titre('le fond se referme tache par tache, sur les cles que le serveur publie');
const t0Fond = Date.now() / 1000;
tachesFond = []; agentsEnCours = []; agentsDeplies.clear(); fondOuvert = false;
emettre({ genre: 'fond', taches: [
  { id: 'a1', nom: 'Workflow', cible: 'revue en six angles', depuis: t0Fond - 3600, agents: [] },
  { id: 'a2', nom: 'Bash', cible: 'npm test', depuis: t0Fond - 1800, agents: [] },
  { id: 'a3', nom: 'Agent', cible: 'explorer', depuis: t0Fond - 60, agents: [] } ] });
dire(tachesFond.length === 3, 'trois taches affichees — c est l etat d ou part le defaut');

socket.onmessage({ data: JSON.stringify({ genre: '_pouls', pret: true, fond: 1,
                                          fond_cles: ['a2'] }) });
dire(tachesFond.length === 1 && tachesFond[0].id === 'a2',
     'les deux que le serveur ne tient plus disparaissent, celle qui tourne reste');

// Un agent d AVANT cette version envoie le compte sans les cles. Le compte dit « une » et la
// page en a une : rien a faire. Surtout pas deviner laquelle.
tachesFond = [{ id: 'b1', nom: 'Bash', cible: 'un', depuis: t0Fond },
              { id: 'b2', nom: 'Bash', cible: 'deux', depuis: t0Fond }];
socket.onmessage({ data: JSON.stringify({ genre: '_pouls', pret: true, fond: 1 }) });
dire(tachesFond.length === 2,
     'sans les cles, un compte plus bas ne ferme rien : on ne sait pas laquelle');

// Une fiche sans identifiant ne peut pas se retrouver dans la liste du serveur. La fermer
// serait fermer sur une ignorance — meme regle qu une fiche sans date cote agent.
tachesFond = [{ nom: 'Bash', cible: 'sans id', depuis: t0Fond },
              { id: 'c2', nom: 'Bash', cible: 'avec id', depuis: t0Fond }];
socket.onmessage({ data: JSON.stringify({ genre: '_pouls', pret: true, fond: 1,
                                          fond_cles: ['c2'] }) });
dire(tachesFond.length === 2,
     'une fiche sans identifiant reste : on ne ferme jamais sur une ignorance');

// Et le parcours entier, celui qu on vit : trois taches, le telephone passe en arriere-plan,
// le serveur ferme tout sauf une sans que l evenement arrive, on revient — la pastille doit
// dire « 1 », et le panneau nommer la bonne.
tachesFond = []; agentsEnCours = []; fondOuvert = false; majActivite();
emettre({ genre: 'fond', taches: [
  { id: 'd1', nom: 'Workflow', cible: 'revue', depuis: t0Fond - 7200, agents: [] },
  { id: 'd2', nom: 'Bash', cible: 'npm test', depuis: t0Fond - 7200, agents: [] },
  { id: 'd3', nom: 'Agent', cible: 'chiffrer la reprise', depuis: t0Fond - 30, agents: [] } ] });
// L'evenement `fond` ouvre le panneau de lui-meme quand la liste passe de vide a pleine :
// pas de bascule a la main ici, elle le REFERMERAIT.
socket.onmessage({ data: JSON.stringify({ genre: '_bonjour', rejoue: 0, fond: 1,
                                          fond_cles: ['d3'] }) });
dire(/1 en arrière-plan/.test(zoneActivite.innerHTML),
     'la pastille annonce une seule tache, pas les trois d avant la coupure');
dire(/chiffrer la reprise/.test(document.getElementById('fond-detail').innerHTML) &&
     !/npm test/.test(document.getElementById('fond-detail').innerHTML),
     'le panneau nomme celle qui tourne encore, et plus celles qui sont finies');
tachesFond = []; agentsEnCours = []; fondOuvert = false; majActivite();

// ---- les delegues : qui travaille, et sur quoi -----------------------------------------
// Le SDK remonte les appels d outils d un sous-agent avec `parent_tool_use_id`, et la page
// n en faisait rien : une ligne « Agent · explorer les tests » puis le silence, pendant que
// le travail du delegue s affichait comme celui du tour principal.
titre('agents délégués : un par ligne, ce qu il fait, et le chemin au toucher');
encours.clear();
agentsEnCours = []; agentsDeplies.clear(); tachesFond = []; fondOuvert = false;
const maintenant = Date.now() / 1000;
emettre({ genre: 'agents', liste: [
  { id: 'ag1', nom: 'Lire les tests', sorte: 'Explore', depuis: maintenant - 130,
    combien: 2, fait: 'lu test_fond.py', fond: false,
    actions: ['lu test_tableau.py', 'lu test_fond.py'] },
  { id: 'ag2', nom: 'Chiffrer la reprise', sorte: 'Plan', depuis: maintenant - 20,
    combien: 1, fait: 'lancé Compter les lignes', fond: true,
    actions: ['lancé Compter les lignes'] } ] });
const pastilleAg = zoneActivite.innerHTML.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
dire(/2 agents/.test(pastilleAg), 'la pastille dit combien d agents tournent : ' + pastilleAg);
const panneauAg = document.getElementById('fond-detail');
dire(panneauAg.hidden === true, 'le panneau reste fermé tant qu on ne touche pas');
basculerFond();
const texteAg = panneauAg.textContent.replace(/\s+/g, ' ').trim();
dire(/Lire les tests/.test(texteAg) && /Chiffrer la reprise/.test(texteAg),
     'ouvert, il nomme chaque agent : ' + texteAg);
dire(/lu test_fond.py/.test(texteAg) && /lancé Compter les lignes/.test(texteAg),
     'et dit ce que chacun fait à cette seconde');
dire(/depuis 2 min/.test(texteAg) && /2 actions/.test(texteAg),
     'avec son âge et son nombre d actions — « quand il tourne », sans descendre dans le flux');
dire(/en fond/.test(texteAg), 'celui qui continue après le tour le dit');
dire(!/test_tableau.py/.test(texteAg),
     'le chemin reste replié : six agents dépliés rempliraient l écran et on ne lirait plus rien');

basculerAgent('ag1');
const deplie = panneauAg.textContent.replace(/\s+/g, ' ').trim();
dire(/test_tableau.py/.test(deplie), 'un toucher sur la ligne déplie son chemin : ' + deplie);
dire(deplie.indexOf('lu test_fond.py') < deplie.indexOf('lu test_tableau.py'),
     'du plus récent au plus ancien : ce qu il fait maintenant est en haut');
dire(/data-agent="ag1"/.test(panneauAg.innerHTML) && /data-agent="ag2"/.test(panneauAg.innerHTML),
     'chaque ligne porte son identifiant, donc chacune se déplie séparément');

emettre({ genre: 'agents', liste: [
  { id: 'ag2', nom: 'Chiffrer la reprise', sorte: 'Plan', depuis: maintenant - 20,
    combien: 1, fait: 'lancé Compter les lignes', fond: true, actions: [] } ] });
dire(!/Lire les tests/.test(panneauAg.textContent) && /1 agent\b/.test(zoneActivite.innerHTML),
     'celui qui a fini s efface, celui qui travaille reste');
dire(agentsDeplies.has('ag1') === false,
     'et son dépliage est oublié avec lui : un même identifiant réutilisé ne rouvre pas un panneau au hasard');

emettre({ genre: 'agents', liste: [] });
dire(panneauAg.hidden === true && !/agent/.test(zoneActivite.innerHTML),
     'plus personne ne travaille : la pastille et le panneau partent ensemble');

// La marque dans le flux : sans elle, l action du delegue est identique a celle du tour
// principal, et on lit le travail de l agent comme si Claude le faisait lui-meme.
flux.children.length = 0; dernier = null;
ajouter({ n: 7311, genre: 'outil', nom: 'Read', cible: 'worker.py', h: '12:00:00' });
const ligneSeule = flux.children[flux.children.length - 1];
ajouter({ n: 7312, genre: 'outil', nom: 'Read', cible: 'tableau.py', h: '12:00:01',
          parent: 'ag1' });
const ligneDeleguee = flux.children[flux.children.length - 1];
dire(!/delegue/.test(ligneSeule.className) && /delegue/.test(ligneDeleguee.className),
     'une action déléguée se distingue dans le flux : ' + ligneDeleguee.className);
agentsEnCours = []; agentsDeplies.clear(); fondOuvert = false; majActivite();

// ---- ce que Claude fait, rangé par tâche ----------------------------------------------------
// « Il y a marqué outils, il y a des trucs illisibles et trois petits points, donc je vois
// même pas la tâche en entier » (27 décembre 2026). Mesuré sur 30 conversations : 232 actions
// sur 242 s'appelaient « Bash », et 78 % des lignes étaient coupées sur un téléphone.
async function testerRecit() {
  const propre = () => {
    toutClore('fin du cas'); flux.children.length = 0; dernier = null; ligneEcrit = null;
    enSuspens = null; lesActions.clear(); blocsDelegues.clear(); blocOuvert = null;
    titreTache = ''; actionsTour = 0; agentsEnCours = []; tachesFond = []; suivre = true;
  };
  let t = 1000;
  const agir = (id, dit, sorte, plus) => emettre(Object.assign(
    { genre: 'outil', nom: 'Bash', cible: 'cd voix', id, dit, sorte, t: t += 1 }, plus || {}));
  const rendre = (id, plus) => emettre(Object.assign(
    { genre: 'resultat', id, texte: 'sortie de ' + id, t: t += 4 }, plus || {}));
  const blocs = () => flux.children.filter(l => / bloc\b/.test(l.className));
  const lire = el => el.textContent.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ')
    .replace(/ ([,)])/g, '$1').trim();
  const tete = b => lire(b.querySelectorAll('.bloc-tete')[0]);
  const lignes = b => b.querySelectorAll('.bloc-action');
  const vues = b => lignes(b).filter(l => !l.hidden).map(l => lire(l.querySelectorAll('.bloc-phrase')[0]));

  const resu = actifs.has('resultat');
  actifs.delete('resultat');
  titre('ce que Claude fait : une tâche, ses actions, leur nombre');
  propre();
  emettre({ genre: 'travail', actif: true });
  emettre({ genre: 'toi', texte: 'corrige la file' });
  emettre({ genre: 'texte', texte: 'Je regarde **comment** la file est rendue.' });
  const LONGUE = 'Relit le chemin complet d’un message mis à la suite, de l’envoi jusqu’à son '
    + 'départ, pour voir à quel endroit il se perd quand la liaison est coupée';
  agir('r1', LONGUE, 'lecture', { fichiers: ['tableau.py'], langues: ['Python', 'HTML'],
                                  args: { command: 'sed -n 1,40p tableau.py', description: LONGUE } });
  const b1 = blocs()[0];
  dire(blocs().length === 1 && vues(b1)[0] === LONGUE,
       'la phrase est entière, sans trois petits points : ' + vues(b1)[0].slice(-40));
  dire(!/Bash|outil/.test(lire(b1).replace('actions', '')),
       'et ni « Bash » ni « outil » ne s’affichent : ' + lire(b1).slice(0, 60));
  dire(b1.querySelectorAll('.bloc-tete')[0].hidden, 'une action seule n’a pas besoin d’un bilan');
  dire(titreTache === 'Je regarde comment la file est rendue',
       'la tâche en cours porte ce que Claude vient d’annoncer : ' + titreTache);
  rendre('r1');
  agir('r2', 'Cherche où la file est rejouée', 'recherche'); rendre('r2');
  agir('r3', 'Compare avec la version précédente', 'commande'); rendre('r3', { echec: true });
  emettre({ genre: 'pensee', texte: 'hmm', suite: true });
  agir('r4', 'Lit worker.py', 'lecture', { fichiers: ['worker.py'], langues: ['Python'] });
  dire(blocs().length === 1, 'une réflexion au milieu ne coupe pas la tâche en deux');
  dire(flux.children[flux.children.length - 1] === b1,
       'et ce qui se fait maintenant reste en bas de l’écran');
  dire(/^4 actions · 2 lectures, 1 recherche, 1 commande · 1 échec/.test(tete(b1)),
       'le nombre d’actions de la tâche, et leur nature : ' + tete(b1));
  dire(/Fichiers consultés : tableau\.py, worker\.py \(Python, HTML\)/.test(tete(b1)),
       'sur quels fichiers, et dans quel langage');
  dire(vues(b1).length === 3 && vues(b1)[2] === 'Lit worker.py',
       'pendant le travail, on voit les trois dernières : ' + vues(b1).length);
  emettre({ genre: 'jetons', contexte: 84000, sortie: 3200, echanges: 6, recu: true });
  dire(/^travaille · /.test(mesure.textContent) && zoneMot.hidden,
       'le bandeau dit qu’il travaille, et le mot décoratif se tait : ' + mesure.textContent);

  // La tâche suivante.
  rendre('r4');
  emettre({ genre: 'texte', texte: 'La cause est trouvée. Je corrige et j’ajoute un test.' });
  dire(vues(b1).length === 0 && !b1.querySelectorAll('.bloc-tete')[0].hidden,
       'la tâche finie se résume à son bilan');
  agir('r5', 'Modifie tableau.py', 'modification', { fichiers: ['tableau.py'], langues: ['Python'] });
  agir('r6', 'Lit worker.py', 'lecture', { fichiers: ['worker.py'], langues: ['Python'] });
  const b2 = blocs()[1];
  dire(blocs().length === 2 && /^2 actions/.test(tete(b2)),
       'la tâche suivante repart de zéro : ' + tete(b2));
  dire(/Fichier modifié : tableau\.py \(Python\)$/.test(tete(b2)),
       'un fichier touché passe avant ceux qu’on a seulement lus');
  dire(titreTache === 'La cause est trouvée', 'et la tâche en cours a changé de nom : ' + titreTache);

  // Remonté dans le fil, on doit encore savoir sur quoi il travaille.
  const enTache = document.getElementById('cogite-tache');
  majTache();
  dire(enTache.hidden, 'en bas du fil, le bandeau ne redit pas ce qui est juste au-dessus');
  suivre = false; majTache();
  dire(enTache.hidden, 'remonté pour lire, il ne couvre pas la conversation');
  zoneCogite.onclick();
  dire(!enTache.hidden && /La cause est trouvée/.test(enTache.innerHTML)
       && /2ᵉ action : Lit worker\.py/.test(enTache.innerHTML),
       'un toucher sur la pastille dit la tâche et l’action : ' + lire(enTache));
  suivre = true; majTache();
  suivre = false; majTache();
  dire(enTache.hidden, 'revenu en bas puis remonté, il s’est replié');
  suivre = true; majTache();

  titre('ce que Claude fait : revenir voir après coup');
  const teteB1 = b1.querySelectorAll('.bloc-tete')[0];
  teteB1.onclick();
  dire(vues(b1).length === 4, 'un toucher sur le bilan rouvre toutes les actions de la tâche');
  const l1 = lignes(b1)[0], bouton = l1.children[0];
  const detail = l1.querySelectorAll('.bloc-detail')[0];
  dire(detail.hidden, 'le détail technique reste rangé tant qu’on ne le demande pas');
  bouton.onclick();
  dire(!detail.hidden && /sed -n 1,40p tableau\.py/.test(detail.innerHTML)
       && /sortie de r1/.test(detail.innerHTML) && /4 s/.test(detail.innerHTML),
       'toucher une action montre ce qui a été lancé, le résultat et la durée');
  bouton.onclick(); teteB1.onclick();
  dire(vues(b1).length === 0, 'et tout se referme');
  dire(!flux.children.some(l => /g-resultat/.test(l.className)),
       'aucun résultat ne traîne sur une ligne à lui');
  actifs.add('resultat'); appliquerFiltres(); teteB1.onclick();
  dire(!detail.hidden && /sortie de r1/.test(detail.innerHTML) && !/sed -n/.test(detail.innerHTML),
       'la case « résultat » montre chaque sortie sous son action');
  actifs.delete('resultat'); appliquerFiltres(); teteB1.onclick();
  dire(detail.hidden, 'et la décocher les range');

  // Le détail qu'on lit ne se referme pas parce que Claude avance.
  lignes(b2)[0].children[0].onclick();
  agir('r7', 'Lance les tests', 'test'); agir('r8', 'Relit le résultat', 'lecture');
  rendre('r5'); rendre('r6'); rendre('r7'); rendre('r8');
  emettre({ genre: 'texte', texte: 'Corrigé, 12 vertes.' });
  emettre({ genre: 'tour', actions: 8 }); emettre({ genre: 'travail', actif: false });
  dire(!lignes(b2)[0].querySelectorAll('.bloc-detail')[0].hidden && !lignes(b2)[0].hidden,
       'la tâche finit pendant qu’on lit un détail : il reste ouvert');
  dire(blocs().length === 2 && restants() === '[]', 'le tour fini, plus rien ne tourne');
  const conclusion = flux.children.filter(l => /g-texte/.test(l.className)).pop();
  dire(!conclusion.classList.contains('etape'), 'et la conclusion reste une réponse, pas une étape');

  titre('ce que Claude fait : les agents, sous l’action qui les a lancés');
  propre();
  emettre({ genre: 'travail', actif: true });
  agir('a1', 'Confie à un agent : relire les tests', 'délégation', { fond: true });
  emettre({ genre: 'agents', liste: [{ id: 'a1', nom: 'relire les tests', actions: [] }] });
  rendre('a1');
  agir('s1', 'Lit test_file.py', 'lecture', { parent: 'a1' });
  for (let i = 2; i < 7; i++) { agir('a' + i, 'Action ' + i, 'commande'); rendre('a' + i); }
  const b3 = blocs()[0], agent = lignes(b3)[0].querySelectorAll('.bloc')[0];
  dire(blocs().length === 1 && /^6 actions/.test(tete(b3)),
       'un agent en fond ne coupe pas la tâche, et ses actions ne gonflent pas son compte : ' + tete(b3));
  dire(/delegue/.test(agent.className) && /Ce que fait l'agent\s*1 action/.test(tete(agent)),
       'son travail se lit sous l’action qui l’a lancé : ' + tete(agent));
  dire(!lignes(b3)[0].hidden, 'tant qu’il travaille, il reste visible');
  actifs.delete('outil'); appliquerFiltres(); agir('s2', 'Lit autre.py', 'lecture', { parent: 'a1' });
  actifs.add('outil'); appliquerFiltres();
  dire(agent.style.display === '', 'et la case « actions » ne le perd pas en route');
  rendre('s1'); rendre('s2');
  emettre({ genre: 'agents', liste: [] });
  dire(lignes(b3)[0].hidden, 'il a fini : il se range avec le reste');

  titre('ce que Claude fait : une conversation rouverte dit la même chose');
  propre();
  const passe = [
    { genre: 'toi', texte: 'une vieille demande' },
    { genre: 'texte', texte: 'Je cherche la cause.' },
    ...[1, 2, 3, 4].map(i => ({ genre: 'outil', nom: 'Read', cible: 'f' + i, id: 'p' + i,
      dit: 'Lit f' + i + '.py', sorte: 'lecture', fichiers: ['f' + i + '.py'], langues: ['Python'] })),
    ...[1, 2, 3, 4].map(i => ({ genre: 'resultat', id: 'p' + i, texte: 'ok' })),
    { genre: 'texte', texte: 'Voilà la cause.' },
  ].map(ev => Object.assign({ passe: true, h: '10:00:00' }, ev));
  passe.forEach(ajouter);
  dire(blocs().length === 1 && /^4 actions · 4 lectures/.test(tete(blocs()[0]))
       && vues(blocs()[0]).length === 0, 'le bilan de la tâche, replié : ' + tete(blocs()[0]));
  dire(actionsTour === 0 && restants() === '[]', 'sans rien allumer ni compter dans le tour en cours');

  titre('ce que Claude fait : ce qui n’est pas prévu ne casse rien');
  propre();
  emettre({ genre: 'outil', nom: 'Read', cible: 'config.py', id: 'v1' });
  dire(vues(blocs()[0])[0] === 'Read config.py',
       'un agent lancé avant cette version garde des lignes lisibles : ' + vues(blocs()[0])[0]);
  emettre({ genre: 'outil', id: 'v2' });
  dire(vues(blocs()[0])[1] === 'Action', 'une action sans nom ne s’affiche pas vide');
  emettre({ genre: 'resultat', id: 'inconnue', texte: 'orphelin' });
  dire(flux.children.some(l => /g-resultat/.test(l.className)),
       'un résultat sans son action n’est pas perdu');
  agir('v3', 'Écrit <img src=x onerror=alert(1)>', 'commande',
       { args: { command: '<script>alert(1)</script>' }, fichiers: ['<b>.py'], sorte: 'modification' });
  const bv = blocs()[blocs().length - 1];
  lignes(bv).pop().children[0].onclick();
  dire(!/<script>|<b>\.py/.test(bv.querySelectorAll('.bloc-tete')[0].innerHTML
       + lignes(bv).pop().querySelectorAll('.bloc-detail')[0].innerHTML),
       'une commande qui contient des balises s’affiche, elle ne s’exécute pas');
  rendre('v3', { texte: 'x'.repeat(50000) });
  dire(lignes(bv).pop().querySelectorAll('.bloc-detail')[0].innerHTML.length < 9000
       && /caractères de plus/.test(lignes(bv).pop().querySelectorAll('.bloc-detail')[0].innerHTML),
       'une sortie énorme est bornée, et on le dit');
  dire(premierePhrase('') === '' && premierePhrase('```\n') === '' && premierePhrase(null) === '',
       'un texte vide ne donne pas de titre');
  dire(dureeEnClair(75) === '1 min 15 s' && dureeEnClair(3700) === '1 h 1 min', 'les durées se lisent');
  propre();
  if (resu) actifs.add('resultat');
}

setTimeout(() => {
  titre('sonde sans reponse, et message renvoye');

  // 1. Sonde restee sans reponse : la liaison est morte, on rebranche.
  const SONDE_REELLE = DELAI_SONDE;
  DELAI_SONDE = 1;
  dernierPouls = Date.now();
  const avantMuette = sockets.length;
  sonder('verification');
  setTimeout(() => {
    // Rendre sa vraie valeur TOUT DE SUITE. Elle est globale, et les cas qui suivent sondent
    // eux aussi — a 1 ms toute sonde echoue, et ils testeraient une page en reconnexion
    // perpetuelle au lieu de ce qu ils annoncent.
    DELAI_SONDE = SONDE_REELLE;
    dire(sockets.length === avantMuette + 1,
         'une sonde restee sans reponse fait rebrancher (' + sockets.length + ' sockets)');
    dire(/n a pas repondu|répondu/.test(etatEl.title || ''),
         'et la page dit que la verification a echoue : ' + etatEl.title);
    ouvrirSock();

    // 2. Un message tape avant la veille, jamais arrive : le rejeu ne le rend pas, donc il
    //    est renvoye — et une seule fois.
    champ.value = 'lance les tests';
    composer.onsubmit({ preventDefault() {} });
    fermerSock(1006);
    sockets.length = 0; envoyes.length = 0;
    brancher(); ouvrirSock();
    socket.onmessage({ data: JSON.stringify({ genre: '_bonjour', rejoue: 3, pret: true }) });
    const renvois = envoyes.filter(o => o.cmd === 'texte' && o.texte === 'lance les tests');
    dire(renvois.length === 1,
         'un message jamais arrive est renvoye apres le rejeu (' + renvois.length + ')');
    const noteRenvoi = document.getElementById('note-barre');
    dire(/renvoyé/.test(noteRenvoi.textContent || ''),
         'et on le dit plutot que de le refaire en douce : ' + noteRenvoi.textContent);

    // 2 bis. Le defaut qui a motive tout ça : l'echo « toi » n'arrive qu'au moment ou
    //    l'agent CONSOMME le message. Pendant un tour long il ne vient pas, et chaque
    //    reconnexion reposait le meme message — cinq fois la meme phrase. L'accuse de
    //    RECEPTION, lui, revient dans la seconde et repond a la bonne question.
    const jetonRenvoi = envoyes.filter(o => o.cmd === 'texte').slice(-1)[0];
    dire(!!(jetonRenvoi && jetonRenvoi.jeton),
         'un message porte un jeton : le serveur peut dire « je l ai deja »');
    socket.onmessage({ data: JSON.stringify({ genre: '_recu', jeton: jetonRenvoi.jeton }) });
    dire(!enVol.some(m => m.jeton === jetonRenvoi.jeton),
         'l accuse de reception le retire de la file, sans attendre que Claude le traite');
    envoyes.length = 0;
    fermerSock(1006);
    brancher(); ouvrirSock();
    socket.onmessage({ data: JSON.stringify({ genre: '_bonjour', rejoue: 5, pret: true }) });
    dire(!envoyes.some(o => o.cmd === 'texte' && o.texte === 'lance les tests'),
         'et une reconnexion ne le reposte plus — c est la boucle qui envoyait cinq fois');

    // Un message accuse par RIEN reste en vol, et repart sous le MEME jeton : le serveur
    // reconnaitra un doublon au lieu d en creer un.
    envoyes.length = 0;
    champ.value = 'troisieme message';
    composer.onsubmit({ preventDefault() {} });
    const jetonTrois = envoyes.filter(o => o.cmd === 'texte').slice(-1)[0].jeton;
    fermerSock(1006);
    envoyes.length = 0;
    brancher(); ouvrirSock();
    socket.onmessage({ data: JSON.stringify({ genre: '_bonjour', rejoue: 6, pret: true }) });
    const renvoye = envoyes.find(o => o.cmd === 'texte' && o.texte === 'troisieme message');
    dire(!!renvoye && renvoye.jeton === jetonTrois,
         'un message jamais accuse repart sous le meme jeton, donc sans jamais faire de double');
    socket.onmessage({ data: JSON.stringify({ genre: '_recu', jeton: jetonTrois }) });

    // 3. Celui dont l'echo est revenu pendant le rejeu ne doit PAS repartir : ce serait le
    //    poster deux fois, ce qui est pire que de le perdre.
    champ.value = 'deuxieme message';
    composer.onsubmit({ preventDefault() {} });
    fermerSock(1006);
    sockets.length = 0; envoyes.length = 0;
    brancher(); ouvrirSock();
    emettre({ genre: 'toi', texte: 'deuxieme message' });     // l'echo, retrouve dans le rejeu
    socket.onmessage({ data: JSON.stringify({ genre: '_bonjour', rejoue: 4, pret: true }) });
    dire(!envoyes.some(o => o.cmd === 'texte' && o.texte === 'deuxieme message'),
         'un message dont l echo revient dans le rejeu n est PAS reposte');


// ---- le bandeau de lecture : pause, reprise, retour au debut ------------------------------
// On lance une lecture d une minute, et il faut pouvoir l arreter net sans la perdre : le
// telephone sonne, quelqu un parle. Avant, la seule issue etait « couper », donc tout
// reecouter depuis le debut — autant dire ne pas reecouter.
async function testerBandeauLecture() {
  const tick = () => new Promise(r => setTimeout(r, 0));
  // Des microtaches, et surtout PAS un tick : la doublure audio fait finir le son au
  // premier tour de boucle. Pour verifier une pause, il faut appuyer pendant que ca joue.
  const microtaches = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };
  titre('bandeau de lecture : mettre en pause, reprendre, revenir au debut');

  couperLectureLocale(); noteBarre(null);
  const barre = document.getElementById('lecture-barre');
  const bPause = document.getElementById('lec-pause');
  const bDebut = document.getElementById('lec-debut');
  const bCouper = document.getElementById('lec-couper');
  const jauge = document.getElementById('lecture-jauge');
  dire(!!barre && barre.hidden, 'rien ne se lit : le bandeau ne mange aucune place');

  recevoir({ genre: '_histoire', evenements: [
    // Trois phrases au moins : le rail se gradue en phrases quand la duree est inconnue,
    // et naviguer entre deux n a rien a prouver. Elles viennent de CETTE ligne et d elle
    // seule — un tour n a qu une reponse, et le bouton lit la ligne ou il se trouve.
    { genre: 'texte', texte: 'Premiere phrase du debrief. Deuxieme phrase, plus longue, qui tient la lecture. Et une troisieme, pour avoir de quoi naviguer.',
      n: 99500, h: '09:00', passe: true },
  ] });
  const ligne = dernier;
  const ecouter = ligne.zoneEcoute.children[0];

  // --- la lecture par Azure : un vrai son, donc une vraie pause ---------------------------
  joues.length = 0; requetes.length = 0; azureMarche = true;
  ecouter.onclick();
  await microtaches();
  dire(!barre.hidden, 'des qu une lecture part, le bandeau se pose par-dessus le flux');
  // Les boutons ne portent plus de mot : a cinq cibles sur une rangee de telephone, un
  // libelle par bouton les rend tous illisibles. C est donc l infobulle qui doit dire le
  // geste — et sans elle, un bouton a icone seule n existe pas pour un lecteur d ecran.
  dire(!bPause.hidden && /pause/.test(bPause.title),
       'avec un bouton pause en evidence : ' + bPause.title);
  dire(bPause.getAttribute('aria-label') === bPause.title,
       'et il se nomme pour qui ne voit pas l icone');
  dire(bDebut.hidden,
       'pas de « au debut » ici : le rail y va d un geste, et il vise mieux que zero');
  dire(!bCouper.hidden, 'et un bouton pour couper, toujours la');
  dire(/id="lec-couper"[^>]*title="[^"]*arr/.test(__html.replace(/\s+/g, ' ')),
       'qui se nomme pour le doigt qui hesite et pour le lecteur d ecran');
  dire(lecteur.paused === false, 'et le son joue pour de bon');

  lecteur.currentTime = 5;
  if (lecteur.ontimeupdate) lecteur.ontimeupdate();
  const trait = jauge.querySelector('u');
  const ou = n => parseFloat(String(n.style.transform).replace('translateX(', ''));
  const poignee = jauge.querySelector('b');
  const temps = document.getElementById('lecture-temps');
  dire(!jauge.hidden && ou(trait) > 40 && ou(trait) < 45,
       'la jauge dit ou on en est : ' + trait.style.transform);
  dire(ou(poignee) === ou(trait),
       'et la poignee est posee dessus, la ou le doigt doit la trouver');
  // Un pourcentage ne dit rien : « il reste combien » est la question qu on se pose quand on
  // ecoute, et c est aussi elle qui dit ce que les fleches vont faire.
  dire(/0:05/.test(temps.innerHTML) && /0:12/.test(temps.innerHTML),
       'et le temps est ecrit en clair : ' + temps.innerHTML);

  bPause.onclick();
  dire(lecteur.paused === true, 'appuyer sur pause suspend VRAIMENT le son');
  dire(bPause.classList.contains('reprendre') && /reprendre/.test(bPause.title),
       'et le meme bouton propose de reprendre : ' + bPause.title);
  await tick(); await tick();
  dire(!barre.hidden && lectureLocale,
       'une lecture en pause ne se termine pas toute seule : le bandeau reste la');

  bPause.onclick();
  dire(lecteur.paused === false, 'rappuyer relance le son');
  dire(lecteur.currentTime === 5, 'la ou on s etait arrete, et pas au debut');
  dire(!bPause.classList.contains('reprendre') && /mettre la lecture en pause/.test(bPause.title),
       'le bouton redevient « pause »');

  // --- se deplacer DANS la reponse --------------------------------------------------------
  // Le geste qui manquait, et c est celui qu on fait le plus en ecoutant : un chiffre passe
  // trop vite, on veut le reentendre. Sans lui, la seule issue etait de tout reprendre au
  // debut — donc de ne pas reecouter du tout.
  const bRecul = document.getElementById('lec-recul');
  const bAvance = document.getElementById('lec-avance');
  dire(!bRecul.hidden && !bAvance.hidden, 'deux fleches encadrent la pause');
  dire(/10 secondes/.test(bRecul.title) && /10 secondes/.test(bAvance.title),
       'et elles annoncent leur cran : ' + bRecul.title + ' / ' + bAvance.title);
  lecteur.currentTime = 5;
  bAvance.onclick();
  dire(lecteur.currentTime > 11 && lecteur.currentTime < 12,
       'avancer saute dix secondes, sans depasser la fin : ' + lecteur.currentTime);
  // Se poser EXACTEMENT sur la fin declenche `ended` : « avancer » couperait la lecture au
  // lieu de la faire avancer, ce qui est le contraire du geste demande.
  dire(!barre.hidden && lectureLocale, 'et la lecture continue : avancer n est pas couper');
  bRecul.onclick();
  dire(lecteur.currentTime > 1 && lecteur.currentTime < 2,
       'reculer saute dix secondes en arriere : ' + lecteur.currentTime);
  lecteur.currentTime = 2;
  bRecul.onclick();
  dire(lecteur.currentTime === 0, 'et il ne passe jamais avant le debut');

  // Le rail se touche. Il faisait trois pixels de haut et n ecoutait rien : une decoration.
  jauge.getBoundingClientRect = () => ({ left: 0, right: 200, width: 200,
                                         top: 0, bottom: 24, height: 24, x: 0, y: 0 });
  jauge._declenche('pointerdown', { clientX: 100, pointerId: 1, preventDefault() {} });
  dire(lecteur.currentTime === 6,
       'taper au milieu du rail va au milieu de la reponse : ' + lecteur.currentTime);
  dire(jauge.classList.contains('tire'), 'et la poignee grossit sous le doigt');
  jauge._declenche('pointermove', { clientX: 150, pointerId: 1 });
  dire(lecteur.currentTime === 9, 'glisser suit le doigt : ' + lecteur.currentTime);
  // Hors du rail, et c est ce qui arrive a tous les coups sur un telephone : le doigt sort
  // par le haut. Sans bornes, la position partirait hors du son.
  jauge._declenche('pointermove', { clientX: 900, pointerId: 1 });
  dire(lecteur.currentTime === 12, 'glisser au-dela du bord s arrete a la fin');
  jauge._declenche('pointerup', { clientX: 900, pointerId: 1 });
  dire(!jauge.classList.contains('tire'), 'lacher rend la poignee a sa taille');
  // Un doigt pose gagne contre la lecture : sans ça chaque `timeupdate` ramenait la poignee
  // a la position reelle, sous le doigt, et viser devenait impossible.
  jauge._declenche('pointerdown', { clientX: 20, pointerId: 1, preventDefault() {} });
  lecteur.currentTime = 11;
  if (lecteur.ontimeupdate) lecteur.ontimeupdate();
  dire(ou(trait) < 20,
       'pendant la glissade, la lecture ne repeint pas le rail : ' + trait.style.transform);
  jauge._declenche('pointerup', { clientX: 20, pointerId: 1 });

  // Au clavier aussi : sans `role=slider` ni fleches, ce rail n existe pas pour qui ne
  // touche pas l ecran.
  lecteur.currentTime = 5;
  jauge._declenche('keydown', { key: 'ArrowRight', preventDefault() {} });
  dire(lecteur.currentTime > 11, 'la fleche droite avance comme le bouton');
  jauge._declenche('keydown', { key: 'Home', preventDefault() {} });
  dire(lecteur.currentTime === 0, 'et « Home » revient au debut');

  joues.length = 0; requetes.length = 0;
  bCouper.onclick();
  dire(barre.hidden && !lectureLocale, '« couper » arrete tout et rend la place a la page');
  dire(!lecteur.src,
       'et rend la session audio : sinon le micro ouvert ensuite n enregistrerait que du silence');

  // --- le piege iOS : une lecture EN PAUSE tient encore la session audio -------------------
  // C est le cas qui ne se voyait pas. L element est en pause, le son s est tu, tout a l air
  // termine — mais la categorie « lecture » est toujours posee, et la dictee qui suit rend
  // trente secondes de silence que seul le PC signale.
  joues.length = 0; azureMarche = true;
  ecouter.onclick();
  await microtaches();
  bPause.onclick();
  // Couper puis relancer aussitot, c est le geste meme du bandeau. La promesse de la
  // lecture coupee se resolvait en retard et annonçait « plus rien ne se lit » : le son de
  // la NOUVELLE jouait, et le bandeau venait de disparaitre.
  dire(!barre.hidden && lectureLocale,
       'couper puis relancer dans la foulee : la nouvelle lecture tient le bandeau');
  dire(lecteur.paused && !barre.hidden, 'une lecture mise en pause, et on decide de dicter');
  const microAvant = microAccorde;
  microAccorde = false;            // la demande est refusee : on ne teste que l ordre
  DELAI_SESSION_AUDIO = 0;
  await demarrerVocal();
  dire(!lecteur.src, 'dicter rend la session audio meme si la lecture etait en pause');
  dire(barre.hidden && !lectureLocale, 'et le bandeau s efface : on ne lit plus, on parle');
  microAccorde = microAvant; noteBarre(null);

  // --- la voix du navigateur : meme bandeau, memes gestes ---------------------------------
  azureMarche = false; dit.length = 0; synthEtat.length = 0;
  ecouter.onclick();
  await microtaches();
  dire(!barre.hidden, 'sans Azure, la voix du navigateur donne le meme bandeau');
  // Cette voix-la ne donne ni duree ni position : un rail en secondes mentirait. Mais le
  // texte est deja decoupe en phrases avant d etre dit, et une phrase est une position
  // honnete. Le rail s y gradue donc en phrases plutot que de disparaitre.
  const phrases = phrasesEnLecture.slice();
  const prononcees = () => dit.filter(t => t !== '[coupe]');
  dire(!jauge.hidden && temps.innerHTML === '<b>phrase 1</b> / ' + phrases.length,
       'le rail se gradue en PHRASES, puisqu il n y a pas de secondes : ' + temps.innerHTML);
  dire(phrases.length > 2, 'et il y a bien de quoi naviguer : ' + phrases.length + ' phrases');

  dit.length = 0;
  document.getElementById('lec-avance').onclick();
  await microtaches();
  dire(prononcees().join('|') === phrases.slice(1).join('|'),
       'la fleche saute a la phrase suivante, puis enchaine sans redire la precedente : '
       + prononcees().length + ' phrase(s) sur ' + phrases.length);
  dire(temps.innerHTML === '<b>phrase 2</b> / ' + phrases.length,
       'le compteur suit : ' + temps.innerHTML);
  dire(/phrase suivante/.test(document.getElementById('lec-avance').title),
       'l infobulle dit des PHRASES ici, pas des secondes : '
       + document.getElementById('lec-avance').title);

  dit.length = 0;
  document.getElementById('lec-recul').onclick();
  await microtaches();
  dire(prononcees().join('|') === phrases.join('|'),
       'et reculer reprend a la precedente, puis enchaine : '
       + prononcees().length + ' phrase(s) sur ' + phrases.length);
  // Ce qui a ete annule ne doit PAS annoncer la fin de la lecture : sans le garde de
  // generation, chaque saut rangeait le bandeau au milieu de la reponse.
  dire(!barre.hidden && lectureLocale, 'et le bandeau tient pendant qu on saute de phrase');
  dit.length = 0;
  document.getElementById('lec-recul').onclick();
  await microtaches();
  dire(temps.innerHTML === '<b>phrase 1</b> / ' + phrases.length,
       'reculer depuis la premiere y reste, au lieu de sortir du texte : ' + temps.innerHTML);
  bPause.onclick();
  dire(synthEtat[synthEtat.length - 1] === 'pause', 'pause suspend la synthese du navigateur');
  bPause.onclick();
  dire(synthEtat[synthEtat.length - 1] === 'reprise', 'et rappuyer la reprend');

  dit.length = 0;
  bDebut.onclick();
  dire(dit.some(t => /Premiere phrase/.test(t)), 'revenir au debut redit la premiere phrase');
  dire(!barre.hidden && lectureLocale,
       'et le bandeau NE disparait PAS sous le doigt — la lecture annulee n annonce pas la fin');
  couperLectureLocale();
  dire(barre.hidden, 'couper la synthese du navigateur range le bandeau aussi');
  azureMarche = true;

  // --- ecouter plus vite ------------------------------------------------------------------
  // Une reponse de deux minutes tient en une a deux fois la vitesse. Le geste doit etre un
  // toucher, et le reglage doit SURVIVRE : le reposer a chaque reponse serait pire que rien.
  joues.length = 0; requetes.length = 0; azureMarche = true;
  const bVitesse = document.getElementById('lec-vitesse');
  ecouter.onclick();
  await microtaches();
  dire(!bVitesse.hidden && /^1×$/.test(bVitesse.textContent),
       'la lecture part a vitesse normale, et le bouton le dit : ' + bVitesse.textContent);
  dire(lecteur.playbackRate === 1, 'et le son joue bien a 1');
  bVitesse.onclick();
  dire(lecteur.playbackRate === 1.25,
       'un toucher accelere le son EN COURS, sans le reprendre au debut : ' + lecteur.playbackRate);
  dire(/1,25×/.test(bVitesse.textContent), 'le bouton annonce la vitesse : ' + bVitesse.textContent);
  bVitesse.onclick(); bVitesse.onclick(); bVitesse.onclick();
  dire(lecteur.playbackRate === 2, 'les paliers montent jusqu a deux fois : ' + lecteur.playbackRate);
  dire(localStorage.getItem('vitesse-lecture') === '2',
       'et le reglage est garde : on ne le repose pas a chaque reponse');
  // Changer de `src` remet playbackRate a 1 sur plusieurs navigateurs : la DEUXIEME
  // reponse se lisait alors a vitesse normale sans que le bouton ait bouge.
  bCouper.onclick();
  ecouter.onclick();
  await microtaches();
  dire(lecteur.playbackRate === 2,
       'la lecture suivante repart a la vitesse choisie : ' + lecteur.playbackRate);
  bVitesse.onclick();
  dire(lecteur.playbackRate === 1, 'et le cycle revient a 1 apres le dernier palier');
  bCouper.onclick();

  // --- assis devant la machine : c est elle qui parle, on ne peut que l interrompre --------
  const hoteVrai = location.hostname;
  location.hostname = '127.0.0.1';
  if (typeof socket === 'object' && socket) socket.readyState = 1;
  lectureEnCours = 'p9'; majBoutonsLecture();
  dire(!barre.hidden, 'une lecture sur les haut-parleurs du PC montre le bandeau elle aussi');
  dire(bPause.hidden,
       'mais sans bouton pause : un flux deja parti ne se suspend pas, et un faux bouton mentirait');
  dire(jauge.hidden || document.getElementById('lecture-piste').hidden,
       'ni rail : on ne sait ni la duree ni la position d un son qui joue dans une autre piece');
  dire(!bDebut.hidden,
       'mais « au debut » revient, puisque c est tout ce qu on peut demander a cette lecture-la');
  envoyes.length = 0;
  bDebut.onclick();
  const rel = envoyes.find(o => o.cmd === 'relire');
  dire(rel && rel.id === 'p9', '« au debut » redemande CETTE lecture au PC : ' + JSON.stringify(rel));
  bCouper.onclick();
  dire(envoyes.some(o => o.cmd === 'couper_lecture'), 'et « couper » la coupe');
  lectureEnCours = null; majBoutonsLecture();
  dire(barre.hidden, 'la lecture finie, le bandeau rend la place sans qu on y touche');
  location.hostname = hoteVrai; majBoutonsLecture();
}

// ============================================================================================
// Repondre a une question en la TOUCHANT. Le geste exact du telephone : Claude propose, on
// appuie, la phrase part. Ce qui se passait avant : il fallait retaper l'intitule d'une
// option au clavier, sans savoir ce que la page en ferait.
async function testerQuestionnaire() {
  titre('questions a choix : on repond du pouce, pas du clavier');

  const panneau = document.getElementById('questionnaire');
  const libelle = document.getElementById('q-libelle');
  const entete = document.getElementById('q-entete');
  const rang = document.getElementById('q-rang');
  const zone = document.getElementById('q-options');
  const bAutre = document.getElementById('q-autre');
  const bValider = document.getElementById('q-valider');
  const bRouvrir = document.getElementById('q-rouvrir');

  fermerQuestionnaire();
  dire(!!panneau && panneau.hidden, 'aucune question en vol : le panneau ne couvre rien');

  const UNE = {
    genre: 'attente_reponse', actif: true, id: 'qA', n: 99700, texte: 'On garde quoi ?',
    questions: [{ question: 'On garde quel fichier ?', entete: 'Fichier', multi: false,
                  options: [{ titre: 'Remplacer', detail: 'le fichier actuel disparait' },
                            { titre: 'Nouveau fichier', detail: 'les deux restent' }] }],
  };

  socket = new WebSocket(); socket.readyState = 1; envoyes.length = 0;
  recevoir(UNE);
  dire(!panneau.hidden, 'une question qui attend ouvre le panneau, sans qu on le demande');
  dire(libelle.textContent === 'On garde quel fichier ?', 'la question est lisible en clair');
  dire(entete.textContent === 'Fichier', 'avec son en-tete : ' + entete.textContent);
  dire(rang.textContent === '', 'une seule question : pas de « 1 / 1 », qui ne dirait rien');
  dire(zone.children.length === 2, 'une cible par option, et pas une de plus');
  const premier = zone.children[0];
  dire(/Remplacer/.test(premier.textContent),
       'chaque cible porte son intitule : ' + premier.textContent);
  // La description etait JETEE par l'agent. C'est pourtant elle qui porte le compromis :
  // sans elle on choisit entre deux etiquettes sans savoir ce qu'elles engagent.
  dire(/le fichier actuel disparait/.test(premier.textContent),
       'et ce qu elle engage, sous l intitule');

  // --- toucher une option repond, et la phrase part comme un message tape -----------------
  zone.children[1].onclick();
  const parti = envoyes.find(o => o.cmd === 'texte');
  dire(parti && parti.texte === 'Nouveau fichier',
       'toucher une option envoie SON intitule, tel quel : ' + JSON.stringify(parti && parti.texte));
  dire(panneau.hidden, 'et le panneau se range : la question est repondue');
  dire(champ.value === '', 'la barre de saisie est rendue propre derriere');

  // --- plusieurs reponses possibles : un toucher coche, il faut valider --------------------
  const MULTI = {
    genre: 'attente_reponse', actif: true, id: 'qB', n: 99701, texte: 'Quelles suites ?',
    questions: [{ question: 'Qu est-ce qu on branche ?', entete: 'Suites', multi: true,
                  options: [{ titre: 'les unitaires' }, { titre: 'les fonctionnels' },
                            { titre: 'les lentes' }] }],
  };
  envoyes.length = 0;
  recevoir(MULTI);
  zone.children[0].onclick();
  dire(envoyes.every(o => o.cmd !== 'texte'),
       'un premier toucher ne ferme PAS un choix qui en acceptait trois');
  dire(/les unitaires/.test(zone.children[0].textContent) && zone.children[0].className.indexOf('coche') >= 0,
       'il coche, et ca se voit : ' + zone.children[0].className);
  zone.children[1].onclick();
  zone.children[1].onclick();
  dire(zone.children[1].className.indexOf('coche') < 0, 'retoucher une option la decoche');
  zone.children[2].onclick();
  dire(!bValider.hidden && /2/.test(bValider.textContent),
       'le bouton valider dit combien sont retenues : ' + bValider.textContent);
  bValider.onclick();
  const multi = envoyes.find(o => o.cmd === 'texte');
  dire(multi && multi.texte === 'les unitaires, les lentes',
       'valider envoie les choix retenus, dans l ordre ou on les a touches : '
       + JSON.stringify(multi && multi.texte));

  // --- quatre questions d un coup : on les enchaine avant d envoyer quoi que ce soit -------
  const DEUX = {
    genre: 'attente_reponse', actif: true, id: 'qC', n: 99702, texte: 'deux choses',
    questions: [
      { question: 'Quel moteur ?', entete: 'Moteur', options: [{ titre: 'Azure' }, { titre: 'local' }] },
      { question: 'On pousse ?', entete: 'Push', options: [{ titre: 'oui' }, { titre: 'plus tard' }] },
    ],
  };
  envoyes.length = 0;
  recevoir(DEUX);
  dire(rang.textContent === '1 / 2', 'a plusieurs, on sait ou on en est : ' + rang.textContent);
  zone.children[0].onclick();
  dire(envoyes.every(o => o.cmd !== 'texte'),
       'repondre a la premiere n envoie rien : Claude redemanderait le reste');
  dire(rang.textContent === '2 / 2' && libelle.textContent === 'On pousse ?',
       'le panneau passe a la suivante');
  zone.children[1].onclick();
  const deux = envoyes.find(o => o.cmd === 'texte');
  dire(deux && deux.texte === 'Moteur : Azure\nPush : plus tard',
       'et les deux reponses partent ensemble, chacune sous son en-tete : '
       + JSON.stringify(deux && deux.texte));

  // --- « autre reponse » : on ecrit a cote de la liste, sans perdre la liste ---------------
  envoyes.length = 0;
  recevoir(Object.assign({}, UNE, { n: 99710 }));
  bAutre.onclick();
  dire(panneau.hidden === false && !bRouvrir.hidden && zone.hidden,
       'le panneau se replie pour laisser ecrire, et garde le chemin du retour');
  dire(envoyes.every(o => o.cmd !== 'texte'),
       'rien n est envoye : « autre » n est pas une reponse, c est une intention');
  bRouvrir.onclick();
  dire(!zone.hidden && zone.children.length === 2, 'et les propositions reviennent intactes');

  // --- la question survit a une reconnexion, sans perdre ce qui est deja coche -------------
  recevoir(Object.assign({}, MULTI, { n: 99711 }));
  zone.children[0].onclick();
  // L etat est republie tel quel a chaque reconnexion, et un telephone qu on met dans sa
  // poche en recoit plusieurs : la republication passe donc par ouvrirQuestionnaire, pas
  // par le filtre de doublons du flux.
  ouvrirQuestionnaire(MULTI);
  dire(!panneau.hidden && zone.children[0].className.indexOf('coche') >= 0,
       'revenir sur la page ne decoche pas ce qu on avait deja choisi');

  // --- repondre a la VOIX ferme le panneau : l attente s eteint cote agent -----------------
  recevoir({ genre: 'attente_reponse', actif: false, id: 'qB', n: 99712 });
  dire(panneau.hidden,
       'une reponse dite a voix haute range le panneau : il n attend plus personne');

  // --- une question sans option ne fabrique pas un panneau vide ----------------------------
  recevoir({ genre: 'attente_reponse', actif: true, id: 'qD', n: 99713,
             texte: 'tu en penses quoi ?', questions: [{ question: 'tu en penses quoi ?', options: [] }] });
  dire(panneau.hidden,
       'une question ouverte se repond en parlant : pas de panneau qui couvre pour rien');
  fermerQuestionnaire();
}

// ---- le son part TOUJOURS, ou il se replie : jamais un bouton muet ------------------------
// Tous les defauts rassembles ici ont la meme signature a l usage : on appuie, rien ne sort,
// et RECHARGER LA PAGE repare. C est la preuve qu il s agit d un etat que l application
// aurait du defaire elle-meme. Chaque cas ci-dessous reproduit un de ces etats et verifie
// qu il se defait tout seul.
async function testerAudioToujours() {
  const tick = () => new Promise(r => setTimeout(r, 0));
  const dormir = ms => new Promise(r => setTimeout(r, ms));
  titre('audio : un bouton « écouter » lit SA reponse, meme deux tours plus tard');
  couperLectureLocale(); noteBarre(null);
  azureMarche = true; parlerRedirige = false; parlerSansCle = false;
  audioRefuse = false; audioUrlMorte = false; audioSansFin = false;
  dire(lireDeCeCote(), 'le cas se joue bien depuis un appareil distant');

  // Le defaut le plus couteux de la serie : la fermeture du bouton lisait la VARIABLE
  // `ecrituresDuTour`, reassignee a chaque nouveau tour. Toucher « écouter » sur une reponse
  // d il y a deux tours lisait donc la derniere — ou, si le tour en cours n avait encore
  // rien ecrit, ne faisait rien du tout. Quitter la conversation et revenir reparait, parce
  // que le rejeu reconstruisait les lignes une par une.
  emettre({ genre: 'travail', actif: false });
  emettre({ genre: 'toi', texte: 'premiere question' });
  emettre({ genre: 'texte', texte: 'Reponse du tour un.' });
  const tourUn = dernier;
  emettre({ genre: 'toi', texte: 'deuxieme question' });
  emettre({ genre: 'texte', texte: 'Reponse du tour deux.' });
  const tourDeux = dernier;
  dire(tourUn !== tourDeux, 'deux tours, deux lignes');
  dire(!!tourUn.zoneEcoute && tourUn.zoneEcoute.hidden !== true,
       'le bouton du tour un reste touchable quand le tour deux ecrit');

  requetes.length = 0; joues.length = 0; dit.length = 0;
  tourUn.zoneEcoute.children[0].onclick();
  await tick(); await tick(); await tick();
  const luUn = versParler()[0] && JSON.parse(versParler()[0].opts.body).texte;
  dire(/tour un/.test(luUn || '') && !/tour deux/.test(luUn || ''),
       'et il lit le tour un, pas le dernier : ' + JSON.stringify(luUn || ''));
  couperLectureLocale();

  // Un tour reparti TOUT SEUL — une tache de fond qui se termine et redonne la parole au
  // modele — ne passe par aucun « toi ». Sa premiere ligne ecrite venait donc masquer le
  // bouton du tour precedent et collait les deux reponses.
  emettre({ genre: 'travail', actif: true });
  emettre({ genre: 'texte', texte: 'Reponse arrivee toute seule.' });
  const fond = dernier;
  dire(fond !== tourDeux, 'un tour reparti en fond ouvre sa propre ligne');
  dire(tourDeux.zoneEcoute && tourDeux.zoneEcoute.hidden !== true,
       'et ne vole pas le bouton du tour precedent');
  requetes.length = 0;
  tourDeux.zoneEcoute.children[0].onclick();
  await tick(); await tick(); await tick();
  const luDeux = versParler()[0] && JSON.parse(versParler()[0].opts.body).texte;
  dire(/tour deux/.test(luDeux || '') && !/toute seule/.test(luDeux || ''),
       'qui lit toujours sa reponse a lui : ' + JSON.stringify(luDeux || ''));
  couperLectureLocale();
  emettre({ genre: 'travail', actif: false });

  // ---- revenir sur la page ne laisse jamais une lecture fantome --------------------------
  titre('audio : aucune lecture fantome apres une reconnexion');
  // Le bonjour arrive par une socket NEUVE : c est tout l interet du cas, on se rebranche.
  sockets.length = 0; brancher(); ouvrirSock();
  const bonjour = d => socket.onmessage({ data: JSON.stringify(Object.assign(
    { genre: '_bonjour', rejoue: 3, pret: true }, d)) });
  emettre({ genre: 'lecture', actif: true, id: 'V1' });
  dire(lectureEnCours === 'V1', 'une lecture declaree s affiche comme en cours');
  bonjour({ travail: true, etat: 'thinking' });
  dire(lectureEnCours === null,
       'se rebrancher sur un agent qui travaille SANS parler depose la lecture');
  emettre({ genre: 'lecture', actif: true, id: 'V2' });
  bonjour({ travail: true, etat: 'speaking' });
  dire(lectureEnCours === 'V2',
       'mais se rebrancher pendant que ça parle vraiment ne coupe rien');
  emettre({ genre: 'lecture', actif: false, id: 'V2' });

  // ---- l attente « lecture en cours » ne s eternise pas -----------------------------------
  titre('audio : un message retenu derriere une lecture finit toujours par se liberer');
  enAttenteLecture = ['garde-moi ça']; majEnAttente();
  emettre({ genre: 'toi', texte: 'une dictee sans rapport' });
  dire(enAttenteLecture.length === 1,
       'un « toi » etranger a la file n en retire pas la plus ancienne entree');
  emettre({ genre: 'toi', texte: 'garde-moi ça' });
  dire(enAttenteLecture.length === 0,
       'et le bon « toi » la retire : le message est passe');

  // Le garde-fou de 60 s eteint la pastille « parole ». Sans deposer la lecture avec elle,
  // la page se contredisait : plus rien en cours en haut, et en bas un message qui attend.
  const gardeVoix = GARDE.voix;
  GARDE.voix = 5;
  lectureEnCours = 'V3'; majBoutonsLecture();
  enAttenteLecture = ['un message qui attend']; majEnAttente();
  battre('voix');
  await dormir(40);
  dire(lectureEnCours === null && enAttenteLecture.length === 0,
       'une parole qui ne finit jamais libere la lecture ET ce qu elle retenait');
  GARDE.voix = gardeVoix;

  // ---- changer de conversation n emporte pas la voix de la precedente --------------------
  titre('audio : changer de conversation ne lit pas celle qu on quitte');
  emettre({ genre: 'voix', texte: 'La reponse de la conversation qu on quitte. ', id: 'C1' });
  recevoir({ genre: 'parole_fin', id: 'C1' });
  dire(/qu on quitte/.test(texteReponse), 'la barre porte bien la reponse en cours');
  lectureEnCours = 'C1'; majBoutonsLecture();
  enAttenteLecture = ['en attente']; majEnAttente();
  emettre({ genre: 'vider' });
  dire(texteReponse === '' && lectureEnCours === null && enAttenteLecture.length === 0,
       'changer de conversation remet la lecture a zero');
  noteBarre(null);
  document.getElementById('lire-ici').onclick();
  await tick();
  dire(/rien à lire/.test(document.getElementById('note-barre').textContent || ''),
       'et le haut-parleur de la barre le dit au lieu de lire la conversation d avant');
  noteBarre(null);
  for (const k in echeances) clearTimeout(echeances[k]);

  // ---- les pannes de l element audio : il y a TOUJOURS un repli --------------------------
  titre('audio : quand le son ne part pas, la voix du navigateur prend le relais');
  emettre({ genre: 'toi', texte: 'lis-moi ça' });
  emettre({ genre: 'texte', texte: 'Un texte a lire malgre tout.' });
  const cible = dernier;
  const relancer = async () => {
    couperLectureLocale();
    joues.length = 0; dit.length = 0; tentatives.length = 0; requetes.length = 0;
    cible.zoneEcoute.children[0].onclick();
    await tick(); await tick(); await tick();
  };
  const repliEntendu = () => dit.some(x => /malgre tout/.test(x));

  // 1. play() REJETE. C est le cas d iOS quand le geste utilisateur est perime : rien n est
  //    leve sur l element, tout se joue sur la promesse — un code qui ne regarde que
  //    `onerror` reste muet sans le savoir.
  audioRefuse = true;
  await relancer();
  dire(tentatives.length > 0, 'la page a bien TENTE de jouer');
  dire(joues.length === 0, 'et rien n est sorti du haut-parleur');
  dire(repliEntendu(), 'alors le navigateur lit : ' + JSON.stringify(dit.slice(0, 2)));
  audioRefuse = false;

  // 2. L adresse rendue ne charge pas — une cle expiree, un 404. L element leve `onerror`
  //    et ne jouera jamais rien.
  audioUrlMorte = true;
  await relancer();
  await tick(); await tick();
  dire(tentatives.some(x => /\/parler\//.test(x)), 'l adresse d Azure est bien tentee');
  dire(repliEntendu(), 'une adresse morte bascule sur la voix du navigateur');
  audioUrlMorte = false;

  // 3. Le flux part et ne finit JAMAIS : ni `ended`, ni `error`. C est la forme la plus
  //    proche du symptome decrit — le bouton reste « en lecture » pour de bon, et seul un
  //    rechargement de la page rend le son utilisable.
  //
  //    Le delai laisse une vraie marge entre « pas encore » et « trop tard ». A 10 ms, la
  //    suite est tombee le 23 decembre 2026 sur une machine a 14 de charge : les dix
  //    millisecondes etaient passees AVANT qu on regarde, et elle accusait du code sain.
  const demarrage = DEMARRAGE_MAX;
  DEMARRAGE_MAX = 400;
  const apresLeDelai = () => dormir(DEMARRAGE_MAX + 200);
  audioSansFin = true;
  await relancer();
  dire(joues.length >= 1, 'le flux part');
  dire(!repliEntendu(), 'et on ne replie pas tout de suite : on lui laisse sa chance');
  await apresLeDelai();
  dire(repliEntendu(),
       'mais un son qui ne demarre pas finit par rendre la main a la voix du navigateur');

  // 4. Et le garde-fou ne doit JAMAIS couper une lecture qui avance — sinon il remplacerait
  //    un defaut par un pire : une reponse longue hachee en plein milieu.
  await relancer();
  lecteur.currentTime = 3;
  await apresLeDelai();
  dire(!repliEntendu(), 'une lecture qui AVANCE n est jamais coupee par le garde-fou');
  lecteur.currentTime = 0;
  audioSansFin = false;
  DEMARRAGE_MAX = demarrage;
  couperLectureLocale();

  // 5. Le serveur repond 200 et ne donne rien d exploitable : page de connexion rendue a la
  //    place du JSON (redirection), ou JSON valide sans cle. Les deux laissaient la page
  //    muette, sans un mot.
  parlerRedirige = true;
  await relancer();
  dire(joues.filter(x => /\/parler\//.test(x)).length === 0,
       'une redirection vers une page de connexion ne fait rien jouer');
  dire(repliEntendu(), 'et le repli part quand meme');
  parlerRedirige = false;

  parlerSansCle = true;
  await relancer();
  dire(repliEntendu(), 'un JSON sans cle ne rend pas muet non plus');
  parlerSansCle = false;

  // 6. Azure franchement en panne : deja couvert plus haut, mais on verifie ici qu il n y a
  //    AUCUN enchainement de pannes qui laisse la page sans voix.
  azureMarche = false;
  await relancer();
  dire(repliEntendu(), 'Azure injoignable : le navigateur lit');
  azureMarche = true;
  await relancer();
  dire(joues.some(x => /\/parler\/abc123$/.test(x)),
       'et des qu Azure revient, c est lui qui lit de nouveau');
  couperLectureLocale();
  for (const k in echeances) clearTimeout(echeances[k]);
}

// ---- ce qu on peut ecrire : rien ne doit etre coupe en silence --------------------------
// ---- « est-ce que je dois ecouter jusqu au bout ? » --------------------------------------
// Le besoin tient en une phrase : il y a des reponses qui disent « c est fait », et des
// reponses qui demandent quelque chose — et mon prochain message doit alors etre une
// REPONSE. Rien ne les distinguait : meme ligne, meme couleur, meme voix. Donc il fallait
// tout ecouter, a chaque fois, pour decouvrir a la fin laquelle des deux c etait.
async function testerAttenteReponse() {
  titre('une reponse qui attend MA reponse se distingue d un compte rendu');

  sockets.length = 0; brancher(); ouvrirSock();

  emettre({ genre: 'voix', id: 'q0', texte: 'C est fait, 2076 vertes.' });
  const faite = dernier;
  recevoir({ genre: 'parole_fin', id: 'q0', mots: 5, attend: '' });
  dire(!faite.classList.contains('attend'),
       'un compte rendu garde l allure de toutes les autres lignes');
  dire(faite.querySelectorAll('.quest').length === 0,
       'et ne porte aucune pastille : rien ne m est demande');

  emettre({ genre: 'voix', id: 'q1', texte: 'J ai deux approches possibles.' });
  const demande = dernier;
  recevoir({ genre: 'parole_fin', id: 'q1', mots: 6,
             attend: 'Laquelle tu preferes ?' });
  dire(demande.classList.contains('attend'),
       'une reponse qui pose une question change de couleur');
  const pastille = demande.querySelectorAll('.quest')[0];
  dire(!!pastille && /ta r/.test(pastille.textContent),
       'et le dit en toutes lettres : une teinte seule se devine, et ce qui se devine ne '
       + 'vaut pas mieux que rien');
  dire(demande.title === 'Laquelle tu preferes ?',
       'la question elle-meme est relisible sans rouvrir toute la reponse');

  // Le rejeu d une reconnexion repasse les memes evenements. Deux pastilles sur la meme
  // ligne, c est le genre de doublon qu on ne remarque que sur un telephone, quand elles
  // poussent le texte sur une ligne de plus.
  recevoir({ genre: 'parole_fin', id: 'q1', mots: 6, attend: 'Laquelle tu preferes ?' });
  dire(demande.querySelectorAll('.quest').length === 1,
       'un rejeu ne pose pas une deuxieme pastille sur la meme ligne');

  // ---- et dans la LISTE des conversations ------------------------------------------------
  // « Laquelle reprendre » n est pas la meme question que « laquelle est restee en plan ».
  // Une conversation qui attend un nouveau sujet peut dormir un mois ; une conversation
  // arretee sur une question est un travail suspendu, et rien ne le disait.
  emettre({ genre: 'conversations', dossier: '/a/projet', courante: 'sid-ici', liste: [
    { session_id: 'sid-ici', projet: 'claude-talk', tours: 12, reprises: 1, ici: true,
      maj: new Date(Date.now() - 60000).toISOString(), etat: 'en cours',
      apercu: 'on continue', attend: '' },
    { session_id: 'sid-en-plan', projet: 'insnap', tours: 30, reprises: 2, ici: true,
      maj: new Date(Date.now() - 3600000).toISOString(), etat: 'fermée',
      apercu: 'deux options', attend: 'Tu preferes laquelle ?' },
    { session_id: 'sid-calme', projet: 'piano', tours: 4, reprises: 1, ici: true,
      maj: new Date(Date.now() - 7200000).toISOString(), etat: 'fermée',
      apercu: 'c est fait', attend: '' },
  ]});
  dessinerConvs();
  const liste = document.getElementById('choix-conv');
  dire(/attend ta r/.test(liste.innerHTML),
       'la conversation laissee sur une question le dit dans la liste');
  dire((liste.innerHTML.match(/class="att"/g) || []).length === 1,
       'et elle seule : les deux autres n attendent qu un nouveau sujet');
  dire(/Tu preferes laquelle \?/.test(liste.innerHTML),
       'son infobulle porte la question, pour choisir sans avoir a la rouvrir');
  dire(/class="c attend"|class="c  ?attend"/.test(liste.innerHTML)
       || /class="c[^"]*attend[^"]*"/.test(liste.innerHTML),
       'la ligne porte la marque qui la colore');

  // Le compteur dans le bouton : savoir qu une autre conversation attend SANS ouvrir le
  // panneau. C est la seule information de la liste qui merite qu on l ouvre.
  dire(/1 ↩/.test(btnConvs.innerHTML),
       'le bouton compte les autres conversations qui attendent : "'
       + btnConvs.textContent + '"');
  dire(/attendent ta réponse|attendent ta reponse/.test(btnConvs.title),
       'et son infobulle le dit en toutes lettres');

  // La conversation COURANTE ne se compte pas elle-meme : on y est, la ligne du flux le dit
  // deja, et un compteur a 1 en permanence ne voudrait plus rien dire.
  emettre({ genre: 'conversations', dossier: '/a/projet', courante: 'sid-en-plan', liste: [
    { session_id: 'sid-en-plan', projet: 'insnap', tours: 30, reprises: 2, ici: true,
      maj: new Date().toISOString(), etat: 'en cours', apercu: 'deux options',
      attend: 'Tu preferes laquelle ?' },
  ]});
  dire(!/↩/.test(btnConvs.innerHTML),
       'celle ou je suis deja ne se compte pas dans le bouton');
}

async function testerLongMessage() {
  titre('un message long part entier, et sans se faire couper en silence');

  // Le champ portait `maxlength="4000"`. Un navigateur ne DIT rien quand il refuse les
  // caracteres en trop : pas de message, pas de compteur, pas de son. On colle une trace
  // d erreur, et ce qui part est ampute — sans que rien ne le signale.
  const balise = /<textarea id="saisie"[\s\S]*?>/.exec(__html);
  dire(!!balise && !/maxlength/.test(balise[0]),
       'le champ de saisie ne porte aucune borne de longueur');

  const long = 'Traceback (most recent call last):\n' + 'x'.repeat(250000);
  envoyes.length = 0; jointes.length = 0;
  sockets.length = 0; brancher(); ouvrirSock();
  champ.value = long;
  composer.onsubmit({ preventDefault() {} });
  const parti = envoyes.find(o => o.cmd === 'texte');
  dire(!!parti && parti.texte.length === long.length,
       'et un message de 250 000 caracteres part ENTIER : '
       + (parti ? parti.texte.length : 0) + ' / ' + long.length);
  dire(champ.value === '', 'la barre est rendue propre derriere, comme pour un message court');

  // L historique local, lui, a une vraie borne : cinq megaoctets, imposee par le navigateur.
  // Un seul gros message collait le quota, et `setItem` levait ensuite a CHAQUE appel :
  // l historique gelait pour de bon, en silence, et remonter ses messages d avant ne rendait
  // plus que du vieux.
  stockPlein = 4000;
  histoAjouter(long);
  histoAjouter('un message court, apres le gros');
  const garde = JSON.parse(localStorage.getItem(HISTO_CLE) || '[]');
  dire(garde[0] === 'un message court, apres le gros',
       'un quota plein ne gele pas l historique : le message suivant s y inscrit quand meme');
  dire(JSON.stringify(garde).length <= 4000,
       'il a seulement ete raccourci, en gardant les plus recents (' + garde.length + ' entrees)');
  stockPlein = 0;
}


// ---- la pastille d'etat dit ce qui se passe VRAIMENT ------------------------------------
//
// Plainte du 11 novembre 2026, mot pour mot : « j'arrive sur une conversation, et j'ai
// reconnexion, trois petits points, puis ca fait une seconde, deux secondes, puis ca revient
// en trois petits points » — et surtout : « le message s'envoie au serveur, il m'est revenu
// dans ma conversation, on a donc retrouve la connexion, et pourtant j'ai toujours le
// reconnexion ». L'ecran et le serveur ne racontaient pas la meme histoire.
async function testerEtatCoherent() {
  titre('l etat affiche en haut dit ce qui se passe vraiment');
  const et = document.getElementById('etat');
  const net = () => (et.textContent || '').trim();
  const souffler = () => new Promise(r => setTimeout(r, 30));

  // Une conversation DEJA vue : l'agent a donne son etat au moins une fois. C'est la
  // condition du bug — sur une page fraiche, `onopen` repeignait, donc on ne voyait rien.
  sockets.length = 0; echecs = 0; coupeDepuis = 0; dernierPouls = 0;
  serveurRepond = true;
  brancher(); ouvrirSock();
  socket.onmessage({ data: JSON.stringify({ genre: 'etat', vers: 'listening' }) });
  dire(net() === 'écoute', 'une conversation au repos dit « écoute » (' + net() + ')');

  // 1. La coupure se voit. C'est la moitie honnete du comportement, et elle doit rester.
  document.visibilityState = 'visible';
  fermerSock(1006, 'coupure');
  dire(/reconnexion|déconnect/.test(net()),
       'une liaison coupee se dit tout de suite (' + net() + ')');

  // 2. LE BUG. La liaison revient : l'ecran doit suivre, sans attendre que l'agent change
  // d'etat de lui-meme. Le serveur ne republie son etat qu'au CHANGEMENT — sur une
  // conversation au repos, ca n'arrive pas, et « reconnexion… » restait des heures.
  ouvrirSock();
  dire(net() === 'écoute',
       'la liaison revenue efface « reconnexion » SANS attendre un nouveau tour (' + net() + ')');
  dire(!/vif/.test(et.className), 'et le halo d alerte s eteint avec (' + et.className + ')');
  dire(champ.placeholder === ECRIRE_ICI,
       'la barre de saisie cesse d annoncer une panne : ' + champ.placeholder);

  // 3. L'autre moitie du clignotement : le diagnostic HTTP part pendant la coupure et
  // repond quelques centaines de millisecondes plus tard. Il rappelait `direLiaison()` sans
  // regarder si la liaison etait revenue entre-temps — d'ou le « reconnexion » qui
  // reapparait tout seul une ou deux secondes apres que tout est reparti.
  direLiaison();
  dire(net() === 'écoute',
       'un appel differe arrive apres coup ne repeint PAS une panne finie (' + net() + ')');

  // 4. Le clic « reessayer » appartient a la pastille de panne. Le laisser sur une liaison
  // saine proposait de reparer ce qui marche, et un appui refermait une socket vivante.
  dire(!et.onclick, 'la pastille saine ne porte plus le clic « reessayer »');

  // 5. Le parcours decrit par le signalement, en entier : on ecrit pendant la coupure, ca
  // part au retour, la reponse arrive — et l ecran n a plus le droit de dire « reconnexion ».
  envoyes.length = 0;
  fermerSock(1006, 'coupure');
  champ.value = 'tu es la ?'; composer.onsubmit({ preventDefault() {} });
  ouvrirSock();
  await souffler();
  emettre({ genre: 'claude', texte: 'oui, je suis la' });
  dire(!/reconnexion/.test(net()),
       'une reponse recue dans la conversation interdit le « reconnexion » a l ecran (' + net() + ')');

  // 6. L etat publie par l agent reprend la main des que la liaison tient.
  socket.onmessage({ data: JSON.stringify({ genre: 'etat', vers: 'thinking' }) });
  dire(net() === 'réfléchit' && /vif/.test(et.className),
       'l agent qui travaille le dit, halo compris (' + net() + ')');

  // 7. Le pouls PORTE l etat de l agent, et la page l ignorait. C est la seule source qui
  // arrive meme quand rien ne change : sans elle, une page qui rate un message `etat` reste
  // fausse jusqu au tour suivant.
  socket.onmessage({ data: JSON.stringify({ genre: '_pouls', pret: true, etat: 'speaking' }) });
  dire(net() === 'parle', 'le pouls recale la pastille sur l etat reel (' + net() + ')');

  // 8. Un `etat` VIDE n est pas une absence d information : il dit que l agent n a pas encore
  // publie d etat, donc qu il demarre. Le cas arrive pour de vrai — l agent est relance
  // pendant qu une page reste ouverte — et croire l ancien etat affichait « écoute » sur une
  // session qui n existait plus.
  socket.onmessage({ data: JSON.stringify({ genre: '_bonjour', rejoue: 0, pret: true, etat: '' }) });
  dire(net() === "l'agent démarre…",
       'un agent relance derriere la page se voit, au lieu de passer pour vivant (' + net() + ')');
  dire(/e-initializing/.test(et.className), 'avec la couleur du demarrage (' + et.className + ')');

  // 9. Une socket « ouverte » dont plus rien ne sort n est pas une liaison saine. C est
  // exactement la socket zombie du telephone en veille : le navigateur la dit vivante, et
  // aucun octet n a circule depuis deux minutes.
  socket.onmessage({ data: JSON.stringify({ genre: 'etat', vers: 'listening' }) });
  dernierPouls = Date.now() - 120000;
  direLiaison();
  dire(/reconnexion|déconnect/.test(net()),
       'une socket ouverte mais muette depuis deux minutes ne passe pas pour saine (' + net() + ')');
  dernierPouls = Date.now();

  // 10. Le filet de quinze secondes. Une seule repeinture manquee, et la pastille garde une
  // valeur perimee jusqu au prochain changement d etat de l agent ; ici l ecart ne peut pas
  // durer plus longtemps que la veille. On le verifie dans la source : attendre quinze
  // secondes dans un test est le meilleur moyen qu il ne soit jamais lance.
  dire(/if \(socket\.readyState === 1\) peindreEtatAgent\(\);/.test(__html),
       'la veille des 15 s repeint la pastille sur une liaison saine, en filet');

  // 11. Et l ordre qui rend tout ca vrai : `rebrancherMaintenant` jette la socket AVANT de
  // peindre. Peindre d abord laissait le garde regarder la socket qui ment, conclure que
  // tout allait bien, et effacer la cause qu on venait de nommer.
  const corps = /function rebrancherMaintenant[\s\S]*?\n\}/.exec(__html);
  dire(!!corps && corps[0].indexOf('brancher();') < corps[0].indexOf('direLiaison();'),
       'une reprise forcee jette la socket menteuse avant de peindre ce qu elle voit');
}


// ---- un tour, une chose a ecouter ------------------------------------------------------
//
// Signale le 12 novembre 2026 : « au lieu de pouvoir tout ecouter d un coup, je dois
// cliquer sur trois boutons ecouter, alors qu a la fin je devrais avoir qu une chose a
// ecouter ». Les trois existaient bel et bien, et c etaient trois lignes du MEME tour.
async function testerUnTourUneEcoute() {
  const tick = () => new Promise(r => setTimeout(r, 0));
  titre('un tour ne laisse qu une chose a ecouter');
  couperLectureLocale(); noteBarre(null);
  const visible = l => !!(l && l.zoneEcoute) && l.zoneEcoute.hidden !== true;
  // Compte DANS le tour : les tours d avant gardent le leur, et c est voulu — on reecoute
  // une reponse d il y a deux tours la ou elle est.
  // Dedoublonne : depuis que le debrief se replie dans la reponse ecrite, `debrief` EST
  // `rep`. Compter deux fois la meme ligne ferait croire a deux boutons.
  const duTour = () => [...new Set([inter, etape, rep, debrief])].filter(visible).length;

  recevoir({ genre: 'toi', texte: 'repare le micro', n: 120000, h: '10:00' });

  // 1. L interjection dite au depart. Seule pour l instant, elle est ce qu on peut ecouter.
  emettre({ genre: 'voix', texte: "d'accord, j'y vais." });
  const inter = dernier;
  dire(visible(inter), 'la phrase dite au depart porte « écouter » tant qu elle est seule');

  // 2. Claude ecrit, puis repart travailler : ce qu il a ecrit racontait son travail.
  emettre({ genre: 'texte', texte: 'Je regarde le fichier du micro.', suite: true });
  const etape = dernier;
  dire(!visible(inter), 'des que la reponse commence, l interjection rend le bouton');
  dire(visible(etape), 'et il passe sur ce qui vient d etre ecrit');
  emettre({ genre: 'outil', texte: 'Read micro.js', id: 'o1' });
  dire(etape.classList.contains('etape') && !visible(etape),
       'un outil derriere : ce bout devient une etape, et une etape ne s ecoute pas');

  // 3. La vraie reponse, et la reflexion qui s intercale au milieu d elle. C etait le
  //    « ecrit en trois fois » : chaque pensee coupait le message en deux a l ecran.
  emettre({ genre: 'texte', texte: 'Le micro restait ouvert au retour. ', suite: true });
  const rep = dernier;
  emettre({ genre: 'pensee', texte: 'verifier le cas iOS', suite: true });
  emettre({ genre: 'texte', texte: 'Je rends le flux au depart.', suite: true });
  dire(dernier !== rep, 'la reflexion a bien sa propre ligne, posee sous la reponse');
  dire(/restait ouvert au retour/.test(rep.brutMd) && /rends le flux/.test(rep.brutMd),
       'mais la reponse reste UN message : ' + JSON.stringify(rep.brutMd));
  dire(visible(rep) && !visible(etape), 'et c est elle, seule, qui porte « écouter »');

  // 4. Le debrief parle conclut — et il NE PREND PAS de ligne. C est la meme reponse, dite
  //    pour l oreille au lieu d etre ecrite pour l oeil : « j ai une premiere petite
  //    reponse puis la suite dans une autre reponse ». Une bulle, un bouton.
  const avant = flux.children.length;
  emettre({ genre: 'voix', texte: 'Le micro se rend au depart maintenant.', id: 'D1', suite: true });
  const debrief = rep;
  dire(flux.children.length === avant,
       'le debrief parle n ouvre pas de seconde bulle : il rejoint la reponse ecrite');
  dire(visible(rep), 'et c est la reponse ecrite qui garde le bouton');
  dire(/se rend au depart/.test(rep.texteParle || ''),
       'la version dite vit a cote de la version ecrite : ' + JSON.stringify(rep.texteParle));
  dire(!/se rend au depart/.test(rep.brutMd || ''),
       'elle ne se colle pas au markdown, sinon la reponse serait lue deux fois');
  dire(duTour() === 1, 'a la fin du tour, UN seul bouton sur ses quatre lignes (' + duTour() + ')');

  // 5. Et il lit la version DITE, pas le markdown — les asterisques du gras et le contenu
  //    des blocs de code partent tels quels dans la synthese.
  joues.length = 0; requetes.length = 0; azureMarche = true;
  debrief.zoneEcoute.children[0].onclick();
  await tick(); await tick(); await tick();
  const dit = requetes.filter(r => /\/parler\/preparer$/.test(r.url))
                      .map(r => JSON.parse(r.opts.body).texte)[0] || '';
  dire(/se rend au depart/.test(dit) && !/j'y vais/.test(dit) && !/regarde le fichier/.test(dit)
       && !/restait ouvert au retour/.test(dit),
       'il lit la version dite du tour, et rien d autre : ' + JSON.stringify(dit));
  couperLectureLocale();

  // 6. Le tour suivant ne vole pas le bouton du precedent : on reecoute une reponse d il y
  //    a deux tours en la retrouvant la ou elle est, et elle se lit ELLE.
  recevoir({ genre: 'toi', texte: 'et ensuite ?', n: 120010, h: '10:01' });
  emettre({ genre: 'voix', texte: 'Ensuite, rien a faire.', id: 'D2', suite: true });
  const debrief2 = dernier;
  dire(visible(debrief) && visible(debrief2),
       'la reponse du tour d avant garde son bouton : on peut encore la reecouter');
  joues.length = 0; requetes.length = 0;
  debrief.zoneEcoute.children[0].onclick();
  await tick(); await tick(); await tick();
  const vieux = requetes.filter(r => /\/parler\/preparer$/.test(r.url))
                        .map(r => JSON.parse(r.opts.body).texte)[0] || '';
  dire(/se rend au depart/.test(vieux) && !/rien a faire/.test(vieux),
       'et elle lit la sienne, pas la derniere arrivee : ' + JSON.stringify(vieux));
  couperLectureLocale();

  // 7. L icone de pause. Les deux barres portaient le trait commun des formes pleines —
  //    2,6 px, donc 1,3 de chaque cote — et dessinees a 1,6 px d ecart elles se TOUCHAIENT
  //    une fois peintes. La mesure a l ecran est dans test_rendu.js ; ici on tient la
  //    geometrie, parce qu elle se reecrit sans qu on y pense.
  const svg = /<g class="si-pause">([\s\S]*?)<\/g>/.exec(__html);
  const rects = svg ? [...svg[1].matchAll(/x="([\d.]+)"[^>]*width="([\d.]+)"/g)] : [];
  dire(rects.length === 2, 'la pause est bien faite de deux barres');
  const g = rects.length === 2
    ? (+rects[1][1]) - ((+rects[0][1]) + (+rects[0][2])) : 0;
  dire(g >= 2.5, 'et l ecart entre elles depasse le trait qui les grossit : ' + g);
  dire(/#lec-pause \.si-pause rect\{stroke:none\}/.test(__html),
       'ce trait leur est retire : sans ca, l ecart dessine n est pas l ecart vu');
}

// ---- les propositions qui attendent -----------------------------------------------------
//
// Le defaut qu'on corrige : « le dev est fini, je ne regarde pas le message de reponse, et
// je renvoie un message pour une nouvelle chose ». Ce qui se perd la est toujours la meme
// chose — la partie qui PROPOSE la suite. Deux reponses ici, et il faut les deux : le
// surlignage, pour qui fait defiler sans lire, et la liste, pour qui n'a rien lu du tout.
async function testerPropositions() {
  const pause = ms => new Promise(r => setTimeout(r, ms));
  titre('les propositions se voient dans le flux, et se traitent en un doigt');

  // 1. Le surlignage. Ce qui propose est marque la ou il est ecrit ; ce qui raconte ne
  //    l est pas, sans quoi un message entier devient jaune et plus rien ne ressort.
  const propose = md('Il faudrait maintenant borner l attente de la liaison a trois secondes.');
  dire(/class="prop"/.test(propose),
       'une phrase qui propose quelque chose accroche l oeil dans le flux');
  const raconte = md('C est fait, 2478 vertes. Le build passe.');
  dire(!/class="prop"/.test(raconte),
       'un compte rendu ordinaire reste du texte ordinaire');
  const liste = md('- On pourrait aussi colorer ces phrases.\n- Le test tombait sur un zero.');
  dire((liste.match(/class="prop"/g) || []).length === 1,
       'dans une liste, seule la puce qui propose est marquee');
  dire(!/class="prop"/.test(md('Il aurait fallu le voir plus tot.')),
       'et le passe ne propose rien : « il aurait fallu » raconte, il n engage pas');

  // 2. Le bouton. TOUJOURS la, a cote des conversations et de la version — masque a zero,
  //    il n existait que les jours ou quelque chose attendait, et un bouton qu on ne
  //    retrouve pas deux fois au meme endroit ne devient jamais un reflexe. Rien en
  //    attente, il se tait : gris, sans compte.
  globalThis.listeProps = [];
  globalThis.traiteesProps = [];
  await chargerProps(true);
  dire(btnProps.hidden !== true, 'le bouton des propositions est la meme quand rien n attend');
  dire(/ico-prop/.test(btnProps.innerHTML) && !/class="nb"/.test(btnProps.innerHTML),
       'il se tait : il reste a sa place, sans annoncer un compte a zero');
  dire(/<svg/.test(btnProps.innerHTML) && /<path/.test(btnProps.innerHTML),
       'et son icone est dessinee, pas un caractere emprunte a une police : « je ne le '
       + 'trouve pas tres joli » visait un losange qui ne representait rien');
  dire(btnProps.classList.contains('calme'),
       'et il prend la mise en sourdine, pour ne pas reclamer l oeil pour rien');

  globalThis.listeProps = [
    { cle: 'aaa', texte: 'Il faudrait un filet pour les conversations sans ligne de fin.',
      projet: 'claude-talk', quand: Date.now() / 1000 - 60 },
    { cle: 'bbb', texte: 'On pourrait colorer les propositions dans le flux.',
      projet: 'insnap', quand: Date.now() / 1000 - 3600 },
  ];
  await chargerProps(true);
  dire(/<span class="nb">2<\/span>/.test(btnProps.innerHTML)
       && !btnProps.classList.contains('calme'),
       'deux propositions en attente : le bouton le dit, sans ouvrir quoi que ce soit');
  dire(/2 chose/.test(btnProps.title) && /proposition/.test(btnProps.title)
       && /question/.test(btnProps.title),
       'et les mots entiers vivent dans l infobulle, la ou ils ne coutent aucun pixel '
       + 'de rangee — propositions ET questions, puisque les deux tombent ici');

  const panneau = document.getElementById('choix-prop');
  dessinerProps();
  dire(/filet pour les conversations/.test(panneau.innerHTML)
       && /colorer les propositions/.test(panneau.innerHTML),
       'et le panneau les montre toutes les deux, meme celle d un autre projet');
  dire(/claude-talk/.test(panneau.innerHTML) && /insnap/.test(panneau.innerHTML),
       'avec le projet d ou elles viennent : sans ca on ne sait pas de quoi on parle');

  const boutons = a => [...panneau.querySelectorAll('[data-a]')]
    .filter(b => b.getAttribute('data-a') === a);
  const clic = async b => { await b.onclick({ stopPropagation() {} }); };

  // 3. Ecarter. Elle sort, et RIEN ne part a Claude : c est tout l interet du geste.
  globalThis.tranchees = [];
  const avantEnvois = enVol.length;
  await clic(boutons('ecarter').find(b => b.getAttribute('data-cle') === 'bbb'));
  dire(globalThis.tranchees.length === 1 && globalThis.tranchees[0].etat === 'ecartee'
       && globalThis.tranchees[0].cle === 'bbb',
       'ecarter la tranche cote serveur : elle ne reviendra pas au prochain bilan');
  dire(props.length === 1 && props[0].cle === 'aaa',
       'elle quitte la liste tout de suite, sans attendre le serveur');
  dire(enVol.length === avantEnvois, 'et rien n est parti a Claude : on l a juste rangee');

  // 4. Modifier. Elle arrive dans la barre, entiere, et on peut ecrire par-dessus. Elle
  //    reste en attente : c est l envoi qui tranchera, pas le fait d avoir commence a ecrire.
  champ.value = '';
  globalThis.tranchees = [];
  dessinerProps();
  await clic(boutons('modifier')[0]);
  dire(/filet pour les conversations/.test(champ.value),
       'modifier la depose dans la barre : on complete au lieu de la retaper');
  dire(globalThis.tranchees.length === 0 && props.length === 1,
       'et elle reste en attente tant que le message n est pas parti — changer d avis '
       + 'en ecrivant ne doit pas la perdre');
  dire(panneau.hidden === true, 'le panneau se referme : la barre est sous les doigts');

  // 5. Faire. Elle part telle quelle, et elle sort de la liste.
  champ.value = '';
  globalThis.tranchees = [];
  const avant = enVol.length;
  panneau.hidden = false;
  dessinerProps();
  await clic(boutons('faire')[0]);
  dire(enVol.length === avant + 1 && /filet pour les conversations/.test(enVol[enVol.length - 1].texte),
       'faire envoie la demande en citant la proposition mot pour mot');
  dire(globalThis.tranchees.length === 1 && globalThis.tranchees[0].etat === 'faite',
       'et la liste la marque faite : elle ne reviendra pas demander la meme chose');
  dire(props.length === 0 && btnProps.hidden !== true && btnProps.classList.contains('calme'),
       'la derniere traitee, le bouton reste — il se tait, il ne part pas');

  // 5 bis. Ce qui est tranche reste consultable, mais REPLIE. « C est vraiment un truc
  //    d archives, au cas ou j aurais clique sans faire expres — ce n est pas un cas
  //    nominal. » Deplie d office, il poussait vers le bas ce qui attend vraiment.
  dire(!/filet pour les conversations/.test(panneau.innerHTML),
       'ce qui vient d etre tranche ne reste pas deplie : on vient ici pour ce qui attend');
  dire(/tranchée/.test(panneau.innerHTML) && boutons('archives').length === 1,
       'un bouton dit combien il y en a, et ouvre les archives au besoin');
  await clic(boutons('archives')[0]);
  dire(/filet pour les conversations/.test(panneau.innerHTML),
       'ouvertes, elles rendent le texte de la proposition — sinon il n existe plus '
       + 'nulle part et il faut retrouver la conversation d origine');
  dire(/remettre/.test(panneau.innerHTML),
       'avec de quoi le remettre en attente : trancher trop vite, ca se repare');
  globalThis.tranchees = [];
  panneau.hidden = false;
  await clic(boutons('rouvrir')[0]);
  dire(globalThis.tranchees.length === 1 && globalThis.tranchees[0].etat === 'ouverte',
       'remettre la rouvre cote serveur, et pas seulement a l ecran');
  dire(props.length === 1 && !btnProps.classList.contains('calme'),
       'elle revient dans la liste qui attend, et le bouton le redit');
  dire(panneau.hidden !== true,
       'le panneau reste ouvert : la ligne a juste remonte de quelques centimetres');
  // On la re-ecarte pour rendre la suite du test a son etat de depart.
  dessinerProps();
  await clic(boutons('ecarter')[0]);

  // 6. L evenement ne fait PAS une ligne de flux. Une ligne de plus dans le fil pour
  //    annoncer une chose faite exactement pour ne plus dependre du fil serait absurde.
  const lignesAvant = flux.children.length;
  globalThis.listeProps = [{ cle: 'ccc', texte: 'Il faudrait verifier ce point la aussi.',
                             projet: 'claude-talk', quand: Date.now() / 1000 }];
  emettre({ genre: 'propositions', combien: 1, total: 1 });
  await pause(5);
  dire(flux.children.length === lignesAvant,
       'une proposition notee n ajoute rien au flux qu on ne lit deja pas');
  dire(props.length === 1 && !btnProps.classList.contains('calme'),
       'mais le compte monte tout seul, sans recharger la page');

  // 7. L URL, et c est LE defaut qui rendait tout le reste invisible. La page est servie
  //    par le tableau de bord sous /talk/<nom>/ : un fetch absolu part a la racine du
  //    tableau, qui ne connait pas cette route. 404, catch muet, bouton eteint pour
  //    toujours — « ca ne s allume jamais, je n ai jamais aucun element a gerer », alors
  //    qu il y avait treize propositions ouvertes dans le registre.
  //    Le talon repondait a /propositions.json quelle que soit l URL : il ne pouvait pas
  //    voir le defaut. C est l URL DEMANDEE qu on regarde ici, pas la reponse.
  const cheminAvant = location.pathname;
  location.pathname = '/talk/claude-talk/';
  globalThis.requetes = [];
  globalThis.listeProps = [{ cle: 'url', texte: 'Il faudrait relire ce chemin la.',
                             projet: 'claude-talk', quand: Date.now() / 1000 }];
  await chargerProps(true);
  const demandee = (globalThis.requetes.find(r => /propositions\.json/.test(String(r.url))) || {}).url;
  dire(demandee === '/talk/claude-talk/propositions.json',
       'servie sous /talk/<nom>/, la page demande SA liste et pas celle de la racine → '
       + demandee);
  dire(props.length === 1, 'donc elle arrive, et le bouton a de quoi s allumer');
  globalThis.requetes = [];
  dessinerProps();
  await clic(boutons('ecarter')[0]);
  const trancheeUrl = (globalThis.requetes.find(r => /\/proposition$/.test(String(r.url))) || {}).url;
  dire(trancheeUrl === '/talk/claude-talk/proposition',
       'et trancher repart au meme endroit — sinon la liste ne se vide qu a l ecran → '
       + trancheeUrl);
  location.pathname = cheminAvant;

  // 8. Une QUESTION restee sans reponse. Meme liste, meme bouton, et deux gestes au lieu
  //    de trois : « faire » n a aucun sens — on n envoie pas sa propre question a celui
  //    qui l a posee.
  globalThis.listeProps = [{ cle: 'qqq', genre: 'question', projet: 'claude-talk',
                             texte: 'Tu veux que je monte la version maintenant ?',
                             quand: Date.now() / 1000 - 120 }];
  globalThis.traiteesProps = [];
  await chargerProps(true);
  panneau.hidden = false;
  dessinerProps();
  dire(/monte la version maintenant/.test(panneau.innerHTML),
       'une question laissee sans reponse arrive dans la meme liste que les propositions');
  // Le « ? » en tete de ligne disait qu'elle etait a part, sans dire de quoi il s'agit.
  // Depuis la 1.46.0 chaque ligne porte son genre EN TOUTES LETTRES au-dessus du titre :
  // « question » se lit avant la phrase, comme « nouveaute » et « correction ».
  dire(/class="g qu">question</.test(panneau.innerHTML),
       'marquee comme telle : y repondre et faire une chose ne sont pas le meme geste');
  dire(boutons('faire').length === 0,
       'et « faire » disparait : renvoyer sa question a celui qui l a posee n a aucun sens');
  dire(boutons('modifier').length === 1 && /répondre/.test(panneau.innerHTML),
       'le geste propose est d y repondre, pas de la « modifier »');
  champ.value = '';
  await clic(boutons('modifier')[0]);
  dire(/monte la version maintenant/.test(champ.value),
       'et la barre recoit la question CITEE : « oui » tout nu, trois jours apres, '
       + 'ne dirait a personne de quoi il parle');

  // 8 bis. Le CONTEXTE. « Des fois je n arrive pas a comprendre de quoi ca parle » : une
  //    tache nue est claire le jour ou on l ecrit et opaque trois semaines apres. Le
  //    passage d ou elle vient voyage avec elle, replie — la liste se lit d un coup d oeil,
  //    et le pourquoi est a un doigt.
  globalThis.listeProps = [{ cle: 'ctx', projet: 'claude-talk',
                             texte: 'Trancher le pont vers Santé.',
                             contexte: 'Le pont vers Santé lit les pas du téléphone, mais '
                               + 'rien ne les écrit encore côté maison.',
                             quand: Date.now() / 1000 - 60 },
                           { cle: 'nu', projet: 'claude-talk',
                             texte: 'Colorer les propositions du flux.',
                             quand: Date.now() / 1000 - 120 }];
  globalThis.traiteesProps = [];
  await chargerProps(true);
  panneau.hidden = false;
  dessinerProps();
  dire(!/pont vers Santé lit les pas/.test(panneau.innerHTML),
       'le contexte ne s affiche pas d office : quatre paragraphes deplies feraient un mur');
  dire(boutons('contexte').length === 1,
       'une ligne qui en a un le propose, une ligne qui n en a pas ne propose rien — un '
       + 'bouton qui n ouvre rien use la confiance dans tous les autres');
  const avantCtx = enVol.length, avantTranche = globalThis.tranchees.length;
  await clic(boutons('contexte')[0]);
  dire(/pont vers Santé lit les pas/.test(panneau.innerHTML),
       'deplie, il rend le paragraphe d ou la ligne vient');
  dire(enVol.length === avantCtx && globalThis.tranchees.length === avantTranche,
       'et le deplier ne tranche rien ni n envoie rien : c est une lecture');
  await clic(boutons('contexte')[0]);
  dire(!/pont vers Santé lit les pas/.test(panneau.innerHTML),
       'et il se replie du meme doigt');

  // 9. Une liste PAR conversation. « J ai ouvert deux conversations differentes et la
  //    liste etait la meme. » Le serveur filtre deja sur la session courante — encore
  //    faut-il que la page redemande quand on change de conversation, sinon elle garde a
  //    l ecran les choses en attente de celle qu on vient de quitter.
  globalThis.listeProps = [{ cle: 'ici', projet: 'claude-talk',
                             texte: 'Borner l attente de la liaison a trois secondes.',
                             quand: Date.now() / 1000 - 60 }];
  globalThis.traiteesProps = [];
  await chargerProps(true);
  globalThis.requetes.length = 0;
  recevoir({ genre: 'session', id: 'une-autre-conversation', titre: 'insnap' });
  await pause(5);
  dire(globalThis.requetes.some(r => /propositions\.json/.test(String(r.url))),
       'changer de conversation redemande la liste : celle d a cote n a rien a faire la');

  globalThis.requetes.length = 0;
  recevoir({ genre: 'session', id: 'une-autre-conversation', titre: 'insnap' });
  await pause(5);
  dire(!globalThis.requetes.some(r => /propositions\.json/.test(String(r.url))),
       'et la meme conversation annoncee deux fois ne redemande rien : l evenement '
       + 'repart a chaque reprise, un aller-retour par battement ne servirait a rien');

  globalThis.listeProps = [];
  globalThis.traiteesProps = [];
  await chargerProps(true);
}


// Demande le 23 decembre 2026 : « je peux ecouter que la derniere reponse alors que je veux
// pouvoir remonter la conversation et ecouter une autre reponse », et « les reponses qui
// n ont jamais ete ecoutees, elles ont un truc qui permet de le notifier ».
//
// Mesure sur 25 conversations reelles : 181 reponses, dont 3 sans bouton, 5 fondues dans une
// autre ligne et 3 collees a des etapes — plus 74 etapes qui avaient l allure d une reponse,
// sans son bouton. Deux causes : le message en file part AVANT le debrief de la reponse
// precedente, et le rejeu de l historique ne voyait ni les etapes ni tous les debuts de tour.
async function testerEcoutees() {
  const tick = () => new Promise(r => setTimeout(r, 0));
  const microtaches = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };
  const visible = l => !!(l && l.zoneEcoute) && l.zoneEcoute.hidden !== true;
  const bouton = l => l.zoneEcoute.children[0];
  const a = (l, c) => l.classList.contains(c);
  const ordresEcoute = () => envoyes.filter(o => o.cmd === 'ecoutee');
  const repartir = () => {
    couperLectureLocale(); noteBarre(null);
    recevoir({ genre: 'vider' });
    sockets.length = 0; brancher(); ouvrirSock();
    envoyes.length = 0; joues.length = 0; requetes.length = 0; azureMarche = true;
  };

  titre('remonter le fil : chaque reponse garde son bouton, meme quand les demandes s enchainent');
  repartir();
  emettre({ genre: 'toi', texte: 'premiere demande' });
  emettre({ genre: 'travail', actif: true });
  emettre({ genre: 'texte', texte: 'Reponse une, ecrite.', suite: true, rid: 'msg_A' });
  const repA = dernier;
  dire(!a(repA, 'jamais'),
       'une reponse encore en train de s ecrire n est pas annoncee comme « a ecouter »');
  emettre({ genre: 'tour', actions: 0, texte: '' });
  emettre({ genre: 'travail', actif: false });
  dire(a(repA, 'jamais') && visible(repA),
       'le tour fini, elle l est : verte, avec son bouton, sans attendre le debrief');

  // La file part des la fin du tour, donc avant que le debrief de la premiere soit dit.
  emettre({ genre: 'toi', texte: 'deuxieme demande' });
  emettre({ genre: 'travail', actif: true });
  emettre({ genre: 'texte', texte: 'Reponse deux, ecrite.', suite: true, rid: 'msg_B' });
  const repB = dernier;
  const lignesAvant = flux.children.length;
  emettre({ genre: 'voix', texte: 'La une, dite. ', id: 'p1', reponse: 'msg_A', suite: true });
  emettre({ genre: 'voix', texte: 'Et sa fin.', id: 'p1', reponse: 'msg_A', suite: true });
  dire(flux.children.length === lignesAvant,
       'le debrief en retard n ouvre pas de bulle a part au milieu de la reponse suivante');
  dire(/La une, dite. Et sa fin/.test(repA.texteParle || '') && !repB.texteParle,
       'il rejoint SA reponse, pas celle qui est en train de s ecrire');
  dire(visible(repA) && visible(repB), 'et les deux reponses gardent chacune leur bouton');
  emettre({ genre: 'tour', actions: 0, texte: '' });
  emettre({ genre: 'travail', actif: false });
  emettre({ genre: 'voix', texte: 'La deux, dite.', id: 'p2', reponse: 'msg_B', suite: true });
  dire(/La deux/.test(repB.texteParle || '') && !/La deux/.test(repA.texteParle || ''),
       'la seconde recoit le sien a son tour');

  requetes.length = 0;
  bouton(repA).onclick();
  await tick(); await tick(); await tick();
  const lu = requetes.filter(r => /\/parler\/preparer$/.test(r.url))
                     .map(r => JSON.parse(r.opts.body).texte)[0] || '';
  dire(/La une, dite/.test(lu) && !/La deux/.test(lu),
       'en remontant, le bouton de la premiere lit la premiere : ' + JSON.stringify(lu));

  titre('un message glisse en plein tour : etape ou reponse, la suite le dit');
  repartir();
  emettre({ genre: 'toi', texte: 'lance' });
  emettre({ genre: 'travail', actif: true });
  emettre({ genre: 'texte', texte: 'Je regarde.', suite: true, rid: 'msg_C' });
  const enCours = dernier;
  emettre({ genre: 'toi', texte: 'au fait, pense aussi a ça' });
  emettre({ genre: 'outil', nom: 'Read', cible: 'x', id: 'oC' });
  dire(a(enCours, 'etape') && !visible(enCours) && !a(enCours, 'jamais'),
       'un outil derriere : c etait une etape, elle n a ni bouton ni signal vert');
  emettre({ genre: 'texte', texte: 'Voila, c est fait.', suite: true, rid: 'msg_D' });
  const finC = dernier;
  emettre({ genre: 'toi', texte: 'et encore un mot' });
  emettre({ genre: 'texte', texte: ' Et teste.', suite: true, rid: 'msg_D' });
  dire(/c est fait\. Et teste/.test(finC.brutMd || ''),
       'une phrase coupee par ce message se termine dans SA bulle : ' + JSON.stringify(finC.brutMd));
  emettre({ genre: 'tour', actions: 1, texte: '' });
  emettre({ genre: 'travail', actif: false });
  dire(visible(finC) && a(finC, 'jamais') && !a(finC, 'etape'),
       'et la fin du tour en fait une reponse a ecouter');
  emettre({ genre: 'outil', nom: 'Bash', cible: 'agent en fond', id: 'oF', parent: 'ag1' });
  dire(!a(finC, 'etape') && visible(finC),
       'l outil d un sous-agent qui tourne en fond ne lui reprend pas son bouton');

  titre('l historique relu : les etapes en sont, les reponses s ecoutent toutes');
  repartir();
  let n = vuJusqua + 1;
  const passe = evs => recevoir({ genre: '_histoire',
    evenements: evs.map(e => Object.assign({ n: n++, h: '09:00', passe: true }, e)) });
  passe([
    { genre: 'toi', texte: 'question 1' },
    { genre: 'texte', texte: 'Je cherche.', rid: 'h1' },
    { genre: 'outil', nom: 'Read', cible: 'a.py', id: 'oh1' },
    { genre: 'texte', texte: 'Reponse 1.', rid: 'h2', vue: true },
    { genre: 'toi', texte: 'question 2' },
    { genre: 'texte', texte: 'Reponse 2.', rid: 'h3' },
    { genre: 'systeme', texte: 'une tache de fond est finie' },
    { genre: 'texte', texte: 'Reponse 3.', rid: 'h4' },
    { genre: 'toi', texte: 'question 4' },
    { genre: 'texte', texte: 'Reponse 4.', rid: 'h5', ancienne: true },
  ]);
  const h = r => lignesRid.get(r);
  dire(a(h('h1'), 'etape') && !visible(h('h1')),
       'ce que Claude disait en travaillant n a plus l air d une reponse sans bouton');
  dire(['h2', 'h3', 'h4', 'h5'].every(r => visible(h(r))),
       'les quatre reponses ont leur bouton');
  dire(new Set(['h2', 'h3', 'h4', 'h5'].map(h)).size === 4,
       'et aucune n est fondue dans une autre, meme sans question entre les deux');
  dire(a(h('h2'), 'deja') && bouton(h('h2')).textContent === 'réécouter',
       'celle que j avais ecoutee le dit encore apres le rechargement');
  dire(a(h('h3'), 'jamais') && a(h('h4'), 'jamais') && bouton(h('h3')).textContent === 'écouter',
       'celles que je n ai jamais ecoutees m appellent');
  dire(!a(h('h5'), 'jamais') && !a(h('h5'), 'deja'),
       'celle d avant ce suivi reste neutre : on n en sait rien, on n affirme rien');

  const avantRappel = flux.children.length;
  recevoir({ genre: 'texte', texte: 'Reponse 4.', rappel: true, rid: 'h5', h: '09:00' });
  dire(flux.children.length === avantRappel,
       'le rappel du dernier echange n ecrit pas une seconde fois ce qui est a l ecran');

  titre('ecoutee : quand on l a entendue, pas quand on a appuye');
  audioSansFin = true;
  envoyes.length = 0;
  bouton(h('h3')).onclick();
  await tick(); await microtaches(); await tick();
  dire(a(h('h3'), 'jamais') && !ordresEcoute().length,
       'l appui seul ne suffit pas : un doigt qui glisse ne raye pas une reponse');
  lecteur.currentTime = 1; lecteur.ontimeupdate();
  dire(a(h('h3'), 'jamais'), 'une seconde de son non plus');
  lecteur.currentTime = 3.2; lecteur.ontimeupdate();
  dire(a(h('h3'), 'deja') && !a(h('h3'), 'jamais'), 'trois secondes, si');
  dire(bouton(h('h3')).textContent === 'réécouter', 'et le bouton le dit aussi avec un mot');
  dire(ordresEcoute().length === 1 && ordresEcoute()[0].ids.includes('h3'),
       'le PC l apprend : ' + JSON.stringify(ordresEcoute()));
  lecteur.currentTime = 4; lecteur.ontimeupdate();
  dire(ordresEcoute().length === 1, 'une seule fois, pas a chaque battement du lecteur');
  dire(a(h('h4'), 'jamais'), 'et la voisine, elle, reste a ecouter');
  couperLectureLocale(); audioSansFin = false;

  bouton(h('h4')).onclick();
  for (let i = 0; i < 6; i++) await tick();
  dire(a(h('h4'), 'deja'), 'une reponse plus courte que trois secondes compte a sa fin');

  titre('le telephone se verrouille avant de l avoir dit : ce n est pas perdu');
  dire(/h3/.test(localStorage.getItem('ecoutees-a-dire') || ''),
       'tant que le PC n a pas confirme, la page le garde');
  // La socket, pas `recevoir` : l accuse et le bonjour arrivent par le fil, comme en vrai.
  const parLeFil = d => socket.onmessage({ data: JSON.stringify(d) });
  parLeFil({ genre: 'ecoutee', accuse: true, ids: ['msg_A', 'h3', 'h4'] });
  dire(!localStorage.getItem('ecoutees-a-dire'), 'confirme, elle l oublie');
  passe([{ genre: 'toi', texte: 'q5' }, { genre: 'texte', texte: 'Reponse 5.', rid: 'h6' }]);
  fermerSock(1006);
  envoyes.length = 0;
  marquerLue(h('h6'));
  dire(!ordresEcoute().length && /h6/.test(localStorage.getItem('ecoutees-a-dire') || ''),
       'liaison coupee : rien ne part, et rien ne se perd');
  sockets.length = 0; brancher(); ouvrirSock();
  parLeFil({ genre: '_bonjour', rejoue: 0 });
  dire(ordresEcoute().some(o => o.ids.includes('h6')), 'au retour de la liaison, elle le redit');
  parLeFil({ genre: 'ecoutee', accuse: true, ids: ['h6'] });

  titre('ecoutee sur un autre appareil : elle s eteint ici aussi');
  passe([{ genre: 'toi', texte: 'q6' }, { genre: 'texte', texte: 'Reponse 6.', rid: 'h7' }]);
  dire(a(h('h7'), 'jamais'), 'pas encore entendue');
  emettre({ genre: 'ecoutee', ids: ['h7'] });
  dire(a(h('h7'), 'deja'), 'le PC dit qu elle l a ete ailleurs : le vert s eteint');
  dire(texteDeLigne(h('h7')).trim() === 'Reponse 6.',
       'et « réécouter » ne finit pas dans ce qui est lu a voix haute : '
       + JSON.stringify(texteDeLigne(h('h7'))));
  repartir();
  localStorage.removeItem('ecoutees-a-dire');
}


// ---------------------------------------------------------------------------------------
// « J ai envoye deux pieces jointes, mais on ne voit pas qu on en a envoye. »
//
// Signale le 23 novembre 2026. Les vignettes du composeur disparaissent a l envoi, donc
// apres coup rien a l ecran ne distingue « les photos sont parties avec la phrase » de
// « elles ont ete oubliees en route » — et c est exactement la question qu on se pose.
// Quelle version je tiens dans la main, et depuis quand.
// « Quand j'ouvre des conversations je n'arrive pas a savoir si je suis sur la derniere
// version ou non. » Tout etait deja calcule et publie par le pouls ; la date dormait
// derriere un clic, et sur telephone le numero lui-meme etait masque sous 420 px. Ce
// qu'on verifie ici, c'est que la pastille le DIT, sans qu'on ait rien a ouvrir.
function testerVersionEnService() {
  const b = document.getElementById('deploie');
  const pan = document.getElementById('choix-deploie');
  // Ce que le panneau PROPOSE, une fois ouvert : le seul endroit d'ou la mise a jour
  // se lance depuis qu'il n'y a plus de bouton en double dans la rangee.
  // On lit les ENFANTS reels, pas un querySelector : le banc d essai invente l element
  // manquant et le range dans les enfants, donc « est-ce qu il y a un bouton ? » y
  // repondrait toujours oui — et le test ne protegerait rien.
  const ouvrir = () => {
    pan.hidden = false; dessinerDeploiement();
    const maj = Array.from(pan.children || [])
      .filter(c => (c.className || '') === 'maj');
    // Le DERNIER : dans ce banc, `innerHTML = ''` ne vide pas `children`, donc le premier
    // est celui d'une ouverture passee — il dirait toujours ce que le bouton disait alors.
    return { html: pan.innerHTML || '', maj: maj.length ? maj[maj.length - 1] : null };
  };
  const lu = () => ({
    num: (b.querySelector('.num').textContent || ''),
    quand: (b.querySelector('.quand').textContent || ''),
    titre: b.title || '',
  });

  // --- a jour, mise en service il y a vingt minutes ---------------------------------
  const ilYA = s => Date.now() / 1000 - s;
  majDeploiement({ version: '0.45.1', version_disque: '0.45.1', commit: 'abc12345',
                   depuis: ilYA(1200), retard: 0, a_jour: true });
  let v = lu();
  dire(/^v0\.45\.1$/.test(v.num), 'la pastille dit le numero de version (' + v.num + ')');
  dire(/^\d{2}\/\d{2} \d{2}:\d{2}$/.test(v.quand),
       'et le jour et l heure de la mise en service, sans clic (' + v.quand + ')');
  dire(!b.classList.contains('vieux'), 'rien d alarmant quand c est le dernier code ecrit');
  dire(document.getElementById('maj-vite') === null,
       'et plus de second bouton gris qui redit en petit ce que la pastille dit deja');
  let o = ouvrir();
  dire(o.maj === null,
       'a jour, le panneau ne propose rien a presser : relancer pour revenir au meme '
       + 'endroit coute trente secondes et ne change rien');
  dire(!/abc12345/.test(o.html),
       'et il ne montre pas le hash du commit, qu on ne compare a rien de tete');
  dire(/dernier code écrit|dernier code ecrit/.test(o.html),
       'il repond a la seule question posee : est-ce que je tiens le dernier code');
  pan.hidden = true;
  dire(/il y a 20 min/.test(v.titre),
       'l age complet reste a portee, en infobulle (' + v.titre + ')');

  // --- du code ecrit depuis -------------------------------------------------------
  majDeploiement({ version: '0.45.1', version_disque: '0.46.0', commit: 'abc12345',
                   depuis: ilYA(1200), retard: 3, a_jour: false });
  v = lu();
  dire(/^v0\.45\.1 ↑3$/.test(v.num),
       'elle compte les commits ecrits depuis le demarrage (' + v.num + ')');
  dire(b.classList.contains('vieux'), 'et elle le dit aussi par la couleur');
  dire(/^\d{2}\/\d{2} \d{2}:\d{2}$/.test(v.quand),
       'la date reste celle de ce qui TOURNE, pas de ce qui est ecrit');
  o = ouvrir();
  dire(o.maj !== null && /mettre à jour|mettre a jour/.test(o.maj.textContent || ''),
       'du retard, donc le panneau propose de prendre le code ecrit');
  dire(/0\.46\.0/.test(o.maj.title || ''),
       'et il nomme la version qu on prendrait (' + (o.maj.title || '') + ')');
  dire(/3 commits/.test(o.html), 'en disant combien de commits separent les deux');
  pan.hidden = true;

  // --- la mise a jour demandee pendant un tour ---------------------------------------
  // Le 23 decembre 2026 elle coupait le tour ; maintenant elle l'attend, donc la page doit
  // dire que l'appui est pris en compte — meme apres etre parti et revenu.
  const debutAvant = debutTravail;
  debutTravail = Date.now();
  recevoir({ genre: 'maj', voulue: true });
  o = ouvrir();
  dire(o.maj.disabled === true && /fin de ce tour/.test(o.maj.textContent || ''),
       'demandee pendant un tour, le bouton dit quand elle se fera ('
       + (o.maj.textContent || '') + ')');
  dire(/⟳/.test(lu().num), 'et la pastille le dit sans rien ouvrir (' + lu().num + ')');
  debutTravail = null;
  o = ouvrir();
  dire(/en cours/.test(o.maj.textContent || ''), 'le tour fini, elle est en cours');
  recevoir({ genre: 'maj', voulue: false });
  o = ouvrir();
  dire(!o.maj.disabled && /mettre à jour/.test(o.maj.textContent || ''),
       'renoncee, on peut la redemander');
  dire(!/perdue/.test(o.maj.title || ''), 'et le bouton n annonce plus aucune perte');
  debutTravail = debutAvant;
  pan.hidden = true;

  // Un message laisse par une longue fermeture ne part pas seul : il offre de partir.
  recevoir({ genre: 'file', blocage: '', messages: [
    { texte: 'vieille tache', images: 0, retenu: true }, { texte: 'du jour', images: 0 }] });
  const zf = document.getElementById('file').innerHTML || '';
  dire((zf.match(/data-ordre="envoyer"/g) || []).length === 1 && /gardé/.test(zf),
       'le message garde d une ancienne fermeture offre « envoyer », et lui seul');
  recevoir({ genre: 'file', blocage: '', messages: [] });

  // --- une conversation qui vient de demarrer ---------------------------------------
  majDeploiement({ version: '0.45.1', version_disque: '0.45.1', commit: 'abc12345',
                   depuis: ilYA(10), retard: 0, a_jour: true });
  dire(/a l.instant|à l.instant/.test(lu().titre), 'une mise en service toute fraiche se dit ainsi');

  // --- l age se lit dans l unite qui convient ---------------------------------------
  for (const [secondes, attendu] of [[30, /à l.instant/], [600, /il y a 10 min/],
                                     [10800, /il y a 3 h/], [260000, /il y a 3 j/]]) {
    const r = dateDeploiement({ depuis: ilYA(secondes) });
    dire(attendu.test(r.age),
         'deployee depuis ' + secondes + ' s se lit « ' + r.age + ' »');
  }

  // --- et quand le serveur ne date rien ---------------------------------------------
  // Un agent lance par un chemin qui ne passe pas par deploiement.py, ou un pouls
  // tronque : la pastille doit se taire sur la date, pas afficher « 01/01 01:00 ».
  const rien = dateDeploiement({ version: '0.45.1' });
  dire(rien.heure === '' && rien.age === '',
       'sans date de mise en service, elle n en invente pas');
  majDeploiement({ version: '0.45.1', version_disque: '0.45.1', commit: 'abc12345',
                   retard: 0, a_jour: true });
  dire(lu().quand === '' && /^v0\.45\.1$/.test(lu().num),
       'le numero reste affiche meme sans sa date');

  // --- le panneau et la pastille ne peuvent pas diverger ------------------------------
  const d = { version: '0.45.1', version_disque: '0.45.1', commit: 'abc12345',
              depuis: ilYA(7200), retard: 0, a_jour: true };
  majDeploiement(d);
  dire((ouvrir().html).indexOf(lu().quand) >= 0,
       'le detail affiche la meme heure que la pastille, pas une seconde derivee');
  pan.hidden = true;
}

// « Semble ne pas marcher, être longue, zéro info pour voir l avancement » (28 decembre 2026).
// L agent est ferme au milieu : c est la page qui doit tenir le recit d un bout a l autre.
function testerSuiviMaj() {
  const vraiTemps = Date.now;
  let t = vraiTemps();
  Date.now = () => t;
  const passe = ms => { for (let i = 0; i < ms; i += 500) { t += 500; dernierPouls = t; ticMaj(); } };
  const bande = document.getElementById('maj-bande');
  const titre = () => document.getElementById('majb-titre').textContent;
  const dit = () => document.getElementById('majb-dit').textContent;
  const duree = () => document.getElementById('majb-duree').textContent;
  const boutons = () => suiviMaj && suiviMaj.annulable && suiviMaj.phase === 'attente';
  const ancien = t / 1000 - 9000;
  const bonjour = (depuis, plus) => socket.onmessage({ data: JSON.stringify({
    genre: '_bonjour', version: MA_VERSION, etat: 'listening', rejoue: 0,
    deploiement: { version: '1.62.0', version_disque: '1.62.0', depuis, retard: 0, a_jour: true },
    ...plus }) });
  const maj = (e, rejoue) => recevoir({ genre: 'maj', voulue: true, attend: '', quoi: '', echec: '',
                                        depuis: t / 1000, ...e }, rejoue);
  const depart = () => {
    poserSuivi(null); sockets.length = 0; brancher(); ouvrirSock();
    majDeploiement({ version: '1.61.1', version_disque: '1.62.0', depuis: ancien, retard: 2 });
    majVoulue = false;
  };
  const debutAvant = debutTravail;
  debutTravail = null;

  depart();
  lancerMiseAJour();
  dire(!bande.hidden && /vers v1\.62\.0/.test(titre()),
       'des l appui, avant toute reponse, je vois que la mise a jour est partie : ' + titre());
  maj({ attend: 'tour' });
  dire(/fini ce tour/.test(dit()) && boutons(), 'elle dit qu elle attend la fin du tour, et s annule');
  passe(20000);
  dire(duree() === '20 s', 'et le temps passe a l ecran (' + duree() + ')');
  maj({ attend: 'fond', quoi: 'la suite de tests' });
  dire(/la suite de tests/.test(dit()) && /dix minutes/.test(dit()),
       'une tache de fond la retient : je sais laquelle, et jusqu a quand');
  maj({ attend: 'tour' });
  fermerSock(1006);
  dire(suiviMaj.phase === 'attente' && /reconnexion/.test(document.getElementById('etat').textContent),
       'le reseau qui tombe pendant qu elle attend n est pas pris pour la mise a jour');
  brancher(); ouvrirSock(); maj({ attend: 'tour' }, true); bonjour(ancien);
  dire(suiviMaj.phase === 'attente', 'et au retour elle attend toujours');

  maj({ attend: '' });
  dire(/se ferme/.test(dit()) && !boutons(), 'plus rien ne la retient : elle ferme, trop tard pour annuler');
  fermerSock(1006);
  dire(/mise à jour/.test(document.getElementById('etat').textContent),
       'la coupure prevue ne s affiche pas comme une panne : '
       + document.getElementById('etat').textContent);
  echecs = 6;
  coupeDepuis = t - 30000;
  direLiaison();
  dire(document.getElementById('liaison').hidden, 'et le panneau de panne ne s ouvre pas par-dessus');
  dire(attenteRebranche() === 1000, 'on reessaie chaque seconde : attendre 12 s de plus ne sert a rien');
  passe(8000);
  brancher(); ouvrirSock();
  recevoir({ genre: 'maj', voulue: false }, true);
  bonjour(t / 1000 - 3, { etat: '' });
  dire(suiviMaj.phase === 'demarrage' && /se prépare/.test(dit()),
       'l agent neuf repond : elle est revenue, pas encore prete');
  bonjour(t / 1000 - 3);
  dire(/à jour/.test(titre()) && /1\.62\.0/.test(titre()) && duree() === 'en 8 s',
       'prete, la page le dit, avec la version et la duree : ' + titre() + ' ' + duree());
  passe(DELAI_MAJ_FINIE + 1000);
  dire(bande.hidden && !suiviMaj, 'puis elle se tait toute seule');

  depart(); lancerMiseAJour(); maj({ attend: '' }); fermerSock(1006); passe(MAJ_COUPURE_MAX + 1000);
  dire(/ratée/.test(titre()) && /rien n.est perdu/.test(dit()),
       'jamais revenue : elle le dit, au lieu de tourner sans fin');
  brancher(); ouvrirSock(); bonjour(t / 1000 - 3);
  dire(/à jour/.test(titre()), 'et si elle revient quand meme, l echec est dementi');

  depart(); lancerMiseAJour(); passe(MAJ_SILENCE + 1000);
  dire(/ratée/.test(titre()) && /pas répondu/.test(dit()), 'personne ne repond a la demande : ça se dit');

  depart(); lancerMiseAJour(); maj({ attend: 'tour' });
  recevoir({ genre: 'maj', voulue: false, echec: 'la relance n a pas pu etre programmee' });
  dire(/ratée/.test(titre()) && /programmee/.test(dit()), 'un refus arrive avec sa raison');
  depart(); lancerMiseAJour(); maj({ attend: 'tour' });
  recevoir({ genre: 'maj', voulue: false, echec: '' });
  dire(bande.hidden, 'annulee, le bandeau s en va sans crier a l echec');

  depart(); maj({ voulue: true, attend: undefined });
  dire(!bande.hidden && !boutons(),
       'un agent d avant cette version est suivi aussi, sans bouton qu il ne comprendrait pas');
  debutTravail = t; passe(1000);
  dire(suiviMaj.phase === 'attente', 'avec lui, la page devine seule qu un tour la retient');
  debutTravail = null; passe(1000);
  dire(suiviMaj.phase === 'fermeture', 'et que le tour est fini : la coupure ne la surprendra pas');
  depart(); lancerMiseAJour(); maj({ attend: 'tour' });
  brancher(); ouvrirSock(); recevoir({ genre: 'maj', voulue: false }, true); bonjour(t / 1000 - 4000);
  dire(bande.hidden, 'faite il y a une heure pendant mon absence : rien a raconter');

  depart(); lancerMiseAJour();
  dire(JSON.parse(localStorage.getItem(CLE_MAJ)).phase === 'attente',
       'recharger la page ne fait pas oublier qu elle est demandee');
  poserSuivi(null);
  dire(localStorage.getItem(CLE_MAJ) === null, 'et rien ne traine une fois finie');
  Date.now = vraiTemps;
  dernierPouls = vraiTemps(); echecs = 0; coupeDepuis = 0; majVoulue = false;
  debutTravail = debutAvant;
  sockets.length = 0; brancher(); ouvrirSock();
}

function testerJointesVues() {
  flux.innerHTML = '';
  recevoir({ genre: 'toi', texte: 'regarde ces deux captures',
             jointes: ['/home/x/.cache/claude-talk/images/a1.png',
                       '/home/x/.cache/claude-talk/images/b2.jpg'],
             n: 130000, h: '11:00' });
  const ligne = flux.children[flux.children.length - 1];
  const html = ligne.innerHTML || '';
  dire(/2 photos jointes/.test(html),
       'le message dit combien de photos sont parties avec lui');
  dire((html.match(/class="vue"/g) || []).length === 2,
       'et il en montre une vignette chacune, pas un simple compte');
  dire(/\/jointe\?c=/.test(html) && /a1\.png/.test(decodeURIComponent(html)),
       'la vignette pointe la route qui sert la photo, avec son chemin');

  recevoir({ genre: 'toi', texte: 'et celle-ci', jointes: ['/tmp/c3.png'],
             n: 130001, h: '11:01' });
  dire(/1 photo jointe/.test(flux.children[flux.children.length - 1].innerHTML || ''),
       'au singulier quand il n y en a qu une');

  recevoir({ genre: 'toi', texte: 'sans photo', n: 130002, h: '11:02' });
  dire(!/jointes-vues/.test(flux.children[flux.children.length - 1].innerHTML || ''),
       'et rien du tout quand le message partait seul');
  flux.innerHTML = '';
}


// ---- « a la suite » : le bouton change de sens avec l'etat du tour ----------------------
//
// Envoyer pendant qu'un tour travaille n'ouvrait pas un second tour : le SDK injecte le
// texte DANS celui qui tourne. La tache suivante etait lue au milieu du plan de l'ancienne,
// le bilan parlait des deux, et l'effort n'etait pas reajuste. Rien ne le disait a l'ecran.
function testerALaSuite() {
  titre('a la suite : le bouton dit ce qu il va faire, et la file se voit');
  const btn = document.getElementById('envoyer');
  const maintenant = document.getElementById('maintenant');
  const bande = document.getElementById('file');
  sockets.length = 0; envoyes.length = 0; brancher(); ouvrirSock();

  // Au repos, rien n'a change : c'est la moitie du contrat. Un bouton qui dirait « a la
  // suite » hors tour mettrait en file ce qui pouvait partir tout de suite.
  emettre({ genre: 'travail', actif: false });
  champ.value = 'range les imports';
  majEnvoyer();
  dire(btn.textContent === 'envoyer', 'hors tour, le bouton dit « envoyer » (' + btn.textContent + ')');
  dire(maintenant.hidden === true, 'et « maintenant » n a aucune raison d etre la');

  envoyes.length = 0;
  composer.onsubmit({ preventDefault() {} });
  const direct = envoyes.find(o => o.cmd === 'texte');
  dire(!!direct && direct.suite === false,
       'ce qui part hors tour part dans un tour neuf de toute facon, sans passer par la file');

  // Un tour s ouvre. Le bouton change de sens, et le DIT.
  emettre({ genre: 'travail', actif: true });
  champ.value = 'maintenant passe au panneau des quotas';
  majEnvoyer();
  dire(btn.textContent === 'a la suite' || btn.textContent === 'à la suite',
       'pendant un tour, le bouton dit « a la suite » (' + btn.textContent + ')');
  dire(/fin du tour/.test(btn.title || ''),
       'et son infobulle dit ce que ca veut dire : ' + btn.title);
  dire(maintenant.hidden === false,
       'l autre geste reste a portee, en plus petit : parfois on VEUT piloter le tour');

  envoyes.length = 0;
  composer.onsubmit({ preventDefault() {} });
  const mis = envoyes.find(o => o.cmd === 'texte');
  dire(!!mis && mis.suite === true, 'le geste du pouce met a la suite');
  dire(champ.value === '', 'et la barre se vide, comme pour un envoi ordinaire');

  // « maintenant » force l ancien comportement. Le meme chemin, un seul drapeau differe :
  // deux routes separees auraient derive l une de l autre en six mois.
  champ.value = 'non, pas ce fichier';
  envoyes.length = 0;
  maintenant.onclick();
  const force = envoyes.find(o => o.cmd === 'texte');
  dire(!!force && force.suite === false,
       '« maintenant » injecte dans le tour en cours, explicitement');

  // La file est un ETAT : la page la recoit, elle ne la fabrique pas. Le telephone se
  // verrouille pendant les vingt minutes du tour.
  emettre({ genre: 'file', total: 2, blocage: '',
            messages: [{ texte: 'reprends le bug du micro', images: 0 },
                       { texte: 'puis range les imports', images: 2 }] });
  dire(bande.hidden === false, 'ce qui attend se voit');
  dire(/reprends le bug du micro/.test(bande.innerHTML),
       'avec son texte, pas seulement un compte');
  dire(/2 images/.test(bande.innerHTML), 'et les photos qui partiront avec');
  dire((bande.innerHTML.match(/data-ordre="rendre"/g) || []).length === 2
       && (bande.innerHTML.match(/data-ordre="jeter"/g) || []).length === 2,
       'chaque message a ses deux sorties : le reprendre pour le corriger, ou le jeter');

  envoyes.length = 0;
  bande.querySelectorAll('[data-ordre="jeter"]')[1].onclick();
  const jete = envoyes.find(o => o.cmd === 'file');
  dire(!!jete && jete.ordre === 'jeter' && jete.i === 1,
       'jeter vise le bon rang — c est l agent qui tient la file, pas la page');

  // Le blocage se DIT. Une file qui reste pleine sans un mot ressemble a une panne, et on
  // renvoie le message a la main : exactement le pilotage qu on voulait eviter.
  emettre({ genre: 'file', total: 1, blocage: 'Claude attend ta reponse — la file part apres',
            messages: [{ texte: 'x', images: 0 }] });
  dire(/attend ta reponse/.test(bande.innerHTML),
       'et quand elle ne part pas, on sait pourquoi');

  emettre({ genre: 'file', total: 0, blocage: '', messages: [] });
  dire(bande.hidden === true, 'vide, le bandeau disparait');

  // Fin du tour : le bouton redevient ce qu il etait. Sans ca il garderait « a la suite »
  // et mettrait en file ce qui pouvait partir.
  champ.value = 'quelque chose';
  emettre({ genre: 'travail', actif: false });
  dire(btn.textContent === 'envoyer', 'le tour fini, le bouton redevient « envoyer »');
  dire(maintenant.hidden === true, 'et « maintenant » s en va avec lui');

  // En pause faute de quota, rien ne tourne : le bouton disait « envoyer », et la tache
  // ajoutee prenait la place de celle qui attendait de reprendre.
  emettre({ genre: 'attente_quota', actif: true, quand: 1, texte: 'reprise prevue' });
  dire(btn.textContent === 'à la suite' && /tâche en pause/.test(btn.title || ''),
       'en pause faute de quota, le bouton met a la suite (' + btn.textContent + ')');
  dire(maintenant.hidden === false, 'et « maintenant » reste possible');
  envoyes.length = 0;
  composer.onsubmit({ preventDefault() {} });
  dire((envoyes.find(o => o.cmd === 'texte') || {}).suite === true,
       'la tache ajoutee part a la suite, pas contre le mur');
  champ.value = 'autre chose';
  emettre({ genre: 'attente_quota', actif: false, quand: 0, texte: '' });
  dire(btn.textContent === 'envoyer', 'le quota revenu, le bouton redevient « envoyer »');
  champ.value = '';
}


// ---- repartir tout seul au retour du quota : l interrupteur de la conversation ----------
titre('reprise automatique : le bouton, le panneau, et ce qu ils envoient');
{
  const btn = document.getElementById('reprise'), pan = document.getElementById('choix-reprise');
  const lignes = flux.children.length;
  pan.hidden = true;                      // comme dans la page : le talon ne lit pas le HTML
  dire(!btn.classList.contains('coupee') && /repart toute seule/.test(btn.title),
       'sans rien de recu, elle est permise, comme avant');
  btn.onclick({ stopPropagation() {} });
  dire(pan.hidden === false && /aria-checked="true"/.test(pan.innerHTML),
       'le bouton ouvre le panneau, interrupteur allume');
  envoyes.length = 0;
  emettre({ genre: 'reprise_choix', active: false, ici: false, generale: true });
  dire(btn.classList.contains('coupee') && /rien ne repart tout seul/.test(btn.title),
       'coupee : le bouton le montre sans ouvrir le panneau');
  dire(/aria-checked="false"/.test(pan.innerHTML) && /prochain message/.test(pan.innerHTML),
       'le panneau ouvert suit, et dit comment relancer');
  dire(!/réglages Dev/.test(pan.innerHTML), 'sans accuser le reglage general');
  emettre({ genre: 'reprise_choix', active: false, ici: true, generale: false });
  dire(btn.classList.contains('coupee') && /aria-checked="true"/.test(pan.innerHTML)
       && /réglages Dev/.test(pan.innerHTML),
       'allumee ici mais coupee partout : le panneau dit ou aller');
  dire(flux.children.length === lignes, 'et rien de tout cela n ajoute une ligne au fil');
  emettre({ genre: 'reprise_choix', active: true, ici: true, generale: true });
  dire(!btn.classList.contains('coupee') && envoyes.length === 0,
       'recevoir un etat n en renvoie pas un autre');
  const avantSocket = socket;
  socket = new WebSocket(); socket.readyState = 1; envoyes.length = 0;
  pan.querySelectorAll('[data-reprise]')[0].onclick({ stopPropagation() {} });
  const ordre = envoyes.find(o => o.cmd === 'reprise_auto');
  dire(!!ordre && ordre.actif === false,
       'toucher l interrupteur demande de couper : ' + JSON.stringify(envoyes));
  socket = avantSocket; envoyes.length = 0;
  btn.onclick({ stopPropagation() {} });
  dire(pan.hidden === true, 'un second appui referme');

  // L heure passee reprise coupee, plus rien ne retient : le message part tout de suite, et
  // c est lui qui relance. Dire « a la suite » ferait croire qu il attend quelque chose.
  const envoyer = document.getElementById('envoyer');
  champ.value = 'reprends';
  emettre({ genre: 'attente_quota', actif: true, manquee: true, quand: 1, texte: '' });
  dire(envoyer.textContent === 'envoyer',
       'rendez-vous passe : le bouton dit « envoyer » (' + envoyer.textContent + ')');
  emettre({ genre: 'attente_quota', actif: false, quand: 0, texte: '' });
  champ.value = '';
}


// ---- le message parti de la file se lit dans le fil --------------------------------------
//
// « J ai une reponse de Claude que je peux ecouter, et ensuite directement le truc repart. Je
// n ai meme pas la partie moi, avec le message envoye. » Mesure sur cinq departs reels, le
// 23 decembre 2026 : la ligne existait, mais le debrief de la reponse precedente se disait
// apres elle et ouvrait sa propre bulle dessous — 755 px a 390 px de large. L ordre des
// evenements ci-dessous est celui de ces departs.
function testerFilDeLaSuite() {
  titre('le message parti de la file : ma ligne, sa mention, puis le travail');
  recevoir({ genre: 'vider' });
  sockets.length = 0; brancher(); ouvrirSock();
  // Le bilan chiffré (« tour ») est décoché par défaut ; un test d'avant a pu le cocher.
  const vus = () => flux.children.filter(l => l.style.display !== 'none' && l.dataset.g !== 'tour')
    .map(l => l.dataset.g);
  const depart = (texte) => {
    emettre({ genre: 'travail', actif: false });
    emettre({ genre: 'tour', actions: 3, texte: '' });
    emettre({ genre: 'file', total: 0, blocage: '', messages: [] });
    emettre({ genre: 'ordre', texte: 'message mis à la suite — il part maintenant' });
    emettre({ genre: 'toi', texte, tape: true, a_la_suite: true });
    emettre({ genre: 'travail', actif: true });
    emettre({ genre: 'voix', texte: "c'est parti." });
  };
  emettre({ genre: 'toi', texte: 'refais le bandeau', tape: true });
  dire(!/parti-suite/.test(dernier.innerHTML), 'un message envoye a la main ne porte aucune mention');
  emettre({ genre: 'travail', actif: true });
  emettre({ genre: 'texte', texte: 'Le bandeau est en place.', suite: true, rid: 'msg_S1' });
  depart('passe au panneau des quotas');
  const moi = flux.children.filter(l => l.dataset.g === 'toi').pop();
  dire(/passe au panneau des quotas/.test(moi.innerHTML) && /envoyé à la suite/.test(moi.innerHTML),
       'le message parti tout seul a sa bulle, avec « envoye a la suite »');
  emettre({ genre: 'voix', texte: 'Le bandeau, dit.', id: 'q1', reponse: 'msg_S1', suite: true });
  emettre({ genre: 'outil', nom: 'Read', cible: 'quotas.py', id: 'oS' });
  dire(vus().join(' ') === 'toi texte toi voix outil',
       'je lis : ma demande, sa reponse, mon message a la suite, « c est parti », le travail ('
       + vus().join(' ') + ')');

  // Un tour qui finit sur un outil laisse une etape, et son debrief a alors sa propre bulle.
  emettre({ genre: 'texte', texte: 'Je regarde.', suite: true, rid: 'msg_S2' });
  emettre({ genre: 'outil', nom: 'Bash', cible: 'x', id: 'oS2' });
  depart('et ensuite les imports');
  const dernierAvant = dernier;
  emettre({ genre: 'voix', texte: 'Le panneau, ', id: 'q2', reponse: 'msg_S2', suite: true });
  emettre({ genre: 'voix', texte: 'dit.', id: 'q2', reponse: 'msg_S2', suite: true });
  const lignes = flux.children;
  const bilan = lignes.findIndex(l => l.idVoix === 'q2');
  const mien = lignes.findIndex(l => /et ensuite les imports/.test(l.innerHTML));
  dire(bilan > 0 && bilan < mien,
       'un bilan dit en retard se range AVANT mon message : il parle de la reponse d avant');
  dire(lignes.filter(l => l.idVoix === 'q2').length === 1 && dernier === dernierAvant,
       'en une seule bulle, et ce qui arrive ensuite continue bien en bas du fil');
  recevoir({ genre: 'vider' });
}


// ---- la croix et les fleches : deux gestes qui n existaient qu au clavier ----------------
function testerGestesBarre() {
  titre('vider la barre, et revenir en arriere, au DOIGT');
  const croix = document.getElementById('vider-barre');
  const prec = document.getElementById('histo-prec');
  const suiv = document.getElementById('histo-suiv');
  sockets.length = 0; envoyes.length = 0; brancher(); ouvrirSock();
  localStorage.removeItem(HISTO_CLE);
  histo.length = 0; histoPos = -1;
  emettre({ genre: 'travail', actif: false });

  champ.value = '';
  majEnvoyer();
  dire(croix.hidden === true, 'rien dans la barre : pas de croix');
  dire(prec.hidden === true, 'aucun historique : pas de fleche non plus');

  champ.value = 'une premiere phrase dictee de travers';
  majEnvoyer();
  dire(croix.hidden === false, 'des qu il y a du texte, la croix est la');
  dire(champ.classList.contains('a-gestes') || champ.classList.contains('a-gestes-2'),
       'et le champ lui fait de la place : sans ca le texte passerait DESSOUS');

  // LE point du geste : la croix ne detruit pas, elle range. C est ce qui rend l absence
  // de confirmation defendable — une fausse manoeuvre se rattrape d un appui.
  croix._declenche('click', { preventDefault() {} });
  dire(champ.value === '', 'un appui vide toute la barre');
  dire(histo[0] === 'une premiere phrase dictee de travers',
       'mais le texte est RANGE dans l historique, pas detruit');
  dire(envoyes.some(o => o.cmd === 'barre_vide'),
       'et l agent l apprend, sinon il croit qu un texte attend encore une relecture');
  dire(croix.hidden === true, 'la croix s en va avec le texte');
  dire(prec.hidden === false, 'et la fleche de retour apparait : il y a maintenant ou revenir');

  prec._declenche('click', { preventDefault() {} });
  dire(champ.value === 'une premiere phrase dictee de travers',
       'un appui sur la fleche recupere tout ce qu on venait d effacer');
  dire(suiv.hidden === false, 'en remontant, on peut aussi redescendre');
  dire(croix.hidden === true,
       'la croix cede sa place a « revenir au brouillon » : les deux ne coexistent jamais, '
       + 'sinon un bouton glisserait sous le doigt entre deux appuis');

  suiv._declenche('click', { preventDefault() {} });
  dire(champ.value === '', 'et on redescend au brouillon qu on avait laisse');

  // Plusieurs messages, c est la demande telle qu elle a ete faite : « conserver un
  // historique de plusieurs messages envoyes ».
  histo.length = 0; histoPos = -1;
  champ.value = 'un'; composer.onsubmit({ preventDefault() {} });
  champ.value = 'deux'; composer.onsubmit({ preventDefault() {} });
  champ.value = 'trois'; composer.onsubmit({ preventDefault() {} });
  champ.value = ''; majEnvoyer();
  prec._declenche('click', { preventDefault() {} });
  dire(champ.value === 'trois', 'un appui remonte au dernier message envoye');
  prec._declenche('click', { preventDefault() {} });
  prec._declenche('click', { preventDefault() {} });
  dire(champ.value === 'un', 'trois appuis remontent trois messages');
  dire(prec.hidden === true, 'arrive au bout, la fleche disparait plutot que de ne rien faire');
  suiv._declenche('click', { preventDefault() {} });
  dire(champ.value === 'deux', 'et l autre fleche redescend');
  champ.value = ''; histoPos = -1; majEnvoyer();
}


    testerLecture()
      .then(testerEcouteHistorique)
      .then(testerRelaisVocal)
      .then(testerMicroApresRetour)
      .then(testerPiecesJointes)
      .then(testerEcritEnMorceaux)
      .then(testerLiaisonQuiNAboutitPas)
      .then(testerReouverture)
      .then(testerBandeauLecture)
      .then(testerQuestionnaire)
      .then(testerAudioToujours)
      .then(testerLongMessage)
      .then(testerAttenteReponse)
      .then(testerEtatCoherent)
      .then(testerUnTourUneEcoute)
      .then(testerPropositions)
      .then(testerCopie)
      .then(testerJointesVues)
      .then(testerALaSuite)
      .then(testerFilDeLaSuite)
      .then(testerGestesBarre)
      .then(testerEcoutees)
      .then(testerVersionEnService)
      .then(testerSuiviMaj)
      .then(testerRecit)
      .catch(e => { console.error('  ECHEC asynchrone : ' + (e && e.stack || e)); ok = false; })
      .then(() => {
        console.log('\n' + faits + ' verifications — ' + (ok ? 'TOUT VERT' : 'DES ECHECS'));
        process.exit(ok ? 0 : 1);
      });
  }, 30);
}, 10);
