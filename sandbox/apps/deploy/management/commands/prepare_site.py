import os
import shutil
from pathlib import Path

import oscar
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.flatpages.models import FlatPage
from django.core.management import call_command
from django.core.management.base import BaseCommand
from haystack.query import SearchQuerySet
from oscar.core.loading import get_model

FIXTURES = Path(__file__).resolve().parents[4] / "fixtures"

# fixtures/auth.json: their password "testing" is published in Oscar's docs
SANDBOX_ACCOUNTS = ["superuser@example.com", "staff@example.com"]
SANDBOX_PASSWORD = "testing"


def env_flag(name, default):
    return os.environ.get(name, default).lower() == "true"


class Command(BaseCommand):
    help = (
        "Prepares the site before the server starts (docker/prod/entrypoint.sh): "
        "migrations, media, default accounts, first administrator, demo "
        "catalogue, search index, legal pages. Safe to run again: each step "
        "only acts when needed. In one process, so Django starts once."
    )

    def handle(self, *args, **options):
        if env_flag("RUN_MIGRATIONS", "true"):
            call_command("migrate", interactive=False, verbosity=1)
        self.copy_missing_image()
        self.disable_sandbox_accounts()
        self.create_first_superuser()
        if env_flag("LOAD_SANDBOX_DATA", "false"):
            self.load_demo_catalogue()
        if self.search_index_is_empty():
            self.stdout.write("Search index empty: indexing the catalogue...")
            call_command("update_index", "catalogue", verbosity=0)
        self.load_legal_pages()

    def copy_missing_image(self):
        """The picture of products without image (OSCAR_MISSING_IMAGE_URL),
        looked for in the media."""
        target = Path(settings.MEDIA_ROOT) / "image_not_found.jpg"
        if not target.exists():
            source = (
                Path(oscar.__file__).parent / "static/oscar/img/image_not_found.jpg"
            )
            shutil.copy(source, target)

    def disable_sandbox_accounts(self):
        """The sandbox accounts must never work in production: if they still
        have the published password, it is made unusable and their API tokens
        are deleted."""
        Token = get_model("authtoken", "Token")
        accounts = get_user_model().objects.filter(email__in=SANDBOX_ACCOUNTS)
        for user in accounts:
            if user.check_password(SANDBOX_PASSWORD):
                user.set_unusable_password()
                user.save(update_fields=["password"])
                Token.objects.filter(user=user).delete()
                self.stdout.write(
                    f"Disabled the sandbox account {user.email} (default password)."
                )

    def create_first_superuser(self):
        """First administrator, from DJANGO_SUPERUSER_EMAIL and
        DJANGO_SUPERUSER_PASSWORD, only if no user has that email yet."""
        email = os.environ.get("DJANGO_SUPERUSER_EMAIL", "")
        password = os.environ.get("DJANGO_SUPERUSER_PASSWORD", "")
        if not email or not password:
            return
        User = get_user_model()
        if User.objects.filter(email__iexact=email).exists():
            return
        User.objects.create_superuser(
            username=email[:150], email=email, password=password
        )
        self.stdout.write(f"Created the superuser {email}.")

    def load_demo_catalogue(self):
        """Demo catalogue, only into an empty catalogue. No accounts and no
        orders: fixtures/auth.json has public passwords and orders.json needs
        it."""
        if get_model("catalogue", "Product").objects.exists():
            return
        self.stdout.write("Loading sandbox demo catalogue...")
        call_command("loaddata", str(FIXTURES / "child_products.json"))
        call_command(
            "oscar_import_catalogue", *sorted(str(p) for p in FIXTURES.glob("*.csv"))
        )
        call_command("oscar_import_catalogue_images", str(FIXTURES / "images.tar.gz"))
        call_command("oscar_populate_countries", is_initial_only=True)
        call_command(
            "loaddata",
            *(
                str(FIXTURES / name)
                for name in ("pages.json", "ranges.json", "offers.json")
            ),
        )
        call_command("clear_index", interactive=False, verbosity=0)
        call_command("update_index", "catalogue", verbosity=0)

    def search_index_is_empty(self):
        """True when the catalogue has products to find but the search index
        (volume search_index) holds none: new or lost volume. The search of
        the site and of the app (?q=) would find nothing."""
        Product = get_model("catalogue", "Product")
        return (
            Product.objects.browsable().exists()
            and not SearchQuerySet().models(Product).count()
        )

    def load_legal_pages(self):
        """Legal page templates (mentions légales, CGV, ...), loaded once; they
        are edited afterwards in Dashboard > Content > Pages."""
        if not FlatPage.objects.filter(url="/mentions-legales/").exists():
            self.stdout.write("Loading legal pages...")
            call_command("loaddata", str(FIXTURES / "legal_pages.json"))
