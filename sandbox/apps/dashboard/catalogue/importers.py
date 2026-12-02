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

import csv
import datetime
import io
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from urllib.parse import unquote, urlsplit

from django.apps import apps
from django.conf import settings
from django.core.exceptions import SuspiciousFileOperation, ValidationError
from django.core.files.storage import default_storage
from django.db import DatabaseError, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from oscar.apps.catalogue.categories import create_from_breadcrumbs
from oscar.core.loading import get_classes, get_model
from oscar.core.utils import slugify

from apps.search_signals import defer_indexing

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
# " | " in the export; split on "|" so that "A|B" typed by hand works too
MULTI_SEPARATOR = EXPORT_SEPARATOR.strip()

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
MAX_ROWS = 2000  # stays well under nginx's 60 s

# exported, but not imported: the id only matches a product, the others are
# computed (rating from the reviews, dates) or belong to the orders
# (num_allocated: overwriting it would break the reserved stock)
IGNORED_COLUMNS = {"id", "date_created", "date_updated", "rating", "num_allocated"}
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
    return [part.strip() for part in value.split(MULTI_SEPARATOR) if part.strip()]


def decode(content):
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Excel saves "CSV (point-virgule)" in Windows-1252
        return content.decode("cp1252")


class ProductCsvImporter:
    columns = set(ExportProductsCsvAction.columns)

    def __init__(self):
        self.report = ImportReport()
        self._partners = {}
        self._product_classes = {}
        self._options = {}
        self.header = []
        self.by_upc = {}  # UPC -> ProductRows of the file

    # ------------------------------------------------------------------ run

    def run(self, content, dry_run=True):
        """Import ``content`` (bytes). With ``dry_run`` or a single error,
        nothing stays in the database."""
        groups = self.read(content)
        if not self.report.is_valid:
            return self.report

        processor = apps.get_app_config("haystack").signal_processor
        with defer_indexing() as changes:
            with transaction.atomic():
                self.import_groups(groups)
                if dry_run or not self.report.is_valid:
                    transaction.set_rollback(True)
                elif hasattr(processor, "flush"):
                    transaction.on_commit(lambda: processor.flush(changes))
        self.report.committed = not dry_run and self.report.is_valid
        return self.report

    # ----------------------------------------------------------------- read

    def read(self, content):
        report = self.report
        if len(content) > MAX_BYTES:
            report.error(0, "", _("The file is larger than 5 MB."))
            return []
        text = decode(content)
        header_line = text.split("\n", 1)[0]
        delimiter = ";" if header_line.count(";") >= header_line.count(",") else ","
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

        groups = {}
        try:
            for index, cells in enumerate(reader):
                line = index + 2
                if line - 1 > MAX_ROWS:
                    report.error(
                        0, "", _("The file has more than %d lines.") % MAX_ROWS
                    )
                    return []
                if not any(cell.strip() for cell in cells):
                    continue
                row = {
                    name: unneutralise(cell.strip())
                    for name, cell in zip(header, cells)
                    if name
                }
                key = self.row_key(row, line)
                groups.setdefault(key, ProductRows(key, [])).rows.append((line, row))
        except csv.Error as error:
            report.error(reader.line_num, "", _("Unreadable CSV file: %s") % error)
            return []

        for group in groups.values():
            self.check_consistent(group)
        return list(groups.values())

    @staticmethod
    def row_key(row, line):
        if row.get("upc"):
            return ("upc", row["upc"])
        if row.get("id"):
            return ("id", row["id"])
        return ("line", line)  # no key: a new product per line

    def check_consistent(self, group):
        for line, row in group.rows[1:]:
            for column in PRODUCT_COLUMNS:
                if column in row and row[column] != group.first.get(column):
                    self.report.warning(
                        line,
                        group.label,
                        _('"%(column)s" differs from line %(line)d: ignored.')
                        % {"column": column, "line": group.line},
                    )

    # --------------------------------------------------------------- import

    def import_groups(self, groups):
        self.by_upc = {
            group.first["upc"]: group for group in groups if group.first.get("upc")
        }
        # parents (and standalone) before their children, wherever they are
        # in the file; recommendations once every product exists
        ordered = sorted(groups, key=self.is_child)
        for group in ordered:
            self.in_savepoint(group, self.import_product)
        for group in ordered:
            if not group.failed and "recommended_products" in group.first:
                self.in_savepoint(group, self.set_recommended_products)

    def is_child(self, group):
        structure = group.first.get("structure")
        if structure:
            return structure == Product.CHILD
        return bool(group.first.get("parent_upc"))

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
        group.product, group.created = product, created

        self.set_product_fields(product, row, created)
        self.set_attributes(product, group)
        if not product.slug:
            # what Product.save() would do, before the validation that needs it
            product.slug = slugify(product.get_title())
        product.full_clean(exclude=[] if product.slug else ["slug"])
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

    def find_product(self, group):
        kind, value = group.key
        if kind == "upc":
            product = Product.objects.filter(upc=value).first()
        elif kind == "id":
            product = self.find_by_id(value)
        else:
            product = None
        if product is not None:
            return product, False
        return Product(), True

    def find_by_id(self, value):
        try:
            product = Product.objects.filter(pk=int(value)).first()
        except ValueError as error:
            raise RowError(_('"id" must be a number.')) from error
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
            product.structure = row["structure"]
        elif created and row.get("parent_upc"):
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

        if "product_class" in row:
            product.product_class = self.product_class(row["product_class"])
        if "parent_upc" in row:
            product.parent = self.parent(row["parent_upc"])

    def product_class(self, name):
        if not name:
            return None
        if name not in self._product_classes:
            self._product_classes[name] = ProductClass.objects.filter(name=name).first()
        if self._product_classes[name] is None:
            raise RowError(_('Unknown product class "%s".') % name)
        return self._product_classes[name]

    def parent(self, upc):
        if not upc:
            return None
        group = self.by_upc.get(upc)
        if group is not None:
            if group.failed or group.product is None:
                raise RowError(_("The parent %s has an error.") % upc)
            return group.product
        parent = Product.objects.filter(upc=upc).first()
        if parent is None:
            raise RowError(_('Unknown parent "%s".') % upc)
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
            product.attr.set(code, self.attribute_value(attribute, value))

    def attribute_value(self, attribute, value):
        if value == "":
            return None
        code = attribute.code
        if attribute.type in (attribute.TEXT, attribute.RICHTEXT):
            return value
        if attribute.type == attribute.INTEGER:
            return self.integer(value, code)
        if attribute.type == attribute.FLOAT:
            try:
                return float(value.replace(",", "."))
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
            try:
                categories.append(create_from_breadcrumbs(name))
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
            if name not in self._options:
                self._options[name] = Option.objects.filter(name=name).first()
            if self._options[name] is None:
                raise RowError(_('Unknown option "%s".') % name)
            options.append(self._options[name])
        product.product_options.set(options)

    def set_stockrecords(self, product, group):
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
            if product.is_parent:
                raise RowError(_("A parent product can't have stockrecords."))
            self.set_stockrecord(product, self.partner(name), row)

    def partner(self, name):
        if name not in self._partners:
            self._partners[name] = Partner.objects.filter(name=name).first()
        if self._partners[name] is None:
            raise RowError(_('Unknown partner "%s".') % name)
        return self._partners[name]

    def set_stockrecord(self, product, partner, row):
        record = product.stockrecords.filter(partner=partner).first() or StockRecord(
            product=product, partner=partner
        )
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
                    _("Image not on this site's media, ignored: %s") % url,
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
        """The storage name of a URL of this site's media (``MEDIA_URL``)
        whose file exists, None otherwise. Nothing is ever downloaded."""
        path = unquote(urlsplit(url).path)
        media_path = urlsplit(settings.MEDIA_URL).path
        if not path.startswith(media_path):
            return None
        name = path[len(media_path) :]
        if not name or ".." in name.split("/"):
            return None
        try:
            return name if default_storage.exists(name) else None
        except SuspiciousFileOperation:
            return None

    def set_recommended_products(self, group):
        product = group.product
        references = split_multi(group.first["recommended_products"])
        recommended = [self.recommended(reference) for reference in references]
        ProductRecommendation.objects.filter(primary=product).delete()
        # the first of the file is shown first (higher ranking)
        for ranking, recommendation in enumerate(reversed(recommended)):
            ProductRecommendation.objects.get_or_create(
                primary=product,
                recommendation=recommendation,
                defaults={"ranking": ranking},
            )

    def recommended(self, reference):
        group = self.by_upc.get(reference)
        if group is not None:
            if group.failed or group.product is None:
                raise RowError(
                    _("The recommended product %s has an error.") % reference
                )
            return group.product
        product = Product.objects.filter(upc=reference).first()
        if product is None and reference.isdigit():
            product = Product.objects.filter(
                pk=int(reference), upc__isnull=True
            ).first()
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
            return int(value)
        except ValueError as error:
            raise RowError(_('"%s" must be a whole number.') % name) from error

    @staticmethod
    def decimal(value, name):
        if value == "":
            return None
        try:
            return Decimal(value.replace(",", ".").replace(" ", ""))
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
