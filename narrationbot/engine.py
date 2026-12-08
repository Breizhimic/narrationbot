"""Orchestrateur : relie stockage, mémoire, contexte, LLM et images pour chaque histoire."""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
from collections.abc import AsyncIterator, Coroutine
from datetime import datetime
from pathlib import Path

from .backup import export, git_commit, sqlite_backup
from .bible import Bible
from .config import Config
from .context import ContextBuilder
from .gpu import GpuArbiter
from .images import ComfyClient, Illustrator
from .llm import THINK_RE, Ollama, OllamaError
from .memory import MemoryPipeline, hours_since
from .prompts import DEFAULT_SETTINGS, MODES
from .store import SLUG_RE, Story

log = logging.getLogger("narrationbot")

ECHO_RE = re.compile(r"^\s*\[(?:Direction|Passage|Ouverture)[^\]]*\]\s*", re.IGNORECASE)


def clean_narration(text: str) -> str:
    return ECHO_RE.sub("", THINK_RE.sub("", text)).strip()


class StoryRuntime:
    def __init__(self, engine: Engine, story: Story):
        self.engine = engine
        self.story = story
        self.bible = Bible(story)
        self.context = ContextBuilder(self)
        self.memory = MemoryPipeline(self)
        self.illustrator = Illustrator(self)
        self.pipeline_lock = asyncio.Lock()
        self.jobs: dict[str, str] = {}
        self.errors: list[str] = []


class Engine:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.cfg.stories_dir.mkdir(parents=True, exist_ok=True)
        self.ollama = Ollama(cfg.ollama)
        self.comfy = ComfyClient(cfg.comfyui)
        self.gpu = GpuArbiter()
        self._runtimes: dict[str, StoryRuntime] = {}
        self._tasks: set[asyncio.Task] = set()

    async def close(self) -> None:
        for task in list(self._tasks):
            await asyncio.wait({task}, timeout=120)  # laisse finir l'extraction en cours
        await self.ollama.close()
        await self.comfy.close()
        for rt in self._runtimes.values():
            rt.story.close()

    def spawn(self, coro: Coroutine) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def idle(self) -> None:
        """Attend la fin des traitements d'arrière-plan (scripts, tests)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # ---------------------------------------------------------------- histoires
    def runtime(self, slug: str) -> StoryRuntime:
        if slug not in self._runtimes:
            path = self.cfg.stories_dir / slug
            if not SLUG_RE.match(slug) or not (path / "story.db").exists():
                raise KeyError(slug)
            self._runtimes[slug] = StoryRuntime(self, Story(path))
        return self._runtimes[slug]

    def list_stories(self) -> list[dict]:
        out = []
        for folder in sorted(self.cfg.stories_dir.iterdir()):
            if not (folder / "story.db").exists():
                continue
            story = self.runtime(folder.name).story
            last = story.last_activity()
            out.append({
                "slug": story.slug,
                "title": story.settings["title"],
                "genre": story.settings["genre"],
                "depth": len(story.path_turns()),
                "last_activity": last.isoformat() if last else None,
            })
        return sorted(out, key=lambda s: s["last_activity"] or "", reverse=True)

    def delete_story(self, slug: str) -> Path:
        """Retire une histoire de l'application en la déplaçant dans stories/_corbeille/ (récupérable sur le PC)."""
        rt = self.runtime(slug)
        if rt.jobs or rt.pipeline_lock.locked():
            raise RuntimeError("un traitement est en cours sur cette histoire (mémoire ou image) : réessaie dans un instant")
        rt.story.close()
        del self._runtimes[slug]
        trash = self.cfg.stories_dir / "_corbeille"
        trash.mkdir(exist_ok=True)
        target = trash / f"{slug}-{datetime.now():%Y%m%d-%H%M%S}"
        shutil.move(str(rt.story.dir), str(target))
        log.info("histoire %s déplacée dans %s", slug, target)
        return target

    def create_story(self, settings: dict) -> StoryRuntime:
        clean = {k: v for k, v in settings.items() if k in DEFAULT_SETTINGS and isinstance(v, str) and v.strip()}
        story = Story.create(self.cfg.stories_dir, clean)
        rt = StoryRuntime(self, story)
        self._runtimes[story.slug] = rt
        return rt

    # ---------------------------------------------------------------- narration
    async def narrate(self, rt: StoryRuntime, text: str, mode: str, parent_id: int | None) -> AsyncIterator[dict]:
        """Génère une scène en streaming puis enregistre le tour et lance le pipeline mémoire."""
        if mode not in MODES:
            raise ValueError(f"mode inconnu : {mode}")
        if (parent_id is None) != (mode == "prologue"):
            raise ValueError("seule l'ouverture (prologue) n'a pas de tour parent")
        cfg = self.cfg
        pack = await rt.context.build(text, mode, parent_id)
        yield {"type": "context", "debug": pack.debug}
        model = cfg.ollama.narrator_model
        options = {
            "temperature": cfg.narration.temperature,
            "top_p": cfg.narration.top_p,
            "repeat_penalty": cfg.narration.repeat_penalty,
            "num_predict": cfg.narration.num_predict,
        }
        pieces: list[str] = []
        stats: dict = {}
        started = datetime.now()
        async with self.gpu.llm():
            async for event in self.ollama.chat_stream(model, pack.messages, options):
                if "token" in event:
                    pieces.append(event["token"])
                    yield {"type": "token", "text": event["token"]}
                else:
                    stats = event
        narrator_text = clean_narration("".join(pieces))
        if not narrator_text:
            raise OllamaError("le modèle a renvoyé une scène vide")
        stats["total_s"] = round((datetime.now() - started).total_seconds(), 1)
        rt.story.calibrate_tokens(pack.prompt_chars, stats.get("prompt_tokens", 0))
        if stats.get("prompt_tokens", 0) > cfg.ollama.num_ctx - cfg.narration.num_predict:
            log.warning("contexte probablement tronqué par Ollama (%s tokens)", stats["prompt_tokens"])
        turn_id = rt.story.add_turn(parent_id, mode, text, narrator_text, model, {"context": pack.debug, "stats": stats})
        self.spawn(rt.memory.process_turn(turn_id))
        yield {"type": "done", "turn": rt.story.get_turn(turn_id)}

    async def session_start(self, rt: StoryRuntime, force: bool = False) -> dict:
        story = rt.story
        head = story.head
        hours = hours_since(story.last_activity())
        if head is None:
            return {"recap": None, "hours": hours}
        last_session = story.conn.execute("SELECT * FROM sessions ORDER BY id DESC LIMIT 1").fetchone()
        last_turn = story.last_activity()
        if (not force and last_session and last_session["head_turn_id"] == head and last_turn
                and datetime.fromisoformat(last_session["started_at"]) >= last_turn):
            return {"recap": last_session["recap"] or None, "hours": hours, "cached": True}
        if force or (hours is not None and hours >= self.cfg.narration.recap_after_hours):
            recap = await rt.memory.recap(head, hours)
            story.add_session(head, recap)
            return {"recap": recap, "hours": hours}
        return {"recap": None, "hours": hours}

    async def backup(self, rt: StoryRuntime, message: str) -> dict:
        db_copy = sqlite_backup(rt.story, self.cfg.backup.keep)
        folder = export(rt.story, rt.bible)
        git = await asyncio.to_thread(git_commit, rt.story.dir, message) if self.cfg.backup.git_autocommit else "désactivé"
        return {"sqlite": db_copy.name, "exports": str(folder), "git": git}
