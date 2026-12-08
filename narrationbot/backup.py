"""Sauvegardes : copies SQLite horodatées + export lisible (Markdown/JSON) versionné avec git."""
from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from .bible import KIND_LABELS, TEMPLATES, Bible, render_markdown
from .store import Story, slugify


def sqlite_backup(story: Story, keep: int) -> Path:
    folder = story.dir / "backups"
    folder.mkdir(exist_ok=True)
    target = folder / f"story-{datetime.now():%Y%m%d-%H%M%S}.db"
    story.conn.execute("VACUUM INTO ?", (str(target),))
    for old in sorted(folder.glob("story-*.db"))[:-keep]:
        old.unlink()
    return target


def export(story: Story, bible: Bible) -> Path:
    """Écrit exports/ : bible.md + une fiche par entité, histoire.md, timeline.md, snapshot.json (branche courante)."""
    head = story.head
    out = story.dir / "exports"
    sheets_dir = out / "fiches"
    sheets_dir.mkdir(parents=True, exist_ok=True)
    settings = story.settings
    turns = story.path_turns(head)
    state = bible.state(head)
    stamp = f"*Export du {datetime.now():%d/%m/%Y %H:%M} — branche courante, tour {turns[-1]['depth'] if turns else 0}*"

    written = set()
    index = [f"# Bible — {settings['title']}", stamp, ""]
    for kind in TEMPLATES:
        entities = sorted((e for e in state.values() if e["kind"] == kind), key=lambda e: e["data"]["nom"])
        if not entities:
            continue
        index.append(f"## {KIND_LABELS[kind]}")
        for entity in entities:
            name = f"{kind}-{slugify(entity['data']['nom'])}-{entity['id']}.md"
            (sheets_dir / name).write_text(render_markdown(entity, bible.history(entity["id"], head)), encoding="utf-8")
            written.add(name)
            index.append(f"- [{entity['data']['nom']}](fiches/{name}) — {entity['data']['resume']}")
        index.append("")
    for stale in sheets_dir.glob("*.md"):
        if stale.name not in written:
            stale.unlink()
    (out / "bible.md").write_text("\n".join(index), encoding="utf-8")

    story_md = [f"# {settings['title']}", stamp, ""]
    for turn in turns:
        story_md.append(f"## Tour {turn['depth']}")
        if turn["mode"] == "passage":
            story_md += [turn["user_text"], ""]
        elif turn["user_text"]:
            story_md += [f"> *{turn['user_text']}*", ""]
        story_md += [turn["narrator_text"], ""]
    (out / "histoire.md").write_text("\n".join(story_md), encoding="utf-8")

    names = {e["id"]: e["data"]["nom"] for e in state.values()}
    events = story.events(head)
    timeline = [f"# Chronologie — {settings['title']}", stamp, ""]
    for ev in events:
        who = ", ".join(names.get(i, "?") for i in ev["entity_ids"])
        timeline.append(f"- **Tour {ev['depth']}** {'★' * ev['importance']} **{ev['title']}** — {ev['description']}" + (f" *({who})*" if who else ""))
    (out / "timeline.md").write_text("\n".join(timeline), encoding="utf-8")

    chronicle = story.summaries(3, head)
    snapshot = {
        "settings": settings,
        "head": head,
        "entities": list(state.values()),
        "events": events,
        "chronique": chronicle[-1]["content"] if chronicle else "",
        "proposals": bible.proposals(head),
    }
    (out / "snapshot.json").write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def git_commit(directory: Path, message: str) -> str:
    if shutil.which("git") is None:
        return "git absent"
    if not (directory / ".git").exists():
        subprocess.run(["git", "init", "-q"], cwd=directory, check=True)
        (directory / ".gitignore").write_text("story.db\nstory.db-wal\nstory.db-shm\nbackups/\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=directory, check=True)
    result = subprocess.run(
        ["git", "-c", "user.name=NarrationBot", "-c", "user.email=narrationbot@localhost", "commit", "-q", "-m", message],
        cwd=directory, capture_output=True, text=True,
    )
    return "commit créé" if result.returncode == 0 else (result.stdout + result.stderr).strip() or "rien à valider"
