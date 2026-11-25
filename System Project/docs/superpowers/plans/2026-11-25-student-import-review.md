# Implementation Plan — General Student Import with Editable Review

Spec: `docs/superpowers/specs/2026-11-25-student-import-review-design.md`

Environment note: `school_pos/.venv` exists here (Linux) and a local Postgres
accepts connections on 127.0.0.1:5432, so backend tests run locally with
`school_pos/.venv/bin/python`. The Windows machine is only needed for the
production Windows service restart, not for testing.

## Step 1 — Extract `school_pos/api/student_import.py`

Move the import helpers out of `StudentViewSet.bulk_upload`
(`school_pos/api/views.py:44–279`, `1999–3025`) into a focused module. Keep
thin re-export imports in `views.py` so the manual-transfer methods
(`views.py:736`, `views.py:1365`) keep calling the same names.

Helpers to move first (no callers outside views.py per grep):
`_canonical_grade_level`, `_canonical_level_type`, `_clean_lrn`,
`_placeholder_lrn`, `_pick_section`, `_match_strand`, `_match_course`,
`_parse_dob`, `_sections_named_in_file`, `_sync_grade_label`,
`_apply_section_placement`.

Then add the pipeline functions:

1. `read_sheets(payload, filename)` — `.xlsx` via `openpyxl` **all worksheets**
   (prefer `"Student Data Enrollment"` first but continue through the rest),
   `.xls` via `xlrd` **all sheets** with date-cell and integer de-floating,
   `.csv` with UTF-8-sig → cp1252 fallback. Return `[{name, rows}]` plus
   per-sheet parse errors.
2. `detect_header_row(rows)` — scan the first 15 rows, score by recognized
   heading tokens, pick the best (earliest on tie). Blank headings stay as
   `""` so columns never shift; repeated headings become `header__2` etc.
3. `build_header_map(headers)` — normalized alias + substring matcher from the
   spec (wider alias table; student copy before guardian copy).
4. `sheet_context(sheet, filename, hmap)` — rows above the header + sheet name:
   year (`G12`, `G-12`, `GRADE 12`), section, strand/course via alias matchers;
   fuzzy section match that drops case, separators, grade prefixes and the
   strand part before `-`. Resolve but do not create.
5. `extract_records(sheet, hmap, defaults)` — parse `Last, First Middle`,
   clean LRN, create stable placeholder LRN when missing, pick one
   authoritative name block (prefer one with MALE/FEMALE label) and flag the
   other as `duplicate_block_ignored`.
6. `validate(records, defaults)` — issue badges per field: missing/placeholder
   LRN, missing name, unknown year, unmatched section/strand/course, missing
   address, bad DOB, duplicate name, duplicate block.
7. `commit_records(records, defaults, progress_id)` — the existing
   create/update, strand inheritance, section `get_or_create` (admin-set strand
   protected) and tuition-ledger logic, now driven by reviewed records.

Skip-sheet rule in `read_sheets`/`detect_header_row`: name contains
TALLY/SUMMARY, no header row found, or fewer than 2 name-like rows → skipped
with a reason in the preview.

**Verify:** `python3 -m py_compile school_pos/api/student_import.py`; read the
Grade 12 workbook with a stdlib zipfile script to confirm the expected header
row (8) and the GIDEON/HEBREWS title strings survive parsing.

## Step 2 — Backend endpoints

In `school_pos/api/views.py`:

- Add `@action(detail=False, methods=["post"], url_path="bulk_upload/preview")`
  `preview_upload` → call `read_sheets` + detection + validation, return
  `{sheets:[{name, header_row, detected_columns, defaults, skipped_reason,
  record_count}], records:[...], totals}`. No DB writes except read-only
  lookups for defaults.
- Add `@action(detail=False, methods=["post"], url_path="bulk_upload/commit")`
  `commit_upload` → accept `{sheets:[edited defaults], records:[edited rows]}`,
  call `commit_records`, return the current diagnostics shape and keep
  `_BULK_IMPORT_PROGRESS` polling.
- Refactor `bulk_upload` to call the same helpers with "accept as detected"
  defaults and `commit_records` — route, response fields and progress behavior
  unchanged for `import_usat.cjs`, `test_import_placement.py` and the e2e
  fixture.

Commit guards: empty name → skipped with error; missing address or
placeholder LRN → warning only; a committed LRN that already belongs to
another student → reported, not silently merged.

**Verify:** `python3 -m py_compile school_pos/api/views.py`; on the Windows
machine, `manage.py check` and a preview+commit against a single test file.

## Step 3 — Frontend API methods

`frontend/src/services/api.js`, beside `bulkUpload`/`importProgress` (lines
235–243): add `importPreview(formData)` (multipart, 300 s) and
`importCommit(payload)` (JSON, 300 s).

**Verify:** `npx vite build`.

## Step 4 — Two-step import dialog

`frontend/src/pages/SectionsPage.jsx` (import state at 63–68, handler 523–593,
dialog 675–836):

- Rename the button to "Preview & Review"; call `importPreview`; keep the
  loading overlay and the client-side row count.
- New review view: sheet tabs (name, header row, count, skip reason), per-sheet
  default fields (section, level type, year/grade, strand, course) with
  "apply to all rows in this sheet", and an editable table for LRN / first /
  middle / last / gender / year / grade / section / strand/course / DOB /
  address. Issue badges on affected cells, highlighted rows, placeholder LRNs
  shown as editable text. Collapsible "columns the importer read".
- "Back" returns to the upload step; "Confirm & Import N students" calls
  `importCommit`, reuses the existing progress polling and results panel.
- Keep the existing template download and diagnostics blocks.

**Verify:** `npx vite build`; manual browser check of the review step with the
Grade 12 workbook (LRN edit, year edit, confirm, progress, roster counts).

## Step 5 — Tests

- New `school_pos/test_import_preview.py`: transaction-rolled-back preview of
  `USAT/Grade 12 First Semester S.Y. 2026-2027.xlsx` — assert header row 8,
  8 class sheets, `TOTAL TALLY` skipped with a reason, `GIDEON → SMAW NC I`,
  `HEBREWS → CSS NC II`, duplicate name block flagged, `G12 → Grade 12`,
  placeholder LRN / bad DOB issues. Preview every `USAT/` file for regression.
- `school_pos/test_import_placement.py`, `test_tesda_import.py`,
  `frontend/import_usat.cjs` unchanged and passing via the fast path.
- `frontend/e2e/import.spec.js`: assert sheet tabs, one issue badge, edit one
  cell, then confirm; keep the existing progress counter and success checks.

**Verify:** run the backend dry-run scripts on Windows; `npx playwright test`
on the web app; `show_roster.py` after a real upload.

## Step 6 — Final verification & rollback

- `npx vite build` clean; `manage.py check` clean; no regressions in the
  existing 494-student roster placement.
- Rollback: the change is additive (new module, two new actions, one new dialog
  step); the old `bulk_upload` route remains available, so a bad deploy can be
  reverted by restoring `views.py`, `api.js` and `SectionsPage.jsx` from git
  while leaving `student_import.py` in place.
- Do not touch unrelated source (the other projects showing as modified in
  `git status` are user work).
