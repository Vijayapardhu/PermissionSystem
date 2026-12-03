"""Excel export for certificate submissions.

The workbook is the proctor's record of a submission round, so it carries
three views of the same data:

- ``Summary``: one row per certificate with the counts.
- ``Status``: every student on the list, one row per certificate, with the
  submitted rows green and the missing rows red.
- ``Matrix``: a PIN-by-certificate grid, for reading a whole batch at a glance.

The colours are the requirement, not decoration: the college asked for
submitted in green and not submitted in red, and a proctor reading the sheet
should not have to parse a column of words to find the gaps.
"""

from datetime import datetime
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

GREEN = 'C6EFCE'
RED = 'FFC7CE'
GREY = 'E7E6E6'
HEADER_BLUE = '1F4E78'
TITLE_BLUE = '1F3864'

GREEN_FILL = PatternFill('solid', fgColor=GREEN)
RED_FILL = PatternFill('solid', fgColor=RED)
GREY_FILL = PatternFill('solid', fgColor=GREY)
HEADER_FILL = PatternFill('solid', fgColor=HEADER_BLUE)

HEADER_FONT = Font(bold=True, color='FFFFFF')
TITLE_FONT = Font(bold=True, size=14, color=TITLE_BLUE)
SUBTLE_FONT = Font(italic=True, color='666666')
BOLD = Font(bold=True)

THIN = Side(style='thin', color='D9D9D9')
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def build_certificate_workbook(requirements, rosters, generated_at=None) -> BytesIO:
    """Build the workbook for one or more requirements.

    ``rosters`` maps ``requirement.id`` to the list returned by
    ``CertificateModel.roster``. Passing the rows in keeps this module free of
    database access, which is also what makes the colour output testable
    without a live store.
    """
    workbook = Workbook()
    workbook.remove(workbook.active)

    generated_at = generated_at or datetime.now()
    ordered = sorted(requirements, key=lambda r: (
        (r.group_name or '').casefold(), (r.title or '').casefold()))

    _summary_sheet(workbook, ordered, rosters, generated_at)
    _status_sheet(workbook, ordered, rosters)
    _matrix_sheet(workbook, ordered, rosters)

    payload = BytesIO()
    workbook.save(payload)
    payload.seek(0)
    return payload


def _summary_sheet(workbook, requirements, rosters, generated_at):
    sheet = workbook.create_sheet('Summary')
    sheet.sheet_properties.tabColor = '1F4E78'

    last_column = 8
    sheet.merge_cells(start_row=1, start_column=1,
                      end_row=1, end_column=last_column)
    title = sheet.cell(row=1, column=1,
                       value='Certificate submission summary')
    title.font = TITLE_FONT

    sheet.merge_cells(start_row=2, start_column=1,
                      end_row=2, end_column=last_column)
    subtitle = sheet.cell(
        row=2, column=1,
        value=f'Generated {generated_at.strftime("%d %b %Y, %I:%M %p")}')
    subtitle.font = SUBTLE_FONT

    headers = ['Proctor list', 'Certificate', 'Semester', 'Academic year',
               'Due date', 'Students', 'Submitted', 'Missing']
    for column, heading in enumerate(headers, start=1):
        _header_cell(sheet.cell(row=4, column=column, value=heading))

    row_number = 5
    total_students = total_submitted = total_missing = 0
    for requirement in requirements:
        rows = rosters.get(requirement.id, [])
        submitted = sum(1 for row in rows if row.submitted)
        missing = len(rows) - submitted
        total_students += len(rows)
        total_submitted += submitted
        total_missing += missing

        values = [
            requirement.group_label,
            requirement.title,
            requirement.semester,
            requirement.academic_year or '—',
            requirement.due_label,
            len(rows),
            submitted,
            missing,
        ]
        for column, value in enumerate(values, start=1):
            cell = sheet.cell(row=row_number, column=column, value=value)
            cell.border = BORDER
            if column == 8 and missing:
                cell.fill = RED_FILL
            elif column == 7 and submitted:
                cell.fill = GREEN_FILL
        row_number += 1

    if not requirements:
        message = sheet.cell(row=5, column=1,
                             value='No certificates on this export.')
        message.font = SUBTLE_FONT

    total_row = row_number + (0 if requirements else 1)
    sheet.cell(row=total_row, column=1, value='Total').font = BOLD
    for column, value in ((6, total_students), (7, total_submitted),
                          (8, total_missing)):
        cell = sheet.cell(row=total_row, column=column, value=value)
        cell.font = BOLD
        cell.border = BORDER

    _legend(sheet, total_row + 2)
    _widths(sheet, [30, 34, 12, 14, 16, 11, 12, 11])
    sheet.freeze_panes = 'A5'


