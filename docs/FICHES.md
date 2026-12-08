# Format des fiches (bible narrative)

Chaque fiche est un objet JSON au schéma fixe (`narrationbot/bible.py › TEMPLATES`), affiché en fiche lisible dans l'onglet **Bible** et exporté en Markdown dans `stories/<histoire>/exports/fiches/`.

## Types et champs

### Personnage

| Champ | Type | Contenu |
|---|---|---|
| `nom`, `alias` | texte, liste | Nom canonique, surnoms, titres (servent à reconnaître les mentions dans le texte) |
| `role` | `protagoniste` · `principal` · `secondaire` · `figurant` | Les protagonistes sont toujours injectés dans le contexte |
| `statut` | `vivant` · `mort` · `disparu` · `inconnu` | Changement toujours **proposé**, jamais appliqué d'office |
| `resume` | texte | 1–2 phrases : qui il est pour l'histoire |
| `apparence` | texte | Description narrative (français) |
| `visuel.tags`, `visuel.seed` | texte, entier | Tags SDXL canoniques (anglais) réutilisés dans chaque image + seed des portraits |
| `traits`, `valeurs`, `peurs`, `desirs` | listes | Psychologie : évolue par propositions validées |
| `voix` | texte | Façon de parler (registre, tics, jurons) : garde des dialogues cohérents |
| `relations` | liste de `{cible, nature, attitude −3…+3, note}` | Relations dirigées (A → B peut différer de B → A) |
| `etat` | texte | Blessures, possessions, situation : mis à jour automatiquement |
| `lieu_actuel` | texte | Mis à jour automatiquement ; fait remonter la fiche du lieu dans le contexte |
| `secrets` | liste | Connus du narrateur, révélés seulement si la scène le justifie |
| `notes` | texte | Libre, pour l'auteur |

### Lieu
`nom`, `alias`, `type`, `region`, `resume`, `description`, `atmosphere`, `visuel`, `etat`, `occupants[]`, `secrets[]`, `notes`

### Faction
`nom`, `alias`, `resume`, `objectifs[]`, `chef`, `membres[]`, `relations[]`, `etat`, `secrets[]`, `notes`

### Objet
`nom`, `alias`, `resume`, `description`, `proprietaire`, `proprietes[]`, `visuel`, `etat`, `secrets[]`, `notes`

### Arc narratif
`nom`, `alias`, `statut` (`ouvert` · `resolu` · `abandonne`), `importance` 1–5, `resume`, `enjeux`, `personnages[]`, `fils_ouverts[]` (questions en suspens), `resolution`, `notes`

### Lore (règle du monde)
`nom`, `alias`, `resume`, `contenu`, `certitude` (`canon` · `rumeur` · `legende`), `notes`

## Opérations d'évolution

Une fiche n'est jamais réécrite en bloc. Chaque modification est une opération datée par un tour :

```json
{"op": "set",      "champ": "etat",        "valeur": "épaule entaillée, sans monture"}
{"op": "add",      "champ": "traits",      "valeur": "méfiant"}
{"op": "remove",   "champ": "fils_ouverts","valeur": "Qui a payé l'escorte ?"}
{"op": "relation", "cible": "Aldric", "nature": "confiance brisée", "attitude": -2, "note": "il lui a menti sur Isaure"}
{"op": "set",      "champ": "visuel.tags", "valeur": "woman, 30s, red braid, scarred chin, patched gambeson"}
```

L'interface affiche ces opérations en clair : « + Traits : méfiant », « Relation avec Aldric, « confiance brisée », attitude −2 — il lui a menti sur Isaure ».

## Exemple de fiche exportée

```markdown
# Mara « la Caustique »
*Personnage — principal — vivant*

> Sœur d'armes d'Aldric depuis la Guerre des Cendres, mercenaire pragmatique.

## Apparence
Grande, tresse rousse, menton balafré, gambison rapiécé.

## Traits
- pragmatique
- caustique
- méfiante

## Voix
Phrases sèches, ironie constante, jure en patois des marches.

## État actuel
Partie dans la neige avec la moitié de l'or.

## Visuel (prompt image)
`woman, 30s, tall, red braid, scarred chin, patched gambeson, short sword` — seed 1846613920

## Relations
| Avec | Nature | Attitude | Note |
|---|---|---|---|
| Aldric de Vaelmont | confiance brisée | ▼▼ (-2) | il lui a menti sur Isaure |

## Évolution
- **Tour 0** (extraction) : Création de la fiche — Apparition au tour 0
- **Tour 3** (extraction) : + Traits : méfiante ; Relation avec Aldric de Vaelmont, « confiance brisée », attitude -2 — Aldric lui a caché l'identité d'Isaure
- **Tour 3** (extraction) : État actuel → « Partie dans la neige avec la moitié de l'or »
```
