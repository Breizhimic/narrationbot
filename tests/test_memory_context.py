import asyncio

from narrationbot.context import Budget, select_entities
from narrationbot.memory import apply_extraction

from .conftest import EMPTY_EXTRACTION


async def _collect(stream):
    return [event async for event in stream]


def test_apply_extraction_policy(engine):
    rt = engine.create_story({"title": "Cendres"})
    story, bible = rt.story, rt.bible
    root = story.add_turn(None, "prologue", "", "…")
    bible.create("personnage", {"nom": "Aldric", "role": "protagoniste"}, root, "setup")
    t1 = story.add_turn(root, "direction", "", "Mara trahit Aldric au pont de Serre.")
    report = apply_extraction(story, bible, story.get_turn(t1), {
        "nouvelles_entites": [
            {"type": "personnage", "nom": "Mara", "resume": "Mercenaire.", "visuel_tags": "woman, red braid", "etat": "Vivant"},
            {"type": "lieu", "nom": "Pont de Serre", "resume": "Vieux pont."},
            {"type": "inconnu", "nom": "X", "resume": ""},
            {"type": "objet", "nom": "anneau", "resume": "Anneau du cavalier."},
            {"type": "personnage", "nom": "Le jeune homme", "resume": "Inconnu."},
            {"type": "lore", "nom": "magie du sang", "resume": "Règle du monde."},
        ],
        "evenements": [{"titre": "Trahison", "description": "Mara livre Aldric.", "importance": 9, "entites": ["Mara", "Aldric", "Personne"], "lieu": "Pont de Serre"}],
        "changements": [{
            "entite": "Aldric",
            "ops": [
                {"op": "set", "champ": "etat", "valeur": "capturé"},
                {"op": "add", "champ": "traits", "valeur": "méfiant"},
                {"op": "relation", "cible": "mara", "attitude": -3, "nature": "traîtresse"},
                {"op": "relation", "cible": "Aldric", "attitude": 3},
                {"op": "set", "champ": "pouvoir", "valeur": "x"},
            ],
            "justification": "Trahi par sa sœur d'armes.",
            "citation": "« Pardonne-moi. »",
        }],
        "illustration": {"digne": True, "raison": "trahison"},
    }, engine.cfg.memory)

    aldric = bible.find("Aldric")["data"]
    assert aldric["etat"] == "capturé"
    assert aldric["traits"] == [] and aldric["relations"] == []
    proposals = bible.proposals()
    assert len(proposals) == 1
    assert proposals[0]["ops"] == [{"op": "add", "champ": "traits", "valeur": "méfiant"},
                                   {"op": "relation", "cible": "Mara", "nature": "traîtresse", "attitude": -3}]
    assert bible.find("Mara")["data"]["visuel"]["tags"] == "woman, red braid"
    assert bible.find("Mara")["data"]["etat"] == ""
    [event] = story.events()
    assert event["importance"] == 5 and len(event["entity_ids"]) == 2 and event["location_id"]
    assert story.get_turn(t1)["meta"]["illustration"]["digne"] is True
    assert report["entites"] == ["personnage:Mara", "lieu:Pont de Serre", "lore:magie du sang"]


def test_designations_are_not_entities():
    from narrationbot.memory import is_designation

    assert all(is_designation(n) for n in ["Le jeune homme", "la passagère", "L'inquisiteur", "une servante", "l’aubergiste"])
    assert not any(is_designation(n) for n in ["Le Corbeau Pendu", "L'Ombre", "Lena", "Sarah", "Desmond", "Cedric", "La Main Grise"])


def test_extraction_splits_lists_and_blocks_duplicate_renames(engine):
    rt = engine.create_story({"title": "Cendres"})
    story, bible = rt.story, rt.bible
    root = story.add_turn(None, "prologue", "", "…")
    bible.create("personnage", {"nom": "Passagère"}, root, "setup")
    bible.create("personnage", {"nom": "Inquisiteur"}, root, "setup")
    t1 = story.add_turn(root, "direction", "", "…")
    apply_extraction(story, bible, story.get_turn(t1), {
        **EMPTY_EXTRACTION,
        "nouvelles_entites": [{"type": "personnage", "nom": "Isaure", "resume": "Fille du roi.", "traits": ["discrète, courageuse"]}],
        "changements": [
            {"entite": "Passagère", "ops": [{"op": "set", "champ": "nom", "valeur": "Isaure"}], "justification": "nom révélé"},
            {"entite": "Inquisiteur", "ops": [{"op": "set", "champ": "nom", "valeur": "Corvin"},
                                              {"op": "add", "champ": "traits", "valeur": "perspicace, menaçant"}], "justification": "nom révélé"},
        ],
    }, engine.cfg.memory)
    assert bible.find("Isaure")["data"]["traits"] == ["discrète", "courageuse"]
    [proposal] = bible.proposals()
    assert proposal["ops"] == [
        {"op": "set", "champ": "nom", "valeur": "Corvin"},
        {"op": "add", "champ": "alias", "valeur": "Inquisiteur"},
        {"op": "add", "champ": "traits", "valeur": "perspicace"},
        {"op": "add", "champ": "traits", "valeur": "menaçant"},
    ]
    bible.resolve(proposal["id"], accept=True)
    assert bible.find("l'inquisiteur") is None and bible.find("Inquisiteur")["data"]["nom"] == "Corvin"


