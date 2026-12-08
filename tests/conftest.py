import hashlib
from pathlib import Path

import pytest

from narrationbot.config import Config
from narrationbot.engine import Engine

EMPTY_EXTRACTION = {"nouvelles_entites": [], "evenements": [], "changements": [], "illustration": {"digne": False, "raison": ""}}


class FakeOllama:
    """Remplace Ollama : réponses scriptées, embeddings déterministes."""

    def __init__(self):
        self.scenes: list[str] = []
        self.extractions: list[dict] = []
        self.calls: list[tuple[str, list[dict]]] = []

    async def chat_stream(self, model, messages, options=None):
        self.calls.append(("narration", messages))
        text = self.scenes.pop(0) if self.scenes else "La pluie tombait sur Hautepierre."
        for word in text.split(" "):
            yield {"token": word + " "}
        yield {"done": True, "prompt_tokens": 0, "eval_tokens": len(text.split())}

    async def chat(self, model, messages, options=None, fmt=None):
        self.calls.append(("chat", messages))
        return f"Résumé {len(self.calls)}.", {}

    async def chat_json(self, model, messages, schema, options=None):
        self.calls.append(("json", messages))
        return self.extractions.pop(0) if self.extractions else EMPTY_EXTRACTION

    async def embed(self, texts, timeout_s=45):
        out = []
        for text in texts:
            digest = hashlib.sha256(text.encode()).digest()
            out.append([b / 255 for b in digest[:16]])
        return out

    async def health(self):
        return {"ok": True}

    async def unload_gpu_models(self):
        return []

    async def close(self):
        pass


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    cfg = Config(stories_dir=tmp_path / "stories")
    cfg.backup.git_autocommit = False
    eng = Engine(cfg)
    eng.ollama = FakeOllama()
    return eng
