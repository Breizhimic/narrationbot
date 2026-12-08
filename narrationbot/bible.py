"""Bible narrative : fiches personnages / lieux / factions / objets / arcs / lore.

Une fiche n'est jamais écrasée : chaque modification est une liste d'opérations
(`init`, `set`, `add`, `remove`, `relation`) attachée à un tour. L'état courant est
recalculé en rejouant les changements acceptés du chemin racine → tête. Conséquences :
- revenir en arrière restaure automatiquement la bible de ce moment-là ;
- une proposition acceptée tard s'insère à sa place chronologique ;
- l'historique d'évolution d'un personnage est gratuit.
"""
from __future__ import annotations

import copy
import json
import random
import re
import unicodedata
from typing import Any

from .store import PATH_CTE, Story, now

VISUEL = {"tags": "", "seed": 0}

TEMPLATES: dict[str, dict[str, Any]] = {
    "personnage": {
        "nom": "", "alias": [], "role": "secondaire", "statut": "vivant", "resume": "",
        "apparence": "", "visuel": VISUEL,
        "traits": [], "valeurs": [], "peurs": [], "desirs": [], "voix": "",
        "relations": [],
        "etat": "", "lieu_actuel": "", "secrets": [], "notes": "",
    },
    "lieu": {
        "nom": "", "alias": [], "type": "", "region": "", "resume": "", "description": "",
        "atmosphere": "", "visuel": VISUEL, "etat": "", "occupants": [], "secrets": [], "notes": "",
    },
    "faction": {
        "nom": "", "alias": [], "resume": "", "objectifs": [], "chef": "", "membres": [],
        "relations": [], "etat": "", "secrets": [], "notes": "",
    },
    "objet": {
        "nom": "", "alias": [], "resume": "", "description": "", "proprietaire": "",
        "proprietes": [], "visuel": VISUEL, "etat": "", "secrets": [], "notes": "",
    },
    "arc": {
        "nom": "", "alias": [], "statut": "ouvert", "importance": 3, "resume": "", "enjeux": "",
        "personnages": [], "fils_ouverts": [], "resolution": "", "notes": "",
    },
    "lore": {"nom": "", "alias": [], "resume": "", "contenu": "", "certitude": "canon", "notes": ""},
}

ENUMS: dict[tuple[str, str], list[str]] = {
    ("personnage", "role"): ["protagoniste", "principal", "secondaire", "figurant"],
    ("personnage", "statut"): ["vivant", "mort", "disparu", "inconnu"],
    ("arc", "statut"): ["ouvert", "resolu", "abandonne"],
    ("lore", "certitude"): ["canon", "rumeur", "legende"],
}

KIND_LABELS = {
    "personnage": "Personnage", "lieu": "Lieu", "faction": "Faction",
    "objet": "Objet", "arc": "Arc narratif", "lore": "Lore",
}

FIELD_LABELS = {
    "nom": "Nom", "alias": "Alias", "role": "Rôle", "statut": "Statut", "resume": "Résumé",
    "apparence": "Apparence", "visuel": "Visuel (prompt image)", "traits": "Traits", "valeurs": "Valeurs",
    "peurs": "Peurs", "desirs": "Désirs", "voix": "Voix", "relations": "Relations", "etat": "État actuel",
    "lieu_actuel": "Lieu actuel", "secrets": "Secrets", "notes": "Notes", "type": "Type", "region": "Région",
    "description": "Description", "atmosphere": "Atmosphère", "occupants": "Occupants", "objectifs": "Objectifs",
    "chef": "Chef", "membres": "Membres", "proprietaire": "Propriétaire", "proprietes": "Propriétés",
    "importance": "Importance", "enjeux": "Enjeux", "personnages": "Personnages impliqués",
    "fils_ouverts": "Fils ouverts", "resolution": "Résolution", "contenu": "Contenu", "certitude": "Certitude",
}

FIRST_NAME_STOPWORDS = {"pere", "mere", "frere", "soeur", "dame", "sire", "maitre", "capitaine", "seigneur", "messire", "saint", "sainte"}


def norm(text: Any) -> str:
    text = unicodedata.normalize("NFKD", str(text or ""))
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    text = text.replace("œ", "oe").replace("æ", "ae")
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s'-]", " ", text)).strip()


def new_seed() -> int:
    return random.randint(1, 2**31 - 1)


