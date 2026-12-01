#!/bin/sh
# Prepares the site, then hands over to the container command. The preparation
# (migrations, media, default accounts, first administrator, demo catalogue,
# search index, legal pages) is the prepare_site command
# (sandbox/apps/deploy/management/commands/prepare_site.py): one Django start.
#
# The preparation only runs before gunicorn, the server: a one-off command
# such as `docker compose run --rm web python manage.py createsuperuser`
# starts straight away, without migrating nor touching the accounts.
# BOOTSTRAP=true forces it before any command, BOOTSTRAP=false skips it.
set -e

bootstrap() {
    if [ ! -w public/media ]; then
        echo "ERROR: public/media is not writable by uid $(id -u)." >&2
        echo "On the host, run: sudo chown -R $(id -u):$(id -g) <MEDIA_DIR>" >&2
        exit 1
    fi
    python manage.py prepare_site
}

case "${BOOTSTRAP:-auto}" in
    true) bootstrap ;;
    false) ;;
    *) if [ "$1" = "gunicorn" ]; then bootstrap; fi ;;
esac

exec "$@"
