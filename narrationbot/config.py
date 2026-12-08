"""Chargement de config.toml en dataclasses typées."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOGS_DIR = ROOT / "logs"


@dataclass
class OllamaCfg:
    url: str = "http://127.0.0.1:11434"
    narrator_model: str = "gemma3:12b"
    memory_model: str = "qwen3:14b"
    embed_model: str = "bge-m3"
    embed_on_cpu: bool = True
    num_ctx: int = 8192
    keep_alive: str = "30m"
    timeout_s: float = 600


@dataclass
class NarrationCfg:
    temperature: float = 0.85
    top_p: float = 0.95
    repeat_penalty: float = 1.05
    num_predict: int = 900
    min_recent_turns: int = 2
    recent_turns_max: int = 6
    recap_after_hours: float = 6


@dataclass
class MemoryCfg:
    summary_every: int = 4
    keep_recent: int = 3
    chapter_every: int = 4
    auto_accept_new_entities: bool = True
    auto_accept_fields: list[str] = field(
        default_factory=lambda: ["etat", "lieu_actuel", "occupants", "proprietaire", "fils_ouverts", "membres", "visuel.tags"]
    )
    semantic_top_k: int = 4
    semantic_min_score: float = 0.45


@dataclass
class ComfyCfg:
    url: str = "http://127.0.0.1:8188"
    checkpoint: str = "DreamShaperXL_Turbo_v2_1.safetensors"
    steps: int = 8
    cfg: float = 2.0
    sampler: str = "dpmpp_sde"
    scheduler: str = "karras"
    vram_strategy: str = "swap"
    suggest_min_importance: int = 4
    timeout_s: float = 300
    install_dir: str = "C:\\Dev\\ComfyUI"
    autostart: bool = True  # lance ComfyUI (caché) à la première illustration s'il ne tourne pas


@dataclass
class WebCfg:
    host: str = "127.0.0.1"  # Tailscale Serve relaie vers cette adresse : rien n'est exposé sur le réseau local
    port: int = 8777


@dataclass
class BackupCfg:
    every_turns: int = 10
    keep: int = 20
    git_autocommit: bool = True


@dataclass
class Config:
    stories_dir: Path = ROOT / "stories"
    ollama: OllamaCfg = field(default_factory=OllamaCfg)
    narration: NarrationCfg = field(default_factory=NarrationCfg)
    memory: MemoryCfg = field(default_factory=MemoryCfg)
    comfyui: ComfyCfg = field(default_factory=ComfyCfg)
    backup: BackupCfg = field(default_factory=BackupCfg)
    web: WebCfg = field(default_factory=WebCfg)


def load_config(path: Path | None = None) -> Config:
    """Lit `path`, sinon la variable d'environnement NARRATIONBOT_CONFIG, sinon config.toml à la racine."""
    path = path or Path(os.environ.get("NARRATIONBOT_CONFIG") or ROOT / "config.toml")
    raw = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    stories_dir = Path(raw.get("stories_dir", "stories"))
    if not stories_dir.is_absolute():
        stories_dir = ROOT / stories_dir
    # Une clé inconnue lève TypeError : les fautes de frappe dans config.toml sont signalées tout de suite.
    return Config(
        stories_dir=stories_dir,
        ollama=OllamaCfg(**raw.get("ollama", {})),
        narration=NarrationCfg(**raw.get("narration", {})),
        memory=MemoryCfg(**raw.get("memory", {})),
        comfyui=ComfyCfg(**raw.get("comfyui", {})),
        backup=BackupCfg(**raw.get("backup", {})),
        web=WebCfg(**raw.get("web", {})),
    )
