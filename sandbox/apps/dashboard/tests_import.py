import csv
import datetime
import io
import shutil
import tempfile
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import mail
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from oscar.core.loading import get_model
from oscar.test.factories import (
    AttributeOptionFactory,
    ProductAlertFactory,
    AttributeOptionGroupFactory,
    ProductAttributeFactory,
    ProductClassFactory,
    create_product,
    create_stockrecord,
)

from apps.dashboard.catalogue.importers import ProductCsvImporter
from apps.search_signals import DeferrableSignalProcessor
from apps.tests_search_signals import TemporaryIndexMixin

Category = get_model("catalogue", "Category")
Option = get_model("catalogue", "Option")
Partner = get_model("partner", "Partner")
Product = get_model("catalogue", "Product")
ProductImage = get_model("catalogue", "ProductImage")
ProductRecommendation = get_model("catalogue", "ProductRecommendation")
StockRecord = get_model("partner", "StockRecord")

User = get_user_model()


def make_csv(rows, delimiter=";", encoding="utf-8-sig"):
    """CSV bytes from dicts; the header is the keys of the first row."""
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=list(rows[0]), delimiter=delimiter)
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode(encoding)


def book(**values):
    row = {
        "upc": "111",
        "structure": "standalone",
        "parent_upc": "",
        "title": "Snow Crash",
        "product_class": "Book",
        "categories": "Books > Fiction",
        "is_public": "1",
        "partner": "Book partner",
        "partner_sku": "SKU-111",
        "price": "17.99",
        "currency": "EUR",
        "num_in_stock": "5",
    }
    row.update(values)
    return row


class ImporterTestCase(TestCase):
    def setUp(self):
        self.book_class = ProductClassFactory(name="Book")
        self.partner = Partner.objects.create(name="Book partner")

    def run_import(self, rows_or_bytes, dry_run=False, **kwargs):
        content = (
            rows_or_bytes
            if isinstance(rows_or_bytes, bytes)
            else make_csv(rows_or_bytes, **kwargs)
        )
        return ProductCsvImporter().run(content, dry_run=dry_run)

    def assertImported(self, report, created=0, updated=0):
        self.assertEqual(report.errors, [])
        self.assertEqual((report.created, report.updated), (created, updated))


