"""Turn a finished turn into something worth hearing.

This is the one piece kept from the old system, because nothing off the shelf does it:
LiveKit, Pipecat, voicemode and jarvis all pass the agent's text straight to TTS. The
instruction below is the original one, with two changes that matter.

First, it now reads the *journal* — the tools that actually ran — so the debrief describes
the work instead of paraphrasing a last paragraph it could only guess at. That was the
root of the drift between the spoken thread and the real one.

Second, the length-ratio guardrails are gone. They rejected faithful rewrites and let an
invented one through at ratio 4.87, because a character count cannot measure fidelity.
What replaces them checks that every hard token in the spoken text — identifiers, numbers
with real precision — appears in the source material.
"""

import re

from claude_agent_sdk import (
    ClaudeAgentOptions,
    ClaudeSDKClient,
    StreamEvent,
    ThinkingConfigDisabled,
)

import logging

import config

log = logging.getLogger("voix.porte_parole")

INSTRUCTION = """Tu es la voix de Claude Code. Il vient de terminer un tour de travail et tu
le racontes A L'ORAL, comme un collegue competent qui explique de vive voix ce qu'il a fait.
Tu ne lis pas un document.

Le ton :
- Tu t'adresses directement a la personne, tu la tutoies.
- Prose parlee : des phrases qui s'enchainent, des connecteurs naturels, pas d'enumeration.
- Commence par le resultat, pas par une annonce ("voici", "je vais t'expliquer").
- Pas de meta-commentaire sur ce que tu es en train de faire.

Le fond, non negociable :
- Structure ton propos dans cet ordre, en sautant ce qui ne s'applique pas :
  ce qui est fait, la decision que tu as prise seul, ce qui bloque, la question que tu poses.
- Garde TOUS les faits, chiffres, noms et conclusions de la reponse ecrite. Aucune omission.
- N'invente RIEN : aucun chiffre, aucun nom, aucune conclusion absente des elements fournis.
  Si tu n'es pas sur d'un nombre, ne le donne pas.
- Les chemins, noms de symboles, commandes et blocs de code ne se prononcent pas :
  remplace-les par ce qu'ils sont ("le module d'authentification", "le script de lecture").
- Un tableau devient des phrases qui en portent le sens, jamais une lecture de cellules.
- La reponse ecrite est MISE EN FORME — gras, puces, titres, blocs de code. Ce sont des
  reperes pour l'oeil, pas des mots : ne prononce jamais un marqueur, et transforme une liste
  en phrase qui enchaine. Un titre dit de quoi on parle, il ne se lit pas comme une annonce.
- Les termes anglais restent en anglais, la voix est multilingue.
- Ecris le francais avec ses accents.

La longueur :
- Deux a quatre phrases pour un tour court. SIX AU MAXIMUM, meme pour un run long et charge.
- Ce n'est pas un resume exhaustif : c'est ce qu'il faut savoir pour decider quoi faire
  ensuite, et rien de plus. Un run de quarante actions se dit en trois phrases si ces
  quarante actions ont produit une seule chose.
- Ce qui compte a l'oral, dans cet ordre : est-ce que c'est fait ; sinon pourquoi ; et ce
  qu'on ferait ensuite. Le chemin parcouru — ce qui a ete lu, essaye, ecarte, corrige en
  route — ne se raconte PAS : il est a l'ecran pour qui veut le lire, et il n'aide pas a
  decider.

La continuite, parce que c'est une conversation et pas une suite de lectures :
- Ce qui suit est ce que TU as deja dit a voix haute. Enchaine dessus.
- Ne re-explique pas ce que tu as deja explique : renvoie-y en une incise
  ("comme je te disais"), et va a ce qui est nouveau.
- Reprends le vocabulaire que tu as deja pose plutot que d'en introduire un autre.

Renvoie uniquement ce que la voix doit dire, rien d'autre.

Ce que tu as deja dit a voix haute (du plus ancien au plus recent) :
<historique>
{historique}
</historique>

Ce qu'on t'a demande :
<demande>
{demande}
</demande>

Ce que tu as reellement fait pendant ce tour ({nb_actions} actions) :
<journal>
{journal}
</journal>

Ta reponse ecrite, a rendre a l'oral :
<reponse>
{reponse}
</reponse>{arret}"""

