# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Django Oscar: a domain-driven e-commerce framework for Django, distributed as the `django-oscar` package (source in `src/oscar/`). Supported matrix (CI): Python 3.10–3.14, Django 4.2 / 5.2 / 6.0.

### Khafa project

This fork (Oscar 4.2.1) runs the khafa shop: the site is `sandbox/` (settings via env, Postgres, prod behind host nginx, see `docker-compose.prod.yml`). It is also the **backend of the Flutter mobile app** (`/workspace`), which is migrating here from WooCommerce:
- REST API via **django-oscar-api** 3.3 (DRF), mounted at `/api/` in `sandbox/urls.py`, **outside** `i18n_patterns`
- Mobile overrides in `sandbox/apps/api/` (`OSCARAPI_OVERRIDE_MODULES = ['apps.api']`): product list (paginated: `?page=`, `?page_size=`) and detail with inline price and availability, `?category=<id>` filter (descendants included), `?q=<words>` search through **Haystack** (the website's `ProductIndex`, every word required, start of a title word enough, most relevant first, intersected with the browsable queryset: `search_products` in `views/product.py`; engine `apps.whoosh_backend.LockWaitingWhooshEngine`, whose `remove` and `clear(models)` wait up to 10 s for the index lock held by another worker (stock Haystack fails, only logs it, and a deleted product stays in the index), tests `apps.tests_whoosh_backend`; tests use a temporary Whoosh index, see `MobileProductSearchTest`), categories with `id`/`parent_id`/`has_children` and `?parent=<id>`
- Mobile auth: DRF token (`Authorization: Token <t>`) from `/api/auth/token/` (email as `username`, via `EmailBackend`; `ThrottledObtainAuthToken` in `sandbox/apps/api/views/auth.py`, scope `login` = `API_LOGIN_RATE`, 10/minute); `POST /api/auth/logout/` deletes the token sent (`Logout`, 204, 401 without token); tokens expire after `API_TOKEN_TTL_DAYS` days without use (`apps/api/authentication.py` `ExpiringTokenAuthentication`, in `DEFAULT_AUTHENTICATION_CLASSES` and in the views that set their own classes: cart, checkout, payment methods, logout; a used token is moved forward at most once a day; an expired one is deleted and answers 401 "Token has expired.", on public endpoints too (the deletion survives `ATOMIC_REQUESTS` thanks to `exception_handler` in the same module, `REST_FRAMEWORK["EXCEPTION_HANDLER"]`); signing in again gives a new token; `0`, the default, turns the expiry off); registration via `/api/register/` (`OSCARAPI_ENABLE_REGISTRATION`; `RegistrationView` overridden in `sandbox/apps/api/views/login.py` through `OSCARAPI_OVERRIDE_MODULES`, scope `register` = `API_REGISTER_RATE`, 5/hour); `GET /api/login/` returns the signed-in user for the app profile (`OSCARAPI_EXPOSE_USER_DETAILS`, `OSCARAPI_USER_FIELDS`, both overridable by env); order history via `/api/orders/` (+ `id`, `OSCARAPI_ORDER_FIELDS`) and `/api/orders/<id>/lines/` (+ `title`, `OSCARAPI_ORDERLINE_FIELDS`), both lists set to the oscarapi 3.3 defaults plus these fields; product reviews (not in oscarapi) in `sandbox/apps/api/views/review.py`, routed by `sandbox/apps/api/urls.py` (included before `oscarapi.urls`): `products/<id>/reviews/` (GET approved / POST as the user) and `reviews/mine/`; products get `reviews_count` (annotated in the product views); account settings in `sandbox/apps/api/views/account.py`: `account/` (GET / PATCH first and last name, email read-only) and `account/password/` (POST `old_password`, `new_password1`, `new_password2` through Django's `PasswordChangeForm`, 204, the token stays valid) and `account/password-reset/` (POST `email`, Oscar's `PasswordResetForm` emails the website reset link, always 204, `ScopedRateThrottle` scope `password_reset` = `API_PASSWORD_RESET_RATE`, client IP behind `API_NUM_PROXIES` proxies; links use `OSCAR_URL_SCHEMA`, https by default; real emails need `EMAIL_HOST`, otherwise they are printed on the console); app basket in `sandbox/apps/api/views/cart.py` (`cart/`, `cart/lines/`, `cart/vouchers/`, answers the whole priced basket, checks the stock on add and quantity changes, guest basket from the session merged into the user basket when the token comes with the session cookie; it never saves the session mid-request, see `get_cart`)
- Prod serving: gunicorn with threaded workers (`gthread`), settings in `docker/prod/gunicorn.conf.py` (`GUNICORN_WORKERS` 3, `GUNICORN_THREADS` 4, timeouts, `max_requests`, all from the env; `stop_grace_period: 35s` in `docker-compose.prod.yml` stays above `GUNICORN_GRACEFUL_TIMEOUT`); `docker/prod/entrypoint.sh` prepares the site only before `gunicorn`, through `manage.py prepare_site` (`sandbox/apps/deploy/`, one Django start, every step idempotent: migrate unless `RUN_MIGRATIONS=false`, missing image, default sandbox accounts disabled, first admin from `DJANGO_SUPERUSER_*`, demo data with `LOAD_SANDBOX_DATA`, search index when empty, legal pages; tests `./manage.py test apps.deploy`), so `docker compose run --rm web python manage.py <cmd>` starts straight away (`BOOTSTRAP=true`/`false` forces or skips it); health check: `GET /healthz/` (`apps/health.py`, outside `i18n_patterns` and `ATOMIC_REQUESTS`: 200 when Django reaches the database, 503 otherwise) called by `docker/prod/healthcheck.py` with a Host from `ALLOWED_HOSTS`; tests `./manage.py test apps.tests_health`; `settings_prod.py` shares one cache between the workers (`CACHE_URL`, files in `/tmp/django_cache` by default; Redis for several containers) so that the API throttles count across workers; logs at `LOG_LEVEL` (INFO by default) with `disable_existing_loggers` off, otherwise Django silences gunicorn's access log (client IP from nginx's `X-Real-IP`, duration in ms; `AccessLogger` in `gunicorn.conf.py` leaves out the successful health checks: `/healthz/` without `X-Real-IP` answered 200). Assets of the image built with Node 24 (dev and CI still use Node 20). Never the database cache: with `ATOMIC_REQUESTS`, DRF rolls back on handled errors and refused logins would not be counted
- `settings_prod.py` keeps `USE_X_FORWARDED_HOST = False`: the host nginx sets `Host` but not `X-Forwarded-Host`, which would then come from the client and go into the absolute URLs (Stripe return URLs). Tested in its own process: `./manage.py test apps.tests_prod_settings`
- Settings defaults are safe: `DEBUG` is off unless the env sets `DEBUG=True` (the dev `docker-compose.yml` does), and without `SECRET_KEY` the server refuses to start outside debug (`ImproperlyConfigured`); the prod `.env.prod` must define `SECRET_KEY`
- Payment: **Stripe Checkout** in `sandbox/apps/stripe_checkout/` (routed in `apps/api/urls.py` before oscarapi, whose `checkout/` places unpaid orders): `checkout/` GET totals / POST freezes the basket (from `get_cart`) and opens a Stripe session (`StripeCheckout` row: basket, user, email, address JSON with the country code, pre-generated order number, amount); the order is placed **only once paid**, by the webhook `checkout/stripe/webhook/` (`stripe.Webhook.construct_event`, `STRIPE_WEBHOOK_SECRET`) or by `checkout/<session_id>/` polling Stripe, once (`select_for_update` on the row) via `OrderPlacementMixin` without request (payment source "Stripe", event "Paid", confirmation email on commit); `checkout.session.expired` / `checkout/<session_id>/cancel/` thaw the basket (a guest gets it back in their session). Stripe lines = basket lines after discounts + delivery, one "Order N" line if they do not add up. Safety: only the user (or, for a guest, the Django session stored in `StripeCheckout.session_key`) may follow or cancel a checkout (`services.can_access`, 404 otherwise); `create_checkout` locks the basket row (`select_for_update`) and refuses a basket no longer open, so a double tap cannot open two payable sessions; a paid session whose order cannot be placed becomes status `attention` (basket kept frozen, `error` stored, `ADMINS` emailed once, webhook answers 500 so Stripe retries, the status poll retries, admin action "Place the order again"; the app sees `paid`); a delayed payment refused (`checkout.session.async_payment_failed`, or the poll seeing the expanded PaymentIntent `requires_payment_method`/`canceled`) becomes `failed` and thaws the basket (the app treats it like a cancel); a paid amount or currency different from the order total still places the order but adds a "Warning" `OrderNote` and emails `ADMINS` (`amount_paid` keeps what Stripe charged). Env: `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_CHECKOUT_EXPIRY_MINUTES` (30), `STRIPE_CONNECT_TIMEOUT` (3) and `STRIPE_READ_TIMEOUT` (15) given to `stripe.default_http_client` in `StripeCheckoutConfig.ready()` (the library waits 80 s and tries 3 times; 3 x 18 s + retry delays stay under nginx's 60 s; with gthread, gunicorn's `timeout` is not a per-request limit; tests `apps.stripe_checkout.tests_timeout`), `ADMINS` (comma separated emails, also `SERVER_EMAIL`). Tests mock `stripe.checkout.Session.*` and sign webhooks with HMAC: `./manage.py test apps.stripe_checkout`. Spec in the Flutter repo: `specs/005-stripe-checkout/`
- Saved cards in `sandbox/apps/stripe_checkout/payment_methods.py` (token required): each user gets a Stripe Customer (`StripeCustomer`, one per test/live mode from the key prefix, created on first use by `services.customer_id`); `GET payment-methods/` lists the cards (`id`, `brand`, `last4`, `exp_month`, `exp_year`, `name`; `[]` without a customer), `POST` (`client` `app`/`web`) answers the `session_id` + `url` of a Checkout page in **setup** mode (503 without key), `DELETE payment-methods/<pm_id>/` (204, 404 for a card of another customer); back to `payment-methods/return/` (app) or `/app/?payment_method_session=<id>[&canceled=1]` (web). Signed-in checkouts pass `customer` (not `customer_email`) with `saved_payment_method_options`, so the Stripe page offers the saved cards and to save the new one. Stripe refuses `payment_method_types` on new sessions (payment methods come from the dashboard), and stripe-python objects are not dicts (`obj["key"]`, never `.get()`): test mocks build them with `construct_from`
- Delivery: shipping app forked in `sandbox/apps/shipping/` (`oscar_fork_app`, migrations copied): `Repository` offers only `FlatRate` (`methods.py`, `FixedPrice` of `KHAFA_SHIPPING_CHARGE`, 10.00 by default, tax included), for the website and the app
- Orders: order app forked in `sandbox/apps/order/` (migrations copied, keep them in step with upstream): Pending -> Being processed -> Shipped -> Received, cancellable until shipped (`OSCAR_ORDER_STATUS_PIPELINE`); `Order.set_status` is atomic and moves the lines through `Line.set_status` (signal `order_line_status_changed`); a line only moves to the status its order cascades to (`Line.available_statuses`), also from the dashboard; `status_label` (order and line) gives the translated label (`pgettext` context `order status`, French in `apps/order/locale/`), used by the customer templates overridden in `sandbox/templates/oscar/customer/`; the API keeps the English key
- Dashboard: `dashboard` app forked in `sandbox/apps/dashboard/` (no models; the class loader resolves every `dashboard.<sub-app>.*` module through the `dashboard` label, so overrides go in `apps/dashboard/<sub-app>/`): product list bulk action "Export products (CSV)" (`catalogue/bulk_actions.py` `ExportProductsCsvAction`, added by `catalogue/mixins.py`): ticked products or "Select all N products", variants of a ticked parent included, one line per product and stock record, `parent_upc` (and `parent_id` when the parent has no UPC), every product field (SEO, code, slug, priority, discountable, rating, dates, options, recommended products by UPC, in ranking order), all images (absolute URLs) and one `attr:<code>` column per attribute the exported products have a value for, multi-valued cells joined by ` | `, `;` separated UTF-8 with BOM (Excel FR), formula cells prefixed with `'`, a partner user only gets its products and stock records; `sandbox/templates/oscar/dashboard/catalogue/product_list.html` gives the "Go" button back after the download. Import of that same file: button "Import products (CSV)" next to "Go" (`product_import_button.html`, also above an empty list) -> `dashboard:catalogue-product-import` (`catalogue/views.py` `ProductImportView`, URL and permission added by `catalogue/apps.py` `CatalogueDashboardConfig`, which replaces Oscar's in `INSTALLED_APPS`; staff with view/add/change product only, no partner user); the engine is `catalogue/importers.py` `ProductCsvImporter(...).run(content, dry_run)`: a product is matched by UPC, or by id when the file gives no UPC (an id whose product has a UPC is refused when the file has a `upc` column; a UPC found nowhere goes to the product of the line's id if that one has no UPC, with a warning, instead of creating a copy; a `parent_id` or a recommended id still finds that product once the file has given it a UPC; two groups of lines reaching one product (UPC filled in on some of its lines only) are an error; a UPC that Excel turned into a number, `9,78123E+12` or `1E+12`, is an error, a real UPC such as `2024E01` is not), updated or created, one stock record per line on (product, partner), or on (product, partner, SKU) when the file has a `partner_sku` column (a product may have several SKUs of one partner; a new SKU takes the only record of its partner that no other line matches, otherwise creates one; the same key twice for a product is an error), or without a `partner` column (`upc;price;num_in_stock`) the only stock record of the product (error if it has none or several, unless its stock cells are empty); a missing column leaves the field as it is, an empty cell clears an optional one (a line shorter than the header counts its missing cells as empty, a longer one with non-empty extra cells is an error; only the first line of a product gives its fields and `attr:` columns, a different value on another line is a warning, a different stock value without a `partner` column an error); a parent with variants cannot change its `structure`; a variant's parent comes from `parent_upc`, else `parent_id`, its `product_class` must be the parent's (it stays empty on the variant) and a title equal to the parent's, or to its title before the import when the file renames it, stays empty (inherited), even without `parent_upc`/`parent_id` columns; an empty `attr:` cell keeps the value a variant inherits from its parent (it only clears the variant's own value), and a new variant's attributes are validated once saved, with its parent's values (Oscar does not see them on an unsaved product); categories created from "A > B" (an empty name is an error), product class, partner, option, attribute option and parent must exist; only product images (URL under `MEDIA_URL` + the fixed start of `OSCAR_IMAGE_FOLDER`) whose file exists are attached (never downloaded, never a file of another product: deleting an image deletes its file), existing images are never removed; `id`, dates, `rating`, `num_allocated` ignored; UTF-8 or cp1252, `;` or `,`, the `'` before formulas removed; ids in ASCII digits only; cells of any length (the `csv` limit is raised to 5 MB); 5 MB and 2000 lines at most. The preview is a real run rolled back (`transaction.set_rollback`), the confirmation one transaction, all or nothing; the file waits between them in the cache (`dashboard:product-import:<token>`, tied to the user, 1 h), and the confirmation takes the token (`cache.delete` must succeed) before importing, so two clicks import once. "Back in stock" emails (`OSCAR_EAGER_ALERTS`) are put off too: `catalogue/alerts.py` replaces Oscar's `StockRecord` `post_save` receiver (`install()` in `CatalogueDashboardConfig.ready()`) with one that, inside `defer_alerts()`, only notes the products; they are sent after the commit, in their own robust `on_commit` callback (separate from the index one, so a Whoosh failure does not stop them), so a preview never emails customers. Search indexing is put off during an import (`apps/search_signals.py` `DeferrableSignalProcessor` + `defer_indexing()`, per thread, `flush` on commit): `HAYSTACK_SIGNAL_PROCESSOR` is set after `from oscar.defaults import *`, which would override it. Tests: `./manage.py test apps.dashboard apps.tests_search_signals`
- API tests: `cd sandbox && ./manage.py test apps.api` (needs a writable `whoosh_index`, or `HAYSTACK_SIGNAL_PROCESSOR = 'haystack.signals.BaseSignalProcessor'` in a test settings module). If the API output changes, regenerate the Flutter fixtures in `/workspace/test/fixtures/oscar/`
- Deps: the site's own dependencies (`djangorestframework`, `django-oscar-api`, `stripe`, `gunicorn`, ...) are only in `docker/prod/requirements.txt`, installed by the prod image and by `make install` (the `test` extra of `pyproject.toml` is upstream's); `docker/prod/constraints.txt` fixes the exact version of every package, applied to both (dev and prod run the same versions): a new dependency goes in both files, an upgrade starts by changing its line in `constraints.txt`, the file says how to regenerate it. Without `make`: `pip install -e .[test] -r docker/prod/requirements.txt -c docker/prod/constraints.txt`. The image code belongs to root and is read-only for the app (uid 10001): only `public/media` and `whoosh_index` are writable, so anything the app writes at run time goes there or in `/tmp`
- Project-specific customisations go in `sandbox/` (`settings.py`, `urls.py`, `apps/`), not in `src/oscar/`
- Shares the Docker network `oscar` with the Flutter devcontainer (reachable there as `http://django-oscar:8000`)

