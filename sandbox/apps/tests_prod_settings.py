import json
import os
import subprocess
import sys
from pathlib import Path

from django.test import SimpleTestCase

SANDBOX = Path(__file__).resolve().parents[1]

# What a request sees with settings_prod: the site name used in the absolute
# URLs (the return URLs given to Stripe are built the same way).
PROBE = """
import json
import django
django.setup()
from django.conf import settings
from django.test import RequestFactory

request = RequestFactory().get(
    "/api/checkout/",
    HTTP_HOST="shop.example",
    HTTP_X_FORWARDED_HOST="other.example",
    HTTP_X_FORWARDED_PROTO="https",
)
print(json.dumps({
    "use_x_forwarded_host": settings.USE_X_FORWARDED_HOST,
    "url": request.build_absolute_uri("/app/"),
}))
"""


class ProdSettingsTest(SimpleTestCase):
    """settings_prod.py, loaded in its own process with the variables of the
    production container."""

    def run_probe(self):
        env = {
            **os.environ,
            "DJANGO_SETTINGS_MODULE": "settings_prod",
            "SECRET_KEY": "test",
            # wider than in production, so that X-Forwarded-Host could pick
            # another allowed site if it were trusted
            "ALLOWED_HOSTS": "shop.example,other.example",
            "DATABASE_NAME": "test",
            "DATABASE_USER": "test",
            "DATABASE_PASSWORD": "test",
        }
        env.pop("DEBUG", None)
        result = subprocess.run(
            [sys.executable, "-c", PROBE],
            cwd=SANDBOX,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
        )
        return json.loads(result.stdout.strip().splitlines()[-1])

    def test_the_site_name_comes_from_host_not_x_forwarded_host(self):
        probe = self.run_probe()
        self.assertFalse(probe["use_x_forwarded_host"])
        # Host set by nginx wins over a client's X-Forwarded-Host; the scheme
        # still comes from nginx's X-Forwarded-Proto
        self.assertEqual(probe["url"], "https://shop.example/app/")