class ProductCsvImporterTest(ImporterTestCase):
    def test_creates_a_product_with_its_stock_and_categories(self):
        report = self.run_import([book()])

        self.assertImported(report, created=1)
        self.assertTrue(report.committed)
        product = Product.objects.get(upc="111")
        self.assertEqual(product.title, "Snow Crash")
        self.assertEqual(product.product_class, self.book_class)
        self.assertEqual(product.slug, "snow-crash")
        self.assertEqual(
            [category.full_name for category in product.categories.all()],
            ["Books > Fiction"],
        )
        record = product.stockrecords.get()
        self.assertEqual(
            (record.partner, record.partner_sku, record.price, record.num_in_stock),
            (self.partner, "SKU-111", D("17.99"), 5),
        )
        self.assertEqual(record.price_currency, "EUR")

    def test_updates_the_product_with_the_same_upc(self):
        product = create_product(
            upc="111",
            title="Old title",
            product_class="Book",
            partner_name="Book partner",
            partner_sku="SKU-111",
            price=D("1.00"),
            num_in_stock=1,
        )
        product.stockrecords.update(num_allocated=2)

        report = self.run_import([book(title="Snow Crash", price="19,50")])

        self.assertImported(report, updated=1)
        self.assertEqual(Product.objects.count(), 1)
        product.refresh_from_db()
        self.assertEqual(product.title, "Snow Crash")
        record = product.stockrecords.get()
        self.assertEqual((record.price, record.num_in_stock), (D("19.50"), 5))
        self.assertEqual(record.num_allocated, 2)  # belongs to the orders

    def test_preview_writes_nothing(self):
        report = self.run_import([book()], dry_run=True)

        self.assertImported(report, created=1)
        self.assertFalse(report.committed)
        self.assertFalse(Product.objects.exists())
        self.assertFalse(Category.objects.exists())

    def test_a_missing_column_leaves_the_field_as_it_is(self):
        product = create_product(
            upc="111",
            title="Snow Crash",
            partner_name="Book partner",
            partner_sku="SKU-111",
            price=D("1.00"),
        )
        product.description = "Kept"
        product.save()

        report = self.run_import(
            [{"upc": "111", "partner": "Book partner", "price": "2.00"}]
        )

        self.assertImported(report, updated=1)
        product.refresh_from_db()
        self.assertEqual(product.description, "Kept")
        self.assertEqual(product.stockrecords.get().price, D("2.00"))

    def test_the_upc_wins_over_the_id(self):
        other = create_product(upc="OTHER", title="Other")

        report = self.run_import([book(id=str(other.pk), upc="NEW")])

        self.assertImported(report, created=1)
        other.refresh_from_db()
        self.assertEqual(other.title, "Other")

    def test_matches_by_id_without_upc(self):
        product = create_product(upc=None, title="No UPC", product_class="Book")

        report = self.run_import(
            [{"id": str(product.pk), "upc": "", "title": "Renamed"}]
        )

        self.assertImported(report, updated=1)
        product.refresh_from_db()
        self.assertEqual(product.title, "Renamed")

    def test_an_id_of_a_product_with_a_upc_is_refused_when_the_file_has_none(self):
        product = create_product(upc="111", title="Snow Crash")

        report = self.run_import([{"id": str(product.pk), "upc": "", "title": "X"}])

        self.assertEqual(len(report.errors), 1)
        self.assertIn("111", report.errors[0].text)
        product.refresh_from_db()
        self.assertEqual(product.title, "Snow Crash")

    def test_one_product_per_upc_and_one_stockrecord_per_line(self):
        Partner.objects.create(name="Other partner")

        report = self.run_import(
            [
                book(),
                book(partner="Other partner", partner_sku="O-111", price="18.00"),
            ]
        )

        self.assertImported(report, created=1)
        self.assertEqual(
            sorted(StockRecord.objects.values_list("partner__name", "price")),
            [("Book partner", D("17.99")), ("Other partner", D("18.00"))],
        )

    def test_children_after_their_parent_wherever_they_are(self):
        Category.add_root(name="Clothing")
        ProductClassFactory(name="Clothing")
        report = self.run_import(
            [
                book(
                    upc="TS-M",
                    structure="child",
                    parent_upc="TS",
                    title="T-shirt M",
                    product_class="Clothing",  # what the export writes
                    categories="",
                    partner_sku="TS-M",
                ),
                book(
                    upc="TS",
                    structure="parent",
                    title="T-shirt",
                    product_class="Clothing",
                    categories="Clothing",
                    partner="",
                    partner_sku="",
                    price="",
                    currency="",
                    num_in_stock="",
                ),
            ]
        )

        self.assertImported(report, created=2)
        child = Product.objects.get(upc="TS-M")
        self.assertEqual(child.parent.upc, "TS")
        self.assertTrue(child.parent.is_parent)
        self.assertEqual(child.stockrecords.get().partner_sku, "TS-M")

    def test_creates_the_missing_categories(self):
        books = Category.add_root(name="Books")

        self.run_import([book(categories="Books > Fiction > Cyberpunk | Comics")])

        product = Product.objects.get(upc="111")
        self.assertEqual(
            sorted(category.full_name for category in product.categories.all()),
            ["Books > Fiction > Cyberpunk", "Comics"],
        )
        books.refresh_from_db()
        self.assertEqual(books.get_children().get().name, "Fiction")

    def test_without_the_permission_existing_categories_only(self):
        fiction = Category.add_root(name="Books").add_child(name="Fiction")

        report = ProductCsvImporter(can_create_categories=False).run(
            make_csv([book(categories="Books > Fiction")]), dry_run=False
        )

        self.assertImported(report, created=1)
        product = Product.objects.get(upc="111")
        self.assertEqual(list(product.categories.all()), [fiction])

    def test_without_the_permission_a_missing_category_is_an_error(self):
        Category.add_root(name="Books")

        report = ProductCsvImporter(can_create_categories=False).run(
            make_csv([book(categories="Books > Fiction")]), dry_run=False
        )

        self.assertEqual(len(report.errors), 1)
        self.assertIn("Books > Fiction", str(report.errors[0].text))
        self.assertEqual(Category.objects.count(), 1)
        self.assertFalse(Product.objects.exists())

    def test_categories_are_replaced(self):
        product = create_product(upc="111", product_class="Book")
        product.categories.add(Category.add_root(name="Old"))

        self.run_import([book(categories="Books")])

        self.assertEqual(
            [category.name for category in product.categories.all()], ["Books"]
        )

    def test_errors_roll_everything_back_and_give_the_line(self):
        report = self.run_import(
            [
                book(),
                book(upc="222", product_class="Unknown"),
                book(upc="333", partner="Unknown partner", partner_sku="S3"),
                book(upc="444", price="cheap", partner_sku="S4"),
            ]
        )

        self.assertFalse(report.committed)
        self.assertEqual([error.line for error in report.errors], [3, 4, 5])
        self.assertIn("Unknown", report.errors[0].text)
        self.assertIn("Unknown partner", report.errors[1].text)
        self.assertIn("price", report.errors[2].text)
        self.assertFalse(Product.objects.exists())

    def test_unknown_option_is_an_error(self):
        report = self.run_import([book(product_options="Gift wrap")])
        self.assertEqual(len(report.errors), 1)

        Option.objects.create(name="Gift wrap")
        report = self.run_import([book(product_options="Gift wrap")])
        self.assertImported(report, created=1)
        self.assertEqual(
            [option.name for option in Product.objects.get().product_options.all()],
            ["Gift wrap"],
        )

    def test_a_duplicate_code_is_an_error(self):
        create_product(upc="OTHER", code="SC-1")
        report = self.run_import([book(code="SC-1")])
        self.assertEqual([error.line for error in report.errors], [2])
        self.assertIn("code", report.errors[0].text)

    def test_a_used_partner_sku_is_an_error(self):
        create_product(upc="OTHER", partner_name="Book partner", partner_sku="SKU-111")
        report = self.run_import([book()])
        self.assertEqual(len(report.errors), 1)
        self.assertFalse(Product.objects.filter(upc="111").exists())

    def test_recommended_products_in_the_file_order(self):
        create_product(upc="R1", title="R1")
        report = self.run_import(
            [book(recommended_products="R2 | R1"), book(upc="R2", partner_sku="S2")]
        )

        self.assertImported(report, created=2)
        product = Product.objects.get(upc="111")
        self.assertEqual(
            [p.upc for p in product.sorted_recommended_products], ["R2", "R1"]
        )

    def test_attributes(self):
        group = AttributeOptionGroupFactory(name="Bindings")
        AttributeOptionFactory(group=group, option="Paperback")
        ProductAttributeFactory(
            product_class=self.book_class, code="pages", type="integer"
        )
        ProductAttributeFactory(
            product_class=self.book_class,
            code="binding",
            type="option",
            option_group=group,
        )
        ProductAttributeFactory(
            product_class=self.book_class, code="signed", type="boolean"
        )

        report = self.run_import(
            [
                book(
                    **{
                        "attr:pages": "320",
                        "attr:binding": "Paperback",
                        "attr:signed": "0",
                    }
                )
            ]
        )

        self.assertImported(report, created=1)
        product = Product.objects.get()
        self.assertEqual(product.attr.pages, 320)
        self.assertEqual(product.attr.binding.option, "Paperback")
        self.assertIs(product.attr.signed, False)

    def test_unknown_attribute_option_is_an_error(self):
        group = AttributeOptionGroupFactory(name="Bindings")
        ProductAttributeFactory(
            product_class=self.book_class,
            code="binding",
            type="option",
            option_group=group,
        )
        report = self.run_import([book(**{"attr:binding": "Hardcover"})])
        self.assertEqual(len(report.errors), 1)
        self.assertIn("Hardcover", report.errors[0].text)

    def test_excel_file_in_windows_1252_with_commas(self):
        report = self.run_import([book(title="Été")], delimiter=",", encoding="cp1252")
        self.assertImported(report, created=1)
        self.assertEqual(Product.objects.get().title, "Été")

    def test_neutralised_formulas_are_restored(self):
        self.run_import([book(title="'=1+1")])
        self.assertEqual(Product.objects.get().title, "=1+1")

    def test_ignored_and_unknown_columns(self):
        product = create_product(
            upc="111", partner_name="Book partner", partner_sku="SKU-111"
        )
        product.stockrecords.update(num_allocated=3)

        report = self.run_import(
            [
                {
                    "upc": "111",
                    "partner": "Book partner",
                    "num_allocated": "0",
                    "rating": "5",
                    "colour": "red",
                }
            ]
        )

        self.assertImported(report, updated=1)
        self.assertEqual([warning.key for warning in report.warnings], ["colour"])
        self.assertEqual(product.stockrecords.get().num_allocated, 3)

    def test_needs_a_key_column(self):
        report = self.run_import([{"title": "Snow Crash"}])
        self.assertEqual(len(report.errors), 1)
        self.assertEqual(report.errors[0].line, 1)

    def test_round_trip_with_the_export(self):
        staff = User.objects.create_user(
            "staff", "s@example.com", "pw", is_staff=True, is_superuser=True
        )
        self.client.force_login(staff)
        books = Category.add_root(name="Books")
        product = create_product(
            upc="111",
            title="Snow Crash",
            product_class="Book",
            partner_name="Book partner",
            partner_sku="SKU-111",
            price=D("17.99"),
            num_in_stock=5,
        )
        product.categories.add(books)
        create_stockrecord(product, price=D("6.00"), partner_name="Other partner")
        response = self.client.post(
            reverse("dashboard:catalogue-product-list"),
            {"action": "export_products_csv", "selected_product": [product.pk]},
        )
        self.assertEqual(response.status_code, 200)
        exported = b"".join(response.streaming_content)
        edited = exported.decode("utf-8-sig").replace("Snow Crash", "Snow Crash 2")

        report = self.run_import(edited.encode("utf-8-sig"))

        self.assertImported(report, updated=1)
        self.assertEqual(Product.objects.count(), 1)
        self.assertEqual(StockRecord.objects.count(), 2)
        product.refresh_from_db()
        self.assertEqual(product.title, "Snow Crash 2")
        self.assertEqual(
            [category.name for category in product.categories.all()], ["Books"]
        )

    def export_rows(self, *products):
        staff = User.objects.create_user(
            "exporter", "e@example.com", "pw", is_staff=True, is_superuser=True
        )
        self.client.force_login(staff)
        response = self.client.post(
            reverse("dashboard:catalogue-product-list"),
            {
                "action": "export_products_csv",
                "selected_product": [product.pk for product in products],
            },
        )
        self.assertEqual(response.status_code, 200)
        return b"".join(response.streaming_content)

    def test_the_export_keeps_the_ranking_of_the_recommendations(self):
        product = create_product(upc="A", title="A", product_class="Book")
        product.categories.add(Category.add_root(name="Books"))
        older = create_product(upc="OLD", title="Old")
        newer = create_product(upc="NEW", title="New")
        ProductRecommendation.objects.create(
            primary=product, recommendation=older, ranking=10
        )
        ProductRecommendation.objects.create(
            primary=product, recommendation=newer, ranking=1
        )

        exported = self.export_rows(product)
        self.assertIn(b"OLD | NEW", exported)
        report = self.run_import(exported)

        self.assertImported(report, updated=1)
        self.assertEqual(
            [p.upc for p in product.sorted_recommended_products], ["OLD", "NEW"]
        )

    def test_a_recommended_product_without_upc_survives_a_round_trip(self):
        product = create_product(upc="A", title="A", product_class="Book")
        product.categories.add(Category.add_root(name="Books"))
        target = create_product(upc=None, title="No UPC")
        create_product(upc=str(target.pk), title="UPC equal to the id")
        ProductRecommendation.objects.create(primary=product, recommendation=target)

        exported = self.export_rows(product)
        self.assertIn(f";#{target.pk};".encode(), exported)
        report = self.run_import(exported)

        self.assertImported(report, updated=1)
        self.assertEqual(list(product.recommended_products.all()), [target])

    def test_two_skus_of_one_partner_survive_a_round_trip(self):
        product = create_product(
            upc="111",
            title="Snow Crash",
            product_class="Book",
            partner_name="Book partner",
            partner_sku="SKU-1",
            price=D("10"),
        )
        product.categories.add(Category.add_root(name="Books"))
        create_stockrecord(
            product, price=D("12"), partner_name="Book partner", partner_sku="SKU-2"
        )
        exported = self.export_rows(product).decode("utf-8-sig")

        edited = exported.replace(";12.00;", ";13.00;")
        report = self.run_import(edited.encode("utf-8-sig"))

        self.assertImported(report, updated=1)
        self.assertEqual(
            sorted(product.stockrecords.values_list("partner_sku", "price")),
            [("SKU-1", D("10.00")), ("SKU-2", D("13.00"))],
        )

    def test_datetime_attributes_keep_their_seconds(self):
        ProductAttributeFactory(
            product_class=self.book_class,
            name="release_at",
            code="release_at",
            type="datetime",
        )
        value = timezone.make_aware(datetime.datetime(2026, 5, 1, 10, 15, 42))
        product = create_product(
            upc="111",
            title="Snow Crash",
            product_class="Book",
            attributes={"release_at": value},
        )
        product.categories.add(Category.add_root(name="Books"))

        report = self.run_import(self.export_rows(product))

        self.assertImported(report, updated=1)
        product = Product.objects.get(pk=product.pk)
        self.assertEqual(product.attr.release_at, value)

    def test_round_trip_of_a_parent_and_its_variants(self):
        clothing = ProductClassFactory(name="Clothing")
        ProductAttributeFactory(product_class=clothing, code="size", type="text")
        parent = create_product(
            upc="TS", title="T-shirt", structure="parent", product_class="Clothing"
        )
        parent.categories.add(Category.add_root(name="Clothing"))
        child = create_product(
            upc="TS-M",
            title="",
            parent=parent,
            price=D("10"),
            partner_name="Book partner",
            partner_sku="TS-M",
            attributes={"size": "M"},
        )

        report = self.run_import(self.export_rows(parent))

        self.assertImported(report, updated=2)
        child.refresh_from_db()
        self.assertIsNone(child.product_class)
        # still no title of its own: it keeps following its parent's
        self.assertEqual(child.title, "")
        self.assertEqual(child.attr.size, "M")

    def test_a_variant_of_a_parent_without_upc_is_found_by_id(self):
        clothing = ProductClassFactory(name="Clothing")
        ProductAttributeFactory(product_class=clothing, code="size", type="text")
        parent = create_product(
            upc=None, title="T-shirt", structure="parent", product_class="Clothing"
        )
        parent.categories.add(Category.add_root(name="Clothing"))
        create_product(
            upc="TS-M",
            title="T-shirt M",
            parent=parent,
            price=D("10"),
            partner_name="Book partner",
            partner_sku="TS-M",
            attributes={"size": "M"},
        )
        exported = self.export_rows(parent)
        self.assertIn(f";{parent.pk};".encode(), exported)

        edited = exported.decode("utf-8-sig").replace("T-shirt M", "T-shirt M2")
        report = self.run_import(edited.encode("utf-8-sig"))

        self.assertImported(report, updated=2)
        self.assertEqual(Product.objects.get(upc="TS-M").title, "T-shirt M2")

    def make_parent_without_upc(self):
        ProductClassFactory(name="Clothing")
        parent = create_product(
            upc=None, title="T-shirt", structure="parent", product_class="Clothing"
        )
        create_product(
            upc="TS-M",
            title="T-shirt M",
            parent=parent,
            price=D("10"),
            partner_name="Book partner",
            partner_sku="TS-M",
        )
        return parent

    @staticmethod
    def edit_rows(exported, edit):
        rows = list(
            csv.DictReader(io.StringIO(exported.decode("utf-8-sig")), delimiter=";")
        )
        for row in rows:
            edit(row)
        return make_csv(rows)

    def test_a_upc_given_to_a_parent_keeps_its_variants(self):
        parent = self.make_parent_without_upc()

        def give_upc(row):
            if row["id"] == str(parent.pk):
                row["upc"] = "TS"

        report = self.run_import(self.edit_rows(self.export_rows(parent), give_upc))

        self.assertImported(report, updated=2)
        parent.refresh_from_db()
        self.assertEqual(parent.upc, "TS")
        self.assertEqual(Product.objects.get(upc="TS-M").parent, parent)

    def test_a_upc_given_to_a_recommended_product_keeps_the_recommendation(self):
        target = create_product(upc=None, title="No UPC", product_class="Book")

        report = self.run_import(
            [
                book(
                    id=str(target.pk),
                    upc="NEW",
                    title="No UPC",
                    partner_sku="S1",
                    recommended_products="",
                ),
                book(recommended_products=str(target.pk)),
            ]
        )

        self.assertImported(report, created=1, updated=1)
        product = Product.objects.get(upc="111")
        self.assertEqual(list(product.recommended_products.all()), [target])

    def test_a_parent_with_variants_must_stay_a_parent(self):
        parent = self.make_parent_without_upc()

        report = self.run_import(
            [
                {
                    "id": str(parent.pk),
                    "structure": "standalone",
                    "product_class": "Clothing",
                }
            ]
        )

        self.assertEqual(len(report.errors), 1)
        self.assertIn("variants", report.errors[0].text)
        parent.refresh_from_db()
        self.assertTrue(parent.is_parent)

    def test_a_parent_without_variants_can_become_standalone(self):
        parent = create_product(
            upc="P", title="Parent", structure="parent", product_class="Book"
        )

        report = self.run_import([{"upc": "P", "structure": "standalone"}])

        self.assertImported(report, updated=1)
        parent.refresh_from_db()
        self.assertTrue(parent.is_standalone)

    def test_lines_of_one_product_with_different_keys_are_refused(self):
        product = create_product(upc=None, title="No UPC", product_class="Book")
        Partner.objects.create(name="Other partner")

        for first, second in (("", "X"), ("X", "")):
            with self.subTest(first=first, second=second):
                report = self.run_import(
                    [
                        book(id=str(product.pk), upc=first, title="A"),
                        book(
                            id=str(product.pk),
                            upc=second,
                            title="B",
                            partner="Other partner",
                            partner_sku="O",
                        ),
                    ]
                )

                self.assertEqual(len(report.errors), 1)
                product.refresh_from_db()
                self.assertEqual((product.upc, product.title), ("", "No UPC"))

    def test_a_variant_without_parent_is_a_line_error(self):
        ProductClassFactory(name="Clothing")
        report = self.run_import(
            [
                book(
                    upc="TS-M",
                    structure="child",
                    product_class="",
                    categories="",
                    **{"attr:size": "M"},
                )
            ]
        )
        self.assertEqual([error.line for error in report.errors], [2])
        self.assertIn("parent", report.errors[0].text)

    def test_a_variant_with_another_class_than_its_parent_is_refused(self):
        ProductClassFactory(name="Clothing")
        create_product(
            upc="TS", title="T-shirt", structure="parent", product_class="Book"
        )
        report = self.run_import(
            [
                book(
                    upc="TS-M",
                    structure="child",
                    parent_upc="TS",
                    categories="",
                    product_class="Clothing",
                )
            ]
        )
        self.assertEqual(len(report.errors), 1)
        self.assertIn("Clothing", report.errors[0].text)

    def test_an_unknown_encoding_is_a_file_error(self):
        report = self.run_import(b"upc;title\n111;\x81\x8d\n")
        self.assertEqual([error.line for error in report.errors], [0])

    def test_stock_columns_without_partner_column_update_the_only_record(self):
        product = create_product(
            upc="111", partner_name="Book partner", partner_sku="S", price=D("1")
        )

        report = self.run_import([{"upc": "111", "price": "2.50", "num_in_stock": "7"}])

        self.assertImported(report, updated=1)
        self.assertEqual(report.warnings, [])
        record = product.stockrecords.get()
        self.assertEqual((record.price, record.num_in_stock), (D("2.50"), 7))

    def test_stock_columns_without_partner_column_need_a_single_record(self):
        product = create_product(upc="111", partner_name="Book partner", price=D("1"))
        create_stockrecord(product, price=D("2"), partner_name="Other partner")

        report = self.run_import([{"upc": "111", "price": "3"}])

        self.assertEqual(len(report.errors), 1)
        self.assertIn("partner", report.errors[0].text)
        self.assertFalse(StockRecord.objects.filter(price=D("3")).exists())

    def test_a_partial_file_without_stock_columns_leaves_the_stock(self):
        create_product(upc="111", title="Old", price=D("1"))
        create_product(upc="P", title="Parent", structure="parent")
        report = self.run_import(
            [{"upc": "111", "title": "New"}, {"upc": "P", "title": "Parent"}]
        )
        self.assertImported(report, updated=2)

    def test_a_upc_typed_in_for_a_product_without_one_updates_it(self):
        product = create_product(upc=None, title="No UPC", product_class="Book")

        report = self.run_import([book(id=str(product.pk), upc="P1", title="No UPC")])

        self.assertImported(report, updated=1)
        self.assertEqual(len(report.warnings), 1)
        self.assertEqual(Product.objects.count(), 1)
        product.refresh_from_db()
        self.assertEqual(product.upc, "P1")

    def test_the_id_of_a_product_with_another_upc_creates_a_product(self):
        other = create_product(upc="OTHER", title="Other")
        report = self.run_import([book(id=str(other.pk), upc="P1")])
        self.assertImported(report, created=1)
        other.refresh_from_db()
        self.assertEqual(other.upc, "OTHER")

    def test_renaming_a_parent_keeps_its_variants_following_it(self):
        ProductClassFactory(name="Clothing")
        parent = create_product(
            upc="TS", title="T-shirt", structure="parent", product_class="Clothing"
        )
        parent.categories.add(Category.add_root(name="Clothing"))
        child = create_product(upc="TS-M", title="", parent=parent)
        exported = self.export_rows(parent).decode("utf-8-sig")
        # only the parent's line is renamed: the variant's still says "T-shirt"
        lines = exported.splitlines()
        lines = [
            (
                line.replace(";T-shirt;", ";T-shirt bio;")
                if line.startswith(f"{parent.pk};")
                else line
            )
            for line in lines
        ]

        report = self.run_import(("\r\n".join(lines) + "\r\n").encode("utf-8-sig"))

        self.assertImported(report, updated=2)
        child.refresh_from_db()
        self.assertEqual(child.title, "")
        self.assertEqual(child.get_title(), "T-shirt bio")

    def test_renaming_a_parent_in_a_partial_file_keeps_its_variants_following_it(
        self,
    ):
        ProductClassFactory(name="Clothing")
        parent = create_product(
            upc="TS", title="T-shirt", structure="parent", product_class="Clothing"
        )
        child = create_product(upc="TS-M", title="", parent=parent)

        report = self.run_import(
            [
                {"upc": "TS", "title": "T-shirt bio"},
                {"upc": "TS-M", "title": "T-shirt"},
            ]
        )

        self.assertImported(report, updated=2)
        child.refresh_from_db()
        self.assertEqual(child.title, "")
        self.assertEqual(child.get_title(), "T-shirt bio")

    def test_a_required_attribute_inherited_from_the_parent_survives(self):
        clothing = ProductClassFactory(name="Clothing")
        # create_product looks the attributes up by name=code
        ProductAttributeFactory(
            product_class=clothing,
            name="brand",
            code="brand",
            type="text",
            required=True,
        )
        ProductAttributeFactory(
            product_class=clothing, name="size", code="size", type="text"
        )
        parent = create_product(
            upc="TS",
            title="T-shirt",
            structure="parent",
            product_class="Clothing",
            attributes={"brand": "Khafa"},
        )
        parent.categories.add(Category.add_root(name="Clothing"))
        child = create_product(
            upc="TS-M",
            title="T-shirt M",
            parent=parent,
            price=D("10"),
            partner_name="Book partner",
            partner_sku="TS-M",
            attributes={"size": "M"},
        )
        exported = self.export_rows(parent)

        def new_variant(rows):
            row = dict(rows[-1], upc="TS-L", title="T-shirt L", partner_sku="TS-L")
            row["attr:size"] = "L"
            return rows + [row]

        rows = list(
            csv.DictReader(io.StringIO(exported.decode("utf-8-sig")), delimiter=";")
        )
        self.assertEqual(rows[-1]["attr:brand"], "")

        report = self.run_import(make_csv(new_variant(rows)))

        self.assertImported(report, created=1, updated=2)
        self.assertFalse(
            child.attribute_values.filter(attribute__code="brand").exists()
        )
        new = Product.objects.get(upc="TS-L")
        self.assertFalse(new.attribute_values.filter(attribute__code="brand").exists())
        self.assertEqual(new.attr.brand, "Khafa")

    def test_a_new_variant_without_a_required_value_is_refused(self):
        clothing = ProductClassFactory(name="Clothing")
        ProductAttributeFactory(
            product_class=clothing, code="brand", type="text", required=True
        )
        create_product(
            upc="TS", title="T-shirt", structure="parent", product_class="Clothing"
        )

        report = self.run_import(
            [{"upc": "TS-L", "parent_upc": "TS", "title": "L", "attr:brand": ""}]
        )

        self.assertEqual([error.line for error in report.errors], [2])
        self.assertFalse(Product.objects.filter(upc="TS-L").exists())

    def test_an_empty_cell_still_clears_a_variants_own_value(self):
        clothing = ProductClassFactory(name="Clothing")
        ProductAttributeFactory(product_class=clothing, code="size", type="text")
        parent = create_product(
            upc="TS", title="T-shirt", structure="parent", product_class="Clothing"
        )
        child = create_product(
            upc="TS-M", title="T-shirt M", parent=parent, attributes={"size": "M"}
        )

        report = self.run_import([{"upc": "TS-M", "attr:size": ""}])

        self.assertImported(report, updated=1)
        self.assertFalse(child.attribute_values.exists())

    def test_upcs_turned_into_numbers_by_excel_are_refused(self):
        create_product(upc="9781234567890", title="Snow Crash")

        report = self.run_import(
            [
                book(upc="9,78123E+12", recommended_products=""),
                book(upc="222", partner_sku="S2", recommended_products="9.78123e+12"),
            ]
        )

        self.assertEqual([error.line for error in report.errors], [2, 3])
        self.assertEqual(Product.objects.count(), 1)

    def test_a_short_line_clears_its_missing_cells_like_empty_ones(self):
        ProductAttributeFactory(
            product_class=self.book_class, code="pages", type="integer"
        )
        product = create_product(upc="111", title="Snow Crash", product_class="Book")
        product.description = "Old"
        product.attr.pages = 320
        product.save()
        content = "upc;title;attr:pages;description\r\n111;Snow Crash;320\r\n"

        report = self.run_import(content.encode())

        self.assertImported(report, updated=1)
        product.refresh_from_db()
        self.assertEqual(product.description, "")
        self.assertEqual(product.attr.pages, 320)

    def test_a_real_upc_with_an_e_is_not_taken_for_a_number(self):
        report = self.run_import(
            [book(upc="2024E01"), book(upc="1E5", partner_sku="S")]
        )

        self.assertImported(report, created=2)

    def test_an_excel_number_without_decimals_is_refused(self):
        report = self.run_import([book(upc="1E+12")])

        self.assertEqual([error.line for error in report.errors], [2])

    def test_a_line_longer_than_the_header_is_an_error(self):
        content = "upc;title;product_class\r\n111;Snow Crash;Book; small\r\n"

        report = self.run_import(content.encode())

        self.assertEqual([error.line for error in report.errors], [2])
        self.assertFalse(Product.objects.exists())

    def test_empty_cells_after_the_header_are_accepted(self):
        content = "upc;title;product_class\r\n111;Snow Crash;Book;;\r\n"

        report = self.run_import(content.encode())

        self.assertImported(report, created=1)

    def test_an_empty_category_name_is_an_error(self):
        report = self.run_import([book(categories="Books > ")])

        self.assertEqual(len(report.errors), 1)
        self.assertFalse(Category.objects.filter(name="").exists())

    def test_the_same_partner_twice_for_a_product_is_an_error(self):
        report = self.run_import([book(), book(price="20.00")])

        self.assertEqual([error.line for error in report.errors], [2])
        self.assertIn("3", report.errors[0].text)
        self.assertFalse(Product.objects.exists())

    def test_stock_lines_without_partner_column_must_agree(self):
        create_product(upc="111", partner_name="Book partner", price=D("1"))

        report = self.run_import(
            [{"upc": "111", "price": "10"}, {"upc": "111", "price": "12"}]
        )

        self.assertEqual([error.line for error in report.errors], [3])
        self.assertFalse(StockRecord.objects.filter(price=D("10")).exists())

    def test_attributes_differing_between_lines_give_a_warning(self):
        ProductAttributeFactory(
            product_class=self.book_class, code="pages", type="integer"
        )
        Partner.objects.create(name="Other partner")

        report = self.run_import(
            [
                book(**{"attr:pages": "320"}),
                book(partner="Other partner", partner_sku="O", **{"attr:pages": "1"}),
            ]
        )

        self.assertImported(report, created=1)
        self.assertEqual(
            [(warning.line, warning.text) for warning in report.warnings],
            [(3, '"attr:pages" differs from line 2: ignored.')],
        )

    def test_a_new_sku_adds_a_record_with_a_warning(self):
        product = create_product(
            upc="111", partner_name="Book partner", partner_sku="000123", price=D("1")
        )

        # "000123" whose leading zeros Excel dropped: never renamed
        report = self.run_import(
            [
                {
                    "upc": "111",
                    "partner": "Book partner",
                    "partner_sku": "123",
                    "price": "2",
                }
            ]
        )

        self.assertImported(report, updated=1)
        self.assertEqual(
            sorted(product.stockrecords.values_list("partner_sku", "price")),
            [("000123", D("1.00")), ("123", D("2.00"))],
        )
        self.assertEqual(len(report.warnings), 1)
        self.assertIn("000123", report.warnings[0].text)

    def test_a_second_sku_of_a_partner_adds_a_record(self):
        product = create_product(
            upc="111", partner_name="Book partner", partner_sku="SKU-1", price=D("1")
        )

        report = self.run_import(
            [
                book(partner_sku="SKU-1", price="1"),
                book(partner_sku="SKU-2", price="2"),
            ]
        )

        self.assertImported(report, updated=1)
        self.assertEqual(
            sorted(product.stockrecords.values_list("partner_sku", "price")),
            [("SKU-1", D("1.00")), ("SKU-2", D("2.00"))],
        )

    def test_a_long_description_is_read(self):
        description = "<p>" + "x" * 200_000 + "</p>"

        report = self.run_import([book(description=description)])

        self.assertImported(report, created=1)
        self.assertEqual(Product.objects.get().description, description)

    def test_empty_stock_cells_without_partner_column_need_no_record(self):
        report = self.run_import(
            [
                {
                    "upc": "NEW",
                    "title": "New",
                    "product_class": "Book",
                    "price": "",
                    "num_in_stock": "",
                }
            ]
        )

        self.assertImported(report, created=1)
        self.assertFalse(StockRecord.objects.exists())

    def test_an_id_with_other_digits_is_a_clear_error(self):
        create_product(upc=None, title="No UPC", product_class="Book")

        for value in ("²", "١"):
            with self.subTest(value=value):
                report = self.run_import([book(upc="", id=value)])

                self.assertEqual(
                    [error.text for error in report.errors],
                    ['"id" must be a number.'],
                )

    def test_an_id_after_the_line_that_gave_its_upc_is_the_same_product(self):
        product = create_product(upc=None, title="No UPC", product_class="Book")
        Partner.objects.create(name="Other partner")

        report = self.run_import(
            [
                book(id=str(product.pk), upc="NEW", title="No UPC"),
                book(
                    id=str(product.pk),
                    upc="",
                    title="No UPC",
                    partner="Other partner",
                    partner_sku="O",
                ),
            ]
        )

        self.assertEqual(len(report.errors), 1)
        self.assertIn("Same product as line 2", report.errors[0].text)

    def test_a_new_upc_on_the_id_of_another_product_gives_a_warning(self):
        product = create_product(upc="0123456789012", title="Snow Crash")

        report = self.run_import([book(id=str(product.pk), upc="123456789012")])

        self.assertImported(report, created=1)
        self.assertEqual(len(report.warnings), 1)
        self.assertIn("0123456789012", report.warnings[0].text)

    def test_a_utf8_file_with_a_bad_byte_is_not_read_as_windows_1252(self):
        content = make_csv([book(title="Été")]).replace(
            "Été".encode(), "Été \xe9".encode("latin-1")
        )
        self.assertTrue(content.startswith(b"\xef\xbb\xbf"))

        report = self.run_import(content)

        self.assertEqual([error.line for error in report.errors], [0])
        self.assertIn("UTF-8", report.errors[0].text)
        self.assertFalse(Product.objects.exists())

    def test_a_windows_1252_file_without_bom_is_still_read(self):
        report = self.run_import([book(title="Été")], encoding="cp1252")

        self.assertImported(report, created=1)
        self.assertEqual(Product.objects.get().title, "Été")

    def test_names_with_a_bare_separator_survive_the_export_format(self):
        Category.add_root(name="Mode").add_child(name="S|M>L")

        report = self.run_import([book(categories="Mode > S|M>L | Books")])

        self.assertImported(report, created=1)
        self.assertEqual(
            sorted(Product.objects.get().categories.values_list("name", flat=True)),
            ["Books", "S|M>L"],
        )
        self.assertFalse(Category.objects.filter(name="S").exists())

    def test_only_the_separators_of_the_export_split(self):
        Option.objects.create(name="S|M")
        report = self.run_import(
            [
                book(
                    categories="Hi-Fi>Audio | Books > Fiction|Comics",
                    product_options="S|M",
                )
            ]
        )

        self.assertImported(report, created=1)
        product = Product.objects.get()
        self.assertEqual(
            sorted(product.categories.values_list("name", flat=True)),
            ["Fiction|Comics", "Hi-Fi>Audio"],
        )
        self.assertEqual(
            list(product.product_options.values_list("name", flat=True)), ["S|M"]
        )

    def test_several_records_of_a_partner_need_the_sku_column(self):
        product = create_product(
            upc="111", partner_name="Book partner", partner_sku="A", price=D("10")
        )
        create_stockrecord(
            product, price=D("20"), partner_name="Book partner", partner_sku="B"
        )

        report = self.run_import(
            [{"upc": "111", "partner": "Book partner", "price": "15"}]
        )

        self.assertEqual(len(report.errors), 1)
        self.assertIn("partner_sku", report.errors[0].text)
        self.assertFalse(product.stockrecords.filter(price=D("15")).exists())

    def test_a_stock_only_file_ignores_the_product_validation(self):
        product = create_product(
            upc="111",
            product_class="Book",
            partner_name="Book partner",
            partner_sku="S",
            price=D("1"),
        )
        # a required attribute added after the product was created
        ProductAttributeFactory(
            product_class=self.book_class, code="author", type="text", required=True
        )

        report = self.run_import([{"upc": "111", "price": "9", "num_in_stock": "4"}])

        self.assertImported(report, updated=1)
        record = product.stockrecords.get()
        self.assertEqual((record.price, record.num_in_stock), (D("9.00"), 4))

    def test_a_file_editing_the_product_still_validates_it(self):
        create_product(upc="111", product_class="Book")
        ProductAttributeFactory(
            product_class=self.book_class, code="author", type="text", required=True
        )

        report = self.run_import([{"upc": "111", "title": "New"}])

        self.assertEqual(len(report.errors), 1)
        self.assertIn("author", report.errors[0].text)

    def test_a_new_stock_record_needs_a_sku(self):
        for row in (
            {
                "upc": "U1",
                "title": "T",
                "product_class": "Book",
                "partner": "Book partner",
                "price": "5",
            },
            book(partner_sku=""),
        ):
            with self.subTest(columns=list(row)):
                report = self.run_import([row])

                self.assertEqual(len(report.errors), 1)
                self.assertIn("SKU", report.errors[0].text)
                self.assertFalse(Product.objects.exists())

    def test_a_standalone_product_becomes_a_variant_when_the_file_clears_its_links(
        self,
    ):
        parent = create_product(
            upc="P", title="Parent", structure="parent", product_class="Book"
        )
        product = create_product(upc="C", title="C", product_class="Book")
        product.categories.add(Category.add_root(name="Cat"))
        product.product_options.add(Option.objects.create(name="Gift"))

        report = self.run_import(
            [
                {
                    "upc": "C",
                    "structure": "child",
                    "parent_upc": "P",
                    "title": "Variant",
                    "product_class": "Book",
                    "categories": "",
                    "product_options": "",
                }
            ]
        )

        self.assertImported(report, updated=1)
        product.refresh_from_db()
        self.assertEqual(product.parent, parent)
        self.assertFalse(product.categories.exists())
        self.assertFalse(product.product_options.exists())

    def test_a_utf8_file_without_bom_with_a_bad_byte_is_refused(self):
        content = "upc;title;product_class\r\nZ;Café élégant;Book\r\n".encode() + (
            b"Y;bad\x92;Book\r\n"
        )

        report = self.run_import(content)

        self.assertEqual([error.line for error in report.errors], [0])
        self.assertIn("UTF-8", report.errors[0].text)
        self.assertFalse(Product.objects.exists())

    def test_french_typography_in_windows_1252_is_read(self):
        # "é", then a no-break space and "»": bytes that look like UTF-8
        report = self.run_import(
            [book(title="Thé à la menthe", description="«\u00a0Thé\u00a0»")],
            encoding="cp1252",
        )

        self.assertImported(report, created=1)
        self.assertEqual(Product.objects.get().description, "«\u00a0Thé\u00a0»")

    def test_skus_turned_into_numbers_by_excel_are_refused(self):
        report = self.run_import([book(partner_sku="3,76E+12")])

        self.assertEqual([error.line for error in report.errors], [2])

    def test_a_name_shared_by_two_partners_is_an_error(self):
        Partner.objects.create(name="Book partner")

        report = self.run_import([book()])

        self.assertEqual(len(report.errors), 1)
        self.assertIn("Book partner", report.errors[0].text)
        self.assertFalse(Product.objects.exists())

    def test_text_cells_keep_their_spaces_and_line_breaks(self):
        ProductAttributeFactory(
            product_class=self.book_class, code="notes", type="richtext"
        )
        ProductAttributeFactory(
            product_class=self.book_class, code="pages", type="integer"
        )

        report = self.run_import(
            [
                book(
                    title="  Snow Crash ",
                    description="  <p>Hi</p>\n",
                    **{"attr:notes": "<p>A</p>\n", "attr:pages": " 320 "},
                )
            ]
        )

        self.assertImported(report, created=1)
        product = Product.objects.get()
        self.assertEqual(product.title, "Snow Crash")
        self.assertEqual(product.description, "  <p>Hi</p>\n")
        self.assertEqual(product.attr.notes, "<p>A</p>\n")
        self.assertEqual(product.attr.pages, 320)

    def test_a_recommendation_listed_twice_keeps_its_first_place(self):
        create_product(upc="A", title="A")
        create_product(upc="B", title="B")

        report = self.run_import([book(recommended_products="A | B | A")])

        self.assertImported(report, created=1)
        product = Product.objects.get(upc="111")
        self.assertEqual(
            [p.upc for p in product.sorted_recommended_products], ["A", "B"]
        )

    def test_an_unreadable_record_gives_its_spreadsheet_row(self):
        def reader(*args, **kwargs):
            yield ["upc", "title", "description"]
            yield ["111", "Snow Crash", "one\ntwo\nthree"]
            raise csv.Error("field larger than field limit")

        with mock.patch("apps.dashboard.catalogue.importers.csv.reader", reader):
            report = self.run_import(b"upc;title\n")

        self.assertEqual([error.line for error in report.errors], [3])

    def test_a_recommended_id_is_never_taken_for_a_upc(self):
        target = create_product(upc=None, title="No UPC")
        create_product(upc=str(target.pk), title="UPC equal to the id")

        report = self.run_import([book(recommended_products=f"#{target.pk}")])

        self.assertImported(report, created=1)
        product = Product.objects.get(upc="111")
        self.assertEqual(list(product.recommended_products.all()), [target])

    def test_the_sku_of_a_stock_only_file_is_never_renamed(self):
        product = create_product(
            upc="111", partner_name="Book partner", partner_sku="00123", price=D("1")
        )

        report = self.run_import(
            [{"upc": "111", "partner_sku": "123", "num_in_stock": "4"}]
        )

        self.assertEqual(len(report.errors), 1)
        self.assertIn("00123", report.errors[0].text)
        self.assertEqual(product.stockrecords.get().partner_sku, "00123")

    def test_the_same_sku_in_a_stock_only_file_updates_the_record(self):
        product = create_product(
            upc="111", partner_name="Book partner", partner_sku="00123", price=D("1")
        )

        report = self.run_import(
            [{"upc": "111", "partner_sku": "00123", "num_in_stock": "4"}]
        )

        self.assertImported(report, updated=1)
        self.assertEqual(product.stockrecords.get().num_in_stock, 4)

    def test_stock_on_a_parent_in_a_stock_only_file_is_an_error(self):
        create_product(upc="P", title="Parent", structure="parent")

        report = self.run_import([{"upc": "P", "price": "19.90"}])

        self.assertEqual(len(report.errors), 1)
        self.assertIn("parent", report.errors[0].text)

    def test_the_bad_byte_of_a_utf8_file_is_given_from_the_start(self):
        content = make_csv([book(title="abc")]).replace(b"abc", b"abc\xff")

        report = self.run_import(content)

        position = content.index(b"\xff") + 1
        self.assertEqual(len(report.errors), 1)
        self.assertIn(str(position), report.errors[0].text)

    def test_french_thousands_separators(self):
        ProductAttributeFactory(
            product_class=self.book_class, code="weight", type="float"
        )

        report = self.run_import(
            [
                book(
                    price="1\u00a0234,50",
                    num_in_stock="1\u202f200",
                    **{"attr:weight": "1\u00a0000,5"},
                )
            ],
            encoding="utf-8-sig",
        )

        self.assertImported(report, created=1)
        record = StockRecord.objects.get()
        self.assertEqual((record.price, record.num_in_stock), (D("1234.50"), 1200))
        self.assertEqual(Product.objects.get().attr.weight, 1000.5)

    def test_alerts_are_sent_even_if_the_index_fails(self):
        product = create_product(
            upc="111",
            product_class="Book",
            partner_name="Book partner",
            partner_sku="SKU-111",
            price=D("17.99"),
            num_in_stock=0,
        )
        ProductAlertFactory(product=product)
        with mock.patch.object(
            DeferrableSignalProcessor,
            "flush",
            side_effect=RuntimeError("index locked"),
        ) as flush:
            with self.captureOnCommitCallbacks(execute=True):
                report = self.run_import([book()])

        self.assertTrue(report.committed)
        flush.assert_called_once()
        self.assertEqual(len(mail.outbox), 1)