## Commands

```bash
pip install -e .[test] -r docker/prod/requirements.txt -c docker/prod/constraints.txt  # package + test + site deps
make install                    # also builds static assets (npm install && npm run build)

# Tests (pytest, settings module: tests.settings)
pytest                          # defaults to PostgreSQL (DATABASE_USER/PASSWORD/HOST/PORT env vars)
pytest --sqlite                 # use in-memory SQLite instead (no Postgres needed)
pytest --sqlite tests/integration/basket/test_models.py::TestClassName::test_name
pytest --lf                     # rerun failures
pytest --deprecation=strict     # turn deprecation/runtime warnings into errors

# Lint (what CI runs)
make lint                       # black --check + pylint on src/oscar and tests
make black                      # auto-format (migrations excluded)
npm run eslint                  # JS lint for src/oscar/static_src/oscar/js/oscar/

# Frontend assets (gulp: copies vendor libs and compiles SCSS from static_src → static)
npm run build
npm run watch

# Sandbox demo site (sandbox/, SQLite db, loads fixtures + catalogue CSVs)
make sandbox                    # install + build from scratch
sandbox/manage.py runserver

make test_migrations            # migration tests (sandbox/test_migrations.sh)
make docs                       # Sphinx docs in docs/
make extract_translations / compile_translations
```

