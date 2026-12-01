import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import stripe
from django.test import SimpleTestCase, override_settings

from apps.stripe_checkout.apps import configure_stripe_http_client


class SlowStripe(BaseHTTPRequestHandler):
    """A Stripe API that takes too long to answer."""

    delay = 2.0
    hits = 0

    def do_GET(self):  # noqa: N802 (http.server naming)
        type(self).hits += 1
        time.sleep(self.delay)
        try:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")
        except OSError:
            pass  # the client gave up first

    def log_message(self, format, *args):  # pylint: disable=redefined-builtin
        pass


class StripeTimeoutTest(SimpleTestCase):
    def setUp(self):
        SlowStripe.hits = 0
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), SlowStripe)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        # back to the client of the settings once the test is over
        self.addCleanup(configure_stripe_http_client)

    def test_the_client_of_the_settings_is_used(self):
        with override_settings(STRIPE_CONNECT_TIMEOUT=4, STRIPE_READ_TIMEOUT=12):
            configure_stripe_http_client()
        self.assertEqual(stripe.default_http_client._timeout, (4, 12))

    def test_a_slow_stripe_is_given_up_after_the_timeout(self):
        """Each try waits STRIPE_READ_TIMEOUT, not the library's 80 s."""
        with override_settings(STRIPE_CONNECT_TIMEOUT=1, STRIPE_READ_TIMEOUT=0.3):
            configure_stripe_http_client()
        host, port = self.server.server_address
        started = time.monotonic()
        with mock.patch.object(
            stripe, "api_base", f"http://{host}:{port}"
        ), self.assertRaises(stripe.APIConnectionError):
            stripe.Customer.retrieve("cus_slow", api_key="sk_test_timeout")
        elapsed = time.monotonic() - started

        # 3 tries of 0.3 s plus the retry delays (at most 0.5 + 1 s), where
        # the library's timeout would wait for the 2 s answers
        self.assertEqual(SlowStripe.hits, stripe.max_network_retries + 1)
        self.assertLess(elapsed, 3.0)
