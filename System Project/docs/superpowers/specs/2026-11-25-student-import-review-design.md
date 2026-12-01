# General Student Import with Editable Confirmation — Design

Date: 2026-11-25
Status: Approved (user approved all three design sections in session)

## Goal

Make the Excel/CSV student upload work for **any reasonable sheet layout**, not
just the school's older enrollment export, and let an operator **review and
correct the parsed data before it is written**. The upload must find the real
header row wherever it sits, match unfamiliar column headings, and place each
student in the right section and strand/course.

The immediate test case is `USAT/Grade 12 First Semester S.Y. 2026-2027.xlsx`:
9 class sheets plus `TOTAL TALLY`, school letterhead in rows 1–4, year/section/
strand in rows 5–7, headers at row 8, names as `Last, First Middle`, and two
name blocks side by side. The current importer assumes row 1 is the header and
reads only the first sheet, so it cannot read this file at all.

## Approved decisions

1. **General, not file-specific.** Auto-detect the header row and match
   arbitrary column names for any future layout; the Grade 12 workbook is a
   regression test, not a special case.
2. **All sheets.** Process every class sheet in a workbook, skipping obvious
   non-class sheets (e.g. `TOTAL TALLY`) with a reported reason.
3. **Broad auto-detection, reported.** No column-mapping UI. Return
   `detected_columns` / `headers_found` and issue badges so the operator can
   see exactly what was read.
4. **Sheet title is authoritative for placement.** Fuzzy-match an existing
   section from the sheet/title/file name; create or update one from the title
   when absent. Never overwrite a strand an admin set on their own section.
5. **Editable confirmation screen (two-step import).** Preview returns parsed
   rows with issues; the dialog lets the operator fix them, then commits.
6. **Per-sheet defaults + per-row fixes.** Set section/year/strand once per
   sheet; correct individual LRN/name/address/year cells on flagged rows.
7. **Keep the old `bulk_upload` fast path** for `frontend/import_usat.cjs`,
   `school_pos/test_import_placement.py` and the e2e fixture, sharing the same
   parsing/placement/commit helpers.

## Architecture

The file-reading and row-processing code currently lives inline in
`StudentViewSet.bulk_upload` (`school_pos/api/views.py`, ~2000–3025). Move it
into a focused module `school_pos/api/student_import.py` with clear units:

- `read_sheets(payload, filename) -> [Sheet]` — `.xlsx` (all worksheets),
  `.xls` (all worksheets, real date cells and integer de-floating), `.csv`
  (UTF-8-sig with cp1252 fallback). A `Sheet` has `name`, `rows`, and the
  parsing errors/warnings for that sheet.
- `detect_header_row(rows) -> (index, headers)` — scan the first ~15 rows;
  score each row by recognized header tokens; the highest score wins (earliest
  on a tie). Keep blank headings as column placeholders (`""`), so a blank
  cell never shifts the following columns; suffix repeated headings `__2`,
  `__3` for the student/guardian address and contact pairs.
- `build_header_map(headers) -> hmap` — normalized (letters/digits only)
  aliases plus substring matching, one column per field, first occurrence
  wins, guardian copies resolved after the student's copy. Extend the alias
  table: name (`name`, `name of students`, `pupil`, `learner`, `full name`,
  `last name`, `first name`, `surname`), lrn (`lrn`, `psa`, `learner
  reference`, `student id`, `student number`), section (`section`, `sec`,
  `block`, `class`, `homeroom`, `class/section`), strand/course (`strand`,
  `track`, `qualification`, `programme`, `course`, `specialization`), year
  (`year level`, `grade`, `grade level`, `g12`, `grade/year level`), dob
  (`birthdate`, `birthday`, `date of birth`), address, gender, school year,
  tuition, amount paid.
- `sheet_context(sheet, filename, hmap) -> defaults` — read the rows above the
  header and the sheet name for the year level (`G12`, `G-12`, `GRADE 12`),
  the section name and a title such as `SMAW NC I - GIDEON`. Resolve strand/
  course with the existing `_match_strand` / `_match_course` alias helpers
  (moved into the module). Place by fuzzy section match: uppercase, keep
  letters/digits only, drop grade prefixes (`G12`) and the strand part before
  `-`; the remaining class name matches an existing `Section`. If nothing
  matches, create/update the section from the title, filling strand/course
  only on a newly created section and on an existing one that has neither.
- `extract_records(sheet, hmap, defaults) -> [record]` — one preview row per
  student. Name values are parsed from `Last, First Middle` when dedicated
  columns are absent. LRN is cleaned with `_clean_lrn`; a missing one becomes
  the stable `_placeholder_lrn` and is marked as such.
