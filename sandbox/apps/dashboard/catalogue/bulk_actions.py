import csv
import datetime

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
ProductAttributeValue = get_model("catalogue", "ProductAttributeValue")
ProductRecommendation = get_model("catalogue", "ProductRecommendation")
StockRecord = get_model("partner", "StockRecord")

# Excel (and LibreOffice) run a cell starting with one of these as a formula:
# a product title like "=HYPERLINK(...)" must stay text in the export.
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

# separates the values of a multi-valued cell (categories, images, ...)
MULTI_SEPARATOR = " | "

# prefix of the attribute columns: "attr:size", "attr:colour"
ATTRIBUTE_PREFIX = "attr:"


def neutralise(value):
    if isinstance(value, str) and value.startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


def format_datetime(value):
    # with the seconds: the import writes the attributes back as read
    return timezone.localtime(value).strftime("%Y-%m-%d %H:%M:%S") if value else ""


def blank_if_none(value):
    return "" if value is None else value


class Echo:
    """File-like object whose write() returns the line, for csv.writer to
    feed a StreamingHttpResponse."""

    def write(self, value):
        return value


class ExportProductsCsvAction(BulkAction):
    """Download the selected products and their variants as a CSV file, one
    line per product and stock record. With "Select all N products" (select
    across), it exports every product the list holds, filters included.

    Every field of the product is exported, all its images, and one
    "attr:<code>" column per attribute that the exported products have a value
    for."""

    label = _("Export products (CSV)")

    columns = (
        "id",
        "upc",
        "code",
        "structure",
        "parent_upc",
        "parent_id",
        "title",
        "slug",
        "product_class",
        "categories",
        "is_public",
        "is_discountable",
        "priority",
        "rating",
        "partner",
        "partner_sku",
        "price",
        "currency",
        "num_in_stock",
        "num_allocated",
        "low_stock_threshold",
        "images",
        "product_options",
        "recommended_products",
        "meta_title",
        "meta_description",
        "date_created",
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
        attribute_values = ProductAttributeValue.objects.select_related(
            "attribute", "value_option"
        ).prefetch_related("value_multi_option")
        # parent first, then its variants, in a stable order
        return (
            products.distinct()
            .select_related("parent", "product_class")
            .prefetch_related(
                Prefetch("stockrecords", queryset=stockrecords),
                Prefetch("attribute_values", queryset=attribute_values),
                "categories",
                "images",
                "product_options",
                # by ranking, which the import reads back from the order
                Prefetch(
                    "primary_recommendations",
                    queryset=ProductRecommendation.objects.select_related(
                        "recommendation"
                    ).order_by("-ranking", "pk"),
                ),
            )
            .order_by("parent__title", "parent_id", "title", "pk")
        )

    def get_attribute_codes(self, products):
        """Codes of the attributes the exported products have a value for, so
        that the file only gets the columns it needs."""
        return sorted(
            set(
                ProductAttributeValue.objects.filter(
                    product__in=products.order_by().values("pk")
                ).values_list("attribute__code", flat=True)
            )
        )

    def rows(self, request, products):
        writer = csv.writer(Echo(), delimiter=self.delimiter)
        category_names = dict(Category.objects.values_list("path", "name"))
        attribute_codes = self.get_attribute_codes(products)
        yield "﻿"  # BOM: Excel reads the file as UTF-8
        yield writer.writerow(
            list(self.columns) + [ATTRIBUTE_PREFIX + code for code in attribute_codes]
        )
        for product in products.iterator(chunk_size=self.chunk_size):
            for row in self.product_rows(
                request, product, category_names, attribute_codes
            ):
                yield writer.writerow([neutralise(value) for value in row])

    def product_rows(self, request, product, category_names, attribute_codes):
        product_class = product.get_product_class()
        common = {
            "id": product.pk,
            "upc": product.upc or "",
            "code": product.code or "",
            "structure": product.structure,
            "parent_upc": (product.parent.upc or "") if product.parent else "",
            # the import finds a parent without UPC by its id
            "parent_id": (
                product.parent_id if product.parent and not product.parent.upc else ""
            ),
            "title": product.get_title(),
            "slug": product.slug,
            "product_class": product_class.name if product_class else "",
            "categories": MULTI_SEPARATOR.join(
                self.category_full_name(category, category_names)
                for category in product.categories.all()
            ),
            "is_public": self.boolean(product.is_public),
            "is_discountable": self.boolean(product.is_discountable),
            "priority": product.priority,
            "rating": blank_if_none(product.rating),
            "images": MULTI_SEPARATOR.join(
                request.build_absolute_uri(image.original.url)
                for image in product.images.all()
                if image.original
            ),
            "product_options": MULTI_SEPARATOR.join(
                option.name for option in product.product_options.all()
            ),
            "recommended_products": MULTI_SEPARATOR.join(
                # "#42": the id of a product without UPC, never taken for
                # the UPC "42" by the import
                link.recommendation.upc or f"#{link.recommendation.pk}"
                for link in product.primary_recommendations.all()
            ),
            "meta_title": product.meta_title or "",
            "meta_description": product.meta_description or "",
            "date_created": format_datetime(product.date_created),
            "date_updated": format_datetime(product.date_updated),
            "description": product.description or "",
        }
        attributes = {
            value.attribute.code: self.attribute_value(request, value)
            for value in product.attribute_values.all()
        }
        attribute_cells = [attributes.get(code, "") for code in attribute_codes]

        stockrecords = list(product.stockrecords.all()) or [None]
        for record in stockrecords:
            row = dict(common)
            if record is not None:
                row.update(
                    partner=record.partner.name,
                    partner_sku=record.partner_sku,
                    price=blank_if_none(record.price),
                    currency=record.price_currency,
                    num_in_stock=blank_if_none(record.num_in_stock),
                    num_allocated=blank_if_none(record.num_allocated),
                    low_stock_threshold=blank_if_none(record.low_stock_threshold),
                )
            yield [row.get(column, "") for column in self.columns] + attribute_cells

    @staticmethod
    def boolean(value):
        return "1" if value else "0"

    def attribute_value(self, request, value):
        """The value of an attribute as one cell: files and images as absolute
        URLs, booleans as 1/0 like the other columns, rich text with its HTML
        (like the description), options by their label."""
        attribute = value.attribute
        if attribute.type in (attribute.FILE, attribute.IMAGE):
            stored = value.value
            return request.build_absolute_uri(stored.url) if stored else ""
        if attribute.type == attribute.BOOLEAN:
            return self.boolean(value.value)
        if attribute.type == attribute.RICHTEXT:
            return value.value or ""
        if attribute.type == attribute.MULTI_OPTION:
            return MULTI_SEPARATOR.join(
                str(option) for option in value.value_multi_option.all()
            )
        if attribute.type == attribute.DATETIME and value.value:
            return format_datetime(value.value)
        if isinstance(value.value, datetime.date):
            return value.value.isoformat()
        return blank_if_none(value.value_as_text)

    @staticmethod
    def category_full_name(category, category_names):
        """ "Books > Fiction > Computers", from the treebeard path, without a
        query per category."""
        steplen = Category.steplen
        return " > ".join(
            category_names.get(category.path[:end], "")
            for end in range(steplen, len(category.path) + 1, steplen)
        )
