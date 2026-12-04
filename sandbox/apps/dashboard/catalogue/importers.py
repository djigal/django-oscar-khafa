"""Import of the products CSV written by ExportProductsCsvAction.

A product of the file is matched by its UPC, or by its id when its UPC is
empty: matched, it is updated, otherwise created. The file may only hold some
of the columns (``upc;price;num_in_stock``): a missing column leaves the field
as it is, an empty cell clears an optional field.

The whole file goes in one transaction, rolled back for the preview and when a
line has an error: the preview comes from a real run, database constraints
included. The search index is updated after the commit only
(apps/search_signals.py).
"""

import codecs
import csv
import datetime
import io
import re
from functools import partial
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from urllib.parse import unquote, urlsplit

from django.apps import apps
from django.conf import settings
from django.core.exceptions import SuspiciousFileOperation, ValidationError
from django.core.files.storage import default_storage
from django.db import DatabaseError, transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from oscar.core.loading import get_class, get_classes, get_model
from oscar.core.utils import slugify

from apps.search_signals import defer_indexing

create_from_breadcrumbs = get_class("catalogue.categories", "create_from_breadcrumbs")
defer_alerts, send_alerts = get_classes(
    "dashboard.catalogue.alerts", ("defer_alerts", "send_alerts")
)

# the format of the export, read back
ExportProductsCsvAction, ATTRIBUTE_PREFIX, FORMULA_PREFIXES, EXPORT_SEPARATOR = (
    get_classes(
        "dashboard.catalogue.bulk_actions",
        (
            "ExportProductsCsvAction",
            "ATTRIBUTE_PREFIX",
            "FORMULA_PREFIXES",
            "MULTI_SEPARATOR",
        ),
    )
)
# " | " and " > " exactly as the export writes them, never the bare
# characters: a name may hold a "|" or a ">" ("Hi-Fi>Audio", "S|M")
BREADCRUMB_SEPARATOR = " > "

AttributeOption = get_model("catalogue", "AttributeOption")
Category = get_model("catalogue", "Category")
Option = get_model("catalogue", "Option")
Partner = get_model("partner", "Partner")
Product = get_model("catalogue", "Product")
ProductCategory = get_model("catalogue", "ProductCategory")
ProductClass = get_model("catalogue", "ProductClass")
ProductImage = get_model("catalogue", "ProductImage")
ProductRecommendation = get_model("catalogue", "ProductRecommendation")
StockRecord = get_model("partner", "StockRecord")

MAX_BYTES = 5 * 1024 * 1024
# a UPC that Excel saved as a number in scientific notation: "9,78123E+12",
# "1E+12" (one digit before the separator, a positive exponent); a real UPC
# such as "2024E01" does not look like that
SCIENTIFIC_NOTATION_RE = re.compile(r"^\d(?:[.,]\d+)?E\+\d+$", re.IGNORECASE)
MAX_ROWS = 2000  # stays well under nginx's 60 s

# exported, but never written: id (it only matches a product), date_created,
# date_updated, rating (computed from the reviews) and num_allocated (it
# belongs to the orders: overwriting it would break the reserved stock)
STOCK_COLUMNS = (
    "partner_sku",
    "price",
    "currency",
    "num_in_stock",
    "low_stock_threshold",
)
# product fields compared between the lines of one product
PRODUCT_COLUMNS = (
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
    "images",
    "product_options",
    "recommended_products",
    "meta_title",
    "meta_description",
    "description",
)
# "#42" in recommended_products: the product 42, which has no UPC (a bare
# "42" is a UPC first)
ID_PREFIX = "#"
ID_RE = re.compile(r"^[0-9]+$")
# free text, kept as written (spaces, line breaks); the attributes are
# stripped by attribute_value(), except text ones
UNSTRIPPED_COLUMNS = {"description", "meta_description"}

# columns that write on the product row itself (set_product_fields)
PRODUCT_FIELD_COLUMNS = set(PRODUCT_COLUMNS) - {
    "categories",
    "images",
    "product_options",
    "recommended_products",
}
TRUE_VALUES = {"1", "true", "vrai", "oui", "yes", "y", "o"}
FALSE_VALUES = {"0", "false", "faux", "non", "no", "n"}


class RowError(Exception):
    pass


@dataclass
class Message:
    line: int  # line of the spreadsheet (the header is line 1), 0 for the file
    key: str
    text: str


@dataclass
class ImportedProduct:
    line: int
    upc: str
    title: str
    created: bool


@dataclass
class ImportReport:
    products: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    committed: bool = False

    @property
    def created(self):
        return sum(1 for product in self.products if product.created)

    @property
    def updated(self):
        return sum(1 for product in self.products if not product.created)

    @property
    def is_valid(self):
        return not self.errors

    def error(self, line, key, text):
        self.errors.append(Message(line, key, str(text)))

    def warning(self, line, key, text):
        self.warnings.append(Message(line, key, str(text)))


