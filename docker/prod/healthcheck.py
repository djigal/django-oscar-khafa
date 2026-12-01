"""Health check of the web container (docker-compose.prod.yml): asks
/healthz/ of gunicorn, which answers 200 when Django serves requests and
reaches the database. Exit code 0 = healthy, 1 = unhealthy.

The request goes to 127.0.0.1 but carries a Host from ALLOWED_HOSTS (Django
answers 400 to any other) and X-Forwarded-Proto: https, as the host nginx
would, so that SECURE_SSL_REDIRECT does not answer a redirect."""

import os
import sys
import urllib.error
import urllib.request

URL = "http://127.0.0.1:8000/healthz/"


def allowed_host():
    for host in os.environ.get("ALLOWED_HOSTS", "").split(","):
        host = host.strip().lstrip(".")
        if host and host != "*":
            return host
    return "localhost"


def main():
    request = urllib.request.Request(
        URL, headers={"Host": allowed_host(), "X-Forwarded-Proto": "https"}
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            if response.status == 200:
                return 0
            print(f"healthz answered {response.status}", file=sys.stderr)
    except urllib.error.HTTPError as error:
        print(f"healthz answered {error.code}", file=sys.stderr)
    except OSError as error:
        print(f"healthz unreachable: {error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
