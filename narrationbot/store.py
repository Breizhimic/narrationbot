"""Stockage SQLite d'une histoire.

Tout est rattaché à l'arbre des tours (`turns`) :
- revenir en arrière = déplacer la tête (`head`) sur un tour antérieur, rien n'est supprimé ;
- écrire depuis un tour antérieur crée une branche ;
- les faits de la bible, événements et résumés sont « vrais » seulement pour les branches
  qui contiennent le tour où ils ont été établis (requêtes filtrées par PATH_CTE).
"""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS turns (
    id            INTEGER PRIMARY KEY,
    parent_id     INTEGER REFERENCES turns(id),
    depth         INTEGER NOT NULL,
    mode          TEXT NOT NULL DEFAULT 'direction',  -- prologue | direction | passage
    user_text     TEXT NOT NULL DEFAULT '',
    narrator_text TEXT NOT NULL DEFAULT '',
    model         TEXT NOT NULL DEFAULT '',
    meta          TEXT NOT NULL DEFAULT '{}',
    processed     INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_turns_parent ON turns(parent_id);

CREATE TABLE IF NOT EXISTS entities (
    id              INTEGER PRIMARY KEY,
    kind            TEXT NOT NULL,
    created_turn_id INTEGER NOT NULL REFERENCES turns(id),
    created_at      TEXT NOT NULL
);

-- Journal des changements de fiches (event sourcing) : l'état d'une fiche à un tour donné
-- est le repli, dans l'ordre de profondeur, des changements acceptés situés sur le chemin.
CREATE TABLE IF NOT EXISTS entity_changes (
    id          INTEGER PRIMARY KEY,
    entity_id   INTEGER NOT NULL REFERENCES entities(id),
    turn_id     INTEGER NOT NULL REFERENCES turns(id),
    ops         TEXT NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    evidence    TEXT NOT NULL DEFAULT '',
    source      TEXT NOT NULL,   -- extraction | user | image | setup
    status      TEXT NOT NULL,   -- accepted | proposed | rejected
    created_at  TEXT NOT NULL,
    resolved_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_changes_entity ON entity_changes(entity_id);
CREATE INDEX IF NOT EXISTS idx_changes_turn ON entity_changes(turn_id);

CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY,
    turn_id     INTEGER NOT NULL REFERENCES turns(id),
    title       TEXT NOT NULL,
    description TEXT NOT NULL,
    importance  INTEGER NOT NULL DEFAULT 2,
    entity_ids  TEXT NOT NULL DEFAULT '[]',
    location_id INTEGER REFERENCES entities(id),
    arc_id      INTEGER REFERENCES entities(id),
    world_date  TEXT NOT NULL DEFAULT '',
    deleted     INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_turn ON events(turn_id);

-- level 1 = scène, 2 = chapitre, 3 = chronique (synopsis roulant de toute l'histoire)
CREATE TABLE IF NOT EXISTS summaries (
    id            INTEGER PRIMARY KEY,
    level         INTEGER NOT NULL,
    start_turn_id INTEGER NOT NULL REFERENCES turns(id),
    end_turn_id   INTEGER NOT NULL REFERENCES turns(id),
    content       TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS embeddings (
    owner_type TEXT NOT NULL,   -- event | summary
    owner_id   INTEGER NOT NULL,
    model      TEXT NOT NULL,
    vector     BLOB NOT NULL,
    PRIMARY KEY (owner_type, owner_id)
);

CREATE TABLE IF NOT EXISTS images (
    id         INTEGER PRIMARY KEY,
    turn_id    INTEGER REFERENCES turns(id),
    kind       TEXT NOT NULL,   -- scene | portrait | lieu
    entity_ids TEXT NOT NULL DEFAULT '[]',
    prompt     TEXT NOT NULL,
    negative   TEXT NOT NULL,
    seed       INTEGER NOT NULL,
    width      INTEGER NOT NULL,
    height     INTEGER NOT NULL,
    checkpoint TEXT NOT NULL,
    filename   TEXT NOT NULL,
    caption    TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id           INTEGER PRIMARY KEY,
    started_at   TEXT NOT NULL,
    head_turn_id INTEGER,
    recap        TEXT NOT NULL DEFAULT ''
);
"""

# Ancêtres (inclus) du tour :head. À préfixer aux requêtes puis filtrer avec `IN (SELECT id FROM path)`.
PATH_CTE = """
WITH RECURSIVE path(id) AS (
    SELECT :head
    UNION ALL
    SELECT t.parent_id FROM turns t JOIN path p ON t.id = p.id WHERE t.parent_id IS NOT NULL
)
"""

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()[:60] or "histoire"


def _turn(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    turn = dict(row)
    turn["meta"] = json.loads(turn["meta"])
    return turn


class Story:
    def __init__(self, directory: Path):
        self.dir = Path(directory)
        self.slug = self.dir.name
        self.images_dir = self.dir / "images"
        self.images_dir.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.dir / "story.db", check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    @classmethod
    def create(cls, stories_dir: Path, settings: dict[str, Any]) -> Story:
        base = slugify(settings.get("title", ""))
        slug, i = base, 2
        while (stories_dir / slug).exists():
            slug, i = f"{base}-{i}", i + 1
        story = cls(stories_dir / slug)
        story.set_meta("settings", settings)
        story.set_meta("created_at", now())
        return story

    def close(self) -> None:
        self.conn.close()

    # ------------------------------------------------------------------ meta
    def get_meta(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_meta(self, key: str, value: Any) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value, ensure_ascii=False)),
            )

    @property
    def settings(self) -> dict[str, Any]:
        from .prompts import DEFAULT_SETTINGS

        return {**DEFAULT_SETTINGS, **self.get_meta("settings", {})}

    def update_settings(self, changes: dict[str, Any]) -> dict[str, Any]:
        from .prompts import DEFAULT_SETTINGS

        current = self.get_meta("settings", {})
        current.update({k: v for k, v in changes.items() if k in DEFAULT_SETTINGS})
        self.set_meta("settings", current)
        return self.settings

    @property
    def head(self) -> int | None:
        return self.get_meta("head")

    def set_head(self, turn_id: int) -> None:
        if self.get_turn(turn_id) is None:
            raise KeyError(f"tour inconnu : {turn_id}")
        self.set_meta("head", turn_id)

    @property
    def revision(self) -> int:
        """Compteur incrémenté à chaque écriture dans la bible (clé de cache)."""
        return self.get_meta("revision", 0)

    def bump_revision(self) -> None:
        self.set_meta("revision", self.revision + 1)

    @property
    def chars_per_token(self) -> float:
        return self.get_meta("chars_per_token", 3.2)

    def calibrate_tokens(self, prompt_chars: int, prompt_tokens: int) -> None:
        """Moyenne glissante du ratio caractères/token mesuré par Ollama."""
        if prompt_tokens < 200:
            return
        ratio = min(max(prompt_chars / prompt_tokens, 2.0), 5.0)
        self.set_meta("chars_per_token", round(0.7 * self.chars_per_token + 0.3 * ratio, 3))

    # ----------------------------------------------------------------- tours
    def add_turn(
        self,
        parent_id: int | None,
        mode: str,
        user_text: str,
        narrator_text: str,
        model: str = "",
        meta: dict | None = None,
        move_head: bool = True,
    ) -> int:
        depth = 0
        if parent_id is not None:
            parent = self.get_turn(parent_id)
            if parent is None:
                raise KeyError(f"tour parent inconnu : {parent_id}")
            depth = parent["depth"] + 1
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO turns(parent_id, depth, mode, user_text, narrator_text, model, meta, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (parent_id, depth, mode, user_text, narrator_text, model, json.dumps(meta or {}, ensure_ascii=False), now()),
            )
        if move_head:
            self.set_head(cur.lastrowid)
        return cur.lastrowid

    def get_turn(self, turn_id: int) -> dict | None:
        return _turn(self.conn.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone())

    def update_turn_meta(self, turn_id: int, changes: dict) -> None:
        turn = self.get_turn(turn_id)
        if turn is None:
            return
        meta = {**turn["meta"], **changes}
        with self.conn:
            self.conn.execute("UPDATE turns SET meta = ? WHERE id = ?", (json.dumps(meta, ensure_ascii=False), turn_id))

    def mark_processed(self, turn_id: int) -> None:
        with self.conn:
            self.conn.execute("UPDATE turns SET processed = 1 WHERE id = ?", (turn_id,))

    def path_turns(self, head: int | None = None, last: int | None = None) -> list[dict]:
        """Tours de la racine jusqu'à `head` (ou les `last` derniers), dans l'ordre du récit."""
        head = self.head if head is None else head
        if head is None:
            return []
        sql = PATH_CTE + "SELECT t.* FROM turns t JOIN path p ON p.id = t.id ORDER BY t.depth DESC"
        params: dict[str, Any] = {"head": head}
        if last is not None:
            sql += " LIMIT :last"
            params["last"] = last
        return [_turn(r) for r in reversed(self.conn.execute(sql, params).fetchall())]

    def children(self, turn_id: int | None) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM turns WHERE parent_id IS ? ORDER BY id", (turn_id,)).fetchall()
        return [_turn(r) for r in rows]

    def tree(self) -> list[dict]:
        rows = self.conn.execute(
            """SELECT t.id, t.parent_id, t.depth, t.mode, t.created_at,
                      substr(t.user_text, 1, 140) AS user_excerpt,
                      substr(t.narrator_text, -220) AS narrator_tail,
                      (SELECT COUNT(*) FROM turns c WHERE c.parent_id = t.id) AS n_children
               FROM turns t ORDER BY t.id"""
        ).fetchall()
        return [dict(r) for r in rows]

    def last_activity(self) -> datetime | None:
        row = self.conn.execute("SELECT MAX(created_at) AS last FROM turns").fetchone()
        return datetime.fromisoformat(row["last"]) if row and row["last"] else None

    # ------------------------------------------------------------ événements
    def add_event(
        self,
        turn_id: int,
        title: str,
        description: str,
        importance: int,
        entity_ids: list[int],
        location_id: int | None = None,
        arc_id: int | None = None,
        world_date: str = "",
    ) -> int:
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO events(turn_id, title, description, importance, entity_ids, location_id, arc_id, world_date, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (turn_id, title, description, importance, json.dumps(entity_ids), location_id, arc_id, world_date, now()),
            )
        return cur.lastrowid

    def events(self, head: int | None = None, entity_id: int | None = None, min_importance: int = 1) -> list[dict]:
        head = self.head if head is None else head
        if head is None:
            return []
        rows = self.conn.execute(
            PATH_CTE
            + """SELECT e.*, t.depth FROM events e JOIN turns t ON t.id = e.turn_id
                 WHERE e.turn_id IN (SELECT id FROM path) AND e.deleted = 0 AND e.importance >= :mi
                 ORDER BY t.depth, e.id""",
            {"head": head, "mi": min_importance},
        ).fetchall()
        out = []
        for r in rows:
            ev = dict(r)
            ev["entity_ids"] = json.loads(ev["entity_ids"])
            if entity_id is None or entity_id in ev["entity_ids"] or entity_id in (ev["location_id"], ev["arc_id"]):
                out.append(ev)
        return out

    def delete_event(self, event_id: int) -> None:
        with self.conn:
            self.conn.execute("UPDATE events SET deleted = 1 WHERE id = ?", (event_id,))

    # -------------------------------------------------------------- résumés
    def add_summary(self, level: int, start_turn_id: int, end_turn_id: int, content: str) -> int:
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO summaries(level, start_turn_id, end_turn_id, content, created_at) VALUES (?, ?, ?, ?, ?)",
                (level, start_turn_id, end_turn_id, content, now()),
            )
        return cur.lastrowid

    def summaries(self, level: int, head: int | None = None) -> list[dict]:
        """Résumés valides pour la branche : leur dernier tour couvert est un ancêtre de `head`."""
        head = self.head if head is None else head
        if head is None:
            return []
        rows = self.conn.execute(
            PATH_CTE
            + """SELECT s.*, ts.depth AS start_depth, te.depth AS end_depth
                 FROM summaries s
                 JOIN turns ts ON ts.id = s.start_turn_id
                 JOIN turns te ON te.id = s.end_turn_id
                 WHERE s.level = :level AND s.end_turn_id IN (SELECT id FROM path)
                 ORDER BY te.depth, s.id""",
            {"head": head, "level": level},
        ).fetchall()
        return [dict(r) for r in rows]

    # ----------------------------------------------------------- embeddings
    def missing_embeddings(self) -> list[tuple[str, int, str]]:
        rows = self.conn.execute(
            """SELECT 'event' AS t, e.id, e.title || ' — ' || e.description AS text FROM events e
               LEFT JOIN embeddings m ON m.owner_type = 'event' AND m.owner_id = e.id
               WHERE m.owner_id IS NULL AND e.deleted = 0
               UNION ALL
               SELECT 'summary', s.id, s.content FROM summaries s
               LEFT JOIN embeddings m ON m.owner_type = 'summary' AND m.owner_id = s.id
               WHERE m.owner_id IS NULL AND s.level IN (1, 2)"""
        ).fetchall()
        return [(r[0], r[1], r[2]) for r in rows]

    def set_embedding(self, owner_type: str, owner_id: int, model: str, vector: list[float]) -> None:
        blob = np.asarray(vector, dtype=np.float32).tobytes()
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO embeddings(owner_type, owner_id, model, vector) VALUES (?, ?, ?, ?)",
                (owner_type, owner_id, model, blob),
            )

    def get_embeddings(self, owner_type: str, ids: list[int]) -> dict[int, np.ndarray]:
        if not ids:
            return {}
        marks = ",".join("?" * len(ids))
        rows = self.conn.execute(
            f"SELECT owner_id, vector FROM embeddings WHERE owner_type = ? AND owner_id IN ({marks})",
            (owner_type, *ids),
        ).fetchall()
        return {r["owner_id"]: np.frombuffer(r["vector"], dtype=np.float32) for r in rows}

    # --------------------------------------------------------------- images
    def add_image(self, **fields: Any) -> int:
        fields = {**fields, "entity_ids": json.dumps(fields.get("entity_ids", [])), "created_at": now()}
        cols = ", ".join(fields)
        with self.conn:
            cur = self.conn.execute(
                f"INSERT INTO images({cols}) VALUES ({', '.join('?' * len(fields))})", tuple(fields.values())
            )
        return cur.lastrowid

    def get_image(self, image_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
        return {**dict(row), "entity_ids": json.loads(row["entity_ids"])} if row else None

    def images(self, turn_ids: list[int] | None = None, entity_id: int | None = None) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM images ORDER BY id").fetchall()
        out = []
        for r in rows:
            img = {**dict(r), "entity_ids": json.loads(r["entity_ids"])}
            if turn_ids is not None and img["turn_id"] not in turn_ids:
                continue
            if entity_id is not None and entity_id not in img["entity_ids"]:
                continue
            out.append(img)
        return out

    # ------------------------------------------------------------- sessions
    def add_session(self, head: int | None, recap: str) -> int:
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO sessions(started_at, head_turn_id, recap) VALUES (?, ?, ?)", (now(), head, recap)
            )
        return cur.lastrowid
