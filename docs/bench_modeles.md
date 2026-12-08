# Comparatif des modèles narrateurs

Histoire `exemple-les-cendres-de-vaelmont`, tour 3, même contexte (3427 tokens estimés, mémoire incluse). GPU RTX 4080 Laptop 12 Go, `num_ctx` 8192.

**Direction** : *Dans la nuit, Mara confronte Aldric dans l'écurie : elle refuse de risquer le bûcher pour une sorcière. Aldric finit par lui avouer qu'Isaure est la fille cachée du roi mort. Mara se sent trahie qu'il lui ait menti ; elle part dans la neige en emportant la moitié de l'or, sans un mot.*

| Modèle | 1er token (chargement inclus) | tokens/s | mots | extraction JSON | résultat extraction |
|---|---|---|---|---|---|
| `qwen3:14b` | 11.7 s | 18.2 | 372 | 71 s | OK — 6 entités, 3 événements, 3 changements |
| `gemma3:12b` | 57.6 s | 22.0 | 430 | 80 s | OK — 2 entités, 1 événements, 4 changements |

> Mesures prises pendant que d'autres applications locales (DebatBot, BiblioBot) utilisaient Ollama : les temps de premier token et d'extraction incluent des rechargements de modèles dus à cette concurrence. Les tokens/s restent comparables.

## Conclusion

- **Narrateur : `gemma3:12b`**. Il suit la direction (Mara *emporte* l'or, alors que qwen3 inverse l'action), écrit une prose plus concrète et sensorielle, donne à Mara une voix plus caustique, et va ~20 % plus vite. Défauts : quelques fautes d'accord et anachronismes légers (« sac à dos »).
- **Mémoire : `qwen3:14b`**. Son extraction est plus exhaustive (entités, événements) et respecte bien le schéma JSON.
- Coût : les deux modèles ne tiennent pas ensemble dans 12 Go, Ollama les alterne après chaque tour. Pour supprimer ce coût : `memory_model = "gemma3:12b"` dans `config.toml`, au prix d'une bible un peu moins remplie.

## `qwen3:14b`

> La nuit était d’un noir absolu, teintée seulement par les quelques lueurs des lanternes extérieures qui tremblaient au vent. Dans l’écurie, le froid s’infiltrait par les fissures des murs de pierre, et le silence n’était rompu que par le souffle bruyant de Mara et celui d’Aldric, lourd de mots non dits.
>
> — Tu as menti, Aldric, dit-elle, la voix tendue comme une corde prête à casser. Tu m’as menti.
>
> Il ne bougea pas. Il regarda le sol, les mains serrées sur le manche de son épée, comme s’il cherchait un point d’appui dans la pierre.
>
> — Je n’avais pas le choix, Mara.
>
> — Tu as toujours eu le choix, répliqua-t-elle, les yeux brillants. Et tu as choisi de me cacher la vérité. De me cacher qu’elle est la fille du roi mort. Qu’elle a le Don. Que si elle est découverte, ce ne sera pas juste une punition… Ce sera la guillotine.
>
> Aldric soupira, lourdement. Il releva les yeux, et pour la première fois depuis longtemps, il sembla vulnérable.
>
> — Je ne voulais pas que tu prennes ce risque, Mara. Tu es ma sœur d’armes. Tu as toujours été mon frère. J’ai cru que c’était mieux ainsi.
>
> Mara émit un rire dur, amer.
>
> — Tu as cru ? Tu as *cru* que mentir serait une solution ? Que cacher la vérité protégerait quelqu’un ?
>
> Elle s’approcha de lui, les mains tremblantes.
>
> — Et si elle est découverte, Aldric ? Si elle se fait attraper par Corvin ou par un autre inquisiteur ? Tu crois que je serai là pour t’empêcher de brûler avec elle ?
>
> Aldric ne répondit pas. Il savait qu’elle avait raison.
>
> Mara regarda autour d’eux, comme si elle cherchait un refuge dans les murs de l’écurie. Puis elle tourna les talons.
>
> — Je dois partir, murmura-t-elle.
>
> Elle prit la poche de cuir qui pendait à sa ceinture, l’ouvrit, et en sortit une moitié de l’or qu’ils avaient reçue pour l’escorte. Elle le posa sur la table de bois, puis s’en alla sans un mot.
>
> La porte de l’écurie claqua derrière elle, et dans le silence qui suivit, Aldric resta seul avec les ombres de ses mensonges et la peur d’avoir perdu la seule personne qu’il avait jamais vraiment aimée.

## `gemma3:12b`

> Le vent hurlait dans les gouttières, secouant les fenêtres de l’écurie comme si elles allaient céder. L’odeur forte du foin et des chevaux régnait, mêlée à la fraîcheur glaciale de la nuit qui s’infiltrait par les interstices des murs de pierre. Mara se tenait dans l'ombre, appuyée contre un poteau, observant Aldric qui soignait le sabot d'un cheval hennissant. La tension entre eux était palpable, un fil invisible prêt à rompre sous le moindre faux pas.
>
> — Tu peux me regarder encore un moment, Aldric, lâcha-t-elle finalement, la voix rauque. Je suis sûre que tu as l’habitude de voir les gens se brûler pour des sorcières.
>
> Aldric releva la tête, ses yeux sombres à peine éclairés par le faible rayonnement d'une lanterne suspendue. Il ne dit rien, mais son silence était une réponse en soi.
>
> — Je n'ai jamais risqué ma vie pour une fille qui cache un secret, continua Mara, le ton acerbe. Et je ne la risquerai pas maintenant. Elle est belle, oui, et vulnérable, mais ça ne change rien au fait qu’elle pourrait nous entraîner tous les deux au bûcher.
>
> Aldric posa la éponge sur le sabot du cheval. Il avait l'air plus vieux qu'il ne l’était, fatigué, brisé par le poids des secrets qu'il portait. 
>
> — Tu sais que je ne prendrais jamais de risques inutiles, Mara.
>
> — Ah, non ? Mentir sur son identité, la traîner dans une taverne où rôdent les inquisiteurs… c’est un risque “utile” ?
>
> Aldric soupira, un son lourd et douloureux. Il se tourna vers Mara, le visage sombre.
>
> — Elle est la fille du roi.
>
> Le silence qui suivit fut assourdissant. Mara resta immobile, ses yeux fixés sur Aldric, sans exprimer aucune émotion. Puis, lentement, comme si elle ne pouvait croire ce qu'elle venait d’entendre, elle recula d'un pas.
>
> — Le… le roi ? Tu m’as menti pendant des années, Aldric. Pour ça ? 
>
> La colère, froide et silencieuse, se lisait dans ses yeux. 
>
> — Tu aurais dû me le dire. J’ai toujours été là pour toi, tu sais. Je t'ai couvert de mes propres cicatrices. Et tu m’as menti.
>
> Sans un mot supplémentaire, Mara s’éloigna, traversant l'écurie en un éclair d'ombre. Elle récupéra son sac à dos sur un cheval, puis jeta un dernier regard à Aldric, un regard plein de déception et de mépris. Le vent se leva, emportant avec lui le bruit de ses bottes dans la neige. Elle prit la moitié de l'or qu’ils avaient reçu, puis disparut dans l’obscurité glaciale, laissant derrière elle Aldric seul, face à un cheval hennissant et à une vérité amère.