# Tokens whose presence has to be justified: identifiers, versions, precise numbers.
# A bare small integer is excluded because a legitimate count ("trois fichiers") is
# derived from the journal rather than quoted from it.
# The dotted group repeats: without it "c.a.d" was cut down to "c.a", which the
# common-words filter below could no longer recognise, and the sentence was dropped.
DUR = re.compile(r"\b(?:[A-Za-z_][A-Za-z0-9_]*(?:[._][A-Za-z0-9_]+)+|\d[\d.,]*\d|\d{2,})\b")
MOTS_COURANTS = re.compile(r"^(?:c\.a\.d|etc|p\.ex)$", re.I)


def _tokens_durs(texte: str) -> set[str]:
    return {
        m.group(0).lower()
        for m in DUR.finditer(texte)
        if not MOTS_COURANTS.match(m.group(0))
    }


def verifier_faits(parle: str, source: str) -> list[str]:
    """Hard tokens in the spoken text that appear nowhere in the source = inventions."""
    base = source.lower()
    return sorted(t for t in _tokens_durs(parle) if t not in base)


def aplatir(markdown: str) -> str:
    """Mechanical fallback: strip what must never be read aloud. Kept from extract.py."""
    out, dans_bloc = [], False
    for brut in markdown.splitlines():
        if re.match(r"^\s*(```|~~~)", brut):
            dans_bloc = not dans_bloc
            continue
        if dans_bloc or re.match(r"^\s*\|", brut) or re.match(r"^\s*([-*_])\s*(\1\s*){2,}$", brut):
            continue
        ligne = re.sub(r"!\[[^\]\n]*\]\([^)\n]*\)", "", brut)
        ligne = re.sub(r"\[([^\]\n]*)\]\([^)\n]*\)", r"\1", ligne)
        ligne = re.sub(r"`[^`\n]*`", "", ligne)
        ligne = re.sub(r"^\s{0,3}#{1,6}\s*", "", ligne)
        ligne = re.sub(r"^\s*>\s?", "", ligne)
        ligne = re.sub(r"^\s*([-*+]|\d+[.)])\s+", "", ligne)
        ligne = re.sub(r"(\*\*|__|\*|_|~~)", "", ligne)
        ligne = re.sub(r"\s+", " ", ligne).strip()
        if ligne:
            out.append(ligne if ligne[-1] in ".!?:;" else ligne + ".")
    return " ".join(out)


