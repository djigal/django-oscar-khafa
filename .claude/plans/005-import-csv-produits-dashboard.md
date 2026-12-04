# Import CSV des produits depuis le dashboard

## Contexte

L'export CSV (plan 004, `ExportProductsCsvAction` dans `sandbox/apps/dashboard/catalogue/bulk_actions.py`) sort les produits au format `;`, UTF-8 avec BOM, une ligne par produit et stockrecord (ex. `backups/produits-20261201-2042.csv`). Ce plan ajoute le chemin inverse : on importe un fichier de ce format, les produits qui existent déjà sont mis à jour et les autres sont créés. Un bouton « Importer des produits (CSV) » est placé à côté du menu des actions groupées de la liste des produits.

Décisions prises avec Ousmane :
- **Clé de rapprochement** : l'UPC s'il est rempli, sinon la colonne `id`. Si aucun produit ne correspond, la ligne est une création.
- **Images** : seules les URLs qui pointent vers les médias de ce site (`MEDIA_URL`) sont prises, et elles sont rattachées au fichier déjà stocké. Les URLs externes ne sont jamais téléchargées (pas de SSRF, pas de timeout) et sont signalées comme avertissements.
- **Déroulé** : un aperçu sans écriture (créés / mis à jour / erreurs par ligne), puis « Confirmer l'import ». La confirmation applique tout en une transaction (tout ou rien).
- **Référentiels** : les catégories « A > B > C » sont créées si besoin. Une classe de produit, un partenaire ou une option inconnus mettent la ligne en erreur.

## Ce qui existe et sera réutilisé

- `create_from_breadcrumbs` (`src/oscar/apps/catalogue/categories.py:42`) crée la hiérarchie de catégories.
- `Product.clean()` (`abstract_models.py:566`) valide la structure (standalone / parent / child). On passe par `full_clean()`, qui vérifie aussi l'unicité de l'UPC.
- `product.attr.<code> = valeur` puis `Product.save()` (`abstract_models.py:636`) enregistre les attributs et les valide (`product_attributes.py:203`).
- Dans l'export : `columns`, `MULTI_SEPARATOR`, `ATTRIBUTE_PREFIX` et `FORMULA_PREFIXES`. L'import les importe pour garder le même format des deux côtés.
- Le class loader résout `dashboard.catalogue.*` par le label `dashboard`, déjà forké. Pour ajouter une URL, il faut en plus une sous-classe de `CatalogueDashboardConfig` (`src/oscar/apps/dashboard/catalogue/apps.py`), dont le label `catalogue_dashboard` reste inchangé : `DashboardConfig` la retrouve par `apps.get_app_config("catalogue_dashboard")`.

## Implémentation

Branche `feature/dashboard-import-produits` depuis `master`.

### 1. Le moteur d'import : `sandbox/apps/dashboard/catalogue/importers.py`

Le code est indépendant de la vue, pour être testable sans HTTP. Il expose `ProductCsvImporter(user).run(content: bytes, dry_run: bool) -> ImportReport`.

