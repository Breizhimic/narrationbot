"""Pipeline mémoire exécuté en arrière-plan après chaque tour.

1. Extraction structurée (JSON) : nouvelles entités, événements, évolutions proposées.
2. Politique d'acceptation : faits « mécaniques » appliqués, évolutions de caractère/relations proposées.
3. Embeddings des nouveaux événements/résumés (CPU).
4. Résumés progressifs : scènes → chapitres → chronique.
5. Sauvegarde périodique.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from .bible import ENUMS, TEMPLATES, apply_ops, find_entity, norm, render_compact
from .context import select_entities
from .prompts import (
    CHAPTER_SUMMARY_SYSTEM,
    CHRONICLE_SYSTEM,
    EXTRACTION_SCHEMA,
    EXTRACTION_SYSTEM,
    META_SYSTEM,
    RECAP_SYSTEM,
    SCENE_SUMMARY_SYSTEM,
    turn_as_user_message,
)

if TYPE_CHECKING:
    from .bible import Bible
    from .config import MemoryCfg
    from .engine import StoryRuntime
    from .store import Story

log = logging.getLogger("narrationbot.memory")

_OP_KEYS = ("op", "champ", "valeur", "cible", "nature", "attitude", "note")
# Listes de mots courts : « loyal, rancunier » = deux entrées. Les secrets et fils ouverts sont des phrases, on ne coupe pas.
SPLIT_FIELDS = {"alias", "traits", "valeurs", "peurs", "desirs", "occupants", "membres", "personnages"}
STATUTS = set(ENUMS[("personnage", "statut")])
PROPER_NOUN_KINDS = {"personnage", "lieu", "faction", "objet"}  # arcs et lore peuvent légitimement commencer en minuscule


# « Le jeune homme », « une servante » : désignation, pas nom propre. « Le Corbeau Pendu » reste accepté (majuscule).
DESIGNATION_RE = re.compile(r"^(?:(?:le|la|les|un|une|des|du|de la|ce|cet|cette|son|sa)\s+|l['’]\s*)([^\W\d_])", re.IGNORECASE)


def is_designation(name: str) -> bool:
    match = DESIGNATION_RE.match(name.strip())
    return bool(match) and match.group(1).islower()


def _split(values: list | str | None) -> list[str]:
    items = values if isinstance(values, list) else [values or ""]
    return [part.strip() for item in items for part in str(item).split(",") if part.strip()]


def _clean_ops(raw: dict) -> list[dict]:
    op = {k: raw[k] for k in _OP_KEYS if raw.get(k) not in (None, "")}
    if op.get("op") == "relation":
        return [op] if op.get("cible") else []
    if op.get("op") not in ("set", "add", "remove") or not op.get("champ") or "valeur" not in op:
        return []
    if op["op"] != "set" and op["champ"] in SPLIT_FIELDS:
        return [{**op, "valeur": value} for value in _split(op["valeur"])]
    return [op]


def apply_extraction(story: Story, bible: Bible, turn: dict, data: dict, cfg: MemoryCfg) -> dict:
    """Écrit le résultat d'extraction dans la mémoire. Séparé du LLM pour être testable."""
    turn_id, depth = turn["id"], turn["depth"]
    report: dict = {"entites": [], "evenements": [], "appliques": [], "propositions": [], "ignores": []}

    # 1. Nouvelles entités
    for item in data.get("nouvelles_entites") or []:
        kind, name = item.get("type"), (item.get("nom") or "").strip()
        if kind not in TEMPLATES or not name:
            continue
        if is_designation(name) or (kind in PROPER_NOUN_KINDS and name[0].islower()):
            report["ignores"].append(f"désignation sans nom propre : {name}")
            continue
        if bible.find(name, head=turn_id) or any(p["entity_name"] == name for p in bible.proposals(turn_id)):
            continue
        payload = {k: item[k] for k in ("nom", "resume", "apparence", "etat") if item.get(k)}
        if norm(payload.get("etat")) in STATUTS:  # « vivant » est un statut, pas un état
            payload.pop("etat")
        for key in ("alias", "traits"):
            if item.get(key):
                payload[key] = _split(item[key])
        if kind == "personnage":
            payload["role"] = item.get("role") or "secondaire"
            if item.get("lieu"):
                payload["lieu_actuel"] = item["lieu"]
        if kind in ("lieu", "objet") and item.get("apparence"):
            payload["description"] = item["apparence"]
        if item.get("visuel_tags") and "visuel" in TEMPLATES[kind]:
            payload["visuel"] = {"tags": item["visuel_tags"]}
        status = "accepted" if cfg.auto_accept_new_entities else "proposed"
        bible.create(kind, payload, turn_id, "extraction", status, note=f"Apparition au tour {depth}")
        report["entites"].append(f"{kind}:{name}")

    state = bible.state(turn_id)

    # Filet de sécurité : sans protagoniste après l'ouverture, les personnages cités par le co-auteur le deviennent.
    if turn["mode"] == "prologue" and not any(e["data"].get("role") == "protagoniste" for e in state.values()):
        cited = norm(turn["user_text"])
        for entity in [e for e in state.values() if e["kind"] == "personnage"]:
            first = norm(entity["data"]["nom"]).split(" ")[0]
            if first and re.search(rf"(?<!\w){re.escape(first)}(?!\w)", cited):
                bible.change(entity["id"], [{"op": "set", "champ": "role", "valeur": "protagoniste"}], turn_id,
                             "extraction", "accepted", "Présenté par le co-auteur dans l'ouverture")
                report["appliques"].append(entity["data"]["nom"])
        state = bible.state(turn_id)

    # 2. Événements
    for ev in data.get("evenements") or []:
        title, description = (ev.get("titre") or "").strip(), (ev.get("description") or "").strip()
        if not title:
            continue
        ids = [e["id"] for n in ev.get("entites") or [] if (e := find_entity(state, n))]
        location = find_entity(state, ev.get("lieu") or "", kind="lieu")
        arc = find_entity(state, ev.get("arc") or "", kind="arc")
        try:
            importance = min(max(int(ev.get("importance") or 2), 1), 5)
        except (TypeError, ValueError):
            importance = 2
        story.add_event(turn_id, title, description, importance, sorted(set(ids)),
                        location["id"] if location else None, arc["id"] if arc else None, ev.get("date_monde") or "")
        report["evenements"].append((importance, title))

    # 3. Évolutions : champs factuels appliqués, le reste proposé à l'auteur
    auto_fields = set(cfg.auto_accept_fields)
    for change in data.get("changements") or []:
        entity = find_entity(state, change.get("entite") or "")
        if entity is None:
            report["ignores"].append(f"entité inconnue : {change.get('entite')}")
            continue
        current = bible.get(entity["id"], turn_id)["data"]
        auto, proposed = [], []
        for op in [op for raw in change.get("ops") or [] for op in _clean_ops(raw)]:
            # Le résumé identitaire se corrige à la main ; l'archiviste y recopie sinon les derniers événements.
            # « etat = vivant » confond état et statut.
            if op["op"] == "set" and (op["champ"] == "resume" or (op["champ"] == "etat" and norm(op["valeur"]) in STATUTS)):
                report["ignores"].append(f"{entity['data']['nom']} : {op['champ']} non modifiable par l'extraction")
                continue
            if op["op"] == "set" and op["champ"] == "nom":
                other = find_entity(state, op["valeur"])
                if other and other["id"] != entity["id"]:  # renommer vers une fiche existante créerait un doublon
                    report["ignores"].append(f"renommage vers une fiche existante : {op['valeur']}")
                    continue
            if op["op"] == "relation":
                target = find_entity(state, op["cible"])
                if target and target["id"] == entity["id"]:
                    continue
                if target:
                    op["cible"] = target["data"]["nom"]
            after, errors = apply_ops(entity["kind"], current, [op])
            if errors or after == current:  # invalide ou sans effet
                report["ignores"].append(f"{entity['data']['nom']} : {op} {errors}")
                continue
            if op["op"] != "relation" and op.get("champ") in auto_fields:
                auto.append(op)
                current = after
            else:
                proposed.append(op)
                if op["op"] == "set" and op["champ"] == "nom":  # l'ancienne désignation reste reconnue dans le texte
                    proposed.append({"op": "add", "champ": "alias", "valeur": current["nom"]})
        note = (change.get("justification") or "").strip()
        evidence = (change.get("citation") or "").strip()
        if bible.change(entity["id"], auto, turn_id, "extraction", "accepted", note, evidence):
            report["appliques"].append(entity["data"]["nom"])
        if bible.change(entity["id"], proposed, turn_id, "extraction", "proposed", note, evidence):
            report["propositions"].append(entity["data"]["nom"])

    illustration = data.get("illustration") or {}
    max_importance = max((i for i, _ in report["evenements"]), default=0)
    story.update_turn_meta(turn_id, {
        "illustration": {"digne": bool(illustration.get("digne")), "raison": illustration.get("raison", "")},
        "max_importance": max_importance,
        "memoire": {k: len(v) for k, v in report.items()},
        "memoire_ignores": report["ignores"][:10],
    })
    return report