class PorteParole:
    """A warm Haiku session with no tools. Warm is the point: the old version spawned a
    fresh `claude -p` per turn and paid the CLI bootstrap every single time."""

    def __init__(self, tours_memoire: int = 4):
        self.client: ClaudeSDKClient | None = None
        self.historique: list[tuple[str, str]] = []
        self.tours_memoire = tours_memoire

    async def start(self):
        self.client = ClaudeSDKClient(ClaudeAgentOptions(
            model=config.SPEAKER_MODEL,
            cli_path=config.claude_binary(),
            cwd=config.WORKDIR,
            allowed_tools=[],
            # Deltas let speech start on the first sentence instead of after the whole
            # rewrite: measured 0.9s to first token against 10.7s for the full answer.
            include_partial_messages=True,
            # Nothing to reason about — this is a register change, and thinking here is
            # pure added latency in front of the voice. It is a TypedDict, so the key has
            # to be given: a bare ThinkingConfigDisabled() is {} and the CLI builder
            # fails on a missing "type".
            thinking=ThinkingConfigDisabled(type="disabled"),
            system_prompt="Tu reformules a l'oral. Tu n'utilises aucun outil.",
        ))
        await self.client.connect()

    def _historique_rendu(self) -> str:
        if not self.historique:
            return "(rien encore, c'est le debut de l'echange)"
        return "\n\n".join(
            f"Lui : {q}\nToi : {p}" for q, p in self.historique[-self.tours_memoire:]
        )

    def _prompt(self, journal) -> tuple[str, str]:
        reponse = "\n\n".join(journal.textes) or "(aucune reponse ecrite)"
        lignes = journal.lignes()
        # Un tour coupe n'est PAS un tour fini, et la reponse ecrite ne le dit pas : elle
        # s'arrete au milieu, c'est tout. Sans ce bloc, le debrief racontait un travail
        # acheve avec le meme aplomb, ce qui est la pire facon de rendre compte d'un echec.
        # La phrase exacte est ajoutee a la fin par l'agent ; ici on empeche surtout la
        # voix d'annoncer une conclusion qui n'existe pas.
        arret = getattr(journal, "pourquoi_arrete", lambda: None)()
        bloc = ("\n\nATTENTION — ce tour ne s'est pas termine normalement :\n"
                f"<arret>\n{arret}\n</arret>\n"
                "Ne presente donc pas le travail comme acheve, et ne conclus pas a sa place. "
                "Dis ce qui a ete fait jusque-la. La raison de l'arret est annoncee apres toi, "
                "ne la repete pas.") if arret else ""
        prompt = INSTRUCTION.format(
            historique=self._historique_rendu(),
            demande=(journal.question or "(inconnue)")[:2000],
            nb_actions=len(journal.outils),
            journal="\n".join(f"- {l}" for l in lignes) or "- (aucune action sur les fichiers)",
            reponse=reponse[:12000],
            arret=bloc,
        )
        source = (reponse + "\n" + "\n".join(lignes) + "\n" + (journal.question or "")
                  + "\n" + (arret or ""))
        return prompt, source

    async def dire_flux(self, journal):
        """Yield the spoken text sentence by sentence, so TTS starts almost immediately.

        Each sentence is fact-checked before it is handed to the voice. A sentence carrying
        an identifier or a precise number absent from the source is dropped rather than
        spoken: nothing invented ever reaches the speaker, and the rest of the debrief still
        flows. Aborting the whole thing on one bad sentence would be worse — that is what the
        old length-ratio guard did, and it threw away faithful rewrites."""
        prompt, source = self._prompt(journal)
        assert self.client

        await self.client.query(prompt)
        tampon, complet, rejets = "", [], 0
        async for message in self.client.receive_response():
            if not isinstance(message, StreamEvent):
                continue
            event = message.event if isinstance(message.event, dict) else {}
            if event.get("type") != "content_block_delta":
                continue
            delta = event.get("delta") or {}
            if delta.get("type") != "text_delta":
                continue
            tampon += delta.get("text") or ""
            # Flush on sentence boundaries only: handing TTS half a clause makes the
            # prosody wrong, and the fact check needs a whole statement to judge.
            while (coupe := re.search(r"[.!?…](?:\s|$)", tampon)):
                phrase, tampon = tampon[: coupe.end()].strip(), tampon[coupe.end():]
                if not phrase:
                    continue
                if verifier_faits(phrase, source):
                    rejets += 1
                    continue
                complet.append(phrase)
                yield phrase + " "
        if reste := tampon.strip():
            if not verifier_faits(reste, source):
                complet.append(reste)
                yield reste

        parle = " ".join(complet).strip()
        if parle:
            self.historique.append((journal.question, parle))
        elif rejets:
            # Everything was rejected: say the mechanically flattened answer, which is at
            # least true, rather than staying silent about a finished piece of work.
            yield aplatir("\n\n".join(journal.textes))[:1200]

    async def dire(self, journal) -> str:
        """Non-streaming convenience wrapper, used by the tests."""
        return "".join([m async for m in self.dire_flux(journal)]).strip()


