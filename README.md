# NarrationBot

Compagnon d'écriture pour co-écrire une histoire sur la durée, entièrement en
local. Il tient à jour une bible structurée de l'univers (personnages, lieux,
factions, objets, arcs, lore), se souvient des choix passés, propose les
évolutions des personnages au lieu de les imposer, et illustre les moments
clés avec Stable Diffusion XL.

![Illustration générée pendant une session](docs/images/20260915-110059-scene-756177676.png)

## Fonctionnalités

- Bible de l'histoire en fiches Markdown, modifiables à la main.
- Mémoire sémantique : les passages et fiches pertinents sont retrouvés par
  embeddings et injectés dans le contexte du narrateur.
- Propositions d'évolution des personnages, soumises à validation.
- Illustrations (scènes, portraits) générées par ComfyUI, lancé seulement
  quand une image est demandée.
- Sauvegardes et archives des histoires.
- Interface web utilisable depuis le téléphone.

## Architecture

```
interface web ─► moteur narratif ─► Ollama (narrateur : qwen3 / gemma3)
                     │
                     ├─► bible (fiches) + mémoire (embeddings bge-m3)
                     └─► ComfyUI (SDXL) pour les illustrations
```

## Stack

Python, FastAPI, Ollama, bge-m3, ComfyUI, Stable Diffusion XL.

## Installation

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install fastapi "uvicorn[standard]" httpx numpy pytest
ollama pull gemma3:12b
ollama pull qwen3:14b
ollama pull bge-m3
.\scripts\run.ps1
```

L'interface est ensuite sur http://127.0.0.1:8777. ComfyUI est optionnel : sans
lui, l'histoire fonctionne sans illustrations.

Une histoire d'exemple est fournie dans `stories/`.

## Tests

```powershell
.venv\Scripts\python.exe -m pytest tests
```

## Documentation

- [docs/GUIDE.md](docs/GUIDE.md) : installation et utilisation
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) : choix techniques
- [docs/exemple_session.md](docs/exemple_session.md) : session réelle, avec images
- [docs/bench_modeles.md](docs/bench_modeles.md) : comparatif des modèles narrateurs