@dataclass
class ProductRows:
    """The lines of one product in the file: one per stock record."""

    key: tuple
    rows: list  # [(line, {column: value})]
    product: object = None
    created: bool = False
    failed: bool = False

    @property
    def line(self):
        return self.rows[0][0]

    @property
    def first(self):
        return self.rows[0][1]

    @property
    def label(self):
        return self.first.get("upc") or self.first.get("id") or ""


def unneutralise(value):
    """The export prefixes a cell that Excel would run as a formula with "'"."""
    if value.startswith("'") and value[1:].startswith(FORMULA_PREFIXES):
        return value[1:]
    return value


def split_multi(value):
    return [part.strip() for part in value.split(EXPORT_SEPARATOR) if part.strip()]


def number_text(value):
    """ "1 234,50" as a French Excel writes it (no-break or narrow no-break
    space between the thousands) -> "1234.50"."""
    for space in (" ", "\u00a0", "\u202f"):
        value = value.replace(space, "")
    return value.replace(",", ".")


def is_id(value):
    return bool(ID_RE.match(value))


def looks_like_utf8(content):
    """A file that does not decode as UTF-8 is UTF-8 with a few bad bytes
    when its valid non-ASCII characters outnumber them: read as Windows-1252,
    every accent would be saved garbled ("é" -> "Ã©"). In a Windows-1252
    file, most accents are invalid UTF-8; a few byte runs may look valid
    ("é" + no-break space + "»"), never most of them."""
    text = content.decode("utf-8", errors="replace")
    invalid = text.count("\ufffd")
    valid = sum(1 for char in text if ord(char) > 127) - invalid
    return valid > invalid


def decode(content):
    """Raises UnicodeDecodeError when the file is in neither encoding, or
    is UTF-8 with bad bytes (the BOM of the export, or looks_like_utf8)."""
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        if content.startswith(codecs.BOM_UTF8) or looks_like_utf8(content):
            raise
        # Excel saves "CSV (point-virgule)" in Windows-1252
        return content.decode("cp1252")