def test_compose_scene_prompt_prefers_plan_decor(engine):
    from narrationbot.images import compose_prompt

    rt = engine.create_story({"title": "Cendres"})
    story, bible = rt.story, rt.bible
    root = story.add_turn(None, "prologue", "", "…")
    bible.create("personnage", {"nom": "Aldric", "visuel": {"tags": "gaunt man, grey cloak"}}, root, "setup")
    bible.create("personnage", {"nom": "Mara", "visuel": {"tags": "woman, red braid"}}, root, "setup")
    bible.create("lieu", {"nom": "Taverne", "visuel": {"tags": "smoky tavern"}}, root, "setup")
    plan = {"cadrage": "wide shot", "personnages": ["Mara", "Aldric", "Aldric"], "lieu": "Taverne",
            "action": "a woman walks away", "decor": "snowy stable", "ambiance": "cold night"}
    prompt, ids = compose_prompt("scene", plan, bible.state(), story.settings)
    assert prompt.startswith(f"({story.settings['image_style']}:1.2), wide shot, a woman walks away, (woman, red braid:1.1), (gaunt man, grey cloak:1.1)")
    assert "smoky tavern" not in prompt and prompt.endswith("snowy stable, cold night")
    assert len(ids) == 3


def test_prologue_names_protagonists_when_extraction_forgets(engine):
    rt = engine.create_story({"title": "Cendres"})
    story, bible = rt.story, rt.bible
    root = story.add_turn(None, "prologue", "Aldric de Vaelmont, chevalier déchu, arrive avec Mara.", "…")
    apply_extraction(story, bible, story.get_turn(root), {
        **EMPTY_EXTRACTION,
        "nouvelles_entites": [
            {"type": "personnage", "nom": "Aldric de Vaelmont", "role": "secondaire", "resume": "Chevalier."},
            {"type": "personnage", "nom": "Mara", "resume": "Sœur d'armes."},
            {"type": "personnage", "nom": "Corvin", "resume": "Inquisiteur."},
        ],
    }, engine.cfg.memory)
    roles = {e["data"]["nom"]: e["data"]["role"] for e in bible.state().values()}
    assert roles == {"Aldric de Vaelmont": "protagoniste", "Mara": "protagoniste", "Corvin": "secondaire"}


def test_select_entities_mentions_protagonists_and_place(engine):
    rt = engine.create_story({"title": "Cendres"})
    story, bible = rt.story, rt.bible
    root = story.add_turn(None, "prologue", "", "…")
    bible.create("personnage", {"nom": "Aldric", "role": "protagoniste", "lieu_actuel": "Hautepierre"}, root, "setup")
    bible.create("personnage", {"nom": "Mère Ilse", "alias": ["la Vieille"]}, root, "setup")
    bible.create("personnage", {"nom": "Oswin"}, root, "setup")
    bible.create("lieu", {"nom": "Hautepierre"}, root, "setup")
    ranked = select_entities(bible.state(), [("Il alla voir la vieille.", 3.0)], limit=10)
    names = [e["data"]["nom"] for e, _ in ranked]
    assert names[0] == "Aldric" and "Mère Ilse" in names and "Hautepierre" in names and "Oswin" not in names


def test_budget_caps_propagate():
    budget = Budget(100, 1.0)
    sub = budget.sub(0.5)
    assert sub.take("x" * 40)
    assert not sub.take("x" * 20)
    assert budget.used == 44 and budget.remaining() == 56


def test_full_flow_summaries_branches_and_recap(engine):
    async def scenario():
        cfg = engine.cfg
        cfg.memory.summary_every, cfg.memory.keep_recent, cfg.memory.chapter_every = 2, 1, 2
        rt = engine.create_story({"title": "Cendres", "premise": "Un chevalier déchu."})
        engine.ollama.extractions = [{
            **EMPTY_EXTRACTION,
            "nouvelles_entites": [{"type": "personnage", "nom": "Aldric", "role": "protagoniste", "resume": "Chevalier déchu."}],
        }]
        events = await _collect(engine.narrate(rt, "Ouvre sur Aldric.", "prologue", None))
        assert events[-1]["type"] == "done"
        await engine.idle()
        head = rt.story.head
        for i in range(6):
            await _collect(engine.narrate(rt, f"Direction {i}", "direction", head))
            await engine.idle()
            head = rt.story.head
        story = rt.story
        assert len(story.path_turns()) == 7
        assert story.summaries(1) and story.summaries(2) and story.summaries(3)
        assert all(t["processed"] for t in story.path_turns())

        # Le contexte de narration contient la chronique et la fiche du protagoniste
        narration_calls = [messages for kind, messages in engine.ollama.calls if kind == "narration"]
        system = narration_calls[-1][0]["content"]
        assert "## Chronique" in system and "Aldric" in system

        # Branche depuis le tour 2 : les résumés postérieurs ne sont plus valides
        turn2 = story.path_turns()[2]
        story.set_head(turn2["id"])
        assert all(s["end_depth"] <= 2 for s in story.summaries(1))
        assert story.summaries(3) == []

        result = await engine.session_start(rt, force=True)
        assert result["recap"].startswith("Résumé")
        cached = await engine.session_start(rt)
        assert cached.get("cached") and cached["recap"] == result["recap"]

    asyncio.run(scenario())
