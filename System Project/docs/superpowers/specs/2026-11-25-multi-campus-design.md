# Multi-Campus Support (SMS-2 Backend) — Design

Date: 2026-11-25 (revised after operator review)
Status: Approved design; revision pending final review
Branch: `feature/multi-campus`
Safety: database dumped before any change to
`school_pos/backups/sms-db-20261125-174102.dump` (1.8 MB, 435 catalog entries,
SHA-256 `e4ed60abcd02523494c9941b95d70625019e79ee2de94d537a6ddb7a89f38820`).
The dump was moved out of `/tmp` and its directory is git-ignored.

## Goal

Make the Django backend campus-aware without breaking existing single-campus
behaviour. No school name, "Main" or "Amparo" is hardcoded in Python — campus
identity is data/config. Existing fields are never renamed or deleted; every
field below is additive.

## Decisions from the operator

1. No `Enrollment` model exists (`Student` *is* the enrollment record) and no
   `Program` model exists (programmes are `Course`; strands belong to `Track`).
   Add `campus` to `Student`, add `level` to `Strand` and `Course`; no duplicate
   Enrollment/Program tables.
2. Level codes are `COLLEGE` / `TESDA` / `SHS`, mapped from existing
   `COL` / `BUN` / `SHS`. **Confirmed:** BUN is the 2-year TESDA-accredited
   bundled programme, so BUN → TESDA is correct.
3. Campus is required only on core records: `Student`, `Section`, and
   money-bearing rows. Supporting rows stay nullable.
4. An authenticated user with no campuses sees **nothing** (deny by default).
   Superusers see all campuses. Existing staff are assigned to the default
   campus by data migration, so rollout does not change their access.
5. **SHS payments are collected at Amparo only** — Main gets COLLEGE and TESDA
   level permissions; Amparo gets SHS. `can_collect_payments` must reflect this.
6. USAT's real campus layout is applied by a **generic management command that
   reads a JSON config file** — no names or addresses in Python code.

## New app and models (`campuses`)

- **Campus** — `name`, `code` (unique), `address`, `is_active`.
- **CampusLevel** — `campus` FK (CASCADE), `level` choices
  `COLLEGE`/`TESDA`/`SHS`, `can_enroll`, `can_collect_payments`,
  `unique_together = (campus, level)`.
- Add `"campuses"` to `INSTALLED_APPS`.

The one default campus is created by data migration: `name` from
`SchoolConfiguration.school_short_name or school_name or "Default Campus"`,
`code = "DEFAULT"`, `is_active = True`, `address` from the configuration's
address lines. Its three `CampusLevel` rows start with **both permissions
True** so nothing is rejected at rollout. The later configuration command
tightens them to USAT's real practice.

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
- `DailyCashReport.unique_together` → `(campus, prepared_by, date)`.

`TuitionFeeStructure.level_type` stays unique (fine for USAT; noted as a
limitation for schools wanting per-campus fees).

## Migration plan — three migrations per app (revised)

PostgreSQL can reject `ALTER TABLE` in the same transaction that updated rows
(pending trigger events). Therefore **never** combine AddField + backfill +
AlterField in one migration. For each app:

1. `..._add_campus_nullable` — AddField(null=True) only.
2. `..._backfill_campus` — `RunPython` only (assign default campus, derive
   levels, create missing `StaffProfile` rows for the 3 unprofiled staff users,
   assign staff to the default campus, flag superusers `all_campuses=True`).
3. `..._require_campus` — AlterField(null=False) and AlterUniqueTogether only.

Order:

1. `campuses/0001_initial` — Campus, CampusLevel.
2. `campuses/0002_default_campus` — `RunPython` creates the default campus and
   its three fully-permitted CampusLevel rows; reverse deletes them.
3. `staff/0003–0005`, `students/0015–0017`, `tracks/0007–0009` — the three-phase
   sequence; Strand.level from `track.level_type`, Course.level from
   `course.level_type` (COL→COLLEGE, BUN→TESDA).