- **Lecture** : décodage `utf-8-sig`, avec repli sur `cp1252` (Excel FR « CSV point-virgule »). Le séparateur est détecté sur l'en-tête (`;` ou `,`). Le `'` ajouté par `neutralise` à l'export est retiré quand la suite commence par un `FORMULA_PREFIXES`. Limites : 5 Mo et 2 000 lignes, pour rester sous les 60 s de nginx.
- **En-tête** : `title` est obligatoire, ainsi que `upc` ou `id`. Une colonne inconnue est ignorée avec un avertissement. **Une colonne absente laisse le champ inchangé** (on peut importer un fichier partiel, ex. `upc;price;num_in_stock`). Une colonne présente mais vide efface le champ, ce qui rend l'aller-retour export → édition → import fidèle.
- **Colonnes ignorées à l'import** : `id` (sert seulement au rapprochement), `date_created`, `date_updated`, `rating` (calculé à partir des avis) et `num_allocated` (géré par les commandes : l'écraser fausserait le stock réservé).
- **Regroupement** : les lignes qui portent la même clé forment un produit (une ligne par stockrecord). Les champs produit viennent de la première ligne ; si une ligne suivante les contredit, c'est un avertissement. Ordre de traitement : standalone et parents, puis enfants (`parent_upc` se résout dans le fichier ou en base), puis une dernière passe pour `recommended_products` (par UPC, sinon par id), puisqu'ils peuvent viser des produits créés par le même fichier.
- **Champs** :
  - `code`, `structure`, `title`, `slug` (recalculé s'il est vide), `is_public`, `is_discountable` (`1`/`0`), `priority`, `meta_title`, `meta_description`, `description`.
  - `product_class` : retrouvée par son nom ; obligatoire pour créer un produit standalone ou parent, et vide pour un enfant.
  - `categories` : chaînes `A > B` séparées par ` | `, qui remplacent l'ensemble des catégories du produit.
  - `product_options` : retrouvées par leur nom, elles doivent exister.
  - `attr:<code>` : l'attribut doit appartenir à la classe du produit. Une option ou une option multiple se retrouve par son libellé. Un attribut fichier ou image est ignoré avec un avertissement (même règle que pour les images).
  - **Stock** : `partner` (retrouvé par son nom, il doit exister), `partner_sku`, `price`, `currency` (`OSCAR_DEFAULT_CURRENCY` si vide), `num_in_stock`, `low_stock_threshold`. Le stockrecord est mis à jour ou créé sur `(produit, partenaire)`. Une ligne sans partenaire ne touche pas au stock.
  - `images` : une URL dont le chemin commence par `MEDIA_URL` et dont le fichier existe dans `default_storage` est ajoutée si le produit ne l'a pas encore, dans l'ordre du fichier. Les images déjà présentes ne sont jamais supprimées, car la suppression efface le fichier.
- **Erreurs** : elles sont collectées par ligne (numéro de ligne du fichier, UPC, message), puis `full_clean()` est appelé sur chaque produit. Le tout s'exécute dans `transaction.atomic()`. En `dry_run`, ou si une erreur est trouvée, on fait `transaction.set_rollback(True)` : l'aperçu vient donc d'un vrai passage en base, contraintes comprises, puis il est annulé.
- **Rapport** : `created`, `updated`, `errors` et `warnings`, avec pour chaque produit l'UPC, le titre et l'action prévue.

### 2. Index de recherche pendant l'import

Le projet indexe en temps réel (`HAYSTACK_SIGNAL_PROCESSOR = RealtimeSignalProcessor`, `settings.py:374`). Sans précaution, l'aperçu annulé laisserait dans Whoosh des produits qui n'existent pas. On ajoute `sandbox/apps/search_signals.py` : `DeferrableSignalProcessor(RealtimeSignalProcessor)` et un context manager `defer_indexing()`, basé sur un thread-local (les workers gunicorn sont `gthread`, donc un `teardown()` global gênerait les autres requêtes). Pendant l'import, `handle_save` / `handle_delete` sont seulement notés. En `dry_run`, cette liste est jetée. À l'import réel, `transaction.on_commit` met l'index à jour pour les produits touchés, en un seul `update`. Le réglage de `settings.py` pointe vers cette classe.

### 3. Vue, URL et permissions

- `sandbox/apps/dashboard/catalogue/views.py` : `ProductImportView` (FormView).
  - GET : formulaire d'envoi (`forms.ProductImportForm`, `FileField` avec extension `.csv` et taille max).
  - POST avec fichier : `run(dry_run=True)`. Le contenu est mis en cache (`cache.set("product-import:<uuid4>", {"user": pk, "content": bytes}, 3600)` : c'est le cache partagé entre workers, `settings_prod.py:39`), puis la page d'aperçu s'affiche.
  - POST `confirm` + `token` : le contenu est relu depuis le cache (404 si le jeton est absent ou appartient à un autre utilisateur), puis `run(dry_run=False)`. En cas de succès, la clé est supprimée, un message « N créés, N mis à jour » s'affiche et on redirige vers la liste. En cas d'erreur (si la base a changé depuis l'aperçu), l'aperçu est réaffiché.
- `sandbox/apps/dashboard/catalogue/apps.py` : `CatalogueDashboardConfig(core)`, avec `name = "apps.dashboard.catalogue"`. Elle ajoute `path("products/import/", ..., name="catalogue-product-import")` dans `get_urls()`, et `"catalogue-product-import": DashboardPermission.get("catalogue", "view_product", "add_product", "change_product")` dans `permissions_map`, **sans** `partner_dashboard_access` : un partenaire ne peut ni créer de classes ni toucher aux autres partenaires, donc l'import est réservé au staff.
- `sandbox/settings.py:313` : remplacer `'oscar.apps.dashboard.catalogue.apps.CatalogueDashboardConfig'` par `'apps.dashboard.catalogue.apps.CatalogueDashboardConfig'`.

### 4. Templates

- `sandbox/templates/oscar/dashboard/catalogue/product_list.html` (déjà surchargé) : surcharge du bloc `bulk_actions_select`, avec `{{ block.super }}` suivi d'un lien-bouton « Importer des produits (CSV) » vers `dashboard:catalogue-product-import`, affiché seulement si `request.user.is_staff`. Le bouton est visible même s'il n'y a aucun produit, sinon il faudrait le mettre hors du bloc `{% if actions %}` ; à vérifier au rendu, et à placer dans `create_product` si la liste est vide.
- `sandbox/templates/oscar/dashboard/catalogue/product_import.html` : il étend le layout du dashboard et contient le formulaire d'envoi, puis l'aperçu (compteurs, tableau des produits et action prévue, erreurs en rouge, avertissements) et le bouton « Confirmer l'import », désactivé s'il y a des erreurs.

### 5. Traductions et doc

- `sandbox/apps/dashboard/locale/fr/LC_MESSAGES/django.po` et `.mo` : les nouvelles chaînes.
- `CLAUDE.md`, section Khafa, puce Dashboard : l'import (clé UPC/id, aperçu puis transaction, images locales seulement, colonnes ignorées, index différé, staff seulement).
- Renommer ce plan en `.claude/plans/005-import-csv-produits-dashboard.md` (`git mv`).

### Commits (atomiques)
1. `feature(search): diffère l'indexation Haystack pendant un import`
2. `feature(dashboard): importe les produits depuis un CSV au format de l'export`
3. `feature(dashboard): ajoute le bouton d'import à la liste des produits`
4. `docs(dashboard): documente l'import CSV des produits`

