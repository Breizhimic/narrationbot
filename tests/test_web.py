import json

from fastapi.testclient import TestClient

from narrationbot.web import app as web

from .conftest import EMPTY_EXTRACTION


def test_web_story_flow_with_streaming_rewind_and_edit(engine):
    engine.ollama.scenes = ["Aldric entra dans la taverne.", "Mara se leva."]
    engine.ollama.extractions = [{
        **EMPTY_EXTRACTION,
        "nouvelles_entites": [{"type": "personnage", "nom": "Aldric", "role": "protagoniste", "resume": "Chevalier déchu."}],
    }]
    with TestClient(web.app) as client:
        web.app.state.engine = engine
        slug = client.post("/api/stories", json={"title": "Test web"}).json()["slug"]

        lines = client.post(f"/api/stories/{slug}/turns", json={"text": "Ouverture", "mode": "prologue"}).text.splitlines()
        events = [json.loads(line) for line in lines]
        assert [e["type"] for e in events][0] == "context" and events[-1]["type"] == "done"
        assert "".join(e["text"] for e in events if e["type"] == "token").strip() == "Aldric entra dans la taverne."
        root = events[-1]["turn"]["id"]

        client.post(f"/api/stories/{slug}/turns", json={"text": "Mara réagit", "mode": "direction"})
        state = client.get(f"/api/stories/{slug}").json()
        assert [t["depth"] for t in state["turns"]] == [0, 1]

        bible = client.get(f"/api/stories/{slug}/bible").json()
        aldric = next(e for e in bible if e["nom"] == "Aldric")
        detail = client.get(f"/api/stories/{slug}/entities/{aldric['id']}").json()
        data = {**detail["entity"]["data"], "traits": ["loyal"]}
        assert client.put(f"/api/stories/{slug}/entities/{aldric['id']}", json={"data": data, "note": "test"}).json()["ops"] == 1

        assert client.post(f"/api/stories/{slug}/head", json={"turn_id": root}).json()["head"] == root
        assert len(client.get(f"/api/stories/{slug}").json()["turns"]) == 1
        tree = client.get(f"/api/stories/{slug}/tree").json()
        assert len(tree["turns"]) == 2 and tree["path"] == [root]
        assert client.post(f"/api/stories/{slug}/head", json={"turn_id": root, "descend": True}).json()["head"] != root
        assert client.get("/files/x/images/../../story.db").status_code == 404


def test_delete_story_moves_it_to_trash_and_pwa_files(engine):
    with TestClient(web.app) as client:
        web.app.state.engine = engine
        slug = client.post("/api/stories", json={"title": "À supprimer"}).json()["slug"]
        client.post(f"/api/stories/{slug}/turns", json={"text": "Ouverture", "mode": "prologue"})
        for _ in range(50):  # attendre la fin du pipeline mémoire lancé en arrière-plan
            if not client.get(f"/api/stories/{slug}/status").json()["jobs"]:
                break
        trash = client.delete(f"/api/stories/{slug}").json()["trash"]
        assert trash.startswith("stories") and "_corbeille" in trash
        assert client.get("/api/stories").json() == []
        assert client.get(f"/api/stories/{slug}").status_code == 404
        assert (engine.cfg.stories_dir.parent / trash / "story.db").exists()

        assert client.get("/manifest.webmanifest").headers["content-type"].startswith("application/manifest+json")
        assert "serviceWorker" not in client.get("/sw.js").text and client.get("/sw.js").status_code == 200
        assert client.get("/static/icons/icon-180.png").status_code == 200
