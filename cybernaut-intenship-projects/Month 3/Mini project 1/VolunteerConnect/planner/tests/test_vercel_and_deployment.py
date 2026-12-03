"""Tests for Vercel serverless configuration, host/CSRF trust, static serving, and DB fallback."""
import io
import os
from pathlib import Path
import tempfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from planner.models import PortalRole
from volunteerconnect.runtime import (
    build_allowed_hosts,
    build_csrf_trusted_origins,
    build_databases_config,
    is_vercel_env,
    prepare_vercel_sqlite_db,
    resolve_secret_key,
)


class VercelRuntimeHelperTests(SimpleTestCase):
    def test_vercel_env_detection_and_allowed_hosts(self):
        self.assertFalse(is_vercel_env({}))
        self.assertTrue(is_vercel_env({"VERCEL": "1"}))
        self.assertTrue(is_vercel_env({"VERCEL_ENV": "production"}))

        hosts = build_allowed_hosts(
            {
                "VERCEL": "1",
                "VERCEL_URL": "volunteerconnect-theta.vercel.app",
                "VERCEL_PROJECT_PRODUCTION_URL": "volunteerconnect.example.com",
            },
            is_vercel=True,
        )
        self.assertIn(".vercel.app", hosts)
        self.assertIn("volunteerconnect-theta.vercel.app", hosts)
        self.assertIn("volunteerconnect.example.com", hosts)

        origins = build_csrf_trusted_origins(
            {
                "VERCEL": "1",
                "VERCEL_URL": "volunteerconnect-theta.vercel.app",
            },
            is_vercel=True,
        )
        self.assertIn("https://*.vercel.app", origins)
        self.assertIn("https://volunteerconnect-theta.vercel.app", origins)

    def test_secret_key_deterministic_on_vercel_and_strict_locally(self):
        k1 = resolve_secret_key({"VERCEL_PROJECT_ID": "prj_123"}, debug=False, is_vercel=True)
        k2 = resolve_secret_key({"VERCEL_PROJECT_ID": "prj_123"}, debug=False, is_vercel=True)
        self.assertEqual(k1, k2)
        self.assertEqual(len(k1), 64)

        with self.assertRaises(ImproperlyConfigured):
            resolve_secret_key({}, debug=False, is_vercel=False)

    def test_database_config_supports_postgres_and_writable_tmp_sqlite(self):
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp) / "app"
            base_dir.mkdir()
            bundled = base_dir / "db.sqlite3"
            bundled.write_bytes(b"sqlite-snapshot")
            target_sqlite = Path(tmp) / "writable" / "db.sqlite3"

            prepare_vercel_sqlite_db(target_sqlite, bundled)
            self.assertTrue(target_sqlite.exists())
            self.assertEqual(target_sqlite.read_bytes(), b"sqlite-snapshot")

            db_conf = build_databases_config(
                base_dir,
                {"VERCEL": "1", "DJANGO_SQLITE_PATH": str(target_sqlite)},
                is_vercel=True,
            )
            self.assertEqual(db_conf["default"]["ENGINE"], "django.db.backends.sqlite3")
            self.assertEqual(Path(db_conf["default"]["NAME"]), target_sqlite)

            pg_conf = build_databases_config(
                base_dir,
                {"DATABASE_URL": "postgres://user:pass@db.example.com:5432/volunteer"},
                is_vercel=True,
            )
            self.assertEqual(pg_conf["default"]["ENGINE"], "django.db.backends.postgresql")
            self.assertEqual(pg_conf["default"]["OPTIONS"].get("sslmode"), "require")


class VercelHttpRoutingTests(TestCase):
    @override_settings(
        ALLOWED_HOSTS=["127.0.0.1", "localhost", ".vercel.app"],
        CSRF_TRUSTED_ORIGINS=["https://*.vercel.app"],
        SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
        USE_X_FORWARDED_HOST=True,
    )
    def test_vercel_host_header_and_static_assets_succeed(self):
        client = Client(enforce_csrf_checks=True)
        home_resp = client.get(
            reverse("home"),
            HTTP_HOST="volunteerconnect-theta.vercel.app",
            HTTP_X_FORWARDED_PROTO="https",
        )
        self.assertEqual(home_resp.status_code, 302)
        self.assertIn(reverse("login"), home_resp["Location"])

        login_resp = client.get(
            reverse("login"),
            HTTP_HOST="volunteerconnect-theta.vercel.app",
            HTTP_X_FORWARDED_PROTO="https",
        )
        self.assertEqual(login_resp.status_code, 200)

        css_resp = client.get(
            "/static/css/app.css",
            HTTP_HOST="volunteerconnect-theta.vercel.app",
            HTTP_X_FORWARDED_PROTO="https",
        )
        self.assertEqual(css_resp.status_code, 200)

    @override_settings(
        DEBUG=False,
        IS_VERCEL=True,
        DEMO_PORTAL_MODE=True,
        DEFAULT_DEMO_PASSWORD="Volunteer@2026",
        ALLOWED_HOSTS=["127.0.0.1", "localhost", ".vercel.app"],
        CSRF_TRUSTED_ORIGINS=["https://*.vercel.app"],
    )
    def test_vercel_demo_accounts_and_registration_role_options_visible(self):
        call_command("seed_demo", "--reset", "--password", "Volunteer@2026", stdout=io.StringIO())
        env_without_override = {k: v for k, v in os.environ.items() if k != "DEMO_SEED_PASSWORD"}
        with mock.patch.dict(os.environ, env_without_override, clear=True):
            client = Client()
            login_resp = client.get(
                reverse("login"),
                HTTP_HOST="volunteerconnect-theta.vercel.app",
                HTTP_X_FORWARDED_PROTO="https",
            )
            self.assertEqual(login_resp.status_code, 200)
            for username in ("admin_vc", "raj_org", "maya_lead", "alice_vol", "bob_vol", "neha_vol"):
                self.assertContains(login_resp, username)
            self.assertContains(login_resp, "js-demo-login")

            reg_resp = client.get(
                reverse("register"),
                HTTP_HOST="volunteerconnect-theta.vercel.app",
                HTTP_X_FORWARDED_PROTO="https",
            )
            self.assertEqual(reg_resp.status_code, 200)
            self.assertContains(reg_resp, 'name="portal_role"')
            for role_val in PortalRole.values:
                self.assertContains(reg_resp, f'value="{role_val}"')

            post_reg = client.post(
                reverse("register"),
                data={
                    "username": "vercel_demo_lead",
                    "display_name": "Vercel Demo Lead",
                    "portal_role": PortalRole.ZONE_LEAD,
                    "password": "StrongPassword!2026",
                    "confirm_password": "StrongPassword!2026",
                },
                HTTP_HOST="volunteerconnect-theta.vercel.app",
                HTTP_X_FORWARDED_PROTO="https",
            )
            self.assertEqual(post_reg.status_code, 302)
            created_user = get_user_model().objects.get(username="vercel_demo_lead")
            self.assertEqual(created_user.profile.role, PortalRole.ZONE_LEAD)
