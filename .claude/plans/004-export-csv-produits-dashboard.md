# Export CSV des produits depuis les bulk actions du dashboard

## Contexte

Le catalogue de prod contient 201 produits (les produits de démo d'Oscar), et le dashboard ne permet pas de les extraire. On veut une action « Exporter les produits (CSV) » dans le menu des actions groupées de la liste des produits (`/dashboard/catalogue/`). Elle exporte les produits cochés. Pour exporter **tous** les produits, il suffit de cocher la page puis de cliquer sur « Sélectionner les N produits » : ce lien existe déjà (`select_across=1`) et applique les filtres de la liste.

Ce que le code permet déjà (vérifié) :
- `BulkEditMixin.post` (`src/oscar/views/generic.py:147-177`) appelle `action.execute(request, objects)` et renvoie directement la réponse si c'est un `HttpResponseBase`. Une action en une étape (`BulkAction`, sans page de confirmation) peut donc renvoyer le fichier.
- `ProductBulkActionMixin.get_actions()` (`src/oscar/apps/dashboard/catalogue/mixins.py:42`) fusionne `actions` (vide) et `intermediate_actions`. Il suffit de remplir `actions`.
- Le class loader résout `dashboard.catalogue.*` à partir du label **`dashboard`** (`_find_registered_app_name`, `src/oscar/core/loading.py:183`). Il faut donc forker l'app `dashboard`, comme le fait `tests/_site/apps/dashboard/apps.py`. Inutile de forker `catalogue_dashboard`.

## Implémentation

Branche `feature/dashboard-export-produits` depuis `master`.

### 1. Fork léger de l'app dashboard (`sandbox/apps/dashboard/`)
- `__init__.py`
- `apps.py` : `class DashboardConfig(apps.DashboardConfig): name = "apps.dashboard"`. Le label `dashboard` est conservé, il n'y a ni modèle ni migration.
- `catalogue/__init__.py`
- `sandbox/settings.py` (vers la ligne 309) : remplacer `'oscar.apps.dashboard.apps.DashboardConfig'` par `'apps.dashboard.apps.DashboardConfig'`.

### 2. L'action (`sandbox/apps/dashboard/catalogue/bulk_actions.py`)
Elle reprend `from oscar.apps.dashboard.catalogue.bulk_actions import *`, pour que les autres actions restent chargeables depuis ce module, et ajoute `ExportProductsCsvAction(BulkAction)` :
- `label = _("Export products (CSV)")`.
- **Périmètre** : les produits sélectionnés et leurs variantes (`Q(pk__in=…) | Q(parent_id__in=…)`, sur le modèle de `views.py:236`). Pour un utilisateur partenaire (non staff), le résultat est restreint par `partner_product_visibility_q`, comme dans `BaseSetProductsPublicStatusAction`.
- **Une ligne par produit et par stockrecord** (une ligne avec les champs partenaire vides si le produit n'a pas de stockrecord), triée parent puis variantes. Colonnes, avec une ligne d'en-tête :
  `id, upc, structure, parent_upc, title, product_class, categories (chemins « A > B » séparés par « | »), is_public, partner, partner_sku, price, currency, num_in_stock, num_allocated, image_url (première image, URL absolue), date_updated, description`.
- **Format** : UTF-8 avec BOM et séparateur `;`, pour qu'Excel en français l'ouvre directement. Nom du fichier : `produits-AAAAMMJJ-HHMM.csv`.
- **Volume** : `StreamingHttpResponse` alimenté par un générateur (`csv.writer` sur un buffer de type « Echo »). Requête avec `select_related("parent", "product_class")`, `prefetch_related("stockrecords__partner", "categories", "images")` et `.iterator(chunk_size=500)`.
- **Sécurité** : contre l'injection de formules CSV, une cellule qui commence par `= + - @ \t \r` est préfixée par `'`.

### 3. Le mixin (`sandbox/apps/dashboard/catalogue/mixins.py`)
Il reprend `from oscar.apps.dashboard.catalogue.mixins import *` et ajoute `class ProductBulkActionMixin(core.ProductBulkActionMixin): actions = {"export_products_csv": ExportProductsCsvAction()}`. Les actions en deux étapes restent celles d'Oscar. `ProductListView` charge ce mixin via `get_classes` (`views.py:75`) : aucune vue n'est à modifier.

### 4. Traduction
`sandbox/apps/dashboard/locale/fr/LC_MESSAGES/django.po` et `.mo` : « Export products (CSV) » → « Exporter les produits (CSV) », sur le modèle de `sandbox/apps/order/locale/`.

### 5. Doc
Une ligne dans `CLAUDE.md`, section Khafa : fork `apps/dashboard`, action d'export, format du CSV.

## Vérification

Tests dans `sandbox/apps/dashboard/tests.py` (Django `TestCase`, client connecté en staff, factories `oscar.test.factories`) : POST sur `reverse("dashboard:catalogue-product-list")` avec `action=export_products_csv`. Ils vérifient :
- 2 produits cochés → `text/csv`, `Content-Disposition` attachment, en-tête et 2 lignes ;
- un parent coché → ses variantes sont exportées ;
- `select_across=1` avec un filtre de recherche → tout le résultat filtré, pages comprises ;
- un utilisateur partenaire ne reçoit que ses produits ;
- un titre `=HYPERLINK(...)` sort préfixé par `'` ;
- aucune sélection → redirection avec le message d'erreur existant ;
- les actions d'Oscar (rendre public, prix) apparaissent toujours dans le menu.

Commandes :
- `cd sandbox && DEBUG=True ../.venv/bin/python manage.py test apps.dashboard apps.api apps.stripe_checkout`
- `.venv/bin/python -m pytest --sqlite tests/functional/dashboard/test_catalogue.py` : le fork ne doit rien casser côté Oscar.
- À la main : `sandbox/manage.py runserver`, `/dashboard/catalogue/`, cocher, « Sélectionner les 201 produits », exporter, puis ouvrir le fichier dans LibreOffice ou Excel (accents, `;`, variantes des T-shirts).

Après validation : renommer ce plan en `.claude/plans/004-export-csv-produits-dashboard.md` (`git mv`). Un commit par étape logique (fork, action et tests, traduction, doc).