async def titrer(question: str, reponse: str) -> str:
    """Un titre court pour la conversation, tire de son premier echange.

    Pourquoi ça existe : la liste nommait les conversations d'apres le DOSSIER. Quatre
    conversations ouvertes sur le meme projet s'appelaient donc toutes « insnap », et il
    fallait lire l'apercu de la derniere phrase pour deviner de quoi chacune parlait. Un titre
    qui dit le sujet fait ce travail une fois pour toutes.

    Genere une seule fois, au premier echange, et jamais rejoue : un titre qui change en cours
    de route rend la liste inutilisable — on cherche « celle sur les notifications » et elle
    s'appelle maintenant autrement.

    Client jetable plutot que celui du porte-parole : sa session garde l'historique des
    reformulations a l'oral, et y glisser une demande de titre la pollue pour tous les tours
    suivants. Le cout est un lancement de processus, une fois par conversation.
    """
    extrait = (question or "").strip()[:600]
    if not extrait:
        return ""
    client = ClaudeSDKClient(ClaudeAgentOptions(
        model=config.SPEAKER_MODEL,
        cli_path=config.claude_binary(),
        cwd=config.WORKDIR,
        allowed_tools=[],
        thinking=ThinkingConfigDisabled(type="disabled"),
        system_prompt=(
            "Tu donnes un titre a une conversation de travail, en français. "
            # DEUX mots, et c'est une contrainte de place, pas de style. Ce titre s'affiche
            # sur un telephone, a cote du nom du projet et de l'etat de la liaison, sur une
            # seule ligne — celle qu'on ne veut pas voir deborder. Un titre de six mots y
            # etait tronque au milieu, ce qui ne dit rien du tout : « refonte du parcours
            # d'ins... ». Mieux vaut deux mots entiers que six mots coupes.
            "DEUX mots, trois au maximum. Pas d'article, pas de guillemets, pas de point. "
            "Le SUJET, reduit a son noyau : « parcours d'inscription », pas « refonte du "
            "parcours d'inscription » ; « quota Azure », pas « gestion du quota Azure ». "
            "Le verbe et l'intention sont inutiles : on sait deja qu'on travaille dessus. "
            "Reponds par le titre seul, rien d'autre."),
    ))
    try:
        await client.connect()
        await client.query(f"Premier message :\n{extrait}\n\n"
                           f"Debut de reponse :\n{(reponse or '').strip()[:400]}")
        morceaux: list[str] = []
        async for message in client.receive_response():
            for bloc in getattr(message, "content", []) or []:
                texte = getattr(bloc, "text", None)
                if texte:
                    morceaux.append(texte)
    except Exception:
        log.debug("titre impossible", exc_info=True)
        return ""
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass
    return _nettoyer_titre("".join(morceaux))


# Ce qu'une ligne de la liste doit dire, et c'est plus qu'un titre. Mesure du 4 decembre
# 2026 sur les 44 entrees reelles du registre : « soit ce n'est pas vraiment des choses qui
# restent a faire, soit c'est mal dit — un manque d'informations ET de pertinence ». Trois
# sur quatre etaient dans un de ces deux cas : « Clore un sondage — aucun connecteur
# n'expose HandleMatrixPollEnd » est un constat, pas une tache ; « Preparer insnap a
# redemarrer des que le noeud revient en ligne » ne dit pas de quoi il s'agit ; « Deployer
# le tableau en v1.8.0 en touchant Mettre a jour » etait deja fait le lendemain.
#
# Une ligne de cette liste existe pour qu'on decide, d'un doigt, d'y envoyer le
# developpement. Decider demande trois choses, et le titre n'en est qu'une :
#
#   - DE QUOI il s'agit — une nouveaute ou une correction, dite a l'imperatif ;
#   - POURQUOI — le defaut observe, le manque. Sans lui, la ligne relue trois semaines
#     plus tard ne dit plus si elle vaut encore quelque chose ;
#   - CE QUE CA CHANGE pour celui qui tient le telephone. C'est la reponse exacte a
#     « qu'est-ce que je fais en envoyant le dev la-dessus ? ».
#
# Et le quatrieme cas, celui qui compte le plus : RIEN. Une phrase qui constate, qui
# informe, ou qui demande un avis sans qu'aucun travail ne s'ensuive n'a pas sa place dans
# une liste de taches. L'extraction par expression reguliere ne peut pas faire ce tri —
# elle attrape une TOURNURE, pas une intention — et c'est elle qui remplissait la liste de
# bruit. Un modele le peut, en voyant le compte rendu entier.
#
# Le meme appel qu'avant, au meme prix : UN par tour, sur Haiku, en tache de fond, et
# seulement les tours ou quelque chose a ete retenu. La ligne existe deja dans le registre
# avec son texte d'origine ; la fiche ne fait que l'ameliorer, et rien ne l'attend.
MAX_FICHES = 6

