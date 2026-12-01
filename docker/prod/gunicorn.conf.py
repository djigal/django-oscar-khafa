# gunicorn settings of the production image, each one overridable by the env
# (.env.prod). GUNICORN_CMD_ARGS still wins over this file for a one-off change.
#
# Threaded workers (gthread): the checkout and payment views wait on Stripe's
# API (create the session, poll it, list the cards). With sync workers, three
# slow calls at once blocked the whole site, the Stripe webhook included; here
# each worker serves GUNICORN_THREADS requests at once.
#
# Each thread keeps its own database connection (CONN_MAX_AGE): the site opens
# up to GUNICORN_WORKERS x GUNICORN_THREADS connections to PostgreSQL (12 by
# default, the server allows 100).
import os

from gunicorn.glogging import Logger


def env_int(name, default):
    return int(os.environ.get(name, default))


bind = "0.0.0.0:8000"
wsgi_app = "wsgi:application"

worker_class = "gthread"
workers = env_int("GUNICORN_WORKERS", 3)
threads = env_int("GUNICORN_THREADS", 4)

# a worker whose main loop stays silent this long is killed and restarted.
# With gthread, this is NOT a time limit per request: a slow request only
# holds its thread. The calls to Stripe have their own timeouts
# (STRIPE_CONNECT_TIMEOUT, STRIPE_READ_TIMEOUT in settings.py), and the host
# nginx answers 504 to the client after 60 s (proxy_read_timeout).
timeout = env_int("GUNICORN_TIMEOUT", 30)
# time left to the requests in progress on a stop or a restart; docker stop
# waits 10 s by default before SIGKILL (stop_grace_period in the compose file)
graceful_timeout = env_int("GUNICORN_GRACEFUL_TIMEOUT", 30)
keepalive = 5

# restart each worker after about this many requests (slow memory leaks)
max_requests = env_int("GUNICORN_MAX_REQUESTS", 1000)
max_requests_jitter = env_int("GUNICORN_MAX_REQUESTS_JITTER", 100)

accesslog = "-"
# gunicorn's default format, with the client address sent by the host nginx
# (X-Real-IP = $remote_addr) instead of %(h)s, which is the Docker bridge, and
# the duration of the request in milliseconds at the end
access_log_format = (
    '%({x-real-ip}i)s %(l)s %(u)s %(t)s "%(r)s" %(s)s %(b)s "%(f)s" "%(a)s" %(M)sms'
)
errorlog = "-"


def is_healthcheck(resp, environ):
    """A successful call of the container health check: GET /healthz/ from
    inside the container (docker/prod/healthcheck.py, every 30 s). Requests
    through the host nginx always carry X-Real-IP, so they never match."""
    status = str(resp.status).split(None, 1)[0]
    return (
        environ.get("PATH_INFO") == "/healthz/"
        and "HTTP_X_REAL_IP" not in environ
        and status == "200"
    )


class AccessLogger(Logger):
    """Leaves the successful health checks (about 2,900 lines a day) out of
    the access log. A failed check, and /healthz/ asked through nginx, stay."""

    def access(self, resp, req, environ, request_time):
        if is_healthcheck(resp, environ):
            return
        super().access(resp, req, environ, request_time)


logger_class = AccessLogger
