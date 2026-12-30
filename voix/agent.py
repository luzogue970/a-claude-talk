"""Voice front end: LiveKit Agents drives the conversation, Claude Code does the work.

Why LiveKit rather than the hand-rolled loop it replaces:

- End-of-turn detection that understands French *semantically*: a trailing "donc, euh" is
  not a finished thought.
- Adaptive interruption that tells a real barge-in from an "mmh" of agreement, and
  false-interruption recovery that resumes the sentence when a noise cut it off and the
  transcript came back empty.
- Real echo cancellation. This is the one that matters on a laptop with no headset: console
  mode runs the WebRTC AudioProcessingModule with echo_cancellation, noise_suppression,
  high_pass_filter and auto_gain_control, and feeds it the playback as a reverse stream with
  a stream delay recomputed on every input callback. The old loop hand-measured that delay
  ("the sink monitor goes silent 460 ms before the microphone stops hearing the speakers")
  and then just closed the microphone for up to 28 seconds, which is why barge-in could
  never work. Here the microphone stays open and the agent's own voice is subtracted.

Run it:  python voix/agent.py console --input-device "..." --output-device "..."
"""

import asyncio
import contextvars
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime
from pathlib import Path

from livekit.agents import (
    DEFAULT_API_CONNECT_OPTIONS,
    Agent,
    AgentSession,
    InterruptionOptions,
    JobContext,
    EndpointingOptions,
    TurnHandlingOptions,
    WorkerOptions,
    cli,
    llm,
)
from livekit import rtc
from livekit.agents import stt as stt_api
from livekit.agents.inference import TurnDetector
from livekit.plugins import azure, silero

try:
    from livekit.plugins import deepgram
except ImportError:   # paquet absent d'un venv reconstruit : on doit rester audible
    deepgram = None

import consommation
import moteurs_stt
import pupitre
import sentinelle
import stt_local

import complexite
import config
import ecoutees
import journal
import propositions
import question_en_plan
import relance

from intentions import modele_demande, reconnaitre
from porte_parole import PorteParole
from quota import Quota
from tableau import Tableau, resume_du_fond
from worker import Worker, _dire_heure

log = logging.getLogger("voix")
# Les plugins de reconnaissance s'importent ICI, sur le fil principal, et pas au moment de
# construire le moteur. LiveKit refuse d'enregistrer un plugin hors du fil principal, or
# l'agent tourne dans un fil de travail : un import paresseux arrivait donc toujours trop tard
# et le moteur etait retire de la chaine. Mesure sur une vraie session : la chaine s'annonçait
# « AssemblyAI → Deepgram → Speechmatics → Gladia → local → Soniox → Azure » et il ne restait
# que Deepgram et le local, les cinq autres ecartes par un mur d'avertissements au demarrage.
_charges, _refuses = moteurs_stt.precharger()
for _cle, _pourquoi in _refuses:
    log.warning("moteur « %s » indisponible : %s", _cle, _pourquoi)


def journal_lignes(j) -> list[str]:
    try:
        return j.lignes()
    except Exception:
        return []

OUI = re.compile(r"\b(oui|ok|d'accord|vas[- ]y|valide|fais[- ]le|autorise|feu vert)\b", re.I)
NON = re.compile(r"\b(non|pas [çc]a|refuse|laisse|surtout pas|n'y touche pas)\b", re.I)

class _LLMInerte(llm.LLM):
    """AgentSession refuses to generate a reply when no LLM is attached, even though
    llm_node here is fully overridden and never calls one. This satisfies that check and
    fails loudly if it is ever actually reached."""

    class _Flux(llm.LLMStream):
        async def _run(self) -> None:
            raise RuntimeError("llm_node est surchargé : ce LLM ne doit jamais être appelé")

    @property
    def model(self) -> str:
        return "claude-code-via-agent-sdk"

    def chat(self, *, chat_ctx, tools=None,
             conn_options=DEFAULT_API_CONNECT_OPTIONS, **kwargs) -> llm.LLMStream:
        return _LLMInerte._Flux(self, chat_ctx=chat_ctx, tools=tools or [],
                                conn_options=conn_options)


