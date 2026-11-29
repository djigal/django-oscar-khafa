# oscardropship : ce qu'il a de plus que khafa

## Contexte

Question posée : quelles fonctionnalités le projet `/workspaces/oscardropship` a-t-il en plus de khafa (`/app`) ?
C'est une analyse en lecture seule (29/11/2026) : rien n'a été modifié dans l'un ou l'autre projet.

oscardropship est un site de 2020 : 39 commits entre le 24 août et le 2 septembre 2020, sur Oscar 2.1, Django 2.2 et Wagtail 2.10. C'est surtout un **site vitrine piloté par un CMS**. Malgré son nom, il ne contient **aucune logique de dropshipping** : pas d'intégration fournisseur, pas d'import de produits, pas de transmission des commandes. Il n'a pas non plus d'API mobile.

## Fonctionnalités absentes de khafa

| # | Fonctionnalité | Où (oscardropship) | Détails |
|---|---|---|---|
| 1 | Page d'accueil modifiable dans un CMS (Wagtail) | `wagtail_pages/models.py` | Bannières avec bouton d'action, catégories, produits « spéciaux » et « vedettes », texte « À propos ». Rubriques automatiques : nouveautés (6), plus vus et meilleures ventes (10, via `analytics.ProductRecord`), 3 derniers articles du blog |
| 2 | Blog | Puput | Blog à la racine du site, derniers articles sur l'accueil |
| 3 | Newsletter | `django-newsletter` + TinyMCE | Inscription et désinscription, archives, envoi par lots de 100 (délai 60 s), inscription dans le pied de page, 28 templates |
| 4 | Réglages du site dans l'admin | `multisite/models.py` | Organisation (coordonnées, pages À propos et Contact) ; pied de page (liens, badges de confiance) ; SEO (Google Analytics, `robots.txt`, App ID et Pixel Facebook, marque dans le titre) ; identité visuelle (logo, favicon, 4 couleurs, CSS) ; réseaux sociaux |
| 5 | Données schema.org | `wagtail_pages/schemas.py` | JSON-LD `Organization` et `PostalAddress` générés depuis le réglage Organisation |
| 6 | Paiement PayPal | `custom_oscar/checkout/`, `custom_oscar/payment/` | Boutons PayPal à l'étape de paiement, modèle `PaypalOrder` (`order_id`, `details`), source « PayPal », événement « Authorised » |
| 7 | Cartes cadeaux et avoirs | `django-oscar-accounts` | Crédit client et cartes cadeaux, dashboard `shop/dashboard/accounts/` |
| 8 | Suivi de commande plus détaillé | `config/settings/base.py` | `Pending → Being processed → Shipped → Received` (ou `Cancelled`), appliqué aussi aux lignes. Khafa s'arrête à `Being processed → Complete` |
| 9 | Thème front UIkit | `templates/uikit/` | Barre de navigation fixe et adaptée au mobile, recherche et panier dans la barre, galerie lightbox, image produit fixe au défilement, variantes cliquables, produits recommandés, tag `message_to_json` |
| 10 | Outils d'admin et d'exploitation | `config/settings/` | URL d'admin aléatoire, `django-admin-honeypot`, `grappelli`, bandeau d'environnement, debug toolbar, `django-compressor`, cache Redis, emails via Mailgun (`anymail`) |
| 11 | Détails mineurs | `custom_oscar/catalogue/apps.py`, `system/models.py` | URLs `/<slug>_<pk>/` et `/collections/<slug>_<pk>/`, boutique sous `/shop/`, utilisateur `system.User` affiché sous son nom complet |

## À ne pas reprendre tel quel

- **PayPal est un prototype inachevé.** `paypal_client.py` est en syntaxe Python 2, envoie une commande d'exemple codée en dur (« T-Shirt », 230 USD) et reste en `SandboxEnvironment`. Surtout, **le serveur ne vérifie jamais le paiement** : il fait confiance à l'`order_id` posté par le navigateur. Le Stripe Checkout de khafa (webhook signé) est bien plus sûr.
- **`static/wokiee-theme/` (9,3 Mo)** : maquettes d'un thème commercial (ThemeForest). Vérifier la licence avant toute réutilisation.
- **Images des variantes** reprises du parent (`get_all_images`) : déjà dans Oscar 4.2 (`src/oscar/apps/catalogue/abstract_models.py:850`).

## Ce que khafa a en plus

API REST mobile, Stripe Checkout et cartes enregistrées, jetons qui expirent, limitation des requêtes, livraison forfaitaire, avis et listes de souhaits exposés à l'app, Oscar 4.2.2 au lieu de 2.1.

## Reprises possibles, du plus simple au plus lourd (rien n'est fait)

1. **Statuts « Expédiée » et « Reçue »** : `OSCAR_ORDER_STATUS_PIPELINE`, `OSCAR_ORDER_STATUS_CASCADE` et `OSCAR_LINE_STATUS_PIPELINE` dans `sandbox/settings.py` (vers la ligne 496). Utile au suivi des commandes dans l'app. À vérifier : les commandes existantes en `Complete`, et l'affichage des statuts dans l'app Flutter (`/workspace`).
2. **Réglages SEO et Organisation, JSON-LD** : petit modèle de réglages dans une nouvelle app `sandbox/apps/`, éditable dans l'admin Django, sans Wagtail ; balises dans le template de base du site.
3. **Newsletter** : vérifier d'abord que `django-newsletter` fonctionne avec Django 6.1 ; sinon une liste d'abonnés minimale et un envoi via le backend email existant.
4. **CMS de la page d'accueil et blog** : gros chantier (Wagtail 2.10 → 7.x, Puput probablement abandonné). Seulement si le site web compte autant que l'app.
5. **PayPal** : seulement comme second moyen de paiement, réécrit avec capture et webhook vérifiés côté serveur, sur le modèle de `sandbox/apps/stripe_checkout/`.

## Vérification (pour chaque reprise)

- Tests du projet : `cd sandbox && DEBUG=True ../.venv/bin/python manage.py test apps.api apps.stripe_checkout apps.shipping` (SQLite si Postgres n'est pas joignable).
- Si la sortie de l'API change, régénérer les fixtures Flutter dans `/workspace/test/fixtures/oscar/`.
- Suite Oscar : `.venv/bin/python -m pytest --sqlite` (en série ; 4 échecs déjà connus, liés à l'environnement : `TestConcurrentOrderPlacement` ×2 et `TestCategoryFactory` ×2).

## Sources lues

- oscardropship : `config/requirements/`, `config/settings/{base,production}.py`, `config/urls.py`, `oscardropship/{custom_oscar,multisite,wagtail_pages,system}`, `templates/`, `git log`.
- khafa : `sandbox/settings.py` (`INSTALLED_APPS`, `OSCAR_ORDER_STATUS_PIPELINE`), `sandbox/apps/api/views/`.
