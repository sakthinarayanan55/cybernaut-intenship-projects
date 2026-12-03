"""Management command to seed reproducible synthetic demo data."""
import os
import secrets
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from planner.models import (
    Announcement,
    Attendance,
    AuditLog,
    Event,
    IdempotencyRecord,
    LiveSyncState,
    PortalRole,
    Shift,
    ShiftRoleType,
    Signup,
    Volunteer,
    Zone,
)

User = get_user_model()


class Command(BaseCommand):
    help = "Seed synthetic demo data for VolunteerConnect - Live Shift Planner."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Clear existing planner data and re-seed from scratch.",
        )
        parser.add_argument(
            "--password",
            type=str,
            default=None,
            help="Password for seeded demo users (defaults to DEMO_SEED_PASSWORD env var or a generated password).",
        )

    def handle(self, *args, **options):
        password = (
            options["password"]
            or os.environ.get("DEMO_SEED_PASSWORD", "").strip()
            or secrets.token_urlsafe(12)
        )
        password_source = (
            "CLI --password / DEMO_SEED_PASSWORD env"
            if (options["password"] or os.environ.get("DEMO_SEED_PASSWORD", "").strip())
            else "generated random password"
        )

        with transaction.atomic():
            if options["reset"]:
                IdempotencyRecord.objects.all().delete()
                AuditLog.objects.all().delete()
                Announcement.objects.all().delete()
                Attendance.objects.all().delete()
                Signup.objects.all().delete()
                Shift.objects.all().delete()
                Event.objects.all().delete()
                Volunteer.objects.all().delete()
                Zone.objects.all().delete()
                LiveSyncState.objects.all().delete()
                User.objects.filter(
                    username__in=[
                        "admin_vc",
                        "raj_org",
                        "maya_lead",
                        "alice_vol",
                        "bob_vol",
                        "neha_vol",
                    ]
                ).delete()

            # 1. Zones
            z1, _ = Zone.objects.get_or_create(
                code="Z-01",
                defaults={
                    "name": "North Community Plaza",
                    "description": "Main registration gate and public guidance pavilion.",
                },
            )
            z2, _ = Zone.objects.get_or_create(
                code="Z-02",
                defaults={
                    "name": "East Medical & Relief Tent",
                    "description": "First aid response station and hydration bay.",
                },
            )
            z3, _ = Zone.objects.get_or_create(
                code="Z-03",
                defaults={
                    "name": "Central Logistics Hub",
                    "description": "Supply dispatch, inventory crates, and equipment staging.",
                },
            )

            # 2. Synthetic Users & Profiles
            all_shift_roles = list(ShiftRoleType.values)
            user_specs = [
                ("admin_vc", "VOL-001", "Vikram Rao", PortalRole.ADMIN, True, all_shift_roles, []),
                ("raj_org", "VOL-002", "Rajesh Nair", PortalRole.ORGANIZER, True, all_shift_roles, []),
                (
                    "maya_lead",
                    "VOL-003",
                    "Maya Menon",
                    PortalRole.ZONE_LEAD,
                    True,
                    [ShiftRoleType.GENERAL_SUPPORT, ShiftRoleType.REGISTRATION, ShiftRoleType.CROWD_CARE, ShiftRoleType.FIRST_AID],
                    [z1, z2],
                ),
                (
                    "alice_vol",
                    "VOL-004",
                    "Alice Fernandes",
                    PortalRole.VOLUNTEER,
                    True,
                    [ShiftRoleType.GENERAL_SUPPORT, ShiftRoleType.REGISTRATION, ShiftRoleType.CROWD_CARE],
                    [],
                ),
                (
                    "bob_vol",
                    "VOL-005",
                    "Bob Thomas",
                    PortalRole.VOLUNTEER,
                    True,
                    [ShiftRoleType.GENERAL_SUPPORT, ShiftRoleType.LOGISTICS, ShiftRoleType.FIRST_AID],
                    [],
                ),
                (
                    "neha_vol",
                    "VOL-006",
                    "Neha Kapoor",
                    PortalRole.VOLUNTEER,
                    False,
                    [],
                    [],
                ),
            ]

            profiles = {}
            for username, vcode, display_name, role, approved, roles_list, zones in user_specs:
                user, created = User.objects.get_or_create(username=username)
                if created or options["reset"]:
                    user.set_password(password)
                user.is_staff = role == PortalRole.ADMIN
                user.is_superuser = role == PortalRole.ADMIN
                user.save()

                profile, _ = Volunteer.objects.get_or_create(
                    user=user,
                    defaults={
                        "volunteer_code": vcode,
                        "display_name": display_name,
                        "role": role,
                        "is_role_approved": approved,
                        "approved_roles": roles_list,
                    },
                )
                profile.display_name = display_name
                profile.role = role
                profile.is_role_approved = approved
                profile.approved_roles = roles_list
                profile.save()
                if zones:
                    profile.assigned_zones.set(zones)
                profiles[username] = profile

            # 3. Events
            now = timezone.localtime(timezone.now())
            day_base = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)

            evt1, _ = Event.objects.get_or_create(
                code="EVT-001",
                defaults={
                    "title": "Civic Health & River Cleanup Drive",
                    "summary": "Coordinated neighborhood cleanup, registration, and first aid support.",
                    "event_date": day_base.date(),
                    "status": Event.Status.ACTIVE,
                    "created_by": profiles["raj_org"].user,
                },
            )
            evt2, _ = Event.objects.get_or_create(
                code="EVT-002",
                defaults={
                    "title": "Community Supply & Relief Marathon",
                    "summary": "Multi-zone logistics and community desk operations.",
                    "event_date": (day_base + timedelta(days=1)).date(),
                    "status": Event.Status.ACTIVE,
                    "created_by": profiles["raj_org"].user,
                },
            )

            # 4. Shifts
            shift_specs = [
                (
                    "SHF-001",
                    evt1,
                    z1,
                    "Morning Welcome & Check-In",
                    ShiftRoleType.REGISTRATION,
                    True,
                    False,
                    day_base.replace(hour=9),
                    day_base.replace(hour=12),
                    3,
                    "Check in arriving community participants and issue zone passes.",
                ),
                (
                    "SHF-002",
                    evt1,
                    z1,
                    "Plaza Crowd Guidance",
                    ShiftRoleType.CROWD_CARE,
                    True,
                    False,
                    day_base.replace(hour=10, minute=30),
                    day_base.replace(hour=13, minute=30),
                    2,
                    "Guide foot traffic across North Plaza (overlaps SHF-001 window).",
                ),
                (
                    "SHF-003",
                    evt1,
                    z2,
                    "First Aid Triage Station",
                    ShiftRoleType.FIRST_AID,
                    True,
                    False,
                    day_base.replace(hour=13),
                    day_base.replace(hour=16),
                    1,
                    "Last-seat single slot requiring approved Medical & First Aid role.",
                ),
                (
                    "SHF-004",
                    evt1,
                    z3,
                    "Supply Crate Dispatch",
                    ShiftRoleType.LOGISTICS,
                    True,
                    False,
                    day_base.replace(hour=13),
                    day_base.replace(hour=16),
                    2,
                    "Coordinate supply crates in Central Logistics Hub (Zone Z-03).",
                ),
                (
                    "SHF-005",
                    evt1,
                    z1,
                    "Afternoon Community Support",
                    ShiftRoleType.GENERAL_SUPPORT,
                    True,
                    True,
                    day_base.replace(hour=14),
                    day_base.replace(hour=17),
                    4,
                    "Requires coordinator signup approval before confirmation.",
                ),
                (
                    "SHF-006",
                    evt2,
                    z2,
                    "Day-2 Relief Tent Setup",
                    ShiftRoleType.GENERAL_SUPPORT,
                    False,
                    False,
                    (day_base + timedelta(days=1)).replace(hour=9),
                    (day_base + timedelta(days=1)).replace(hour=12),
                    3,
                    "Open onboarding shift welcoming newly registered volunteers.",
                ),
            ]

            shifts = {}
            for (
                scode,
                event,
                zone,
                title,
                req_role,
                req_role_approval,
                req_signup_approval,
                start_dt,
                end_dt,
                cap,
                notes,
            ) in shift_specs:
                shift, _ = Shift.objects.get_or_create(
                    code=scode,
                    defaults={
                        "event": event,
                        "zone": zone,
                        "title": title,
                        "required_role": req_role,
                        "requires_role_approval": req_role_approval,
                        "requires_signup_approval": req_signup_approval,
                        "start_time": start_dt,
                        "end_time": end_dt,
                        "capacity": cap,
                        "status": Shift.Status.PUBLISHED,
                        "notes": notes,
                        "created_by": profiles["raj_org"].user,
                    },
                )
                shifts[scode] = shift

            # 5. Seed initial signup & attendance if none exist
            if not Signup.objects.exists():
                sig1 = Signup.objects.create(
                    code="SIG-0001",
                    shift=shifts["SHF-001"],
                    volunteer=profiles["alice_vol"],
                    status=Signup.Status.CONFIRMED,
                    decision_note="Self-registered during roster opening",
                )
                Attendance.objects.create(
                    code="ATT-0001",
                    signup=sig1,
                    status=Attendance.Status.SCHEDULED,
                    recorded_by=profiles["raj_org"].user,
                )

                sig2 = Signup.objects.create(
                    code="SIG-0002",
                    shift=shifts["SHF-005"],
                    volunteer=profiles["bob_vol"],
                    status=Signup.Status.PENDING,
                    decision_note="Requested afternoon shift",
                )

                AuditLog.objects.create(
                    code="AUD-00001",
                    actor=profiles["raj_org"].user,
                    actor_username="raj_org",
                    actor_role=PortalRole.ORGANIZER,
                    action="SHIFT_CREATED",
                    target_type="Shift",
                    target_id="SHF-001",
                    old_state={},
                    new_state={"code": "SHF-001", "capacity": 3, "status": "published"},
                    result=AuditLog.Result.ACCEPTED,
                    reason="Initial roster published for Civic Health & River Cleanup Drive",
                )
                AuditLog.objects.create(
                    code="AUD-00002",
                    actor=profiles["alice_vol"].user,
                    actor_username="alice_vol",
                    actor_role=PortalRole.VOLUNTEER,
                    action="SIGNUP_CONFIRMED",
                    target_type="Signup",
                    target_id=sig1.code,
                    old_state={"vacancies": 3},
                    new_state={"shift": "SHF-001", "status": "confirmed", "vacancies": 2},
                    result=AuditLog.Result.ACCEPTED,
                    reason="VOL-004 confirmed on SHF-001",
                )
                AuditLog.objects.create(
                    code="AUD-00003",
                    actor=profiles["bob_vol"].user,
                    actor_username="bob_vol",
                    actor_role=PortalRole.VOLUNTEER,
                    action="SIGNUP_REQUESTED",
                    target_type="Signup",
                    target_id=sig2.code,
                    old_state={"vacancies": 4},
                    new_state={"shift": "SHF-005", "status": "pending"},
                    result=AuditLog.Result.ACCEPTED,
                    reason="VOL-005 awaiting coordinator approval on SHF-005",
                )

            if not Announcement.objects.exists():
                Announcement.objects.create(
                    code="ANN-0001",
                    title="Live Roster Open: Civic Health & River Cleanup Drive",
                    message=(
                        "Shifts SHF-001 through SHF-006 are live. First Aid stations require approved Medical role; "
                        "overlapping shift signups are blocked automatically."
                    ),
                    severity=Announcement.Severity.INFO,
                    event=evt1,
                    created_by=profiles["raj_org"].user,
                )

            LiveSyncState.objects.update_or_create(
                id=1,
                defaults={
                    "revision": max(1, LiveSyncState.objects.filter(id=1).values_list("revision", flat=True).first() or 1),
                    "last_event_summary": "Seeded VolunteerConnect live shift roster",
                },
            )

        self.stdout.write(self.style.SUCCESS("Seeded VolunteerConnect demo dataset successfully."))
        self.stdout.write(f"Password source: {password_source}")
        self.stdout.write("Accounts ready:")
        self.stdout.write("  admin_vc  (Administrator)")
        self.stdout.write("  raj_org   (Organizer)")
        self.stdout.write("  maya_lead (Zone Lead: Z-01, Z-02)")
        self.stdout.write("  alice_vol (Volunteer - approved: General, Registration, Crowd Care)")
        self.stdout.write("  bob_vol   (Volunteer - approved: General, Logistics, First Aid)")
        self.stdout.write("  neha_vol  (Volunteer - unapproved role state)")
        if password_source == "generated random password":
            self.stdout.write(f"  Generated demo password: {password}")

