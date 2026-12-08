from narrationbot.bible import Bible, apply_ops, diff_ops, find_entity, merge_defaults, render_markdown
from narrationbot.store import Story


def make_story(tmp_path):
    story = Story.create(tmp_path, {"title": "Test"})
    return story, Bible(story)


def test_apply_ops_types_and_enums():
    data = merge_defaults("personnage", {"nom": "Aldric", "traits": ["loyal"]})
    out, errors = apply_ops("personnage", data, [
        {"op": "set", "champ": "statut", "valeur": "Mort"},
        {"op": "set", "champ": "statut", "valeur": "fantôme"},
        {"op": "add", "champ": "traits", "valeur": "Rancunier"},
        {"op": "add", "champ": "traits", "valeur": "rancunier"},
        {"op": "remove", "champ": "traits", "valeur": "LOYAL"},
        {"op": "set", "champ": "visuel.tags", "valeur": "tall man, grey cloak"},
        {"op": "relation", "cible": "Mara", "nature": "sœur d'armes", "attitude": 9},
        {"op": "relation", "cible": "mara", "attitude": -2, "note": "trahison au pont"},
        {"op": "set", "champ": "inexistant", "valeur": "x"},
    ])
    assert out["statut"] == "mort"
    assert out["traits"] == ["Rancunier"]
    assert out["visuel"]["tags"] == "tall man, grey cloak"
    assert out["relations"] == [{"cible": "Mara", "nature": "sœur d'armes", "attitude": -2, "note": "trahison au pont"}]
    assert len(errors) == 2
    assert data["traits"] == ["loyal"], "l'entrée ne doit pas être modifiée"


def test_diff_ops_roundtrip():
    old = merge_defaults("personnage", {"nom": "Mara", "traits": ["froide"], "relations": [{"cible": "Aldric", "attitude": 2}]})
    new = merge_defaults("personnage", {
        "nom": "Mara Scelle", "traits": ["froide", "loyale"], "visuel": {"tags": "woman", "seed": 5},
        "relations": [{"cible": "Ilse", "nature": "mentor", "attitude": 1}],
    })
    ops = diff_ops("personnage", old, new)
    result, errors = apply_ops("personnage", old, ops)
    assert not errors
    assert result == new


def test_branches_restore_bible_state(tmp_path):
    story, bible = make_story(tmp_path)
    root = story.add_turn(None, "prologue", "ouverture", "Aldric arrive.")
    aldric = bible.create("personnage", {"nom": "Aldric", "role": "protagoniste", "traits": ["loyal"]}, root, "extraction")
    t1 = story.add_turn(root, "direction", "trahison", "Mara le trahit.")
    bible.change(aldric, [{"op": "add", "champ": "traits", "valeur": "méfiant"}], t1, "extraction", "accepted")
    assert bible.get(aldric)["data"]["traits"] == ["loyal", "méfiant"]

    story.set_head(root)  # retour en arrière
    assert bible.get(aldric)["data"]["traits"] == ["loyal"]

    t1b = story.add_turn(root, "direction", "pardon", "Mara s'excuse.")  # nouvelle branche
    bible.change(aldric, [{"op": "add", "champ": "traits", "valeur": "indulgent"}], t1b, "extraction", "accepted")
    assert bible.get(aldric)["data"]["traits"] == ["loyal", "indulgent"]
    assert bible.get(aldric, head=t1)["data"]["traits"] == ["loyal", "méfiant"]
    assert [c["depth"] for c in bible.history(aldric, head=t1b)] == [0, 1]


def test_late_accepted_proposal_keeps_chronological_place(tmp_path):
    story, bible = make_story(tmp_path)
    root = story.add_turn(None, "prologue", "", "…")
    mara = bible.create("personnage", {"nom": "Mara"}, root, "extraction")
    t1 = story.add_turn(root, "direction", "", "…")
    proposal = bible.change(mara, [{"op": "relation", "cible": "Aldric", "attitude": -2}], t1, "extraction", "proposed")
    t2 = story.add_turn(t1, "direction", "", "…")
    bible.change(mara, [{"op": "set", "champ": "etat", "valeur": "blessée"}], t2, "extraction", "accepted")

    assert bible.get(mara)["data"]["relations"] == []
    assert [p["id"] for p in bible.proposals()] == [proposal]
    bible.resolve(proposal, accept=True)
    assert bible.proposals() == []
    at_t1 = bible.get(mara, head=t1)["data"]
    assert at_t1["relations"][0]["attitude"] == -2 and at_t1["etat"] == ""
    assert bible.get(mara, head=t2)["data"]["etat"] == "blessée"


def test_proposals_hidden_on_other_branches_and_discard(tmp_path):
    story, bible = make_story(tmp_path)
    root = story.add_turn(None, "prologue", "", "…")
    ghost = bible.create("personnage", {"nom": "Garde"}, root, "extraction")
    t1 = story.add_turn(root, "direction", "", "…")
    bible.change(ghost, [{"op": "add", "champ": "peurs", "valeur": "le noir"}], t1, "extraction", "proposed")
    story.set_head(root)
    assert bible.proposals() == []
    bible.discard_entity(ghost)
    assert bible.get(ghost) is None


def test_find_entity_alias_accents_and_first_name(tmp_path):
    story, bible = make_story(tmp_path)
    root = story.add_turn(None, "prologue", "", "…")
    bible.create("personnage", {"nom": "Aldric de Vaelmont", "alias": ["le Corbeau"]}, root, "setup")
    bible.create("lieu", {"nom": "Forêt de Brûlemarche"}, root, "setup")
    state = bible.state()
    assert find_entity(state, "LE CORBEAU")["data"]["nom"] == "Aldric de Vaelmont"
    assert find_entity(state, "aldric")["data"]["nom"] == "Aldric de Vaelmont"
    assert find_entity(state, "foret de brulemarche", kind="lieu")
    assert find_entity(state, "Brûlemarche") is None


def test_render_markdown_sheet(tmp_path):
    story, bible = make_story(tmp_path)
    root = story.add_turn(None, "prologue", "", "…")
    eid = bible.create("personnage", {
        "nom": "Mara", "role": "principal", "resume": "Mercenaire.", "traits": ["froide"],
        "relations": [{"cible": "Aldric", "nature": "sœur d'armes", "attitude": 2, "note": "a sauvé sa vie"}],
    }, root, "setup")
    md = render_markdown(bible.get(eid), bible.history(eid))
    assert "# Mara" in md and "| Aldric | sœur d'armes | ▲▲ (+2) | a sauvé sa vie |" in md
    assert "## Évolution" in md
