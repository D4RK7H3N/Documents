# Multi-Campus Support (SMS-2 Backend) — Design

Date: 2026-11-25
Status: Approved (schema/migration plan and enforcement design approved in session)
Branch: `feature/multi-campus`
Safety: database dumped before any change to `/tmp/opencode/sms-db-20261125-174102.dump`
(1.8 MB, 435 catalog entries, verified with `pg_restore -l`).

## Goal

Make the Django backend campus-aware without breaking existing single-campus
behaviour. No school name, "Main" or "Amparo" is hardcoded anywhere — campus
identity is data. Existing fields are never renamed or deleted; every field
below is additive.

## Decisions from the user

1. There is no `Enrollment` model (`Student` *is* the enrollment record) and no
   `Program` model (programmes are `Course`; strands belong to `Track`). Add
   `campus` to `Student`, and add `level` to `Strand` and `Course`; do not
   create duplicate Enrollment/Program tables.
2. New level codes are `COLLEGE` / `TESDA` / `SHS`, mapped from the existing
   `COL` / `BUN` / `SHS` codes (`BUN` ⇄ `TESDA`).
3. After backfill, campus is **required only on core records**: `Student`,
   `Section`, and money-bearing rows. Supporting rows stay nullable.
4. An authenticated user with no campuses sees **nothing** (deny by default).
   Superusers see all campuses. Existing staff are assigned to the default
   campus by data migration, so rollout does not change their access.

## New app and models (`campuses`)

- **Campus** — `name`, `code` (unique), `address`, `is_active`.
- **CampusLevel** — `campus` FK (CASCADE), `level` choices
  `COLLEGE`/`TESDA`/`SHS`, `can_enroll` Boolean, `can_collect_payments`
  Boolean, `unique_together = (campus, level)`.
- Add `"campuses"` to `INSTALLED_APPS`.

The one default campus is created by data migration: `name` from
`SchoolConfiguration.school_short_name or school_name or "Default Campus"`,
`code = "DEFAULT"`, `is_active = True`. Its three `CampusLevel` rows are created
with **both permissions True**, so no existing flow starts rejecting after the
migration.

## Additive fields

| App / model | Field | Null after backfill |
|---|---|---|
| `students.Student` | `campus` FK | no |
| `tracks.Section` | `campus` FK | no |
| `tracks.Strand` | `level` (COLLEGE/TESDA/SHS) | no |
| `tracks.Course` | `level` (COLLEGE/TESDA/SHS) | no |
| `staff.StaffProfile` | `campuses` M2M, `all_campuses` Boolean | — |
| `sales.Sale`, `sales.Disbursement`, `sales.DailyCashReport` | `campus` FK | no |
| `payments.Payment` | `campus` FK | no |
| `tuition.TuitionPayment` | `campus` FK | no |
| `assessment.AssessmentPayment` | `campus` FK | no |
| `tours.TourPayment` | `campus` FK | no |
| `graduation.GraduationPayment` | `campus` FK | no |
| `dorm.DormPayment` | `campus` FK | no |
| `sales.Terminal`, `dorm.DormBuilding`, `dorm.DormRoom`, `dorm.DormAssignment`, `payments.StudentCharge`, `assessment.StudentAssessment`, `tours.EducationalTour`, `tours.TourEnrollment`, `graduation.GraduationEvent`, `graduation.StudentGraduation` | `campus` FK | yes |

Constraint changes:

- `Section.unique_together` → `(campus, name, level_type, grade_year)` so two
  campuses can reuse section names.
- `DailyCashReport.unique_together` → `(campus, prepared_by, date)` for the
  same reason.

`TuitionFeeStructure.level_type` remains unique for now; per-campus fee
structures are deferred (out of scope).

## Migration plan (exact order, one transaction each)

1. `campuses/0001_initial` — Campus, CampusLevel.
2. `campuses/0002_default_campus` — `RunPython` creates the default campus and
   its three fully-permitted CampusLevel rows; reverse deletes them.