# ----------------------------------------------------------------- opérations
def _coerce(kind: str, key: str, template_value: Any, value: Any) -> tuple[bool, Any]:
    """Convertit `value` au type du champ du modèle. Renvoie (valide, valeur)."""
    if isinstance(template_value, bool):
        return True, bool(value)
    if isinstance(template_value, int):
        try:
            number = int(value)
        except (TypeError, ValueError):
            return False, template_value
        return True, min(max(number, 1), 5) if key == "importance" else number
    if isinstance(template_value, list):
        if isinstance(value, str):
            value = [v for v in re.split(r"[\n;]", value)]
        if not isinstance(value, list):
            return False, template_value
        return True, [str(v).strip() for v in value if str(v).strip()]
    text = "" if value is None else str(value).strip()
    allowed = ENUMS.get((kind, key))
    if allowed and text:
        match = next((a for a in allowed if norm(a) == norm(text)), None)
        return (match is not None), (match or template_value)
    return True, text


def _relation(raw: dict) -> dict | None:
    target = str(raw.get("cible") or "").strip()
    if not target:
        return None
    try:
        attitude = min(max(int(raw.get("attitude") or 0), -3), 3)
    except (TypeError, ValueError):
        attitude = 0
    return {"cible": target, "nature": str(raw.get("nature") or "").strip(), "attitude": attitude, "note": str(raw.get("note") or "").strip()}


def merge_defaults(kind: str, data: dict | None) -> dict:
    out = copy.deepcopy(TEMPLATES[kind])
    for key, value in (data or {}).items():
        if key not in out:
            continue
        if key == "relations":
            out[key] = [r for r in (_relation(x) for x in value if isinstance(x, dict)) if r] if isinstance(value, list) else []
        elif isinstance(out[key], dict):
            if isinstance(value, dict):
                for sub, default in out[key].items():
                    if sub in value:
                        ok, coerced = _coerce(kind, sub, default, value[sub])
                        if ok:
                            out[key][sub] = coerced
        else:
            ok, coerced = _coerce(kind, key, out[key], value)
            if ok:
                out[key] = coerced
    return out


def apply_ops(kind: str, data: dict | None, ops: list[dict]) -> tuple[dict | None, list[str]]:
    """Applique des opérations à une fiche. Ne modifie pas `data`. Renvoie (nouvelle fiche, erreurs)."""
    template = TEMPLATES[kind]
    out = copy.deepcopy(data) if data is not None else None
    errors: list[str] = []
    for op in ops:
        name = op.get("op")
        if name == "init":
            out = merge_defaults(kind, op.get("valeur"))
            continue
        if out is None:
            errors.append("fiche non initialisée")
            continue
        field = str(op.get("champ") or "").strip()
        if name == "set":
            key, _, sub = field.partition(".")
            default = template.get(key)
            if isinstance(default, dict) and sub in default:
                ok, value = _coerce(kind, sub, default[sub], op.get("valeur"))
                target = out.setdefault(key, copy.deepcopy(default))
            elif default is not None and not isinstance(default, (list, dict)) and not sub:
                ok, value = _coerce(kind, key, default, op.get("valeur"))
                target = out
                sub = key
            else:
                errors.append(f"champ scalaire inconnu : {field}")
                continue
            if not ok:
                errors.append(f"valeur invalide pour {field} : {op.get('valeur')!r}")
                continue
            target[sub] = value
        elif name in ("add", "remove"):
            value = str(op.get("valeur") or "").strip()
            if field == "relations" or not isinstance(template.get(field), list) or not value:
                errors.append(f"{name} impossible sur {field!r}")
                continue
            items = out.setdefault(field, [])
            exists = any(norm(v) == norm(value) for v in items)
            if name == "add" and not exists:
                items.append(value)
            elif name == "remove":
                out[field] = [v for v in items if norm(v) != norm(value)]
        elif name == "relation":
            relation = _relation(op)
            if "relations" not in template or relation is None:
                errors.append("relation impossible")
                continue
            relations = out.setdefault("relations", [])
            current = next((r for r in relations if norm(r["cible"]) == norm(relation["cible"])), None)
            if op.get("supprimer"):
                out["relations"] = [r for r in relations if r is not current]
            elif current is None:
                relations.append(relation)
            else:
                current["attitude"] = relation["attitude"] if op.get("attitude") not in (None, "") else current["attitude"]
                current["nature"] = relation["nature"] or current["nature"]
                current["note"] = relation["note"] or current["note"]
        else:
            errors.append(f"opération inconnue : {name}")
    return out, errors