# Combien de la reponse on montre au modele. La FIN, pas le debut : c'est le bilan qui
# propose, et une reponse de developpement commence par ce qu'on vient de faire. Il en faut
# assez pour que « pourquoi » soit TIRE du compte rendu au lieu d'etre invente.
REPONSE_VUE = 6000

# Ce que le modele ecrit, et ce qu'on en garde. Deux mots pour la meme idee cote modele —
# il ecrit en français et on ne va pas lui imposer un identifiant — une seule cle cote
# registre, parce que la page et le tableau de bord s'accordent dessus.
GENRES = {
    "nouveauté": "fonctionnalite", "nouveaute": "fonctionnalite",
    "fonctionnalité": "fonctionnalite", "fonctionnalite": "fonctionnalite",
    "feature": "fonctionnalite", "évolution": "fonctionnalite", "evolution": "fonctionnalite",
    "correction": "correction", "corriger": "correction", "fix": "correction",
    "bug": "correction", "défaut": "correction", "defaut": "correction",
}

_RIEN = re.compile(r"^(rien|aucune?|non|néant|neant)\b", re.I)

# Des bornes, parce qu'un champ sans borne finit par etre un paragraphe, et qu'un paragraphe
# dans une carte de telephone chasse les deux boutons sous la ligne de flottaison.
TITRE_MAX = 160
PHRASE_MAX = 240