class ProductImportAlertsTest(ImporterTestCase):
    """The "back in stock" emails only go out once the import is committed."""

    def setUp(self):
        super().setUp()
        self.product = create_product(
            upc="111",
            product_class="Book",
            partner_name="Book partner",
            partner_sku="SKU-111",
            price=D("17.99"),
            num_in_stock=0,
        )
        ProductAlertFactory(product=self.product)

    def test_the_preview_sends_no_email(self):
        with self.captureOnCommitCallbacks(execute=True):
            report = self.run_import([book()], dry_run=True)
        self.assertImported(report, updated=1)
        self.assertEqual(mail.outbox, [])
        self.assertEqual(self.product.productalert_set.get().status, "Active")

    def test_the_import_sends_them_after_the_commit(self):
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            self.run_import([book()])
        self.assertEqual(mail.outbox, [])

        for callback in callbacks:
            callback()

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self.product.productalert_set.get().status, "Closed")

    def test_other_stock_saves_still_send_them(self):
        self.product.stockrecords.get()
        record = self.product.stockrecords.get()
        record.num_in_stock = 3
        record.save()
        self.assertEqual(len(mail.outbox), 1)


class ProductImageImportTest(ImporterTestCase):
    def setUp(self):
        super().setUp()
        media_root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media_root, ignore_errors=True)
        settings_override = override_settings(MEDIA_ROOT=media_root)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        default_storage.save("images/products/a.jpg", ContentFile(b"jpg"))
        default_storage.save("categories/banner.jpg", ContentFile(b"jpg"))

    def test_attaches_the_images_of_this_site(self):
        report = self.run_import(
            [book(images="https://shop.example/media/images/products/a.jpg")]
        )

        self.assertImported(report, created=1)
        self.assertEqual(
            [image.original.name for image in Product.objects.get().images.all()],
            ["images/products/a.jpg"],
        )

    def test_an_image_already_attached_is_not_added_again(self):
        self.run_import([book(images="/media/images/products/a.jpg")])
        self.run_import([book(images="/media/images/products/a.jpg")])
        self.assertEqual(ProductImage.objects.count(), 1)

    def test_never_downloads_other_images(self):
        with mock.patch("urllib.request.urlopen") as urlopen:
            report = self.run_import(
                [
                    book(
                        images="https://cdn.example/x.jpg"
                        " | /media/images/products/missing.jpg"
                        " | /media/../settings.py"
                        # another media: deleting the product image would
                        # delete the category's file
                        " | /media/categories/banner.jpg"
                    )
                ]
            )

        urlopen.assert_not_called()
        self.assertImported(report, created=1)
        self.assertEqual(len(report.warnings), 4)
        self.assertFalse(ProductImage.objects.exists())

    def test_an_image_of_another_product_is_not_shared(self):
        other = create_product(upc="OTHER")
        ProductImage.objects.create(product=other, original="images/products/a.jpg")

        report = self.run_import([book(images="/media/images/products/a.jpg")])

        self.assertImported(report, created=1)
        self.assertEqual(len(report.warnings), 1)
        self.assertEqual(ProductImage.objects.count(), 1)