3. `staff/0003_staffprofile_campuses_all_campuses`, `students/0015_student_campus`,
   `tracks/0007_campus_and_level` — AddField(nullable) → `RunPython` backfill
   (campus = default; Strand.level from `track.level_type`; Course.level from
   `course.level_type`, with COL→COLLEGE and BUN→TESDA; staff to default campus,
   superusers `all_campuses=True`) → AlterField(null=False) for Student/Section
   and the two `level` fields. `SeparateDatabaseAndState` is not needed: all
   changes are ordinary Django fields.
4. `sales/0009`, `payments/0007`, `tuition/0011`, `assessment/0003`, `tours/0006`,
   `graduation/0005`, `dorm/0003` — AddField(nullable) → backfill to default →
   AlterField(null=False) on the required money rows; nullable rows just get
   the backfill. Constraint changes above are included in the same migrations.

Every `RunPython` has a `reverse_code`. `manage.py migrate` is run only after
the operator approves this exact plan; `manage.py check` and `makemigrations
--check --dry-run` run first.

## Queryset scoping (step 2)

`campuses/permissions.py`:

- `allowed_campus_ids(user)` — superuser → all campuses; `all_campuses` → all;
  otherwise the ids of `user.staffprofile.campuses`. Empty means no access.
- `CampusScopedMixin.get_queryset()` filters `campus_id__in=allowed_campus_ids`.
- A scoped user requesting another campus's detail gets 404, not 403, so
  campus ids cannot be enumerated.
- Applied to students, sections, strands/courses, every payment list, sales,
  dorm, tours, graduation, disbursements/cash reports and revenue.

## Business rules (step 3)

Enforced in model `clean()` **and** serializer `validate()` (never UI only):

- **Enrollment:** resolve the student's level (`level_type` → COLLEGE/TESDA/SHS)
  and the target campus; reject when its `CampusLevel.can_enroll` is False with
  a message naming campus and level.
- **Payment:** resolve campus from request `campus`, else `terminal.campus`, else
  the user's single campus; ambiguous or missing → clear 400. Reject when
  `CampusLevel.can_collect_payments` is False for the **student's** level —
  e.g. a college payment at a campus without COLLEGE payment permission fails.
- **Section/program listings** for a campus are filtered to the levels that
  campus allows.

## Reports (step 4)

`Dashboard`/`Revenue` endpoints accept optional `?campus=<id|code>`. Without it,
admins (superuser / `all_campuses`) see combined totals; scoped users see only
their campuses. Revenue returns a campus breakdown and a level breakdown.

## Frontend (step 5)

Header campus selector for users with multiple campuses — selection is sent as
the `campus` query param/field. Printed receipts show `Campus.name` and
`Campus.address` from the resolved campus, falling back to `SchoolConfiguration`
for single-campus installs.

## Tests (step 6)

Django `TestCase`/`APIClient` tests under `campuses/tests.py` (or top-level
scripts matching the existing pattern): one per business rule, plus a scoped
user cannot list or retrieve another campus's student/payment. Run with
`school_pos/.venv/bin/python manage.py test`.

## Execution gates

1. **Step 1 now:** models + migrations only; show the plan above, run
   `manage.py check`, apply migrations, then **stop and ask**.
2. Step 2: scoping mixin + permission class.
3. Step 3: business rules in `clean()`/serializers.
4. Step 4: reports + breakdowns.
5. Step 5: frontend selector + receipt header.
6. Step 6: tests and full verification.

Do not start a later step without explicit approval.

## Out of scope

- Per-campus `SchoolConfiguration` / branding tables (the singleton stays).
- Per-campus `TuitionFeeStructure` (its `level_type` unique constraint stays).
- Product stock per campus (inventory is not part of this request).
- Re-enrollment history (separate planned feature).