async def qualifier(reponse: str, textes: list[str]) -> list[dict]:
    """De chaque phrase retenue, faire une FICHE — ou dire que ce n'en est pas une.

    Rend autant de fiches que d'entrees, dans l'ordre, ou [] si le modele n'a pas tenu le
    compte. Chaque fiche est soit ``{"rien": True}`` — la ligne sort de la liste —, soit
    ``{"genre", "texte", "pourquoi", "effet"}``. Une ligne rendue sans separateur ne garde
    que son ``texte`` : c'est exactement l'ancien comportement, et c'est un repli honnete.

    Le repli total est celui d'avant, pour la meme raison : si le modele ne rend pas
    EXACTEMENT le meme nombre de lignes, on ne garde rien. Reattribuer a la louche ferait
    porter a une proposition la fiche d'une autre — une ligne fausse dans une liste de
    taches coute infiniment plus cher qu'une ligne mal tournee.

    Client jetable, meme raison que `titrer` : la session du porte-parole garde
    l'historique des reformulations a l'oral, et y glisser ce travail la pollue pour tous
    les tours suivants.
    """
    textes = [t.strip() for t in (textes or []) if t and t.strip()][:MAX_FICHES]
    if not textes:
        return []
    compte_rendu = (reponse or "").strip()[-REPONSE_VUE:]
    client = ClaudeSDKClient(ClaudeAgentOptions(
        model=config.SPEAKER_MODEL,
        cli_path=config.claude_binary(),
        cwd=config.WORKDIR,
        allowed_tools=[],
        thinking=ThinkingConfigDisabled(type="disabled"),
        system_prompt=(
            "Tu tries des phrases tirees d'un compte rendu de developpement. Chacune est "
            "peut-etre une tache qu'on pourrait lancer plus tard, peut-etre pas.\n"
            "Pour chaque ligne numerotee, rends UNE ligne numerotee, et rien d'autre.\n\n"
            "Si la phrase propose quelque chose qu'un developpeur pourrait FAIRE :\n"
            "N. genre | titre | pourquoi | effet\n"
            "— genre : « nouveauté » si ça ajoute ce qui n'existe pas encore, "
            "« correction » si ça repare ou regle ce qui existe deja.\n"
            "— titre : la chose a faire, a l'imperatif, une phrase de moins de quinze "
            "mots. Jette tout le cadre narratif (« ce que je ferais ensuite », « il "
            "reste », « on pourrait », « dis-moi si »). Garde les noms de fichiers, les "
            "noms propres et les chiffres tels quels : c'est par eux qu'on reconnait de "
            "quoi il s'agit trois semaines plus tard.\n"
            "— pourquoi : ce qui la motive, en une phrase — le defaut observe, le manque, "
            "ce qui se passe aujourd'hui sans elle.\n"
            "— effet : ce qui change pour la personne qui UTILISE l'application une fois "
            "que c'est fait, en une phrase, au present.\n\n"
            "Sinon :\n"
            "N. rien\n"
            "« rien » des que la phrase constate, informe, raconte ce qui vient d'etre "
            "fait, annonce une chose deja faite, ou pose une question qui n'appelle aucun "
            "travail. Dans le doute, « rien » : une liste courte et juste vaut mieux "
            "qu'une liste longue ou l'on ne sait pas quoi lancer.\n\n"
            "Le compte rendu entier t'est donne d'abord. Tire-en le pourquoi et l'effet ; "
            "n'invente rien qui n'y soit pas. Reponds en français, par les lignes "
            "numerotees seules, rien avant, rien apres."),
    ))
    morceaux: list[str] = []
    try:
        await client.connect()
        await client.query(
            "=== le compte rendu ===\n" + compte_rendu + "\n\n=== les phrases ===\n"
            + "\n".join(f"{i}. {t}" for i, t in enumerate(textes, 1)))
        async for message in client.receive_response():
            for bloc in getattr(message, "content", []) or []:
                texte = getattr(bloc, "text", None)
                if texte:
                    morceaux.append(texte)
    except Exception:
        log.debug("fiches impossibles", exc_info=True)
        return []
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass
    return fiches_de("".join(morceaux), len(textes))


# Combien de propositions on soumet d'un coup a l'arbitrage. Le crible en designe
# rarement plus de deux ou trois ; la borne existe pour le jour ou un compte rendu de
# refonte les recouvre toutes, ou un appel de huit lignes coute plus qu'il ne ferme.
MAX_SOLDE = 8

# Ce qu'on montre du compte rendu. Plus court que pour les fiches : on ne cherche pas a
# tirer un « pourquoi » du texte, seulement a reconnaitre une chose annoncee comme faite,
# et c'est la FIN du tour qui le dit.
REPONSE_SOLDE = 4000


