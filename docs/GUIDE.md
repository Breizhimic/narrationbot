# NarrationBot

Compagnon d'écriture narrative **100 % local et gratuit**. On co-écrit une histoire sur des mois ; il tient une bible structurée (personnages, lieux, factions, objets, arcs, lore), se souvient des choix passés, propose les évolutions des personnages au lieu de les imposer, et illustre les moments clés avec Stable Diffusion XL.

- Architecture et choix techniques : [docs/ARCHITECTURE.md](ARCHITECTURE.md)
- Format des fiches : [docs/FICHES.md](FICHES.md)
- Session d'exemple réelle, avec images : [docs/exemple_session.md](exemple_session.md)
- Comparatif des modèles narrateurs : [docs/bench_modeles.md](bench_modeles.md)

## Installation sur cette machine

| Composant | Emplacement |
|---|---|
| Ollama 0.34 : `qwen3:14b`, `gemma3:12b`, `bge-m3` | déjà installé |
| ComfyUI + PyTorch 2.14 cu130 | dossier `install_dir` de `config.toml` (venv Python 3.13) |
| Checkpoint `DreamShaperXL_Turbo_v2_1.safetensors` | `models\checkpoints` de ComfyUI |
| NarrationBot | dossier du dépôt (venv `.venv`, Python 3.13) |