## Architecture

**Forkable apps.** Each feature lives in `src/oscar/apps/<app>/` (catalogue, basket, checkout, order, offer, partner, shipping, payment, customer, voucher, wishlists, search, communication, analytics, address) plus `apps/dashboard/<sub-app>/`. Projects customise Oscar by "forking" an app (`oscar.core.customisation`, `oscar_fork_app` management command) and replacing the Oscar entry in `INSTALLED_APPS`. Everything in the codebase is written to support this, which drives these conventions:

- **Never import Oscar classes directly across apps.** Use `get_class("basket.forms", "AddToBasketForm")` / `get_classes(...)` from `oscar.core.loading`. The loader resolves the module against the app registry, so a forked app's module wins and falls back to the Oscar core module. Use `get_model("catalogue", "Product")` for models.
- **Models are split into `abstract_models.py` (all logic, `Abstract*` classes) and `models.py`** (concrete classes, each wrapped in `if not is_model_registered(app_label, "Name"):` so forks can override them). Put model changes in `abstract_models.py`; migrations live in each app's `migrations/`.
- **AppConfigs are `OscarConfig` subclasses** (`oscar.core.application`) that own their URLs: views are loaded via `get_class` in `ready()` and wired in `get_urls()`. `oscar.config.Shop` is the root config that mounts the sub-apps' URLs. Dashboard apps use `OscarDashboardConfig` with permission maps (`apps/dashboard/permissions.py`).
- Settings defaults are in `src/oscar/defaults.py` (`OSCAR_*`); `OSCAR_DYNAMIC_CLASS_LOADER` makes the class loader itself replaceable.