class MemoryPipeline:
    def __init__(self, rt: StoryRuntime):
        self.rt = rt

    @property
    def cfg(self):
        return self.rt.engine.cfg

    async def _llm_text(self, system: str, user: str, temperature: float = 0.3, num_predict: int = 700) -> str:
        engine = self.rt.engine
        async with engine.gpu.llm():
            text, _ = await engine.ollama.chat(
                self.cfg.ollama.memory_model,
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                {"temperature": temperature, "num_predict": num_predict},
            )
        return text

    # ------------------------------------------------------------ orchestration
    async def process_turn(self, turn_id: int) -> None:
        rt = self.rt
        async with rt.pipeline_lock:
            turn = rt.story.get_turn(turn_id)
            if turn is None or turn["processed"]:
                return
            job = f"Mémoire du tour {turn['depth']}"
            rt.jobs[job] = "extraction"
            try:
                report = await self.extract(turn)
                log.info("tour %s : %s", turn["depth"], report)
                rt.jobs[job] = "embeddings"
                await self.embed_missing()
                rt.jobs[job] = "résumés"
                await self.summarize_if_due(turn_id)
                rt.story.mark_processed(turn_id)
                if turn["depth"] and turn["depth"] % self.cfg.backup.every_turns == 0:
                    rt.jobs[job] = "sauvegarde"
                    await rt.engine.backup(rt, f"Tour {turn['depth']}")
            except Exception as exc:
                log.exception("pipeline mémoire, tour %s", turn_id)
                rt.errors.append(f"{job} : {exc}")
                rt.story.update_turn_meta(turn_id, {"memoire_erreur": str(exc)})
            finally:
                rt.jobs.pop(job, None)

    async def extract(self, turn: dict) -> dict:
        rt, turn_id = self.rt, turn["id"]
        state = rt.bible.state(turn_id)
        known = "\n".join(
            f"- {e['data']['nom']} [{e['kind']}]" + (f" (alias : {', '.join(e['data']['alias'])})" if e["data"]["alias"] else "")
            for e in sorted(state.values(), key=lambda e: (e["kind"], e["data"]["nom"]))
        ) or "(aucune)"
        passage = turn_as_user_message(turn) + "\n\n" + turn["narrator_text"]
        present = select_entities(state, [(passage, 1.0)], limit=10, pin_protagonists=False)
        sheets = "\n".join("- " + render_compact(e) for e, _ in present) or "(aucune)"
        kind = "OUVERTURE de l'histoire" if turn["mode"] == "prologue" else f"tour {turn['depth']}"
        user = (f"# Entités connues\n{known}\n\n# Fiches actuelles des entités présentes\n{sheets}\n\n"
                f"# NOUVEAU PASSAGE ({kind})\n{passage}")
        async with rt.engine.gpu.llm():
            data = await rt.engine.ollama.chat_json(
                self.cfg.ollama.memory_model,
                [{"role": "system", "content": EXTRACTION_SYSTEM}, {"role": "user", "content": user}],
                EXTRACTION_SCHEMA,
                {"temperature": 0.2, "num_predict": 1600},
            )
        return apply_extraction(rt.story, rt.bible, turn, data, self.cfg.memory)

    async def embed_missing(self) -> None:
        story, ollama = self.rt.story, self.rt.engine.ollama
        pending = story.missing_embeddings()
        for i in range(0, len(pending), 16):
            batch = pending[i : i + 16]
            try:
                vectors = await ollama.embed([text for _, _, text in batch])
            except Exception as exc:
                log.warning("embeddings indisponibles : %s", exc)
                return
            for (owner_type, owner_id, _), vector in zip(batch, vectors):
                story.set_embedding(owner_type, owner_id, self.cfg.ollama.embed_model, vector)

    # ----------------------------------------------------------------- résumés
    async def summarize_if_due(self, head: int, max_steps: int = 12) -> None:
        for _ in range(max_steps):
            if not (await self._summarize_scene(head) or await self._summarize_chapter(head)):
                break
        await self.embed_missing()

    async def _summarize_scene(self, head: int) -> bool:
        story, mcfg = self.rt.story, self.cfg.memory
        scenes = story.summaries(1, head)
        last_depth = scenes[-1]["end_depth"] if scenes else -1
        pending = [t for t in story.path_turns(head) if t["depth"] > last_depth]
        if len(pending) < mcfg.keep_recent + mcfg.summary_every:
            return False
        chunk = pending[: mcfg.summary_every]
        previous = f"# Résumé de la scène précédente (contexte)\n{scenes[-1]['content']}\n\n" if scenes else ""
        passages = "\n\n".join(f"(tour {t['depth']}) {turn_as_user_message(t)}\n{t['narrator_text']}" for t in chunk)
        content = await self._llm_text(SCENE_SUMMARY_SYSTEM, f"{previous}# Passages à résumer\n{passages}")
        story.add_summary(1, chunk[0]["id"], chunk[-1]["id"], content)
        return True

    async def _summarize_chapter(self, head: int) -> bool:
        story, mcfg = self.rt.story, self.cfg.memory
        chapters = story.summaries(2, head)
        last_depth = chapters[-1]["end_depth"] if chapters else -1
        pending = [s for s in story.summaries(1, head) if s["start_depth"] > last_depth]
        if len(pending) < mcfg.chapter_every:
            return False
        chunk = pending[: mcfg.chapter_every]
        scenes = "\n\n".join(f"(tours {s['start_depth']}–{s['end_depth']}) {s['content']}" for s in chunk)
        chapter = await self._llm_text(CHAPTER_SUMMARY_SYSTEM, f"# Résumés de scènes\n{scenes}")
        story.add_summary(2, chunk[0]["start_turn_id"], chunk[-1]["end_turn_id"], chapter)
        chronicles = story.summaries(3, head)
        previous = chronicles[-1]["content"] if chronicles else "(début de l'histoire)"
        chronicle = await self._llm_text(
            CHRONICLE_SYSTEM, f"# Chronique actuelle\n{previous}\n\n# Nouveau chapitre\n{chapter}", num_predict=900
        )
        root = story.path_turns(head)[0]["id"]
        story.add_summary(3, root, chunk[-1]["end_turn_id"], chronicle)
        return True

    # ---------------------------------------------------------- récap et méta
    async def recap(self, head: int, hours: float | None) -> str:
        brief, _ = await self.rt.context.brief(head, "reprise de l'histoire, dernière scène, fils ouverts")
        pause = f"{hours / 24:.0f} jour(s)" if hours and hours >= 36 else f"{hours:.0f} heure(s)" if hours else "un moment"
        pending = len(self.rt.bible.proposals(head))
        user = f"Pause : {pause}.\n\n{brief}"
        text = await self._llm_text(RECAP_SYSTEM, user, temperature=0.5, num_predict=500)
        text = re.sub(r"^\W*pr[ée]c[ée]demment\W*\n+", "", text, flags=re.IGNORECASE)  # l'interface affiche déjà le titre
        if pending:
            text += f"\n\n*{pending} évolution(s) de personnage en attente de validation dans l'onglet Propositions.*"
        return text

    async def answer_meta(self, head: int, question: str) -> str:
        brief, _ = await self.rt.context.brief(head, question)
        return await self._llm_text(META_SYSTEM, f"{brief}\n\n# Question du co-auteur\n{question}", temperature=0.6, num_predict=700)


def hours_since(moment: datetime | None) -> float | None:
    if moment is None:
        return None
    return (datetime.now(timezone.utc) - moment).total_seconds() / 3600