- **Duplicate name blocks:** when a sheet has more than one name column, pick
  one authoritative block — prefer the one whose heading/adjacent label says
  MALE/FEMALE — and mark the other as a duplicate block in the preview. Do
  **not** import the same person twice. This is required by the Grade 12
  workbook, where the right block re-lists the left block's students sorted by
  gender (CHRONICLES row 15 repeats row 10's `Amit, Zyra Ortega`). Gender comes
  from the block label. The operator can override the choice on the review
  screen if a second block really is a different list.
- `validate(records, defaults) -> issues` — per-row/per-field badges:
  `missing_lrn` (placeholder, `No PSA`), `missing_name`, `unknown_year`,
  `unmatched_strand`, `unmatched_course`, `unmatched_section`,
  `missing_address`, `bad_dob`, `duplicate_name`,
  `duplicate_block_ignored`. Every issue names the field and a short message.
- `commit_records(records, defaults, progress_id) -> summary` — the existing
  create/update, strand inheritance, section placement and tuition-ledger
  logic, applied to the reviewed records instead of raw spreadsheet rows.

`views.py` keeps the view methods thin:

- `POST /api/students/bulk_upload/preview/` — accepts the file (and optional
  `progress_id`) and returns `sheets` (name, header row, detected columns,
  defaults, skipped reason), `records` with issues, and totals. **No DB
  writes.** It may resolve matching sections/strands for the defaults, but it
  does not create them.
- `POST /api/students/bulk_upload/commit/` — accepts `sheets` (edited
  defaults) and `records` (edited rows), calls `commit_records`, returns the
  current diagnostics shape (`created_count`, `updated_count`,
  `rows_with_section`, `unmapped_strands`, `warnings`, `errors`, …) and keeps
  the progress counter (`_BULK_IMPORT_PROGRESS`, polled at
  `bulk_upload/progress/`).
- `POST /api/students/bulk_upload/` — unchanged route; calls the same helpers
  with "accept as detected" defaults and commits immediately. Preserves
  scripts and the existing e2e import fixture.

The preview rows are held client-side (approach A): no server session, no
expiry, no cache-key coupling across processes. The commit payload is larger
(~720 records), which the existing 300 s multipart timeout already allows.

## Frontend

`frontend/src/pages/SectionsPage.jsx`, import dialog:

1. **Upload step** — file input as today; the button becomes "Preview &
   Review". Calls `studentsAPI.importPreview(formData)`; the existing
   `LoadingContext` indicator shows while parsing.
2. **Review step** — sheet tabs (name, detected header row, record count, skip
   reason); a per-sheet defaults form (section, level type, year/grade, strand,
   course) with "apply to all rows in this sheet"; an editable grid with LRN,
   last/first/middle name, gender, year/grade, section, strand/course, DOB and
   address. Rows with issues are highlighted and the affected cells carry
   badges. Placeholder LRNs are shown in the LRN cell so they can be typed
   over. A collapsible "columns the importer read" panel reuses the current
   `detected_columns` presentation. Buttons: "Back" and "Confirm & Import N
   students".
3. **Commit step** — `studentsAPI.importCommit(payload)`; the existing
   progress polling and results/stat/diagnostics panel are unchanged.

`frontend/src/services/api.js` gains `importPreview` and `importCommit` next
to `bulkUpload`/`importProgress` (300 s timeout on both new calls). No visual
companion is needed — this is a backend/data-flow change plus one form.

Commit guards: rows with an empty name are skipped with an error; a missing
address or a still-placeholder LRN remains a warning (the operator already had
the chance to fix it on the review screen). A committed LRN that clashes with
another student is reported, not silently merged.

## Testing

- `school_pos/test_import_preview.py` — dry run (transaction rolled back)
  against `USAT/Grade 12 First Semester S.Y. 2026-2027.xlsx`: header row 8
  detected, 8 class sheets read and `TOTAL TALLY` skipped with a reason,
  `GIDEON → SMAW`, `HEBREWS → CSS`, duplicate name block flagged, year `G12 →
  Grade 12`, placeholder LRN/`No PSA` and bad-DOB issues surfaced. Also preview
  every file in `USAT/` to confirm no regression on the 494-student import.
- Existing `school_pos/test_import_placement.py`, `test_tesda_import.py` and
  `frontend/import_usat.cjs` still pass through the unchanged fast path.
- `frontend/e2e/import.spec.js` — add assertions for the review step (sheet
  tabs, issue badge, one edited cell), then confirm and verify the existing
  progress counter and success message.
- Manual: upload the Grade 12 workbook through the real dialog, fix one LRN and
  one year level on the review screen, confirm, and check the roster section/
  strand counts with `school_pos/show_roster.py`.

## Known limitations (surfaced in the UI, not silently guessed)

- These class sheets have no LRN or address column, and one sheet puts a phone
  number in `BIRTHDATE`. Those appear as editable issues. LRNs left as
  placeholders stay stable (name + DOB), so a later re-export with the real
  numbers replaces them without duplicates.
- "Industrial Technologies" and "Home Economics" are clusters, not single
  strands. They are matched from the section unless an explicit alias exists;
  `unmapped_strands` still reports the original wording.
- Gender inferred from MALE/FEMALE block labels is a convenience; an explicit
  GENDER column wins.

## Out of scope

- No changes to the enrollment/tuition flows, the receipt numbering, or the
  desktop updater.
- No new analysis engines or third-party packages; parsing stays with the
  installed `openpyxl` / `xlrd` / `csv`.
- No schema changes to `Student`, `Section`, `Strand` or `Course`.
