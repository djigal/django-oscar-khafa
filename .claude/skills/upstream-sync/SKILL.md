---
name: upstream-sync
description: Compare le fork khafa avec le dépôt officiel django-oscar (github.com/django-oscar/django-oscar) — nouveaux commits, version, migrations, ruptures de compatibilité, conflits de fusion, impact sur sandbox/ (apps forkées, templates surchargés, réglages, API) — puis propose ou fait la mise à jour. Utilise ce skill dès que l'utilisateur demande s'il y a eu des évolutions dans django-oscar depuis son fork, s'il faut se mettre à jour, de comparer avec upstream / le repo d'origine / le repo officiel, de « synchroniser le fork » ou de fusionner upstream, même sans dire « upstream ».
---

# Comparer le fork avec django-oscar upstream

Le dépôt `origin` est le fork de l'utilisateur (`djigal/django-oscar-khafa`), pas django-oscar. La référence est le remote `upstream` → `https://github.com/django-oscar/django-oscar.git` (le script l'ajoute s'il manque).

## 1. Lancer l'analyse

```bash
.claude/skills/upstream-sync/scripts/compare.sh            # master vs upstream/master
.claude/skills/upstream-sync/scripts/compare.sh <branche>  # une autre branche locale
```

Le script est en lecture seule : il récupère upstream, ne fusionne rien. Il affiche, par section :
point de fork et versions, commits upstream, fichiers changés, migrations, notes de version, `defaults.py`, fichiers modifiés des deux côtés, simulation de fusion (`git merge-tree`), impact sur ce que `sandbox/` surcharge, autres branches upstream actives.

Si « Up to date », le dire en une ligne et s'arrêter.

## 2. Approfondir ce qui compte

Pour chaque commit upstream, lire le diff (`git show <sha>`) quand le résumé ne suffit pas à dire ce qu'il change. Regarder en priorité :

- **Migrations** dans une app que le sandbox a forkée (`sandbox/apps/shipping` a ses migrations copiées) : il faudra les reporter à la main ou par `makemigrations`, sinon le modèle forké diverge.
- **Ruptures de compatibilité** (notes de version, réglages renommés/supprimés dans `defaults.py`) : chercher l'ancien nom dans `sandbox/settings.py` et `.env*`.
- **Templates surchargés** (`sandbox/templates/oscar/…`) marqués CHANGED : comparer `git diff <fork-point> upstream/master -- src/oscar/templates/<chemin>` et dire quoi reporter dans la surcharge.
- **Apps cœur utilisées par l'API** (basket, checkout, order, partner, catalogue, customer, search, offer, voucher) : vérifier que `sandbox/apps/api/` et `sandbox/apps/stripe_checkout/` (notamment `OrderPlacementMixin`, `get_cart`, la stratégie) n'appellent pas une méthode modifiée ou supprimée.
- **Fichiers modifiés des deux côtés** ou conflits : en principe aucun, le projet ne touche pas `src/oscar/` ; s'il y en a, les signaler en premier.
- Compatibilité **django-oscar-api 3.3** si upstream change de version mineure/majeure (vérifier la version d'Oscar supportée par oscarapi sur PyPI si besoin).

## 3. Rendre compte (en français)

Court, dans cet ordre :
1. Verdict en une phrase : rien de neuf / N commits, version X → Y, risque nul / faible / à traiter.
2. Tableau des commits upstream (date, sha, ce que ça change concrètement pour le shop).
3. Impact sur le fork : conflits, migrations, réglages, templates, API — seulement ce qui s'applique.
4. Recommandation (fusionner ou attendre) et commandes.

## 4. Mise à jour (seulement si l'utilisateur la demande)

Ne jamais fusionner ni pousser sans demande explicite. Si demandé :

```bash
git switch -c chore/upstream-sync-<version> master
git merge upstream/master          # merge, pas rebase : l'historique de master est partagé
pytest --sqlite <tests des zones touchées>
cd sandbox && ./manage.py makemigrations --check --dry-run && ./manage.py test apps.api apps.stripe_checkout
```

Si le serveur de dev tourne sous Docker, les tests du sandbox se lancent dans le conteneur. Reporter les échecs tels quels. Pousser ou ouvrir une PR uniquement sur demande.

## Pièges

- Ne jamais afficher `git remote -v` : l'URL d'`origin` a pu contenir un jeton GitHub. Utiliser `git remote get-url upstream`.
- Les tags `*-jenkins-*` d'upstream sont des builds CI, pas des releases ; la version réelle est `VERSION` dans `src/oscar/__init__.py`.
- La branche par défaut d'upstream est `master` ; les branches de release s'appellent par numéro (ex. `upstream/3.2.2`).