def diff_ops(kind: str, old: dict, new: dict) -> list[dict]:
    """Opérations minimales pour passer de `old` à `new` (édition manuelle dans l'interface)."""
    new = merge_defaults(kind, new)
    ops: list[dict] = []
    for key, default in TEMPLATES[kind].items():
        before, after = old.get(key, default), new.get(key, default)
        if before == after:
            continue
        if key == "relations":
            old_by = {norm(r["cible"]): r for r in before}
            new_by = {norm(r["cible"]): r for r in after}
            ops += [{"op": "relation", **r, "attitude": r["attitude"]} for k, r in new_by.items() if old_by.get(k) != r]
            ops += [{"op": "relation", "cible": r["cible"], "supprimer": True} for k, r in old_by.items() if k not in new_by]
        elif isinstance(default, list):
            before_n, after_n = {norm(v) for v in before}, {norm(v) for v in after}
            ops += [{"op": "add", "champ": key, "valeur": v} for v in after if norm(v) not in before_n]
            ops += [{"op": "remove", "champ": key, "valeur": v} for v in before if norm(v) not in after_n]
        elif isinstance(default, dict):
            ops += [{"op": "set", "champ": f"{key}.{sub}", "valeur": after.get(sub)} for sub in default if before.get(sub) != after.get(sub)]
        else:
            ops.append({"op": "set", "champ": key, "valeur": after})
    return ops


def describe_op(op: dict) -> str:
    name = op.get("op")
    label = FIELD_LABELS.get(str(op.get("champ", "")).split(".")[0], op.get("champ", ""))
    if name == "init":
        return "Création de la fiche"
    if name == "set":
        return f"{label} → « {op.get('valeur')} »"
    if name == "add":
        return f"+ {label} : {op.get('valeur')}"
    if name == "remove":
        return f"− {label} : {op.get('valeur')}"
    if name == "relation":
        if op.get("supprimer"):
            return f"Relation avec {op.get('cible')} supprimée"
        parts = [f"Relation avec {op.get('cible')}"]
        if op.get("nature"):
            parts.append(f"« {op['nature']} »")
        if op.get("attitude") not in (None, ""):
            parts.append(f"attitude {int(op['attitude']):+d}")
        text = ", ".join(parts)
        return f"{text} — {op['note']}" if op.get("note") else text
    return json.dumps(op, ensure_ascii=False)


# ------------------------------------------------------------------ recherche
def entity_names(entity: dict) -> list[str]:
    data = entity["data"]
    return [n for n in [data.get("nom", ""), *data.get("alias", [])] if n]


def find_entity(state: dict[int, dict], name: str, kind: str | None = None) -> dict | None:
    key = norm(name)
    if not key:
        return None
    pool = [e for e in state.values() if kind is None or e["kind"] == kind]
    for entity in pool:
        if any(norm(n) == key for n in entity_names(entity)):
            return entity
    # « Aldric » pour « Aldric de Vaelmont » : accepté seulement si non ambigu.
    partial = [
        e for e in pool
        if e["kind"] == "personnage" and norm(e["data"].get("nom", "")).split(" ")[0] == key and len(key) >= 4
    ]
    return partial[0] if len(partial) == 1 else None


# ------------------------------------------------------------------- rendu
def _attitude(value: int) -> str:
    if value > 0:
        return "▲" * value + f" (+{value})"
    if value < 0:
        return "▼" * -value + f" ({value})"
    return "= (0)"


