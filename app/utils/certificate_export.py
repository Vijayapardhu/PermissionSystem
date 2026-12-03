"""Excel export for certificate submissions.

One sheet, one proctor list. The proctor reads the same roster the portal
shows: every student, one column per certificate for that term, and a count of
how many certificates each student has submitted. The header block carries the
proctor's name and contact details plus the list strength, so the sheet can be
filed or printed without opening the portal.

The overall export uses the same sheet once per proctor list, so a lecturer who
proctors more than one list gets a workbook cut by list title instead of one
wide table with unrelated students mixed together.

Submitted is green and missing is red, as the college asked. Times New Roman
throughout keeps the printed sheet consistent with the department's other
records.
"""

import re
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

FONT_NAME = 'Times New Roman'
BASE_FONT = Font(name=FONT_NAME, size=11)
BOLD = Font(name=FONT_NAME, size=11, bold=True)
TITLE_FONT = Font(name=FONT_NAME, size=16, bold=True, color=TITLE_BLUE)
LABEL_FONT = Font(name=FONT_NAME, size=11, bold=True, color=TITLE_BLUE)
HEADER_FONT = Font(name=FONT_NAME, size=11, bold=True, color='FFFFFF')

THIN = Side(style='thin', color='BFBFBF')
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

CENTER = Alignment(horizontal='center', vertical='center', wrap_text=True)
LEFT = Alignment(horizontal='left', vertical='center')

SHEET_TITLE_MAX = 31
SHEET_TITLE_BAD = re.compile(r'[\[\]:*?/\\]')


def build_certificate_workbook(requirements, rosters, group=None, proctor=None,
                               generated_at=None, audience_label=None,
                               organiser_label='Proctor',
                               detail_label='Proctor list',
                               extra_details=None) -> BytesIO:
    """Build one workbook for one audience.

    ``requirements`` are the certificate rounds for one list, class or broad
    audience and term, in the order their columns should appear. ``rosters``
    maps ``requirement.id`` to the rows returned by ``CertificateModel.roster``.
    Passing the rows in keeps this module free of database access, which is what
    makes the colour and layout output testable without a live store.
    """
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Certificates'
    _write_sheet(sheet, requirements, rosters, group, proctor, generated_at,
                 audience_label=audience_label,
                 organiser_label=organiser_label,
                 detail_label=detail_label,
                 extra_details=extra_details)
    return _payload(workbook)


def build_certificate_units_workbook(units, generated_at=None) -> BytesIO:
    """Build one workbook with a sheet per class/list/audience.

    A combined class round produces one sheet per class, because the college
    files certificates class-wise even when the request was created once for
    several classes. Each unit already carries the slice of rows it should show.
    """
    workbook = Workbook()
    workbook.remove(workbook.active)
    generated_at = generated_at or datetime.now()
    used_titles = set()

    for unit in units:
        requirements = unit.get('requirements') or []
        if not requirements:
            continue
        label = unit.get('sheet_label') or 'Certificates'
        if label == 'Certificates':
            title = _sheet_title_for(label, used_titles)
        elif unit.get('group') is not None and unit.get('detail_label') in (
                'Class', 'Proctor list'):
            # Excel caps a sheet name at 31 characters. Prefer keeping the
            # section suffix ("Class C - Z144") over the tail of a long name.
            title = _sheet_title(unit['group'], used_titles)
        else:
            title = _sheet_title_for(label, used_titles)
        sheet = workbook.create_sheet(title)
        _write_sheet(
            sheet, requirements, unit.get('rosters') or {},
            unit.get('group'), unit.get('organiser'), generated_at,
            audience_label=unit.get('audience_label'),
            organiser_label=unit.get('organiser_label', 'Proctor'),
            detail_label=unit.get('detail_label', 'Proctor list'),
            extra_details=unit.get('extra_details'),
        )

    if not workbook.sheetnames:
        sheet = workbook.create_sheet('Certificates')
        _write_sheet(sheet, [], {}, None, None, generated_at)

    return _payload(workbook)