class ProductImportIndexingTest(TemporaryIndexMixin, ImporterTestCase):
    def test_the_preview_indexes_nothing(self):
        self.run_import([book()], dry_run=True)
        self.assertEqual(self.indexed_titles(), [])

    def test_the_import_indexes_after_the_commit(self):
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            self.run_import([book()])
        self.assertEqual(self.indexed_titles(), [])

        for callback in callbacks:
            callback()

        self.assertEqual(self.indexed_titles(), ["Snow Crash"])


class ProductImportViewTest(ImporterTestCase):
    url = reverse("dashboard:catalogue-product-import")
    list_url = reverse("dashboard:catalogue-product-list")

    def setUp(self):
        super().setUp()
        self.staff = User.objects.create_user(
            "staff", "staff@example.com", "pw", is_staff=True, is_superuser=True
        )
        self.client.force_login(self.staff)

    def upload(self, rows, name="produits.csv"):
        return self.client.post(
            self.url, {"file": ContentFile(make_csv(rows), name=name)}
        )

    def test_preview_then_confirm(self):
        response = self.upload([book()])

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["report"].created, 1)
        token = response.context["token"]
        self.assertTrue(token)
        self.assertContains(response, "Snow Crash")
        self.assertFalse(Product.objects.exists())

        response = self.client.post(self.url, {"token": token})

        self.assertRedirects(response, self.list_url, fetch_redirect_response=False)
        self.assertTrue(Product.objects.filter(upc="111").exists())
        # the token is used once
        response = self.client.post(self.url, {"token": token})
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.assertEqual(Product.objects.count(), 1)

    def test_a_file_with_errors_cannot_be_confirmed(self):
        response = self.upload([book(product_class="Unknown")])

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["token"])
        self.assertContains(response, "Unknown")
        self.assertNotContains(response, 'name="token"')

    def test_only_csv_files(self):
        response = self.upload([book()], name="produits.xlsx")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)
        self.assertNotIn("report", response.context)

    def test_an_unknown_token_sends_back_to_the_form(self):
        response = self.client.post(self.url, {"token": "0" * 32})
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        response = self.client.post(self.url, {"token": "../../x"})
        self.assertRedirects(response, self.url, fetch_redirect_response=False)

    def test_a_token_taken_by_another_request_is_not_imported_twice(self):
        token = self.upload([book(upc="")]).context["token"]

        # the other confirmation deleted the token between our get and delete
        with mock.patch(
            "apps.dashboard.catalogue.views.cache.delete", return_value=False
        ):
            response = self.client.post(self.url, {"token": token})

        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.assertFalse(Product.objects.exists())

    def test_a_file_the_cache_refuses_gets_no_token(self):
        with mock.patch("apps.dashboard.catalogue.views.cache.get", return_value=None):
            response = self.upload([book()])

        self.assertIsNone(response.context["token"])
        self.assertEqual(len(response.context["report"].errors), 1)
        self.assertNotContains(response, 'name="token"')

    def test_an_unexpected_error_at_the_confirmation_is_explained(self):
        response = self.upload([book()])
        token = response.context["token"]

        with mock.patch(
            "apps.dashboard.catalogue.views.ProductCsvImporter.run",
            side_effect=TypeError("boom"),
        ), self.assertLogs("apps.dashboard.catalogue.views", "ERROR"):
            response = self.client.post(self.url, {"token": token}, follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "nothing was imported")
        self.assertFalse(Product.objects.exists())

    def test_a_failed_confirmation_shows_a_clean_form(self):
        token = self.upload([book()]).context["token"]
        create_product(upc="OTHER", partner_name="Book partner", partner_sku="SKU-111")

        response = self.client.post(self.url, {"token": token})

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["report"].errors)
        self.assertFalse(response.context["form"].is_bound)

    def test_the_token_of_another_user_is_refused(self):
        token = self.upload([book()]).context["token"]
        other = User.objects.create_user(
            "other", "other@example.com", "pw", is_staff=True, is_superuser=True
        )
        self.client.force_login(other)

        response = self.client.post(self.url, {"token": token})

        self.assertEqual(response.status_code, 404)
        self.assertFalse(Product.objects.exists())

    def test_the_button_is_next_to_the_bulk_actions(self):
        create_product(upc="111")
        response = self.client.get(self.list_url)
        self.assertContains(response, 'id="product-import-button"')
        self.assertContains(response, self.url)

    def test_the_button_without_products(self):
        response = self.client.get(self.list_url)
        self.assertContains(response, 'id="product-import-button"')

    def test_staff_without_add_category_cannot_create_categories(self):
        user = User.objects.create_user(
            "editor", "editor@example.com", "pw", is_staff=True
        )
        user.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="catalogue",
                codename__in=["view_product", "add_product", "change_product"],
            )
        )
        self.client.force_login(user)

        response = self.upload([book(categories="New category")])

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["token"])
        self.assertContains(response, "New category")
        self.assertFalse(Category.objects.exists())

        user.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="catalogue", codename="add_category"
            )
        )
        user = User.objects.get(pk=user.pk)  # permissions cache
        self.client.force_login(user)
        response = self.upload([book(categories="New category")])
        self.assertTrue(response.context["token"])

    def test_partner_users_cannot_import(self):
        partner_user = User.objects.create_user("partner", "p@example.com", "pw")
        partner_user.user_permissions.add(
            Permission.objects.get(codename="dashboard_access")
        )
        create_product(upc="MINE", partner_name="Mine", partner_users=[partner_user])
        self.client.force_login(partner_user)

        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'id="product-import-button"')
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.upload([book()]).status_code, 403)
