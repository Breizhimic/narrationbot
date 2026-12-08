"""API + interface web locale. Lancer : scripts/run.ps1 puis http://127.0.0.1:8777

Toutes les routes sont `async` : elles s'exécutent dans la boucle d'événements, comme le pipeline
mémoire, ce qui évite les accès concurrents à la connexion SQLite depuis plusieurs threads.
"""
from __future__ import annotations

import json
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ..bible import KIND_LABELS, TEMPLATES, ENUMS, FIELD_LABELS, diff_ops, render_markdown
from ..config import load_config
from ..engine import Engine, StoryRuntime
from ..images import ComfyError
from ..llm import OllamaError
from ..prompts import DEFAULT_SETTINGS

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
STATIC = Path(__file__).parent / "static"
IMAGE_RE = re.compile(r"^[\w.-]+\.png$")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.engine = Engine(load_config())
    yield
    await app.state.engine.close()


app = FastAPI(title="NarrationBot", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def revalidate_static(request: Request, call_next):
    """Interface toujours à jour sur l'iPhone : le navigateur revalide (ETag → 304) au lieu de garder une vieille version."""
    response = await call_next(request)
    if request.url.path.startswith("/static/") and not request.url.path.startswith("/static/icons/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.exception_handler(OllamaError)
@app.exception_handler(ComfyError)
@app.exception_handler(httpx.HTTPError)
async def backend_error(_: Request, exc: Exception):
    return JSONResponse(status_code=502, content={"detail": str(exc) or f"service local injoignable ({type(exc).__name__})"})


def engine() -> Engine:
    return app.state.engine


def runtime(slug: str) -> StoryRuntime:
    try:
        return engine().runtime(slug)
    except KeyError:
        raise HTTPException(404, "histoire inconnue") from None


def ndjson(stream):
    async def body():
        try:
            async for event in stream:
                yield json.dumps(event, ensure_ascii=False) + "\n"
        except (OllamaError, ValueError) as exc:
            yield json.dumps({"type": "error", "message": str(exc)}, ensure_ascii=False) + "\n"
        except httpx.HTTPError as exc:
            message = f"Ollama ne répond pas ({type(exc).__name__}) — occupé par une autre application ?"
            yield json.dumps({"type": "error", "message": message}, ensure_ascii=False) + "\n"

    return StreamingResponse(body(), media_type="application/x-ndjson")


# ------------------------------------------------------------------- général
@app.get("/")
async def index():
    # Version des fichiers statiques dans l'URL : un navigateur (ou l'iPhone) ne garde jamais une ancienne interface.
    version = str(int(max(p.stat().st_mtime for p in STATIC.glob("*.*"))))
    html = (STATIC / "index.html").read_text(encoding="utf-8").replace("__V__", version)
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


@app.get("/manifest.webmanifest")
async def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
async def service_worker():
    # Servi à la racine pour que sa portée couvre toute l'application.
    return FileResponse(STATIC / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/api/health")
async def health():
    e = engine()
    return {
        "ollama": await e.ollama.health(),
        "comfyui": {**await e.comfy.health(), "autostart": e.cfg.comfyui.autostart},
        "models": {"narrateur": e.cfg.ollama.narrator_model, "memoire": e.cfg.ollama.memory_model,
                   "embeddings": e.cfg.ollama.embed_model, "image": e.cfg.comfyui.checkpoint},
        "gpu": e.gpu.busy,
    }


@app.get("/api/meta")
async def schema_meta():
    return {
        "kinds": KIND_LABELS,
        "templates": TEMPLATES,
        "enums": {f"{k}.{f}": v for (k, f), v in ENUMS.items()},
        "labels": FIELD_LABELS,
        "default_settings": DEFAULT_SETTINGS,
    }


class StoryIn(BaseModel):
    title: str
    genre: str = ""
    premise: str = ""
    style_guide: str = ""


@app.get("/api/stories")
async def stories():
    return engine().list_stories()


@app.post("/api/stories")
async def create_story(body: StoryIn):
    if not body.title.strip():
        raise HTTPException(400, "titre requis")
    return {"slug": engine().create_story(body.model_dump()).story.slug}


@app.delete("/api/stories/{slug}")
async def delete_story(slug: str):
    runtime(slug)  # 404 si inconnue
    try:
        target = engine().delete_story(slug)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from None
    return {"trash": str(target.relative_to(engine().cfg.stories_dir.parent))}


# --------------------------------------------------------------------- récit
@app.get("/api/stories/{slug}")
async def story_state(slug: str, last: int = 80):
    rt = runtime(slug)
    story, cfg = rt.story, engine().cfg
    turns = story.path_turns(last=last)
    images = story.images(turn_ids=[t["id"] for t in turns])
    for turn in turns:
        turn["siblings"] = [c["id"] for c in story.children(turn["parent_id"])]
        turn["images"] = [i for i in images if i["turn_id"] == turn["id"] and i["kind"] == "scene"]
        illus = turn["meta"].get("illustration") or {}
        turn["suggest_illustration"] = bool(
            illus.get("digne") and turn["meta"].get("max_importance", 0) >= cfg.comfyui.suggest_min_importance and not turn["images"]
        )
    return {
        "slug": slug,
        "settings": story.settings,
        "head": story.head,
        "turns": turns,
        "total_depth": turns[-1]["depth"] if turns else -1,
        "pending_proposals": len(rt.bible.proposals()),
        "jobs": rt.jobs,
        "errors": rt.errors[-5:],
    }


@app.get("/api/stories/{slug}/status")
async def story_status(slug: str):
    rt = runtime(slug)
    return {"jobs": rt.jobs, "errors": rt.errors[-5:], "pending_proposals": len(rt.bible.proposals()), "gpu": engine().gpu.busy}


class TurnIn(BaseModel):
    text: str
    mode: str = "direction"


@app.post("/api/stories/{slug}/turns")
async def post_turn(slug: str, body: TurnIn):
    rt = runtime(slug)
    parent = None if body.mode == "prologue" else rt.story.head
    if body.mode != "prologue" and parent is None:
        raise HTTPException(400, "l'histoire n'a pas encore de scène d'ouverture")
    return ndjson(engine().narrate(rt, body.text.strip(), body.mode, parent))


class RegenerateIn(BaseModel):
    turn_id: int | None = None
    text: str | None = None


@app.post("/api/stories/{slug}/regenerate")
async def regenerate(slug: str, body: RegenerateIn):
    """Nouvelle variante d'un tour (même parent), avec éventuellement une direction modifiée."""
    rt = runtime(slug)
    turn = rt.story.get_turn(body.turn_id or rt.story.head or 0)
    if turn is None:
        raise HTTPException(404, "tour inconnu")
    text = turn["user_text"] if body.text is None else body.text.strip()
    return ndjson(engine().narrate(rt, text, turn["mode"], turn["parent_id"]))


class HeadIn(BaseModel):
    turn_id: int
    descend: bool = False  # suivre la suite la plus récente de ce tour (navigation entre variantes)


@app.post("/api/stories/{slug}/head")
async def set_head(slug: str, body: HeadIn):
    story = runtime(slug).story
    target = body.turn_id
    if story.get_turn(target) is None:
        raise HTTPException(404, "tour inconnu")
    while body.descend and (children := story.children(target)):
        target = children[-1]["id"]
    story.set_head(target)
    return {"head": target}


@app.get("/api/stories/{slug}/tree")
async def tree(slug: str):
    story = runtime(slug).story
    return {"head": story.head, "path": [t["id"] for t in story.path_turns()], "turns": story.tree()}


class SessionIn(BaseModel):
    force: bool = False


@app.post("/api/stories/{slug}/session")
async def session(slug: str, body: SessionIn):
    return await engine().session_start(runtime(slug), body.force)


class MetaIn(BaseModel):
    question: str


@app.post("/api/stories/{slug}/ask")
async def ask(slug: str, body: MetaIn):
    rt = runtime(slug)
    if rt.story.head is None:
        raise HTTPException(400, "histoire vide")
    return {"answer": await rt.memory.answer_meta(rt.story.head, body.question)}


# -------------------------------------------------------------------- bible
@app.get("/api/stories/{slug}/bible")
async def bible_index(slug: str):
    rt = runtime(slug)
    entities = sorted(rt.bible.state().values(), key=lambda e: (e["kind"], e["data"]["nom"].casefold()))
    return [{
        "id": e["id"], "kind": e["kind"], "nom": e["data"]["nom"], "resume": e["data"].get("resume", ""),
        "role": e["data"].get("role", ""), "statut": e["data"].get("statut", ""), "updated_depth": e["updated_depth"],
    } for e in entities]


@app.get("/api/stories/{slug}/entities/{entity_id}")
async def entity_detail(slug: str, entity_id: int):
    rt = runtime(slug)
    entity = rt.bible.get(entity_id)
    if entity is None:
        raise HTTPException(404, "fiche inconnue sur cette branche")
    history = rt.bible.history(entity_id)
    names = {e["id"]: e["data"]["nom"] for e in rt.bible.state().values()}
    events = rt.story.events(entity_id=entity_id)
    for ev in events:
        ev["entities"] = [names.get(i, "?") for i in ev["entity_ids"]]
    return {
        "entity": entity,
        "markdown": render_markdown(entity, history),
        "history": history,
        "events": events,
        "images": rt.story.images(entity_id=entity_id),
    }


class EntityIn(BaseModel):
    kind: str | None = None
    data: dict
    note: str = ""


@app.put("/api/stories/{slug}/entities/{entity_id}")
async def edit_entity(slug: str, entity_id: int, body: EntityIn):
    rt = runtime(slug)
    entity = rt.bible.get(entity_id)
    if entity is None or rt.story.head is None:
        raise HTTPException(404, "fiche inconnue sur cette branche")
    ops = diff_ops(entity["kind"], entity["data"], body.data)
    rt.bible.change(entity_id, ops, rt.story.head, "user", "accepted", body.note or "Édition manuelle")
    return {"ops": len(ops), "entity": rt.bible.get(entity_id)}


@app.post("/api/stories/{slug}/entities")
async def create_entity(slug: str, body: EntityIn):
    rt = runtime(slug)
    if body.kind not in TEMPLATES or not str(body.data.get("nom", "")).strip():
        raise HTTPException(400, "type et nom requis")
    if rt.story.head is None:
        raise HTTPException(400, "écris d'abord la scène d'ouverture")
    entity_id = rt.bible.create(body.kind, body.data, rt.story.head, "user", note=body.note or "Création manuelle")
    return {"id": entity_id}


@app.delete("/api/stories/{slug}/entities/{entity_id}")
async def discard_entity(slug: str, entity_id: int):
    runtime(slug).bible.discard_entity(entity_id)
    return {"ok": True}


@app.post("/api/stories/{slug}/entities/{entity_id}/portrait")
async def portrait(slug: str, entity_id: int):
    rt = runtime(slug)
    if rt.story.head is None:
        raise HTTPException(400, "histoire vide")
    try:
        return await rt.illustrator.portrait(entity_id, rt.story.head)
    except KeyError:
        raise HTTPException(400, "cette fiche n'a pas d'apparence visuelle") from None


# ------------------------------------------------------------- propositions
@app.get("/api/stories/{slug}/proposals")
async def proposals(slug: str):
    return runtime(slug).bible.proposals()


class ResolveIn(BaseModel):
    accept: bool
    ops: list[dict] | None = None


@app.post("/api/stories/{slug}/proposals/{change_id}")
async def resolve(slug: str, change_id: int, body: ResolveIn):
    try:
        runtime(slug).bible.resolve(change_id, body.accept, body.ops)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    return {"ok": True}


# ---------------------------------------------------------------- chronologie
@app.get("/api/stories/{slug}/timeline")
async def timeline(slug: str, entity_id: int | None = None, min_importance: int = 1):
    rt = runtime(slug)
    names = {e["id"]: e["data"]["nom"] for e in rt.bible.state().values()}
    events = rt.story.events(entity_id=entity_id, min_importance=min_importance)
    for ev in events:
        ev["entities"] = [names.get(i, "?") for i in ev["entity_ids"]]
        ev["location"] = names.get(ev["location_id"])
        ev["arc"] = names.get(ev["arc_id"])
    return events


@app.delete("/api/stories/{slug}/events/{event_id}")
async def delete_event(slug: str, event_id: int):
    runtime(slug).story.delete_event(event_id)
    return {"ok": True}


@app.get("/api/stories/{slug}/memory")
async def memory_view(slug: str):
    story = runtime(slug).story
    return {level: story.summaries(n) for level, n in (("scenes", 1), ("chapitres", 2), ("chronique", 3))}


# ------------------------------------------------------------------- images
@app.post("/api/stories/{slug}/turns/{turn_id}/illustrate")
async def illustrate(slug: str, turn_id: int):
    rt = runtime(slug)
    if rt.story.get_turn(turn_id) is None:
        raise HTTPException(404, "tour inconnu")
    return await rt.illustrator.illustrate_turn(turn_id)


@app.get("/api/stories/{slug}/images")
async def images(slug: str):
    return runtime(slug).story.images()


@app.get("/files/{slug}/images/{filename}")
async def image_file(slug: str, filename: str):
    rt = runtime(slug)
    path = rt.story.images_dir / filename
    if not IMAGE_RE.match(filename) or not path.is_file():
        raise HTTPException(404, "image inconnue")
    return FileResponse(path)


# --------------------------------------------------------- réglages, sauvegarde
@app.put("/api/stories/{slug}/settings")
async def update_settings(slug: str, body: dict):
    return runtime(slug).story.update_settings({k: str(v) for k, v in body.items()})


@app.post("/api/stories/{slug}/backup")
async def backup(slug: str):
    return await engine().backup(runtime(slug), "Sauvegarde manuelle")