def render_markdown(entity: dict, history: list[dict] | None = None) -> str:
    """Fiche lisible (export Markdown, versionnée dans git)."""
    kind, d = entity["kind"], entity["data"]
    title = d.get("nom") or "(sans nom)"
    if d.get("alias"):
        title += " « " + " », « ".join(d["alias"]) + " »"
    subtitle = [KIND_LABELS[kind]] + [str(d[k]) for k in ("role", "statut", "type", "certitude") if d.get(k)]
    lines = [f"# {title}", f"*{' — '.join(subtitle)}*", ""]
    if d.get("resume"):
        lines += [f"> {d['resume']}", ""]
    skip = {"nom", "alias", "role", "statut", "type", "certitude", "resume", "relations", "visuel"}
    for key, default in TEMPLATES[kind].items():
        if key in skip or not d.get(key):
            continue
        value = d[key]
        if isinstance(default, list):
            lines += [f"## {FIELD_LABELS.get(key, key)}", *[f"- {v}" for v in value], ""]
        else:
            lines += [f"## {FIELD_LABELS.get(key, key)}", str(value), ""]
    if d.get("visuel", {}).get("tags"):
        lines += ["## Visuel (prompt image)", f"`{d['visuel']['tags']}` — seed {d['visuel'].get('seed', 0)}", ""]
    if d.get("relations"):
        lines += ["## Relations", "| Avec | Nature | Attitude | Note |", "|---|---|---|---|"]
        lines += [f"| {r['cible']} | {r['nature']} | {_attitude(r['attitude'])} | {r['note']} |" for r in d["relations"]]
        lines.append("")
    if history:
        lines.append("## Évolution")
        for change in history:
            if change["status"] != "accepted":
                continue
            ops = "; ".join(describe_op(o) for o in change["ops"])
            note = f" — {change['note']}" if change["note"] else ""
            lines.append(f"- **Tour {change['depth']}** ({change['source']}) : {ops}{note}")
        lines.append("")
    return "\n".join(lines)


def render_compact(entity: dict, with_secrets: bool = True) -> str:
    """Une ligne dense pour le prompt du LLM."""
    kind, d = entity["kind"], entity["data"]
    head = f"[{KIND_LABELS[kind]}] {d.get('nom')}"
    if d.get("alias"):
        head += f" (alias : {', '.join(d['alias'])})"
    tags = [d[k] for k in ("role", "statut", "type", "certitude") if d.get(k)]
    if kind == "arc":
        tags.append(f"importance {d.get('importance')}")
    if tags:
        head += f" — {', '.join(str(t) for t in tags)}"
    parts = [head]
    if d.get("resume"):
        parts.append(d["resume"])
    for key in ("apparence", "traits", "valeurs", "peurs", "desirs", "voix", "etat", "lieu_actuel", "description",
                "atmosphere", "occupants", "objectifs", "chef", "membres", "proprietaire", "proprietes", "enjeux",
                "personnages", "fils_ouverts", "resolution", "contenu"):
        value = d.get(key)
        if value:
            parts.append(f"{FIELD_LABELS[key]} : {', '.join(value) if isinstance(value, list) else value}")
    if d.get("relations"):
        rels = "; ".join(
            f"{r['cible']} ({r['nature'] or 'lien'}, {r['attitude']:+d}{' : ' + r['note'] if r['note'] else ''})"
            for r in d["relations"]
        )
        parts.append(f"Relations : {rels}")
    if with_secrets and d.get("secrets"):
        parts.append(f"Secrets (à ne révéler que si la scène le justifie) : {', '.join(d['secrets'])}")
    return ". ".join(p.rstrip(". ") for p in parts) + "."


