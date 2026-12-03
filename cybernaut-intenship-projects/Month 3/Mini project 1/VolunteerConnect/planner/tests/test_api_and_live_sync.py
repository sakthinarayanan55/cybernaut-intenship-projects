"""Tests for live sync API, server-side search/filters, attendance, announcements, and seed_demo."""
from datetime import date, timedelta
import io
import json
import os
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from planner.models import (
    Announcement,
    Attendance,
    AuditLog,
    Event,
    PortalRole,
    Shift,
    ShiftRoleType,
    Signup,
    Volunteer,
    Zone,
)

User = get_user_model()


class LiveSyncAndApiTests(TestCase):
    def setUp(self):
        self.password = "LiveSyncPass!2026"
        self.org_u = User.objects.create_user(username="org_live", password=self.password)
        self.org_p = Volunteer.objects.create(
            user=self.org_u,
            display_name="Org Live",
            role=PortalRole.ORGANIZER,
            is_role_approved=True,
            approved_roles=list(ShiftRoleType.values),
        )
        self.vol_u = User.objects.create_user(username="vol_live", password=self.password)
        self.vol_p = Volunteer.objects.create(
            user=self.vol_u,
            display_name="Vol Live",
            role=PortalRole.VOLUNTEER,
            is_role_approved=True,
            approved_roles=[ShiftRoleType.GENERAL_SUPPORT, ShiftRoleType.LOGISTICS],
        )
        self.z1 = Zone.objects.create(name="North Gate")
        self.z2 = Zone.objects.create(name="West Depot")
        self.event = Event.objects.create(
            title="Live Community Drive",
            event_date=date(2026, 12, 29),
            created_by=self.org_u,
        )
        base = timezone.now() + timedelta(days=1)
        self.shf1 = Shift.objects.create(
            event=self.event,
            zone=self.z1,
            title="Welcome Booth",
            required_role=ShiftRoleType.GENERAL_SUPPORT,
            start_time=base,
            end_time=base + timedelta(hours=2),
            capacity=2,
            created_by=self.org_u,
        )
        self.shf2 = Shift.objects.create(
            event=self.event,
            zone=self.z2,
            title="Supply Packing",
            required_role=ShiftRoleType.LOGISTICS,
            start_time=base + timedelta(hours=3),
            end_time=base + timedelta(hours=5),
            capacity=1,
            created_by=self.org_u,
        )

    def test_live_state_tracks_revision_timestamp_and_server_filters(self):
        client = Client()
        client.login(username="vol_live", password=self.password)

        r1 = client.get(reverse("api_live_state")).json()
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["kpis"]["total_vacancies"], 3)
        rev1 = r1["revision"]

        # Sign up for shf2 (1 seat -> becomes full)
        signup_resp = client.post(
            reverse("api_create_signup"),
            data=json.dumps({"shift_code": self.shf2.code}),
            content_type="application/json",
            HTTP_X_IDEMPOTENCY_KEY="live-test-001",
        )
        self.assertEqual(signup_resp.status_code, 201)

        r2 = client.get(reverse("api_live_state")).json()
        self.assertGreater(r2["revision"], rev1)
        self.assertEqual(r2["kpis"]["total_vacancies"], 2)
        self.assertEqual(r2["kpis"]["my_assignments"], 1)

        # Server-side filters
        open_only = client.get(reverse("api_live_state"), {"availability": "open"}).json()
        self.assertEqual([s["code"] for s in open_only["shifts"]], [self.shf1.code])

        mine_only = client.get(reverse("api_live_state"), {"availability": "mine"}).json()
        self.assertEqual([s["code"] for s in mine_only["shifts"]], [self.shf2.code])

        search_none = client.get(reverse("api_live_state"), {"q": "NonExistentKeywordXYZ"}).json()
        self.assertEqual(search_none["shifts"], [])

    def test_attendance_and_announcement_and_audit_filters(self):
        vol_client = Client()
        vol_client.login(username="vol_live", password=self.password)
        res = vol_client.post(
            reverse("api_create_signup"),
            data=json.dumps({"shift_code": self.shf1.code}),
            content_type="application/json",
        ).json()
        signup_code = res["signup"]["code"]

        org_client = Client()
        org_client.login(username="org_live", password=self.password)
        att_in = org_client.post(
            reverse("api_mark_attendance", args=[signup_code]),
            data=json.dumps({"status": Attendance.Status.CHECKED_IN}),
            content_type="application/json",
        )
        self.assertEqual(att_in.status_code, 200)

        signup_obj = Signup.objects.get(code=signup_code)
        self.assertEqual(signup_obj.attendance.status, Attendance.Status.CHECKED_IN)
        self.assertIsNotNone(signup_obj.attendance.checked_in_at)

        ann_resp = org_client.post(
            reverse("api_create_announcement"),
            data=json.dumps({
                "title": "Gate Relocation",
                "message": "Move to East Tent.",
                "severity": Announcement.Severity.WARNING,
                "zone_id": self.z1.id,
            }),
            content_type="application/json",
        )
        self.assertEqual(ann_resp.status_code, 201)

        audit_page = org_client.get(reverse("audit_log"), {"result": "accepted"})
        self.assertEqual(audit_page.status_code, 200)
        self.assertContains(audit_page, "ATTENDANCE_MARKED")

    def test_seed_demo_command_is_idempotent(self):
        out = io.StringIO()
        call_command("seed_demo", "--reset", "--password", "TestSeedPass!2026", stdout=out)
        shift_count_1 = Shift.objects.count()
        vol_count_1 = Volunteer.objects.count()
        self.assertGreaterEqual(shift_count_1, 6)
        self.assertGreaterEqual(vol_count_1, 6)

        # Running again without --reset must not duplicate seeded items
        call_command("seed_demo", "--password", "TestSeedPass!2026", stdout=out)
        self.assertEqual(Shift.objects.count(), shift_count_1)
        self.assertEqual(Volunteer.objects.count(), vol_count_1)

    def test_all_html_pages_and_datetime_inputs_render_cleanly(self):
        anon = Client()
        with mock.patch.dict(os.environ, {"DEMO_SEED_PASSWORD": ""}):
            login_clean = anon.get(reverse("login"))
            self.assertEqual(login_clean.status_code, 200)
            self.assertNotContains(login_clean, "alice_vol")
            self.assertNotContains(login_clean, "raj_org")

        self.assertEqual(anon.get(reverse("register")).status_code, 200)

        Announcement.objects.create(
            title="All-Hands Gate Briefing",
            message="Report to Zone Z-01 15 minutes early.",
            severity=Announcement.Severity.URGENT,
            created_by=self.org_u,
        )

        vol_client = Client()
        vol_client.login(username="vol_live", password=self.password)
        vp = vol_client.get(reverse("volunteer_portal"))
        self.assertEqual(vp.status_code, 200)
        self.assertContains(vp, "All-Hands Gate Briefing")
        self.assertEqual(vol_client.get(reverse("dashboard")).status_code, 200)
        self.assertEqual(vol_client.get(reverse("my_schedule")).status_code, 200)
        self.assertEqual(vol_client.get(reverse("shift_detail", args=[self.shf1.code])).status_code, 200)
        self.assertEqual(vol_client.get(reverse("audit_log")).status_code, 200)
        self.assertEqual(vol_client.get("/non-existent-route/").status_code, 404)

        org_client = Client()
        org_client.login(username="org_live", password=self.password)
        ops_resp = org_client.get(reverse("operations"))
        self.assertEqual(ops_resp.status_code, 302)
        org_page = org_client.get(reverse("organizer_console"))
        self.assertEqual(org_page.status_code, 200)
        self.assertContains(org_page, "All-Hands Gate Briefing")
        self.assertEqual(org_client.get(reverse("zone_control")).status_code, 200)

        detail_resp = org_client.get(reverse("shift_detail", args=[self.shf1.code]))
        self.assertEqual(detail_resp.status_code, 200)
        self.assertRegex(
            detail_resp.content.decode("utf-8"),
            r'name="start_time"\s+value="\d{4}-\d{2}-\d{2}T\d{2}:\d{2}"',
        )

    def test_login_shows_demo_autofill_when_seeded_in_debug(self):
        out = io.StringIO()
        call_command("seed_demo", "--reset", "--password", "DemoLocalPass!26", stdout=out)
        with self.settings(DEBUG=True):
            with mock.patch.dict(os.environ, {"DEMO_SEED_PASSWORD": "DemoLocalPass!26"}):
                resp = Client().get(reverse("login"))
                self.assertEqual(resp.status_code, 200)
                self.assertContains(resp, "admin_vc")
                self.assertContains(resp, "alice_vol")
                self.assertContains(resp, "js-demo-login")

    def test_manual_zone_event_and_custom_role_workflow(self):
        org_client = Client()
        org_client.login(username="org_live", password=self.password)

        # Create manual Zone
        z_resp = org_client.post(
            reverse("api_create_zone"),
            data=json.dumps({"code": "Z-10", "name": "West Pier Pavilion", "description": "Waterfront gate"}),
            content_type="application/json",
        )
        self.assertEqual(z_resp.status_code, 201)
        new_zone = Zone.objects.get(code="Z-10")

        # Update Zone
        zu_resp = org_client.post(
            reverse("api_update_zone", args=["Z-10"]),
            data=json.dumps({"name": "West Pier Updated", "is_active": True}),
            content_type="application/json",
        )
        self.assertEqual(zu_resp.status_code, 200)

        # Update Event
        eu_resp = org_client.post(
            reverse("api_update_event", args=[self.event.code]),
            data=json.dumps({"title": "Updated Live Community Drive", "status": "active"}),
            content_type="application/json",
        )
        self.assertEqual(eu_resp.status_code, 200)

        # Publish Shift with manually typed custom role
        s_resp = org_client.post(
            reverse("api_create_shift"),
            data=json.dumps({
                "event_id": self.event.id,
                "zone_id": new_zone.id,
                "title": "Stage Audio Monitoring",
                "required_role": "Stage Audio Control",
                "requires_role_approval": True,
                "capacity": 2,
                "start_time": (timezone.now() + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M"),
                "end_time": (timezone.now() + timedelta(days=2, hours=3)).strftime("%Y-%m-%dT%H:%M"),
            }),
            content_type="application/json",
        )
        self.assertEqual(s_resp.status_code, 201)
        custom_shift_code = s_resp.json()["shift"]["code"]

        # Volunteer lacks custom role initially -> rejected 403
        vol_client = Client()
        vol_client.login(username="vol_live", password=self.password)
        fail_signup = vol_client.post(
            reverse("api_create_signup"),
            data=json.dumps({"shift_code": custom_shift_code}),
            content_type="application/json",
        )
        self.assertEqual(fail_signup.status_code, 403)

        # Organizer grants manually typed custom role -> signup succeeds
        approve_resp = org_client.post(
            reverse("api_update_volunteer_roles", args=[self.vol_p.volunteer_code]),
            data=json.dumps({
                "is_role_approved": True,
                "approved_roles": ["General Support"],
                "custom_roles": "Stage Audio Control",
            }),
            content_type="application/json",
        )
        self.assertEqual(approve_resp.status_code, 200)

        ok_signup = vol_client.post(
            reverse("api_create_signup"),
            data=json.dumps({"shift_code": custom_shift_code}),
            content_type="application/json",
        )
        self.assertEqual(ok_signup.status_code, 201)

    def test_floating_symbols_and_admin_delete_controls_render(self):
        adm_u = User.objects.create_user(username="adm_live", password=self.password, is_staff=True, is_superuser=True)
        Volunteer.objects.create(
            user=adm_u,
            display_name="Admin Live",
            role=PortalRole.ADMIN,
            is_role_approved=True,
            approved_roles=list(ShiftRoleType.values),
        )
        ann = Announcement.objects.create(
            title="Live Drill Briefing",
            message="All staff check radios.",
            severity=Announcement.Severity.INFO,
            created_by=adm_u,
        )

        # Login screen contains floating mini project symbols
        login_page = Client().get(reverse("login"))
        self.assertContains(login_page, "vc-ambient-canvas")
        self.assertContains(login_page, "vc-float-symbol")

        # Admin console contains floating canvas, delete user button, and delete announcement button
        adm_client = Client()
        adm_client.login(username="adm_live", password=self.password)
        adm_page = adm_client.get(reverse("admin_console"))
        self.assertEqual(adm_page.status_code, 200)
        self.assertContains(adm_page, "vc-ambient-canvas")
        self.assertContains(adm_page, "js-delete-user-btn")
        self.assertContains(adm_page, f'data-ann-code="{ann.code}"')

