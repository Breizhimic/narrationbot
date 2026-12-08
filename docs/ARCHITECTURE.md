# Architecture

Tout tourne en local : **Ollama** pour le texte et les embeddings, **ComfyUI** (SDXL) pour les images, **SQLite** pour la mémoire, **FastAPI** + page web pour l'interface.

## 1. Vue d'ensemble

```mermaid
flowchart LR
    subgraph UI["Interface web locale (127.0.0.1:8777)"]
        R[Récit<br/>continuer · variante · reprendre d'ici]
        B[Bible<br/>fiches éditables]
        T[Chronologie]
        P[Propositions<br/>d'évolution]
        G[Galerie · Branches · Mémoire]
    end

    subgraph ENGINE["narrationbot (Python)"]
        CB[ContextBuilder<br/>RAG narratif + budget tokens]
        NAR[Narrateur<br/>streaming]
        MP[MemoryPipeline<br/>extraction JSON · résumés · embeddings]
        IL[Illustrator<br/>plan de scène · tags canoniques]
        GPU{{GpuArbiter<br/>LLM partagé / image exclusive}}
        BK[Backup<br/>SQLite · export MD · git]
    end

    subgraph DATA["stories/&lt;slug&gt;/"]
        DB[(story.db<br/>turns · entities · entity_changes<br/>events · summaries · embeddings · images)]
        IMG[images/*.png]
        EXP[exports/ bible.md · fiches/ · histoire.md<br/>timeline.md · snapshot.json  — dépôt git]
    end

    OL[(Ollama<br/>gemma3:12b narrateur · qwen3:14b mémoire · bge-m3 CPU)]
    CU[(ComfyUI<br/>DreamShaper XL Turbo)]

    R -->|direction / passage| CB --> NAR --> OL
    NAR -->|tour enregistré| DB
    NAR -.->|arrière-plan| MP --> OL
    MP --> DB
    R -->|| IL --> OL
    IL --> CU --> IMG
    GPU --- NAR & MP & IL
    B & T & P & G <--> DB
    MP -->|tous les N tours| BK --> EXP
```

## 2. Un tour de jeu

```mermaid
sequenceDiagram
    actor A as Co-auteur
    participant W as Web
    participant C as ContextBuilder
    participant L as Ollama (narrateur)
    participant M as MemoryPipeline
    participant S as SQLite

    A->>W: direction « Aldric ment à l'inquisiteur »
    W->>C: build(texte, mode, tête)
    C->>S: chronique, chapitre, scènes, arcs ouverts,<br/>fiches mentionnées, événements clés
    C->>L: embed(requête) → souvenirs similaires (CPU)
    C-->>W: messages (système + mémoire + derniers tours)
    W->>L: chat stream
    L-->>A: scène token par token
    W->>S: INSERT turn (enfant de la tête) · tête = nouveau tour
    W-)M: process_turn (arrière-plan)
    M->>L: extraction JSON (schéma imposé)
    M->>S: nouvelles fiches · événements · changements factuels (acceptés)<br/>évolutions de caractère/relations (proposées)
    M->>S: embeddings · résumé de scène / chapitre / chronique si dû
    W-->>A: badge « Propositions (2) », suggestion « Moment clé : illustrer ? »
```

## 3. Mémoire structurée

| Table | Rôle |
|---|---|
| `turns` | **Arbre** des tours (`parent_id`, `depth`). La tête (`meta.head`) désigne la branche courante. Rien n'est jamais supprimé. |
| `entities` | Identité stable d'une fiche (type, tour de création). |
| `entity_changes` | **Journal d'opérations** (`init`, `set`, `add`, `remove`, `relation`) attaché à un tour, avec statut `accepted` / `proposed` / `rejected`, justification et citation. |
| `events` | Moments marquants (importance 1–5, entités, lieu, arc, date dans le monde) → chronologie. |
| `summaries` | Résumés hiérarchiques : 1 = scène, 2 = chapitre, 3 = chronique roulante. |
| `embeddings` | Vecteurs `bge-m3` des événements et résumés (recherche sémantique numpy). |
| `images` | Prompt, seed, checkpoint, entités représentées, fichier. |
| `sessions` | Récaps « Précédemment… » générés à la reprise. |

**Principe clé — tout est filtré par le chemin racine → tête.** Une fiche à un instant donné = rejeu, dans l'ordre de profondeur, des changements acceptés situés sur ce chemin (`PATH_CTE` récursif). D'où :

- **retour arrière** : déplacer la tête restaure la bible, la chronologie et les résumés de ce moment ;
- **branches** : écrire depuis un tour antérieur crée une branche ; les faits de l'autre branche n'y existent pas ;
- **proposition acceptée tard** : elle s'insère à sa place chronologique (tour où elle a été détectée), pas au moment du clic ;
- **historique d'évolution** gratuit pour chaque personnage (section « Évolution » des fiches).

## 4. Récupération sélective du contexte (RAG narratif)

Budget = `num_ctx − num_predict` (8 192 − 900). Tokens estimés par `caractères / ratio`, ratio recalibré à chaque tour avec le `prompt_eval_count` renvoyé par Ollama.

| Priorité | Contenu | Plafond |
|---|---|---|
| 0 | Rôle, style/ton, règles de co-écriture + demande du co-auteur | fixe |
| 1 | 2 derniers tours mot pour mot | fixe |
| 2 | Chronique + chapitre précédent + résumés des scènes récentes | 18 % |
| 3 | Arcs ouverts (par importance) | 8 % |
| 4 | Fiches compactes : protagonistes (épinglés) · entités mentionnées dans la demande (×3), le dernier tour (×2), les précédents (×1) — nom, alias, prénom · lieu actuel des protagonistes | 26 % |
| 5 | Événements d'importance ≥ 4 impliquant ces entités + souvenirs retrouvés par similarité (événements et résumés anciens, score ≥ 0,45) | 10 % |
| 6 | Tours récents supplémentaires non encore résumés | reste |

