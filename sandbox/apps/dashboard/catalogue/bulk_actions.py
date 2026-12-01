import csv

from django.db.models import Prefetch, Q
from django.http import StreamingHttpResponse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from oscar.apps.dashboard.catalogue.bulk_actions import *  # noqa: F401,F403 pylint: disable=wildcard-import,unused-wildcard-import
from oscar.core.loading import get_class, get_model
from oscar.views.generic import BulkAction

partner_product_visibility_q = get_class(
    "dashboard.catalogue.utils", "partner_product_visibility_q"
)
Category = get_model("catalogue", "Category")
Product = get_model("catalogue", "Product")
StockRecord = get_model("partner", "StockRecord")

# Excel (and LibreOffice) run a cell starting with one of these as a formula:
# a product title like "=HYPERLINK(...)" must stay text in the export.
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def neutralise(value):
    if isinstance(value, str) and value.startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


class Echo:
    """File-like object whose write() returns the line, for csv.writer to
    feed a StreamingHttpResponse."""

    def write(self, value):
        return value


class ExportProductsCsvAction(BulkAction):
    """Download the selected products and their variants as a CSV file, one
    line per product and stock record. With "Select all N products" (select
    across), it exports every product the list holds, filters included."""

    label = _("Export products (CSV)")

    columns = (
        "id",
        "upc",
        "structure",
        "parent_upc",
        "title",
        "product_class",
        "categories",
        "is_public",
        "partner",
        "partner_sku",
        "price",
        "currency",
        "num_in_stock",
        "num_allocated",
        "image_url",
        "date_updated",
        "description",
    )
    delimiter = ";"  # what Excel expects with French regional settings
    chunk_size = 500

    def execute(self, request, objects):
        products = self.get_products(request, objects)
        response = StreamingHttpResponse(
            self.rows(request, products), content_type="text/csv; charset=utf-8"
        )
        filename = timezone.localtime().strftime("produits-%Y%m%d-%H%M.csv")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    def get_products(self, request, objects):
        products = Product.objects.filter(
            Q(pk__in=objects.values("pk")) | Q(parent_id__in=objects.values("pk"))
        )
        stockrecords = StockRecord.objects.select_related("partner").order_by("pk")
        if not request.user.is_staff:
            # a partner user only gets the products and prices of its partners
            products = products.filter(partner_product_visibility_q(request.user))
            stockrecords = stockrecords.filter(partner__users__pk=request.user.pk)
        # parent first, then its variants, in a stable order
        return (
            products.distinct()
            .select_related("parent", "product_class")
            .prefetch_related(
                Prefetch("stockrecords", queryset=stockrecords),
                "categories",
                "images",
            )
            .order_by("parent__title", "parent_id", "title", "pk")
        )

    def rows(self, request, products):
        writer = csv.writer(Echo(), delimiter=self.delimiter)
        category_names = dict(Category.objects.values_list("path", "name"))
        yield "﻿"  # BOM: Excel reads the file as UTF-8
        yield writer.writerow(self.columns)
        for product in products.iterator(chunk_size=self.chunk_size):
            for row in self.product_rows(request, product, category_names):
                yield writer.writerow([neutralise(value) for value in row])

    def product_rows(self, request, product, category_names):
        images = list(product.images.all())
        image_url = ""
        if images and images[0].original:
            image_url = request.build_absolute_uri(images[0].original.url)
        common = {
            "id": product.pk,
            "upc": product.upc or "",
            "structure": product.structure,
            "parent_upc": (product.parent.upc or "") if product.parent else "",
            "title": product.get_title(),
            "product_class": (
                product.get_product_class().name if product.get_product_class() else ""
            ),
            "categories": " | ".join(
                self.category_full_name(category, category_names)
                for category in product.categories.all()
            ),
            "is_public": "1" if product.is_public else "0",
            "image_url": image_url,
            "date_updated": timezone.localtime(product.date_updated).strftime(
                "%Y-%m-%d %H:%M"
            ),
            "description": product.description or "",
        }
        stockrecords = list(product.stockrecords.all()) or [None]
        for record in stockrecords:
            row = dict(common)
            if record is not None:
                row.update(
                    partner=record.partner.name,
                    partner_sku=record.partner_sku,
                    price="" if record.price is None else str(record.price),
                    currency=record.price_currency,
                    num_in_stock=(
                        "" if record.num_in_stock is None else record.num_in_stock
                    ),
                    num_allocated=(
                        "" if record.num_allocated is None else record.num_allocated
                    ),
                )
            yield [row.get(column, "") for column in self.columns]

    @staticmethod
    def category_full_name(category, category_names):
        """ "Books > Fiction > Computers", from the treebeard path, without a
        query per category."""
        steplen = Category.steplen
        return " > ".join(
            category_names.get(category.path[:end], "")
            for end in range(steplen, len(category.path) + 1, steplen)
        )
