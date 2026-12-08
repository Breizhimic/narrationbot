"""Comparatif de modèles narrateurs sur un contexte réel (mémoire injectée) de l'histoire d'exemple.

    .venv\\Scripts\\python.exe scripts\\bench_models.py [slug] [modèle ...]

Pour chaque modèle : même prompt que le narrateur pour le dernier tour, puis la même extraction JSON.
N'écrit rien dans l'histoire. Produit docs/bench_modeles.md.
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from narrationbot.config import load_config  # noqa: E402
from narrationbot.engine import Engine, clean_narration  # noqa: E402
from narrationbot.prompts import EXTRACTION_SCHEMA, EXTRACTION_SYSTEM, turn_as_user_message  # noqa: E402

DEFAULT_MODELS = ["qwen3:14b", "gemma3:12b"]


async def main() -> None:
    cfg = load_config()
    engine = Engine(cfg)
    slugs = [s["slug"] for s in engine.list_stories() if s["slug"].startswith("exemple")]
    slug = sys.argv[1] if len(sys.argv) > 1 and not ":" in sys.argv[1] else (slugs[0] if slugs else None)
    models = [a for a in sys.argv[1:] if ":" in a] or DEFAULT_MODELS
    if slug is None:
        raise SystemExit("lance d'abord scripts/demo_session.py")
    rt = engine.runtime(slug)
    turns = rt.story.path_turns()
    target = turns[-1]
    pack = await rt.context.build(target["user_text"], target["mode"], target["parent_id"])
    passage = turn_as_user_message(target) + "\n\n" + target["narrator_text"]
    options = {"temperature": cfg.narration.temperature, "top_p": cfg.narration.top_p,
               "repeat_penalty": cfg.narration.repeat_penalty, "num_predict": cfg.narration.num_predict}

    rows, texts = [], []
    for model in models:
        await engine.ollama.unload_gpu_models()
        started = time.perf_counter()
        first_token, pieces, stats = None, [], {}
        async for event in engine.ollama.chat_stream(model, pack.messages, options):
            if "token" in event:
                first_token = first_token or time.perf_counter() - started
                pieces.append(event["token"])
            else:
                stats = event
        text = clean_narration("".join(pieces))
        speed = stats["eval_tokens"] / stats["eval_s"] if stats.get("eval_s") else 0

        started = time.perf_counter()
        try:
            data = await engine.ollama.chat_json(
                model, [{"role": "system", "content": EXTRACTION_SYSTEM}, {"role": "user", "content": passage}],
                EXTRACTION_SCHEMA, {"temperature": 0.2, "num_predict": 2000})
            extraction = (f"OK — {len(data['nouvelles_entites'])} entités, {len(data['evenements'])} événements, "
                          f"{len(data['changements'])} changements")
        except Exception as exc:  # noqa: BLE001
            extraction = f"échec : {exc}"
        extract_s = time.perf_counter() - started
        rows.append(f"| `{model}` | {first_token:.1f} s | {speed:.1f} | {len(text.split())} | {extract_s:.0f} s | {extraction} |")
        texts += [f"## `{model}`", "", "\n".join(f"> {line}" if line.strip() else ">" for line in text.splitlines()), ""]
        print(model, f"{speed:.1f} tok/s", extraction)

    doc = [
        "# Comparatif des modèles narrateurs",
        "",
        f"Histoire `{slug}`, tour {target['depth']}, même contexte ({pack.debug.get('tokens_estimated')} tokens estimés, mémoire incluse). "
        f"GPU RTX 4080 Laptop 12 Go, `num_ctx` {cfg.ollama.num_ctx}.",
        "",
        f"**Direction** : *{target['user_text']}*",
        "",
        "| Modèle | 1er token (chargement inclus) | tokens/s | mots | extraction JSON | résultat extraction |",
        "|---|---|---|---|---|---|",
        *rows,
        "",
        *texts,
    ]
    (ROOT / "docs" / "bench_modeles.md").write_text("\n".join(doc), encoding="utf-8")
    await engine.close()


if __name__ == "__main__":
    asyncio.run(main())
