import csv
import io
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from oscar.core.loading import get_model
from oscar.test.factories import create_product, create_stockrecord

Category = get_model("catalogue", "Category")
ProductCategory = get_model("catalogue", "ProductCategory")
ProductImage = get_model("catalogue", "ProductImage")
Option = get_model("catalogue", "Option")

User = get_user_model()

ACTION = "export_products_csv"


class ProductCsvExportTest(TestCase):
    url = reverse("dashboard:catalogue-product-list")

    def setUp(self):
        self.staff = User.objects.create_user(
            "staff", "staff@example.com", "pw", is_staff=True, is_superuser=True
        )
        self.client.force_login(self.staff)

    def export(self, data, query=""):
        response = self.client.post(self.url + query, {"action": ACTION, **data})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn("attachment;", response["Content-Disposition"])
        content = b"".join(response.streaming_content).decode("utf-8")
        self.assertTrue(content.startswith("﻿"))
        return list(csv.DictReader(io.StringIO(content[1:]), delimiter=";"))

    def test_action_is_offered_with_oscar_actions(self):
        create_product(title="Book", price=D("5.00"))
        actions = self.client.get(self.url).context["actions"]
        self.assertIn(ACTION, actions)
        self.assertIn("make_products_public", actions)
        self.assertIn("set_product_price", actions)

    def test_exports_selected_products(self):
        books = Category.add_root(name="Books")
        fiction = books.add_child(name="Fiction")
        selected = create_product(
            upc="111", title="Snow Crash", price=D("17.99"), num_in_stock=5
        )
        ProductCategory.objects.create(product=selected, category=fiction)
        other = create_product(upc="222", title="Neuromancer", price=D("7.99"))
        create_product(upc="333", title="Not selected", price=D("1.00"))

        rows = self.export({"selected_product": [selected.pk, other.pk]})

        self.assertEqual([row["upc"] for row in rows], ["222", "111"])
        snow = rows[1]
        self.assertEqual(snow["title"], "Snow Crash")
        self.assertEqual(snow["structure"], "standalone")
        self.assertEqual(snow["categories"], "Books > Fiction")
        self.assertEqual(snow["price"], "17.99")
        self.assertEqual(snow["num_in_stock"], "5")
        self.assertEqual(snow["is_public"], "1")

    def test_one_line_per_stockrecord(self):
        product = create_product(upc="111", price=D("5.00"), partner_name="A")
        create_stockrecord(product, price=D("6.00"), partner_name="B")
        rows = self.export({"selected_product": [product.pk]})
        self.assertEqual(
            sorted((row["partner"], row["price"]) for row in rows),
            [("A", "5.00"), ("B", "6.00")],
        )

    def test_product_without_stockrecord_is_exported(self):
        product = create_product(upc="111")
        rows = self.export({"selected_product": [product.pk]})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["partner"], "")
        self.assertEqual(rows[0]["price"], "")

    def test_parent_brings_its_variants(self):
        parent = create_product(upc="P", title="T-shirt", structure="parent")
        create_product(upc="P-S", title="T-shirt S", parent=parent, price=D("10"))
        create_product(upc="P-M", title="T-shirt M", parent=parent, price=D("10"))

        rows = self.export({"selected_product": [parent.pk]})

        self.assertEqual([row["upc"] for row in rows], ["P", "P-M", "P-S"])
        self.assertEqual([row["parent_upc"] for row in rows], ["", "P", "P"])

    def test_select_across_exports_the_whole_filtered_list(self):
        for i in range(30):  # more than one dashboard page
            create_product(upc=f"BOOK{i}", title=f"Book {i}", price=D("1.00"))
        create_product(upc="SHIRT", title="Shirt", price=D("1.00"))

        rows = self.export({"select_across": "1"}, query="?title=Book")

        self.assertEqual(len(rows), 30)
        self.assertNotIn("SHIRT", {row["upc"] for row in rows})

    def test_formulas_are_neutralised(self):
        product = create_product(
            upc="111", title='=HYPERLINK("http://evil.example","x")', price=D("1")
        )
        rows = self.export({"selected_product": [product.pk]})
        self.assertEqual(rows[0]["title"], '\'=HYPERLINK("http://evil.example","x")')

    def test_no_selection_redirects_with_error(self):
        response = self.client.post(self.url, {"action": ACTION})
        self.assertEqual(response.status_code, 302)

    def test_partner_user_only_gets_its_products_and_prices(self):
        partner_user = User.objects.create_user("partner", "p@example.com", "pw")
        partner_user.user_permissions.add(
            Permission.objects.get(codename="dashboard_access")
        )
        mine = create_product(
            upc="MINE",
            price=D("5.00"),
            partner_name="Mine",
            partner_users=[partner_user],
        )
        create_stockrecord(mine, price=D("4.00"), partner_name="Competitor")
        theirs = create_product(upc="THEIRS", price=D("5.00"), partner_name="Other")
        self.client.force_login(partner_user)

        rows = self.export({"selected_product": [mine.pk, theirs.pk]})

        self.assertEqual(
            [(row["upc"], row["partner"]) for row in rows], [("MINE", "Mine")]
        )

    def test_exports_every_product_field(self):
        product = create_product(
            upc="111",
            title="Snow Crash",
            price=D("17.99"),
            slug="snow-crash",
            code="SC-1",
            meta_title="Snow Crash, le roman",
            meta_description="Cyberpunk",
            priority=3,
            is_discountable=False,
        )
        product.stockrecords.update(low_stock_threshold=2)
        recommended = create_product(upc="222", title="Neuromancer")
        product.recommended_products.add(recommended)
        product.product_options.add(Option.objects.create(name="Gift wrap"))

        row = self.export({"selected_product": [product.pk]})[0]

        self.assertEqual(row["code"], "SC-1")
        self.assertEqual(row["slug"], "snow-crash")
        self.assertEqual(row["meta_title"], "Snow Crash, le roman")
        self.assertEqual(row["meta_description"], "Cyberpunk")
        self.assertEqual(row["priority"], "3")
        self.assertEqual(row["is_discountable"], "0")
        self.assertEqual(row["low_stock_threshold"], "2")
        self.assertEqual(row["recommended_products"], "222")
        self.assertEqual(row["product_options"], "Gift wrap")
        self.assertRegex(row["date_created"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

    def test_exports_all_images_in_display_order(self):
        product = create_product(upc="111", price=D("1"))
        ProductImage.objects.create(
            product=product, original="images/products/b.jpg", display_order=1
        )
        ProductImage.objects.create(
            product=product, original="images/products/a.jpg", display_order=0
        )

        row = self.export({"selected_product": [product.pk]})[0]

        self.assertEqual(
            row["images"],
            "http://testserver/media/images/products/a.jpg"
            " | http://testserver/media/images/products/b.jpg",
        )

    def test_one_column_per_attribute(self):
        parent = create_product(
            upc="P", title="T-shirt", structure="parent", product_class="Clothing"
        )
        create_product(
            upc="P-M",
            title="T-shirt M",
            parent=parent,
            price=D("10"),
            product_class="Clothing",
            attributes={"size": "M", "colour": "Blue"},
        )
        book = create_product(
            upc="B", title="Book", price=D("5"), attributes={"pages": 320}
        )

        rows = self.export({"selected_product": [parent.pk, book.pk]})

        self.assertEqual(
            [key for key in rows[0] if key.startswith("attr:")],
            ["attr:colour", "attr:pages", "attr:size"],
        )
        by_upc = {row["upc"]: row for row in rows}
        self.assertEqual(by_upc["P-M"]["attr:size"], "M")
        self.assertEqual(by_upc["P-M"]["attr:colour"], "Blue")
        self.assertEqual(by_upc["P-M"]["attr:pages"], "")
        self.assertEqual(by_upc["B"]["attr:pages"], "320")
        self.assertEqual(by_upc["P"]["attr:size"], "")

    def test_no_attribute_column_without_attribute_values(self):
        product = create_product(upc="111", price=D("1"))
        row = self.export({"selected_product": [product.pk]})[0]
        self.assertFalse([key for key in row if key.startswith("attr:")])