**Key domain pieces:** pricing/availability strategies in `apps/partner/strategy.py` (a strategy is attached to each request/basket and selects stockrecords); offers/conditions/benefits in `apps/offer/` with the applicator applying them to baskets; checkout session and order placement in `apps/checkout/` (`mixins.OrderPlacementMixin`) and `apps/order/utils.OrderCreator`; order status pipelines and event processing in `apps/order/processing.py`. Search uses django-haystack (Whoosh in tests, Solr/Elasticsearch in production setups).

**Templates and static:** templates in `src/oscar/templates/oscar/`; SCSS/JS source in `src/oscar/static_src/` (built output under `src/oscar/static/` is generated, not edited).

**Tests** (`tests/`): split into `unit/`, `integration/` and `functional/` (WebTest-based, e.g. `oscar.test.testcases.WebTestCase`). `tests/_site/` contains a test project including forked apps (`tests/_site/apps/`) used to exercise the customisation machinery. Reusable factories and helpers ship in `src/oscar/test/` (`factories`, `basket`, `testcases`).

## Style

- black formatting; pylint config in `pylintrc` (code often uses targeted `# pylint: disable=...` comments). flake8/isort settings in `setup.cfg`.
- User-facing strings are translated with `gettext_lazy as _`.

## Plans

Plans live in `.claude/plans/` (`plansDirectory` in `.claude/settings.json`) and are committed. Each file name starts with a 3-digit order number, then a short kebab-case subject: `001-oscardropship-fonctionnalites.md`, `002-…`. The next number is the highest one in the folder plus one. Plan mode picks a random name: once the plan is approved, rename the file (`git mv`) to that pattern.