def _status_sheet(workbook, requirements, rosters):
    sheet = workbook.create_sheet('Status')
    sheet.sheet_properties.tabColor = '70AD47'

    headers = ['PIN', 'Student', 'Certificate', 'Semester', 'Status',
               'Uploaded at', 'File']
    for column, heading in enumerate(headers, start=1):
        _header_cell(sheet.cell(row=1, column=column, value=heading))

    row_number = 2
    for requirement in requirements:
        for student in rosters.get(requirement.id, []):
            values = [
                student.roll_number,
                student.student_name,
                requirement.title,
                requirement.semester,
                student.status_label,
                student.uploaded_label,
                student.filename,
            ]
            fill = GREEN_FILL if student.submitted else RED_FILL
            for column, value in enumerate(values, start=1):
                cell = sheet.cell(row=row_number, column=column, value=value)
                cell.fill = fill
                cell.border = BORDER
                cell.alignment = Alignment(vertical='center')
            sheet.cell(row=row_number, column=5).font = BOLD
            row_number += 1

    if row_number == 2:
        sheet.cell(row=2, column=1, value='No students on these lists.').font = \
            SUBTLE_FONT

    sheet.auto_filter.ref = f'A1:G{max(row_number - 1, 1)}'
    sheet.freeze_panes = 'A2'
    _legend(sheet, row_number + 1)
    _widths(sheet, [16, 30, 32, 11, 13, 22, 34])


def _matrix_sheet(workbook, requirements, rosters):
    sheet = workbook.create_sheet('Matrix')
    sheet.sheet_properties.tabColor = 'FFC000'

    _header_cell(sheet.cell(row=1, column=1, value='PIN'))
    _header_cell(sheet.cell(row=1, column=2, value='Student'))

    for index, requirement in enumerate(requirements, start=3):
        label = requirement.title
        if requirement.semester:
            label = f'{label}\n{requirement.semester}'
        _header_cell(sheet.cell(row=1, column=index, value=label))
        sheet.cell(row=1, column=index).alignment = Alignment(
            horizontal='center', vertical='center', wrap_text=True)

    # One row per student across every list on the export. A student who is on
    # two selected lists appears once, with a cell for each certificate.
    students = {}
    for requirement in requirements:
        for student in rosters.get(requirement.id, []):
            key = student.roll_number or f'id:{student.student_id}'
            entry = students.setdefault(key, {
                'name': student.student_name,
                'statuses': {},
            })
            entry['statuses'][requirement.id] = student.submitted

    row_number = 2
    for roll_number in sorted(students, key=lambda value: value.casefold()):
        entry = students[roll_number]
        roll_cell = sheet.cell(row=row_number, column=1, value=roll_number)
        roll_cell.border = BORDER
        name_cell = sheet.cell(row=row_number, column=2, value=entry['name'])
        name_cell.border = BORDER

        for index, requirement in enumerate(requirements, start=3):
            submitted = entry['statuses'].get(requirement.id)
            cell = sheet.cell(row=row_number, column=index)
            cell.border = BORDER
            cell.alignment = Alignment(horizontal='center', vertical='center')
            if submitted is None:
                cell.value = '—'
                cell.fill = GREY_FILL
            elif submitted:
                cell.value = 'Submitted'
                cell.fill = GREEN_FILL
            else:
                cell.value = 'Missing'
                cell.fill = RED_FILL
        row_number += 1

    if row_number == 2:
        sheet.cell(row=2, column=1,
                   value='No students on these lists.').font = SUBTLE_FONT

    sheet.auto_filter.ref = (
        f'A1:{get_column_letter(max(len(requirements) + 2, 3))}'
        f'{max(row_number - 1, 1)}'
    )
    sheet.freeze_panes = 'C2'
    _legend(sheet, row_number + 1)
    _widths(sheet, [16, 30] + [22] * max(len(requirements), 1))
    sheet.row_dimensions[1].height = 34


def _header_cell(cell):
    cell.font = HEADER_FONT
    cell.fill = HEADER_FILL
    cell.border = BORDER
    cell.alignment = Alignment(vertical='center', wrap_text=True)


def _legend(sheet, row_number):
    sheet.cell(row=row_number, column=1, value='Legend').font = BOLD
    submitted = sheet.cell(row=row_number + 1, column=1, value='Submitted')
    submitted.fill = GREEN_FILL
    submitted.border = BORDER
    missing = sheet.cell(row=row_number + 2, column=1, value='Missing')
    missing.fill = RED_FILL
    missing.border = BORDER
    grey = sheet.cell(row=row_number + 3, column=1, value='Not on this list')
    grey.fill = GREY_FILL
    grey.border = BORDER


def _widths(sheet, widths):
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width


__all__ = ['build_certificate_workbook']