Le bouton  de chaque tour affiche ce qui a été injecté : c'est la « mémoire de travail » du narrateur, inspectable.

## 5. Résumé progressif

```
tours bruts ──(4 tours, en gardant les 3 derniers intacts)──▶ résumé de scène (120–180 mots, embeddé)
scènes      ──(4 scènes)──────────────────────────────────▶ résumé de chapitre (150–220 mots, embeddé)
chapitre    ──(à chaque nouveau chapitre)────────────────▶ chronique réécrite (≤ 350 mots, toujours injectée)
```

Toutes les versions de la chronique sont conservées : après un retour arrière, la dernière chronique valide sur la branche est réutilisée et seul le morceau manquant est recalculé.

## 6. Évolution des personnages : détecter, proposer, valider

L'archiviste (appel JSON au modèle de mémoire, température 0,2, schéma imposé via `format`) produit trois choses. Politique d'application (`config.toml › memory`) :

| Type de changement | Traitement |
|---|---|
| Nouvelle entité nommée | créée (configurable), retirable d'un clic |
| `etat`, `lieu_actuel`, `occupants`, `proprietaire`, `fils_ouverts`, `membres`, `visuel.tags` | appliqué : ce sont des faits du texte |
| Traits, valeurs, peurs, désirs, voix, statut (mort…), rôle, alias, **relations** | **proposé** avec justification + citation, en attente dans l'onglet Propositions |
| Opération invalide ou sans effet | ignorée (validation par rejeu à blanc) |

## 7. Images

1. Sélection des personnages et lieux présents dans le passage.
2. Tags visuels canoniques (anglais) créés une fois par entité, à la création ou à la première illustration, puis **réutilisés à l'identique**.
3. Plan de scène JSON par le LLM : cadrage, action, décor, ambiance, légende FR, au plus 2 personnages.
4. Prompt = `style fixe de l'histoire, cadrage, action, (tags perso 1:1.1), (tags perso 2:1.1), tags lieu, décor, ambiance`, avec le même prompt négatif pour toute l'histoire.
5. `GpuArbiter.image()` attend la fin des appels LLM → `ollama keep_alive=0` → ComfyUI `/prompt` → `/free`.

Portraits : seed fixe par personnage, pour une image de référence stable.

## 8. Sauvegarde et versionnage

- SQLite en WAL, arbre des tours sans suppression : un retour arrière ne perd rien.
- Tous les 10 tours, et sur le bouton Réglages : `VACUUM INTO backups/story-AAAAMMJJ-HHMMSS.db` (les 20 dernières) + export `exports/` (bible, une fiche Markdown par entité, histoire, chronologie, snapshot JSON) + **commit git** dans le dossier de l'histoire. Résultat : un diff lisible de l'évolution de la bible dans le temps.

## 9. Dimensionnement (RTX 4080 Laptop 12 Go, 32 Go RAM)

| Composant | VRAM | Remarque |
|---|---|---|
| **Narrateur** gemma3:12b Q4 + 8k de contexte | ≈ 7,8 Go | 100 % GPU (`ollama ps`), ~22 tokens/s |
| **Mémoire** qwen3:14b Q4_K_M + 8k | ≈ 9,7 Go | 100 % GPU, ~18–20 tokens/s ; Ollama l'alterne avec le narrateur (pas assez de VRAM pour les deux) |
| bge-m3 | 0 | sur CPU (`num_gpu: 0`) |
| SDXL (DreamShaper XL Turbo) 1216×832, 8 steps | ≈ 7–8 Go | rendu ≈ 20 s ; le LLM est déchargé avant (stratégie `swap`) |

Choix des modèles : `docs/bench_modeles.md`. Temps mesurés sur une vraie session sans autre application sur Ollama (`docs/exemple_session.md`) :

| Étape | Temps |
|---|---|
| Scène de 650–730 tokens (gemma3:12b, chargement inclus) | 30–49 s |
| Pipeline mémoire en arrière-plan (bascule vers qwen3:14b + extraction + embeddings) | 49–79 s |
| Illustration d'un tour (plan de scène + déchargement + SDXL) | 29 s |
| Portrait | 17 s |
| « Précédemment… » | 21 s |

**VRAM partagée avec d'autres applis** : Ollama est un service unique. Si d'autres programmes locaux l'utilisent en même temps (sur cette machine, DebatBot et BiblioBot ont chargé `qwen2.5:7b` pendant les tests), les modèles se déchargent mutuellement et chaque tour peut prendre 1 à 2 minutes de plus. Pour une session d'écriture fluide, fermer ces applis.

## 10. Limites et pistes

- **Contexte 16k** : ajouter les variables d'environnement `OLLAMA_FLASH_ATTENTION=1` et `OLLAMA_KV_CACHE_TYPE=q8_0` (cache KV divisé par 2), puis `num_ctx = 16384`. Les plafonds du budget s'adaptent automatiquement.
- **Cohérence visuelle forte** : IP-Adapter FaceID ou un LoRA par personnage (nœuds ComfyUI supplémentaires) à partir du portrait de référence.
- **Prompts d'image plus fidèles** : Flux.1 schnell GGUF Q4 (plus lent, ~40–60 s).
- L'extraction peut rater un changement ou en inventer un : d'où les propositions validées à la main et l'édition manuelle des fiches (journalisée comme source `user`).