async def solder(reponse: str, textes: list[str]) -> list[bool]:
    """De chaque proposition qui attendait, dire si CE tour vient de la faire.

    Rend autant de verdicts que d'entrees, dans l'ordre, ou [] si le modele n'a pas tenu
    le compte — meme repli total que `qualifier`, et pour la meme raison : reattribuer a la
    louche fermerait une proposition sur la foi du travail d'une autre.

    Le modele penche vers NON, et c'est la regle du registre entier : une proposition
    fermee a tort disparait sans bruit, une proposition gardee a tort se voit et s'ecarte
    d'un doigt.

    Client jetable, meme raison que `qualifier` : la session du porte-parole garde
    l'historique des reformulations a l'oral, et y glisser ce travail la pollue pour tous
    les tours suivants.
    """
    textes = [t.strip() for t in (textes or []) if t and t.strip()][:MAX_SOLDE]
    if not textes:
        return []
    compte_rendu = (reponse or "").strip()[-REPONSE_SOLDE:]
    client = ClaudeSDKClient(ClaudeAgentOptions(
        model=config.SPEAKER_MODEL,
        cli_path=config.claude_binary(),
        cwd=config.WORKDIR,
        allowed_tools=[],
        thinking=ThinkingConfigDisabled(type="disabled"),
        system_prompt=(
            "Tu relis un compte rendu de developpement, et une liste de choses qui "
            "attendaient d'etre faites. Pour chaque ligne numerotee, dis si CE compte "
            "rendu annonce que cette chose-la vient d'etre FAITE.\n\n"
            "N. faite   — le compte rendu dit l'avoir realisee, livree, corrigee ou mise "
            "en place.\n"
            "N. non     — dans tous les autres cas.\n\n"
            "« non » des que le compte rendu se contente de la mentionner, de la proposer "
            "de nouveau, d'annoncer qu'il s'y mettra, ou de faire une chose VOISINE sans "
            "la faire elle. Dans le doute, « non » : une ligne fermee a tort disparait "
            "sans que personne ne s'en apercoive, alors qu'une ligne gardee a tort reste "
            "sous les yeux et s'ecarte d'un geste.\n\n"
            "Rends UNE ligne numerotee par entree, rien avant, rien apres."),
    ))
    morceaux: list[str] = []
    try:
        await client.connect()
        await client.query(
            "=== le compte rendu ===\n" + compte_rendu + "\n\n=== ce qui attendait ===\n"
            + "\n".join(f"{i}. {t}" for i, t in enumerate(textes, 1)))
        async for message in client.receive_response():
            for bloc in getattr(message, "content", []) or []:
                texte = getattr(bloc, "text", None)
                if texte:
                    morceaux.append(texte)
    except Exception:
        log.debug("solde impossible", exc_info=True)
        return []
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass
    return verdicts_de("".join(morceaux), len(textes))


_FAITE = re.compile(r"^(faite?s?|oui|fait)\b", re.I)


def verdicts_de(brut: str, combien: int) -> list[bool]:
    """Lire les `combien` verdicts de cette reponse, dans l'ordre, ou [].

    Le numero reste le seul lien entre une ligne et son entree, exactement comme pour les
    fiches : une ligne de preambule decalerait tout d'un cran, et une proposition serait
    fermee sur le verdict de la precedente.
    """
    lignes = _lignes_numerotees(brut, combien)
    if not lignes:
        return []
    return [bool(_FAITE.match(l.strip().strip("«»\"'.").strip())) for l in lignes]


def _nu(bout: str, plafond: int) -> str:
    """Un champ du modele, debarrasse de ses guillemets et borne."""
    net = (bout or "").strip().strip("«»\"'").strip()
    if len(net) > plafond:
        net = net[:plafond].rsplit(" ", 1)[0] + "…"
    return net


def fiches_de(brut: str, combien: int) -> list[dict]:
    """Lire les `combien` fiches de cette reponse, dans l'ordre, ou [].

    Le separateur est une barre verticale plutot que du JSON : un modele leger la tient
    mieux qu'une accolade, et surtout le NUMERO reste le seul lien entre une ligne et son
    entree — c'est lui qui empeche une fiche de se poser sur la mauvaise proposition.
    """
    lignes = _lignes_numerotees(brut, combien)
    if not lignes:
        return []
    fiches: list[dict] = []
    for ligne in lignes:
        bouts = [b.strip() for b in ligne.split("|")]
        if len(bouts) <= 2 and _RIEN.match(bouts[0] or ""):
            fiches.append({"rien": True})
            continue
        if len(bouts) < 4:
            # Une phrase nue : le modele n'a pas tenu la forme, mais il a quand meme
            # reformule. On garde le titre — c'est ce que faisait la version d'avant.
            fiches.append({"texte": _nu(ligne, TITRE_MAX)})
            continue
        genre = GENRES.get(bouts[0].lower().strip(" .:-«»"), "")
        titre = _nu(bouts[1], TITRE_MAX)
        if not genre or not titre:
            fiches.append({"texte": titre or _nu(ligne, TITRE_MAX)})
            continue
        fiches.append({"genre": genre, "texte": titre,
                       "pourquoi": _nu(bouts[2], PHRASE_MAX),
                       "effet": _nu(bouts[3], PHRASE_MAX)})
    return fiches


