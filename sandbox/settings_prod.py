"""
Production settings for the sandbox, used by docker/prod/Dockerfile.

Everything is read from the environment (see .env.prod.example). Unlike
settings.py, DEBUG defaults to False and SECRET_KEY has no default.
"""

from settings import *  # noqa: F401,F403 pylint: disable=wildcard-import,unused-wildcard-import
from settings import env, LOGGING, TEMPLATES

DEBUG = env.bool("DEBUG", default=False)
TEMPLATES[0]["OPTIONS"]["debug"] = DEBUG
THUMBNAIL_DEBUG = DEBUG

SECRET_KEY = env.str("SECRET_KEY")
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS")
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env.str("DATABASE_NAME"),
        "USER": env.str("DATABASE_USER"),
        "PASSWORD": env.str("DATABASE_PASSWORD"),
        "HOST": env.str("DATABASE_HOST", default="db"),
        "PORT": env.str("DATABASE_PORT", default="5432"),
        "ATOMIC_REQUESTS": True,
        "CONN_MAX_AGE": 60,
    }
}

# One cache shared by every gunicorn worker. With the per-process default of
# settings.py (locmem), each worker keeps its own counters and the API throttles
# (login 10/minute, register 5/hour, password reset) multiply by the number of
# workers. Not the database cache: with ATOMIC_REQUESTS, DRF rolls the request
# transaction back on every handled error (a refused login), which would cancel
# the throttle hit. Files are enough for one container; with several, use Redis
# (CACHE_URL=redis://...). The cache is emptied when the container is recreated.
CACHES = {
    "default": env.cache("CACHE_URL", default="filecache:///tmp/django_cache"),
}
CACHES["default"].setdefault("OPTIONS", {}).setdefault("MAX_ENTRIES", 10000)

# settings.py logs everything from DEBUG up (root and oscar loggers): too
# chatty for production. LOG_LEVEL=DEBUG brings it back for an investigation.
LOG_LEVEL = env.str("LOG_LEVEL", default="INFO").upper()
LOGGING["root"]["level"] = LOG_LEVEL
LOGGING["loggers"]["oscar"]["level"] = LOG_LEVEL
# Keep the loggers that exist before Django configures logging in each worker:
# gunicorn's (access log, worker errors). With settings.py's True, the access
# log of gunicorn.conf.py was silently disabled.
LOGGING["disable_existing_loggers"] = False

# nginx sits in front of gunicorn; TLS may be terminated upstream of nginx.
# The site name comes from Host, which the host nginx sets ($host). Not from
# X-Forwarded-Host: nginx does not set it, so it would be whatever the client
# sends, and it goes into the absolute URLs (the return URLs given to Stripe).
# ALLOWED_HOSTS limits it today; a wider ALLOWED_HOSTS would let a client send
# the payer back to another site.
USE_X_FORWARDED_HOST = False
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SESSION_COOKIE_SECURE = env.bool("SESSION_COOKIE_SECURE", default=True)
CSRF_COOKIE_SECURE = env.bool("CSRF_COOKIE_SECURE", default=True)

EMAIL_BACKEND = env.str(
    "EMAIL_BACKEND", default="django.core.mail.backends.smtp.EmailBackend"
)
EMAIL_HOST = env.str("EMAIL_HOST", default="localhost")
EMAIL_PORT = env.int("EMAIL_PORT", default=25)
EMAIL_HOST_USER = env.str("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env.str("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=False)
DEFAULT_FROM_EMAIL = env.str("DEFAULT_FROM_EMAIL", default="webmaster@localhost")