4. `sales/0009–0011`, `payments/0007–0009`, `tuition/0011–0013`,
   `assessment/0003–0005`, `tours/0006–0008`, `graduation/0005–0007`,
   `dorm/0003–0005` — three-phase for the money rows.

Every `RunPython` has a `reverse_code`. Migrations are applied only after the
operator approves this plan.

## Rehearsal before touching production data (revised)

1. `createdb sms_campus_rehearsal`; restore the dump with `pg_restore` into it.
2. Run `manage.py migrate` there with a rehearsal settings override.
3. Check row counts per table before/after are identical and **zero null
   campuses** on required fields.
4. Run `manage.py migrate <app> <previous>` once to prove the reverse path,
   then re-apply forward.
5. Drop the scratch database. Only then migrate the live DB.

A post-migration script reports per-table row counts and null-campus counts for
the same check on the live database.

## Scoping / permissions (step 3, revised)

`campuses/permissions.py`:

- `allowed_campus_ids(user)` — superuser → all; `all_campuses` → all; otherwise
  the ids from `user.staff_profile.campuses`. **Use the real related name
  `staff_profile`** and catch `StaffProfile.DoesNotExist`/missing attribute →
  empty set. Non-staff users also get an empty set (no student/parent accounts
  exist today; all 8 users are staff, 3 without a profile, handled by migration).
- `CampusScopedMixin.get_queryset()` filters `campus_id__in=allowed_campus_ids`;
  a scoped user requesting another campus's detail gets 404.
- Applied to students, sections, strands/courses, all payment lists, sales,
  dorm, tours, graduation, disbursements/cash reports and revenue.

## Business rules (step 4)

In model `clean()` **and** serializer `validate()`:

- **Enrollment:** map student level to CampusLevel.level; reject when
  `can_enroll` is False, naming campus and level.
- **Payment:** resolve campus from request `campus`, else `terminal.campus`,
  else the user's single campus; ambiguous → clear 400. Reject when
  `can_collect_payments` is False for the student's level — e.g. an SHS payment
  at Main is rejected because Amparo is the SHS payment campus.
- **Sections/programs** for a campus are filtered to its allowed levels.

## Campus configuration command (step 2 — new)

`manage.py configure_campuses --config <file.json>` — generic, idempotent:

```json
{
  "campuses": [
    {"code": "DEFAULT", "name": "Main", "address": "",
     "levels": {"COLLEGE": [true, true], "TESDA": [true, true]}},
    {"code": "AMPARO", "name": "Amparo", "address": "",
     "levels": {"SHS": [true, true]}}
  ],
  "move": {"SHS": "AMPARO"}
}
```

`[can_enroll, can_collect_payments]`. Blank address inherits
`SchoolConfiguration`. The `move` map moves existing SHS students, sections and
strands to the target campus. No school name is in Python code; the JSON file
is operator-maintained data. Running the command twice is a no-op.

## Reports (step 5)

Dashboard/Revenue accept optional `?campus=<id|code>`. Admins get combined
totals without it; scoped users only their campuses. Revenue returns campus and
level breakdowns.

## Frontend (step 6)

Header campus selector for multi-campus users, sent as `campus` param/field.
Printed receipts show `Campus.name` and `Campus.address`, falling back to
`SchoolConfiguration` for single-campus installs.

## Tests (step 7)

`TestCase`/`APIClient` tests: one per business rule, plus a scoped user denied
another campus's list/detail. Run with `school_pos/.venv/bin/python manage.py test`.

## Execution gates

1. **Step 1 (now):** models + three-phase migrations; `manage.py check`;
   rehearsal on restored scratch DB; post-migration checks; then **stop, ask**.
2. Step 2: campus configuration command + USAT JSON setup.
3. Step 3: scoping mixin + permission class.
4. Step 4: business rules.
5. Step 5: reports + breakdowns.
6. Step 6: frontend selector + receipt header.
7. Step 7: tests and full verification.

Do not start a later step without explicit approval.