Réinstaller ailleurs :

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install fastapi "uvicorn[standard]" httpx numpy pytest
ollama pull gemma3:12b
ollama pull qwen3:14b
ollama pull bge-m3
```

## Lancer

**Installé en service** : NarrationBot démarre tout seul à l'ouverture de session Windows, sans fenêtre (raccourci `NarrationBot.lnk` dans le dossier Démarrage → `pythonw.exe -m narrationbot service`). ComfyUI démarre lui aussi en arrière-plan, mais seulement à la première illustration (~1 min la première fois).

| Où | Adresse |
|---|---|
| Sur le PC | http://127.0.0.1:8777 |
| iPhone et autres appareils du tailnet | https://mon-pc.tailnet-xxxx.ts.net:8777 |

| Script | Effet |
|---|---|
| `scripts\install_autostart.ps1` | raccourci de démarrage + `tailscale serve --https=8777` + lancement immédiat |
| `scripts\stop.ps1` | arrête le service (et le ComfyUI qu'il a lancé) |
| `scripts\uninstall_autostart.ps1` | retire le démarrage automatique et Tailscale Serve, arrête le service |
| `scripts\run.ps1` | mode développement dans un terminal (arrêter le service avant) |

Journaux : `logs\narrationbot.log`, `logs\comfyui.log`.

### Installer l'app sur iPhone

1. Tailscale connecté sur l'iPhone.
2. Ouvrir **Safari** sur https://mon-pc.tailnet-xxxx.ts.net:8777 (pas Chrome : sur iOS, seul Safari installe les PWA en plein écran).
3. Partager → **Sur l'écran d'accueil** → *Narration*.

L'app s'ouvre en plein écran avec l'icône du corbeau. L'accès passe par Tailscale Serve, donc seuls les appareils de ton tailnet l'atteignent : rien n'est publié sur Internet (pas de Funnel). L'histoire reste sur le PC, qui doit être allumé ; hors ligne, l'interface s'ouvre mais ne peut ni lire ni écrire.

### Supprimer une histoire

Réglages → *Supprimer cette histoire* → taper le titre pour confirmer. Le dossier est déplacé dans `stories\_corbeille\` (récupérable en le remettant dans `stories\`).

## Utilisation

| Onglet | Ce qu'on y fait |
|---|---|
| **Récit** | Écrire une **direction** (« Aldric ment à l'inquisiteur ») ou un **passage** que le narrateur poursuit ; poser une **question hors récit** (non enregistrée). Sur chaque tour : ↶ *Reprendre d'ici* (retour arrière), ⟳ *Variante*,  *changer la direction*,  *Illustrer*,  *voir la mémoire injectée*. « Rappel du contexte » régénère le *Précédemment…* |
| **Bible** | Fiches consultables et éditables, avec historique d'évolution, moments marquants et portrait. |
| **Chronologie** | Événements par importance, filtrables par personnage ou lieu. |
| **Propositions** | Évolutions de traits et de relations détectées par l'archiviste, à accepter ou refuser. |
| **Galerie** | Toutes les images avec prompt et seed. |
| **Branches** | Suites abandonnées après un retour arrière : on peut y retourner. |
| **Mémoire** | Chronique, chapitres, résumés de scènes : ce que le narrateur retient au-delà des derniers tours. |
| **Réglages** | Guide de style et de ton, point de vue, style d'image ; sauvegarde manuelle. |

Au retour après plus de 6 h, un **« Précédemment… »** est généré automatiquement.

## Données et sauvegardes

```
stories/<histoire>/
  story.db              SQLite : arbre des tours, journal des fiches, événements, résumés, embeddings
  images/               PNG générés
  backups/              copies SQLite horodatées (20 dernières)
  exports/              bible.md, fiches/*.md, histoire.md, timeline.md, snapshot.json — dépôt git
```

Tous les 10 tours (et via Réglages → *Sauvegarder maintenant*), la base est copiée, l'export est régénéré et un commit git est créé dans le dossier de l'histoire.

## Réglages principaux (`config.toml`)

| Clé | Défaut | Effet |
|---|---|---|
| `ollama.narrator_model` | `gemma3:12b` | Prose plus fidèle aux directions, plus rapide |
| `ollama.memory_model` | `qwen3:14b` | Extraction JSON plus exhaustive. Mettre `gemma3:12b` pour ne garder qu'un modèle en VRAM (tours plus rapides) |
| `ollama.num_ctx` | 8192 | Fenêtre du LLM ; le budget de mémoire s'adapte |
| `memory.auto_accept_fields` | état, lieu, occupants… | Faits appliqués sans validation ; le reste devient proposition |
| `memory.summary_every` / `chapter_every` | 4 / 4 | Rythme des résumés progressifs |
| `comfyui.vram_strategy` | `swap` | Décharge le LLM avant chaque image (12 Go) |
| `narration.recap_after_hours` | 6 | Seuil du *Précédemment…* automatique |

## Dépannage

| Symptôme | Cause probable | Action |
|---|---|---|
| Tours très lents (> 2 min), pastille Ollama verte | Une autre application utilise Ollama et force des rechargements de modèles (vu pendant les tests : DebatBot, BiblioBot) | Fermer ces applis pendant l'écriture ; `ollama ps` montre qui occupe la VRAM |
| « Mémoire non mise à jour » sous un tour | Extraction JSON échouée ou Ollama saturé | Le tour reste valable ; corriger la bible à la main ou continuer, le tour suivant reprendra |
| Pastille ComfyUI en pointillés | En veille : il démarrera à la première illustration | Rien à faire |
| Pastille ComfyUI rouge | `comfyui.autostart = false` et ComfyUI pas lancé | `.\scripts\start_comfyui.ps1` |
| L'iPhone n'accède pas à l'app | Tailscale déconnecté sur l'iPhone, ou PC éteint / service arrêté | Ouvrir Tailscale sur l'iPhone ; sur le PC, `logs\narrationbot.log` |
| `run.ps1` : « address already in use » | Le service tourne déjà sur 8777 | `.\scripts\stop.ps1` d'abord |
| Personnage en double (« Isaure » ×2) | L'archiviste a créé une fiche pour une désignation | Bible → *Retirer* la fiche en trop |
| `ollama.num_ctx` augmenté mais réponses tronquées | VRAM insuffisante → modèle partiellement sur CPU | Revenir à 8192, ou activer le cache KV q8 (voir docs/ARCHITECTURE.md §10) |

## Tests

```powershell
.venv\Scripts\python.exe -m pytest -q
```

Les tests utilisent un faux Ollama. Ils couvrent le versionnage de la bible sur les branches, les propositions acceptées tardivement, la politique d'extraction, la sélection d'entités, le budget de contexte, les résumés hiérarchiques, la validité par branche et le récap.

## Scripts

- `scripts/demo_session.py` : session complète sans interface, qui génère `docs/exemple_session.md` (ComfyUI doit tourner).
- `scripts/bench_models.py [slug] [modèles…]` : compare plusieurs narrateurs sur un même contexte réel.
