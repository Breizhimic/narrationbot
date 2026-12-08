"""Prompts (français) et schémas JSON pour les sorties structurées d'Ollama."""
from __future__ import annotations

from .bible import ENUMS, TEMPLATES

DEFAULT_STYLE_GUIDE = """\
Dark fantasy « low magic » : la magie est rare, coûteuse et crainte ; le monde est rude, politique, marqué par la guerre, la faim et la superstition.
Ton sombre et mature : moralité grise, violence aux conséquences durables, aucun personnage n'est protégé par l'intrigue. La noirceur n'est jamais gratuite, elle sert le propos.
Souffle épique par touches : des enjeux qui dépassent les personnages, des paysages et des foules évoqués avec ampleur, toujours ancrés dans le concret.
Cœur intimiste : priorité aux relations, aux non-dits, aux loyautés contradictoires, aux dialogues tendus et à la vie intérieure.
Prose sensorielle et précise (matières, odeurs, froid, lumière), rythme varié, dialogues propres à la voix de chaque personnage. Pas d'anachronismes, pas de clichés, pas de morale explicite."""

DEFAULT_SETTINGS = {
    "title": "Histoire sans titre",
    "genre": "Dark fantasy / low fantasy",
    "premise": "",
    "style_guide": DEFAULT_STYLE_GUIDE,
    "pov": "troisième personne, focalisation interne sur le ou les protagonistes",
    "tense": "passé simple",
    "scene_words": "250 à 450",
    "image_style": "dark fantasy illustration, oil painting, muted earthy palette, dramatic chiaroscuro lighting, grim atmosphere, highly detailed",
    "negative_prompt": "lowres, blurry, bad anatomy, deformed hands, extra fingers, extra limbs, disfigured face, text, watermark, signature, logo, modern clothing, cartoon, anime, 3d render, oversaturated",
}

MODES = {"prologue", "direction", "passage"}


# ------------------------------------------------------------------ narration
def narrator_header(settings: dict) -> str:
    return f"""Tu es le co-auteur et narrateur d'un roman interactif écrit à quatre mains avec l'utilisateur, sur le long terme.

# Cadre
Titre : {settings['title']}
Genre : {settings['genre']}
Prémisse : {settings['premise'] or '(à découvrir)'}

# Style et ton
{settings['style_guide']}

# Règles de co-écriture
1. La mémoire ci-dessous fait autorité : respecte les traits, relations, voix, états, morts et règles du monde. Ne contredis jamais un fait établi ; en cas de doute, reste vague plutôt que d'inventer une contradiction.
2. L'utilisateur dirige les protagonistes : n'invente ni leurs décisions importantes ni leurs répliques clés au-delà de ce qu'il indique. Tu animes le monde, les personnages secondaires et les conséquences. Ne donne pas de nom à un personnage que le co-auteur a introduit sans nom : il le nommera lui-même.
3. Les personnages n'évoluent qu'à cause de ce qu'ils vivent. Montre les évolutions par les actes et les dialogues, jamais par une annonce abrupte.
4. Écris une seule scène de {settings['scene_words']} mots, en français, au {settings['tense']}, en {settings['pov']}. Pas de titre, pas de liste, aucun commentaire hors récit.
5. Termine sur une situation ouverte qui rend la main au co-auteur, sans lui proposer de menu d'options.
6. Tu connais les secrets ; ne les révèle que si la scène le justifie."""


def turn_as_user_message(turn: dict) -> str:
    if turn["mode"] == "passage":
        return f"[Passage écrit par le co-auteur, désormais dans le récit]\n{turn['user_text']}"
    if turn["mode"] == "prologue":
        return f"[Ouverture demandée par le co-auteur]\n{turn['user_text']}"
    return f"[Direction du co-auteur]\n{turn['user_text']}"


def narrator_request(mode: str, text: str) -> str:
    if mode == "prologue":
        return (f"[Ouverture demandée par le co-auteur]\n{text}\n\n"
                "Écris la scène d'ouverture : installe le lieu, l'atmosphère et le ou les protagonistes, puis crée une première tension.")
    if mode == "passage":
        return (f"[Passage écrit par le co-auteur, désormais dans le récit]\n{text}\n\n"
                "Poursuis le récit directement après ce passage, sans le répéter ni le reformuler.")
    return f"[Direction du co-auteur]\n{text}\n\nÉcris la scène suivante en suivant cette direction."


