# Aditya Faculty Assistant

A Chrome extension for the faculty side of the permission portal, and for the
college's own attendance sheet. It lists your classes, and fills a class's
attendance from the permissions the portal has already recorded &mdash; on the
portal, and on the college's ECAP sheet.

## What it does

**Popup — your classes.** Set the portal address once. Open *My Classes*, press
**Load my classes**, and the popup lists what you teach with student counts.
Clicking one opens that class's attendance sheet for today.

**The college's sheet (info.aec.edu.in) — Mark the permission students.** On an
ECAP class attendance sheet a panel appears above the table with one button:

| Button | What it sets |
|---|---|
| **Mark the permission students** | The students the portal shows as approved for **today** are set **present** &mdash; ticked in *Presentees* mode, unticked in *Absentees*. Nobody else's box is touched. |

ECAP expresses a tick two ways. The sheet carries a `radtype` radio &mdash;
*Absentees* or *Presentees* &mdash; and a ticked box means the opposite in each.
A student on permission is **present** (excused, not absent), so the panel writes
that one truth in whichever form the mode asks for: in *Presentees* it ticks the
permission students, in *Absentees* it leaves them unticked. Nobody else's box is
touched &mdash; who else was in the room is not something this panel knows.
Switching the sheet's mode re-marks on the spot &mdash; the panel follows the
`radtype` radio, so there is no reload after a switch.

A mark is done with a real click, so the sheet's own script runs as it does for
a person, and then the boxes are read back. Only if they actually moved does the
panel say *Marked*; if the sheet's script moved one back, it says how many and
offers **Retry**, which puts them on again. **Retry** is also the way out of a
lookup that failed &mdash; it re-reads the permissions and marks what the sheet
should show.

It reads the roster from the sheet, matches students by **roll number**, and sets
only the permission students' boxes. If the extension has not been allowed on the
portal, or the portal has not been updated with the lookup below, the panel says
so instead of guessing.

**Two boxes on every row, and they are not interchangeable.** The left one,
`data-name="student"`, only *selects* the row. The right one,
`data-name="student_period"`, is the mark for that time slot, and it is the one
the panel ticks. It is disabled until the period's own **header box** &mdash;
the one under the time, `03:00 PM-03:50 PM` &mdash; is ticked, so the panel ticks
that header first if it is not already ticked and then marks the rows. Leaving
the header unticked is why a mark otherwise refuses to take.

