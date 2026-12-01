#!/bin/sh
# Prepares the site (migrations, media, default accounts, first administrator,
# demo catalogue, legal pages) then hands over to the container command.
#
# The preparation only runs before gunicorn, the server: a one-off command
# such as `docker compose run --rm web python manage.py createsuperuser`
# starts straight away, without migrating nor touching the accounts.
# BOOTSTRAP=true forces it before any command, BOOTSTRAP=false skips it.
set -e

# Body left unindented: it holds Python snippets whose indentation matters.
bootstrap() {
if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
    python manage.py migrate --noinput
fi

if [ ! -w public/media ]; then
    echo "ERROR: public/media is not writable by uid $(id -u)." >&2
    echo "On the host, run: sudo chown -R $(id -u):$(id -g) <MEDIA_DIR>" >&2
    exit 1
fi

if [ ! -f public/media/image_not_found.jpg ]; then
    python -c "import oscar, os, shutil; shutil.copy(os.path.join(os.path.dirname(oscar.__file__), 'static/oscar/img/image_not_found.jpg'), 'public/media/')"
fi

# The sandbox accounts (fixtures/auth.json: superuser@example.com and
# staff@example.com, password "testing", published in the Oscar docs) must
# never work in production: if they still have that password, it is made
# unusable and their API tokens are deleted.
python manage.py shell -v 0 -c '
from django.contrib.auth import get_user_model
from rest_framework.authtoken.models import Token
for user in get_user_model().objects.filter(email__in=["superuser@example.com", "staff@example.com"]):
    if user.check_password("testing"):
        user.set_unusable_password()
        user.save(update_fields=["password"])
        Token.objects.filter(user=user).delete()
        print("Disabled the sandbox account %s (default password)." % user.email)
'

# First administrator, from the env (DJANGO_SUPERUSER_EMAIL and
# DJANGO_SUPERUSER_PASSWORD), created only if no user has that email yet.
if [ -n "${DJANGO_SUPERUSER_EMAIL:-}" ] && [ -n "${DJANGO_SUPERUSER_PASSWORD:-}" ]; then
    python manage.py shell -v 0 -c '
import os
from django.contrib.auth import get_user_model
User = get_user_model()
email = os.environ["DJANGO_SUPERUSER_EMAIL"]
if not User.objects.filter(email__iexact=email).exists():
    User.objects.create_superuser(username=email[:150], email=email, password=os.environ["DJANGO_SUPERUSER_PASSWORD"])
    print("Created the superuser %s." % email)
'
fi

# Demo catalogue, only loaded into an empty database. No accounts and no
# orders: fixtures/auth.json has public passwords and orders.json needs it.
if [ "${LOAD_SANDBOX_DATA:-false}" = "true" ] && \
   [ "$(python manage.py shell -v 0 -c 'from oscar.core.loading import get_model; print(get_model("catalogue", "Product").objects.exists())')" = "False" ]; then
    echo "Loading sandbox demo catalogue..."
    python manage.py loaddata fixtures/child_products.json
    python manage.py oscar_import_catalogue fixtures/*.csv
    python manage.py oscar_import_catalogue_images fixtures/images.tar.gz
    python manage.py oscar_populate_countries --initial-only
    python manage.py loaddata fixtures/pages.json fixtures/ranges.json fixtures/offers.json
    python manage.py clear_index --noinput
    python manage.py update_index catalogue
fi

# Search index (volume search_index) empty while the catalogue has products:
# new or lost volume. The search of the site and of the app (?q=) would find
# nothing until the next product save. Indexed once here.
if [ "$(python manage.py shell -v 0 -c '
from haystack.query import SearchQuerySet
from oscar.core.loading import get_model
Product = get_model("catalogue", "Product")
empty = Product.objects.browsable().exists() and not SearchQuerySet().models(Product).count()
print("empty" if empty else "ok")
')" = "empty" ]; then
    echo "Search index empty: indexing the catalogue..."
    python manage.py update_index catalogue
fi

# Legal page templates (mentions légales, CGV, ...), loaded once; edit them
# afterwards in Dashboard > Content > Pages.
if [ "$(python manage.py shell -v 0 -c 'from django.contrib.flatpages.models import FlatPage; print(FlatPage.objects.filter(url="/mentions-legales/").exists())')" = "False" ]; then
    echo "Loading legal pages..."
    python manage.py loaddata fixtures/legal_pages.json
fi

}

case "${BOOTSTRAP:-auto}" in
    true) bootstrap ;;
    false) ;;
    *) if [ "$1" = "gunicorn" ]; then bootstrap; fi ;;
esac

exec "$@"