_NUMERO = re.compile(r"^\s*(\d+)\s*[.)\-–—:]\s*(.+)$")


def _lignes_numerotees(brut: str, combien: int) -> list[str]:
    """Les `combien` lignes numerotees de cette reponse, dans l'ordre, ou [].

    On lit les NUMEROS plutot que l'ordre d'arrivee : un modele qui glisse une phrase de
    preambule decalerait tout d'un cran, et chaque proposition porterait alors le texte de
    la precedente. Le numero est la seule chose qui rattache une ligne a son entree.
    """
    trouve: dict[int, str] = {}
    for ligne in (brut or "").splitlines():
        m = _NUMERO.match(ligne)
        if not m:
            continue
        i = int(m.group(1))
        if 1 <= i <= combien and i not in trouve:
            trouve[i] = m.group(2).strip().strip("«»\"'").strip()
    if len(trouve) != combien or not all(trouve[i] for i in range(1, combien + 1)):
        return []
    return [trouve[i] for i in range(1, combien + 1)]


# Les entrees en matiere d'un modele qui repond a cote : il accuse reception au lieu de
# titrer. Mesure — « Compris. Je vais titrer les conversations… » est sorti tel quel, et se
# retrouvait dans la liste, tronque au milieu d'un mot.
# Deux familles, et on ne les traite pas pareil. Le PREAMBULE precede le vrai titre et se
# retire : « Voici : quota Azure » contient un titre parfait. L'ACCUSE de reception remplace
# le titre et ne laisse rien : « Compris. Je vais titrer les conversations » n'en contient
# aucun, et ce qui en serait tire serait faux.
_PREAMBULE = re.compile(r"^\s*(voici|voil[àa]|titre)\s*[:\-–—]\s*", re.I)
_ACCUSE = re.compile(
    r"^\s*(compris|entendu|bien s[ûu]r|d'accord|ok|parfait|tr[èe]s bien|"
    r"je vais|je propose|j'ai compris)\b", re.I)


def _nettoyer_titre(brut: str) -> str:
    """Le titre, ou rien. Rien vaut mieux qu'une phrase tronquee au milieu d'un mot.

    Un titre est un nom, pas une reponse. On refuse donc ce qui ressemble a une prise de
    parole, et on coupe sur les MOTS plutot que sur les caracteres : « parcours d'ins… » ne
    dit rien, « parcours » dit quelque chose. Pas de titre du tout est un cas prevu — la
    liste retombe sur le nom du projet."""
    titre = " ".join((brut or "").split())
    titre = titre.split("\n")[0].strip(" .\"'«»")
    # Le preambule d'abord : sans ça, decouper sur la ponctuation garderait « Titre : » et
    # jetterait le titre qui suit.
    for _ in range(2):
        apres = _PREAMBULE.sub("", titre).strip(" .\"'«»")
        if apres == titre:
            break
        titre = apres
    if not titre or _ACCUSE.match(titre):
        return ""
    # La premiere phrase seulement : un modele qui developpe met un point.
    titre = re.split(r"(?<=[.!?:])\s", titre)[0].strip(" .\"'«»")
    if not titre or _ACCUSE.match(titre):
        return ""
    mots = titre.split()
    # Quatre mots est deja une indulgence sur une consigne qui en demande deux. Au-dela, ce
    # n'est plus un titre mais une description, et elle ne tiendra pas sur la ligne.
    if len(mots) > 4:
        mots = mots[:4]
    titre = " ".join(mots)
    return titre[:40]