class Voix(Agent):
    def __init__(self, worker: Worker, porte_parole: PorteParole,
                 tableau: Tableau | None = None, quota: Quota | None = None,
                 conversation=None):
        # instructions are unused: llm_node is fully overridden and Claude Code carries
        # its own system prompt.
        super().__init__(instructions="", llm=_LLMInerte())
        self.worker = worker
        self.porte_parole = porte_parole
        self.tableau = tableau
        self.quota = quota
        self.conv = conversation
        self._amorcer_etat()
        worker.a_la_session = self.file_rattacher
        worker.a_la_pause = self.file_pause

    def _amorcer_etat(self) -> None:
        """Tout l'etat interne, en un seul endroit.

        Extrait de __init__ pour une raison concrete : les tests construisent des Voix
        partielles avec `Voix.__new__` — un motif legitime, monter un vrai Agent LiveKit
        demanderait une session complete — et chaque champ nouveau les cassait une par une,
        avec une AttributeError loin de sa cause. Un seul endroit a tenir a jour, et les
        talons appellent la meme fonction que la vraie construction.

        Ne touche PAS aux dependances injectees (worker, tableau, quota) : un test qui veut un
        faux worker doit pouvoir le poser sans qu'on le lui reecrive.
        """
        self.permission_en_cours: asyncio.Future | None = None
        # Une question de Claude, en attente d'une phrase. Distincte de la
        # permission : celle-ci se repond par oui ou non, celle-la par ce qu'on veut.
        self.question_en_cours: asyncio.Future | None = None
        # La question en attente, telle qu'elle est publiee et enregistree. None quand il
        # n'y en a pas — c'est cette valeur qui dit si la conversation attend quelque chose
        # de toi, et elle est la meme a l'ecran, dans /etat.json et sur le disque.
        self._attente: dict | None = None
        self._debut_tour: float | None = None
        self._dernier_debrief: str | None = None
        # Le texte de la reponse qui a pose la question en attente, garde pour le cas ou
        # elle finirait dans la liste des choses a traiter.
        self._ecrit_de_la_question: str | None = None
        # Les tours mis de cote parce qu'ils n'annoncaient qu'une attente. Ils seront dits
        # avec celui qui conclut, en une seule fois. Voir _en_attente_de_fond.
        self._tours_en_attente: list = []
        self._silence_depuis: float | None = None
        # Celui dont le seul travail est de delivrer ce qu'on a mis de cote. Sans lui, les
        # deux bornes ci-dessous ne valent rien : elles n'etaient relues qu'a l'arrivee du
        # tour SUIVANT, donc jamais quand c'est justement ce tour-la qui ne vient pas.
        self._livreur: asyncio.Task | None = None
        # « Retenir » : la dictée se dépose dans la barre de saisie au lieu de partir chez
        # Claude, pour pouvoir corriger une transcription avant de l'envoyer.
        self.retenir = False
        # Retenue d'UN seul tour, décidée pendant le décompte : « celui-là, garde-le ». Elle
        # ne change pas le mode, elle rattrape le message en vol. Sans ça il faudrait armer
        # « retenir » avant de parler, donc savoir à l'avance qu'on allait se tromper.
        self._retenir_ce_tour = False
        # --- la fenetre avant envoi, quand c'est nous qui la tenons (config.TOUR_MANUEL) ---
        # Un seul detenteur : la tache qui dort jusqu'a l'echeance EST la decision d'envoyer.
        # La page ne fait que lire l'echeance publiee. Avant, la page comptait de son cote et
        # LiveKit decidait du sien : deux horloges pour une decision, et le bouton « retenir »
        # arrivait parfois apres coup.
        self._fenetre: asyncio.Task | None = None
        self._fin_fenetre: float = 0.0          # time.monotonic() de l'echeance
        # Ce qui a ete transcrit pour le tour en cours. Sert a deux choses : ne pas armer de
        # fenetre quand il n'y a rien a envoyer, et pouvoir reconnaitre un ordre local AVANT
        # de decider d'attendre ou de retenir.
        self._dit: str = ""
        # Un enonce est-il en cours ? Le pendant exact de `dicteeOuverte` cote page, et son
        # absence ici etait un vrai defaut : la page se protegeait des transcriptions tardives
        # pour l'AFFICHAGE, mais l'agent les accumulait quand meme et republiait ensuite un
        # « dictee » que la page obeit — court-circuitant sa propre protection.
        #
        # Le symptome exact : on envoie un message, le moteur rend une derniere finale pour la
        # queue de l'audio (tous segmentent), elle atterrit dans le tour SUIVANT, et comme
        # Claude vient de se mettre au travail la retenue d'office la depose dans la barre.
        # On voyait donc reapparaitre un morceau du message qu'on venait d'envoyer, etiquete
        # « retenu » alors qu'on n'avait rien retenu du tout.
        self._dictee_ouverte: bool = False
        self._dernier_tour_utilisateur: str | None = None
        # La question laissee en plan par la derniere reponse, s'il y en a une.
        self._attend_reponse: str | None = None
        # De quoi republier la consommation quand elle change, sans que Voix connaisse le
        # tableau : elle sait juste qu'il y a quelqu'un a prevenir.
        self._sur_conso = None
        # Un texte retenu attend dans la barre, et il n'est jamais parti.
        #
        # Sans ce drapeau, le scenario suivant perdait du texte en silence : on dicte, c'est
        # retenu (la barre garde la phrase), on reparle, ce second tour PART, et la page vide
        # la barre — la premiere phrase disparait sans avoir jamais ete envoyee ni signalee.
        # C'est la version exacte du « texte deja envoye qui reapparait, et parfois seulement
        # une partie ».
        #
        # La retenue devient donc COLLANTE : tant que quelque chose attend une relecture,
        # rien ne part tout seul par-dessus. C'est aussi ce qu'on a promis en affichant
        # « relis, puis Entree » — une promesse que la version precedente ne tenait pas.
        self._retenu_en_attente = False
        # Les messages mis « a la suite » : ils partiront chacun dans un tour NEUF, a la fin
        # du tour en cours.
        #
        # Pourquoi ils ne peuvent pas vivre dans la page. Un message envoye pendant qu'un
        # tour tourne est injecte DANS ce tour par le SDK (`client.query` sur une session
        # occupee, voir `Worker.envoyer`) : le journal recolle meme les deux demandes en
        # « A / B ». La nouvelle tache est donc lue au milieu du plan de l'ancienne, son
        # bilan parle des deux, et `_ajuster_effort` est saute parce qu'on etait deja
        # occupe — une tache dure envoyee pendant une tache simple tourne en effort faible.
        #
        # La file corrige ca, et elle est ICI plutot que dans le navigateur pour une raison
        # de telephone : l'ecran se verrouille pendant les vingt minutes que dure le tour.
        # Une file en JavaScript mourrait avec l'onglet, et ni la voix, ni `POST /commande`,
        # ni `/etat.json` ne la verraient.
        self._file: list[dict] = []
        # La session au nom de laquelle elle est ecrite sur le disque. Retenue ici, et pas
        # relue chez le worker : au moment ou l'on change de conversation, le worker nomme
        # deja la SUIVANTE, et la file de l'une s'ecrirait au nom de l'autre.
        self._file_sid: str | None = None
        # Le message sorti de la file que Claude n'a pas encore recu. Ajuster l'effort peut
        # reconstruire le client, donc prendre plusieurs secondes : ferme a ce moment-la, il
        # ne serait plus dans la file et pas encore dans la conversation.
        self._file_en_route: dict | None = None
        # « Mettre a jour » a ete demande et attend que la conversation ait fini. La file
        # attend alors aussi : elle part apres, sur le code neuf.
        self._maj_voulue = False
        self._maj_depuis = 0.0
        self._maj_dit = ("", "")          # ce que la page sait deja de ce qui la retient
        self._maj_verrou = asyncio.Lock()
        self._maj_veilleur: asyncio.Task | None = None
        # Quand la parole a ete entendue pour la derniere fois. Sert a la veille : micro
        # ouvert, l'audio part en continu vers le nuage, donc un micro oublie ouvert coute
        # exactement comme un micro qu'on utilise.
        self._derniere_parole: float = time.monotonic()
        # Les pourcentages de fenêtre au départ du tour, pour pouvoir dire à l'arrivée de
        # combien ils ont bougé.
        self._quota_depart: dict[str, float] = {}
        # La session, gardée directement. Voir la propriété `sess` : c'est la correction du
        # « micro coupé qui ne se coupe pas du premier clic ».
        self._session_directe = None
        # Deux choses differentes, delibérément separees : ce que TU veux (le bouton) et ce
        # que le bail autorise (une seule conversation ecoute a la fois). Ecouter = les deux.
        # Les confondre ferait qu'une prise de micro rouvrirait un micro que tu avais coupe.
        self.micro_voulu = True
        self.inscription = None
        # La lecture en cours, pour pouvoir la couper précisément. Et les réponses déjà dites,
        # pour pouvoir les relire : le texte existe, une seconde synthèse ne coûte que des
        # caractères, alors que refaire le tour coûterait tout le travail.
        self._lecture = None
        self._paroles: dict[str, str] = {}
        # Compteur a part, et monotone. Deduire la cle de len(_paroles) marchait tant
        # que rien n'etait elague : passe 40 reponses, la taille ne bougeait plus et
        # toutes les suivantes reprenaient « p41 », en s'ecrasant l'une l'autre.
        self._n_paroles = 0
        self._id_parole: str | None = None
        # Marque le tour suivant comme tapé plutôt que dicté. Posé par la commande texte du
        # tableau, lu et effacé par llm_node — pour qu'UNE seule ligne « toi » soit publiée
        # par tour, quel que soit le canal.
        self._tape_en_attente = False
        # Les photos posees dans le composeur et pas encore parties. La page les declare a
        # chaque changement, l'envoi les consomme.
        #
        # Pourquoi ici et pas seulement dans le navigateur : une image jointe ne partait
        # qu'avec un message TAPE. Joindre une capture puis PARLER — le geste naturel sur un
        # telephone — envoyait la phrase seule, la vignette restait collee au composeur, et
        # Claude repondait qu'il ne voyait rien. On croyait l'envoi casse alors que la photo
        # n'avait simplement jamais ete citee.
        self._jointes: list[str] = []
        # Un niveau d'effort choisi a la main rend l'ajustement automatique silencieux : une
        # decision prise doit tenir, sinon le reglage n'en est pas un.
        self._effort_manuel = False
        # L'ajustement automatique s'est-il tu faute de place ? Sert uniquement a ne le
        # dire qu'UNE fois : repete a chaque tour, l'avertissement deviendrait du decor.
        self._effort_gele = False
        # L'enonce en cours vient du micro d'un AUTRE appareil : il n'y a pas de tour audio
        # LiveKit derriere, donc rien a commettre — le texte part par generate_reply. Vrai
        # tant que `_dit` porte du texte venu du telephone, faux des qu'il est consomme.
        self._tour_vocal = False

    def _voir(self, genre: str, **donnees):
        if self.tableau:
            self.tableau.publier(genre, **donnees)

    # --- la fenetre avant envoi -----------------------------------------------------------

    def pourquoi_retenir(self) -> str:
        """Pourquoi ce tour se depose dans la barre — et il s'y depose TOUJOURS.

        Une phrase dictee ne part plus jamais toute seule. L'envoi automatique avait une
        logique defendable — parler, se taire, et que ça parte — mais il se trompait au
        mauvais moment : au telephone on se relit, et la reconnaissance se trompe. Trois
        garde-fous avaient ete empiles pour le retenir (le mode « retenir », le rattrapage
        pendant le decompte, la retenue d'office pendant que Claude travaille) ; empiler des
        garde-fous autour d'un comportement est la facon longue de dire qu'on n'en veut pas.
        On a donc retire le comportement, et les trois avec.

        Reste une distinction, la seule qui change ce qu'on lit : « attente » dit que le
        texte s'AJOUTE a ce qui etait deja dans la barre. C'est le seul cas ou l'on peut
        croire qu'on a perdu ce qu'on avait dit juste avant.

        Les reponses aux questions et aux demandes de permission, elles, partent toujours
        sans passer par ici : ce sont des reactions, pas des messages a relire.
        """
        return "attente" if self._retenu_en_attente else "toujours"

    # Un ordre local est court par nature : « stop », « chut », « coupe le micro ». La
    # detection, elle, accepte aussi des combinaisons — « arrêter » + « ça » suffit a declarer
    # un arret. Or « explique-moi pourquoi il faut arrêter de faire ça » contient les deux, et
    # n'est pas un ordre : c'est une question. Elle existe deja, cette confusion, mais tant
    # qu'elle passait par la fenetre on pouvait la rattraper avec « retenir ». Un raccourci
    # qui l'envoie SANS attendre lui retirerait ce filet.
    #
    # D'ou la limite de mots : ce qui est court part tout de suite, ce qui est long attend
    # comme n'importe quelle phrase. Le sens de l'erreur est le bon — au pire un « stop »
    # bavard patiente cinq secondes, jamais une question ne devient un ordre irrattrapable.
    ORDRE_MOTS_MAX = 5

    def _ordre_bref(self, texte: str) -> bool:
        return (len(texte.split()) <= self.ORDRE_MOTS_MAX
                and bool(reconnaitre(texte)[0]))

    def noter_transcription(self, texte: str, final: bool) -> bool:
        """Retenir une transcription finale — si elle appartient a l'enonce en cours.

        Renvoie True si elle a ete gardee. Le cas qui compte est le FALSE : une finale qui
        arrive apres le depart du tour appartient au tour precedent. Les moteurs segmentent
        tous — mesure sur AssemblyAI comme sur Deepgram — donc la queue d'une phrase arrive
        regulierement apres le commit. L'accumuler la ferait repartir dans le tour suivant, et
        comme Claude vient de se mettre au travail la retenue d'office la deposerait dans la
        barre : on voyait reapparaitre un morceau du message qu'on venait d'envoyer, etiquete
        « retenu » alors qu'on n'avait rien retenu.

        La page se protegeait deja de ça pour l'affichage, mais l'agent republiait ensuite un
        « dictee » qu'elle obeit — sa propre protection etait court-circuitee. Le garde-fou
        manquait ici, en amont.

        Methode plutot que code inline dans le gestionnaire d'evenement : c'est ce qui permet
        au test d'appeler le vrai chemin au lieu d'en recopier une version qui derive.
        """
        if not final:
            return False
        if not self._dictee_ouverte:
            log.debug("transcription tardive ignoree : %r", texte)
            return False
        # Accumule, jamais remplace : une phrase entrecoupee de pauses arrive en plusieurs
        # finales, et n'en garder que la derniere perdait tout le debut.
        self._dit = (self._dit + " " + texte).strip()
        return True

    def fermer_fenetre(self, publier: bool = True) -> None:
        """Annule la fenetre en cours. Ne commet rien : c'est une non-action, donc sure."""
        if self._fenetre and not self._fenetre.done():
            self._fenetre.cancel()
        self._fenetre, self._fin_fenetre = None, 0.0
        if publier:
            self._voir("ecoute", actif=False)

    def ouvrir_fenetre(self) -> None:
        """La parole vient de s'arreter : decide quoi faire de ce qui a ete dit.

        Le nom est reste, le decompte a disparu. Un seul endroit tranche, entre trois issues :

        1. **rien a envoyer** — aucune transcription : on ne fait rien. Armer sur un silence
           produisait un tour vide.
        2. **une reponse a une permission ou a une question, ou un ordre local** — ça part
           TOUT DE SUITE. Faire attendre « arrete » est absurde : c'est une reaction, pas une
           phrase a relire. Ces trois cas sont les SEULS qu'une parole puisse envoyer seule.
        3. **tout le reste** — la phrase se depose dans la barre, et elle y attend l'appui
           sur « envoyer ». Plus de decompte, donc plus de course entre une horloge et une
           relecture : au telephone, on se relit toujours, et la reconnaissance se trompe.
        """
        self.fermer_fenetre(publier=False)
        texte = self._dit.strip()
        if not texte:
            return

        attend_permission = (self.permission_en_cours is not None
                             and not self.permission_en_cours.done())
        # Meme raison pour une question posee par Claude : il attend, la page le montre, et
        # faire mijoter la reponse cinq secondes de plus n'ameliore rien.
        attend_question = (self.question_en_cours is not None
                           and not self.question_en_cours.done())
        if attend_permission or attend_question or self._ordre_bref(texte):
            self._envoyer_maintenant("immédiat")
            return

        # Le tour en attente est abandonne : sans ça il resterait dans LiveKit et
        # repartirait au prochain envoi, ce qui faisait reapparaitre du texte deja parti.
        self._oublier_tour()
        self._voir("dictee", texte=texte, raison=self.pourquoi_retenir(), auto=False)
        self._dit = ""
        self._dictee_ouverte = False
        self._tour_vocal = False
        self._retenu_en_attente = True

    def _envoyer_maintenant(self, pourquoi: str) -> None:
        self.fermer_fenetre(publier=False)
        texte, vocal = self._dit.strip(), self._tour_vocal
        self._dit = ""
        self._dictee_ouverte = False
        self._tour_vocal = False
        if vocal:
            # Venu du telephone : il n'existe aucun tour audio a commettre, le texte est TOUT
            # ce qu'on a. Il part par le meme chemin que le clavier — llm_node, permissions,
            # ordres locaux, debrief — et le tour audio LiveKit eventuel est jete : si le
            # micro du PC a parle entre-temps, sa transcription est deja dans `texte`.
            self._oublier_tour()
            if texte:
                self.sess.generate_reply(user_input=texte, input_modality="text")
            else:
                self._voir("log", niveau="INFO", source="tour", texte="rien à envoyer pour l'instant")
            self._voir("ecoute", actif=False)
            return
        try:
            self.sess.commit_user_turn()
        except Exception as exc:
            # Rien a commettre, ou tour deja parti. Ce n'est pas grave, mais un envoi qui
            # n'arrive pas doit se voir : un clic sans effet visible est pire qu'une erreur.
            log.info("envoi (%s) sans effet : %s", pourquoi, exc)
            self._voir("log", niveau="INFO", source="tour",
                       texte="rien à envoyer pour l'instant")
        self._voir("ecoute", actif=False)

    async def _titrer(self, question: str) -> None:
        """Nommer la conversation d'apres son sujet, en arriere-plan."""
        try:
            from porte_parole import titrer
            titre = await titrer(question, self._dernier_debrief or "")
        except Exception:
            log.debug("titre indisponible", exc_info=True)
            return
        if titre and self.conv:
            self.conv.note_titre(titre)
            log.info("conversation intitulée « %s »", titre)
            self._voir("session", id=self.conv.session_id, titre=titre)

    def _oublier_tour(self) -> None:
        """Jette le tour audio en attente sans le commettre."""
        try:
            self.sess.clear_user_turn()
        except Exception:
            log.debug("aucun tour a oublier", exc_info=True)

    def attacher_session(self, session):
        self._session_directe = session

    @property
    def sess(self):
        """La session, utilisable AUSSI hors activité.

        `Agent.session` passe par `_get_activity_or_raise()`, qui lève `RuntimeError` dès que
        `_activity` est `None` — c'est-à-dire pendant une transition, une interruption, une
        fermeture. Or le tableau de bord et la pompe d'événements appellent ces méthodes
        depuis l'EXTÉRIEUR d'un tour de parole.

        C'était le bug : cliquer « micro coupé » au mauvais moment levait une RuntimeError,
        qui remontait jusqu'à la boucle WebSocket et la tuait — d'où « déconnecté » à gauche,
        un micro resté ouvert, et un second clic nécessaire une fois la reconnexion faite.
        Le sens de la lecture explique aussi pourquoi seul *couper* échouait : rouvrir passait
        par l'objet session capturé dans l'entrypoint, qui ne contrôle rien.

        On garde `self.session` en second : si la référence directe manque, le comportement
        d'origine reprend, contrôle d'activité compris.
        """
        return self._session_directe or self.session

    def marquer_tape(self):
        """Le prochain tour vient du clavier, pas du micro."""
        self._tape_en_attente = True

    def _avec_jointes(self, texte: str) -> tuple[str, list[str]]:
        """La phrase, suivie des photos qui attendaient dans le composeur.

        Deux garde-fous, et chacun repare un silence observe :

        - le fichier doit EXISTER au moment de l'envoi. Un chemin mort partait sans un mot,
          Claude repondait qu'il ne trouvait rien, et on cherchait la panne du mauvais cote.
        - la consigne de LIRE est explicite. Un chemin pose dans le texte n'oblige a rien :
          il arrivait que la reponse soit ecrite sans que l'image ait jamais ete ouverte.
        """
        chemins, self._jointes = self._jointes, []
        if not chemins:
            return texte, []
        vivants, morts = [], []
        for c in chemins:
            (vivants if Path(c).is_file() else morts).append(c)
        if morts:
            self._voir("erreur", texte=("photo introuvable au moment de l'envoi : "
                                        + ", ".join(Path(c).name for c in morts)))
        if not vivants:
            return texte, []
        self._voir("log", niveau="INFO", source="image",
                   texte=f"{len(vivants)} image(s) jointe(s) au message")
        quoi = "ces images" if len(vivants) > 1 else "cette image"
        return (((texte or f"regarde {quoi}.")
                 + f"\n\nimages jointes (ouvre chaque fichier avec l'outil Read avant de "
                   f"répondre — {quoi} fait partie de la demande) :\n"
                 + "\n".join("- " + c for c in vivants)),
                vivants)

    def _parler(self, texte: str):
        """Every short line the voice says goes to the page too, or the transcript on
        screen has holes exactly where the conversation happened."""
        self._voir("voix", texte=texte)
        return texte

    # --- ce que la voix fait d'une phrase entendue ----------------------------
    async def llm_node(self, chat_ctx: llm.ChatContext, tools, model_settings):
        texte = ""
        for item in reversed(chat_ctx.items):
            if getattr(item, "role", None) == "user":
                texte = (item.text_content or "").strip()
                break
        if not texte:
            return

        tape, self._tape_en_attente = self._tape_en_attente, False

        # Une ligne « toi » signifie « ce message a été pris en compte », et rien d'autre.
        # Elle est donc publiée par chaque branche qui consomme réellement l'énoncé, jamais
        # en amont : une dictée retenue dans la barre n'a pas été prise en compte, et
        # l'afficher comme telle rendait le flux menteur — impossible de savoir, en le
        # relisant, ce qui était vraiment parti.
        #
        # Elle n'est pas non plus publiée depuis l'événement de transcription : les
        # transcriptions finales tombent plusieurs fois par tour dès qu'on marque une pause,
        # ce qui donnait trois lignes pour un seul message.
        # `jointes` dit ce qui est PARTI avec la phrase. Sans ce champ, joindre deux photos
        # puis dicter laissait une ligne « toi » identique a un message sans piece jointe :
        # rien a l'ecran ne distinguait « les photos sont parties » de « elles ont ete
        # oubliees en route », et c'est precisement la question qu'on se pose.
        #
        # `a_la_suite` dit que ce message sort de la file. Il part sans aucun geste, parfois
        # une demi-heure apres avoir ete ecrit : sans la mention, on relit le fil en se
        # demandant pourquoi un tour a demarre tout seul. Il se reconnait a son TEXTE, pas a
        # un drapeau : une phrase dictee entre le depart et ici prendrait le drapeau d'un autre.
        en_route = self._file_en_route
        a_la_suite = bool(en_route) and (en_route.get("texte") or "").strip() == texte

        def vu(jointes: list[str] | None = None):
            suite = {"a_la_suite": True} if a_la_suite else {}
            self._voir("toi", texte=texte, tape=tape,
                       jointes=list(jointes or []) or None, **suite)

        # Une question en attente capte la phrase entiere, telle quelle : contrairement a
        # une permission, il n'y a rien a interpreter — « plutot la deuxieme, mais garde
        # l'ancien fichier » est une reponse parfaitement valable, et la decouper en oui/non
        # la detruirait. Place AVANT les permissions parce qu'on ne peut pas avoir les deux
        # en vol, et avant les ordres locaux parce que « arrete » peut etre une reponse.
        if self.question_en_cours and not self.question_en_cours.done():
            vu()
            self.question_en_cours.set_result(texte)
            return

        # A pending permission owns the next utterance: it is an answer, not a new task.
        if self.permission_en_cours and not self.permission_en_cours.done():
            vu()
            if OUI.search(texte):
                self.permission_en_cours.set_result(True)
                yield self._parler("d'accord, j'y vais.")
                return
            if NON.search(texte):
                self.permission_en_cours.set_result(False)
                yield self._parler("très bien, je ne le fais pas.")
                return
            yield self._parler("je n'ai pas compris : c'est oui ou c'est non ?")
            return

        # Une question RETROUVEE au relancement n'a plus de tour en vol derriere elle : le
        # futur est mort avec le processus precedent. La phrase part donc normalement a
        # Claude — c'est exactement ce qu'il faut, la reprise lui rend la question dans son
        # contexte — et l'attente se referme ici, parce qu'on vient d'y repondre.
        if self._attente and not (self.question_en_cours
                                  and not self.question_en_cours.done()):
            self._fermer_attente()

        # Local orders, answered with zero latency and never forwarded to Claude. The
        # detection is published so a wrong hijack is visible as such instead of looking
        # like Claude behaving oddly.
        intention, pourquoi = reconnaitre(texte)
        if intention:
            vu()
            self._voir("ordre", texte=f"{intention} — {pourquoi}")
            if self.conv:
                self.conv.ordre_local(f"{intention} ({pourquoi})")
            reponse = await self._executer(intention, texte)
            if reponse:
                yield self._parler(reponse)
            return

        # Mode « retenir » : le texte se dépose dans la barre, il ne part pas. Placé APRÈS les
        # permissions et les ordres locaux, délibérément : « oui » à une demande de permission
        # et « coupe le micro » ne sont pas des tâches à relire, et les parquer dans une boîte
        # pour ensuite appuyer sur Entrée n'aurait aucun sens.
        rattrape, self._retenir_ce_tour = self._retenir_ce_tour, False
        # Retenue automatique pendant que Claude travaille. Sans elle, parler pendant une
        # tâche empile un second message : le worker l'accepte, répond « noté, j'ajoute ça »,
        # et il part sans qu'on ait rien relu. Or c'est justement le moment où l'on parle pour
        # réagir à ce qu'on voit passer — donc celui où une phrase mal transcrite coûte le
        # plus cher.
        #
        # Placée APRÈS les permissions et les ordres locaux : « arrête » et « oui » doivent
        # continuer de passer, ce sont des réactions, pas des tâches à relire.
        #
        # Pareil quand une tache coupee attend le retour du quota : la phrase se relit, puis
        # la barre la met a la suite.
        pause = self._pause_tient()
        auto = config.RETENIR_SI_OCCUPE and (self.worker.occupe or pause)
        if (self.retenir or rattrape or auto) and not tape:
            # Pas de ligne « toi » : rien n'a été envoyé. Le texte attend dans la barre, et la
            # ligne « retenu » dit pourquoi — sinon on croit avoir parlé pour rien.
            self._voir("dictee", texte=texte,
                       auto=bool(auto and not (self.retenir or rattrape)))
            return
        # Dite et pas tapee : elle ne choisit pas « maintenant », donc elle prend son rang.
        if pause and not tape and not self.worker.occupe and not self._attend_reponse:
            jointes, self._jointes = self._jointes, []
            if self.file_ajouter(texte, jointes):
                yield self._parler(
                    "noté, je le ferai à la suite, quand la tâche en pause sera finie."
                    if self._pause_seule() else
                    "noté, je le garde à la suite. La reprise automatique est coupée : "
                    "rien ne partira tout seul.")
            else:
                self._jointes = jointes
                self._voir("dictee", texte=texte, raison="file-pleine", auto=False)
            return

        # Les photos en attente rejoignent la phrase, quel que soit le canal qui l'a portee.
        # On le fait ICI, au point unique ou un enonce part vraiment : plus haut, une dictee
        # retenue ou un ordre local aurait consomme les images sans les envoyer. La ligne
        # « toi » garde la phrase dite, pas les chemins : c'est ce qu'on a dit qu'on relit.
        envoi, parties = self._avec_jointes(texte)

        vu(parties)
        deja_occupe = self.worker.occupe
        # Relevé au départ, pas à l'arrivée : sans point de comparaison il n'y a pas d'écart.
        # Un tour ajouté à un tour déjà en cours ne réinitialise pas le départ, sinon la
        # mesure ne couvrirait qu'une partie du travail.
        if self.quota and not deja_occupe:
            self._quota_depart = self.quota.instantane()
        # Ce qui attendait une reponse AVANT ce message-ci : les lignes qui suivent
        # l'effacent, et c'est apres l'avoir efface qu'on a besoin de savoir s'il a ete
        # honore. Releve ici, donc, et pas plus bas.
        attendait = self._attend_reponse
        if self.conv:
            # Repondre SOLDE l'attente. Sans ça la liste des conversations continuerait
            # d'afficher « attend ta réponse » pendant tout le tour qui suit la reponse —
            # une indication fausse, donc pire qu'aucune.
            self.conv.tour_utilisateur(texte, repond=bool(self._attend_reponse))
            # Garde pour le titre : c'est la premiere DEMANDE qui dit le sujet, pas la reponse.
            self._dernier_tour_utilisateur = texte
        # Hors du `if` : une question posee attend une reponse qu'il y ait une conversation
        # enregistree ou non, et la laisser en place ferait traiter le message d'apres comme
        # une reponse de plus a la meme question.
        self._attend_reponse = None
        if self._file:
            # La question soldee l'est aussi sur le disque : rouverte sur l'ancienne
            # version, la file attendrait une reponse deja donnee.
            self._file_ecrire()
        # « Tant que je n'ai pas dit : ce truc-là, mets-le en place. » C'est ce message-ci,
        # et il peut arriver des jours plus tard, dans une autre conversation — d'où un
        # registre commun à tous les projets plutôt qu'une liste par session.
        self._solder_propositions(texte)
        # Et ce qui N'A PAS ete repondu rejoint la meme liste. Apres le solde, pas avant :
        # un message qui reprend la question la ferme par `resoudre`, et la garder ici
        # l'aurait rouverte dans la foulee.
        self._garder_question(attendait, texte)
        if not deja_occupe:
            await self._ajuster_effort(texte)
        await self.worker.envoyer(envoi)
        self._file_arrivee()
        self._debut_tour = self._debut_tour or time.monotonic()
        # Deliberately short: the real answer arrives later through session.say(), so this
        # turn must not block for the twenty minutes Claude might take.
        yield self._parler("noté, j'ajoute ça." if deja_occupe else "c'est parti.")

    # --- ce que la voix dit de son propre chef --------------------------------
    async def pomper_evenements(self):
        while True:
            genre, charge = await self.worker.events.get()
            if genre == "fin":
                self._debut_tour = None
                # Hors du chemin de la voix : la mesure demande un aller-retour HTTP, et le
                # débrief n'a pas à l'attendre. Le tableau complète la ligne du tour quand le
                # chiffre arrive, une seconde plus tard.
                if self.quota:
                    asyncio.create_task(self._mesurer_quota())
                # Le tour est fini : ce qui attendait « a la suite » part MAINTENANT, avant
                # le bilan parle. Attendre la fin de la lecture ferait payer l'attente deux
                # fois — une reponse de deux minutes repousserait d'autant la tache
                # suivante — alors que le bilan precedent reste disponible et s'ecoute
                # pendant que la suite travaille. C'est exactement ce qu'on demandait a
                # cette file : lancer la suite sans le contexte de ce qui precede.
                if self._file:
                    await self.file_partir((getattr(charge, "textes", None) or [""])[-1])
                if self._en_attente_de_fond(charge):
                    # Rien n'est perdu : la reponse ECRITE s'affiche en direct, par un autre
                    # chemin. Ce qu'on evite, c'est la deuxieme ECOUTE.
                    self._tours_en_attente.append(charge)
                    self._silence_depuis = self._silence_depuis or time.monotonic()
                    quoi = list(getattr(charge, "fond_en_cours", []))[:4]
                    self._voir("attente_fond", tours=len(self._tours_en_attente), quoi=quoi,
                               texte="je garde ce bilan pour le dire avec la suite — "
                                     + (", ".join(quoi) or "quelque chose") + " tourne encore")
                    self._armer_la_delivrance()
                    continue
                await self._lire(self._debrief(self._recoudre(charge)))
                # `_debrief` vient de poser `_attend_reponse`. Une file encore pleine a donc
                # maintenant sa vraie raison de ne pas etre partie, et c'est celle-la qu'il
                # faut afficher : sans cette ligne, le bandeau garderait « en attente » sans
                # jamais dire que c'est une question de Claude qui la retient.
                if self._file:
                    self._file_publier()

    # Combien de tours d'attente on avale avant de parler quand meme, et pendant combien
    # de temps. Les deux existent pour la meme raison : une tache de fond dont la
    # notification de fin n'arrive jamais laisserait la voix muette pour le reste de la
    # session. Ce defaut-la serait pire que celui qu'on corrige, donc il est borne.
    ATTENTES_MAX = 4
    SILENCE_MAX_S = 25 * 60

    # Au bout de combien de temps on dit quand meme ce qu'on a garde. Mesure du 7 novembre
    # 2026 : sur les 26 conversations ouvertes depuis la version precedente, ONZE se
    # terminent sur un message de moi reste sans reponse — et plusieurs se sont fermees
    # quatre a sept HEURES plus tard. Le bilan etait la, mis de cote, attendant une suite
    # qui n'est jamais venue. Deux minutes et demie, c'est plus long qu'une tache de fond
    # ordinaire et infiniment plus court qu'une matinee de silence.
    DELAI_RECOUDRE = 150

    def vider_les_attentes(self) -> bool:
        """Écrire dans le journal de bord ce qu'on gardait, avant de fermer."""
        if not self._tours_en_attente:
            return False
        garde = self._recoudre()
        if self._livreur and not self._livreur.done():
            self._livreur.cancel()
        if self.conv:
            self.conv.tour_claude(
                "\n\n".join(t for t in (getattr(garde, "textes", None) or []) if t)
                or "_(gardé pour être dit avec la suite, qui n'est jamais venue)_",
                outils=journal_lignes(garde), jetons=getattr(garde, "jetons", None),
                duree=getattr(garde, "duree_s", None))
        log.warning("bilan garde ecrit au journal a la fermeture")
        return True

    # --- la file : ce qui attend la fin du tour pour partir dans un tour NEUF ------------
    # Combien on en garde. Dix ne suffisaient plus le jour ou la file s'est remplie pendant
    # une pause de quota : des heures pour y poser « autant de taches qu'on veut ». Reste un
    # plafond, contre l'envoi en boucle et non contre l'usage.
    FILE_MAX = 50

    def _file_publier(self, blocage: str | None = None):
        """Ce qui attend, pour la page ET pour qui regarde du dehors.

        Un ETAT, pas un evenement : le telephone se verrouille, la page se recharge, et
        elle doit retrouver sa file. Rejouee comme un simple evenement, chaque vieille
        version de la file reviendrait s'empiler a la reconnexion.

        Et c'est ici qu'elle s'ecrit sur le disque : tout ce qui la change passe par cette
        methode, donc rien ne peut s'afficher « a la suite » sans etre a l'abri. `durable`
        dit si l'ecriture a tenu — c'est sur lui que la mise a jour se fie pour fermer.
        """
        durable = self._file_ecrire()
        self._voir("file",
                   messages=[{"texte": m["texte"], "quand": m["quand"],
                              "images": len(m["jointes"]),
                              "retenu": bool(m.get("retenu"))} for m in self._file],
                   durable=durable,
                   total=len(self._file),
                   pleine=len(self._file) >= self.FILE_MAX,
                   blocage=self._file_blocage() if blocage is None else blocage)

    def file_ajouter(self, texte: str, jointes: list[str] | None = None) -> bool:
        """Mettre un message a la suite. Faux si la file est pleine."""
        texte = (texte or "").strip()
        if not texte or len(self._file) >= self.FILE_MAX:
            return False
        self._file.append({"texte": texte, "jointes": list(jointes or []),
                           "quand": time.time()})
        self._file_publier()
        return True

    def file_retirer(self, i: int) -> dict | None:
        """Reprendre un message de la file — la page le remet dans la barre."""
        if not 0 <= i < len(self._file):
            return None
        parti = self._file.pop(i)
        self._file_publier()
        return parti

    # --- la file sur le disque -----------------------------------------------------------
    # Passe ce delai de fermeture, un message ne repart plus tout seul. Rouvrir le mardi une
    # conversation fermee le dimanche ne doit pas lancer une tache qu'on a oubliee : elle
    # est la, elle se voit, et un doigt suffit a l'envoyer.
    FILE_FRAICHE_S = 6 * 3600

    def _file_ecrire(self) -> bool:
        """Mettre la file a l'abri. Faux si elle ne survivrait pas a une fermeture."""
        # La pause se garde meme sans rien a la suite : rouverte, la conversation doit savoir
        # qu'une tache coupee passe avant ce qu'on y ajoutera.
        garder = getattr(self.worker, "pause_a_garder", None)
        pause = garder() if garder else None
        if not self._file and not self._file_en_route and not pause:
            # `_file_sid` seulement, jamais la session du worker : au moment ou l'on quitte
            # une conversation, celle-ci est encore la sienne, et on effacerait ce qu'on
            # vient justement d'y laisser.
            if self._file_sid:
                journal.garder_file(self._file_sid, None)
            return True
        sid = self._file_sid = self._file_sid or getattr(self.worker, "session_id", None)
        return journal.garder_file(sid, {
            # L'heure de CETTE ecriture, pas celle des messages : une tache qui a patiente
            # sept heures derriere un long tour n'est pas une tache oubliee.
            "ecrit": time.time(),
            # La question qui retenait la file. Sans elle, une file rouverte partirait, et
            # son premier message passerait pour la reponse.
            "attend": self._attend_reponse,
            "en_route": self._file_en_route,
            "pause": pause,
            "messages": self._file,
        })

    def _file_arrivee(self, *_):
        """Claude a recu le message sorti de la file : il n'est plus a garder."""
        if self._file_en_route is not None:
            self._file_en_route = None
            self._file_ecrire()

    def _en_pause(self) -> bool:
        """Une tache coupee attend-elle de repartir avant tout le reste ?"""
        return bool(getattr(self.worker, "en_pause",
                            getattr(self.worker, "_mur_annonce", False)))

    def _pause_tient(self) -> bool:
        """En pause, et l'heure de repartir n'est pas encore passee."""
        return bool(getattr(self.worker, "pause_tient", self._en_pause()))

    def _pause_seule(self) -> bool:
        """Faux quand la reprise automatique est coupee : la pause attend un geste."""
        return bool(getattr(self.worker, "pause_seule", True))

    def _reprendre_maintenant(self) -> bool:
        """Un geste suffit, une fois l'heure passee. Vrai si la pause vient de finir : la
        file suivra d'elle-meme."""
        reprendre = getattr(self.worker, "reprendre_maintenant", None)
        return bool(reprendre and reprendre())

    def reprise_publier(self):
        """Les deux interrupteurs de la reprise automatique, tels qu'ils valent maintenant."""
        self._voir("reprise_choix", **relance.etat())

    def reprise_changee(self):
        """L'un des deux a bouge : une pause en cours doit l'apprendre tout de suite."""
        changer = getattr(self.worker, "choix_de_reprise_change", None)
        if changer:
            changer()
        self.reprise_publier()

    def reprise_ici(self, actif: bool):
        """L'interrupteur de cette conversation."""
        garde = relance.choisir_ici(actif)
        self.reprise_changee()
        if not actif:
            dit = "reprise automatique coupée ici — rien ne repartira tout seul"
        elif relance.generale():
            dit = "reprise automatique rétablie ici"
        else:
            dit = ("reprise automatique rétablie ici, mais elle reste coupée pour toutes les "
                   "conversations dans les réglages Dev")
        self._voir("ordre", texte=dit)
        if not garde:
            self._voir("erreur", niveau="WARNING", source="reprise",
                       texte="ce choix n'a pas pu être enregistré : il ne vaut que jusqu'à la "
                             "fermeture de cette conversation")

    def file_pause(self, libre: bool = False):
        """La pause commence ou finit : le garder, le montrer, et partir si plus rien ne tourne."""
        if not self._file:
            self._file_ecrire()
            return
        self._file_publier()
        if libre:
            asyncio.create_task(self.file_partir())

    def file_rattacher(self, sid: str):
        """La session vient de recevoir son identifiant."""
        avant, self._file_sid = self._file_sid, sid
        if not self._file and not self._file_en_route:
            return
        # La reprise demandee n'a pas pris, et une conversation neuve la remplace : ce qui
        # attendait la suit. Le laisser au nom d'une session qui n'existe plus le perdrait.
        if avant and avant != sid:
            journal.garder_file(avant, None)
        self._file_publier()

    def file_quitter(self) -> int:
        """Laisser la file a la conversation qu'on quitte. Rend combien y attendent.

        Un message mis a la suite l'a ete POUR une conversation : le laisser partir dans
        celle d'a cote le poserait dans un contexte ou il ne veut rien dire. Il reste donc
        sur le disque, au nom de la sienne, et revient avec elle.
        """
        if self._file or self._en_pause():
            self._file_ecrire()
        combien, self._file = len(self._file), []
        self._file_en_route = None
        self._file_sid = None
        # Apres l'ecriture, avant de publier : la pause part avec la file, sur le disque.
        # Encore ouverte ici, elle ferait reecrire cette conversation avec une file vide.
        if hasattr(self.worker, "oublier_la_pause"):
            self.worker.oublier_la_pause()
        self._file_publier()
        return combien

    def file_reprendre(self, sid: str | None) -> int:
        """Retrouver ce qui attendait dans cette conversation. Rend combien."""
        self._file_sid = sid or None
        laissee = journal.file_gardee(sid) or {}
        pause = laissee.get("pause") if isinstance(laissee.get("pause"), dict) else {}
        try:
            # Une pause de quota dure des heures : la file s'oublie a partir de la
            # reouverture, pas du moment ou elle a ete ecrite.
            vieux = (time.time() - max(float(laissee.get("ecrit") or 0),
                                       float(pause.get("quand") or 0)) > self.FILE_FRAICHE_S)
        except (TypeError, ValueError):
            vieux = True
        # AVANT la file : c'est elle qui doit repartir la premiere.
        if pause and not vieux and hasattr(self.worker, "reposer_la_pause"):
            self.worker.reposer_la_pause(pause)
        retrouves = []
        for m in [laissee.get("en_route"), *(laissee.get("messages") or [])]:
            if isinstance(m, dict) and str(m.get("texte") or "").strip():
                retrouves.append({"texte": str(m["texte"]),
                                  "jointes": [str(c) for c in m.get("jointes") or []],
                                  "quand": m.get("quand") or time.time(),
                                  "retenu": bool(vieux or m.get("retenu"))})
        if not retrouves:
            return 0
        self._file = retrouves + self._file
        self._attend_reponse = laissee.get("attend") or None
        self._file_publier()
        n = len(retrouves)
        self._voir("log", niveau="INFO", source="file",
                   texte=(f"{n} message{'s' if n > 1 else ''} à la suite, "
                          f"retrouvé{'s' if n > 1 else ''} avec la conversation"))
        return n

    async def file_relancer(self, delai: float = 2.0):
        """Faire partir la file retrouvee, une fois la session en etat de la recevoir."""
        await asyncio.sleep(delai)
        await self.file_partir()

    async def file_envoyer(self, i: int) -> bool:
        """Lever la retenue d'un message laisse par une fermeture ancienne."""
        if not 0 <= i < len(self._file):
            return False
        self._file[i]["retenu"] = False
        self._file_publier()
        return self._reprendre_maintenant() or await self.file_partir()

    # --- mettre a jour sans rien couper --------------------------------------------------
    # Combien de temps au calme on laisse au script pour fermer. Il lui faut deux releves
    # d'une seconde et parfois le verrou du lanceur ; passe la minute, il a renonce, et une
    # file retenue pour lui attendrait pour toujours.
    MAJ_PATIENCE_S = 60.0
    # Plus court que les deux releves du script, espaces d'une seconde : la page apprend que
    # plus rien ne retient la mise a jour AVANT que la liaison tombe, et sait donc pourquoi.
    MAJ_CADENCE_S = 0.5

    def _fond(self) -> dict | None:
        """Le travail de fond qui tourne, lu comme le lit le script : dans /etat.json."""
        etats = getattr(self.tableau, "etat", None) if getattr(self, "tableau", None) else None
        lus = {}
        for genre in ("fond", "agents"):
            try:
                lus[genre] = json.loads((etats or {}).get(genre) or "{}")
            except (TypeError, ValueError):
                pass
        return resume_du_fond(lus)

    def _fond_en_cours(self) -> bool:
        return self._fond() is not None

    def _maj_attend(self) -> tuple[str, str]:
        """Ce qui retient la mise a jour, et son nom s'il en a un. Vide : plus rien."""
        if self._pause_tient():
            return "quota", ""
        if getattr(self.worker, "occupe", False):
            return "tour", ""
        fond = self._fond()
        if fond:
            noms = [t["cible"] or t["nom"] for t in fond["quoi"]] or [
                a["fait"] or a["nom"] for a in fond["qui"]]
            return "fond", ", ".join(noms[:2])
        return "", ""

    def maj_demander(self):
        """« Mettre a jour » : des que la conversation a fini, et avant la file."""
        if not self._maj_voulue:
            self._maj_depuis = time.time()
        self._maj_voulue = True
        self._maj_publier()
        if not (self._maj_veilleur and not self._maj_veilleur.done()):
            self._maj_veilleur = asyncio.create_task(self._maj_veiller())

    def _maj_publier(self, echec: str = ""):
        attend, quoi = self._maj_attend() if self._maj_voulue else ("", "")
        self._maj_dit = (attend, quoi)
        self._voir("maj", voulue=self._maj_voulue, attend=attend, quoi=quoi, echec=echec,
                   depuis=self._maj_depuis if self._maj_voulue else 0.0)
        if self._file:
            self._file_publier()

    async def _maj_lanceur(self, *options: str) -> tuple[int, str]:
        """Parler au script qui ferme et rouvre. Un ordre a la fois : une annulation qui
        doublerait la demande n'annulerait rien."""
        projet = (os.path.basename(os.environ.get("VOIX_UI_PORTFILE", ""))
                  .removeprefix("claude-talk-").removesuffix(".port"))
        if not projet:
            return 1, "impossible de savoir quelle session relancer (VOIX_UI_PORTFILE absent)"
        async with self._maj_verrou:
            try:
                r = await asyncio.create_subprocess_exec(
                    os.path.expanduser("~/.local/bin/claude-talk-redeployer"), *options, projet,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
                sortie, _ = await r.communicate()
            except OSError as e:
                return 1, str(e)
        return r.returncode, sortie.decode("utf-8", "replace").strip()[:200]

    async def maj_abandonner(self, pourquoi: str):
        """La mise a jour n'aura pas lieu : le dire, et rendre sa liberte a la file."""
        if not self._maj_voulue:
            return
        self._maj_voulue = False
        self._maj_publier(echec=pourquoi)
        self._voir("erreur", niveau="WARNING", source="deploiement", texte=pourquoi)
        await self.file_partir()

    async def maj_annuler(self):
        """« Annuler » : possible tant que rien n'est ferme, et c'est le script qui le sait."""
        if not self._maj_voulue:
            self._maj_publier()
            return
        code, dit = await self._maj_lanceur("--annuler")
        if code:
            self._voir("ordre", texte="mise à jour non annulée : " + dit)
            return
        self._maj_voulue = False
        self._maj_publier()
        self._voir("ordre", texte="mise à jour annulée")
        await self.file_partir()

    async def _maj_veiller(self):
        calme = None
        while self._maj_voulue:
            await asyncio.sleep(self.MAJ_CADENCE_S)
            if not self._maj_voulue:
                return
            attend = self._maj_attend()
            if attend != self._maj_dit:
                self._maj_publier()
            if attend[0]:
                calme = None
                continue
            calme = calme or time.monotonic()
            if time.monotonic() - calme >= self.MAJ_PATIENCE_S:
                # Arreter le script AVANT de le dire. Annoncer « pas eu lieu » en le laissant
                # courir la faisait arriver plus tard, au milieu d'autre chose.
                code, dit = await self._maj_lanceur("--annuler")
                if code and "trop tard" in dit:
                    calme = None          # la fermeture a commence : elle vient
                    continue
                await self.maj_abandonner("la mise à jour n'a pas eu lieu — rien n'a été "
                                          "coupé, tu peux la redemander")

    def _file_blocage(self, ecrit: str = "") -> str:
        """Pourquoi la file ne peut pas partir maintenant, en clair. Vide si elle le peut.

        Les deux premiers cas comptent plus que la file elle-meme : ils produiraient
        exactement le degat qu'elle existe pour eviter.

        - Une question en plan. Le message suivant serait lu comme SA reponse — c'est-a-dire
          injecte dans un contexte qu'on voulait justement laisser tranquille, par l'autre
          porte.
        - Un mur de quota. Partir maintenant, c'est reprendre un 429 dans la seconde et
          griller la reprise que la session avait deja programmee.
        """
        if not self._file:
            return ""
        if all(m.get("retenu") for m in self._file):
            return "écrit avant une longue fermeture — « envoyer » le fait partir"
        occupe = bool(getattr(self.worker, "occupe", False))
        # `ecrit` est la reponse qui vient de tomber. Elle est regardee ICI parce qu'a la
        # fin d'un tour `_attend_reponse` n'est pas encore pose : c'est `_debrief` qui le
        # pose, et il ne tourne qu'au moment de la lecture, apres coup.
        # Et `_attente` est une question RETROUVEE en rouvrant. Pendant un tour elle ne
        # compte pas : elle fait partie du tour, que la file attend deja.
        if (self._attend_reponse or (self._attente and not occupe)
                or (ecrit and question_en_plan.attend_une_reponse(ecrit))):
            return "Claude attend ta réponse — la file part après"
        if self._en_pause():
            mur = (getattr(self.worker, "_pause_mur", False)
                   or getattr(self.worker, "_mur_annonce", False))
            coupee = getattr(self.worker, "_interrompu", None) is not None
            quand = getattr(self.worker, "_pause_quand", 0.0)
            if not mur:
                return "la tâche coupée reprend d'abord — la file part après"
            if not quand:
                return ("quota plein, heure de retour inconnue — un message envoyé "
                        "« maintenant » relance, la file part après")
            if not self._pause_tient():
                return ("reprise automatique coupée — un message envoyé relance "
                        + ("la tâche en pause, la file part après" if coupee else "la file"))
            if not self._pause_seule():
                return ("quota plein, reprise automatique coupée — rien ne partira tout seul "
                        + _dire_heure(quand))
            if not coupee:
                return f"quota plein — la file part {_dire_heure(quand)}"
            return (f"quota plein — la tâche en pause reprend {_dire_heure(quand)}, "
                    "la file part après")
        # Un travail de fond retient la mise a jour, pas la file : elle continue sans elle.
        if self._maj_voulue and not self._fond_en_cours():
            return ("mise à jour à la fin de ce tour — la file part juste après" if occupe
                    else "mise à jour en cours — la file part juste après")
        # Un tour qui tourne n'est PAS un blocage : c'est exactement ce que la file attend.
        # Le dire comme tel ferait clignoter un avertissement pendant tout le tour.
        return ""

    async def file_partir(self, ecrit: str = "") -> bool:
        """Lancer le premier message de la file, si rien ne s'y oppose.

        Il repart par `generate_reply`, exactement comme s'il venait d'etre tape. C'est
        deliberé : ce chemin-la porte les permissions, les ordres locaux, les photos
        jointes, la ligne « toi », l'ajustement d'effort et le bilan parle. Un envoi direct
        au worker aurait ete plus court de trois lignes et aurait derive du reste en six
        mois — c'est deja ce qui etait arrive a l'ancienne version du texte tape.
        """
        if not self._file:
            return False
        empeche = self._file_blocage(ecrit)
        if empeche or getattr(self.worker, "occupe", False):
            # On le DIT : une file qui reste pleine sans un mot ressemble a une file cassee,
            # et c'est le moment precis ou l'on attendait qu'elle parte.
            if empeche:
                self._file_publier(empeche)
            return False
        rang = next(i for i, m in enumerate(self._file) if not m.get("retenu"))
        suivant = self._file.pop(rang)
        self._file_en_route = suivant
        self._file_publier()
        self._voir("ordre", texte="message mis à la suite — il part maintenant")
        # Les photos qui l'accompagnaient ont ete mises de cote AVEC lui : le composeur a
        # pu servir dix fois entre-temps. On les repose juste avant, c'est `_avec_jointes`
        # qui les consomme.
        if suivant["jointes"]:
            self._jointes = list(suivant["jointes"])
        self.marquer_tape()
        # `self.sess` retombe sur `self.session`, qui LEVE hors activite. Ici on est
        # justement hors de tout tour de parole — c'est la definition du moment ou la file
        # part — et l'exception remonterait jusqu'a la pompe d'evenements, qu'elle tuerait.
        try:
            parole = self.sess.generate_reply(user_input=suivant["texte"],
                                              input_modality="text")
        except Exception:
            # On ne jette pas : la session revient, et un message perdu en silence est
            # exactement ce que cette file devait empecher.
            log.debug("la session a refuse le message de la file", exc_info=True)
            self._file.insert(rang, suivant)
            self._file_en_route = None
            self._file_publier("session indisponible — garde ici, renvoie-le à la main")
            log.warning("file : pas de session pour partir, %d message(s) gardes",
                        len(self._file))
            return False
        # Un ordre local, ou un « arrete » tombe entre-temps : il ne passera jamais par
        # l'envoi a Claude, donc c'est la fin de la parole qui le solde.
        if hasattr(parole, "add_done_callback"):
            parole.add_done_callback(self._file_arrivee)
        return True

    def _armer_la_delivrance(self):
        """Un bilan mis de côté doit TOUJOURS finir par être dit."""
        if self._livreur and not self._livreur.done():
            return
        self._livreur = asyncio.create_task(self._delivrer_quand_meme())

    async def _delivrer_quand_meme(self):
        """Dire ce qu'on gardait quand la suite promise ne vient pas.

        C'est le filet de la version precedente, et il manquait. Mettre un tour de cote est
        un PARI : que le harnais va rappeler Claude a la fin de la tache de fond, et qu'on
        dira tout d'un coup. Quand ce rappel n'arrive pas — tache qui ne finit jamais,
        notification perdue, liaison tombee entre-temps — le pari se solde par un silence
        definitif. Echanger deux ecoutes contre zero ecoute n'est pas une amelioration.
        """
        try:
            while self._tours_en_attente:
                await asyncio.sleep(self.DELAI_RECOUDRE)
                if not self._tours_en_attente:
                    return
                trop_long = bool(self._silence_depuis) and (
                    time.monotonic() - self._silence_depuis > self.SILENCE_MAX_S)
                # Un tour qui tourne VRAIMENT est la suite qu'on attendait : on la laisse
                # venir, elle dira tout. Mais pas au-dela du plafond — un tour qui dure une
                # demi-heure ne justifie plus de me taire sur ce qui est deja fait.
                if getattr(self.worker, "occupe", False) and not trop_long:
                    continue
                self._voir("attente_fond", tours=0, quoi=[],
                           texte="la suite annoncée n'est pas venue — je dis maintenant "
                                 "ce que j'avais gardé plutôt que de le garder pour rien")
                log.warning("bilan delivre par le filet apres %s s d'attente",
                            self.DELAI_RECOUDRE)
                await self._lire(self._debrief(self._recoudre()))
                return
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("le filet de delivrance est tombe")

    def _en_attente_de_fond(self, journal_) -> bool:
        """Ce tour est-il un accusé de réception plutôt qu'une réponse ?

        Il l'est quand Claude a rendu la parole en laissant tourner ce qu'il venait de
        lancer : le harnais le rappellera à la fin de la tâche, donc une vraie réponse
        arrive derrière. La dire maintenant coûte une écoute pour « c'est lancé ».

        Quatre cas la font dire quand même, et chacun vaut mieux qu'un silence :
        un travail coupé en route, une question dont j'attends la réponse, trop de tours
        déjà mis de côté, ou une attente qui dure trop.
        """
        if not getattr(journal_, "fond_en_cours", None):
            return False
        if getattr(journal_, "pourquoi_arrete", lambda: None)():
            return False
        ecrit = (getattr(journal_, "textes", None) or [""])[-1]
        if question_en_plan.attend_une_reponse(ecrit):
            return False
        if len(self._tours_en_attente) >= self.ATTENTES_MAX:
            return False
        if self._silence_depuis and time.monotonic() - self._silence_depuis > self.SILENCE_MAX_S:
            return False
        return True

    def _recoudre(self, journal_=None):
        """Un seul journal pour tout ce qu'on a tu, le tour qui conclut compris.

        `journal_` absent, c'est le filet qui appelle : il n'y a pas de tour qui conclut,
        justement, et on recoud ce qu'on a.
        """
        if not self._tours_en_attente:
            return journal_
        tete, *milieu = self._tours_en_attente
        self._tours_en_attente = []
        self._silence_depuis = None
        suite = [*milieu, journal_] if journal_ is not None else milieu
        enchainer = getattr(tete, "enchainer", None)
        if not enchainer:
            return journal_ if journal_ is not None else tete
        return enchainer(*suite)

    async def _attendre_son_tour(self):
        """Attendre qu'aucune autre conversation ne soit en train de lire.

        Deux voix sur les mêmes haut-parleurs ne s'additionnent pas, elles s'annulent : on ne
        comprend ni l'une ni l'autre. Celle qui arrive en second attend son tour.

        Le plafond existe pour la même raison que le bail périmé : un agent tué en pleine
        lecture ne libère rien, et le silence définitif des autres serait un prix absurde.
        """
        if not self.inscription:
            return
        limite = time.monotonic() + 90
        annonce = False
        while time.monotonic() < limite:
            autre = self.inscription.parole_ailleurs()
            if autre is None:
                return
            if not annonce:
                annonce = True
                self._voir("attente", texte=f"une autre conversation lit sa réponse "
                                            f"(session {autre}) — j'attends mon tour")
            await asyncio.sleep(0.4)
        log.warning("attente de parole abandonnée après 90 s")

    async def _lire(self, source, cle: str | None = None):
        """Lire une réponse : attendre son tour, prendre la parole, la rendre à la fin.

        La poignée est conservée pour que la page puisse couper CETTE lecture — et non
        « la parole en général » — et pour pouvoir la relancer si elle a été coupée.
        """
        await self._attendre_son_tour()
        if self.inscription:
            self.inscription.prendre_parole()
        # SANS `await`. `say()` rend la poignee tout de suite ; ATTENDRE une poignee attend
        # la fin de la lecture — `SpeechHandle.__await__` appelle `wait_for_playout()`. Le
        # code attendait donc, et c'est exactement ce que le commentaire d'en dessous jurait
        # d'eviter. Trois consequences, toutes constatables : pendant toute la lecture
        # `self._lecture` valait encore None, donc « couper » ne coupait rien ; l'evenement
        # « lecture actif=True » partait quand la voix s'etait deja tue, donc le bandeau et
        # la retenue des messages ne se declenchaient jamais ; et une relecture, attendue
        # depuis la boucle de lecture de la WebSocket, gelait les commandes de la page.
        try:
            poignee = self.sess.say(source, allow_interruptions=True)
        except Exception:
            # Le bail de parole n'etait rendu que par le rappel de fin. Une lecture qui
            # leve — session LiveKit perdue, salle fermee — le gardait donc jusqu'a sa
            # peremption : trois minutes pendant lesquelles les autres conversations
            # attendaient leur tour en silence, puis parlaient toutes ensemble.
            if self.inscription:
                self.inscription.liberer_parole()
            raise
        self._lecture = poignee

        def rendre(_):
            if self.inscription:
                self.inscription.liberer_parole()
            if self._lecture is poignee:
                self._lecture = None
            # Entendue JUSQU'AU BOUT, et par quelqu'un : une lecture coupee n'est pas une
            # reponse ecoutee, et un agent lance sans haut-parleur (« console --text », ce
            # que fait le tableau de bord) finit ses lectures sans avoir rien dit.
            sortie = getattr(getattr(self.sess, "output", None), "audio", None)
            entendue = sortie is not None and not getattr(poignee, "interrupted", False)
            self._voir("lecture", actif=False, id=cle or self._id_parole, entendue=entendue)

        # Rendue par rappel, pas en attendant ici : la pompe doit rester libre de traiter
        # l'événement suivant pendant que la voix parle.
        poignee.add_done_callback(rendre)
        self._voir("lecture", actif=True, id=cle or self._id_parole)
        return poignee

    def couper_lecture(self) -> bool:
        """Couper la lecture en cours, et elle seule."""
        if self._lecture is not None and not self._lecture.done():
            self._lecture.interrupt()
            return True
        return False

    async def relire(self, cle: str | None = None) -> bool:
        """Relire une réponse déjà dite. Sans clé, la dernière.

        Utile quand la lecture a été coupée — par une interruption, par un bruit, par un
        clic — parce que le texte existe toujours et qu'une deuxième synthèse ne coûte que
        des caractères, là où refaire le tour coûterait le travail entier.
        """
        voulu = self._paroles.get(cle) if cle else None
        texte = voulu or self._dernier_debrief
        if not texte:
            return False
        # Relire celle d'il y a trois tours doit allumer SA ligne, pas la derniere.
        await self._lire(texte, cle if voulu else None)
        return True

    async def _mesurer_quota(self):
        """De combien les fenêtres ont bougé pendant le tour qui vient de finir."""
        depart, self._quota_depart = self._quota_depart, {}
        try:
            ecarts = await self.quota.mesurer(depart)
        except Exception:
            log.debug("mesure de quota impossible", exc_info=True)
            return
        if ecarts:
            self._voir("tour_quota", ecarts=ecarts,
                       texte=self.quota.dire_ecarts(ecarts))

    async def _executer(self, intention: str, texte: str = "") -> str | None:
        """Runs a local order. Returning None means: say nothing at all."""
        if intention == "modele":
            # Voice switches are temporary by design: "pour cette tâche" means this task,
            # and the base model comes back on its own once the turn ends.
            cle = modele_demande(texte)
            if not cle:
                # "change de modèle" tout court n'indique rien : deviner serait pire que
                # demander, surtout quand la bascule invalide le cache de prompt.
                dispo = ", ".join(l.split(" —")[0] for _, l in config.MODELES.values())
                return f"sur quel modèle ? {dispo}."
            libelle = await self.worker.changer_modele(cle, temporaire=True)
            if not libelle:
                # Un couple refusé n'est pas un modèle inconnu : le dire tel quel, sinon on
                # croit avoir mal prononcé le nom et on répète le même ordre indéfiniment.
                return (getattr(self.worker, "refus_credits", "")
                        or "je ne connais pas ce modèle.")
            retour = " juste pour cette tâche" if cle != config.cle_du_modele(
                config.WORKER_MODEL) else ""
            return f"d'accord, je passe sur {libelle}{retour}."
        if intention == "micro":
            return self.couper_micro()
        if intention == "silence":
            # Shut up without stopping the work. Confirming out loud would defeat it.
            self.sess.interrupt()
            return None
        if intention == "arret":
            # Une question sans delai a besoin d'une porte, et c'est celle-ci. Sans ce
            # denouement, « arrete » laissait la question en vol : le tour ne se terminait
            # pas, puisque plus rien n'attendait de limite de temps pour le faire.
            if self.denouer_attente():
                return "d'accord, je laisse la question de côté."

            # No session.interrupt() here: it would cancel the very speech this returns,
            # which is how "arrête tout" ended up silent. Your own voice already interrupted
            # whatever was being said — that is what barge-in is for.
            await self.worker.interrompre()
            return "ok, j'arrête."
        if intention == "debloque":
            # Dit a la voix parce que c'est le seul chemin qui marche encore quand l'ecran
            # ne repond plus : la liaison avec Claude Code est morte, pas la nôtre.
            message = await self.worker.debloquer()
            return message or "je n'ai pas réussi à relancer la liaison."
        if intention == "compacte":
            return await self.worker.compacter() or "je n'ai pas pu compacter."
        if intention == "statut":
            # Le poids de la conversation fait partie de « où on en est » : c'est lui qui
            # explique qu'une question banale mette trente secondes et coûte un quart de
            # dollar, et on ne peut pas le deviner en regardant l'écran.
            poids = self.worker.poids()
            suite = f" — {poids}." if poids else ""
            if self.worker.occupe:
                return self.worker.journal.resume_court() + "." + suite
            return "il n'y a rien en cours." + suite
        if intention == "repete":
            return self._dernier_debrief or "je ne t'ai encore rien dit."
        if intention == "quota":
            return self.quota.resume_parle() if self.quota else "je n'ai pas le quota."
        return None

    def appliquer_micro(self, publier: bool = True) -> bool:
        """Aligne l'entree audio sur « voulu ET autorisé ». Renvoie l'etat effectif.

        Un seul endroit calcule l'etat reel du micro. Deux endroits qui l'ecrivent finissent
        toujours par se contredire, et le symptome serait le pire possible : croire qu'on est
        ecoute alors qu'on ne l'est pas, ou l'inverse.
        """
        bail = self.inscription.detient_micro() if self.inscription else True
        effectif = self.micro_voulu and bail
        try:
            self.sess.input.set_audio_enabled(effectif)
        except Exception:
            log.debug("micro non applicable pour l'instant", exc_info=True)
            return effectif
        # Le quota ne se consomme que micro ouvert : c'est la seule mesure honnete de ce qui
        # part vers le fournisseur. La mesurer ici plutot qu'a cote garantit qu'elle suit
        # l'etat REEL du micro, pas l'intention.
        consommation.micro(effectif)
        # Couper le micro vaut « j'ai fini de parler ».
        #
        # En manuel, la fin de tour vient du VAD. Si le micro se coupe PENDANT la parole, ce
        # signal peut ne jamais arriver : le texte deja transcrit resterait alors dans la
        # barre sans decompte et sans envoi, et rien n'expliquerait pourquoi. La coupure
        # tranche donc elle-meme — ouvrir_fenetre decidera d'attendre, d'envoyer ou de
        # retenir, exactement comme un silence normal.
        if config.TOUR_MANUEL and not effectif and self._dit.strip():
            self.ouvrir_fenetre()
        # Fermer le micro solde le chrono sur disque : c'est le moment ou le chiffre change
        # pour de bon, donc celui ou la page doit l'apprendre.
        if not effectif and self._sur_conso:
            self._sur_conso()
        if publier:
            self._voir("micro", actif=effectif, voulu=self.micro_voulu, bail=bail)
        return effectif

    def couper_micro(self) -> str:
        """Cuts the input and returns what to say about it.

        Entrée seulement. Couper le micro ne touche PAS à la parole en cours, et c'est
        délibéré : « arrête de m'écouter » et « arrête de parler » sont deux demandes
        différentes, et les confondre coupait la phrase en train d'être dite. Il existe déjà
        deux chemins pour faire taire la voix — l'ordre « chut » et le bouton d'arrêt — donc
        les lier ici ne rendait aucun service et retirait un choix.

        Le message est dit après la coupure, jamais avant : la coupure doit être immédiate, et
        comme elle ne concerne que l'entrée, la confirmation s'entend quand même. Elle nomme
        toujours le chemin du retour : micro fermé, on ne peut plus demander à le rouvrir."""
        self.micro_voulu = False
        self.appliquer_micro()
        suite = "la réflexion continue" if self.worker.occupe else "j'attends tes instructions"
        return f"le micro est bien coupé, {suite}. Touche m ou le bouton pour le rouvrir."

    async def _debrief(self, journal_):
        """Feeds TTS and the page from the same stream, so what you read is what you hear."""
        morceaux = []
        # Un identifiant par réponse : sans lui, « relire » ne pourrait viser que la dernière,
        # alors que ce qu'on veut relire est souvent celle d'avant.
        self._n_paroles += 1
        cle = f"p{self._n_paroles}"
        self._id_parole = cle
        # A quelle reponse ECRITE appartient ce bilan. La page le devinait a l'ordre
        # d'arrivee, et l'ordre ment des qu'on enchaine : un message en file part AVANT le
        # bilan du tour qu'il suit, donc le bilan se rangeait dans la reponse suivante, ou
        # dans une bulle a part qui perdait son bouton. Un tour sans un mot ecrit recoit un
        # identifiant a lui : on peut l'ecouter, donc il faut pouvoir le retenir.
        rids = [r for r in getattr(journal_, "reponses", None) or [] if r]
        if rids:
            reponse = rids[-1]
        elif getattr(journal_, "textes", None):
            reponse = ""
        else:
            reponse = f"voix-{uuid.uuid4().hex}"
        de_qui = {"reponse": reponse} if reponse else {}
        async for bout in self.porte_parole.dire_flux(journal_):
            morceaux.append(bout)
            self._voir("voix", texte=bout, suite=True, id=cle, **de_qui)
            yield bout
        # La raison d'un arret anormal est dite EN DUR, apres le debrief : passee par le
        # porte-parole elle aurait ete reformulee, et surtout elle pouvait sauter — c'est un
        # modele qui reecrit, et une phrase sur deux est deja ecartee par la verification des
        # faits. Or c'est la seule information qui explique un travail interrompu ; la perdre
        # ramene exactement au symptome de depart, « il s'arrete sans raison ».
        arret = getattr(journal_, "pourquoi_arrete", lambda: None)()
        if arret:
            phrase = (" " if morceaux else "") + arret + "."
            morceaux.append(phrase)
            self._voir("voix", texte=phrase, suite=True, id=cle, **de_qui)
            yield phrase
        # Kept so "répète" can say it again without paying for a second rewrite.
        self._dernier_debrief = "".join(morceaux).strip() or None
        # Est-ce que mon prochain message doit etre une REPONSE ? C'est la seule chose qu'on
        # veut savoir avant de decider d'ecouter ou non, et jusqu'ici rien ne la disait : un
        # compte rendu et une demande arrivaient dans la meme ligne, de la meme couleur. On
        # regarde l'ecrit ET le parle, parce que le bilan parle est une reecriture et qu'il
        # lui arrive de laisser tomber la question finale.
        ecrit = (getattr(journal_, "textes", None) or [""])[-1]
        demande = question_en_plan.attend_une_reponse(ecrit, self._dernier_debrief)
        self._attend_reponse = demande
        # Garde avec elle le texte qui la portait : si le message suivant n'y repond pas,
        # la question part dans la liste, et elle y part avec ce qui l'entourait.
        self._ecrit_de_la_question = ecrit if demande else None
        # Ce que cette réponse PROPOSE, et qui vivra plus longtemps qu'elle. Une question
        # posée bloque la conversation, donc on finit par la voir ; une proposition, non —
        # elle est écrite une fois, dans le message qu'on n'écoute plus parce que la tâche
        # est finie, et le message suivant l'enterre. C'est le seul endroit où l'on tient
        # le texte complet d'une réponse : après, il n'existe plus que dans le flux.
        # Et ce que ce tour vient de FAIRE cesse d'attendre. Avant l'enregistrement des
        # neuves, jamais apres : un compte rendu propose et accomplit dans le meme texte,
        # et solder apres fermerait une ligne que le tour vient d'ouvrir.
        self._solder_accomplies(ecrit)
        self._noter_propositions(ecrit)
        if self._dernier_debrief:
            self._paroles[cle] = self._dernier_debrief
            # Bornée : garder tout l'historique parlé d'une session de deux jours n'aurait
            # aucun usage et grossirait sans fin.
            if len(self._paroles) > 40:
                for vieux in list(self._paroles)[:-40]:
                    self._paroles.pop(vieux, None)
            # La ligne du flux reçoit ses boutons quand le texte complet existe.
            self._voir("parole_fin", id=cle, mots=len(self._dernier_debrief.split()),
                       attend=demande or "")
        if self.conv:
            # Le titre, apres le PREMIER echange et une seule fois. En tache de fond : un
            # appel de modele, meme sur Haiku, n'a pas a retarder la parole qui suit.
            if self.conv.tours <= 2 and not self.conv.titre:
                asyncio.create_task(self._titrer(self._dernier_tour_utilisateur or ""))
            self.conv.tour_claude(self._dernier_debrief or "", outils=journal_lignes(journal_),
                                  jetons=getattr(journal_, "jetons", None),
                                  duree=getattr(journal_, "duree_s", None),
                                  attend=demande)

    def _session_des_propositions(self) -> str:
        """A quelle conversation rattacher ce qui est retenu.

        C'est l'identifiant de session, et c'est le bon : une conversation reprise le
        GARDE d'une reprise a l'autre — mesure du 26 novembre 2026, 557 transcrits pour
        26 sessions, dont une seule porte les 78 reprises de « home sweet home ». Le
        fichier du transcrit, lui, est neuf a chaque relance : s'y rattacher donnerait une
        liste vide a chaque ouverture.

        Le repli compte. `conv.session_id` n'est pose qu'au premier message rendu par le
        SDK ; sans lui, l'entree partirait SANS session — donc invisible partout, puisque
        le serveur ne montre que la conversation courante. Deux des quinze entrees du
        registre etaient dans cet etat.
        """
        sid = getattr(self.conv, "session_id", "") or ""
        if sid:
            return sid
        try:
            return journal.session_a_reprendre() or ""
        except Exception:
            log.debug("session des propositions inconnue", exc_info=True)
            return ""

    def _noter_propositions(self, ecrit: str | None) -> None:
        """Retenir ce que cette réponse propose, et dire combien attendent.

        Tout est entouré : une liste de bonnes idées ne vaut pas qu'on perde une réponse
        parce que son fichier JSON était illisible.
        """
        try:
            texte = ecrit or self._dernier_debrief or ""
            neuves = propositions.enregistrer(
                propositions.extraire(texte),
                projet=getattr(self.conv, "projet", "") or "",
                session=self._session_des_propositions(),
                conversation=getattr(getattr(self.conv, "fichier", None), "name", "") or "",
                # La reponse entiere, pour que chaque ligne garde le paragraphe d'ou elle
                # vient. C'est ici ou nulle part : apres, elle n'existe plus que dans le flux.
                reponse=texte)
        except Exception:
            log.debug("propositions : extraction impossible", exc_info=True)
            return
        if neuves:
            self._voir("propositions", combien=len(neuves),
                       total=propositions.compter(),
                       textes=[p["texte"] for p in neuves])
            self._ficher_plus_tard(neuves, texte)

    def _ficher_plus_tard(self, neuves: list[dict], reponse: str = "") -> None:
        """Faire de chaque ligne retenue une FICHE, en arriere-plan.

        « Je veux vraiment qu'en voyant le truc, je sache de quoi parle le sujet,
        qu'est-ce que je fais en envoyant le dev la-dessus. » Le decapage par expression
        reguliere ote l'amorce ; il ne peut ni dire si c'est une nouveaute ou une
        correction, ni dire pourquoi, ni dire ce que ça change — et il ne peut surtout pas
        reconnaitre qu'une phrase n'etait pas une tache du tout. Un modele le peut, en
        voyant le compte rendu entier.

        La REPONSE part avec : sans elle, le modele juge une phrase hors de son paragraphe,
        et c'est exactement ce qui produisait « Clore un sondage — aucun connecteur
        n'expose HandleMatrixPollEnd ».

        Hors boucle — les tests unitaires appellent ces methodes a nu — on ne tente rien :
        le texte d'origine fait foi, et c'est exactement le repli prevu.
        """
        if not neuves:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        asyncio.create_task(self._ficher(neuves, reponse))

    async def _ficher(self, neuves: list[dict], reponse: str = "") -> None:
        try:
            from porte_parole import qualifier
            fiches = await qualifier(reponse, [p["texte"] for p in neuves])
        except Exception:
            log.debug("fiches indisponibles", exc_info=True)
            return
        if not fiches:
            return
        sorties = 0
        for p, fiche in zip(neuves, fiches):
            try:
                if fiche.get("rien"):
                    # Ce n'etait pas une tache. Elle sort de la liste sans passer par
                    # « ecarte » : ecarter est le geste de Mathieu, et le confondre avec
                    # un tri automatique lui ferait relire, sous « deja tranche », des
                    # decisions qu'il n'a jamais prises.
                    propositions.sans_tache(p["cle"])
                    sorties += 1
                else:
                    propositions.preciser(p["cle"], fiche)
            except Exception:
                log.debug("fiche non ecrite", exc_info=True)
        # La page relit sa liste : les lignes qu'elle affiche viennent de changer de texte,
        # certaines ont disparu, et rien d'autre ne le lui dirait.
        self._voir("propositions", total=propositions.compter(), triees=sorties)

    def _solder_accomplies(self, ecrit: str | None) -> None:
        """Fermer les propositions que CE tour vient de faire.

        Le defaut, dit tel quel : « la feature est dev, et la question continue d'exister
        dans socle ». `_solder_propositions` ne regarde que la demande de Mathieu ; il ne
        voit donc jamais ce qui se fait sans qu'on l'ait reclame, c'est-a-dire le cas
        normal d'un chantier. La carte du tableau continuait alors de proposer de lancer
        un travail deja livre — et une liste qui ne decroit pas se ferme et ne se rouvre
        plus.

        Tout est entoure, meme raison que `_noter_propositions` : une liste de bonnes
        idees ne vaut pas qu'on perde une reponse parce que son fichier JSON etait
        illisible.
        """
        try:
            texte = ecrit or self._dernier_debrief or ""
            fermees, candidates = propositions.solder_accomplies(
                texte, projet=getattr(self.conv, "projet", "") or "")
        except Exception:
            log.debug("propositions : solde des accomplies impossible", exc_info=True)
            return
        if fermees:
            self._voir("propositions", faites=len(fermees), total=propositions.compter())
        self._arbitrer_plus_tard(candidates, texte)

    def _arbitrer_plus_tard(self, candidates: list[dict], reponse: str = "") -> None:
        """Faire trancher par un modele celles que le crible ne sait pas trancher.

        Meme forme que `_ficher_plus_tard`, et pour les memes raisons : en tache de fond,
        parce que rien ne l'attend ; hors boucle on ne tente rien, et le crible seul fait
        foi — c'est exactement le repli prevu, et c'est le comportement d'avant.

        L'appel ne part QUE si le crible a designe quelqu'un. Un tour qui ne raconte aucun
        accompli, ou qui n'en raconte aucun ressemblant a ce qui attend, ne coute rien.
        """
        if not candidates:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        asyncio.create_task(self._arbitrer(candidates, reponse))

    async def _arbitrer(self, candidates: list[dict], reponse: str = "") -> None:
        try:
            from porte_parole import solder
            verdicts = await solder(reponse, [p.get("texte", "") for p in candidates])
        except Exception:
            log.debug("arbitrage du solde indisponible", exc_info=True)
            return
        if not verdicts:
            return
        fermees = 0
        for p, faite in zip(candidates, verdicts):
            if not faite:
                continue
            try:
                # L'etat de Mathieu, pas un etat a part : ce qui est fait est fait, et la
                # ligne reste lisible sous « deja tranche ». Rien ne disparait vraiment.
                if propositions.marquer(p["cle"], "faite"):
                    fermees += 1
            except Exception:
                log.debug("solde non ecrit", exc_info=True)
        if fermees:
            # La page relit sa liste : des lignes viennent d'en sortir, et rien d'autre ne
            # le lui dirait.
            self._voir("propositions", faites=fermees, total=propositions.compter())

    def _garder_question(self, question: str | None, reponse: str) -> None:
        """Une question laissee sans reponse ne se perd pas : elle rejoint la liste.

        Le defaut qu'on corrige, dit tel quel : « je vois quelque chose qui est en attente,
        qui n'a pas ete traite au cours de la derniere conversation — je n'ai pas repondu a
        cette question — et ca n'arrive jamais dans ma liste. » En effet : la pastille
        `attend ta reponse` vit le temps d'un tour. Au message suivant elle s'efface, que la
        question ait ete honoree ou non, et il ne reste rien nulle part.

        Le message d'apres est le seul juge possible, et il ne peut etre lu qu'ici : c'est
        le point unique ou l'on tient a la fois la question posee et ce qui lui a ete
        repondu. Tout est entoure — une question gardee ne vaut pas qu'on perde un message.
        """
        if not question:
            return
        try:
            if propositions.repond_a(reponse, question):
                return
            neuves = propositions.enregistrer(
                [question], genre="question",
                projet=getattr(self.conv, "projet", "") or "",
                session=self._session_des_propositions(),
                conversation=getattr(getattr(self.conv, "fichier", None), "name", "") or "",
                # La reponse qui PORTAIT la question — pas celle en cours, qui n'existe pas
                # encore. Une question nue (« Le premier ou le second ? ») est illisible
                # trois semaines apres sans les deux options qui la precedaient.
                reponse=getattr(self, "_ecrit_de_la_question", "") or "")
        except Exception:
            log.debug("propositions : question non gardee", exc_info=True)
            return
        if neuves:
            # `sorte`, pas `genre` : `genre` est le NOM de l'evenement cote flux
            # (`e.genre === "propositions"`), et le repasser en mot-cle ferait tomber
            # l'appel — la question serait enregistree, et la page ne l'apprendrait jamais.
            self._voir("propositions", combien=len(neuves), sorte="question",
                       total=propositions.compter(),
                       textes=[p["texte"] for p in neuves])
            # Et PAS de fiche. Une question se garde telle qu'elle a ete posee, pour deux
            # raisons qui vont dans le meme sens. Le tri d'abord : le modele repond « rien »
            # a une question — c'en est une, elle ne decrit aucun travail — et elle
            # quitterait la liste, c'est-a-dire exactement le defaut que garder la question
            # existe pour corriger. Le titre ensuite : « repondre » remet la question
            # CITEE dans la barre, et un « oui » tout nu trois jours apres n'a de sens que
            # si c'est bien la question qu'on relit. La reecrire a l'imperatif — ce que
            # faisait la version d'avant — rendait les deux faux d'un coup.

    def _solder_propositions(self, texte: str) -> None:
        """Fermer celles que ce message vient de demander.

        Sans ça, la liste ne se vide jamais : on met la chose en place, et la proposition
        reste affichée comme si personne ne s'en était occupé. Une liste qui ne décroît
        pas se ferme et ne se rouvre plus.
        """
        try:
            faites = propositions.resoudre(texte)
        except Exception:
            log.debug("propositions : solde impossible", exc_info=True)
            return
        if faites:
            self._voir("propositions", faites=len(faites), total=propositions.compter())

    async def _ajuster_effort(self, texte: str) -> None:
        """Mettre l'effort au niveau que CETTE demande merite, avant de la transmettre.

        Deux garde-fous, et ils disent ce qu'on respecte. « ultracode » n'est jamais touche :
        il se demande a la main, il coute dix fois un tour normal, et l'automatique n'a pas a
        defaire un choix pareil. Un niveau choisi a la main non plus — c'est une decision, et
        une decision qui ne tient pas jusqu'au message suivant n'en est pas une.

        Et un troisieme, mesure le 8 octobre 2026, qui corrige une erreur que ce commentaire
        affirmait lui-meme : **le changement d'effort DETRUIT le cache de prompt.** Mesure
        directe, meme session reprise, conversation de 45 000 jetons :

            tour ordinaire                 relu 45 365   reecrit      57
            tour apres bascule d'effort    relu      0   reecrit 45 822

        Tout le prefixe est reecrit. L'ancienne mesure regardait le tour d'APRES, ou le cache
        est effectivement revenu — d'ou la conclusion inverse. Le prix n'est pas anodin :
        l'ecriture de cache coute vingt fois sa lecture, donc une bascule equivaut a vingt
        allers-retours de relecture. Sur une conversation de 500 000 jetons en Opus, c'est
        cinq dollars par bascule.

        D'ou le seuil. Ce que l'effort fait baisser, c'est la SORTIE, qui ne pese que 5 % de
        la facture ; une bascule ne se rembourse donc qu'en economisant beaucoup
        d'allers-retours, et seulement tant que le prefixe reecrit reste petit. En dessous du
        seuil la bascule coute des centimes et l'ajustement garde tout son sens ; au-dessus,
        elle coute plus qu'elle ne rapportera, et on garde le niveau en place.

        Le niveau choisi a la main, lui, passe toujours : c'est une decision, pas une
        optimisation, et elle se paie si elle se paie.
        """
        if not config.EFFORT_AUTO or self._effort_manuel:
            return
        # Au-dessus du seuil, on ne bascule plus : voir la mesure ci-dessus. Dit une fois,
        # parce qu'un ajustement qui cesse sans rien dire ressemble a une panne.
        contexte = getattr(getattr(self.worker, "journal", None), "contexte", 0) or 0
        if contexte >= config.EFFORT_AUTO_MAX_CONTEXTE:
            if not self._effort_gele:
                self._effort_gele = True
                self._voir("log", niveau="INFO", source="effort",
                           texte=(f"effort figé sur « {complexite.LIBELLES.get(getattr(self.worker, 'effort', ''), '?')} » : "
                                  f"la conversation pèse {contexte // 1000} k jetons, et "
                                  "chaque bascule en réécrirait le cache entier. "
                                  "« compacte » lui rend sa liberté."))
            return
        self._effort_gele = False
        # Un worker qui n'expose ni niveau ni moyen d'en changer n'a rien a ajuster. Le cas
        # existe : les tests du tableau branchent un double qui ne joue que le strict
        # necessaire, et l'ajustement ne doit pas etre ce qui les fait tomber.
        avant = getattr(self.worker, "effort", None)
        if not avant or not callable(getattr(self.worker, "changer_effort", None)):
            return
        if avant in complexite.JAMAIS_AUTO:
            return
        choix = complexite.evaluer(texte)
        if choix.niveau == avant:
            return
        libelle = await self.worker.changer_effort(choix.niveau)
        if not libelle:
            return          # refuse : un tour tourne encore, on garde le niveau courant
        self._voir("effort", cle=choix.niveau, niveau=choix.niveau,
                   libelle=libelle, auto=True, pourquoi=choix.pourquoi,
                   de=complexite.LIBELLES.get(avant, avant),
                   vers=complexite.LIBELLES.get(choix.niveau, choix.niveau))

    async def poser_question(self, questions: list) -> str | None:
        """Claude a une question. On la dit, on attend la reponse, on la lui rend.

        C'est le pendant manquant de `demander_permission` : le worker savait demander
        l'autorisation de faire quelque chose, mais pas demander ce qu'on voulait. L'outil
        rendait donc « the user did not answer » et Claude expliquait poliment que la session
        etait non-interactive — devant quelqu'un qui l'ecoutait.

        La reponse est rendue en texte libre. Les options proposees sont dites, mais rien
        n'oblige a en choisir une : le CLI accepte une phrase, et a l'oral c'est le mode
        naturel — on repond « la deuxieme, mais garde l'ancien » bien plus souvent qu'on ne
        recite un intitule.

        **On attend. Sans limite.** Il y avait ici un delai de cinq minutes au bout duquel
        l'outil rendait « pas de reponse » et Claude reprenait la main — c'est-a-dire
        tranchait tout seul la question qu'il venait de poser. Le raisonnement d'origine
        (« le cout d'attendre est nul, celui d'abandonner est un tour perdu ») etait le bon ;
        la conclusion s'arretait un cran trop tot. Une question posee veut dire qu'aucune des
        reponses n'est evidente : la trancher a la place de quelqu'un parce qu'il etait au
        telephone est precisement le pire moment pour le faire, et personne ne saura jamais
        qu'un choix a ete pris.

        Ce qui remplace le delai, ce n'est pas rien : la question devient un ETAT. Elle est
        republiee a chaque reconnexion, elle est lisible de l'exterieur dans /etat.json, et
        elle survit a la fermeture de l'application — au relancement, on la retrouve. Et
        « arrete » la denoue, parce qu'une attente sans fin a besoin d'une porte."""
        boucle = asyncio.get_running_loop()
        self.question_en_cours = boucle.create_future()

        morceaux, pour_la_page = [], []
        for q in questions:
            libelle_q = str(q.get("question") or "").strip()
            # L'option voyage ENTIERE vers la page : son intitule et sa description. La
            # description etait jetee ici, et c'est elle qui porte le compromis — « garde
            # l'historique mais double le temps de build ». Sans elle, on choisit entre deux
            # etiquettes sans savoir ce qu'elles engagent, ce qui est exactement ce que la
            # question cherchait a eviter.
            options = [{"titre": str(o.get("label") or "").strip(),
                        "detail": str(o.get("description") or "").strip()}
                       for o in (q.get("options") or []) if o.get("label")]
            if not libelle_q:
                continue
            titres = [o["titre"] for o in options]
            morceaux.append(libelle_q + (" " + " ou ".join(titres) + " ?" if titres else ""))
            pour_la_page.append({"question": libelle_q, "options": options,
                                 "entete": str(q.get("header") or "").strip(),
                                 # Plusieurs reponses possibles : la page doit le savoir,
                                 # sinon le premier toucher ferme un choix qui en acceptait
                                 # trois.
                                 "multi": bool(q.get("multiSelect"))})
        if not morceaux:
            self.question_en_cours = None
            return None

        dite = " ".join(morceaux)
        # Le meme identifiant sur les deux publications : c'est ce qui permet a la reponse
        # d'eteindre l'attente de SA question au lieu d'empiler une seconde ligne qui tourne.
        marque = f"q{id(self.question_en_cours):x}"
        self._voir("question", id=marque, texte=dite, questions=pour_la_page)
        self._ouvrir_attente(marque, dite, pour_la_page)
        await self.sess.say(self._parler(dite), allow_interruptions=True)
        try:
            reponse = await self.question_en_cours
        except asyncio.CancelledError:
            # Une session qui MEURT passe par ici : fermer le processus annule ses taches, et
            # celle-ci attendait une reponse. On eteint donc l'attente a l'ecran — plus
            # personne n'ecoute cette reponse-la, le tour qui la portait n'existe plus — mais
            # on GARDE la question sur le disque. C'est tout ce pourquoi le disque existe :
            # effacer ici, c'est effacer au seul moment ou la trace sert, et on revenait sur
            # une conversation arretee sans jamais savoir qu'elle attendait quelque chose.
            self._fermer_attente(sur_disque=False)
            # Et on le DIT, tant que la liaison vit encore. Une mort propre laisse le temps
            # de cette ligne ; elle arrive dans le journal de la page et dans celui du
            # service, donc on sait apres coup ce qui est reste en plan.
            try:
                self._voir("log", niveau="WARNING", source="question",
                           texte=("la session s'arrête sur une question sans réponse — "
                                  f"« {dite[:120]} ». Elle est gardée : elle revient à la "
                                  "réouverture de cette conversation."))
            except Exception:
                log.debug("question en plan non signalee", exc_info=True)
            self.question_en_cours = None
            raise
        finally:
            self.question_en_cours = None
        self._fermer_attente()
        self._voir("question", id=marque, texte=dite, questions=pour_la_page,
                   reponse=reponse or "(sans réponse — interrompue)")
        return reponse

    def _ouvrir_attente(self, marque: str, dite: str, pour_la_page: list) -> None:
        """Déclarer qu'une question attend : à l'écran, dans /etat.json, et sur le disque.

        Les trois, parce qu'ils répondent à trois questions différentes. L'écran, pour la
        page ouverte. `/etat.json`, pour ce qui regarde la session de l'extérieur — sans quoi
        une conversation qui attend une réponse est indiscernable d'une conversation oisive,
        même silence et mêmes zéro événement. Le disque, pour que fermer l'application ne
        fasse pas disparaître la question : on la retrouve au relancement.
        """
        # « depuis » se lit a l'ecran, « quand » se calcule : une duree ne se tire pas
        # d'un « HH:MM:SS » sans date, et une question posee avant minuit se lirait dans
        # le futur. Les deux, donc, et chacun pour son usage.
        self._attente = {"id": marque, "texte": dite, "questions": pour_la_page,
                         "depuis": datetime.now().strftime("%H:%M:%S"),
                         "quand": time.time()}
        self._voir("attente_reponse", actif=True, **self._attente)
        try:
            journal.noter_question(getattr(self.worker, "session_id", None), self._attente)
        except Exception:
            log.debug("question non enregistree sur le disque", exc_info=True)

    def _fermer_attente(self, sur_disque: bool = True) -> None:
        """Éteindre l'attente. `sur_disque=False` l'éteint à l'écran SEULEMENT.

        Les deux ne disent pas la même chose. L'écran dit « plus personne n'attend ta réponse
        ici » ; le disque dit « cette conversation est restée sur une question ». Une question
        répondue éteint les deux. Une session qui meurt n'éteint que le premier — sinon la
        seule trace qui devait survivre à la mort disparaît avec elle.
        """
        if not getattr(self, "_attente", None):
            return
        marque = self._attente.get("id", "")
        self._attente = None
        self._voir("attente_reponse", actif=False, id=marque)
        if not sur_disque:
            return
        try:
            journal.effacer_question(getattr(self.worker, "session_id", None))
        except Exception:
            log.debug("question non effacee du disque", exc_info=True)

    def denouer_attente(self) -> bool:
        """Rendre la main quand on ne veut plus répondre. La porte de l'attente sans fin.

        Sans elle, « arrête » ne pourrait rien : la question n'a plus de délai, donc plus rien
        ne la termine de lui-même. On rend `None`, exactement ce que l'ancien délai rendait —
        l'outil dira qu'il n'a pas eu de réponse, et Claude reprendra la main en le SACHANT.
        """
        if self.question_en_cours and not self.question_en_cours.done():
            self.question_en_cours.set_result(None)
            return True
        return False

    async def demander_permission(self, action: str, libelle: str) -> bool:
        """Awaited by the worker's can_use_tool, so the session really waits for an answer."""
        boucle = asyncio.get_running_loop()
        self.permission_en_cours = boucle.create_future()
        self._voir("permission", texte=f"je veux {action}")
        await self.sess.say(self._parler(f"je veux {action}. Je le fais ?"),
                               allow_interruptions=True)
        try:
            accord = await asyncio.wait_for(self.permission_en_cours, timeout=120)
        except asyncio.TimeoutError:
            accord = False
        self._voir("permission", texte=f"je veux {action}",
                   decision="autorisé" if accord else "refusé")
        return accord


def _stt(vad):
    """La chaîne de reconnaissance, assemblée depuis la table des moteurs.

    L'ordre par défaut suit une logique de budget : les quotas MENSUELS d'abord — ils
    reviennent, autant les dépenser — puis les CRÉDITS uniques, qu'on garde pour quand les
    mensuels sont épuisés, puis le local, illimité mais lent.

    `FallbackAdapter` bascule tout seul quand un moteur échoue. C'est exactement le trou qui
    avait fait perdre une session entière : le quota Azure s'épuise, chaque phrase rate, et
    rien ne prend le relais.

    Un moteur dont la clé manque est retiré de la chaîne plutôt que de faire échouer la
    première phrase. Le local ferme toujours la marche : c'est le seul qui ne peut pas manquer
    de crédit, donc le seul qui garantit qu'on ne devienne jamais sourd.
    """
    chaine = moteurs_stt.chaine()
    log.info("reconnaissance vocale : %s", moteurs_stt.resume())
    if chaine == ["local"]:
        log.warning("aucune clé de reconnaissance : moteur local seul, "
                    "compter 4 à 5 s par phrase. Vois la section Prérequis du README.")

    moteurs = []
    for cle in chaine:
        try:
            moteurs.append(moteurs_stt.construire(cle, vad))
        except Exception:
            # Un moteur qui refuse de se construire ne doit pas emporter les autres.
            log.warning("moteur « %s » inutilisable, retiré de la chaîne", cle, exc_info=True)
    if not moteurs:
        moteurs = [moteurs_stt.construire("local", vad)]
    if len(moteurs) == 1:
        return moteurs[0]
    return stt_api.FallbackAdapter(
        moteurs,
        # Court : inutile d'attendre dix secondes un service qui répond 400 en 200 ms.
        attempt_timeout=6.0,
        max_retry_per_stt=1,
    )


def _tts():
    if config.TTS_ENGINE == "azure" and config.AZURE_KEY:
        return azure.TTS(
            speech_key=config.AZURE_KEY,
            speech_region=config.AZURE_REGION,
            voice=config.AZURE_VOICE,
            language=config.LANGUAGE,
        )
    raise RuntimeError(
        "TTS indisponible. Soit VOIX_TTS=azure avec AZURE_SPEECH_KEY, soit brancher "
        "des voix Piper fr_FR-* ici (voir README)."
    )


def republier_question_laissee(tableau, agent, sid: str | None) -> dict | None:
    """Rendre à l'écran la question qu'un lancement précédent a laissée en plan.

    C'est l'autre moitié du filet. `_fermer_attente(sur_disque=False)` garde la question
    quand la session meurt ; celle-ci la ressort. Sans les deux, une conversation fermée sur
    une question redémarre muette : rien à l'écran, rien dans `/etat.json`, et le superviseur
    qui notifie les questions en attente ne voit jamais rien à notifier.

    On le dit franchement : il n'y a plus de tour en vol derrière. Répondre maintenant, c'est
    reparler à Claude — la reprise de session lui rend la question dans son contexte — pas
    remplir un formulaire resté ouvert.
    """
    laissee = journal.question_en_attente(sid)
    if not laissee:
        return None
    agent._attente = dict(laissee)
    tableau.publier("attente_reponse", actif=True, **laissee)
    tableau.publier("question", id=laissee.get("id", ""),
                    texte=laissee.get("texte", ""),
                    questions=laissee.get("questions") or [],
                    reprise=True)
    tableau.publier("log", niveau="WARNING", source="question",
                    texte=("cette conversation attendait une réponse depuis "
                           f"{laissee.get('depuis', '?')} — "
                           f"« {laissee.get('texte', '')[:120]} ». "
                           "Réponds normalement : ça repart de là."))
    return laissee


async def entrypoint(ctx: JobContext):
    tableau = Tableau(port=config.UI_PORT, ouvrir=config.UI_OUVRIR)
    url = await tableau.demarrer()
    # LiveKit's own log lines land on the page too, so "tout ce qui se passe" really is
    # everything and not just the parts I remembered to publish.
    logging.getLogger().addHandler(tableau.journal_handler())
    log.info("tableau de bord : %s", url)
    print(f"  tableau {url}")

    # ─── Les propositions déjà faites, une seule fois ───────────────────────────────
    #
    # Le registre naît vide, donc la pastille naît invisible — alors que les
    # propositions à traiter, elles, existent déjà : elles sont dans les transcripts des
    # derniers jours, et c'est précisément là qu'elles se sont perdues. On relit donc
    # dix jours en arrière au tout premier lancement. En tâche de fond : rien n'attend
    # ce travail, et la publication à la fin suffit à réveiller la page.
    async def _amorcer_propositions():
        try:
            n = await asyncio.to_thread(propositions.amorcer)
        except Exception:
            log.debug("amorce des propositions impossible", exc_info=True)
            return
        if n:
            tableau.publier("propositions", total=propositions.compter())

    asyncio.create_task(_amorcer_propositions())

    # ─── L'historique, avant tout le reste ──────────────────────────────────────────
    #
    # Reprendre une conversation rend le contexte complet à Claude, mais la page, elle,
    # vit en mémoire du processus : un nouveau processus part de rien. On relit donc ce
    # que Claude Code a écrit sur disque et on le republie.
    #
    # Ce rejeu se faisait APRÈS le lancement de « claude », et c'était la seconde moitié
    # du défaut qu'on corrige. Mesure du 8 novembre 2026 : la page de l'agent répond à
    # 7 s — c'est à cet instant que le tableau rend la main et que le téléphone y arrive
    # — et le worker n'est debout qu'à 13 s. Six secondes devant une conversation vide,
    # à se demander si on vient d'en ouvrir une neuve. C'est d'ailleurs exactement ce
    # qu'on croyait : « je reviens dessus et ça rouvre une nouvelle conversation ».
    #
    # Rien là-dedans n'a besoin du worker : la session à reprendre se lit dans l'index
    # local, l'historique dans un fichier. On part donc tout de suite, en parallèle du
    # démarrage — et quand la page se branche, l'historique est DÉJÀ dans le flux, donc
    # rejoué d'un bloc à la connexion au lieu d'arriver en gouttes, après coup, avec
    # l'animation du direct sur des lignes vieilles de trois jours.
    rejoue: dict[str, str] = {"sid": ""}

    async def _rejouer_historique(sid: str):
        # Deux fois la même conversation empilerait deux copies dans le flux : le rejeu
        # d'avant le lancement et celui d'après se croisent, et c'est normal.
        if rejoue["sid"] == sid:
            return
        if rejoue["sid"]:
            # On avait parié sur une conversation avant le lancement, « claude » en a
            # repris une autre. Garder les deux à l'écran est le pire des trois états :
            # on ne sait plus laquelle on lit.
            tableau.vider()
        rejoue["sid"] = sid
        try:
            dossier = journal.dossier_de_session(sid) or config.WORKDIR
            evenements, ecartes = await asyncio.to_thread(
                journal.rejouer_session, sid, dossier)
        except Exception:
            log.warning("historique de %s illisible", sid, exc_info=True)
            rejoue["sid"] = ""
            return
        if not evenements:
            tableau.publier("reprise",
                            texte=f"aucun historique lisible pour la session {sid}")
            return
        tableau.publier("reprise", texte=(
            f"↑ historique rechargé — {len(evenements)} lignes"
            + (f", {ecartes} plus anciennes écartées" if ecartes else "")))
        # Par lots, avec une pause : un rejeu complet fait plus de mille lignes, et tout
        # pousser d'un trait remplit la file du client jusqu'à ce qu'elle jette ses plus
        # anciens messages — on perdrait le début de la conversation qu'on vient de recharger.
        for i, e in enumerate(evenements):
            if e["genre"] == "texte":
                e.update(ecoutees.etat(e.get("rid"), e.pop("quand", None)))
            tableau.publier(e.pop("genre"), passe=True, **e)
            if i % 100 == 99:
                await asyncio.sleep(0.05)
        log.info("historique rejoué : %d lignes", len(evenements))

    # Avant le premier rejeu et la premiere reponse : c'est la date a partir de laquelle on
    # saura dire « jamais ecoutee ».
    await asyncio.to_thread(ecoutees.preparer)

    try:
        pressentie = journal.session_a_reprendre(
            config.WORKDIR, config.REPRENDRE, config.REPRISE_AUTO)
    except Exception:
        # Un index illisible ne doit pas empêcher la conversation de s'ouvrir : on perd
        # l'avance, pas la session. Le rejeu d'après le worker reste en filet.
        log.debug("session à reprendre indevinable", exc_info=True)
        pressentie = None
    if pressentie:
        asyncio.create_task(_rejouer_historique(pressentie))

    quota = Quota(tableau)
    await quota.rafraichir()

    # Une seule session à la fois, en principe. Deux agents ne se cassent pas mutuellement —
    # le tableau change de port tout seul — mais ils se disputent le micro et consomment la
    # même fenêtre de rate limit. C'est exactement ce qui s'était produit : un zombie qui
    # mangeait le quota sans que personne l'écoute. On avertit sans bloquer : le blocage
    # empêcherait aussi les cas légitimes, et un avertissement nommant le PID est ce qui
    # permet d'agir.
    deja = journal.actives(config.WORKDIR)
    if deja:
        detail = ", ".join(f"pid {d['pid']} dans {d.get('projet') or '?'}" for d in deja)
        pluriel = "s" if len(deja) > 1 else ""
        alerte = (f"{len(deja)} autre{pluriel} conversation{pluriel} en cours ({detail}) — "
                  f"le quota est partagé. « vvstop » les ferme.")
        log.warning("%s", alerte)
        # Un AVERTISSEMENT, pas une erreur. Travailler sur deux projets a la fois est un
        # usage normal, pas une panne : le micro a son bail, personne ne se casse, et rien
        # n'a echoue. En rouge, cette ligne apprenait seulement a ignorer le rouge — et une
        # vraie erreur se serait perdue au milieu.
        tableau.publier("log", niveau="WARNING", source="session", texte=alerte)

    # Le registre des conversations parallèles, et le bail sur le micro. Le micro est la
    # seule ressource vraiment exclusive : deux agents qui écoutent transcrivent la même
    # phrase, l'envoient chacun à son Claude, et consomment deux fois la même fenêtre.
    #
    # Le bail se PREND au démarrage : lancer une conversation, c'est vouloir lui parler. Les
    # autres continuent leur travail, elles arrêtent seulement d'écouter.
    inscription = pupitre.Inscription(
        projet=Path(config.WORKDIR).name, chemin=config.WORKDIR, port=tableau.port)
    inscription.prendre_micro()

    conv = journal.Conversation(
        projet=Path(config.WORKDIR).name,
        modele=config.WORKER_MODEL,
        effort=config.WORKER_EFFORT,
        reprise=config.REPRENDRE or None,
        chemin=config.WORKDIR,
    )
    log.info("conversation enregistrée dans %s", conv.fichier)
    print(f"  journal {conv.fichier}")

    porte_parole = PorteParole()
    await porte_parole.start()

    agent: Voix | None = None

    async def on_permission(action: str, libelle: str) -> bool:
        return await agent.demander_permission(action, libelle) if agent else False

    async def on_question(questions: list) -> str | None:
        return await agent.poser_question(questions) if agent else None

    worker = Worker(on_permission=on_permission, on_question=on_question,
                    tableau=tableau, conversation=conv)
    # Le worker a besoin d'une seule chose du quota : l'heure a laquelle la fenetre se
    # rouvre, quand elle s'est fermee sur un tour. Sans elle, il ne sait que reessayer trois
    # fois contre un refus date — et les trois echouent par construction.
    worker.quota = quota
    try:
        await worker.start()
    except BaseException:
        # Le tableau ECOUTE depuis le haut de cette fonction, et le rappel de fermeture
        # qui le referme n'est pose que tout en bas : un demarrage qui leve ici laissait
        # donc un processus sans conversation, accroche a son port pour toujours.
        #
        # Mesure du 14 decembre 2026 : l'agent de « echec » est mort le 8 a 11h01 sur une
        # session a reprendre qui n'existait plus, et son processus tenait encore le port
        # 7801 six jours plus tard — en ecoute, sans jamais repondre. Le lanceur voyait un
        # port occupe et attendait. « Ca met plus d'une minute et ca ne s'ouvre pas. »
        #
        # Un demarrage rate doit rendre le port, pour que la conversation suivante
        # reparte. Sans ca, chaque plantage au demarrage condamne la conversation.
        log.exception("demarrage impossible — on rend le port et on s'arrete")
        try:
            if porte_parole.client:
                await porte_parole.client.disconnect()
        except Exception:
            log.debug("fermeture du porte-parole", exc_info=True)
        try:
            inscription.liberer()
        except Exception:
            log.debug("liberation du pupitre", exc_info=True)
        await tableau.arreter()
        raise
    agent = Voix(worker, porte_parole, tableau, quota, conv)

    valeurs = config.resume()
    alerte = valeurs.pop("_alerte", "")
    valeurs["quota"] = quota.resume()
    valeurs["reconnaissance"] = (
        f"{config.STT_ENGINE} · {config.LANGUAGE} · {len(config.phrase_list())} termes biaisés"
        + (f" · repli local {config.STT_LOCAL_MODELE}"
           if config.STT_ENGINE == "auto" else ""))
    # Le port REEL, pas celui demande : avec plusieurs conversations en parallele la bascule
    # de port devient la regle, et un panneau qui annonce une adresse ou personne ne repond
    # est pire que pas d'adresse du tout.
    valeurs["tableau"] = f"http://127.0.0.1:{tableau.port}"
    valeurs["reconnaissance"] = (f"{moteurs_stt.resume()} · {config.LANGUAGE} · "
                                 f"{len(config.phrase_list())} termes biaisés")
    valeurs["journal"] = conv.fichier.name
    if config.REPRENDRE:
        valeurs["reprise de"] = config.REPRENDRE
    valeurs["_alerte"] = alerte
    tableau.publier("config", valeurs=valeurs)
    tableau.publier("modeles", **config.etat_modeles(config.WORKER_MODEL))
    # La session qu'on a reellement reprise — demandee a la main OU choisie toute seule.
    # Ne tester que config.REPRENDRE laissait la page VIDE sur une reprise automatique : le
    # contexte de Claude etait complet, mais le flux ne montrait rien, ce qui donnait
    # exactement l'impression d'une conversation neuve qu'on cherchait a corriger.
    reprise_initiale = config.REPRENDRE or (worker.reprise or {}).get("session_id")
    if reprise_initiale:
        # Le filet, et il garde sa raison d'être : le rejeu parti avant le lancement a
        # parié sur l'index local, et « claude » peut avoir repris autre chose — ou rien,
        # si la reprise a échoué. Dans le cas normal les deux identifiants sont le même et
        # cet appel ne fait rien ; dans l'autre, il corrige et le dit.
        asyncio.create_task(_rejouer_historique(reprise_initiale))

    # Et la question laissee en plan, s'il y en a une. C'est le cas qui motive tout : fermer
    # l'application sur une question en attente la faisait disparaitre avec le processus, et
    # on revenait sur une conversation arretee sans jamais savoir qu'elle attendait une
    # reponse. On la republie donc, en disant franchement qu'il n'y a plus de tour en vol
    # derriere — repondre maintenant, c'est reparler a Claude, pas remplir un formulaire resté
    # ouvert.
    if reprise_initiale:
        republier_question_laissee(tableau, agent, reprise_initiale)
        # Une page restee ouverte croit encore a la pause de l'agent d'avant.
        tableau.publier("attente_quota", actif=False, quand=0.0, texte="", seule=False,
                        manquee=False)
        agent.file_reprendre(reprise_initiale)
    # Un agent neuf n'a aucune mise a jour en attente, et une page restee ouverte croit
    # encore a celle qui vient de le lancer.
    tableau.publier("maj", voulue=False)
    agent.reprise_publier()

    # Quel moteur transcrit, et lesquels sont disponibles. Publie tot : c'est la premiere
    # question qu'on se pose quand une transcription est mauvaise.
    tableau.publier("moteurs_stt", liste=moteurs_stt.inventaire(),
                    chaine=moteurs_stt.chaine(), actif=moteurs_stt.chaine()[0],
                    direct=moteurs_stt.tete().direct,
                    impose=bool(os.environ.get("VOIX_STT", "").strip()))
    # Un moteur sans resultats intermediaires ne rend son texte QU'A LA FIN, apres que le tour
    # est parti. Consequence concrete : rien ne s'ecrit pendant qu'on parle, le texte semble
    # apparaitre sans raison, et « retenir » ne sert a rien puisqu'il n'y a rien a relire au
    # moment de decider. Le dire au lancement plutot que de laisser chercher.
    if not moteurs_stt.tete().direct:
        tableau.publier("erreur", texte=(
            f"{moteurs_stt.tete().libelle} ne transcrit qu'à la fin de chaque phrase : "
            "aucun texte ne s'écrira pendant que tu parles, et « retenir » n'aura rien à "
            "relire. Une clé Speechmatics ou Gladia (gratuites, renouvelées) rétablit "
            "l'écriture en direct — clic sur la pastille du moteur."))
    tableau.publier("delais",
                    paliers=[{"s": p} for p in config.ECOUTE_PALIERS],
                    actuel=config.ECOUTE_MIN, plafond=config.plafond_ecoute())
    tableau.publier("efforts", **config.etat_efforts(config.WORKER_EFFORT))

    vad = silero.VAD.load()
    moteur_stt = _stt(vad)
    # Le contexte du job LiveKit, capture ICI, la ou il est certain d'exister. Les moteurs de
    # reconnaissance prennent leur session HTTP dans une variable de contexte que le job
    # pose avant d'appeler ce point d'entree ; une requete arrivant par la route web tourne
    # dans une tache creee par aiohttp, et rien ne garantit qu'elle en herite. Verifie : hors
    # de ce contexte, Deepgram et Gladia refusent net (« outside of a job context »). On
    # rejoue donc ce contexte autour de chaque transcription de fichier. Si la tache en
    # heritait deja, c'est sans effet ; sinon, c'est ce qui la fait marcher.
    contexte_job = contextvars.copy_context()

    # Une bascule de moteur doit s'annoncer. Sans ça, la session où le quota Azure s'est
    # épuisé n'a laissé qu'un mur d'erreurs identiques et aucune ligne disant ce qui prenait
    # le relais — impossible de comprendre pourquoi tout était devenu lent.
    # Qui transcrit MAINTENANT. Partage entre la bascule de repli, le compteur de quota et
    # le gestionnaire d'erreurs : trois endroits qui doivent nommer le meme moteur, sinon le
    # temps est impute a l'un et l'epuisement constate sur l'autre.
    actif = {"cle": (moteurs_stt.chaine() or [None])[0]}
    consommation.moteur_actif(actif["cle"])

    def _publier_conso():
        tableau.publier("consommation", moteurs=consommation.etat(moteurs_stt.MOTEURS))

    _publier_conso()
    agent._sur_conso = _publier_conso

    async def suivre_conso():
        """Republier pendant que le micro est ouvert.

        Le compteur n'ecrit sur disque qu'a la fermeture du micro — ecrire a chaque trame
        serait absurde. Mais l'affichage ne se rafraichissait qu'au demarrage et lors d'une
        bascule de moteur : on parlait dix minutes et le chiffre ne bougeait pas d'une
        seconde. Le compteur mesurait bien, c'est l'ecart entre ce qui est MESURE et ce qui
        est MONTRE qui faisait croire a une panne.

        Toutes les vingt secondes, et seulement micro ouvert : au repos rien ne change, donc
        republier ne servirait qu'a remplir le flux.
        """
        while True:
            await asyncio.sleep(20)
            if consommation.en_cours()[0]:
                _publier_conso()

    if isinstance(moteur_stt, stt_api.FallbackAdapter):
        # Le label est le chemin complet du module (livekit.plugins.azure.stt.STT), pas le
        # nom du plugin. L'ancienne table en dur ne citait qu'Azure, Deepgram et le local :
        # pour tous les autres — AssemblyAI le premier — le nom restait brut, et comme on
        # comparait ce brut a des LIBELLES, le moteur tombe ne sortait jamais de la liste
        # des restants. Resultat : « livekit.plugins.assemblyai.stt.stt est tombe, bascule
        # sur AssemblyAI », et le tableau continuait de l'annoncer actif. On retient donc la
        # CLE, deduite du champ `module` que chaque moteur porte deja : rien a tenir a jour.
        tombes: set[str] = set()

        def _cle_moteur(m) -> str | None:
            brut = (getattr(m, "label", "") or type(m).__name__).lower()
            for mot in moteurs_stt.MOTEURS:
                if mot.module and mot.module.lower() in brut:
                    return mot.cle
            # Le local n'a pas de plugin LiveKit : il arrive par l'adaptateur de flux.
            if "stream_adapter" in brut or "whisper" in brut:
                return "local"
            return None

        @moteur_stt.on("stt_availability_changed")
        def _bascule(ev):
            cle = _cle_moteur(ev.stt)
            nom = moteurs_stt.PAR_CLE[cle].libelle if cle else (
                getattr(ev.stt, "label", "") or type(ev.stt).__name__)
            if ev.available:
                tombes.discard(cle)
            else:
                tombes.add(cle)
            debout = [c for c in moteurs_stt.chaine() if c not in tombes]
            if ev.available:
                texte = f"reconnaissance : {nom} est de nouveau disponible"
            else:
                suite = moteurs_stt.PAR_CLE[debout[0]].libelle if debout else "plus rien"
                texte = (f"reconnaissance : {nom} est tombé, bascule sur {suite} "
                         f"(nouvelle tentative en arrière-plan)")
            log.warning("%s", texte)
            # Une bascule REUSSIE n'est pas une erreur : un credit epuise est la vie normale
            # d'une chaine faite pour ca, et afficher une alerte rouge a chaque fois revenait
            # a signaler une panne qui n'existe pas. On n'alerte que s'il ne reste personne.
            tableau.publier("erreur" if not ev.available and not debout else "log",
                            niveau="WARNING" if not ev.available else "INFO",
                            source="stt", texte=texte)
            # Le moteur ACTIF, recalcule : c'est le premier de la chaine encore debout.
            # Sans ca le tableau continuerait d'annoncer celui du demarrage.
            actif["cle"] = debout[0] if debout else None
            # Decoupe la mesure a la bascule : sans ca, le temps consomme par Azure avant sa
            # chute serait impute au moteur qui prend le relais.
            consommation.moteur_actif(actif["cle"])
            if ev.available and cle:
                consommation.oublier_epuise(cle)
            tableau.publier("moteur_actif",
                            cle=debout[0] if debout else None,
                            libelle=(moteurs_stt.PAR_CLE[debout[0]].libelle
                                     if debout else "aucun"),
                            # Un moteur non reconnu entre en None : il compte comme tombe,
                            # mais il ne doit pas faire exploser le tri.
                            tombes=sorted(c for c in tombes if c))
            _publier_conso()

    session = AgentSession(
        stt=moteur_stt,
        tts=_tts(),
        vad=vad,
        turn_handling=TurnHandlingOptions(
            # v1-mini runs entirely on this machine. The v1 detector, and the adaptive
            # interruption detector below, are LiveKit Cloud inference: they need
            # LIVEKIT_API_KEY and they send audio off the machine.
            # « manual » : le VAD continue de signaler debut et fin de parole, mais
            # LiveKit ne commet plus le tour — c'est Voix.ouvrir_fenetre qui decide. Voir
            # config.TOUR_MANUEL pour le pourquoi : une seule horloge, celle qu'on affiche.
            turn_detection=("manual" if config.TOUR_MANUEL
                            else TurnDetector(version=config.DETECTEUR_TOUR)),
            # Le vrai correctif au problème « il m'envoie avant que j'aie fini » : le défaut
            # de 0,5 s faisait d'une pause pour réfléchir une fin de phrase, et la suite
            # repartait comme un second message par-dessus le premier.
            endpointing=EndpointingOptions(
                mode="fixed",
                min_delay=config.ECOUTE_MIN,
                max_delay=config.plafond_ecoute(),
            ),
            interruption=InterruptionOptions(
                enabled=True,
                # "adaptive" would tell a real barge-in from an "mmh" of agreement, but it
                # is cloud-only. Stating "vad" explicitly documents the choice and stops
                # LiveKit from trying, failing, and warning on every start.
                mode="vad",
                # Tuned for laptop speakers rather than a headset. AEC removes most of the
                # agent's own voice but not all of it, so one short blip must not count as
                # a barge-in; two words of real speech must be heard. Interrupting takes a
                # beat longer, which beats the agent cutting itself off — or worse,
                # transcribing itself and feeding that back as a new instruction.
                min_duration=config.INTERRUPT_MIN_DUREE,
                min_words=config.INTERRUPT_MIN_MOTS,
                # If a noise interrupts and the transcript comes back empty, resume the
                # sentence instead of leaving the debrief half-said.
                resume_false_interruption=True,
                false_interruption_timeout=config.FAUX_INTERRUPT_S,
            ),
        ),
    )

    async def fermer(*_):
        # Ne pas emporter dans la tombe ce qu'on avait mis de cote. La voix n'a plus de
        # salle ou parler a cet instant, mais le fichier, lui, reste : un bilan garde qui
        # disparait au moment ou l'on ferme est exactement la reponse qu'on ne retrouve
        # nulle part en rouvrant la conversation le lendemain.
        agent.vider_les_attentes()
        conv.clore(worker.etat_a_la_fermeture())
        # Two claude subprocesses are alive at this point. Without this they outlive the
        # Ctrl+C, and the "coroutine AgentServer.aclose was never awaited" warning is the
        # symptom of tearing down while they are still attached.
        await worker.stop()
        if porte_parole.client:
            await porte_parole.client.disconnect()
        await quota.fermer()
        # Rendre le bail : sans ça, fermer la conversation qui écoutait laisserait les
        # autres sourdes jusqu'à ce que l'une d'elles constate la mort du détenteur.
        try:
            inscription.liberer()
        except Exception:
            log.debug("libération du pupitre", exc_info=True)
        await tableau.arreter()

    ctx.add_shutdown_callback(fermer)

    # La veille sur l'oreille elle-meme. Separee de la veille du micro (qui coupe un micro
    # oublie) : celle-ci ne coupe rien, elle verifie que ce qui est ouvert ecoute vraiment.
    # Voir sentinelle.py pour la panne qu'elle rattrape — une pompe de reconnaissance qui
    # s'arrete sans erreur et ne redemarre jamais, d'ou « il faut relancer l'application ».
    def _alerte_oreille(texte: str, grave: bool = False):
        tableau.publier("erreur" if grave else "log", niveau="WARNING", source="stt",
                        texte=texte)
        # Le dire a voix haute aussi : au moment ou ça arrive, on parle — donc on ne regarde
        # pas l'ecran. C'est tout le probleme qu'on corrige.
        if grave:
            try:
                session.say(texte, add_to_chat_ctx=False)
            except Exception:
                log.debug("annonce vocale de la sentinelle impossible", exc_info=True)

    oreille = sentinelle.Sentinelle(
        session,
        micro_ouvert=lambda: bool(session.input.audio_enabled),
        dire=_alerte_oreille,
    )
    agent.oreille = oreille

    # Everything the session hears or decides, mirrored to the page.
    @session.on("user_input_transcribed")
    def _entendu(ev):
        # Du direct uniquement : ces événements alimentent le texte qui s'écrit dans la barre
        # à mesure qu'il est reconnu. La ligne définitive du flux est publiée par llm_node,
        # qui est le seul endroit connaissant le texte consolidé du tour.
        # Les résultats intermédiaires arrivent entiers et grandissants : ils remplacent.
        tableau.publier("partiel", texte=ev.transcript, final=bool(ev.is_final))
        # Preuve que la chaine entiere fonctionne — meme un partiel la donne, et c'est tant
        # mieux : il arrive bien avant la finale, donc la sentinelle se tait plus tot.
        oreille.transcrit()
        if ev.is_final:
            if not agent.noter_transcription(ev.transcript, True):
                # Dire pourquoi plutot que de jeter en silence : c'est ce silence qui rendait
                # le defaut incomprehensible quand il se produisait.
                tableau.publier("log", niveau="DEBUG", source="stt",
                                texte=f"transcription en retard, déjà envoyée : "
                                      f"« {ev.transcript[:60]} »")
            tableau.publier("transcrit", actif=False)

    @session.on("agent_state_changed")
    def _etat(ev):
        tableau.publier("etat", vers=str(ev.new_state))

    # Le décompte avant envoi. La fenêtre est entièrement déterminée : à partir de la fin de
    # la parole, le tour partira soit à ECOUTE_MIN, soit à ECOUTE_MAX si le détecteur juge la
    # phrase inachevée. La page peut donc afficher un compte à rebours exact plutôt qu'une
    # animation vague — et savoir quand se taire n'est plus une devinette.
    @session.on("user_state_changed")
    def _etat_utilisateur(ev):
        if str(ev.new_state) == "speaking":
            # On reparle : la fenetre se referme sans rien envoyer, et le texte deja transcrit
            # est CONSERVE. C'est ce qui rend les pauses de trois a cinq secondes possibles —
            # une pause pour reflechir ne coupe plus la phrase en deux messages.
            if config.TOUR_MANUEL:
                agent.fermer_fenetre(publier=False)
            # L'enonce s'ouvre ICI et nulle part ailleurs : c'est ce reperage qui permet
            # d'ignorer une transcription en retard, qui appartient au tour precedent.
            agent._dictee_ouverte = True
            agent._derniere_parole = time.monotonic()
            # Le detecteur tourne en local : quand il dit « quelqu'un parle », c'est vrai sans
            # dependre d'aucun reseau. C'est ce qui rend l'attente de transcription mesurable.
            oreille.parole_commence()
            tableau.publier("ecoute", actif=False, parle=True)
        elif str(ev.old_state) == "speaking":
            # La transcription commence ici. Avec un moteur sans texte en direct, c'est la
            # SEULE chose qui se passe pendant plusieurs secondes : sans ce signal, la page
            # semble figée puis du texte apparaît sans explication.
            tableau.publier("transcrit", actif=True, direct=moteurs_stt.tete().direct)
            # Et ici demarre le chronometre de la sentinelle : du texte doit arriver, sinon
            # cette phrase-la est partie dans le vide et il faut le dire.
            oreille.parole_finie()
            # Le silence commence ici, pas avant : c'est la seule transition qui compte.
            # Lu depuis la session, pas depuis la constante : après un réglage, la
            # constante ne dit plus la vérité et le décompte mentirait.
            if config.TOUR_MANUEL:
                # C'est ici que tout se decide, et ouvrir_fenetre publie elle-meme l'echeance
                # exacte : la page n'estime plus rien.
                agent.ouvrir_fenetre()
            else:
                reglage = session._opts.endpointing
                tableau.publier("ecoute", actif=True,
                                min=reglage.get("min_delay", config.ECOUTE_MIN),
                                max=reglage.get("max_delay", config.plafond_ecoute()))

    # Le message est réellement parti quand il entre dans le contexte de conversation. Les
    # transcriptions finales, elles, tombent plusieurs fois par tour dès qu'on marque une
    # pause : les prendre pour un envoi afficherait trois lignes « toi » pour un seul message.
    @session.on("conversation_item_added")
    def _tour_ajoute(ev):
        if str(getattr(ev.item, "role", "")) == "user":
            tableau.publier("ecoute", actif=False)

    vus: set[str] = set()

    @session.on("error")
    def _erreur(ev):
        brut = str(getattr(ev, "error", ev))
        # Le quota Azure produisait une erreur toutes les quinze secondes : le tableau
        # devenait illisible et le vrai message se perdait dedans. On résume, une fois.
        # Un quota epuise n'est pas une panne : il ne reviendra pas avant le mois prochain.
        # Le constater ici, sur le moteur reellement actif, evite que le compteur continue
        # d'annoncer des heures restantes sur un palier vide — ce qu'Azure a fait pendant
        # des semaines.
        if consommation.ressemble_a_un_quota(brut) and actif["cle"]:
            consommation.constater_epuise(actif["cle"], brut)
            _publier_conso()
        if "Quota exceeded" in brut:
            cle = "quota-stt"
            suivant = [c for c in moteurs_stt.chaine() if c != "azure"]
            clair = ("quota Azure de transcription épuisé — le palier gratuit F0 s'arrête à "
                     "5 h/mois. Bascule sur "
                     + (moteurs_stt.PAR_CLE[suivant[0]].libelle if suivant else "rien"))
        elif "stt" in brut.lower():
            cle, clair = "stt", f"reconnaissance vocale en échec : {brut[:180]}"
        else:
            cle, clair = brut[:60], brut[:400]
        if cle in vus:
            return
        vus.add(cle)
        log.warning("%s", clair)
        tableau.publier("erreur", texte=clair)

    await session.start(agent=agent, room=ctx.room)
    # Console mode wires its own audio, but a room job needs this or the tracks never
    # attach and the agent listens to nothing.
    await ctx.connect()

    # The page can now act, not just watch. Assigned after start() because the command
    # needs the live session, and the server is already up by then.
    async def commande(nom: str, donnees: dict):
        if nom == "micro":
            actif = bool(donnees.get("actif", True))
            try:
                if actif:
                    agent.micro_voulu = True
                    # Vouloir écouter ici, c'est vouloir écouter ICI : on reprend donc le
                    # bail. Sans ça, rouvrir le micro ne ferait rien de visible tant qu'une
                    # autre conversation le détient — un bouton sans effet, encore.
                    if inscription.prendre_micro():
                        publier_pupitre()
                    agent.appliquer_micro()
                else:
                    # Same path as the spoken command, minus the confirmation: you are looking
                    # at the page, the red button says it.
                    agent.couper_micro()
            except Exception:
                # Republier l'état RÉEL avant de laisser remonter l'échec. Sans ça le bouton
                # garde une valeur fausse, et le clic suivant renvoie donc la même demande —
                # que set_audio_enabled traite comme un non-événement, puisqu'il commence par
                # « si c'est déjà cet état, ne rien faire ». D'où l'impression que le micro
                # « ne se coupe pas tout de suite » et qu'il faut recliquer.
                try:
                    tableau.publier("micro", actif=bool(session.input.audio_enabled))
                except Exception:
                    pass
                raise
        elif nom == "modele":
            # « opus » depuis la page, « claude-opus-5-6 » depuis le tableau de bord : les
            # reglages generaux stockent l'identifiant, parce que c'est lui que
            # VOIX_WORKER_MODEL attend. cle_du_modele rend la cle courte et laisse passer
            # ce qu'elle ne reconnait pas, donc une seule ligne suffit a accepter les deux.
            cle = config.cle_du_modele(str(donnees.get("cle") or ""))
            # From the page the choice is deliberate, so it sticks until changed again.
            libelle = await worker.changer_modele(cle, temporaire=False)
            if libelle:
                tableau.publier("ordre", texte=f"modèle changé depuis le tableau : {libelle}")
        elif nom == "nouvelle_conversation":
            if worker.occupe:
                tableau.publier("log", niveau="WARNING", source="session",
                                texte="pas maintenant : une tâche est en cours. "
                                      "« arrête » d'abord, ou attends la fin.")
            else:
                # Rangee AVANT la bascule : apres, la session a deja change de nom.
                quittee = agent._file_sid or worker.session_id
                gardes = agent.file_quitter()
                dit = await worker.nouvelle_conversation()
                if not dit:
                    agent.file_reprendre(quittee)
                    tableau.publier("log", niveau="WARNING", source="session",
                                    texte="ouverture impossible — voir les erreurs ci-dessus")
                else:
                    # Clore l'ancien transcript AVANT d'en ouvrir un neuf : sans ça l'index
                    # le garde « en cours » indefiniment, et la liste affiche une conversation
                    # vivante qui ne l'est plus.
                    if agent.conv:
                        agent.conv.clore("nouvelle conversation ouverte")
                    # Un transcript neuf, sinon la conversation neuve s'ecrirait a la suite de
                    # l'ancienne dans le meme fichier et la liste les confondrait.
                    neuve = journal.Conversation(
                        projet=Path(config.WORKDIR).name,
                        modele=worker.modele, effort=worker.effort,
                        chemin=config.WORKDIR)
                    agent.conv = neuve
                    worker._conv = neuve
                    log.info("nouvelle conversation dans %s", neuve.fichier)
                    tableau.vider()
                    tableau.publier("vider")
                    if gardes:
                        tableau.publier("log", niveau="INFO", source="file",
                                        texte=f"{gardes} message(s) à la suite restent dans "
                                              "la conversation précédente, et reviendront "
                                              "avec elle")
                    tableau.publier("ordre", texte=dit + " Les précédentes restent reprenables.")
                    publier_conversations()
        elif nom == "conversations":
            # Rafraichi a l'ouverture du panneau plutot qu'en continu : la liste ne change
            # qu'entre deux lancements, et relire l'index a chaque seconde pour rien serait
            # du travail pur.
            publier_conversations()
        elif nom == "reprendre":
            sid = str(donnees.get("session_id") or "").strip()
            if worker.occupe:
                tableau.publier("log", niveau="WARNING", source="session",
                                texte="pas maintenant : une tâche est en cours. "
                                      "« arrête » d'abord, ou attends la fin.")
            else:
                quittee = agent._file_sid or worker.session_id
                gardes = agent.file_quitter()
                dit = await worker.changer_conversation(sid)
                if dit:
                    # Vider AVANT de rejouer : sans ça les deux conversations s'empilent dans
                    # le meme flux et on ne sait plus laquelle on lit — ni a laquelle
                    # appartient un message qu'on relit trois jours plus tard.
                    tableau.vider()
                    # Et on oublie ce qu'on a deja rejoue : le flux vient d'etre vide, donc
                    # plus rien n'y est. Sans cette ligne, revenir sur une conversation qu'on
                    # vient de quitter laisse la page VIDE — le garde-fou anti-doublon croit
                    # l'avoir deja affichee, et il a raison, mais plus personne ne la voit.
                    rejoue["sid"] = ""
                    tableau.publier("vider")
                    if gardes and quittee != sid:
                        tableau.publier("log", niveau="INFO", source="file",
                                        texte=f"{gardes} message(s) à la suite restent dans "
                                              "la conversation précédente, et reviendront "
                                              "avec elle")
                    tableau.publier("ordre", texte=dit)
                    # Le contexte de Claude est complet des la bascule ; c'est la PAGE qui
                    # restait vide. On relit donc ce que Claude Code a ecrit sur disque, comme
                    # au demarrage d'une reprise — sinon reprendre depuis la page donnerait
                    # moins que reprendre depuis le terminal, pour la meme action.
                    asyncio.create_task(_rejouer_historique(sid))
                    publier_conversations()
                    if agent.file_reprendre(sid):
                        await agent.file_partir()
                else:
                    agent.file_reprendre(quittee)
                    tableau.publier("log", niveau="WARNING", source="session",
                                    texte="reprise impossible — voir les erreurs ci-dessus")
        elif nom == "jointes":
            # La page dit ce qui attend dans le composeur. On ne fait que le retenir : c'est
            # l'envoi qui consomme, pour que la photo suive la phrase quel que soit le canal
            # — clavier, micro du PC, micro du telephone.
            agent._jointes = [c for c in (donnees.get("chemins") or [])
                              if isinstance(c, str) and c][:12]
        elif nom == "barre_vide":
            # La barre a ete videe a la main : plus rien n'attend, la retenue collante tombe.
            agent._retenu_en_attente = False
            # Et l'etat le dit, pour la prochaine page qui se connectera : sinon elle
            # retrouverait la dictee que l'on vient justement de jeter.
            tableau.publier("dictee", texte="", raison="", auto=False)
        elif nom == "texte":
            # Écrire au lieu de parler, sans créer un second chemin.
            #
            # generate_reply() ajoute le message au contexte et déclenche llm_node : le
            # texte tapé traverse donc EXACTEMENT la même suite qu'une phrase entendue —
            # réponse à une permission en attente, ordre local, envoi au worker, débrief
            # parlé. Un chemin parallèle aurait fini par dériver de l'autre, et c'est déjà
            # ce qui rendait l'ancienne version incohérente.
            #
            # Volontairement indépendant de l'état du micro : c'est micro coupé que taper
            # est le plus utile, et ça donne un mode de travail entièrement silencieux.
            propos = str(donnees.get("texte") or "").strip()
            # Une photo sans phrase est un message a part entiere : c'est « regarde ca », et
            # c'est _avec_jointes qui met les mots. Sortir ici sur un champ vide revenait a
            # jeter l'envoi sans rien dire.
            if not propos and not agent._jointes:
                return
            # Un enonce vide ne traverse pas la session : on met la phrase que la photo dit
            # toute seule, et _avec_jointes se charge des chemins.
            propos = propos or "regarde cette image."
            # « A la suite » : le message ne traverse PAS la session. Il attend la fin du
            # tour en cours, puis repart par le meme chemin dans un tour neuf.
            if donnees.get("suite"):
                # Les photos partent avec lui, pas avec le message d'apres : le composeur
                # peut servir dix fois entre-temps.
                jointes, agent._jointes = agent._jointes, []
                if not agent.file_ajouter(propos, jointes):
                    # File pleine : on rend le texte a la barre plutot que de l'avaler. La
                    # page a deja vide son champ sur l'accuse de reception, donc se taire
                    # ici le perdrait pour de bon.
                    agent._jointes = jointes
                    tableau.publier("dictee", texte=propos, raison="file-pleine", auto=False)
                    return
                agent._retenu_en_attente = False
                tableau.publier("dictee", texte="", raison="", auto=False)
                agent._dictee_ouverte = False
                agent._dit = ""
                agent._tour_vocal = False
                # Le tour s'est fini entre l'affichage du bouton et l'appui : rien ne
                # viendra plus vider la file, puisque c'est la FIN d'un tour qui la vide.
                # Sans cette ligne le message attendrait pour toujours, et l'oubli ne se
                # verrait qu'au prochain envoi — c'est-a-dire trop tard. Pareil apres un
                # rendez-vous passe sans reprise : personne d'autre ne viendra la vider.
                if not agent._reprendre_maintenant():
                    await agent.file_partir()
                return
            # llm_node publie la ligne « toi » pour tous les canaux ; on lui dit seulement
            # que celui-ci vient du clavier.
            agent.marquer_tape()
            # La barre part : plus rien n'attend de relecture, la retenue collante se libere.
            agent._retenu_en_attente = False
            tableau.publier("dictee", texte="", raison="", auto=False)
            # Et l'enonce vocal en cours est consomme lui aussi : ce qu'on vient d'envoyer au
            # clavier contient deja la dictee relue. Sans ça, une finale arrivant apres
            # l'envoi repartirait dans le tour suivant — le meme defaut par l'autre porte,
            # celle des « actions un peu bizarres ».
            agent._dictee_ouverte = False
            agent._dit = ""
            agent._tour_vocal = False
            session.generate_reply(user_input=propos, input_modality="text")
        elif nom == "file":
            # Agir sur ce qui attend : reprendre un message pour le corriger, le jeter, ou
            # faire partir celui qu'une longue fermeture a retenu. Le
            # texte revient a la page, qui le remet dans la barre — elle l'a deja sous la
            # main, mais le faire dire par l'agent garde UN seul detenteur de la file.
            ordre = str(donnees.get("ordre") or "")
            try:
                i = int(donnees.get("i"))
            except (TypeError, ValueError):
                return
            if ordre == "envoyer":
                await agent.file_envoyer(i)
                return
            parti = agent.file_retirer(i)
            if parti and ordre == "rendre":
                agent._jointes = list(parti["jointes"])
                tableau.publier("dictee", texte=parti["texte"], raison="file", auto=False)
        elif nom == "vocal":
            # Un enregistrement venu du micro d'un autre appareil, deja decode en PCM par le
            # serveur. Deux temps : le transcrire ici, puis le faire entrer dans la conversation
            # comme une PAROLE — pas comme du texte tape. La difference est tout le systeme de
            # retenue : decompte avant envoi, « retenir », retenue d'office pendant que Claude
            # travaille. Un texte tape part tout de suite ; une phrase dite se relit d'abord.
            pcm = donnees.get("pcm") or b""
            taux = int(donnees.get("taux") or 16000)
            if not pcm:
                return {"erreur": "audio vide"}
            trame = rtc.AudioFrame(data=pcm, sample_rate=taux, num_channels=1,
                                   samples_per_channel=len(pcm) // 2)
            # Moteur par moteur, A LA MAIN, et surtout pas via le repli automatique : Azure ne
            # sait pas transcrire un fichier (il leve NotImplementedError), et le repli
            # prendrait cet echec pour une panne — il marquerait Azure indisponible pour le
            # micro du PC aussi, qui n'a rien demande. Ici un moteur qui refuse est simplement
            # passe, et l'etat de la chaine n'est pas touche.
            moteurs = (moteur_stt._stt_instances
                       if isinstance(moteur_stt, stt_api.FallbackAdapter) else [moteur_stt])
            texte, qui, capables = "", "", 0

            def nom_moteur(m) -> str:
                # « livekit.plugins.deepgram.stt.STT » se lit « deepgram » : ce nom est dit
                # a l'ecran, pas dans un journal.
                brut = getattr(m, "label", "") or type(m).__module__ or ""
                if "plugins." in brut:
                    return brut.split("plugins.", 1)[1].split(".", 1)[0]
                return (brut.rsplit(".", 1)[-1] or type(m).__name__).lower()

            tableau.publier("transcrit", actif=True, direct=False, source="téléphone")
            try:
                for m in moteurs:
                    etiquette = nom_moteur(m)
                    try:
                        # Dans le contexte du job, quelle que soit la tache d'ou l'on vient.
                        ev = await asyncio.wait_for(
                            asyncio.create_task(m.recognize(trame), context=contexte_job),
                            timeout=45)
                        capables += 1
                    except NotImplementedError:
                        continue
                    except Exception:
                        log.warning("vocal : %s a échoué", etiquette, exc_info=True)
                        continue
                    alternatives = getattr(ev, "alternatives", None) or []
                    texte = (alternatives[0].text if alternatives else "").strip()
                    qui = etiquette
                    if texte:
                        break
            finally:
                tableau.publier("transcrit", actif=False)
            secondes = round(float(donnees.get("secondes") or 0), 1)
            if not capables and not texte:
                # Aucun moteur de la chaine ne sait lire un fichier : Azure, Speechmatics et
                # Soniox ne font que du direct. Le dire precisement, sinon « rien compris »
                # ferait chercher un probleme de micro la ou il manque une cle.
                tableau.publier("log", niveau="WARNING", source="vocal",
                                texte="aucun moteur ne sait transcrire un fichier — il faut "
                                      "une clé Deepgram ou Gladia pour les vocaux du téléphone")
                return {"erreur": "aucun moteur ne sait transcrire un fichier : ajoute une clé "
                                  "Deepgram ou Gladia", "secondes": secondes}
            if not texte:
                # Muet, ou simplement incompris ? Les deux se corrigent differemment — l'un
                # demande de liberer le micro, l'autre de reparler plus pres — et « rien
                # compris » les confondait. Un micro mort rend du zero, echantillon apres
                # echantillon : la mesure coute un parcours de tableau et tranche la question.
                try:
                    import array
                    ech = array.array("h")
                    ech.frombytes(pcm[:len(pcm) // 2 * 2])
                    pic = max((abs(v) for v in ech), default=0)
                except Exception:
                    pic = -1
                # 300 sur 32768, soit environ 1 % : en dessous, meme un souffle manque.
                if 0 <= pic < 300:
                    tableau.publier("log", niveau="WARNING", source="vocal",
                                    texte=f"enregistrement muet ({secondes} s, pic {pic}) — "
                                          "le micro du téléphone n'a rien capté")
                    return {"erreur": "l'enregistrement est muet : le micro n'a rien capté. "
                                      "Une autre application le tenait peut-être",
                            "moteur": qui, "secondes": secondes, "muet": True}
                tableau.publier("log", niveau="WARNING", source="vocal",
                                texte=f"rien compris dans un enregistrement de {secondes} s"
                                      + (f" ({qui})" if qui else ""))
                return {"erreur": "rien compris dans l'enregistrement", "moteur": qui,
                        "secondes": secondes}
            # Le meme enchainement que le VAD quand quelqu'un parle dans le micro du PC —
            # voir le gestionnaire user_state_changed : la fenetre en cours se referme sans
            # envoyer, l'enonce s'ouvre, la page ouvre sa dictee. Puis la transcription
            # arrive, finale d'un coup, et ouvrir_fenetre decide comme d'habitude.
            if config.TOUR_MANUEL:
                agent.fermer_fenetre(publier=False)
            agent._dictee_ouverte = True
            agent._tour_vocal = True
            agent._derniere_parole = time.monotonic()
            tableau.publier("ecoute", actif=False, parle=True, source="téléphone")
            oreille.transcrit()
            tableau.publier("partiel", texte=texte, final=True, source="téléphone", moteur=qui)
            agent.noter_transcription(texte, final=True)
            agent.ouvrir_fenetre()
            return {"texte": texte, "moteur": qui, "secondes": secondes}
        elif nom == "effort":
            cle = str(donnees.get("cle") or "")
            libelle = await worker.changer_effort(cle)
            if libelle:
                # Choisi a la main : l'ajustement automatique se tait desormais. Une decision
                # que la demande suivante defait n'en serait pas une.
                agent._effort_manuel = True
                tableau.publier("ordre",
                                texte=f"effort réglé sur {libelle} — l'ajustement "
                                      f"automatique est suspendu")
            elif worker.occupe:
                # Refus explicite plutôt que clic sans effet : reconstruire le client en
                # pleine tâche tuerait le travail en cours.
                tableau.publier("log", niveau="WARNING", source="effort",
                                texte="tâche en cours : arrête-la avant de changer l'effort "
                                      "(le niveau est figé à la construction de la session)")
                tableau.publier("effort", cle=config.cle_de_effort(worker.effort),
                                niveau=worker.effort,
                                libelle=config.EFFORTS.get(worker.effort, ("", ""))[1])
        elif nom == "effort_auto":
            # L'ajustement automatique de l'effort, coupe ou retabli pour cette session.
            # Lu a chaque tour au travers du module (config.EFFORT_AUTO), donc il n'y a rien
            # a reconstruire : le tour suivant obeit deja.
            config.EFFORT_AUTO = bool(donnees.get("actif", True))
            if config.EFFORT_AUTO:
                # Retablir l'ajustement sans lever le verrou pose par un choix manuel ne
                # ferait rien de visible — l'interrupteur paraitrait mort. Rallumer, c'est
                # rendre la main.
                agent._effort_manuel = False
            # Pas de genre d'evenement a soi : la page n'a rien a redessiner, et un genre
            # de plus serait un filtre de plus dans son panneau. La ligne « ordre » dit ce
            # qui s'est passe, comme pour les autres reglages venus du tableau.
            tableau.publier("ordre", texte=("ajustement automatique de l'effort "
                                            + ("rétabli" if config.EFFORT_AUTO else "coupé")))
        elif nom == "reprise_auto":
            agent.reprise_ici(bool(donnees.get("actif", True)))
        elif nom == "reprise_generale":
            # Diffuse par le tableau de bord, qui a deja ecrit le fichier : on ne fait que
            # relire. Un ordre a part, pour ne jamais ecraser le choix de cette conversation.
            agent.reprise_changee()
        elif nom == "retenir":
            agent.retenir = bool(donnees.get("actif"))
            tableau.publier("retenir", actif=agent.retenir)
            log.info("dictée %s", "retenue dans la barre" if agent.retenir else "envoyée directement")
        elif nom == "delai":
            # Le plancher d'envoi, réglable en cours de session par une API publique
            # (update_options) — pas besoin de reconstruire quoi que ce soit.
            try:
                plancher = float(donnees.get("secondes") or 0)
            except (TypeError, ValueError):
                return
            if not 0.5 <= plancher <= 120:
                return
            plafond = config.plafond_ecoute(plancher)
            session.update_options(endpointing_opts=EndpointingOptions(
                min_delay=plancher, max_delay=plafond))
            tableau.publier("delai", secondes=plancher, plafond=plafond)
            tableau.publier("ordre",
                            texte=f"envoi après {plancher:g} s de silence "
                                  f"(jusqu'à {plafond:g} s si la phrase semble inachevée)")
        elif nom == "couper_lecture":
            if agent.couper_lecture():
                tableau.publier("ordre", texte="lecture coupée")
            else:
                tableau.publier("log", niveau="INFO", source="lecture",
                                texte="aucune lecture en cours")
        elif nom == "relire":
            cle = donnees.get("id")
            if not await agent.relire(cle if isinstance(cle, str) else None):
                tableau.publier("log", niveau="INFO", source="lecture",
                                texte="ce texte n'est plus en mémoire")
        elif nom == "moteur_stt":
            # Le moteur ne peut pas changer a chaud : AgentSession.stt est en lecture seule.
            # On enregistre donc le choix, applique au prochain lancement — et on le DIT,
            # plutot que de laisser croire a un effet immediat.
            ordre = donnees.get("ordre")
            if ordre is not None and not isinstance(ordre, str):
                return
            moteurs_stt.enregistrer_preference(ordre or None)
            nouvelle = moteurs_stt.chaine(ordre or None)
            tableau.publier("moteurs_stt", liste=moteurs_stt.inventaire(),
                            chaine=nouvelle, actif=nouvelle[0],
                            impose=bool(os.environ.get("VOIX_STT", "").strip()),
                            enregistre=True)
            tableau.publier("ordre", texte=(
                "reconnaissance : " + " → ".join(moteurs_stt.PAR_CLE[c].libelle
                                                 for c in nouvelle)
                + " — au prochain lancement (le moteur ne change pas à chaud)"))
        elif nom == "prendre_micro":
            # Prendre le micro pour CETTE conversation. Les autres se taisent d'elles-mêmes
            # en une seconde, par leur propre surveillance.
            agent.micro_voulu = True
            inscription.prendre_micro()
            agent.appliquer_micro()
            publier_pupitre()
            tableau.publier("ordre", texte="micro pris pour cette conversation")
        elif nom == "ceder_micro":
            cible = donnees.get("pid")
            if isinstance(cible, int) and pupitre.ceder_a(cible):
                agent.appliquer_micro()
                publier_pupitre()
                tableau.publier("ordre", texte=f"micro cédé à la session {cible}")
            else:
                tableau.publier("log", niveau="WARNING", source="pupitre",
                                texte="cette conversation n'existe plus")
                publier_pupitre()
        elif nom == "retenir_tour":
            # Rattraper le message pendant son décompte. On n'arme PAS le mode : c'est ce
            # tour-là qu'on veut relire, pas tous les suivants.
            agent._retenir_ce_tour = True
            tableau.publier("ordre", texte="ce message sera retenu dans la barre")
            # Agir MAINTENANT : on a cliqué « retenir », on n'attend pas la fin d'un décompte
            # dont on vient précisément de décider qu'il ne devait pas aboutir.
            if config.TOUR_MANUEL and agent._fenetre:
                agent.fermer_fenetre(publier=False)
                agent._oublier_tour()
                tableau.publier("dictee", texte=agent._dit.strip(), raison="tour", auto=False)
                agent._dit = ""
                agent._dictee_ouverte = False
                agent._retenir_ce_tour = False
        elif nom == "envoyer":
            # Contourner l'attente sans la raccourcir pour tout le monde : la fenêtre reste
            # longue pour pouvoir réfléchir à voix haute, et ce bouton dit « j'ai fini ».
            # Le meme chemin que l'echeance : un seul endroit commet, donc un seul
            # comportement a comprendre et a tester.
            agent._envoyer_maintenant("bouton")
        elif nom == "arreter":
            # The reason this button exists: with the microphone cut you can no longer say
            # "stop", so the page has to carry the stop.
            #
            # Et c'est aussi la porte de l'attente sans fin : une question n'a plus de delai,
            # donc rien ne la termine toute seule. Le bouton doit pouvoir la denouer, sinon
            # une question posee a laquelle on ne veut pas repondre arrete la conversation
            # pour toujours.
            if agent.denouer_attente():
                tableau.publier("ordre", texte="question laissée sans réponse — Claude reprend la main")
            session.interrupt()
            await worker.interrompre()
            tableau.publier("arret", texte="arrêt demandé depuis le tableau")
        elif nom == "redeployer":
            # Remettre CETTE conversation sur le code ecrit. L'agent ne peut pas se relancer
            # lui-meme — il mourrait avant d'avoir rouvert quoi que ce soit — donc l'ordre
            # part a systemd, qui lui survit, et le script reprend l'identifiant de session
            # pour que le fil ne soit pas perdu. Le script attend que le tour et le fond
            # soient finis : rien n'est coupe, et la file, ecrite sur le disque, part apres.
            tableau.publier("ordre", texte=(
                "mise à jour programmée : elle attend la fin du travail en cours, sans "
                "rien couper. Ce qui est à la suite part juste après."
                if worker.occupe or agent._fond_en_cours() else
                "je relance la conversation sur le code écrit — elle revient dans "
                "quelques secondes."))
            agent.maj_demander()
            code, dit = await agent._maj_lanceur()
            if code:
                await agent.maj_abandonner("la relance n'a pas pu être programmée : " + dit)
        elif nom == "annuler_maj":
            await agent.maj_annuler()
        elif nom == "compacter":
            message = await worker.compacter()
            if message:
                tableau.publier("ordre", texte=message)
        elif nom == "debloquer":
            # Le dernier recours, quand même « arrêter » ne répond plus : on reconstruit la
            # liaison sur la même conversation. Le contexte vit sur disque, pas ici.
            session.interrupt()
            message = await worker.debloquer()
            if message:
                tableau.publier("ordre", texte=message)

    # Sans ça, tout appel venant du tableau passerait par Agent.session et son contrôle
    # d'activité — voir Voix.sess.
    agent.attacher_session(session)
    agent.inscription = inscription
    tableau.on_commande = commande
    tableau.publier("micro", actif=session.input.audio_enabled)

    def publier_conversations():
        """Les conversations de ce dossier, choisissables.

        Une par conversation REELLE et non par lancement — c'est la difference qui faisait
        croire a des conversations qui se multiplient. Chacune porte de quoi la reconnaitre
        sans deviner : ses tours, en combien de reprises, quand on y a parle pour la derniere
        fois, et surtout la derniere phrase qu'on y a dite. Devant quatre conversations sur le
        meme projet, « 22:49 » et « 22:55 » ne distinguent rien ; une phrase, si.
        """
        try:
            liste = []
            for c in journal.conversations(config.WORKDIR, sous_arbre=True, limite=40):
                liste.append({
                    "session_id": c.get("session_id"),
                    "titre": c.get("titre"),
                    "projet": c.get("projet"),
                    "chemin": c.get("chemin"),
                    "tours": c.get("tours", 0),
                    "reprises": c.get("reprises", 1),
                    "debut": c.get("debut"),
                    "maj": c.get("maj"),
                    "etat": c.get("etat"),
                    "modele": c.get("modele"),
                    "ici": bool(c.get("ici")),
                    "sous": c.get("sous"),
                    # Celle-ci attend-elle une REPONSE, ou simplement un nouveau sujet ?
                    # Entre quatre conversations ouvertes, c'est la seule distinction qui
                    # dise laquelle reprendre en premier.
                    "attend": c.get("attend") or "",
                    "apercu": journal.dernier_echange(c.get("fichier") or ""),
                })
            # `session_id` n'existe qu'une fois le SDK revenu avec un premier message, et
            # cette liste est publiee au demarrage — donc AVANT. La page recevait donc
            # « courante : aucune », ne trouvait la conversation dans aucune entree, et
            # concluait « nouvelle conversation » alors qu'on venait d'en reprendre une.
            # A defaut du confirme, on donne le DEMANDE : c'est la meilleure reponse qu'on
            # ait a cet instant, et si la reprise echoue l'evenement « session » corrigera.
            tableau.publier("conversations", liste=liste,
                            courante=worker.session_id
                                     or (worker.reprise or {}).get("session_id"),
                            dossier=config.WORKDIR)
        except Exception:
            log.debug("liste des conversations indisponible", exc_info=True)

    def publier_pupitre():
        """Qui existe, qui écoute, et où aller pour les rejoindre."""
        tableau.publier("pupitre", moi=inscription.pid,
                        sessions=[
                            {"pid": s["pid"], "projet": s.get("projet") or "?",
                             "chemin": s.get("chemin") or "", "port": s.get("port"),
                             "micro": s.get("micro", False), "depuis": s.get("depuis")}
                            for s in pupitre.sessions()])

    async def veiller_micro():
        """Couper le micro apres un silence prolonge, et le dire.

        Le cout qu'on evite est reel et invisible : micro ouvert, l'audio part en CONTINU vers
        le moteur de reconnaissance — chaque trame, sans filtre. Une pause dejeuner micro
        ouvert consomme une heure de quota sans qu'une seule phrase ait ete dite, et rien ne
        le signale avant que le palier soit vide.

        Deux precautions pour que ça ne devienne pas une gene :

        - le compteur repart des qu'une parole est DETECTEE, donc reflechir a voix haute avec
          des pauses de trente secondes ne declenche rien ;
        - la coupure est annoncee et le chemin du retour est nomme. Un micro qui se ferme sans
          rien dire serait pire que le probleme : on parlerait dans le vide sans comprendre.
        """
        if not config.MICRO_VEILLE_S:
            return
        while True:
            await asyncio.sleep(15)
            if not agent.micro_voulu:
                continue
            silence = time.monotonic() - agent._derniere_parole
            if silence < config.MICRO_VEILLE_S:
                continue
            agent.micro_voulu = False
            agent.appliquer_micro()
            minutes = int(silence // 60)
            tableau.publier("ordre",
                            texte=(f"micro mis en veille après {minutes} min de silence — "
                                   f"il consommait du quota pour rien. "
                                   f"Touche m ou le bouton pour le rouvrir."))
            log.info("micro en veille apres %d min de silence", minutes)
            agent._derniere_parole = time.monotonic()

    async def surveiller_pupitre():
        """Suivre le bail, et le registre.

        Un fichier plutôt qu'un signal : l'état survit au redémarrage d'un agent, et un agent
        qui n'a pas encore démarré peut quand même être découvert par les autres. Une seconde
        de latence est invisible à l'usage et coûte moins qu'une surveillance d'inotify à
        maintenir.
        """
        dernier = None
        while True:
            try:
                bail = inscription.detient_micro()
                etat = (bail, tuple(sorted(
                    (s["pid"], s.get("micro", False)) for s in pupitre.sessions())))
                if etat != dernier:
                    dernier = etat
                    agent.appliquer_micro()
                    publier_pupitre()
                    if not bail:
                        log.info("micro cédé à une autre conversation")
            except Exception:
                log.debug("surveillance du pupitre", exc_info=True)
            await asyncio.sleep(1.0)

    publier_pupitre()
    # Apres la definition, forcement : appelee plus haut elle levait un NameError au
    # demarrage — une fonction imbriquee n'existe qu'une fois son « def » execute.
    publier_conversations()
    asyncio.create_task(surveiller_pupitre())
    asyncio.create_task(veiller_micro())
    oreille.demarrer()
    asyncio.create_task(suivre_conso())
    asyncio.create_task(agent.pomper_evenements())
    asyncio.create_task(quota.boucle())
    if config.STT_ENGINE in ("auto", "local"):
        asyncio.create_task(stt_local.precharger())
    if agent._file:
        asyncio.create_task(agent.file_relancer())
    await session.say(
        (f"on reprend la conversation dans {Path(config.WORKDIR).name}."
         if config.REPRENDRE else
         f"prêt, on est dans {Path(config.WORKDIR).name}. Qu'est-ce qu'on fait ?"),
        allow_interruptions=True,
    )


if __name__ == "__main__":
    # PAS de basicConfig ici, et c'est la correction d'un vrai defaut d'affichage : LiveKit
    # installe son propre handler sur la racine (cli/log.py, setup_logging → root.addHandler)
    # et ne retire jamais ceux qui existent deja. Notre handler restait donc en place et CHAQUE
    # ligne s'imprimait deux fois — une fois brute, une fois au format colore de LiveKit. Le
    # demarrage faisait le double de sa longueur, et une trace d'erreur apparaissait deux fois
    # de suite, ce qui donne l'impression que le probleme s'est produit deux fois.
    #
    # LiveKit met la racine en DEBUG en mode console : nos lignes « voix » s'affichent donc,
    # et au bon format. Ce qui est journalise AVANT ce reglage — les avertissements de
    # prechargement des plugins — passe par le handler de dernier recours de Python, qui
    # imprime les WARNING sur stderr : rien n'est perdu.
    logging.getLogger("voix").setLevel(logging.INFO)
    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint))
