import io
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.flatpages.models import FlatPage
from django.core.management import call_command
from django.test import TestCase, override_settings
from oscar.test.factories import create_product
from rest_framework.authtoken.models import Token

from apps.deploy.management.commands import prepare_site

User = get_user_model()

MODULE = "apps.deploy.management.commands.prepare_site"


class PrepareSiteTest(TestCase):
    def setUp(self):
        media = tempfile.TemporaryDirectory()
        self.addCleanup(media.cleanup)
        self.media = Path(media.name)
        settings_override = override_settings(MEDIA_ROOT=media.name)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        # the search index is not touched by default
        index = mock.patch(
            f"{MODULE}.Command.search_index_is_empty", return_value=False
        )
        self.index_is_empty = index.start()
        self.addCleanup(index.stop)

    def run_command(self, env=None, real_commands=False):
        """Runs prepare_site with this environment (migrations off unless
        asked); returns the commands it called and its output."""
        environ = {"RUN_MIGRATIONS": "false", **(env or {})}
        out = io.StringIO()
        with mock.patch.dict("os.environ", environ, clear=False), mock.patch(
            f"{MODULE}.call_command", wraps=call_command if real_commands else None
        ) as called:
            call_command("prepare_site", stdout=out)
        return [c.args[0] for c in called.call_args_list], out.getvalue()

    def test_migrates_unless_told_not_to(self):
        commands, __ = self.run_command({"RUN_MIGRATIONS": "true"})
        self.assertEqual(commands[0], "migrate")
        commands, __ = self.run_command({"RUN_MIGRATIONS": "false"})
        self.assertNotIn("migrate", commands)

    def test_copies_the_missing_image_once(self):
        self.run_command()
        image = self.media / "image_not_found.jpg"
        self.assertTrue(image.exists())
        image.write_bytes(b"kept")
        self.run_command()
        self.assertEqual(image.read_bytes(), b"kept")

    def test_disables_sandbox_accounts_with_the_published_password(self):
        sandbox = User.objects.create_user(
            "sandbox", "superuser@example.com", prepare_site.SANDBOX_PASSWORD
        )
        Token.objects.create(user=sandbox)
        changed = User.objects.create_user("staff", "staff@example.com", "changed-pw")

        __, out = self.run_command()

        sandbox.refresh_from_db()
        self.assertFalse(sandbox.has_usable_password())
        self.assertFalse(Token.objects.filter(user=sandbox).exists())
        changed.refresh_from_db()
        self.assertTrue(changed.check_password("changed-pw"))
        self.assertIn("Disabled the sandbox account superuser@example.com", out)

    def test_creates_the_first_superuser_once(self):
        env = {
            "DJANGO_SUPERUSER_EMAIL": "Admin@Khafa.example",
            "DJANGO_SUPERUSER_PASSWORD": "a-long-password",
        }
        self.run_command(env)
        # Django lowercases the domain of the email
        admin = User.objects.get(email="Admin@khafa.example")
        self.assertTrue(admin.is_superuser)

        admin.set_password("changed")
        admin.save()
        self.run_command({**env, "DJANGO_SUPERUSER_EMAIL": "admin@khafa.example"})
        self.assertEqual(User.objects.filter(is_superuser=True).count(), 1)
        admin.refresh_from_db()
        self.assertTrue(admin.check_password("changed"))

    def test_no_superuser_without_password(self):
        self.run_command({"DJANGO_SUPERUSER_EMAIL": "admin@khafa.example"})
        self.assertFalse(User.objects.filter(is_superuser=True).exists())

    def test_demo_catalogue_only_when_asked_and_empty(self):
        commands, __ = self.run_command()
        self.assertNotIn("oscar_import_catalogue", commands)

        commands, out = self.run_command({"LOAD_SANDBOX_DATA": "true"})
        self.assertEqual(
            commands[:7],
            [
                "loaddata",
                "oscar_import_catalogue",
                "oscar_import_catalogue_images",
                "oscar_populate_countries",
                "loaddata",
                "clear_index",
                "update_index",
            ],
        )
        self.assertIn("Loading sandbox demo catalogue", out)

        create_product(title="Existing")
        commands, __ = self.run_command({"LOAD_SANDBOX_DATA": "true"})
        self.assertNotIn("oscar_import_catalogue", commands)

    def test_demo_catalogue_files_exist(self):
        """The paths given to the import commands are real files."""
        with mock.patch.dict("os.environ", {"LOAD_SANDBOX_DATA": "true"}), mock.patch(
            f"{MODULE}.call_command"
        ) as called:
            prepare_site.Command().load_demo_catalogue()
        paths = [
            Path(arg)
            for call in called.call_args_list
            for arg in call.args[1:]
            if arg.endswith((".json", ".csv", ".gz"))
        ]
        self.assertTrue(paths)
        self.assertTrue(all(path.is_file() for path in paths), paths)

    def test_indexes_when_the_search_index_is_empty(self):
        self.index_is_empty.return_value = True
        commands, out = self.run_command()
        self.assertIn("update_index", commands)
        self.assertIn("Search index empty", out)

    def test_loads_the_legal_pages_once(self):
        self.run_command(real_commands=True)
        self.assertTrue(FlatPage.objects.filter(url="/mentions-legales/").exists())
        commands, __ = self.run_command()
        self.assertNotIn("loaddata", commands)