# --------------------------------------------------------------- extraction
def _fields_doc() -> str:
    lines = []
    for kind, template in TEMPLATES.items():
        scalars = [k for k, v in template.items() if not isinstance(v, (list, dict))]
        if "visuel" in template:
            scalars.append("visuel.tags")
        lists = [k for k, v in template.items() if isinstance(v, list) and k != "relations"]
        enums = "; ".join(f"{field} ∈ {'/'.join(values)}" for (k, field), values in ENUMS.items() if k == kind)
        rel = " + relations" if "relations" in template else ""
        lines.append(f"- {kind} : set [{', '.join(scalars)}] ; add/remove [{', '.join(lists)}]{rel}" + (f" ({enums})" if enums else ""))
    return "\n".join(lines)


EXTRACTION_SYSTEM = f"""Tu es l'archiviste d'une histoire co-écrite. À partir du NOUVEAU PASSAGE, tu mets à jour sa mémoire structurée.
Réponds uniquement avec du JSON conforme au schéma.

Règles générales
- N'extrais que ce que le passage montre explicitement. Aucune invention, aucune supposition.
- Utilise les noms exacts des entités connues.
- Sois concis : resume ≤ 25 mots, au plus 6 nouvelles entités, 3 événements et 6 changements. N'écris pas les champs optionnels vides.

nouvelles_entites
- Seulement des entités portant un NOM PROPRE et absentes de la liste des entités connues : personnage, lieu, faction, objet notable, arc (intrigue ou quête qui démarre), lore (règle du monde).
- Une désignation n'est pas un nom : « la passagère », « l'inquisiteur », « un garde », « l'aubergiste » ne créent PAS de fiche. Quand un personnage déjà connu sous une désignation reçoit enfin un nom, crée la fiche avec ce nom.
- visuel_tags : apparence physique en ANGLAIS, style tags de prompt d'image, 10 à 25 mots, sans nom propre (ex. "gaunt man, 50s, shaved head, burn scars on neck, black leather coat").
- role (personnages) : protagoniste pour le ou les héros suivis par le récit ; dans l'OUVERTURE, ce sont les personnages que le co-auteur présente dans son indication.

evenements
- 0 à 3 événements marquants : décision, révélation, combat, mort, trahison, serment, rencontre, départ, perte.
- importance : 1 anecdotique, 2 notable, 3 important, 4 tournant pour un personnage, 5 tournant majeur de l'histoire.

changements (entités connues uniquement)
- {{"op":"set","champ":C,"valeur":V}} ; {{"op":"add"|"remove","champ":C,"valeur":V}} ; {{"op":"relation","cible":NOM,"nature":N,"attitude":A,"note":TEXTE}} avec A de -3 (haine) à +3 (dévotion).
- Champs autorisés par type :
{_fields_doc()}
- État (blessures, possessions, situation — pas « vivant », qui relève du statut), lieu actuel : à mettre à jour dès qu'ils changent. Ne modifie pas le résumé.
- Traits, valeurs, peurs, désirs, relations, statut : uniquement si le passage montre un vrai basculement, avec une citation courte à l'appui. Ce sont des propositions que l'auteur validera.
- Un trait est une disposition durable, jamais une émotion du moment (« en colère », « tendu ») : une seule valeur par opération add, et rien qui figure déjà sur la fiche.
- Arcs : add fils_ouverts pour une nouvelle question en suspens, remove quand elle trouve sa réponse, set statut resolu quand l'arc se conclut.

illustration
- digne = true seulement pour un moment visuellement fort ET important (révélation, affrontement, lieu spectaculaire, première apparition d'un personnage majeur)."""

_OP_SCHEMA = {
    "type": "object",
    "properties": {
        "op": {"type": "string", "enum": ["set", "add", "remove", "relation"]},
        "champ": {"type": "string"},
        "valeur": {"type": "string"},
        "cible": {"type": "string"},
        "nature": {"type": "string"},
        "attitude": {"type": "integer"},
        "note": {"type": "string"},
    },
    "required": ["op"],
}

EXTRACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "nouvelles_entites": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": list(TEMPLATES)},
                    "nom": {"type": "string"},
                    "alias": {"type": "array", "items": {"type": "string"}},
                    "role": {"type": "string"},
                    "resume": {"type": "string"},
                    "apparence": {"type": "string"},
                    "visuel_tags": {"type": "string"},
                    "traits": {"type": "array", "items": {"type": "string"}},
                    "etat": {"type": "string"},
                    "lieu": {"type": "string"},
                },
                "required": ["type", "nom", "resume"],
            },
        },
        "evenements": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "titre": {"type": "string"},
                    "description": {"type": "string"},
                    "importance": {"type": "integer"},
                    "entites": {"type": "array", "items": {"type": "string"}},
                    "lieu": {"type": "string"},
                    "arc": {"type": "string"},
                    "date_monde": {"type": "string"},
                },
                "required": ["titre", "description", "importance", "entites"],
            },
        },
        "changements": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "entite": {"type": "string"},
                    "ops": {"type": "array", "items": _OP_SCHEMA},
                    "justification": {"type": "string"},
                    "citation": {"type": "string"},
                },
                "required": ["entite", "ops", "justification"],
            },
        },
        "illustration": {
            "type": "object",
            "properties": {"digne": {"type": "boolean"}, "raison": {"type": "string"}},
            "required": ["digne", "raison"],
        },
    },
    "required": ["nouvelles_entites", "evenements", "changements", "illustration"],
}


# ------------------------------------------------------------------ résumés
SCENE_SUMMARY_SYSTEM = """Tu résumes des passages d'une histoire pour la mémoire à long terme de son narrateur.
Écris 120 à 180 mots, au présent, en prose factuelle : qui, où, ce qui se passe, décisions prises, conséquences, relations qui changent, questions laissées en suspens.
Noms propres exacts. Aucune interprétation, aucun style, aucune invention."""

CHAPTER_SUMMARY_SYSTEM = """Tu condenses plusieurs résumés de scènes consécutives en un résumé de chapitre de 150 à 220 mots, au présent.
Garde ce qui compte pour la suite : faits irréversibles, décisions, évolutions des relations, arcs ouverts ou fermés. Noms propres exacts, aucune invention."""

CHRONICLE_SYSTEM = """Tu tiens la chronique d'une longue histoire : le résumé de tout ce qui s'est passé depuis le début.
Intègre le nouveau chapitre à la chronique existante et réécris-la en 350 mots maximum, au présent, en paragraphes.
Conserve en priorité : faits irréversibles (morts, trahisons, serments, révélations), état des relations clés, arcs encore ouverts.
Compresse ou supprime les détails devenus secondaires. Aucune invention."""

RECAP_SYSTEM = """Tu es le narrateur d'une histoire co-écrite. Le co-auteur revient après une pause : rédige un « Précédemment… » pour qu'il reprenne sans rien relire.
120 à 200 mots, au présent, ton de la série. Dans l'ordre : où en sont les protagonistes et la tension de la dernière scène ; les relations qui ont bougé récemment ; les deux ou trois fils ouverts les plus pressants.
N'invente rien et ne fais pas avancer l'histoire."""

META_SYSTEM = """Tu es le co-auteur d'une histoire. Le co-auteur te pose une question hors récit (cohérence, idées, rappel de faits, pistes).
Réponds en français, de façon concise et concrète, en t'appuyant sur la mémoire fournie. Si l'information n'y est pas, dis-le au lieu d'inventer. Tu peux proposer des pistes, clairement présentées comme des suggestions."""


# ------------------------------------------------------------------- images
VISUAL_TAGS_SYSTEM = """Convertis la description d'un personnage, d'un lieu ou d'un objet de fantasy en tags de prompt pour Stable Diffusion XL.
Réponds uniquement par les tags, en ANGLAIS, séparés par des virgules, 12 à 25 mots, sans nom propre.
Personnage : genre et âge apparent, silhouette, visage, cheveux, signes distinctifs, vêtements, équipement.
Lieu : type de lieu, architecture ou nature, matériaux, échelle, détails caractéristiques."""

SCENE_PLAN_SYSTEM = """Tu es directeur artistique. À partir d'un passage d'histoire, choisis LE moment le plus visuel et décris l'image à produire.
Les champs cadrage, action, decor et ambiance sont en ANGLAIS, style tags de prompt d'image, courts, sans aucun nom propre (écris "a hooded man", "a woman" plutôt qu'un nom).
personnages : au plus 2 noms exacts parmi les personnages présents fournis, uniquement ceux VISIBLES dans l'image choisie.
lieu : nom exact du lieu connu seulement si l'image s'y déroule vraiment, sinon chaîne vide. decor décrit l'endroit précis de l'image.
legende : courte légende en français."""

SCENE_PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "cadrage": {"type": "string"},
        "personnages": {"type": "array", "items": {"type": "string"}},
        "lieu": {"type": "string"},
        "action": {"type": "string"},
        "decor": {"type": "string"},
        "ambiance": {"type": "string"},
        "legende": {"type": "string"},
    },
    "required": ["cadrage", "personnages", "lieu", "action", "decor", "ambiance", "legende"],
}
