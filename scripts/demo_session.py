"""Session d'exemple de bout en bout, sans interface : valide LLM, mémoire, propositions, retour arrière, récap et image.

    .venv\\Scripts\\python.exe scripts\\demo_session.py

Produit docs/exemple_session.md (+ images copiées dans docs/images/). ComfyUI doit tourner.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import re
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from narrationbot.bible import render_markdown  # noqa: E402
from narrationbot.config import load_config  # noqa: E402
from narrationbot.engine import Engine  # noqa: E402

PREMISE = (
    "Royaume de Vaelmont, dix ans après la Guerre des Cendres. Le roi est mort sans héritier connu et les seigneurs "
    "se disputent les ruines. Le Don — la magie — se paie en souvenirs perdus, et l'Inquisition du Voile brûle ceux qui le pratiquent."
)

SCRIPT = [
    ("prologue",
     "Aldric de Vaelmont, ancien chevalier de la garde royale déchu, devenu mercenaire, la quarantaine usée, arrive de nuit "
     "sous la neige à Hautepierre, bourg fortifié de montagne. Il est accompagné de Mara, sa sœur d'armes depuis la guerre, "
     "pragmatique et caustique. Ils attendent une passagère à escorter dans la taverne du Corbeau Pendu."),
    ("direction",
     "La passagère arrive : une jeune femme encapuchonnée qui se présente sous le nom d'Isaure et paie d'avance en or ancien, "
     "frappé aux armes du roi mort. Mara se méfie ouvertement. Un inquisiteur du Voile entre dans la taverne avec deux gardes."),
    ("direction",
     "L'inquisiteur Corvin reconnaît Aldric, qu'il a connu à la cour. Pour protéger Isaure, Aldric ment et prétend qu'elle est "
     "sa nièce. Pendant l'échange, Isaure éteint discrètement les chandelles de la table grâce au Don ; seule Mara le remarque "
     "et se tait, mais fixe Aldric durement."),
    ("direction",
     "Dans la nuit, Mara confronte Aldric dans l'écurie : elle refuse de risquer le bûcher pour une sorcière. Aldric finit par "
     "lui avouer qu'Isaure est la fille cachée du roi mort. Mara se sent trahie qu'il lui ait menti ; elle part dans la neige "
     "en emportant la moitié de l'or, sans un mot."),
]


def md_quote(text: str) -> str:
    return "\n".join(f"> {line}" if line.strip() else ">" for line in text.splitlines())


def archive_previous_run(cfg, docs: Path) -> None:
    """Déplace (sans supprimer) l'histoire et les images d'une exécution précédente vers stories/_archives/."""
    previous = cfg.stories_dir / "exemple-les-cendres-de-vaelmont"
    if not previous.exists():
        return
    archive = cfg.stories_dir / "_archives" / f"exemple-{time.strftime('%Y%m%d-%H%M%S')}"
    archive.mkdir(parents=True)
    shutil.move(str(previous), str(archive / previous.name))
    for image in (docs / "images").glob("*.png"):
        shutil.move(str(image), str(archive / image.name))


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--narrator", help="remplace ollama.narrator_model le temps de la démo")
    parser.add_argument("--memory", help="remplace ollama.memory_model le temps de la démo")
    parser.add_argument("--note", default="", help="remarque ajoutée en tête du compte rendu (conditions de mesure…)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = load_config()
    cfg.ollama.narrator_model = args.narrator or cfg.ollama.narrator_model
    cfg.ollama.memory_model = args.memory or cfg.ollama.memory_model
    docs = ROOT / "docs"
    (docs / "images").mkdir(parents=True, exist_ok=True)
    archive_previous_run(cfg, docs)
    engine = Engine(cfg)
    out: list[str] = []

    health = await engine.ollama.health(), await engine.comfy.health()
    print("santé :", health)

    rt = engine.create_story({"title": "Exemple — Les Cendres de Vaelmont", "premise": PREMISE})
    story, bible = rt.story, rt.bible
    out += [
        "# Session d'exemple — *Les Cendres de Vaelmont*",
        "",
        f"Générée par `scripts/demo_session.py` le {time.strftime('%d/%m/%Y %H:%M')}. "
        f"Narrateur `{cfg.ollama.narrator_model}`, mémoire `{cfg.ollama.memory_model}`, embeddings `{cfg.ollama.embed_model}` (CPU), "
        f"image `{cfg.comfyui.checkpoint}` ({cfg.comfyui.steps} steps). GPU : {health[1].get('device')}.",
        "",
        *([f"> {args.note}", ""] if args.note else []),
        f"**Prémisse** : {PREMISE}",
        "",
    ]

    for mode, text in SCRIPT:
        parent = None if mode == "prologue" else story.head
        started = time.perf_counter()
        turn = None
        async for event in engine.narrate(rt, text, mode, parent):
            if event["type"] == "done":
                turn = event["turn"]
        gen_s = time.perf_counter() - started
        started = time.perf_counter()
        await engine.idle()  # extraction + résumés
        mem_s = time.perf_counter() - started
        turn = story.get_turn(turn["id"])
        stats, ctx = turn["meta"]["stats"], turn["meta"]["context"]
        speed = stats["eval_tokens"] / stats["eval_s"] if stats.get("eval_s") else 0
        print(f"tour {turn['depth']} : {stats['eval_tokens']} tokens, {speed:.1f} tok/s, génération {gen_s:.0f} s, mémoire {mem_s:.0f} s")
        out += [
            f"## Tour {turn['depth']} — {'Ouverture' if mode == 'prologue' else 'Direction'}",
            "",
            f"**Co-auteur** : *{text}*",
            "",
            md_quote(turn["narrator_text"]),
            "",
            f"<sub>Génération {gen_s:.0f} s ({stats['prompt_tokens']} tokens lus, {stats['eval_tokens']} écrits, {speed:.1f} tok/s) · "
            f"pipeline mémoire {mem_s:.0f} s · fiches injectées : {', '.join(ctx.get('entities', [])) or '—'} · "
            f"mémoire extraite : {turn['meta'].get('memoire')}</sub>",
            "",
        ]

    # --- Évolutions proposées
    proposals = bible.proposals()
    out += ["## Évolutions détectées par l'archiviste", "",
            "Ces changements de caractère et de relations ne sont **pas** appliqués d'office : ils attendent validation.", ""]
    for p in proposals:
        out.append(f"- **{p['entity_name']}** (tour {p['depth']}) : {'; '.join(p['descriptions'])}"
                   + (f" — *{p['note']}*" if p["note"] else "") + (f" · citation : « {p['evidence'].strip('«» ')} »" if p["evidence"] else ""))
    if not proposals:
        out.append("- (aucune proposition sur cette session)")
    for p in proposals:
        bible.resolve(p["id"], accept=True)
    out += ["", f"→ {len(proposals)} proposition(s) acceptée(s) pour la suite de la démo.", ""]

    # --- Retour arrière
    turns = story.path_turns()
    last, before = turns[-1], turns[-2]
    aldric = bible.find("Aldric")
    def relation(entity_name: str, target: str, head: int) -> str:
        entity = bible.find(entity_name, head=head)
        if not entity:
            return "(fiche absente)"
        rel = next((r for r in entity["data"]["relations"] if target.lower() in r["cible"].lower()), None)
        return f"{rel['nature'] or 'lien'} ({rel['attitude']:+d})" if rel else "(aucune relation enregistrée)"
    story.set_head(before["id"])
    rewind = relation("Mara", "Aldric", before["id"]), len(story.events())
    story.set_head(last["id"])
    forward = relation("Mara", "Aldric", last["id"]), len(story.events())
    out += [
        "## Retour arrière (versionnage de la bible)",
        "",
        f"- Tête au tour {before['depth']} → relation Mara → Aldric : {rewind[0]} · événements en mémoire : {rewind[1]}",
        f"- Tête au tour {last['depth']} → relation Mara → Aldric : {forward[0]} · événements en mémoire : {forward[1]}",
        "",
        "Revenir en arrière restaure l'état de la bible de ce moment, sans rien effacer : la suite reste une branche.",
        "",
    ]

    # --- Images
    target = max(turns, key=lambda t: (t["meta"].get("max_importance", 0), t["meta"].get("illustration", {}).get("digne", False), t["depth"]))
    started = time.perf_counter()
    scene = await rt.illustrator.illustrate_turn(target["id"])
    scene_s = time.perf_counter() - started
    shutil.copy(story.images_dir / scene["filename"], docs / "images" / scene["filename"])
    out += [
        "## Illustration du moment clé",
        "",
        f"Tour choisi : {target['depth']} (importance max {target['meta'].get('max_importance')}, "
        f"raison : {target['meta'].get('illustration', {}).get('raison', '—')}). Temps total {scene_s:.0f} s "
        "(plan de scène LLM + déchargement du LLM + rendu SDXL).",
        "",
        f"![{scene['caption']}](images/{scene['filename']})",
        "",
        f"*{scene['caption']}*",
        "",
        f"<sub>Prompt : `{scene['prompt']}` · seed {scene['seed']}</sub>",
        "",
    ]
    if aldric:
        started = time.perf_counter()
        portrait = await rt.illustrator.portrait(aldric["id"], story.head)
        portrait_s = time.perf_counter() - started
        shutil.copy(story.images_dir / portrait["filename"], docs / "images" / portrait["filename"])
        out += [
            f"### Portrait de référence — {aldric['data']['nom']} ({portrait_s:.0f} s)",
            "",
            f"<img src=\"images/{portrait['filename']}\" width=\"320\" alt=\"portrait\">",
            "",
            f"<sub>Tags visuels canoniques réutilisés dans chaque prompt : `{bible.find('Aldric')['data']['visuel']['tags']}` · seed fixe {portrait['seed']}</sub>",
            "",
        ]

    # --- Reprise après une pause
    started = time.perf_counter()
    recap = await engine.session_start(rt, force=True)
    out += ["## Reprise de session : « Précédemment… »", "", f"*(généré en {time.perf_counter() - started:.0f} s)*", "",
            md_quote(recap["recap"]), ""]

    # --- Bible
    out += ["## Bible après la session", ""]
    for kind in ("personnage", "lieu", "faction", "objet", "arc", "lore"):
        names = [e["data"]["nom"] for e in bible.state().values() if e["kind"] == kind]
        if names:
            out.append(f"- **{kind}** : {', '.join(names)}")
    out.append("")
    for entity in (bible.find("Aldric"), bible.find("Mara")):
        if entity:
            sheet = re.sub(r"^(#+) ", lambda m: "#" * (len(m.group(1)) + 2) + " ", render_markdown(entity, bible.history(entity["id"])), flags=re.M)
            out += [f"<details><summary>Fiche : {entity['data']['nom']}</summary>", "", sheet, "", "</details>", ""]
    out += ["### Chronologie", ""]
    names = {e["id"]: e["data"]["nom"] for e in bible.state().values()}
    for ev in story.events():
        out.append(f"- Tour {ev['depth']} {'★' * ev['importance']} **{ev['title']}** — {ev['description']} "
                   f"*({', '.join(names.get(i, '?') for i in ev['entity_ids'])})*")
    out.append("")

    result = await engine.backup(rt, "Fin de la session d'exemple")
    out += ["## Sauvegarde", "", f"- Copie SQLite : `backups/{result['sqlite']}`", f"- Export lisible : `{Path(result['exports']).relative_to(ROOT)}`",
            f"- Git : {result['git']}", ""]

    (docs / "exemple_session.md").write_text("\n".join(out), encoding="utf-8")
    print("écrit :", docs / "exemple_session.md", "— histoire :", story.slug)
    await engine.close()


if __name__ == "__main__":
    asyncio.run(main())
