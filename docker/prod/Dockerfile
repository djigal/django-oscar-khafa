# Production image of the Oscar sandbox, served by gunicorn behind the host nginx
# (see docker-compose.prod.yml). Build from the repository root:
#   docker compose -f docker-compose.prod.yml build

# --- Stage 1: build the django-oscar wheel (setup.py runs npm to build the assets)
FROM python:3.14-slim AS builder

# Node only builds the assets (gulp, sass); Node 24 is the LTS supported until
# April 2028 (Node 20 reached its end of life in April 2026). Exact version, so
# that two builds give the same assets.
COPY --from=node:24.23.0-slim /usr/local/bin/node /usr/local/bin/node
COPY --from=node:24.23.0-slim /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm

WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci

COPY pyproject.toml setup.py setup.cfg MANIFEST.in README.rst LICENSE AUTHORS ./
COPY gulpfile.js ./gulpfile.js
COPY src ./src
RUN pip wheel --no-deps --wheel-dir /wheels .

# --- Stage 2: runtime
FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DJANGO_SETTINGS_MODULE=settings_prod

COPY --from=builder /wheels /wheels
# Exact versions of every package (constraints.txt): two builds give the same
# image, and a new Django only comes in when someone chooses it
COPY docker/prod/requirements.txt docker/prod/constraints.txt /tmp/deps/
RUN pip install -c /tmp/deps/constraints.txt \
        -r /tmp/deps/requirements.txt /wheels/*.whl \
    && rm -rf /wheels /tmp/deps

# Fixed uid so the host media directory can be chowned to it (10001:10001)
RUN groupadd -r -g 10001 django && useradd -r -u 10001 -g django -d /app django

WORKDIR /app/sandbox
# The code belongs to root and is read-only for the app (uid 10001): a flaw in
# the app cannot change its own code or templates. Only the media and the
# search index, below, are writable.
COPY sandbox/ ./
COPY docker/prod/entrypoint.sh /entrypoint.sh
# gunicorn settings (threaded workers, env overridable)
COPY docker/prod/gunicorn.conf.py /etc/gunicorn/gunicorn.conf.py
# health check run by docker-compose.prod.yml (GET /healthz/)
COPY docker/prod/healthcheck.py /usr/local/bin/healthcheck.py

# Static files are baked into the image (as root, read-only) and served by
# whitenoise. The settings need these variables to import; collectstatic does
# not touch the database. The code is compiled once here, since the app cannot
# write its .pyc files at run time.
RUN SECRET_KEY=build ALLOWED_HOSTS=localhost \
    DATABASE_NAME=build DATABASE_USER=build DATABASE_PASSWORD=build \
    python manage.py collectstatic --noinput \
    && python -m compileall -q . \
    && chmod 755 /entrypoint.sh

# Writable locations, mounted as volumes in docker-compose.prod.yml
RUN mkdir -p public/media whoosh_index \
    && chown django:django public/media whoosh_index

USER django

EXPOSE 8000
ENTRYPOINT ["/entrypoint.sh"]
CMD ["gunicorn", "--config", "/etc/gunicorn/gunicorn.conf.py"]
