# Déplacer les plans du projet dans `.claude/plans/` (numérotés)

## Contexte
Les plans sont tous dans `~/.claude/plans/`, mélangés avec ceux d'autres projets. On range ceux de ce projet dans `.claude/plans/` du dépôt, avec un numéro en tête du nom, dans l'ordre chronologique.

## Plans trouvés dans `~/.claude/plans/`
| Fichier | Date | Projet |
|---|---|---|
| `starry-finding-castle.md` | 2026-11-04 | **ce projet** (007 recherche + favoris) |
| `functional-munching-taco.md` | 2026-11-06 | **ce projet** (nom « Khafa Shop ») |
| `lovely-forging-peach.md` | 2026-11-02 | autre (cheatsheet Python) — on n'y touche pas |
| `rustling-wondering-rainbow.md` | 2026-11-10 | autre (skill update-cheatsheet) — on n'y touche pas |

Ce plan-ci (`tous-les-plans-se-effervescent-oasis.md`) n'est pas déplacé.

## Étapes
1. `mkdir -p .claude/plans`
2. Déplacer (`mv`) en numérotant par date :
   - `~/.claude/plans/starry-finding-castle.md` → `.claude/plans/001-starry-finding-castle.md`
   - `~/.claude/plans/functional-munching-taco.md` → `.claude/plans/002-functional-munching-taco.md`
3. Les plans suivants prendront 003, 004, …

## Vérification
- `ls .claude/plans` montre `001-…` et `002-…`
- `ls ~/.claude/plans` ne contient plus que les deux plans des autres projets (+ celui-ci)
- `git status` : les deux fichiers apparaissent en non suivis (pas de commit sans ta demande)
