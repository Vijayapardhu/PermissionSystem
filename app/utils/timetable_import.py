"""Parse a university timetable export into structured rows.

The export is an HTML table saved with an ``.xls`` extension.  Its columns are
``S.No, Time Table, Course Code, Course Name, Emp.Code, Emp.Name, Roll.No``.
Each row assigns one student to one course taught by one faculty member inside
one timetable section, so a class is the unique combination of those three.
"""

from html.parser import HTMLParser
from typing import Dict, List, Tuple


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: List[List[str]] = []
        self._in_table = False
        self._in_row = False
        self._in_cell = False
        self._cell: List[str] = []
        self._row: List[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == 'table':
            self._in_table = True
        elif self._in_table and tag == 'tr':
            self._in_row = True
            self._row = []
        elif self._in_row and tag in ('td', 'th'):
            self._in_cell = True
            self._cell = []

    def handle_endtag(self, tag):
        if tag in ('td', 'th') and self._in_cell:
            self._in_cell = False
            self._row.append(' '.join(''.join(self._cell).split()))
        elif tag == 'tr' and self._in_row:
            self._in_row = False
            if any(cell.strip() for cell in self._row):
                self.rows.append(self._row)
        elif tag == 'table':
            self._in_table = False

    def handle_data(self, data):
        if self._in_cell:
            self._cell.append(data)


def parse_timetable(content: str) -> List[dict]:
    parser = _TableParser()
    parser.feed(content)
    if not parser.rows:
        return []

    header_index = None
    for index, row in enumerate(parser.rows):
        lowered = [str(cell).strip().lower() for cell in row]
        if any('roll' in cell for cell in lowered):
            header_index = index
            break
    if header_index is None:
        return []
    header = [str(cell).strip().lower() for cell in parser.rows[header_index]]
    # Find columns by name rather than position; the export adds a title row.
    def col(*names):
        for name in names:
            for index, cell in enumerate(header):
                if name in cell:
                    return index
        return None

    idx_section = col('time table', 'timetable', 'section')
    idx_course_code = col('course code')
    idx_course_name = col('course name', 'course')
    idx_emp_code = col('emp.code', 'emp code', 'faculty code')
    idx_emp_name = col('emp.name', 'emp name', 'faculty name')
    idx_roll = col('roll.no', 'roll no', 'roll')

    parsed: List[dict] = []
    for row in parser.rows[header_index + 1:]:
        if len(row) <= max(filter(None, [idx_section, idx_course_code,
                                          idx_course_name, idx_emp_code,
                                          idx_emp_name, idx_roll])):
            continue
        section = row[idx_section].strip() if idx_section is not None else ''
        course_code = row[idx_course_code].strip() if idx_course_code is not None else ''
        course_name = row[idx_course_name].strip() if idx_course_name is not None else ''
        emp_code = row[idx_emp_code].strip() if idx_emp_code is not None else ''
        emp_name = row[idx_emp_name].strip() if idx_emp_name is not None else ''
        roll = row[idx_roll].strip().upper() if idx_roll is not None else ''
        if not (section and course_code and roll):
            continue
        parsed.append({
            'section': section,
            'course_code': course_code,
            'course_name': course_name,
            'faculty_code': emp_code,
            'faculty_name': emp_name,
            'roll_number': roll,
        })
    return parsed


def summarize(parsed: List[dict]) -> dict:
    sections = {row['section'] for row in parsed}
    classes = {(row['section'], row['course_code'], row['faculty_code']) for row in parsed}
    faculty = {(row['faculty_code'], row['faculty_name']) for row in parsed}
    students = {row['roll_number'] for row in parsed}
    return {
        'rows': len(parsed),
        'sections': len(sections),
        'classes': len(classes),
        'faculty': len(faculty),
        'students': len(students),
        'section_names': sorted(sections),
        'class_list': sorted(
            f"{course} - {section} ({faculty})"
            for (section, course, faculty) in classes
        ),
    }