def build_overall_certificate_workbook(groups, requirements_by_group, rosters,
                                       proctors, generated_at=None) -> BytesIO:
    """Build one workbook with a sheet per proctor list.

    A lecturer who proctors one list gets the same single-sheet report as the
    per-list download. More than one list is divided by list title, because a
    combined table would put students from different lists into one roll order.
    Lists without certificates are skipped.
    """
    workbook = Workbook()
    workbook.remove(workbook.active)

    generated_at = generated_at or datetime.now()
    used_titles = set()
    for group in groups:
        requirements = requirements_by_group.get(group.id) or []
        if not requirements:
            continue
        sheet = workbook.create_sheet(_sheet_title(group, used_titles))
        _write_sheet(sheet, requirements, rosters, group,
                     proctors.get(group.faculty_id), generated_at)

    if not workbook.sheetnames:
        sheet = workbook.create_sheet('Certificates')
        _write_sheet(sheet, [], {}, None, None, generated_at)

    return _payload(workbook)


def _write_sheet(sheet, requirements, rosters, group, proctor, generated_at,
                 audience_label=None, organiser_label='Proctor',
                 detail_label='Proctor list', extra_details=None):
    """Write the report table and header block onto one worksheet."""
    generated_at = generated_at or datetime.now()
    ordered = sorted(requirements, key=lambda r: (str(r.created_at or ''), r.id))

    students = _student_rows(ordered, rosters)
    ordered_rolls = sorted(students, key=lambda key: (
        (students[key]['roll_number'] or '').casefold(), key))

    last_column = 3 + len(ordered) + 1
    header_row = _header_block(
        sheet, ordered, group, proctor, len(students), generated_at,
        last_column, audience_label=audience_label,
        organiser_label=organiser_label,
        detail_label=detail_label,
        extra_details=extra_details)

    headers = ['S.No', 'Roll Number', 'Name']
    headers.extend(_certificate_labels(ordered))
    headers.append('Total Submitted')
    _table_header(sheet, header_row, headers)

    row_number = header_row + 1
    for index, key in enumerate(ordered_rolls, start=1):
        student = students[key]
        _table_cell(sheet, row_number, 1, index, CENTER)
        _table_cell(sheet, row_number, 2, student['roll_number'], LEFT)
        _table_cell(sheet, row_number, 3, student['name'], LEFT)

        total = 0
        for offset, requirement in enumerate(ordered, start=4):
            submitted = student['statuses'].get(requirement.id)
            if submitted is None:
                cell = _table_cell(sheet, row_number, offset, '-', CENTER)
                cell.fill = GREY_FILL
            elif submitted:
                total += 1
                cell = _table_cell(sheet, row_number, offset, 'Submitted',
                                   CENTER)
                cell.fill = GREEN_FILL
            else:
                cell = _table_cell(sheet, row_number, offset, 'Missing', CENTER)
                cell.fill = RED_FILL

        total_cell = _table_cell(sheet, row_number, last_column, total, CENTER)
        total_cell.font = BOLD
        row_number += 1

    if not ordered_rolls:
        message = sheet.cell(row=header_row + 1, column=1,
                             value='No students on this list.')
        message.font = BASE_FONT

    sheet.auto_filter.ref = (
        f'A{header_row}:{get_column_letter(last_column)}'
        f'{max(row_number - 1, header_row)}'
    )
    _widths(sheet, [7, 17, 34] + [24] * len(ordered) + [17])
    sheet.row_dimensions[1].height = 30
    sheet.row_dimensions[header_row].height = 34
    sheet.page_setup.orientation = 'landscape'
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0


def _payload(workbook) -> BytesIO:
    payload = BytesIO()
    workbook.save(payload)
    payload.seek(0)
    return payload


def _sheet_title(group, used_titles):
    """A stable, unique Excel sheet name built from the proctor list title."""
    name = (group.name or 'Proctor list').strip()
    section = (getattr(group, 'section_code', '') or '').strip()

    if section:
        suffix = f' - {section}'
        name = f'{name[:SHEET_TITLE_MAX - len(suffix)]}{suffix}'
    else:
        name = name[:SHEET_TITLE_MAX]

    return _sheet_title_for(name, used_titles)


