"""Security, role-based access control, direct-URL bypass prevention, and CSV safety tests."""
from datetime import date, timedelta
import json

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from planner.models import (
    Announcement,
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


class SecurityAndPermissionTests(TestCase):
    def setUp(self):
        self.password = "SecTestPass!2026"
        self.admin_u = User.objects.create_user(username="adm_s", password=self.password)
        self.admin_p = Volunteer.objects.create(
            user=self.admin_u,
            display_name="Admin User",
            role=PortalRole.ADMIN,
            is_role_approved=True,
            approved_roles=list(ShiftRoleType.values),
        )
        self.org_u = User.objects.create_user(username="org_s", password=self.password)
        self.org_p = Volunteer.objects.create(
            user=self.org_u,
            display_name="Organizer User",
            role=PortalRole.ORGANIZER,
            is_role_approved=True,
            approved_roles=list(ShiftRoleType.values),
        )
        self.z1 = Zone.objects.create(name="Zone Alpha")
        self.z2 = Zone.objects.create(name="Zone Beta")
        self.lead_u = User.objects.create_user(username="lead_s", password=self.password)
        self.lead_p = Volunteer.objects.create(
            user=self.lead_u,
            display_name="Zone Lead",
            role=PortalRole.ZONE_LEAD,
            is_role_approved=True,
            approved_roles=[ShiftRoleType.GENERAL_SUPPORT],
        )
        self.lead_p.assigned_zones.set([self.z1])

        self.vol_u = User.objects.create_user(username="vol_s", password=self.password)
        self.vol_p = Volunteer.objects.create(
            user=self.vol_u,
            display_name="=Formula Volunteer",
            role=PortalRole.VOLUNTEER,
            is_role_approved=True,
            approved_roles=[ShiftRoleType.GENERAL_SUPPORT],
        )

        self.event = Event.objects.create(
            title="Security Drill",
            event_date=date(2026, 12, 26),
            created_by=self.org_u,
        )
        now = timezone.now() + timedelta(days=1)
        self.shift_z1 = Shift.objects.create(
            event=self.event,
            zone=self.z1,
            title="Alpha Shift",
            requires_role_approval=True,
            requires_signup_approval=True,
            start_time=now,
            end_time=now + timedelta(hours=2),
            capacity=2,
            created_by=self.org_u,
        )
        self.shift_z2 = Shift.objects.create(
            event=self.event,
            zone=self.z2,
            title="Beta Shift",
            requires_role_approval=True,
            start_time=now + timedelta(hours=3),
            end_time=now + timedelta(hours=5),
            capacity=2,
            created_by=self.org_u,
        )
        self.pending_signup = Signup.objects.create(
            shift=self.shift_z1,
            volunteer=self.vol_p,
            status=Signup.Status.PENDING,
        )

    def test_unauthenticated_api_returns_401_and_page_redirects_to_login(self):
        client = Client()
        api_resp = client.get(reverse("api_live_state"))
        self.assertEqual(api_resp.status_code, 401)
        page_resp = client.get(reverse("dashboard"))
        self.assertEqual(page_resp.status_code, 302)
        self.assertIn(reverse("login"), page_resp["Location"])

    def test_volunteer_cannot_bypass_authorization_via_direct_urls_or_apis(self):
        client = Client()
        client.login(username="vol_s", password=self.password)

        self.assertEqual(client.get(reverse("operations")).status_code, 403)
        self.assertEqual(client.get(reverse("zone_control")).status_code, 403)
        self.assertEqual(client.get(reverse("organizer_console")).status_code, 403)
        self.assertEqual(client.get(reverse("admin_console")).status_code, 403)
        self.assertEqual(client.get(reverse("export_roster_csv")).status_code, 403)

        r_shift = client.post(
            reverse("api_create_shift"),
            data=json.dumps({
                "event_id": self.event.id,
                "zone_id": self.z1.id,
                "title": "Bypass Shift",
                "capacity": 2,
                "start_time": "2026-12-27T09:00",
                "end_time": "2026-12-27T11:00",
            }),
            content_type="application/json",
        )
        self.assertEqual(r_shift.status_code, 403)

        r_review = client.post(
            reverse("api_review_signup", args=[self.pending_signup.code]),
            data=json.dumps({"decision": "approve"}),
            content_type="application/json",
        )
        self.assertEqual(r_review.status_code, 403)

        r_roles = client.post(
            reverse("api_update_volunteer_roles", args=[self.vol_p.volunteer_code]),
            data=json.dumps({"is_role_approved": True, "approved_roles": ["first_aid"]}),
            content_type="application/json",
        )
        self.assertEqual(r_roles.status_code, 403)

        # Ensure rejected attempts were logged
        self.assertGreaterEqual(
            AuditLog.objects.filter(actor=self.vol_u, result=AuditLog.Result.REJECTED).count(),
            5,
        )

    def test_zone_lead_scoped_strictly_to_assigned_zones(self):
        client = Client()
        client.login(username="lead_s", password=self.password)

        # Allowed in Z-01
        ok_resp = client.post(
            reverse("api_review_signup", args=[self.pending_signup.code]),
            data=json.dumps({"decision": "approve"}),
            content_type="application/json",
        )
        self.assertEqual(ok_resp.status_code, 200)

        # Forbidden in Z-02
        denied_resp = client.post(
            reverse("api_update_shift", args=[self.shift_z2.code]),
            data=json.dumps({"capacity": 5}),
            content_type="application/json",
        )
        self.assertEqual(denied_resp.status_code, 403)

    def test_organizer_cannot_escalate_portal_roles_while_admin_can(self):
        org_client = Client()
        org_client.login(username="org_s", password=self.password)
        resp_org = org_client.post(
            reverse("api_update_volunteer_roles", args=[self.vol_p.volunteer_code]),
            data=json.dumps({
                "is_role_approved": True,
                "approved_roles": [ShiftRoleType.GENERAL_SUPPORT],
                "portal_role": PortalRole.ADMIN,
            }),
            content_type="application/json",
        )
        self.assertEqual(resp_org.status_code, 403)

        adm_client = Client()
        adm_client.login(username="adm_s", password=self.password)
        resp_adm = adm_client.post(
            reverse("api_update_volunteer_roles", args=[self.vol_p.volunteer_code]),
            data=json.dumps({
                "is_role_approved": True,
                "approved_roles": [ShiftRoleType.GENERAL_SUPPORT],
                "portal_role": PortalRole.ZONE_LEAD,
                "zone_ids": [self.z2.id],
            }),
            content_type="application/json",
        )
        self.assertEqual(resp_adm.status_code, 200)
        self.vol_p.refresh_from_db()
        self.assertEqual(self.vol_p.role, PortalRole.ZONE_LEAD)

    def test_csrf_enforced_and_csv_export_sanitized(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.login(username="org_s", password=self.password)
        no_csrf = csrf_client.post(
            reverse("api_create_event"),
            data=json.dumps({"title": "No CSRF", "event_date": "2026-12-28"}),
            content_type="application/json",
        )
        self.assertEqual(no_csrf.status_code, 403)

        client = Client()
        client.login(username="org_s", password=self.password)
        csv_resp = client.get(reverse("export_roster_csv"))
        self.assertEqual(csv_resp.status_code, 200)
        content = csv_resp.content.decode("utf-8")
        self.assertIn("'=Formula Volunteer", content)

    def test_registration_hashes_password_and_defaults_to_volunteer_role(self):
        client = Client()
        resp = client.post(
            reverse("register"),
            data={
                "username": "new_synth",
                "display_name": "New Synthetic",
                "password": "ComplexPassword!99",
                "confirm_password": "ComplexPassword!99",
            },
        )
        self.assertEqual(resp.status_code, 302)
        user = User.objects.get(username="new_synth")
        self.assertTrue(user.password.startswith("pbkdf2_"))
        self.assertEqual(user.profile.role, PortalRole.VOLUNTEER)

    def test_role_separated_pages_and_admin_user_credential_management(self):
        lead_c = Client()
        lead_c.login(username="lead_s", password=self.password)
        self.assertEqual(lead_c.get(reverse("zone_control")).status_code, 200)
        self.assertEqual(lead_c.get(reverse("organizer_console")).status_code, 403)
        self.assertEqual(lead_c.get(reverse("admin_console")).status_code, 403)

        org_c = Client()
        org_c.login(username="org_s", password=self.password)
        self.assertEqual(org_c.get(reverse("zone_control")).status_code, 200)
        self.assertEqual(org_c.get(reverse("organizer_console")).status_code, 200)
        self.assertEqual(org_c.get(reverse("admin_console")).status_code, 403)

        # Organizer cannot create accounts
        org_create_user = org_c.post(
            reverse("api_admin_create_user"),
            data=json.dumps({
                "username": "blocked_u",
                "password": "StrongPassword!99",
                "display_name": "Blocked User",
                "portal_role": PortalRole.VOLUNTEER,
            }),
            content_type="application/json",
        )
        self.assertEqual(org_create_user.status_code, 403)

        # Administrator creates a Zone Lead account with custom role & assigned zone
        adm_c = Client()
        adm_c.login(username="adm_s", password=self.password)
        self.assertEqual(adm_c.get(reverse("admin_console")).status_code, 200)

        create_u = adm_c.post(
            reverse("api_admin_create_user"),
            data=json.dumps({
                "username": "custom_lead",
                "password": "CustomLeadPass!2026",
                "display_name": "Custom Zone Lead",
                "portal_role": PortalRole.ZONE_LEAD,
                "is_role_approved": True,
                "approved_roles": ["General Support"],
                "custom_roles": "Stage Audio Control",
                "zone_ids": [self.z1.id],
            }),
            content_type="application/json",
        )
        self.assertEqual(create_u.status_code, 201)
        created_code = create_u.json()["user"]["volunteer_code"]

        # Newly created user can sign in and access Zone Control
        new_c = Client()
        self.assertTrue(new_c.login(username="custom_lead", password="CustomLeadPass!2026"))
        self.assertEqual(new_c.get(reverse("zone_control")).status_code, 200)

        # Admin resets password cleanly without exposing password in audit log
        reset_u = adm_c.post(
            reverse("api_admin_update_user", args=[created_code]),
            data=json.dumps({
                "new_password": "RotatedLeadPass!2026",
                "display_name": "Updated Zone Lead",
            }),
            content_type="application/json",
        )
        self.assertEqual(reset_u.status_code, 200)
        self.assertTrue(Client().login(username="custom_lead", password="RotatedLeadPass!2026"))
        self.assertFalse(
            AuditLog.objects.filter(reason__icontains="RotatedLeadPass").exists()
        )

    def test_role_login_routes_each_user_to_dedicated_portal_and_blocks_mismatch(self):
        c_vol = Client()
        r_mismatch = c_vol.post(
            reverse("login"),
            data={"username": "vol_s", "password": self.password, "portal_choice": PortalRole.ADMIN},
        )
        self.assertEqual(r_mismatch.status_code, 200)
        self.assertContains(r_mismatch, "registered as Volunteer")

        r_vol = c_vol.post(
            reverse("login"),
            data={"username": "vol_s", "password": self.password, "portal_choice": "auto"},
        )
        self.assertRedirects(r_vol, reverse("volunteer_portal"))

        c_lead = Client()
        r_lead = c_lead.post(
            reverse("login"),
            data={"username": "lead_s", "password": self.password, "portal_choice": PortalRole.ZONE_LEAD},
        )
        self.assertRedirects(r_lead, reverse("zone_control"))

        c_org = Client()
        r_org = c_org.post(
            reverse("login"),
            data={"username": "org_s", "password": self.password, "portal_choice": PortalRole.ORGANIZER},
        )
        self.assertRedirects(r_org, reverse("organizer_console"))

        c_adm = Client()
        r_adm = c_adm.post(
            reverse("login"),
            data={"username": "adm_s", "password": self.password, "portal_choice": PortalRole.ADMIN},
        )
        self.assertRedirects(r_adm, reverse("admin_console"))

    def test_hierarchical_role_management_and_register_with_role_and_zone(self):
        # 1. Create Account with Role & Zone selection (Zone Lead + custom zone) in DEBUG mode
        with self.settings(DEBUG=True):
            reg_client = Client()
            reg_resp = reg_client.post(
                reverse("register"),
                data={
                    "username": "new_team_lead",
                    "display_name": "New Team Lead",
                    "portal_role": PortalRole.ZONE_LEAD,
                    "zones": [str(self.z1.id)],
                    "custom_zone_name": "South Gate Stage",
                    "approved_roles": ["General Support"],
                    "custom_roles": "Stage Audio",
                    "password": "StrongLeadPassword!2026",
                    "confirm_password": "StrongLeadPassword!2026",
                },
            )
            self.assertRedirects(reg_resp, reverse("zone_control"))
            lead_u = User.objects.get(username="new_team_lead")
            self.assertEqual(lead_u.profile.role, PortalRole.ZONE_LEAD)
            self.assertEqual(lead_u.profile.assigned_zones.count(), 2)

        # 2. Organizer can promote Volunteer to Team Leader and assign Zones, but cannot touch Admin/Organizer
        org_c = Client()
        org_c.login(username="org_s", password=self.password)
        promote_resp = org_c.post(
            reverse("api_update_volunteer_roles", args=[self.vol_p.volunteer_code]),
            data=json.dumps({
                "is_role_approved": True,
                "approved_roles": ["General Support"],
                "portal_role": PortalRole.ZONE_LEAD,
                "zone_ids": [self.z2.id],
            }),
            content_type="application/json",
        )
        self.assertEqual(promote_resp.status_code, 200)
        self.vol_p.refresh_from_db()
        self.assertEqual(self.vol_p.role, PortalRole.ZONE_LEAD)
        self.assertIn(self.z2, self.vol_p.assigned_zones.all())

        # Demote back to Volunteer so Team Leader test below can manage this Volunteer
        demote_resp = org_c.post(
            reverse("api_update_volunteer_roles", args=[self.vol_p.volunteer_code]),
            data=json.dumps({
                "is_role_approved": True,
                "approved_roles": ["General Support"],
                "portal_role": PortalRole.VOLUNTEER,
                "zone_ids": [],
            }),
            content_type="application/json",
        )
        self.assertEqual(demote_resp.status_code, 200)

        # 3. Team Leader can approve Volunteer's shift roles, but cannot promote or touch Admin/Organizer
        lead_c = Client()
        lead_c.login(username="lead_s", password=self.password)
        tl_approve = lead_c.post(
            reverse("api_update_volunteer_roles", args=[self.vol_p.volunteer_code]),
            data=json.dumps({
                "is_role_approved": True,
                "approved_roles": ["General Support"],
                "custom_roles": "Stage Audio",
            }),
            content_type="application/json",
        )
        self.assertEqual(tl_approve.status_code, 200)
        self.vol_p.refresh_from_db()
        self.assertTrue(self.vol_p.has_approved_shift_role("Stage Audio"))

        tl_escalate = lead_c.post(
            reverse("api_update_volunteer_roles", args=[self.vol_p.volunteer_code]),
            data=json.dumps({
                "is_role_approved": True,
                "approved_roles": ["General Support"],
                "portal_role": PortalRole.ORGANIZER,
            }),
            content_type="application/json",
        )
        self.assertEqual(tl_escalate.status_code, 403)

    def test_admin_delete_user_protections_and_protected_fk_reassignment(self):
        # Non-admins cannot delete users
        org_c = Client()
        org_c.login(username="org_s", password=self.password)
        r_forbidden = org_c.post(
            reverse("api_admin_delete_user", args=[self.vol_p.volunteer_code]),
            data=json.dumps({}),
            content_type="application/json",
        )
        self.assertEqual(r_forbidden.status_code, 403)

        adm_c = Client()
        adm_c.login(username="adm_s", password=self.password)

        # Admin cannot delete self
        r_self = adm_c.post(
            reverse("api_admin_delete_user", args=[self.admin_p.volunteer_code]),
            data=json.dumps({}),
            content_type="application/json",
        )
        self.assertEqual(r_self.status_code, 409)

        # Secondary inactive admin cannot become sole admin safeguard bypass; deleting an Organizer
        # who created events/shifts preserves those events & shifts by reassigning ownership cleanly.
        org_code = self.org_p.volunteer_code
        r_del_org = adm_c.post(
            reverse("api_admin_delete_user", args=[org_code]),
            data=json.dumps({}),
            content_type="application/json",
            HTTP_X_IDEMPOTENCY_KEY="del-org-001",
        )
        self.assertEqual(r_del_org.status_code, 200)
        self.assertFalse(User.objects.filter(username="org_s").exists())
        self.assertFalse(Volunteer.objects.filter(volunteer_code=org_code).exists())

        self.event.refresh_from_db()
        self.shift_z1.refresh_from_db()
        self.assertEqual(self.event.created_by_id, self.admin_u.id)
        self.assertEqual(self.shift_z1.created_by_id, self.admin_u.id)
        self.assertTrue(
            AuditLog.objects.filter(
                action="USER_DELETED",
                target_id=org_code,
                result=AuditLog.Result.ACCEPTED,
            ).exists()
        )

    def test_delete_announcement_permissions_and_live_sync(self):
        global_ann = Announcement.objects.create(
            title="Global Briefing",
            message="All teams report on time.",
            severity=Announcement.Severity.URGENT,
            created_by=self.admin_u,
        )
        z1_ann = Announcement.objects.create(
            title="Zone Alpha Alert",
            message="Extra radios at Alpha desk.",
            severity=Announcement.Severity.WARNING,
            zone=self.z1,
            created_by=self.lead_u,
        )
        z2_ann = Announcement.objects.create(
            title="Zone Beta Alert",
            message="Unload cargo at Beta bay.",
            severity=Announcement.Severity.INFO,
            zone=self.z2,
            created_by=self.org_u,
        )

        # Volunteer blocked from deleting
        vol_c = Client()
        vol_c.login(username="vol_s", password=self.password)
        self.assertEqual(
            vol_c.post(reverse("api_delete_announcement", args=[z1_ann.code]), data="{}", content_type="application/json").status_code,
            403,
        )

        # Zone Lead can delete z1 announcement, blocked from global and z2
        lead_c = Client()
        lead_c.login(username="lead_s", password=self.password)
        self.assertEqual(
            lead_c.post(reverse("api_delete_announcement", args=[global_ann.code]), data="{}", content_type="application/json").status_code,
            403,
        )
        self.assertEqual(
            lead_c.post(reverse("api_delete_announcement", args=[z2_ann.code]), data="{}", content_type="application/json").status_code,
            403,
        )
        r_lead_ok = lead_c.post(
            reverse("api_delete_announcement", args=[z1_ann.code]),
            data="{}",
            content_type="application/json",
        )
        self.assertEqual(r_lead_ok.status_code, 200)
        self.assertFalse(Announcement.objects.filter(code=z1_ann.code).exists())

        # Admin can delete global or any zone announcement
        adm_c = Client()
        adm_c.login(username="adm_s", password=self.password)
        r_adm_ok = adm_c.post(
            reverse("api_delete_announcement", args=[global_ann.code]),
            data="{}",
            content_type="application/json",
        )
        self.assertEqual(r_adm_ok.status_code, 200)
        self.assertFalse(Announcement.objects.filter(code=global_ann.code).exists())
        self.assertTrue(
            AuditLog.objects.filter(
                action="ANNOUNCEMENT_DELETED",
                target_id=global_ann.code,
                result=AuditLog.Result.ACCEPTED,
            ).exists()
        )

