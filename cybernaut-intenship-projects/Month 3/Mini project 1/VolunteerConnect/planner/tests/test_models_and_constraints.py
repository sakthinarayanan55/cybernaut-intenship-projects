"""Tests for database schema, predictable codes, and relational constraints."""
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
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


class ModelConstraintTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="coord1", password="StrongPassword!1")
        self.coord = Volunteer.objects.create(
            user=self.user,
            display_name="Coordinator One",
            role=PortalRole.ORGANIZER,
            is_role_approved=True,
            approved_roles=[ShiftRoleType.GENERAL_SUPPORT],
        )
        self.vol_user = User.objects.create_user(username="vol1", password="StrongPassword!1")
        self.vol = Volunteer.objects.create(
            user=self.vol_user,
            display_name="Volunteer One",
            role=PortalRole.VOLUNTEER,
            is_role_approved=True,
            approved_roles=[ShiftRoleType.GENERAL_SUPPORT],
        )
        self.zone = Zone.objects.create(name="South Pavilion")
        self.event = Event.objects.create(
            title="Annual Care Camp",
            event_date=date(2026, 12, 20),
            created_by=self.user,
        )

    def test_predictable_ids_generated_sequentially(self):
        self.assertEqual(self.zone.code, "Z-01")
        self.assertEqual(self.coord.volunteer_code, "VOL-001")
        self.assertEqual(self.vol.volunteer_code, "VOL-002")
        self.assertEqual(self.event.code, "EVT-001")

        now = timezone.now()
        shift = Shift.objects.create(
            event=self.event,
            zone=self.zone,
            title="Desk Support",
            start_time=now + timedelta(hours=2),
            end_time=now + timedelta(hours=5),
            capacity=2,
            created_by=self.user,
        )
        self.assertEqual(shift.code, "SHF-001")

        signup = Signup.objects.create(shift=shift, volunteer=self.vol, status=Signup.Status.CONFIRMED)
        self.assertEqual(signup.code, "SIG-0001")

        att = Attendance.objects.create(signup=signup, status=Attendance.Status.SCHEDULED)
        self.assertEqual(att.code, "ATT-0001")

        ann = Announcement.objects.create(title="Notice", message="Update", created_by=self.user)
        self.assertEqual(ann.code, "ANN-0001")

        aud = AuditLog.objects.create(
            actor=self.user,
            actor_username=self.user.username,
            actor_role=PortalRole.ORGANIZER,
            action="TEST",
            target_type="Shift",
            target_id=shift.code,
            result=AuditLog.Result.ACCEPTED,
        )
        self.assertEqual(aud.code, "AUD-00001")

    def test_shift_check_constraints_enforced_at_database_level(self):
        now = timezone.now()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Shift.objects.create(
                    event=self.event,
                    zone=self.zone,
                    title="Invalid Window",
                    start_time=now + timedelta(hours=4),
                    end_time=now + timedelta(hours=2),
                    capacity=2,
                    created_by=self.user,
                )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Shift.objects.create(
                    event=self.event,
                    zone=self.zone,
                    title="Zero Capacity",
                    start_time=now + timedelta(hours=2),
                    end_time=now + timedelta(hours=4),
                    capacity=0,
                    created_by=self.user,
                )

    def test_partial_unique_signup_allows_resignup_after_withdrawal_only(self):
        now = timezone.now()
        shift = Shift.objects.create(
            event=self.event,
            zone=self.zone,
            title="Morning Slot",
            start_time=now + timedelta(hours=1),
            end_time=now + timedelta(hours=4),
            capacity=3,
            created_by=self.user,
        )
        s1 = Signup.objects.create(shift=shift, volunteer=self.vol, status=Signup.Status.CONFIRMED)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Signup.objects.create(shift=shift, volunteer=self.vol, status=Signup.Status.PENDING)

        s1.status = Signup.Status.WITHDRAWN
        s1.save()

        s2 = Signup.objects.create(shift=shift, volunteer=self.vol, status=Signup.Status.CONFIRMED)
        self.assertNotEqual(s1.code, s2.code)
        self.assertEqual(Signup.objects.filter(shift=shift, volunteer=self.vol).count(), 2)