## Flutter web app (/app/)

The app's web build is served by the host nginx from `/srv/oscar/app/` (copied with `rsync -a --delete build/web/ <server>:/srv/oscar/app/`), on the same origin as the API. The host site file (`/etc/nginx/sites-enabled/khafadropshipping`, not in this repo; `docker/prod/nginx-host.conf.example` is the older template) has, in the HTTPS `server` block before `location /`:

```nginx
# top of the file (http context): main.dart.js is not hashed, so the app
# files are revalidated on every visit (ETag, 304 when unchanged)
map $uri $khafa_app_cache {
    default            "no-cache";
    ~^/app/icons/      "public, max-age=604800";
    =/app/favicon.png  "public, max-age=604800";
}

location = /app { return 301 /app/; }
location /app/ {
    alias /srv/oscar/app/;
    try_files $uri $uri/ /app/index.html;
    gzip on; gzip_vary on; gzip_comp_level 6; gzip_min_length 1024;
    gzip_types application/javascript text/javascript application/json application/wasm
               text/css image/svg+xml text/plain application/manifest+json;
    add_header Cache-Control $khafa_app_cache always;
    # no nested location: an add_header there would drop all of these
    add_header Strict-Transport-Security "max-age=31536000" always;
    add_header X-Frame-Options "DENY" always;
    add_header X-Content-Type-Options "nosniff" always;
    add_header Referrer-Policy "same-origin" always;
    add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;
    add_header Content-Security-Policy "default-src 'self'; script-src 'self' 'wasm-unsafe-eval' https://www.gstatic.com; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data: https://fonts.gstatic.com; connect-src 'self' https://www.gstatic.com https://fonts.gstatic.com; worker-src 'self' blob:; manifest-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'" always;
}

# API JSON compressed (20 products: 14.7 KB -> 3.6 KB); the HTML of the
# site is not (CSRF token in the page: BREACH)
location /api/ {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    gzip on; gzip_vary on; gzip_proxied any; gzip_comp_level 5; gzip_min_length 1024;
    gzip_types application/json;
}
```

- The CSP allows `www.gstatic.com` because the build loads CanvasKit from Google's CDN (default, no `--no-web-resources-cdn`) and `fonts.gstatic.com` for fallback fonts; Stripe needs nothing (full-page redirect). Product images come from this origin (`/media/`)
- HSTS on the Django answers (site, API) comes from `SECURE_HSTS_SECONDS=31536000` in `.env.prod`; `/media/` is served by nginx without it (the browser applies HSTS to the whole host anyway)
- Check after a change: `curl -sI -H "Accept-Encoding: gzip" https://khafadropshipping.ddns.net/app/main.dart.js` (gzip, no-cache), `curl -sI https://khafadropshipping.ddns.net/app/` (6 security headers), `/api/products/` (gzip + HSTS), `/` (HSTS, no gzip)

`REST_FRAMEWORK` is token-only (`TokenAuthentication`): with session authentication, a customer signed in on the website would see the app's API calls refused for CSRF (see `WebAppOriginTest`). Guest baskets keep using the session.
