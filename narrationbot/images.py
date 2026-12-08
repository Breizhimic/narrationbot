"""Génération d'images locale via l'API de ComfyUI (SDXL).

Cohérence visuelle minimale :
- chaque personnage/lieu/objet porte des `visuel.tags` stables (anglais) réutilisés tels quels dans chaque prompt ;
- un seed fixe par entité pour ses portraits ;
- même checkpoint, même préfixe de style et même prompt négatif pour toute l'histoire ;
- au plus 2 personnages décrits par image (au-delà, SDXL mélange les attributs).
"""
from __future__ import annotations

import asyncio
import logging
import subprocess
import uuid
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlparse

import httpx

from .bible import find_entity, new_seed, render_compact
from .config import LOGS_DIR, ComfyCfg
from .context import select_entities
from .prompts import SCENE_PLAN_SCHEMA, SCENE_PLAN_SYSTEM, VISUAL_TAGS_SYSTEM

if TYPE_CHECKING:
    from .engine import StoryRuntime

log = logging.getLogger("narrationbot.images")

SIZES = {"scene": (1216, 832), "portrait": (832, 1216), "lieu": (1216, 832)}


class ComfyError(RuntimeError):
    pass


def build_workflow(cfg: ComfyCfg, positive: str, negative: str, seed: int, width: int, height: int) -> dict:
    """Workflow SDXL minimal au format API de ComfyUI."""
    return {
        "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": cfg.checkpoint}},
        "5": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": positive, "clip": ["4", 1]}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["4", 1]}},
        "3": {
            "class_type": "KSampler",
            "inputs": {
                "seed": seed, "steps": cfg.steps, "cfg": cfg.cfg, "sampler_name": cfg.sampler,
                "scheduler": cfg.scheduler, "denoise": 1.0,
                "model": ["4", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["5", 0],
            },
        },
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "narrationbot", "images": ["8", 0]}},
    }


