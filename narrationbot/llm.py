"""Client Ollama asynchrone : chat en streaming, JSON structuré, embeddings, déchargement VRAM."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator

import httpx

from .config import OllamaCfg

log = logging.getLogger("narrationbot.llm")
THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL)


class OllamaError(RuntimeError):
    pass


def _stats(data: dict) -> dict:
    return {
        "prompt_tokens": data.get("prompt_eval_count", 0),
        "eval_tokens": data.get("eval_count", 0),
        "eval_s": round(data.get("eval_duration", 0) / 1e9, 2),
        "done_reason": data.get("done_reason"),
    }


class Ollama:
    def __init__(self, cfg: OllamaCfg):
        self.cfg = cfg
        self.http = httpx.AsyncClient(base_url=cfg.url, timeout=httpx.Timeout(cfg.timeout_s, connect=10.0))
        self._caps: dict[str, set[str]] = {}
        self._embed_paused_until = 0.0

    async def close(self) -> None:
        await self.http.aclose()

    async def health(self) -> dict:
        try:
            r = await self.http.get("/api/version", timeout=3)
            return {"ok": r.status_code == 200, "version": r.json().get("version")}
        except httpx.HTTPError as exc:
            return {"ok": False, "error": str(exc) or type(exc).__name__}

    async def capabilities(self, model: str) -> set[str]:
        if model not in self._caps:
            r = await self.http.post("/api/show", json={"model": model})
            if r.status_code != 200:
                raise OllamaError(f"modèle introuvable dans Ollama : {model} — lance `ollama pull {model}`")
            self._caps[model] = set(r.json().get("capabilities") or [])
        return self._caps[model]

    async def _payload(self, model: str, messages: list[dict], options: dict | None, fmt: dict | None, stream: bool) -> dict:
        payload = {
            "model": model,
            "messages": messages,
            "stream": stream,
            "keep_alive": self.cfg.keep_alive,
            "options": {"num_ctx": self.cfg.num_ctx, **(options or {})},
        }
        # Les modèles « thinking » (qwen3…) écrivent mieux et plus vite sans raisonnement caché pour de la prose.
        if "thinking" in await self.capabilities(model):
            payload["think"] = False
        if fmt is not None:
            payload["format"] = fmt
        return payload

    async def chat_stream(self, model: str, messages: list[dict], options: dict | None = None) -> AsyncIterator[dict]:
        """Produit {"token": str} puis un dernier {"done": True, ...statistiques}."""
        payload = await self._payload(model, messages, options, None, stream=True)
        async with self.http.stream("POST", "/api/chat", json=payload) as r:
            if r.status_code != 200:
                body = (await r.aread()).decode(errors="replace")
                raise OllamaError(f"Ollama {r.status_code} : {body}")
            async for line in r.aiter_lines():
                if not line.strip():
                    continue
                data = json.loads(line)
                if data.get("error"):
                    raise OllamaError(data["error"])
                token = (data.get("message") or {}).get("content") or ""
                if token:
                    yield {"token": token}
                if data.get("done"):
                    yield {"done": True, **_stats(data)}

    async def chat(self, model: str, messages: list[dict], options: dict | None = None, fmt: dict | None = None) -> tuple[str, dict]:
        payload = await self._payload(model, messages, options, fmt, stream=False)
        r = await self.http.post("/api/chat", json=payload)
        if r.status_code != 200:
            raise OllamaError(f"Ollama {r.status_code} : {r.text}")
        data = r.json()
        text = THINK_RE.sub("", (data.get("message") or {}).get("content") or "").strip()
        return text, _stats(data)

    async def chat_json(self, model: str, messages: list[dict], schema: dict, options: dict | None = None) -> dict:
        error: Exception | None = None
        for attempt in range(2):
            opts = {**(options or {}), **({"temperature": 0} if attempt else {})}
            text, stats = await self.chat(model, messages, opts, fmt=schema)
            try:
                return json.loads(text)
            except json.JSONDecodeError as exc:
                error = exc
                log.warning("JSON invalide (%s, fin : %s, %s tokens) — nouvel essai", model, stats["done_reason"], stats["eval_tokens"])
                match = re.search(r"\{.*\}", text, re.DOTALL)
                if match:
                    try:
                        return json.loads(match.group(0))
                    except json.JSONDecodeError:
                        pass
        raise OllamaError(f"JSON invalide renvoyé par {model} : {error}")

    async def embed(self, texts: list[str], timeout_s: float = 45) -> list[list[float]]:
        """Embeddings pour la recherche sémantique. Délai court + pause après échec : c'est un bonus, jamais bloquant
        (un Ollama saturé par d'autres applications peut laisser la requête en file d'attente plusieurs minutes)."""
        loop = asyncio.get_running_loop()
        if loop.time() < self._embed_paused_until:
            raise OllamaError("embeddings en pause après un échec récent")
        payload: dict = {"model": self.cfg.embed_model, "input": texts, "keep_alive": self.cfg.keep_alive}
        if self.cfg.embed_on_cpu:
            payload["options"] = {"num_gpu": 0}
        try:
            r = await self.http.post("/api/embed", json=payload, timeout=httpx.Timeout(timeout_s, connect=5.0))
        except httpx.TimeoutException as exc:
            self._embed_paused_until = loop.time() + 300
            raise OllamaError(f"embeddings : pas de réponse en {timeout_s:.0f} s (Ollama occupé)") from exc
        if r.status_code != 200:
            raise OllamaError(f"embeddings : Ollama {r.status_code} : {r.text}")
        return r.json()["embeddings"]

    async def _gpu_models(self) -> list[str]:
        r = await self.http.get("/api/ps")
        return [m["name"] for m in r.json().get("models", []) if m.get("size_vram", 0) > 0]

    async def unload_gpu_models(self, wait_s: float = 20.0) -> list[str]:
        """Libère la VRAM avant une génération d'image (keep_alive = 0)."""
        names = await self._gpu_models()
        for name in names:
            await self.http.post("/api/generate", json={"model": name, "keep_alive": 0})
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait_s
        while names and await self._gpu_models() and loop.time() < deadline:
            await asyncio.sleep(0.5)
        return names