# ------------------------------------------------------------------- dépôt
class Bible:
    def __init__(self, story: Story):
        self.story = story
        self._cache: tuple[tuple[int, int], dict[int, dict]] | None = None

    def state(self, head: int | None = None) -> dict[int, dict]:
        """État de toutes les fiches à `head`. Résultat mis en cache : ne pas le modifier."""
        head = self.story.head if head is None else head
        if head is None:
            return {}
        key = (head, self.story.revision)
        if self._cache and self._cache[0] == key:
            return self._cache[1]
        rows = self.story.conn.execute(
            PATH_CTE
            + """SELECT c.entity_id, c.ops, e.kind, t.depth
                 FROM entity_changes c
                 JOIN entities e ON e.id = c.entity_id
                 JOIN turns t ON t.id = c.turn_id
                 WHERE c.status = 'accepted' AND c.turn_id IN (SELECT id FROM path)
                 ORDER BY t.depth, c.id""",
            {"head": head},
        ).fetchall()
        result: dict[int, dict] = {}
        for row in rows:
            current = result.get(row["entity_id"])
            data, _ = apply_ops(row["kind"], current["data"] if current else None, json.loads(row["ops"]))
            if data is None:
                continue
            if current is None:
                result[row["entity_id"]] = {"id": row["entity_id"], "kind": row["kind"], "data": data,
                                            "created_depth": row["depth"], "updated_depth": row["depth"]}
            else:
                current["data"], current["updated_depth"] = data, row["depth"]
        self._cache = (key, result)
        return result

    def get(self, entity_id: int, head: int | None = None) -> dict | None:
        entity = self.state(head).get(entity_id)
        return copy.deepcopy(entity) if entity else None

    def find(self, name: str, kind: str | None = None, head: int | None = None) -> dict | None:
        return find_entity(self.state(head), name, kind)

    def create(self, kind: str, data: dict, turn_id: int, source: str, status: str = "accepted", note: str = "") -> int:
        if kind not in TEMPLATES:
            raise ValueError(f"type d'entité inconnu : {kind}")
        payload = merge_defaults(kind, data)
        if "visuel" in payload and not payload["visuel"]["seed"]:
            payload["visuel"]["seed"] = new_seed()
        with self.story.conn:
            cur = self.story.conn.execute(
                "INSERT INTO entities(kind, created_turn_id, created_at) VALUES (?, ?, ?)", (kind, turn_id, now())
            )
        self.change(cur.lastrowid, [{"op": "init", "valeur": payload}], turn_id, source, status, note or "Création")
        return cur.lastrowid

    def change(self, entity_id: int, ops: list[dict], turn_id: int, source: str, status: str,
               note: str = "", evidence: str = "") -> int | None:
        if not ops:
            return None
        with self.story.conn:
            cur = self.story.conn.execute(
                "INSERT INTO entity_changes(entity_id, turn_id, ops, note, evidence, source, status, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (entity_id, turn_id, json.dumps(ops, ensure_ascii=False), note, evidence, source, status, now()),
            )
        self.story.bump_revision()
        return cur.lastrowid

    def _changes(self, where: str, params: dict) -> list[dict]:
        rows = self.story.conn.execute(
            PATH_CTE
            + f"""SELECT c.*, e.kind, t.depth FROM entity_changes c
                  JOIN entities e ON e.id = c.entity_id JOIN turns t ON t.id = c.turn_id
                  WHERE c.turn_id IN (SELECT id FROM path) AND {where}
                  ORDER BY t.depth, c.id""",
            params,
        ).fetchall()
        out = []
        for row in rows:
            change = dict(row)
            change["ops"] = json.loads(change["ops"])
            change["descriptions"] = [describe_op(o) for o in change["ops"]]
            out.append(change)
        return out

    def proposals(self, head: int | None = None) -> list[dict]:
        head = self.story.head if head is None else head
        if head is None:
            return []
        state = self.state(head)
        proposals = self._changes("c.status = 'proposed'", {"head": head})
        for p in proposals:
            entity = state.get(p["entity_id"])
            init = next((o for o in p["ops"] if o.get("op") == "init"), None)
            p["entity_name"] = entity["data"]["nom"] if entity else (init or {}).get("valeur", {}).get("nom", "?")
        return proposals

    def resolve(self, change_id: int, accept: bool, ops: list[dict] | None = None) -> None:
        row = self.story.conn.execute("SELECT status FROM entity_changes WHERE id = ?", (change_id,)).fetchone()
        if row is None or row["status"] != "proposed":
            raise ValueError("proposition introuvable ou déjà traitée")
        with self.story.conn:
            if ops is not None:
                self.story.conn.execute("UPDATE entity_changes SET ops = ? WHERE id = ?", (json.dumps(ops, ensure_ascii=False), change_id))
            self.story.conn.execute(
                "UPDATE entity_changes SET status = ?, resolved_at = ? WHERE id = ?",
                ("accepted" if accept else "rejected", now(), change_id),
            )
        self.story.bump_revision()

    def history(self, entity_id: int, head: int | None = None) -> list[dict]:
        head = self.story.head if head is None else head
        if head is None:
            return []
        return self._changes("c.entity_id = :eid", {"head": head, "eid": entity_id})

    def discard_entity(self, entity_id: int) -> None:
        """Retire une entité créée à tort (tous ses changements passent en « rejected »)."""
        with self.story.conn:
            self.story.conn.execute(
                "UPDATE entity_changes SET status = 'rejected', resolved_at = ? WHERE entity_id = ? AND status != 'rejected'",
                (now(), entity_id),
            )
        self.story.bump_revision()