class ProductCsvImporter:
    columns = set(ExportProductsCsvAction.columns)

    def __init__(self, can_create_categories=True):
        # False for a user without catalogue.add_category: the categories
        # the file names must then exist (Oscar's category dashboard asks for
        # that permission)
        self.can_create_categories = can_create_categories
        self.report = ImportReport()
        self._partners = {}
        self._product_classes = {}
        self._options = {}
        self.header = []
        self.by_key = {}  # ("upc", UPC) or ("id", id) -> ProductRows of the file
        # pk of a product already in the database -> its ProductRows: finds
        # it by its id after the file gave it a UPC, and a second group
        # reaching it
        self.by_pk = {}
        self.without_upc = set()  # pks of the products that had no UPC
        # pk -> title before the import, of the products found in the
        # database (by pk: a variant's parent may be another instance)
        self.previous_titles = {}
        self.edits_products = True  # set by read()

    # ------------------------------------------------------------------ run

    def run(self, content, dry_run=True):
        """Import ``content`` (bytes). With ``dry_run`` or a single error,
        nothing stays in the database."""
        groups = self.read(content)
        if not self.report.is_valid:
            return self.report

        with defer_indexing() as changes, defer_alerts() as alerted:
            with transaction.atomic():
                self.import_groups(groups)
                if dry_run or not self.report.is_valid:
                    transaction.set_rollback(True)
                else:
                    # robust and separate: the import stays committed, and the
                    # alerts go out, even if the index fails (Whoosh lock)
                    processor = apps.get_app_config("haystack").signal_processor
                    if hasattr(processor, "flush"):
                        transaction.on_commit(
                            partial(processor.flush, changes), robust=True
                        )
                    transaction.on_commit(partial(send_alerts, alerted), robust=True)
        self.report.committed = not dry_run and self.report.is_valid
        return self.report

    # ----------------------------------------------------------------- read

    def read(self, content):
        report = self.report
        if len(content) > MAX_BYTES:
            report.error(0, "", _("The file is larger than 5 MB."))
            return []
        try:
            text = decode(content)
        except UnicodeDecodeError as error:
            if content.startswith(codecs.BOM_UTF8) or looks_like_utf8(content):
                report.error(
                    0,
                    "",
                    _(
                        "The file is in UTF-8, except byte %d: save it again "
                        "in UTF-8."
                    )
                    # utf-8-sig counts from after the BOM
                    % (
                        error.start
                        + 1
                        + (
                            len(codecs.BOM_UTF8)
                            if content.startswith(codecs.BOM_UTF8)
                            else 0
                        )
                    ),
                )
            else:
                report.error(
                    0,
                    "",
                    _("Unrecognised encoding: send a UTF-8 or Windows-1252 CSV."),
                )
            return []
        header_line = text.split("\n", 1)[0]
        delimiter = ";" if header_line.count(";") >= header_line.count(",") else ","
        # the default limit, 131072 characters a cell, refuses a description
        # with an image pasted in it; the file is capped at MAX_BYTES anyway
        csv.field_size_limit(max(csv.field_size_limit(), MAX_BYTES))
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
        try:
            header = [name.strip() for name in next(reader)]
        except StopIteration:
            report.error(0, "", _("The file is empty."))
            return []
        except csv.Error as error:
            report.error(1, "", _("Unreadable CSV file: %s") % error)
            return []

        if "upc" not in header and "id" not in header:
            report.error(1, "", _('The file needs a "upc" or an "id" column.'))
            return []
        for name in header:
            if (
                name
                and name not in self.columns
                and not name.startswith(ATTRIBUTE_PREFIX)
            ):
                report.warning(1, name, _("Unknown column, ignored."))
        self.header = header
        self.edits_products = any(
            name in PRODUCT_FIELD_COLUMNS or name.startswith(ATTRIBUTE_PREFIX)
            for name in header
        )

        groups = {}
        next_line = 2  # spreadsheet row of the next record
        try:
            for index, cells in enumerate(reader):
                line = index + 2
                next_line = line + 1
                if line - 1 > MAX_ROWS:
                    report.error(
                        0, "", _("The file has more than %d lines.") % MAX_ROWS
                    )
                    return []
                if not any(cell.strip() for cell in cells):
                    continue
                if any(cell.strip() for cell in cells[len(header) :]):
                    # typically a ";" outside quotes in a text edited by hand:
                    # every following value would be one column off
                    report.error(
                        line,
                        "",
                        _(
                            "This line has %(cells)d cells, the header "
                            '%(columns)d: a "%(delimiter)s" outside quotes?'
                        )
                        % {
                            "cells": len(cells),
                            "columns": len(header),
                            "delimiter": delimiter,
                        },
                    )
                    continue
                # Excel drops the empty cells at the end of some lines: a
                # missing cell is an empty one, for every column alike
                cells = cells + [""] * (len(header) - len(cells))
                row = {
                    name: unneutralise(
                        cell
                        if name in UNSTRIPPED_COLUMNS
                        or name.startswith(ATTRIBUTE_PREFIX)
                        else cell.strip()
                    )
                    for name, cell in zip(header, cells)
                    if name
                }
                self.check_references(row, line)
                key = self.row_key(row, line)
                groups.setdefault(key, ProductRows(key, [])).rows.append((line, row))
        except csv.Error as error:
            # reader.line_num counts the lines of the file, which a cell
            # with line breaks spans
            report.error(next_line, "", _("Unreadable CSV file: %s") % error)
            return []

        for group in groups.values():
            self.check_consistent(group)
        return list(groups.values())

    def check_references(self, row, line):
        """Excel shows a long numeric UPC as "9,78123E+12" and saves the CSV
        that way, unless the column is formatted as text: such a UPC would
        match nothing, and the product would be created again."""
        references = [
            row.get("upc", ""),
            row.get("parent_upc", ""),
            row.get("partner_sku", ""),
        ]
        references += split_multi(row.get("recommended_products", ""))
        for reference in references:
            if SCIENTIFIC_NOTATION_RE.match(reference):
                self.report.error(
                    line,
                    row.get("upc") or row.get("id") or "",
                    _(
                        '"%s" was turned into a number by Excel: format the '
                        "UPC columns as text and export again."
                    )
                    % reference,
                )

    @staticmethod
    def row_key(row, line):
        if row.get("upc"):
            return ("upc", row["upc"])
        if row.get("id"):
            return ("id", row["id"])
        return ("line", line)  # no key: a new product per line

    def check_consistent(self, group):
        """Only the first line of a product gives its fields: the others only
        give a stock record each."""
        product_columns = list(PRODUCT_COLUMNS) + [
            name for name in self.header if name.startswith(ATTRIBUTE_PREFIX)
        ]
        # without a "partner" column, the stock columns go to the only stock
        # record of the product, from the first line too
        stock_columns = [] if "partner" in self.header else STOCK_COLUMNS
        for line, row in group.rows[1:]:
            for column in product_columns:
                if column in row and row[column] != group.first.get(column):
                    self.report.warning(
                        line,
                        group.label,
                        _('"%(column)s" differs from line %(line)d: ignored.')
                        % {"column": column, "line": group.line},
                    )
            for column in stock_columns:
                if column in row and row[column] != group.first.get(column):
                    self.report.error(
                        line,
                        group.label,
                        _(
                            '"%(column)s" differs from line %(line)d: add a '
                            '"partner" column to give a stock record per line.'
                        )
                        % {"column": column, "line": group.line},
                    )

    # --------------------------------------------------------------- import

    def import_groups(self, groups):
        self.by_key = {group.key: group for group in groups}
        # parents (and standalone) before their children, wherever they are
        # in the file; recommendations once every product exists
        ordered = sorted(groups, key=self.is_child)
        for group in ordered:
            self.in_savepoint(group, self.import_product)
        for group in ordered:
            if not group.failed and "recommended_products" in group.first:
                self.in_savepoint(group, self.set_recommended_products)

    @staticmethod
    def has_parent(row):
        return bool(row.get("parent_upc") or row.get("parent_id"))

    def is_child(self, group):
        structure = group.first.get("structure")
        if structure:
            return structure == Product.CHILD
        return self.has_parent(group.first)

    def in_savepoint(self, group, step):
        try:
            with transaction.atomic():
                step(group)
        except RowError as error:
            self.fail(group, error)
        except ValidationError as error:
            self.fail(group, self.validation_message(error))
        except (DatabaseError, ValueError) as error:
            self.fail(group, error)

    def fail(self, group, message):
        group.failed = True
        self.report.error(group.line, group.label, message)

    @staticmethod
    def validation_message(error):
        if hasattr(error, "message_dict"):
            return "; ".join(
                (
                    f"{name}: {' '.join(messages)}"
                    if name != "__all__"
                    else " ".join(messages)
                )
                for name, messages in error.message_dict.items()
            )
        return " ".join(error.messages)

    def import_product(self, group):
        row = group.first
        product, created = self.find_product(group)
        if not created:
            other = self.by_pk.get(product.pk)
            if other is not None:
                # lines of one product with different keys (the UPC filled in
                # on some of them only): it would be imported twice
                raise RowError(
                    _(
                        "Same product as line %(line)d (id %(id)s): give all "
                        "the lines of a product the same UPC."
                    )
                    % {"line": other.line, "id": product.pk}
                )
            self.by_pk[product.pk] = group
            if not product.upc:
                self.without_upc.add(product.pk)
        group.product, group.created = product, created
        # what the export wrote on the lines of its variants (set_child_fields)
        if not created:
            self.previous_titles[product.pk] = product.title

        upc_before = product.upc or None
        self.set_product_fields(product, row, created)
        self.set_attributes(product, group)
        if not product.slug:
            # what Product.save() would do, before the validation that needs it
            product.slug = slugify(product.get_title())
        if product.pk and product.is_child:
            self.clear_child_links(product, row)
        if created or self.edits_products or (product.upc or None) != upc_before:
            self.save_product(product, created)
        else:
            # a file that only gives stock (upc;price;num_in_stock) changes
            # nothing on the product: it is not refused for data it does not
            # touch (a required attribute added since); saved for the index
            product.save()

        self.set_categories(product, row)
        self.set_product_options(product, row)
        self.set_stockrecords(product, group)
        self.set_images(product, group)

        self.report.products.append(
            ImportedProduct(
                line=group.line,
                upc=product.upc or "",
                title=product.get_title(),
                created=created,
            )
        )

    @staticmethod
    def clear_child_links(product, row):
        """A product becoming a variant can't keep categories or options
        (Product._clean_child): those that the file empties go before the
        validation, which set_categories() and set_product_options() would
        only do after it."""
        if "categories" in row and not split_multi(row["categories"]):
            ProductCategory.objects.filter(product=product).delete()
        if "product_options" in row and not split_multi(row["product_options"]):
            product.product_options.clear()

    @staticmethod
    def save_product(product, created):
        if not (created and product.is_child):
            product.full_clean()
            product.save()
            return
        # an unsaved variant does not see its parent's attribute values
        # (Product.get_attribute_values): what full_clean() does, then its
        # attributes checked once it is saved, with the inherited ones; an
        # error rolls the line's savepoint back
        product.clean_fields()
        getattr(product, f"_clean_{product.structure}")()
        product.validate_unique()
        product.validate_constraints()
        product.save()
        product.attr.invalidate()
        product.attr.validate_attributes()

    def find_product(self, group):
        kind, value = group.key
        if kind == "upc":
            product = Product.objects.filter(upc=value).first()
            if product is None:
                product = self.find_without_upc(group)
            if product is None:
                self.warn_other_upc(group)
        elif kind == "id":
            product = self.find_by_id(value)
        else:
            product = None
        if product is not None:
            return product, False
        return Product(), True

    def find_without_upc(self, group):
        """A UPC typed in for a product that had none: the product with the
        id of the line, if it has no UPC, gets it (otherwise a copy would be
        created). Its id may come from another database: the warning shows
        it in the preview."""
        value = group.first.get("id", "")
        if not is_id(value):
            return None
        product = Product.objects.filter(pk=int(value), upc__isnull=True).first()
        if product is not None:
            self.report.warning(
                group.line,
                group.label,
                _('UPC given to product %(id)s ("%(title)s"), which had none.')
                % {"id": value, "title": product.get_title()},
            )
        return product

    def warn_other_upc(self, group):
        """A new product, although the id of the line is an existing one with
        another UPC: a UPC edited by hand, or whose leading zero Excel
        dropped, creates a copy. Shown in the preview, not refused: a line
        copied to make a new product looks the same."""
        value = group.first.get("id", "")
        if not is_id(value):
            return
        other = Product.objects.filter(pk=int(value)).exclude(upc=None).first()
        if other is not None and other.upc:
            self.report.warning(
                group.line,
                group.label,
                _(
                    'New product, although id %(id)s is "%(title)s" with the '
                    "UPC %(upc)s: check the UPC if it is that product."
                )
                % {"id": value, "title": other.get_title(), "upc": other.upc},
            )

    def find_by_id(self, value):
        if not is_id(value):
            raise RowError(_('"id" must be a number.'))
        product = Product.objects.filter(pk=int(value)).first()
        if product is not None and product.pk in self.by_pk:
            # already reached by another line of the file (which may have
            # given it its UPC): import_product reports it
            return product
        if product is not None and product.upc and "upc" in self.header:
            # the file says this product has no UPC: the product with this id
            # is another one (the file comes from another database)
            raise RowError(
                _(
                    "Product %(id)s has the UPC %(upc)s in the database, but "
                    "none in the file: fill the UPC in, or empty the id to "
                    "create a new product."
                )
                % {"id": value, "upc": product.upc}
            )
        return product

    # ---------------------------------------------------------------- fields

    def set_product_fields(self, product, row, created):
        if "structure" in row and row["structure"]:
            if row["structure"] not in dict(Product.STRUCTURE_CHOICES):
                raise RowError(
                    _('Unknown structure "%s" (standalone, parent or child).')
                    % row["structure"]
                )
            if (
                product.is_parent
                and row["structure"] != Product.PARENT
                and product.pk
                and product.children.exists()
            ):
                # its variants would hang from a product that is no parent
                raise RowError(_("This product has variants: it must stay a parent."))
            product.structure = row["structure"]
        elif created and self.has_parent(row):
            product.structure = Product.CHILD

        if "upc" in row:
            product.upc = row["upc"] or None
        if "code" in row:
            product.code = row["code"] or None
        for name in ("title", "meta_title", "meta_description", "description"):
            if name in row:
                setattr(product, name, row[name])
        if "slug" in row:
            product.slug = row["slug"]  # recomputed from the title when empty
        for name in ("is_public", "is_discountable"):
            if row.get(name):
                setattr(product, name, self.boolean(row[name], name))
        if row.get("priority"):
            product.priority = self.integer(row["priority"], "priority")

        if "parent_upc" in row or "parent_id" in row:
            product.parent = self.parent(row)
        if product.is_child:
            self.set_child_fields(product, row)
        elif "product_class" in row:
            product.product_class = self.product_class(row["product_class"])

    def set_child_fields(self, product, row):
        """A child takes its class from its parent, and its title when it has
        none: the export writes both (get_product_class(), get_title())."""
        parent = product.parent
        if parent is None:
            raise RowError(_("A child product needs a parent."))
        product.product_class = None
        name = row.get("product_class", "")
        if name and name != getattr(parent.product_class, "name", ""):
            raise RowError(
                _('A child product takes the class of its parent, not "%s".') % name
            )
        # the export writes the parent's title on a variant without its own:
        # the one before the import, if the file also renames the parent
        inherited = {parent.title, self.previous_titles.get(parent.pk, parent.title)}
        if row.get("title") in inherited:
            product.title = ""  # keeps following the parent's title

    @staticmethod
    def by_name(model, name, cache, unknown):
        """The only ``model`` named ``name``: Oscar does not make the names of
        partners, product classes and options unique."""
        if name not in cache:
            cache[name] = list(model.objects.filter(name=name)[:2])
        found = cache[name]
        if not found:
            raise RowError(unknown % name)
        if len(found) > 1:
            raise RowError(
                _('Several %(model)s are named "%(name)s".')
                % {"model": model._meta.verbose_name_plural, "name": name}
            )
        return found[0]

    def product_class(self, name):
        if not name:
            return None
        return self.by_name(
            ProductClass,
            name,
            self._product_classes,
            _('Unknown product class "%s".'),
        )

    def parent(self, row):
        """The parent by its UPC, or by its id when it has none (like the
        products themselves), in the file first."""
        if row.get("parent_upc"):
            key = ("upc", row["parent_upc"])
        elif row.get("parent_id"):
            key = ("id", row["parent_id"])
        else:
            return None
        reference = key[1]
        group = self.by_key.get(key) or self.group_by_pk(key)
        if group is not None:
            if group.failed or group.product is None:
                raise RowError(_("The parent %s has an error.") % reference)
            return group.product
        if key[0] == "upc":
            parent = Product.objects.filter(upc=reference).first()
        elif is_id(reference):
            parent = Product.objects.filter(pk=int(reference), upc__isnull=True).first()
        else:
            parent = None
        if parent is None:
            raise RowError(_('Unknown parent "%s".') % reference)
        return parent

    def set_attributes(self, product, group):
        columns = [name for name in self.header if name.startswith(ATTRIBUTE_PREFIX)]
        if not columns:
            return
        product_class = product.get_product_class()
        attributes = (
            {attribute.code: attribute for attribute in product_class.attributes.all()}
            if product_class
            else {}
        )
        for column in columns:
            code = column[len(ATTRIBUTE_PREFIX) :]
            value = group.first.get(column, "")
            attribute = attributes.get(code)
            if attribute is None:
                if value:
                    raise RowError(_('The product class has no attribute "%s".') % code)
                continue
            if attribute.type in (attribute.FILE, attribute.IMAGE, attribute.ENTITY):
                if value:
                    self.report.warning(
                        group.line,
                        group.label,
                        _('Attribute "%s" is not imported (file, image or entity).')
                        % code,
                    )
                continue
            if (
                not value
                and product.is_child
                and not self.own_value(product, attribute)
            ):
                # the export only writes a variant's own values: an empty cell
                # keeps the one it inherits from its parent
                continue
            product.attr.set(code, self.attribute_value(attribute, value))

    @staticmethod
    def own_value(product, attribute):
        return (
            bool(product.pk)
            and product.attribute_values.filter(attribute=attribute).exists()
        )

    def attribute_value(self, attribute, value):
        if value.strip() == "":
            return None
        code = attribute.code
        if attribute.type in (attribute.TEXT, attribute.RICHTEXT):
            return value
        value = value.strip()
        if attribute.type == attribute.INTEGER:
            return self.integer(value, code)
        if attribute.type == attribute.FLOAT:
            try:
                return float(number_text(value))
            except ValueError as error:
                raise RowError(_('"%s" must be a number.') % code) from error
        if attribute.type == attribute.BOOLEAN:
            return self.boolean(value, code)
        if attribute.type == attribute.DATE:
            try:
                return datetime.date.fromisoformat(value)
            except ValueError as error:
                raise RowError(_('"%s" must be a date (YYYY-MM-DD).') % code) from error
        if attribute.type == attribute.DATETIME:
            return self.datetime(value, code)
        if attribute.type == attribute.OPTION:
            return self.attribute_option(attribute, value)
        if attribute.type == attribute.MULTI_OPTION:
            return [
                self.attribute_option(attribute, label) for label in split_multi(value)
            ]
        return value

    @staticmethod
    def attribute_option(attribute, label):
        option = AttributeOption.objects.filter(
            group=attribute.option_group, option=label
        ).first()
        if option is None:
            raise RowError(
                _('"%(label)s" is not an option of "%(code)s".')
                % {"label": label, "code": attribute.code}
            )
        return option

    def set_categories(self, product, row):
        if "categories" not in row:
            return
        names = split_multi(row["categories"])
        if product.is_child:
            if names:
                raise RowError(_("A child product can't have a category assigned."))
            return
        categories = []
        for name in names:
            # "Books > " is "Books >" once the cell is stripped
            parts = name.split(BREADCRUMB_SEPARATOR)
            if not all(part.strip() for part in parts) or name.endswith(">"):
                raise RowError(_('Empty category name in "%s".') % name)
            if not self.can_create_categories:
                categories.append(self.existing_category(name, parts))
                continue
            try:
                categories.append(create_from_breadcrumbs(name, BREADCRUMB_SEPARATOR))
            except ValueError as error:
                raise RowError(error) from error
        ProductCategory.objects.filter(product=product).exclude(
            category__in=categories
        ).delete()
        existing = set(
            ProductCategory.objects.filter(product=product).values_list(
                "category_id", flat=True
            )
        )
        for category in categories:
            if category.pk not in existing:
                ProductCategory.objects.create(product=product, category=category)
                existing.add(category.pk)

    @staticmethod
    def existing_category(name, parts):
        """The category at the end of the path ``parts``, which must exist, as
        create_from_breadcrumbs() finds it."""
        categories = Category.objects.filter(depth=1)
        category = None
        for part in parts:
            matches = list(categories.filter(name=part.strip())[:2])
            if not matches:
                raise RowError(
                    _(
                        'Unknown category "%s": creating a category needs the '
                        "permission to add categories."
                    )
                    % name
                )
            if len(matches) > 1:
                raise RowError(_('Several categories match "%s".') % name)
            category = matches[0]
            categories = category.get_children()
        return category

    def set_product_options(self, product, row):
        if "product_options" not in row:
            return
        names = split_multi(row["product_options"])
        if product.is_child:
            if names:
                raise RowError(_("A child product can't have options."))
            return
        options = []
        for name in names:
            options.append(
                self.by_name(Option, name, self._options, _('Unknown option "%s".'))
            )
        product.product_options.set(options)

    def set_stockrecords(self, product, group):
        if "partner" not in self.header:
            self.set_only_stockrecord(product, group)
            return
        # a stock record is (product, partner), or (product, partner, SKU)
        # when the file gives the SKUs: Oscar lets one product have several
        # SKUs of one partner, one line each in the export
        by_sku = "partner_sku" in self.header
        lines = []  # (line, row, partner)
        seen = {}
        for line, row in group.rows:
            name = row.get("partner", "")
            if not name:
                if any(row.get(column) for column in STOCK_COLUMNS):
                    self.report.warning(
                        line,
                        group.label,
                        _("Stock columns without a partner: ignored."),
                    )
                continue
            key = (name, row.get("partner_sku", "")) if by_sku else (name,)
            if key in seen:
                raise RowError(
                    _('Partner "%(partner)s" on lines %(first)d and %(line)d.')
                    % {"partner": " / ".join(key), "first": seen[key], "line": line}
                )
            seen[key] = line
            if product.is_parent:
                raise RowError(_("A parent product can't have stockrecords."))
            lines.append((line, row, self.partner(name)))

        records = self.match_stockrecords(product, group, lines, by_sku)
        for (_line, row, partner), record in zip(lines, records):
            self.set_stockrecord(product, partner, row, record)

    def match_stockrecords(self, product, group, lines, by_sku):
        """The stock record of each line, None for a new one: by partner, or
        by partner and SKU. A SKU found nowhere makes a new record, never
        renames one (a SKU whose leading zeros Excel dropped would be renamed
        for good): the preview shows it next to the partner's other SKUs."""
        existing = list(product.stockrecords.all()) if product.pk else []
        by_partner = {}
        for record in existing:
            by_partner.setdefault(record.partner_id, []).append(record)
        records = []
        for line, row, partner in lines:
            candidates = by_partner.get(partner.pk, [])
            if not by_sku:
                if len(candidates) > 1:
                    raise RowError(
                        _(
                            "The product has several stock records of partner "
                            '"%s": add a "partner_sku" column to choose one.'
                        )
                        % partner.name
                    )
                records.append(candidates[0] if candidates else None)
                continue
            record = next(
                (r for r in candidates if r.partner_sku == row["partner_sku"]), None
            )
            if record is None and candidates:
                self.report.warning(
                    line,
                    group.label,
                    _(
                        'New stock record "%(sku)s" of partner "%(partner)s", '
                        "next to %(others)s: change the SKU of an existing "
                        "one in the dashboard."
                    )
                    % {
                        "sku": row["partner_sku"],
                        "partner": partner.name,
                        "others": ", ".join(r.partner_sku for r in candidates),
                    },
                )
            records.append(record)
        return records

    def set_only_stockrecord(self, product, group):
        """A file without a "partner" column (``upc;price;num_in_stock``)
        updates the only stock record of each product."""
        if not any(column in self.header for column in STOCK_COLUMNS):
            return
        has_values = any(group.first.get(column) for column in STOCK_COLUMNS)
        if product.is_parent:
            if has_values:
                raise RowError(_("A parent product can't have stockrecords."))
            return
        records = list(product.stockrecords.select_related("partner")[:2])
        if len(records) != 1:
            if not has_values:
                return  # nothing to put in a stock record
            raise RowError(
                _(
                    'Add a "partner" column: the stock columns can only go '
                    "without it to a product with exactly one stock record."
                )
            )
        record = records[0]
        row = dict(group.first)
        # the SKU only says which record: never renamed here (a SKU whose
        # leading zeros Excel dropped would be renamed for good)
        sku = row.pop("partner_sku", "")
        if sku and sku != record.partner_sku:
            raise RowError(
                _(
                    'SKU "%(sku)s" differs from the one of the stock record, '
                    '"%(current)s": change it in the dashboard.'
                )
                % {"sku": sku, "current": record.partner_sku}
            )
        self.set_stockrecord(product, record.partner, row, record)

    def partner(self, name):
        return self.by_name(Partner, name, self._partners, _('Unknown partner "%s".'))

    def set_stockrecord(self, product, partner, row, record):
        if record is None:
            if not row.get("partner_sku"):
                raise RowError(
                    _(
                        'A new stock record of partner "%s" needs a SKU: add '
                        'a "partner_sku" column.'
                    )
                    % partner.name
                    if "partner_sku" not in self.header
                    else _('A new stock record of partner "%s" needs a SKU.')
                    % partner.name
                )
            record = StockRecord(product=product, partner=partner)
        if "partner_sku" in row:
            record.partner_sku = row["partner_sku"]
        if "price" in row:
            record.price = self.decimal(row["price"], "price")
        if "currency" in row or record.pk is None:
            record.price_currency = (
                row.get("currency") or settings.OSCAR_DEFAULT_CURRENCY
            )
        for name in ("num_in_stock", "low_stock_threshold"):
            if name in row:
                setattr(record, name, self.integer(row[name], name, allow_empty=True))
        record.full_clean()
        record.save()

    def set_images(self, product, group):
        urls = split_multi(group.first.get("images", ""))
        if not urls:
            return
        current = set(product.images.values_list("original", flat=True))
        order = product.images.count()
        for url in urls:
            name = self.media_name(url)
            if name is None:
                self.report.warning(
                    group.line,
                    group.label,
                    _("Not one of this site's product images, ignored: %s") % url,
                )
                continue
            if name in current:
                continue
            if ProductImage.objects.filter(original=name).exists():
                # deleting the image of one product would delete the file of
                # the other one (delete_image_files)
                self.report.warning(
                    group.line,
                    group.label,
                    _("Image already used by another product, ignored: %s") % url,
                )
                continue
            ProductImage.objects.create(
                product=product, original=name, display_order=order
            )
            current.add(name)
            order += 1

    @staticmethod
    def media_name(url):
        """The storage name of a product image of this site (under
        ``MEDIA_URL`` and the fixed start of ``OSCAR_IMAGE_FOLDER``) whose file
        exists, None otherwise. Nothing is ever downloaded. Other media
        (category images, attribute files) are refused: deleting the product
        image would delete their file."""
        path = unquote(urlsplit(url).path)
        media_path = urlsplit(settings.MEDIA_URL).path
        folder = settings.OSCAR_IMAGE_FOLDER.split("%", 1)[0]
        if not path.startswith(media_path):
            return None
        name = path[len(media_path) :]
        if not name.startswith(folder) or ".." in name.split("/"):
            return None
        if name.endswith("/"):
            return None
        try:
            return name if default_storage.exists(name) else None
        except SuspiciousFileOperation:
            return None

    def set_recommended_products(self, group):
        product = group.product
        references = split_multi(group.first["recommended_products"])
        # dict: a product listed twice keeps its first place
        recommended = list(
            dict.fromkeys(self.recommended(reference) for reference in references)
        )
        ProductRecommendation.objects.filter(primary=product).delete()
        # the first of the file is shown first (higher ranking)
        for ranking, recommendation in enumerate(reversed(recommended)):
            ProductRecommendation.objects.get_or_create(
                primary=product,
                recommendation=recommendation,
                defaults={"ranking": ranking},
            )

    def group_by_pk(self, key):
        """The group of the file that updates the product with this id, when
        the id is a reference to a product without UPC: the file may have
        given it one."""
        kind, reference = key
        if kind != "id" or not is_id(reference):
            return None
        if int(reference) not in self.without_upc:
            return None  # like the database lookup: upc__isnull
        return self.by_pk.get(int(reference))

    def recommended(self, reference):
        if reference.startswith(ID_PREFIX):
            return self.recommended_by_id(reference, reference[len(ID_PREFIX) :])
        group = self.by_key.get(("upc", reference))
        if group is None and not Product.objects.filter(upc=reference).exists():
            group = self.by_key.get(("id", reference)) or self.group_by_pk(
                ("id", reference)
            )
        if group is not None:
            if group.failed or group.product is None:
                raise RowError(
                    _("The recommended product %s has an error.") % reference
                )
            return group.product
        product = Product.objects.filter(upc=reference).first()
        if product is None and is_id(reference):
            product = Product.objects.filter(
                pk=int(reference), upc__isnull=True
            ).first()
        if product is None:
            raise RowError(_('Unknown recommended product "%s".') % reference)
        return product

    def recommended_by_id(self, reference, value):
        if not is_id(value):
            raise RowError(_('Unknown recommended product "%s".') % reference)
        group = self.by_key.get(("id", value)) or self.group_by_pk(("id", value))
        if group is not None:
            if group.failed or group.product is None:
                raise RowError(
                    _("The recommended product %s has an error.") % reference
                )
            return group.product
        product = Product.objects.filter(pk=int(value), upc__isnull=True).first()
        if product is None:
            raise RowError(_('Unknown recommended product "%s".') % reference)
        return product

    # --------------------------------------------------------------- values

    @staticmethod
    def boolean(value, name):
        lowered = value.lower()
        if lowered in TRUE_VALUES:
            return True
        if lowered in FALSE_VALUES:
            return False
        raise RowError(_('"%s" must be 1 or 0.') % name)

    @staticmethod
    def integer(value, name, allow_empty=False):
        if value == "" and allow_empty:
            return None
        try:
            return int(number_text(value))
        except ValueError as error:
            raise RowError(_('"%s" must be a whole number.') % name) from error

    @staticmethod
    def decimal(value, name):
        if value == "":
            return None
        try:
            return Decimal(number_text(value))
        except InvalidOperation as error:
            raise RowError(_('"%s" must be a number.') % name) from error

    @staticmethod
    def datetime(value, name):
        for parse in (
            lambda v: datetime.datetime.strptime(v, "%Y-%m-%d %H:%M"),
            datetime.datetime.fromisoformat,
        ):
            try:
                parsed = parse(value)
            except ValueError:
                continue
            if timezone.is_naive(parsed):
                parsed = timezone.make_aware(parsed)
            return parsed
        raise RowError(_('"%s" must be a date and time (YYYY-MM-DD HH:MM).') % name)
