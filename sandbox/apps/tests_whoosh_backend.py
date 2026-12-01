import tempfile
import threading
import time
from unittest import mock

from django.apps import apps
from django.test import TestCase
from haystack import connections
from oscar.test.factories import create_product

from apps import whoosh_backend
from apps.whoosh_backend import LockWaitingWhooshSearchBackend


class LockWaitingWhooshBackendTest(TestCase):
    """Deletions wait for the index lock held by another worker instead of
    failing and leaving the document in the index."""

    def setUp(self):
        # the products created here must not go into the development index
        processor = apps.get_app_config("haystack").signal_processor
        processor.teardown()
        self.addCleanup(processor.setup)

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.backend = LockWaitingWhooshSearchBackend("default", PATH=folder.name)
        self.assertEqual(self.backend.path, folder.name)

        self.product = create_product(title="Snow Crash", upc="1")
        index = connections["default"].get_unified_index().get_index(type(self.product))
        self.backend.update(index, [self.product])
        self.assertEqual(self.doc_count(), 1)

    def doc_count(self):
        return self.backend.index.refresh().doc_count()

    def hold_lock(self, seconds):
        """Another worker writing: holds the index lock for this long."""
        writer = self.backend.index.writer()

        def release():
            time.sleep(seconds)
            writer.cancel()

        thread = threading.Thread(target=release)
        thread.start()
        self.addCleanup(thread.join)
        return thread

    def test_remove_waits_for_the_lock(self):
        self.hold_lock(0.5)
        started = time.monotonic()
        with self.assertNoLogs("haystack", "ERROR"):
            self.backend.remove(self.product)
        self.assertGreaterEqual(time.monotonic() - started, 0.4)
        self.assertEqual(self.doc_count(), 0)

    def test_clear_of_a_model_waits_for_the_lock(self):
        self.hold_lock(0.5)
        with self.assertNoLogs("haystack", "ERROR"):
            self.backend.clear(models=[type(self.product)])
        self.assertEqual(self.doc_count(), 0)

    def test_gives_up_after_the_timeout(self):
        """A lock held too long is logged, not waited for forever."""
        self.hold_lock(2)
        with mock.patch.object(whoosh_backend, "LOCK_TIMEOUT", 0.3), self.assertLogs(
            "haystack", "ERROR"
        ) as logs:
            self.backend.remove(self.product)
        self.assertIn("Failed to remove document", logs.output[0])
        self.assertEqual(self.doc_count(), 1)

    def test_remove_without_lock(self):
        self.backend.remove(self.product)
        self.assertEqual(self.doc_count(), 0)

    def test_is_the_configured_backend(self):
        self.assertIsInstance(
            connections["default"].get_backend(), LockWaitingWhooshSearchBackend
        )