**Attendance helper — step through the class.** A second, separate flow. Open a
college attendance sheet, open the popup, press **Start attendance helper**, and
a full-screen view walks the class one student at a time: their photo (from the
college's photo service, by roll number), the roll number large with the name
beneath it, and **Absent** / **Present**. Press **A** or **P** to go faster. The
absentees build up in the panel beside the card as you go.

When the last student is answered it moves to a **review** screen — its own
screen, not a section further down — listing only the absentees. The list has a
search that takes part of a roll or name (`058`, `25B11CS058`, `divya`), and each
row carries a **Present** button, so a mistake on the walk can be corrected right
there: the student leaves the absent list and the counts follow. **Fill
attendance** writes the class onto the sheet and closes the helper; you press
Save yourself. **Exit** (or Esc) closes it.

A sheet can carry **two or three time-slot columns**. Each column's header box is
ticked first — that is what un-disables the column — and then the student's box
is set in **every** column. If the sheet's own script declines the header click
and leaves a column disabled, the panel clears the `disabled` flag itself rather
than reporting "N of N did not take".

It shares nothing with the permission flow above: it asks the portal for nothing
and decides each student from what you click. If a student has no photo, their
initials stand in (or the placeholder stays).

**Attendance page — Mark the excused students.** On a *portal* class's attendance
page the panel works the same way from the portal's own markup:

| Button | What it sets |
|---|---|
| **Mark the excused students** | The students the portal shows as **On permission** become *On permission*. Nobody else is touched. |

Before the button is pressed the panel says what pressing it will do — *"Will
mark 3 of 215 students as excused. The other 212 are left alone."* — read from
the same pass over the page the button uses, so the promise and the result
cannot disagree. Afterwards it reports what it actually set — *"Marked 3 of 215
students — 212 present, 0 absent, 3 on permission"*, counting what is now
ticked on the page rather than what it was asked to set.

If no one on the roster has a permission, the button is disabled rather than
offering a no-op.

## What it deliberately does not do

**It only marks permissions.** It has one action, and that action touches only
the students the portal already records as excused. An earlier version also
offered "all present" and "permissions as absent"; both were removed. Setting two
hundred students to *Present* is a much larger thing to be wrong about than
setting the three the portal already agrees are excused, and the panel's own
page buttons already cover the bulk cases.

**It never saves attendance.** Filling only sets the buttons on the form.
Nothing reaches the portal until you read the list and press **Save attendance**
yourself. Deciding that a student was there, and recording that they were, are
two different acts, and an automated second one is not worth the convenience.

**It does not invent a permission.** The panel only ever sets students the
portal itself marks as having an approved permission on that date. If the portal
is wrong, the fix is a permission, not a tick.

## Inspecting a page

The popup has an **Inspect this page** button. It works on any site — including
the college's own attendance system — and is **strictly read-only**: it changes
no checkbox, submits nothing, and says so at the top of its own panel.

It exists because the college's ECAP site (`info.aec.edu.in`) is a system of
record that knows nothing about permissions. To carry a permission across to it,
the extension has to match students by roll number and clear their tick there.
Writing that against an assumption about ECAP's markup would fail silently and
in the worst direction — it would mark real students absent on an official
record, and nothing would look broken.

So: point the extension at the ECAP attendance page, press **Inspect this
page**, and press **Copy report as JSON**. The report says

- how many checkboxes / radios / selects there are, and their shared `name`
- how many rows it found, and how many of those a roll number could be read from
- **which rows are ticked right now**, matched back to roll numbers
- the table headers, and sample row HTML

That is enough to write the ECAP adapter against what the page actually is. Paste
the JSON back and the adapter gets built from it. It reads roll numbers from the
row's visible cells, from common attributes (`data-roll`, `data-usn`, `id`, …)
and from the controls' own `value`, because on these sheets the checkbox often
carries the roll number and nothing visible does.

If it cannot find a roll format it says so and names where it looked, rather
than guessing.

## Installing

1. Open `chrome://extensions`.
2. Turn on **Developer mode** (top right).
3. **Load unpacked** → choose the `extension` folder in this repository.
4. Click the extension's icon. Press **Detect from this tab** while a portal
   page is open, then **Allow on this site**.

That last step is the only permission it ever asks for. Chrome shows which site;
the extension gets nothing on any other one.

## Why it looks at the page instead of calling an API

The portal has no JSON endpoint for a lecturer's classes, and adding one would
widen what a logged-in session can be made to return for the sake of a personal
tool. The class list and the attendance table are already rendered; the
extension reads them.

The trade is that it depends on the page's markup. The selectors it relies on
are:

- `.btn-group[aria-label^="Attendance for"]` — one per student; the label
  carries the roll number.
- `input[name^="att_"]` — the three radios for a student, valued `PRESENT`,
  `ABSENT`, `ON_PERMISSION`.
- `.badge-au--approved` inside a student's row — the portal's own "Approved"
  marker for a permission on that date.
- `.page-head__title` and the breadcrumb — to name the class.

On the college's sheet (`ecap.js`) it relies on:

- `input[data-name="student_period"]` — one per student; **the time-slot mark**,
  the box the panel actually ticks.
- the period **header** box — the one checkbox in the roster table with no
  `data-name`; ticked first, because the column is disabled until it is.
- `input[data-name="student"]` — the row **selection** box on the left,
  deliberately left alone.
- the row's visible cells — the roll number is the `25B11CS113` cell, the
  student's name the one after.
- `input[name="radtype"]` — the *Absentees* (`A`) / *Presentees* (`P`) mode.

Its permission answer comes from the portal: each of the lecturer's classes is
opened for the date, where the page already lists who has a permission, and the
roll numbers are read off it inside a portal tab.

If the attendance page is redesigned, the extension needs a matching change.
There is a test that runs this code against a saved copy of the real page, so a
breakage shows up there rather than in a lecture.

## Files

| File | |
|---|---|
| `manifest.json` | MV3. `activeTab`, `storage`, `scripting`; a *declared* host for the college's sheet, and one *optional* host permission for the portal the user grants. |
| `popup.html` / `popup.css` / `popup.js` | The class list, the login button and the permission request. |
| `background.js` | Adds the ECAP panel when a college sheet loads, and answers its question by reading the portal's pages inside a portal tab. |
| `ecap.js` | The ECAP panel. Reads the sheet's roster and mode, fills the permission holders, reports counts. |
| `helper.js` | The attendance helper: a full-screen, photo-by-photo walk of the class that fills present/absent. |
| `attendance.js` | The portal panel. Reads the table, sets radios, reports counts. |
| `classes.js` | Reads the class list off the *My Classes* page. |
| `panel.css` | The panel's styling, scoped under its own id, and theme-aware. |
| `icons/` | The icon set (16/32/48/128/512) and `make_icons.py`, which redraws them from one master. |

## Permissions, and why each one is needed

| | |
|---|---|
| `activeTab` | Read the portal page in the tab you are looking at. |
| `scripting` | Add the panel and read the class list on that page. |
| `storage` | Remember the portal address you typed. |
| `host (info.aec.edu.in)` | Declared, not requested. The college's sheet is the one fixed site this fills, so no per-site grant is asked for it. |
| *(optional) host* | Only ever requested for the one portal you type in, and only so the panel can appear on attendance pages and the panel's permission lookup can run there. |

There is no background script that does anything on a timer, no data sent
anywhere, and nothing stored beyond the portal address.
