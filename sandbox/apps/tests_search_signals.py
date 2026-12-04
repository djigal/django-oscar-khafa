import shutil
import tempfile

from django.apps import apps
from django.db import transaction
from django.test import TestCase
from haystack import connections
from haystack.query import SearchQuerySet
from oscar.core.loading import get_model
from oscar.test.factories import create_product

from apps.search_signals import DeferrableSignalProcessor, defer_indexing

Product = get_model("catalogue", "Product")


class TemporaryIndexMixin:
    """The products indexed by a test go into a temporary Whoosh index, not
    the development one."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.index_path = tempfile.mkdtemp()
        cls.saved_connections = connections.connections_info
        connections.connections_info = {
            "default": {
                "ENGINE": "haystack.backends.whoosh_backend.WhooshEngine",
                "PATH": cls.index_path,
            }
        }
        connections.reload("default")

    @classmethod
    def tearDownClass(cls):
        connections.connections_info = cls.saved_connections
        connections.reload("default")
        shutil.rmtree(cls.index_path, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        connections["default"].get_backend().clear()

    @staticmethod
    def indexed_titles():
        return sorted(result.title for result in SearchQuerySet().models(Product))


class DeferrableSignalProcessorTest(TemporaryIndexMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.processor = apps.get_app_config("haystack").signal_processor

    def test_is_the_configured_processor(self):
        self.assertIsInstance(self.processor, DeferrableSignalProcessor)

    def test_indexes_on_save_outside_an_import(self):
        create_product(title="Snow Crash")
        self.assertEqual(self.indexed_titles(), ["Snow Crash"])

    def test_dropped_changes_are_never_indexed(self):
        with defer_indexing():
            create_product(title="Rolled back")
        self.assertEqual(self.indexed_titles(), [])

    def test_flush_indexes_the_saved_products_as_they_are_in_the_database(self):
        with defer_indexing() as changes:
            product = create_product(title="Draft")
            product.title = "Neuromancer"
            product.save()
            create_product(title="Snow Crash")
        self.assertEqual(self.indexed_titles(), [])

        self.processor.flush(changes)

        self.assertEqual(self.indexed_titles(), ["Neuromancer", "Snow Crash"])

    def test_flush_reindexes_the_parents_of_the_saved_variants(self):
        parent = create_product(title="T-shirt", structure="parent")
        child = create_product(title="T-shirt M", parent=parent)
        connections["default"].get_backend().clear()
        # changed without a signal: only the variant is saved below
        Product.objects.filter(pk=parent.pk).update(title="T-shirt bio")
        with defer_indexing() as changes:
            child.save()

        self.processor.flush(changes)

        self.assertIn("T-shirt bio", self.indexed_titles())

    def test_flush_removes_the_deleted_products(self):
        product = create_product(title="Neuromancer")
        self.assertEqual(self.indexed_titles(), ["Neuromancer"])
        with defer_indexing() as changes:
            product.delete()
        self.assertEqual(self.indexed_titles(), ["Neuromancer"])

        self.processor.flush(changes)

        self.assertEqual(self.indexed_titles(), [])

    def test_saved_then_deleted_is_only_removed(self):
        with defer_indexing() as changes:
            product = create_product(title="Gone")
            product.delete()
        self.processor.flush(changes)
        self.assertEqual(self.indexed_titles(), [])

    def test_only_this_thread_is_deferred(self):
        with defer_indexing():
            pass
        create_product(title="After")
        self.assertEqual(self.indexed_titles(), ["After"])

    def test_flush_on_commit(self):
        with self.captureOnCommitCallbacks(execute=True):
            with defer_indexing() as changes:
                create_product(title="Committed")
            transaction.on_commit(lambda: self.processor.flush(changes))
            self.assertEqual(self.indexed_titles(), [])
        self.assertEqual(self.indexed_titles(), ["Committed"])