def _sheet_title_for(name, used_titles):
    """A stable, unique Excel sheet name from any audience label."""
    name = (name or 'Certificates').strip()[:SHEET_TITLE_MAX]
    name = SHEET_TITLE_BAD.sub('-', name).strip() or 'Certificates'
    candidate = name
    index = 2
    while candidate.casefold() in used_titles:
        suffix = f' ({index})'
        candidate = f'{name[:SHEET_TITLE_MAX - len(suffix)]}{suffix}'
        index += 1
    used_titles.add(candidate.casefold())
    return candidate


def _student_rows(requirements, rosters):
    """One entry per student, with every certificate's status attached."""
    students = {}
    for requirement in requirements:
        for row in rosters.get(requirement.id, []):
            key = row.roll_number or f'id:{row.student_id}'
            entry = students.setdefault(key, {
                'roll_number': row.roll_number or '',
                'name': row.student_name or 'Not provisioned',
                'statuses': {},
            })
            entry['statuses'][requirement.id] = row.submitted
    return students


def _certificate_labels(requirements):
    """Certificate names, with the term added only when names collide."""
    seen = {}
    for requirement in requirements:
        title = (requirement.title or 'Certificate').strip()
        seen[title.casefold()] = seen.get(title.casefold(), 0) + 1

    labels = []
    for requirement in requirements:
        title = (requirement.title or 'Certificate').strip()
        if seen.get(title.casefold(), 0) > 1 and requirement.semester:
            title = f'{title} ({requirement.semester})'
        labels.append(title)
    return labels


def _header_block(sheet, requirements, group, proctor, strength, generated_at,
                  last_column, audience_label=None, organiser_label='Proctor',
                  detail_label='Proctor list', extra_details=None):
    sheet.merge_cells(start_row=1, start_column=1,
                      end_row=1, end_column=last_column)
    title = sheet.cell(row=1, column=1,
                       value='Certificate Submission Report')
    title.font = TITLE_FONT
    title.alignment = Alignment(horizontal='left', vertical='center')

    list_label = audience_label or ''
    if not list_label:
        if group is not None:
            list_label = group.name or ''
            if group.section_code:
                list_label = f'{list_label} - {group.section_code}'
        elif requirements:
            list_label = requirements[0].group_label

    contact = ''
    if proctor is not None:
        contact = ' / '.join(value for value in (
            (proctor.email or '').strip(),
            (proctor.phone or '').strip(),
        ) if value)

    semesters = sorted({r.semester for r in requirements if r.semester})
    years = sorted({r.academic_year for r in requirements if r.academic_year})

    details = [
        (organiser_label, (proctor.name if proctor is not None else '') or '-'),
        (f'{organiser_label} contact', contact or '-'),
        (detail_label, list_label or '-'),
        ('Strength', strength),
        ('Semester', ', '.join(semesters) or '-'),
    ]
    if years:
        details.append(('Academic year', ', '.join(years)))
    details.extend(extra_details or [])

    row_number = 3
    for label, value in details:
        sheet.cell(row=row_number, column=1, value=label).font = LABEL_FONT
        sheet.merge_cells(start_row=row_number, start_column=2,
                          end_row=row_number, end_column=last_column)
        cell = sheet.cell(row=row_number, column=2, value=value)
        cell.font = BASE_FONT
        cell.alignment = LEFT
        row_number += 1

    generated = sheet.cell(
        row=row_number, column=1,
        value=f'Generated {generated_at.strftime("%d %b %Y, %I:%M %p")}')
    generated.font = Font(name=FONT_NAME, size=9, italic=True,
                          color='666666')
    return row_number + 1


def _table_header(sheet, row_number, headers):
    for column, heading in enumerate(headers, start=1):
        cell = sheet.cell(row=row_number, column=column, value=heading)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.border = BORDER
        cell.alignment = CENTER


def _table_cell(sheet, row_number, column, value, alignment):
    cell = sheet.cell(row=row_number, column=column, value=value)
    cell.font = BASE_FONT
    cell.border = BORDER
    cell.alignment = alignment
    return cell


def _widths(sheet, widths):
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width


__all__ = [
    'build_certificate_workbook',
    'build_certificate_units_workbook',
    'build_overall_certificate_workbook',
]
