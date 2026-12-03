"""Tests for role approvals, overlaps, idempotency, mid-session capacity edits, and last-seat concurrency."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import threading

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import TestCase, TransactionTestCase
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
from planner.services import (
    ServiceError,
    create_signup,
    review_signup,
    update_shift,
    update_volunteer_roles,
    withdraw_signup,
)

User = get_user_model()


class WorkflowAndValidationTests(TestCase):
    def setUp(self):
        self.org_user = User.objects.create_user(username="org_t", password="StrongPassword!1")
        self.org = Volunteer.objects.create(
            user=self.org_user,
            display_name="Organizer",
            role=PortalRole.ORGANIZER,
            is_role_approved=True,
            approved_roles=list(ShiftRoleType.values),
        )
        self.v1_user = User.objects.create_user(username="v1_t", password="StrongPassword!1")
        self.v1 = Volunteer.objects.create(
            user=self.v1_user,
            display_name="Volunteer One",
            role=PortalRole.VOLUNTEER,
            is_role_approved=True,
            approved_roles=[ShiftRoleType.GENERAL_SUPPORT, ShiftRoleType.REGISTRATION],
        )
        self.v2_user = User.objects.create_user(username="v2_t", password="StrongPassword!1")
        self.v2 = Volunteer.objects.create(
            user=self.v2_user,
            display_name="Volunteer Two",
            role=PortalRole.VOLUNTEER,
            is_role_approved=False,
            approved_roles=[],
        )
        self.zone = Zone.objects.create(name="Main Hall")
        self.event = Event.objects.create(
            title="Relief Drive",
            event_date=date(2026, 12, 22),
            created_by=self.org_user,
        )
        base = timezone.now().replace(minute=0, second=0, microsecond=0) + timedelta(days=1)
        self.shift_morning = Shift.objects.create(
            event=self.event,
            zone=self.zone,
            title="Morning Registration",
            required_role=ShiftRoleType.REGISTRATION,
            requires_role_approval=True,
            start_time=base,
            end_time=base + timedelta(hours=3),
            capacity=3,
            created_by=self.org_user,
        )
        self.shift_overlap = Shift.objects.create(
            event=self.event,
            zone=self.zone,
            title="Overlapping General Support",
            required_role=ShiftRoleType.GENERAL_SUPPORT,
            requires_role_approval=True,
            start_time=base + timedelta(hours=2),
            end_time=base + timedelta(hours=5),
            capacity=2,
            created_by=self.org_user,
        )
        self.shift_adjacent = Shift.objects.create(
            event=self.event,
            zone=self.zone,
            title="Back-to-Back Support",
            required_role=ShiftRoleType.GENERAL_SUPPORT,
            requires_role_approval=True,
            start_time=base + timedelta(hours=3),
            end_time=base + timedelta(hours=6),
            capacity=2,
            created_by=self.org_user,
        )
        self.shift_first_aid = Shift.objects.create(
            event=self.event,
            zone=self.zone,
            title="First Aid Post",
            required_role=ShiftRoleType.FIRST_AID,
            requires_role_approval=True,
            start_time=base + timedelta(hours=6),
            end_time=base + timedelta(hours=8),
            capacity=1,
            created_by=self.org_user,
        )

    def test_unapproved_role_rejected_and_logged_then_allowed_after_approval(self):
        with self.assertRaises(ServiceError) as ctx:
            create_signup(self.v1, shift_code=self.shift_first_aid.code)
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertEqual(ctx.exception.error_code, "UNAPPROVED_ROLE")

        rejected = AuditLog.objects.filter(
            action="SIGNUP_REJECTED_UNAPPROVED_ROLE",
            result=AuditLog.Result.REJECTED,
        )
        self.assertTrue(rejected.exists())

        with self.assertRaises(ServiceError) as ctx2:
            create_signup(self.v2, shift_code=self.shift_morning.code)
        self.assertEqual(ctx2.exception.error_code, "UNAPPROVED_ROLE")

        update_volunteer_roles(
            self.org,
            self.v1.volunteer_code,
            is_role_approved=True,
            approved_roles=[ShiftRoleType.GENERAL_SUPPORT, ShiftRoleType.REGISTRATION, ShiftRoleType.FIRST_AID],
        )
        self.v1.refresh_from_db()
        status_code, res = create_signup(self.v1, shift_code=self.shift_first_aid.code)
        self.assertEqual(status_code, 201)
        self.assertEqual(res["signup"]["status"], Signup.Status.CONFIRMED)

    def test_overlap_blocked_while_back_to_back_adjacent_shift_allowed(self):
        create_signup(self.v1, shift_code=self.shift_morning.code)

        with self.assertRaises(ServiceError) as ctx:
            create_signup(self.v1, shift_code=self.shift_overlap.code)
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(ctx.exception.error_code, "CONFLICT_OVERLAP")
        self.assertTrue(
            AuditLog.objects.filter(action="SIGNUP_REJECTED_OVERLAP", result=AuditLog.Result.REJECTED).exists()
        )

        status_code, _ = create_signup(self.v1, shift_code=self.shift_adjacent.code)
        self.assertEqual(status_code, 201)

    def test_duplicate_signup_blocked_and_withdrawal_frees_seat_for_resignup(self):
        _, res = create_signup(self.v1, shift_code=self.shift_morning.code)
        signup_code = res["signup"]["code"]

        with self.assertRaises(ServiceError) as ctx:
            create_signup(self.v1, shift_code=self.shift_morning.code)
        self.assertEqual(ctx.exception.error_code, "CONFLICT_DUPLICATE")

        w_status, w_res = withdraw_signup(self.v1, signup_code)
        self.assertEqual(w_status, 200)
        self.assertEqual(w_res["shift"]["vacancies"], 3)

        re_status, _ = create_signup(self.v1, shift_code=self.shift_morning.code)
        self.assertEqual(re_status, 201)

    def test_mid_session_capacity_change_preserves_audit_and_blocks_unsafe_reduction(self):
        create_signup(self.v1, shift_code=self.shift_morning.code)
        update_volunteer_roles(
            self.org,
            self.v2.volunteer_code,
            is_role_approved=True,
            approved_roles=[ShiftRoleType.REGISTRATION],
        )
        self.v2.refresh_from_db()
        create_signup(self.v2, shift_code=self.shift_morning.code)
        self.shift_morning.refresh_from_db()

        # Reducing capacity from 3 to 1 while 2 are confirmed must be rejected safely
        with self.assertRaises(ServiceError) as ctx:
            update_shift(
                self.org,
                self.shift_morning.code,
                capacity=1,
                expected_version=self.shift_morning.version,
            )
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(ctx.exception.error_code, "CAPACITY_BELOW_CONFIRMED")

        # Reducing capacity from 3 to 2 (equal to confirmed) succeeds, keeps audit logs, emits announcement
        status_code, upd = update_shift(
            self.org,
            self.shift_morning.code,
            capacity=2,
            expected_version=self.shift_morning.version,
        )
        self.assertEqual(status_code, 200)
        self.assertEqual(upd["shift"]["vacancies"], 0)
        self.assertTrue(
            AuditLog.objects.filter(action="CAPACITY_UPDATED", target_id=self.shift_morning.code).exists()
        )
        self.assertTrue(Announcement.objects.filter(shift=self.shift_morning).exists())

    def test_reschedule_causing_volunteer_overlap_rejected(self):
        create_signup(self.v1, shift_code=self.shift_morning.code)
        create_signup(self.v1, shift_code=self.shift_adjacent.code)
        self.shift_adjacent.refresh_from_db()

        with self.assertRaises(ServiceError) as ctx:
            update_shift(
                self.org,
                self.shift_adjacent.code,
                start_time=self.shift_morning.start_time + timedelta(hours=1),
                end_time=self.shift_morning.end_time + timedelta(hours=2),
                expected_version=self.shift_adjacent.version,
            )
        self.assertEqual(ctx.exception.error_code, "TIME_CHANGE_CONFLICT")

    def test_optimistic_version_lock_and_idempotency_replay(self):
        stale_version = self.shift_morning.version
        update_shift(self.org, self.shift_morning.code, capacity=5, expected_version=stale_version)

        with self.assertRaises(ServiceError) as ctx:
            update_shift(self.org, self.shift_morning.code, capacity=6, expected_version=stale_version)
        self.assertEqual(ctx.exception.error_code, "CONFLICT_STALE_VERSION")

        code1, res1 = create_signup(
            self.v1,
            shift_code=self.shift_morning.code,
            idempotency_key="retry-key-001",
        )
        code2, res2 = create_signup(
            self.v1,
            shift_code=self.shift_morning.code,
            idempotency_key="retry-key-001",
        )
        self.assertEqual(code1, 201)
        self.assertEqual(code2, 201)
        self.assertTrue(res2.get("idempotent_replay"))
        self.assertEqual(res1["signup"]["code"], res2["signup"]["code"])
        self.assertEqual(Signup.objects.filter(shift=self.shift_morning, volunteer=self.v1).count(), 1)

        with self.assertRaises(ServiceError) as ctx2:
            create_signup(
                self.v1,
                shift_code=self.shift_morning.code,
                note="changed payload",
                idempotency_key="retry-key-001",
            )
        self.assertEqual(ctx2.exception.error_code, "IDEMPOTENCY_CONFLICT")

    def test_pending_approval_last_seat_race_for_two_approvals(self):
        self.shift_first_aid.requires_signup_approval = True
        self.shift_first_aid.save()

        update_volunteer_roles(
            self.org,
            self.v1.volunteer_code,
            is_role_approved=True,
            approved_roles=[ShiftRoleType.FIRST_AID],
        )
        update_volunteer_roles(
            self.org,
            self.v2.volunteer_code,
            is_role_approved=True,
            approved_roles=[ShiftRoleType.FIRST_AID],
        )
        self.v1.refresh_from_db()
        self.v2.refresh_from_db()

        _, r1 = create_signup(self.v1, shift_code=self.shift_first_aid.code)
        _, r2 = create_signup(self.v2, shift_code=self.shift_first_aid.code)

        s_code_1, _ = review_signup(self.org, r1["signup"]["code"], decision="approve")
        self.assertEqual(s_code_1, 200)

        with self.assertRaises(ServiceError) as ctx:
            review_signup(self.org, r2["signup"]["code"], decision="approve")
        self.assertEqual(ctx.exception.error_code, "CONFLICT_CAPACITY")


class ConcurrentLastSeatTransactionTests(TransactionTestCase):
    def test_simultaneous_last_seat_signup_allows_exactly_one_winner(self):
        org_user = User.objects.create_user(username="conc_org", password="StrongPassword!1")
        Volunteer.objects.create(
            user=org_user,
            display_name="Conc Org",
            role=PortalRole.ORGANIZER,
            is_role_approved=True,
            approved_roles=list(ShiftRoleType.values),
        )
        zone = Zone.objects.create(name="Gate Alpha")
        event = Event.objects.create(
            title="Concurrent Event",
            event_date=date(2026, 12, 24),
            created_by=org_user,
        )
        base = timezone.now() + timedelta(days=1)
        shift = Shift.objects.create(
            event=event,
            zone=zone,
            title="Single Last Seat",
            required_role=ShiftRoleType.GENERAL_SUPPORT,
            requires_role_approval=True,
            start_time=base,
            end_time=base + timedelta(hours=2),
            capacity=1,
            created_by=org_user,
        )

        vols = []
        for idx in range(4):
            u = User.objects.create_user(username=f"racer_{idx}", password="StrongPassword!1")
            v = Volunteer.objects.create(
                user=u,
                display_name=f"Racer {idx}",
                role=PortalRole.VOLUNTEER,
                is_role_approved=True,
                approved_roles=[ShiftRoleType.GENERAL_SUPPORT],
            )
            vols.append(v)

        barrier = threading.Barrier(len(vols))
        outcomes = []

        def worker(vol_id: int):
            try:
                connections.close_all()
                vol = Volunteer.objects.get(id=vol_id)
                barrier.wait(timeout=5)
                status_code, _ = create_signup(vol, shift_code=shift.code)
                return ("ok", status_code)
            except ServiceError as err:
                return ("err", err.error_code)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(vols)) as pool:
            outcomes = list(pool.map(worker, [v.id for v in vols]))

        successes = [o for o in outcomes if o == ("ok", 201)]
        capacity_rejections = [o for o in outcomes if o == ("err", "CONFLICT_CAPACITY")]
        self.assertEqual(len(successes), 1, f"Unexpected outcomes: {outcomes}")
        self.assertEqual(len(capacity_rejections), len(vols) - 1, f"Unexpected outcomes: {outcomes}")
        self.assertEqual(Signup.objects.filter(shift=shift, status=Signup.Status.CONFIRMED).count(), 1)

