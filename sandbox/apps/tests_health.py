import importlib.util
import os
from pathlib import Path
from unittest import mock

from django.db import OperationalError
from django.test import LiveServerTestCase, SimpleTestCase, TestCase
from django.urls import reverse

HEALTHCHECK = Path(__file__).resolve().parents[2] / "docker" / "prod" / "healthcheck.py"


def load_healthcheck():
    spec = importlib.util.spec_from_file_location("healthcheck", HEALTHCHECK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class HealthViewTest(TestCase):
    url = reverse("health")

    def test_ok_when_the_database_answers(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"ok")
        self.assertIn("no-cache", response["Cache-Control"])

    def test_503_when_the_database_is_down(self):
        with mock.patch(
            "apps.health.connection.cursor", side_effect=OperationalError("down")
        ), self.assertLogs("apps.health", "ERROR"):
            response = self.client.get(self.url)
        self.assertEqual(response.status_code, 503)
        # nothing about the setup in the answer
        self.assertEqual(response.content, b"database unavailable")

    def test_read_only(self):
        self.assertEqual(self.client.post(self.url).status_code, 405)

    def test_outside_the_language_prefix(self):
        self.assertEqual(self.url, "/healthz/")


class HealthcheckScriptTest(LiveServerTestCase):
    def setUp(self):
        self.script = load_healthcheck()

    def run_script(self, url, allowed_hosts):
        with mock.patch.object(self.script, "URL", url), mock.patch.dict(
            os.environ, {"ALLOWED_HOSTS": allowed_hosts}
        ):
            return self.script.main()

    def test_healthy(self):
        code = self.run_script(f"{self.live_server_url}/healthz/", "localhost")
        self.assertEqual(code, 0)

    def test_unhealthy_when_django_answers_an_error(self):
        with mock.patch(
            "apps.health.connection.cursor", side_effect=OperationalError("down")
        ), self.assertLogs("apps.health", "ERROR"):
            code = self.run_script(f"{self.live_server_url}/healthz/", "localhost")
        self.assertEqual(code, 1)

    def test_unhealthy_when_nothing_listens(self):
        self.assertEqual(self.run_script("http://127.0.0.1:9/healthz/", ""), 1)

    def test_host_comes_from_allowed_hosts(self):
        with mock.patch.dict(
            os.environ, {"ALLOWED_HOSTS": " .khafa.example , www.khafa.example"}
        ):
            self.assertEqual(self.script.allowed_host(), "khafa.example")
        with mock.patch.dict(os.environ, {"ALLOWED_HOSTS": "*"}):
            self.assertEqual(self.script.allowed_host(), "localhost")


GUNICORN_CONF = (
    Path(__file__).resolve().parents[2] / "docker" / "prod" / "gunicorn.conf.py"
)


class HealthcheckAccessLogTest(SimpleTestCase):
    """gunicorn.conf.py leaves the successful health checks out of the access
    log, and nothing else."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        spec = importlib.util.spec_from_file_location("gunicorn_conf", GUNICORN_CONF)
        cls.conf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.conf)

    def logged(self, path="/healthz/", status="200 OK", **headers):
        """Whether the access log would get this request."""
        resp = mock.Mock(status=status)
        environ = {"PATH_INFO": path, **headers}
        with mock.patch.object(self.conf.Logger, "access") as parent_access:
            # an instance without gunicorn's config: only access() is used
            logger = self.conf.AccessLogger.__new__(self.conf.AccessLogger)
            logger.access(resp, None, environ, None)
        return parent_access.called

    def test_successful_health_check_is_left_out(self):
        self.assertFalse(self.logged())
        self.assertFalse(self.logged(status=200))

    def test_failed_health_check_is_logged(self):
        self.assertTrue(self.logged(status="503 Service Unavailable"))

    def test_healthz_through_nginx_is_logged(self):
        self.assertTrue(self.logged(HTTP_X_REAL_IP="203.0.113.7"))

    def test_other_requests_are_logged(self):
        self.assertTrue(self.logged(path="/api/products/"))

    def test_gunicorn_uses_this_logger(self):
        self.assertIs(self.conf.logger_class, self.conf.AccessLogger)
