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


class CampusRuleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.main = Campus.objects.get_or_create(
            code="DEFAULT", defaults={"name": "Main", "address": "Main St."}
        )[0]
        cls.main.name = "Main"
        cls.main.save(update_fields=["name"])
        CampusLevel.objects.filter(campus=cls.main).delete()
        for level in ("COLLEGE", "TESDA"):
            CampusLevel.objects.create(
                campus=cls.main, level=level,
                can_enroll=True, can_collect_payments=True,
            )
        cls.amparo = Campus.objects.get_or_create(
            code="AMPARO", defaults={"name": "Amparo", "address": "Amparo St."}
        )[0]
        CampusLevel.objects.create(
            campus=cls.amparo, level="SHS",
            can_enroll=True, can_collect_payments=True,
        )

        cls.superuser = User.objects.create_superuser(
            username="rule-super", email="rules@example.test", password="pw"
        )
        cls.staff_both = User.objects.create_user(
            username="rule-both", email="both@example.test", password="pw", is_staff=True
        )
        profile, _ = StaffProfile.objects.get_or_create(user=cls.staff_both)
        profile.campuses.add(cls.main, cls.amparo)

        cls.shs_student = Student.objects.create(
            lrn="200000000001", first_name="SHS", last_name="Learner",
            level_type="SHS", shs_grade="11", campus=cls.amparo,
        )
        cls.tesda_student = Student.objects.create(
            lrn="200000000002", first_name="TESDA", last_name="Learner",
            level_type="BUN", college_year="1", campus=cls.main,
        )
        Section.objects.create(
            name="SHS-RULE", level_type="SHS", grade_year="Grade 11", campus=cls.amparo
        )
        Section.objects.create(
            name="TESDA-RULE", level_type="BUN", grade_year="1st Year", campus=cls.main
        )

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_enrollment_rule(self):
        from campuses.rules import require_enrollment
        from django.core.exceptions import ValidationError
        require_enrollment(self.main, "TESDA")
        with self.assertRaises(ValidationError):
            require_enrollment(self.main, "SHS")

    def test_payment_rule(self):
        from campuses.rules import require_payment
        from django.core.exceptions import ValidationError
        require_payment(self.amparo, self.shs_student)
        with self.assertRaises(ValidationError):
            require_payment(self.main, self.shs_student)

    def test_model_clean_enforces_enrollment(self):
        from django.core.exceptions import ValidationError
        self.shs_student.campus = self.main
        with self.assertRaises(ValidationError):
            self.shs_student.clean()

    def test_api_rejects_shs_enrollment_at_main(self):
        response = self.client_for(self.superuser).post("/api/students/", {
            "lrn": "200000000009", "first_name": "Bad", "last_name": "Enroll",
            "level_type": "SHS", "campus": self.main.pk,
        }, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("campus", str(response.data))

    def test_api_rejects_shs_payment_at_main(self):
        response = self.client_for(self.superuser).post("/api/tuition-payments/", {
            "student_id": self.shs_student.pk, "amount": "1000",
            "amount_paid": "1000", "payment_method": "Cash",
            "campus": self.main.pk,
        }, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("campus", str(response.data))

    def test_programs_filtered_by_campus_levels(self):
        client = self.client_for(self.staff_both)
        amparo = client.get("/api/sections/?campus=AMPARO").data
        main = client.get("/api/sections/?campus=DEFAULT").data
        self.assertEqual(
            [r["name"] for r in amparo.get("results", amparo)], ["SHS-RULE"]
        )
        self.assertEqual(
            [r["name"] for r in main.get("results", main)], ["TESDA-RULE"]
        )


class CampusReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from tuition.models import TuitionPayment

        cls.main = Campus.objects.get_or_create(
            code="DEFAULT", defaults={"name": "Main", "address": "Main St."}
        )[0]
        cls.amparo = Campus.objects.get_or_create(
            code="AMPARO", defaults={"name": "Amparo", "address": "Amparo St."}
        )[0]
        cls.superuser = User.objects.create_superuser(
            username="report-super", email="report@example.test", password="pw"
        )
        cls.staff_main = User.objects.create_user(
            username="report-main", email="main@example.test", password="pw", is_staff=True
        )
        profile, _ = StaffProfile.objects.get_or_create(user=cls.staff_main)
        profile.campuses.add(cls.main)

        cls.tesda_student = Student.objects.create(
            lrn="300000000001", first_name="Main", last_name="Learner",
            level_type="BUN", college_year="1", campus=cls.main,
        )
        cls.shs_student = Student.objects.create(
            lrn="300000000002", first_name="Amparo", last_name="Learner",
            level_type="SHS", shs_grade="11", campus=cls.amparo,
        )
        TuitionPayment.objects.create(
            student=cls.tesda_student, amount="1000", method="Cash",
            reference_number="CAMP-TEST-1",
            payment_date="2026-11-01", campus=cls.main,
        )
        TuitionPayment.objects.create(
            student=cls.shs_student, amount="2000", method="Cash",
            reference_number="CAMP-TEST-2",
            payment_date="2026-11-01", campus=cls.amparo,
        )

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_admin_sees_combined_revenue_with_breakdowns(self):
        data = self.client_for(self.superuser).get("/api/revenue/").data
        self.assertEqual(data["totals"]["total_revenue"], 3000.0)
        by_campus = {x["code"]: x["total"] for x in data["by_campus"]}
        self.assertEqual(by_campus.get("DEFAULT"), 1000.0)
        self.assertEqual(by_campus.get("AMPARO"), 2000.0)
        by_level = {x["level"]: x["total"] for x in data["by_level"]}
        self.assertEqual(by_level.get("TESDA"), 1000.0)
        self.assertEqual(by_level.get("SHS"), 2000.0)

    def test_admin_campus_param_narrows_revenue(self):
        data = self.client_for(self.superuser).get(
            "/api/revenue/?campus=AMPARO"
        ).data
        self.assertEqual(data["totals"]["total_revenue"], 2000.0)
        self.assertEqual([x["code"] for x in data["by_campus"]], ["AMPARO"])

    def test_scoped_user_sees_only_own_campus_revenue(self):
        client = self.client_for(self.staff_main)
        data = client.get("/api/revenue/").data
        self.assertEqual(data["totals"]["total_revenue"], 1000.0)
        data = client.get("/api/revenue/?campus=AMPARO").data
        self.assertEqual(data["totals"]["total_revenue"], 0)
        self.assertEqual(data["revenue"], [])

    def test_dashboard_statistics_scoped(self):
        client = self.client_for(self.staff_main)
        data = client.get("/api/students/statistics/").data
        self.assertEqual(data["total_students"], 1)
        data = self.client_for(self.superuser).get("/api/students/statistics/").data
        self.assertEqual(data["total_students"], 2)


class CampusEndpointTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.main, _ = Campus.objects.get_or_create(
            code="DEFAULT", defaults={"name": "Main", "address": "Main St."}
        )
        cls.amparo, _ = Campus.objects.get_or_create(
            code="AMPARO", defaults={"name": "Amparo", "address": "Amparo St."}
        )
        CampusLevel.objects.get_or_create(
            campus=cls.main, level="TESDA", defaults={"can_enroll": True}
        )
        CampusLevel.objects.get_or_create(
            campus=cls.amparo, level="SHS", defaults={"can_enroll": True}
        )
        cls.superuser = User.objects.create_superuser(
            username="campus-super", email="cs@example.test", password="pw"
        )
        cls.staff_main = User.objects.create_user(
            username="campus-main", email="cm@example.test", password="pw", is_staff=True
        )
        profile, _ = StaffProfile.objects.get_or_create(user=cls.staff_main)
        profile.campuses.add(cls.main)

    def test_campus_list_is_scoped(self):
        client = APIClient(); client.force_authenticate(user=self.superuser)
        super_data = client.get("/api/campuses/").data
        super_data = super_data.get("results", super_data)
        super_codes = {r["code"] for r in super_data}
        self.assertIn("DEFAULT", super_codes)
        self.assertIn("AMPARO", super_codes)
        client = APIClient(); client.force_authenticate(user=self.staff_main)
        data = client.get("/api/campuses/").data
        rows = data.get("results", data)
        self.assertEqual([r["code"] for r in rows], ["DEFAULT"])
        self.assertIn("TESDA", [level["level"] for level in rows[0]["levels"]])
