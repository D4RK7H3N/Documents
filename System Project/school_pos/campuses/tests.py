"""Campus scoping tests (step 3)."""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from campuses.models import Campus, CampusLevel
from campuses.permissions import allowed_campus_ids, scope_queryset
from staff.models import StaffProfile
from students.models import Student
from tracks.models import Section


class CampusScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.campus_a = Campus.objects.create(name="Campus A", code="A", address="A St.")
        cls.campus_b = Campus.objects.create(name="Campus B", code="B", address="B St.")
        for campus, level in ((cls.campus_a, "SHS"), (cls.campus_b, "SHS")):
            CampusLevel.objects.create(campus=campus, level=level)

        cls.superuser = User.objects.create_superuser(
            username="scope-super", email="super@example.test", password="pw"
        )
        cls.user_a = User.objects.create_user(
            username="scope-a", email="a@example.test", password="pw", is_staff=True
        )
        cls.profile_a, _ = StaffProfile.objects.get_or_create(user=cls.user_a)
        cls.profile_a.campuses.add(cls.campus_a)

        cls.user_no_profile = User.objects.create_user(
            username="scope-none", email="none@example.test", password="pw", is_staff=True
        )
        StaffProfile.objects.filter(user=cls.user_no_profile).delete()

        cls.user_all = User.objects.create_user(
            username="scope-all", email="all@example.test", password="pw", is_staff=True
        )
        profile_all, _ = StaffProfile.objects.get_or_create(user=cls.user_all)
        profile_all.all_campuses = True
        profile_all.save(update_fields=["all_campuses"])

        cls.student_a = Student.objects.create(
            lrn="100000000001", first_name="Ana", last_name="Alpha",
            level_type="SHS", shs_grade="11", campus=cls.campus_a,
        )
        cls.student_b = Student.objects.create(
            lrn="100000000002", first_name="Ben", last_name="Bravo",
            level_type="SHS", shs_grade="11", campus=cls.campus_b,
        )
        Section.objects.create(
            name="SECTION-A", level_type="SHS", grade_year="Grade 11", campus=cls.campus_a
        )
        Section.objects.create(
            name="SECTION-B", level_type="SHS", grade_year="Grade 11", campus=cls.campus_b
        )

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_allowed_campus_ids(self):
        self.assertEqual(allowed_campus_ids(self.user_a), {self.campus_a.pk})
        self.assertEqual(allowed_campus_ids(self.user_no_profile), set())
        every_campus = set(Campus.objects.values_list("id", flat=True))
        self.assertEqual(allowed_campus_ids(self.superuser), every_campus)
        self.assertEqual(allowed_campus_ids(self.user_all), every_campus)

    def test_missing_profile_denies(self):
        response = self.client_for(self.user_no_profile).get("/api/students/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data.get("results", response.data), [])

    def test_scoped_user_sees_only_own_campus(self):
        response = self.client_for(self.user_a).get("/api/students/")
        self.assertEqual(response.status_code, 200)
        rows = response.data.get("results", response.data)
        self.assertEqual([r["id"] for r in rows], [self.student_a.pk])

    def test_scoped_user_cannot_read_other_campus_detail(self):
        response = self.client_for(self.user_a).get(
            "/api/students/%s/" % self.student_b.pk
        )
        self.assertEqual(response.status_code, 404)

    def test_scoped_user_sees_only_own_sections(self):
        response = self.client_for(self.user_a).get("/api/sections/")
        self.assertEqual(response.status_code, 200)
        rows = response.data.get("results", response.data)
        self.assertEqual([r["name"] for r in rows], ["SECTION-A"])

    def test_admin_sees_both_campuses(self):
        response = self.client_for(self.superuser).get("/api/students/")
        rows = response.data.get("results", response.data)
        self.assertCountEqual(
            [r["id"] for r in rows], [self.student_a.pk, self.student_b.pk]
        )

    def test_scope_queryset_ignores_models_without_campus(self):
        users = scope_queryset(User.objects.all(), self.user_a)
        self.assertEqual(users.count(), User.objects.count())