## Vérification

- Tests `sandbox/apps/dashboard/tests.py` (nouvelle classe `ProductCsvImportTest`), plus `apps/tests_search_signals.py` :
  - **aller-retour** : on exporte des produits, on modifie le titre, le prix et le stock dans le CSV, on réimporte ; les produits sont mis à jour, sans doublon ni changement de `num_allocated`.
  - création d'un produit standalone, d'un parent avec ses enfants (enfant listé avant le parent dans le fichier), et des catégories manquantes ;
  - rapprochement par UPC prioritaire sur l'id (un id qui pointe vers un autre produit ne doit pas l'écraser) ;
  - erreurs : classe, partenaire ou option inconnus, UPC en double, prix invalide. Rien n'est écrit et les lignes sont numérotées ;
  - l'aperçu n'écrit rien en base et n'indexe rien. La confirmation indexe après le commit ;
  - images : une URL `/media/...` existante est rattachée ; une URL externe donne un avertissement et aucune requête réseau (mock de `urlopen`/`requests`) ;
  - fichier en cp1252 séparé par `,` ; cellule `'=...` restaurée en `=...` ;
  - sécurité : un utilisateur partenaire reçoit 403 sur l'URL et ne voit pas le bouton ; le jeton d'un autre utilisateur donne 404 ; un jeton expiré renvoie au formulaire avec un message.
- Lancer `cd sandbox && ./manage.py test apps.dashboard apps.tests_search_signals apps.api` (l'API lit les mêmes produits).
- `make lint` sur les fichiers touchés (black).
- À la main : `sandbox/manage.py runserver`, puis dans `/dashboard/catalogue/` importer `backups/produits-20261201-2042.csv` (20 mises à jour attendues, 0 création), puis une copie avec un nouvel UPC (1 création), et vérifier la recherche `/api/products/?q=` sur le nouveau titre.