class ComfyClient:
    def __init__(self, cfg: ComfyCfg):
        self.cfg = cfg
        self.client_id = uuid.uuid4().hex
        self.http = httpx.AsyncClient(base_url=cfg.url, timeout=httpx.Timeout(60, connect=5))
        self._process: subprocess.Popen | None = None
        self._start_lock = asyncio.Lock()

    async def close(self) -> None:
        await self.http.aclose()
        if self._process and self._process.poll() is None:  # on n'arrête que l'instance qu'on a lancée
            self._process.terminate()

    async def ensure_running(self, wait_s: float = 180) -> None:
        """Démarre ComfyUI en arrière-plan (sans fenêtre) s'il ne répond pas et que `autostart` est actif."""
        if (await self.health())["ok"]:
            return
        if not self.cfg.autostart:
            raise ComfyError("ComfyUI injoignable — lance scripts/start_comfyui.ps1")
        async with self._start_lock:
            if (await self.health())["ok"]:
                return
            root = Path(self.cfg.install_dir)
            python = root / "venv" / "Scripts" / "python.exe"
            if not python.exists():
                raise ComfyError(f"ComfyUI introuvable : {python}")
            LOGS_DIR.mkdir(exist_ok=True)
            log_path = LOGS_DIR / "comfyui.log"
            if self._process is None or self._process.poll() is not None:
                url = urlparse(self.cfg.url)
                with open(log_path, "ab") as log_file:
                    self._process = subprocess.Popen(
                        [str(python), str(root / "main.py"), "--listen", url.hostname or "127.0.0.1",
                         "--port", str(url.port or 8188), "--disable-auto-launch"],
                        cwd=root, stdout=log_file, stderr=subprocess.STDOUT,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                log.info("ComfyUI lancé (pid %s)", self._process.pid)
            loop = asyncio.get_running_loop()
            deadline = loop.time() + wait_s
            while loop.time() < deadline:
                if (await self.health())["ok"]:
                    return
                if self._process.poll() is not None:
                    raise ComfyError(f"ComfyUI s'est arrêté au démarrage (voir {log_path})")
                await asyncio.sleep(2)
            raise ComfyError(f"ComfyUI n'a pas répondu en {wait_s:.0f} s (voir {log_path})")

    async def health(self) -> dict:
        try:
            r = await self.http.get("/system_stats", timeout=3)
            devices = r.json().get("devices", [])
            return {"ok": r.status_code == 200, "device": devices[0].get("name") if devices else None}
        except (httpx.HTTPError, ValueError) as exc:
            return {"ok": False, "error": str(exc) or type(exc).__name__}

    async def generate(self, positive: str, negative: str, seed: int, width: int, height: int) -> bytes:
        workflow = build_workflow(self.cfg, positive, negative, seed, width, height)
        try:
            r = await self.http.post("/prompt", json={"prompt": workflow, "client_id": self.client_id})
        except httpx.ConnectError as exc:
            raise ComfyError("ComfyUI injoignable (arrêté pendant la génération ?)") from exc
        if r.status_code != 200:
            raise ComfyError(f"ComfyUI a refusé le workflow : {r.text[:800]}")
        prompt_id = r.json()["prompt_id"]
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.cfg.timeout_s
        while loop.time() < deadline:
            await asyncio.sleep(0.7)
            entry = (await self.http.get(f"/history/{prompt_id}")).json().get(prompt_id)
            if not entry:
                continue
            status = entry.get("status", {})
            if status.get("status_str") == "error":
                raise ComfyError(f"échec de génération : {status.get('messages')}")
            images = entry.get("outputs", {}).get("9", {}).get("images", [])
            if images:
                img = images[0]
                view = await self.http.get("/view", params={"filename": img["filename"], "subfolder": img["subfolder"], "type": img["type"]})
                view.raise_for_status()
                return view.content
        raise ComfyError(f"délai dépassé ({self.cfg.timeout_s} s)")

    async def free(self) -> None:
        try:
            await self.http.post("/free", json={"unload_models": True, "free_memory": True})
        except httpx.HTTPError:
            pass


def compose_prompt(kind: str, plan: dict, state: dict[int, dict], settings: dict) -> tuple[str, list[int]]:
    """Assemble le prompt SDXL : style fixe + cadrage/action + tags canoniques des entités + ambiance."""
    parts = [settings["image_style"]]
    ids: list[int] = []
    if kind == "scene":
        parts = [f"({settings['image_style']}:1.2)", plan.get("cadrage"), plan.get("action")]  # style renforcé : un prompt long le dilue
        for name in (plan.get("personnages") or [])[:2]:
            entity = find_entity(state, name, kind="personnage")
            if entity and entity["data"]["visuel"]["tags"] and entity["id"] not in ids:
                parts.append(f"({entity['data']['visuel']['tags']}:1.1)")
                ids.append(entity["id"])
        place = find_entity(state, plan.get("lieu") or "", kind="lieu")
        if place:
            ids.append(place["id"])
            # Le décor précis de l'image prime ; les tags canoniques du lieu servent quand le plan n'en donne pas.
            if not plan.get("decor") and place["data"]["visuel"]["tags"]:
                parts.append(place["data"]["visuel"]["tags"])
        parts += [plan.get("decor"), plan.get("ambiance")]
    return ", ".join(p.strip(" ,") for p in parts if p and p.strip(" ,")), ids


class Illustrator:
    def __init__(self, rt: StoryRuntime):
        self.rt = rt

    async def ensure_tags(self, entity: dict, turn_id: int) -> str:
        """Crée les tags visuels d'une entité à partir de sa description française s'ils manquent (appel LLM)."""
        tags = entity["data"]["visuel"]["tags"]
        if tags:
            return tags
        engine = self.rt.engine
        text, _ = await engine.ollama.chat(
            engine.cfg.ollama.memory_model,
            [{"role": "system", "content": VISUAL_TAGS_SYSTEM}, {"role": "user", "content": render_compact(entity, with_secrets=False)}],
            {"temperature": 0.3, "num_predict": 120},
        )
        tags = text.strip().strip('"').replace("\n", ", ")
        self.rt.bible.change(entity["id"], [{"op": "set", "champ": "visuel.tags", "valeur": tags}], turn_id, "image", "accepted",
                             "Tags visuels générés pour l'illustration")
        return tags

    async def _render(self, kind: str, positive: str, negative: str, seed: int) -> tuple[str, int, int]:
        engine = self.rt.engine
        width, height = SIZES[kind]
        async with engine.gpu.image():
            if engine.cfg.comfyui.vram_strategy == "swap":
                unloaded = await engine.ollama.unload_gpu_models()
                log.info("VRAM libérée : %s", unloaded)
            try:
                png = await engine.comfy.generate(positive, negative, seed, width, height)
            finally:
                if engine.cfg.comfyui.vram_strategy == "swap":
                    await engine.comfy.free()
        filename = f"{datetime.now():%Y%m%d-%H%M%S}-{kind}-{seed}.png"
        (self.rt.story.images_dir / filename).write_bytes(png)
        return filename, width, height

    async def illustrate_turn(self, turn_id: int) -> dict:
        rt, engine = self.rt, self.rt.engine
        story, bible = rt.story, rt.bible
        turn = story.get_turn(turn_id)
        if turn is None:
            raise KeyError(turn_id)
        rt.jobs[f"Illustration du tour {turn['depth']}"] = "démarrage de ComfyUI"
        try:
            await engine.comfy.ensure_running()
            rt.jobs[f"Illustration du tour {turn['depth']}"] = "préparation du prompt"
            state = bible.state(turn_id)
            passage = f"{turn['user_text']}\n\n{turn['narrator_text']}"
            present = select_entities(state, [(passage, 1.0)], limit=6, pin_protagonists=False, kinds={"personnage", "lieu"})
            async with engine.gpu.llm():
                for entity, _ in present:
                    await self.ensure_tags(entity, turn_id)
                state = bible.state(turn_id)
                present_text = "\n".join("- " + render_compact(state[e["id"]], with_secrets=False) for e, _ in present) or "(aucun)"
                plan = await engine.ollama.chat_json(
                    engine.cfg.ollama.memory_model,
                    [{"role": "system", "content": SCENE_PLAN_SYSTEM},
                     {"role": "user", "content": f"# Personnages et lieux présents\n{present_text}\n\n# Passage\n{passage}"}],
                    SCENE_PLAN_SCHEMA,
                    {"temperature": 0.4, "num_predict": 400},
                )
            positive, ids = compose_prompt("scene", plan, state, story.settings)
            seed = new_seed()
            rt.jobs[f"Illustration du tour {turn['depth']}"] = "rendu SDXL"
            filename, width, height = await self._render("scene", positive, story.settings["negative_prompt"], seed)
        finally:
            rt.jobs.pop(f"Illustration du tour {turn['depth']}", None)
        image_id = story.add_image(
            turn_id=turn_id, kind="scene", entity_ids=ids, prompt=positive, negative=story.settings["negative_prompt"],
            seed=seed, width=width, height=height, checkpoint=engine.cfg.comfyui.checkpoint, filename=filename,
            caption=plan.get("legende", ""),
        )
        return story.get_image(image_id)

    async def portrait(self, entity_id: int, head: int) -> dict:
        rt, engine = self.rt, self.rt.engine
        story, bible = rt.story, rt.bible
        entity = bible.get(entity_id, head)
        if entity is None or "visuel" not in entity["data"]:
            raise KeyError(entity_id)
        label = f"Portrait de {entity['data']['nom']}"
        rt.jobs[label] = "démarrage de ComfyUI"
        try:
            await engine.comfy.ensure_running()
            rt.jobs[label] = "préparation"
            async with engine.gpu.llm():
                tags = await self.ensure_tags(entity, head)
            seed = entity["data"]["visuel"]["seed"] or new_seed()
            if not entity["data"]["visuel"]["seed"]:
                bible.change(entity_id, [{"op": "set", "champ": "visuel.seed", "valeur": seed}], head, "image", "accepted", "Seed de portrait")
            style = story.settings["image_style"]
            if entity["kind"] == "personnage":
                kind, positive = "portrait", f"{style}, character portrait, upper body, ({tags}:1.15), dark moody background, detailed face"
            else:
                kind, positive = "lieu", f"{style}, establishing shot, {tags}, no people"
            rt.jobs[label] = "rendu SDXL"
            filename, width, height = await self._render(kind, positive, story.settings["negative_prompt"], seed)
        finally:
            rt.jobs.pop(label, None)
        image_id = story.add_image(
            turn_id=head, kind=kind, entity_ids=[entity_id], prompt=positive, negative=story.settings["negative_prompt"],
            seed=seed, width=width, height=height, checkpoint=engine.cfg.comfyui.checkpoint, filename=filename,
            caption=entity["data"]["nom"],
        )
        return story.get_image(image_id)
