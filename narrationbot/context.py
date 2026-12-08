"""Construction du contexte avant chaque génération : un RAG appliqué à la mémoire narrative.

Budget en tokens = num_ctx − num_predict. Ordre de priorité :
  en-tête (rôle, style, règles) + demande du co-auteur
  → 2 derniers tours mot pour mot
  → chronique + chapitre précédent + résumés des scènes récentes    (≤ 18 %)
  → arcs ouverts                                                    (≤ 8 %)
  → fiches des entités concernées (mentions + protagonistes + lieu) (≤ 26 %)
  → événements clés et souvenirs retrouvés par similarité           (≤ 10 %)
  → tours récents supplémentaires avec le budget restant.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from .bible import FIRST_NAME_STOPWORDS, entity_names, find_entity, norm, render_compact
from .prompts import narrator_header, narrator_request, turn_as_user_message

if TYPE_CHECKING:
    from .engine import StoryRuntime


def select_entities(
    state: dict[int, dict],
    weighted_texts: list[tuple[str, float]],
    limit: int,
    pin_protagonists: bool = True,
    kinds: set[str] | None = None,
) -> list[tuple[dict, float]]:
    """Classe les entités par pertinence : mentions pondérées (nom, alias, prénom), protagonistes, lieu courant."""
    texts = [(norm(t), w) for t, w in weighted_texts if t]
    scores: dict[int, float] = defaultdict(float)
    for entity in state.values():
        keys = {norm(n) for n in entity_names(entity) if len(norm(n)) >= 3}
        if entity["kind"] == "personnage":
            first = norm(entity["data"].get("nom", "")).split(" ")[0]
            if len(first) >= 4 and first not in FIRST_NAME_STOPWORDS:
                keys.add(first)
        for text, weight in texts:
            hits = sum(len(re.findall(rf"(?<!\w){re.escape(k)}(?!\w)", text)) for k in keys)
            scores[entity["id"]] += hits * weight
    protagonists = [e for e in state.values() if e["kind"] == "personnage" and e["data"].get("role") == "protagoniste"
                    and e["data"].get("statut") != "mort"]
    if pin_protagonists:
        for p in protagonists:
            scores[p["id"]] += 1000
    for p in protagonists:
        place = find_entity(state, p["data"].get("lieu_actuel", ""), kind="lieu")
        if place and (pin_protagonists or scores[p["id"]] > 0):
            scores[place["id"]] += 5
    ranked = [(state[i], s) for i, s in scores.items() if s > 0 and (kinds is None or state[i]["kind"] in kinds)]
    ranked.sort(key=lambda pair: -pair[1])
    return ranked[:limit]


class Budget:
    """Compteur de tokens estimé (caractères / ratio calibré sur les retours d'Ollama)."""

    def __init__(self, limit: int, chars_per_token: float, parent: Budget | None = None):
        self.limit, self.cpt, self.parent, self.used = limit, chars_per_token, parent, 0

    def cost(self, text: str) -> int:
        return math.ceil(len(text) / self.cpt) + 4

    def remaining(self) -> int:
        own = self.limit - self.used
        return min(own, self.parent.remaining()) if self.parent else own

    def take(self, text: str) -> bool:
        cost = self.cost(text)
        if cost > self.remaining():
            return False
        self.spend(text)
        return True

    def spend(self, text: str) -> None:
        cost = self.cost(text)
        node: Budget | None = self
        while node:
            node.used += cost
            node = node.parent

    def sub(self, fraction: float) -> Budget:
        return Budget(int(self.limit * fraction), self.cpt, parent=self)


@dataclass
class ContextPack:
    messages: list[dict]
    debug: dict

    @property
    def prompt_chars(self) -> int:
        return sum(len(m["content"]) for m in self.messages)


class ContextBuilder:
    def __init__(self, rt: StoryRuntime):
        self.rt = rt

    @property
    def cfg(self):
        return self.rt.engine.cfg

    # ---------------------------------------------------------------- narration
    async def build(self, user_text: str, mode: str, parent_id: int | None) -> ContextPack:
        story, cfg = self.rt.story, self.cfg
        budget = Budget(cfg.ollama.num_ctx - cfg.narration.num_predict - 96, story.chars_per_token)
        header = narrator_header(story.settings)
        request = narrator_request(mode, user_text)
        budget.spend(header)
        budget.spend(request)

        path = story.path_turns(parent_id) if parent_id is not None else []
        window = self.recent_window(path, parent_id)
        must = window[-cfg.narration.min_recent_turns:] if window else []
        for turn in must:
            budget.spend(turn_as_user_message(turn) + turn["narrator_text"])

        sections: list[str] = []
        debug: dict = {"budget": budget.limit}
        if parent_id is not None:
            query = [(user_text, 3.0)] + [(t["narrator_text"], 2.0 if t is path[-1] else 1.0) for t in window[-3:]]
            first_recent_depth = window[0]["depth"] if window else path[-1]["depth"] + 1
            sections, debug = await self.memory_sections(parent_id, query, budget, first_recent_depth, debug)

        older = window[: len(window) - len(must)]
        extra: list[dict] = []
        for turn in reversed(older):
            if not budget.take(turn_as_user_message(turn) + turn["narrator_text"]):
                break
            extra.insert(0, turn)
        included = extra + must

        system = header + ("\n\n# Mémoire de l'histoire\n\n" + "\n\n".join(sections) if sections else "")
        messages = [{"role": "system", "content": system}]
        for turn in included:
            messages.append({"role": "user", "content": turn_as_user_message(turn)})
            messages.append({"role": "assistant", "content": turn["narrator_text"]})
        messages.append({"role": "user", "content": request})
        debug.update(recent_turns=[t["depth"] for t in included], tokens_estimated=budget.used)
        return ContextPack(messages, debug)

    def recent_window(self, path: list[dict], head: int | None) -> list[dict]:
        """Tours pas encore couverts par un résumé de scène (au moins `min_recent_turns`)."""
        if not path:
            return []
        scenes = self.rt.story.summaries(1, head)
        last_depth = scenes[-1]["end_depth"] if scenes else -1
        unsummarized = sum(1 for t in path if t["depth"] > last_depth)
        n = min(max(unsummarized, self.cfg.narration.min_recent_turns), self.cfg.narration.recent_turns_max)
        return path[-n:]

    # ------------------------------------------------------------------ mémoire
    async def memory_sections(
        self,
        head: int,
        query: list[tuple[str, float]],
        budget: Budget,
        first_recent_depth: int,
        debug: dict | None = None,
    ) -> tuple[list[str], dict]:
        story, bible, cfg = self.rt.story, self.rt.bible, self.cfg
        state = bible.state(head)
        debug = {**(debug or {}), "summaries": [], "arcs": [], "entities": [], "events": [], "semantic": []}
        sections: list[str] = []

        # 1. Résumés hiérarchiques
        cap = budget.sub(0.18)
        chronicle, chapters, scenes = story.summaries(3, head), story.summaries(2, head), story.summaries(1, head)
        if chronicle and cap.take(chronicle[-1]["content"]):
            sections.append("## Chronique (tout ce qui précède)\n" + chronicle[-1]["content"])
            debug["summaries"].append(chronicle[-1]["id"])
        if chapters and cap.take(chapters[-1]["content"]):
            sections.append("## Chapitre précédent\n" + chapters[-1]["content"])
            debug["summaries"].append(chapters[-1]["id"])
        last_chapter_depth = chapters[-1]["end_depth"] if chapters else -1
        recent_scenes = [s for s in scenes if s["start_depth"] > last_chapter_depth and s["start_depth"] < first_recent_depth]
        kept = []
        for scene in reversed(recent_scenes):
            if not cap.take(scene["content"]):
                break
            kept.insert(0, scene)
        if kept:
            sections.append("## Scènes précédentes (résumés)\n" + "\n".join(f"- {s['content']}" for s in kept))
            debug["summaries"] += [s["id"] for s in kept]

        # 2. Arcs ouverts
        cap = budget.sub(0.08)
        arcs = sorted((e for e in state.values() if e["kind"] == "arc" and e["data"]["statut"] == "ouvert"),
                      key=lambda e: -e["data"].get("importance", 3))
        lines = []
        for arc in arcs:
            line = "- " + render_compact(arc)
            if cap.take(line):
                lines.append(line)
                debug["arcs"].append(arc["data"]["nom"])
        if lines:
            sections.append("## Arcs narratifs ouverts\n" + "\n".join(lines))

        # 3. Fiches pertinentes
        cap = budget.sub(0.26)
        selected = select_entities(state, query, limit=14, kinds={"personnage", "lieu", "faction", "objet", "lore"})
        lines = []
        for entity, _score in selected:
            line = "- " + render_compact(entity)
            if cap.take(line):
                lines.append(line)
                debug["entities"].append(entity["data"]["nom"])
        if lines:
            sections.append("## Fiches des personnages, lieux et éléments concernés\n" + "\n".join(lines))

        # 4. Événements clés + souvenirs sémantiques
        cap = budget.sub(0.10)
        selected_ids = {e["id"] for e, _ in selected}
        past_events = [e for e in story.events(head) if e["depth"] < first_recent_depth]
        key_events = [e for e in past_events if e["importance"] >= 4 and selected_ids & set(e["entity_ids"])][-6:]
        text_query = " ".join(t for t, _ in query)[-1500:]
        hits = await self.semantic(head, text_query, past_events, {e["id"] for e in key_events}, set(debug["summaries"]), first_recent_depth)
        chosen_events = {e["id"]: e for e in key_events}
        memories = []
        for score, owner, item in hits:
            debug["semantic"].append([owner, item["id"], round(score, 3)])
            if owner == "event":
                chosen_events.setdefault(item["id"], item)
            else:
                memories.append(item)
        lines = []
        for event in sorted(chosen_events.values(), key=lambda e: (e["depth"], e["id"])):
            line = f"- (tour {event['depth']}) {event['title']} : {event['description']}"
            if cap.take(line):
                lines.append(line)
                debug["events"].append(event["id"])
        for memory in memories:
            line = f"- (tours {memory['start_depth']}–{memory['end_depth']}) {memory['content']}"
            if cap.take(line):
                lines.append(line)
                debug["summaries"].append(memory["id"])
        if lines:
            sections.append("## Événements passés liés à la scène\n" + "\n".join(lines))
        return sections, debug

    async def semantic(
        self,
        head: int,
        query: str,
        events: list[dict],
        exclude_events: set[int],
        exclude_summaries: set[int],
        max_depth: int,
    ) -> list[tuple[float, str, dict]]:
        story, cfg = self.rt.story, self.cfg
        if not query.strip():
            return []
        candidates_ev = [e for e in events if e["id"] not in exclude_events]
        candidates_sum = [s for level in (1, 2) for s in story.summaries(level, head)
                          if s["id"] not in exclude_summaries and s["end_depth"] < max_depth]
        if not candidates_ev and not candidates_sum:
            return []
        try:
            [vector] = await self.rt.engine.ollama.embed([query], timeout_s=15)
        except Exception:  # la recherche sémantique est un bonus : jamais bloquante
            return []
        q = np.asarray(vector, dtype=np.float32)
        q /= np.linalg.norm(q) or 1.0
        scored: list[tuple[float, str, dict]] = []
        ev_vectors = story.get_embeddings("event", [e["id"] for e in candidates_ev])
        sum_vectors = story.get_embeddings("summary", [s["id"] for s in candidates_sum])
        for event in candidates_ev:
            if (v := ev_vectors.get(event["id"])) is not None:
                scored.append((float(q @ v / (np.linalg.norm(v) or 1.0)) + 0.02 * event["importance"], "event", event))
        for summary in candidates_sum:
            if (v := sum_vectors.get(summary["id"])) is not None:
                scored.append((float(q @ v / (np.linalg.norm(v) or 1.0)), "summary", summary))
        scored.sort(key=lambda x: -x[0])
        return [s for s in scored if s[0] >= cfg.memory.semantic_min_score][: cfg.memory.semantic_top_k]

    async def brief(self, head: int, query_text: str, fraction: float = 0.75, recent: int = 2) -> tuple[str, dict]:
        """Mémoire condensée + fin des derniers tours, pour le récap de reprise et les questions hors récit."""
        story, cfg = self.rt.story, self.cfg
        budget = Budget(int((cfg.ollama.num_ctx - 1200) * fraction), story.chars_per_token)
        path = story.path_turns(head)
        last = path[-recent:]
        tail = "\n\n".join(f"(tour {t['depth']}) {turn_as_user_message(t)}\n{t['narrator_text']}" for t in last)
        budget.spend(tail)
        query = [(query_text, 2.0)] + [(t["narrator_text"], 1.0) for t in last]
        first_recent_depth = last[0]["depth"] if last else 0
        sections, debug = await self.memory_sections(head, query, budget, first_recent_depth)
        return "\n\n".join(sections + ["## Derniers tours\n" + tail]), debug
