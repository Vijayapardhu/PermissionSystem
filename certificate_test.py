"""End-to-end check for semester certificates.

The harness copies a database before touching it, so it can exercise the real
routes, models and workbook writer without ever writing to a live file. Point
``CERT_TEST_DB`` at a copy of the production database to run against a real
roster; without it, the harness seeds its own faculty, students and two proctor
lists.

Run:

    set CERT_TEST_DB=C:\\path\\to\\permission-vm.db
    python certificate_test.py

Exit code 0 means every check passed.
"""

import io
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from openpyxl import load_workbook


# --- isolated database -----------------------------------------------------
#
# Must happen before app.config is imported: the store is chosen at import time.

_source = os.environ.get('CERT_TEST_DB')
_temp_dir = Path(tempfile.mkdtemp(prefix='certificate-test-'))
_test_db = _temp_dir / 'certificate-test.db'

if _source and Path(_source).exists():
    shutil.copy2(_source, _test_db)
    print(f'Using a copy of {_source}')
else:
    _test_db.touch()
    print('Using a fresh test database')

os.environ['DATABASE_BACKEND'] = 'sql'
os.environ['SQLITE_PATH'] = str(_test_db)
os.environ['DEV_MODE'] = 'true'
os.environ['FIREBASE_CREDENTIALS_JSON'] = ''
os.environ['FIREBASE_CREDENTIALS_PATH'] = ''
os.environ['FIRESTORE_EMULATOR_HOST'] = ''

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app import create_app  # noqa: E402
from app.models import UserRole  # noqa: E402
from app.models.certificate import CertificateModel  # noqa: E402
from app.models.classes import (  # noqa: E402
    ClassModel, MemberModel, KIND_CLASS, KIND_PROCTOR,
)
from app.models.events import EventModel  # noqa: E402
from app.models.user import UserModel  # noqa: E402
from app.utils.files import UploadError  # noqa: E402

app = create_app()
app.config['DEV_MODE'] = True

passes = []
failures = []


def check(label, condition, detail=''):
    if condition:
        passes.append(label)
        print(f'  PASS  {label}')
    else:
        failures.append(f'{label} :: {detail}')
        print(f'  FAIL  {label} :: {detail}')


def text(response):
    return response.get_data(as_text=True)


def csrf(client):
    """Seed a token in the session and return it.

    The real login clears the session token when it rotates the session, so a
    client that has just signed in has none to submit. Seeding one is the same
    state the browser reaches after loading any page with a form.
    """
    with client.session_transaction() as session:
        session['_csrf_token'] = 'certificate-test-token'
    return 'certificate-test-token'


def login(client, email):
    csrf(client)
    response = client.post('/auth/dev-login', data={
        '_csrf_token': 'certificate-test-token',
        'email': email,
    })
    csrf(client)
    return response


def post(client, path, data):
    payload = dict(data)
    payload['_csrf_token'] = csrf(client)
    return client.post(path, data=payload)


def upload(client, requirement_id, filename='cert.pdf', payload=b'%PDF-1.4\n%%EOF'):
    return client.post(
        f'/student/certificates/{requirement_id}/upload',
        data={
            '_csrf_token': csrf(client),
            'certificate': (io.BytesIO(payload), filename),
        },
        content_type='multipart/form-data',
        follow_redirects=True,
    )


def sheet_label(group):
    """The sheet name Excel allows: the section suffix is kept, not truncated."""
    suffix = f' - {group.section_code}'
    return f'{group.name[:31 - len(suffix)]}{suffix}'


print('=' * 70)
print('1. SEED')
print('=' * 70)

suffix = str(int(datetime.now().timestamp()))
faculty = UserModel.create(
    f'test-faculty-{suffix}', f'cert.faculty.{suffix}@adityauniversity.in',
    'CERT TEST FACULTY', UserRole.LECTURER, department='CSE')
other_faculty = UserModel.create(
    f'test-other-{suffix}', f'cert.other.{suffix}@adityauniversity.in',
    'CERT TEST OTHER FACULTY', UserRole.LECTURER, department='CSE')

student1 = UserModel.create(
    f'test-student-1-{suffix}', f'cert.student1.{suffix}@adityauniversity.in',
    'CERT TEST STUDENT ONE', UserRole.STUDENT, roll_number='CERT001')
student2 = UserModel.create(
    f'test-student-2-{suffix}', f'cert.student2.{suffix}@adityauniversity.in',
    'CERT TEST STUDENT TWO', UserRole.STUDENT, roll_number='CERT002')
student3 = UserModel.create(
    f'test-student-3-{suffix}', f'cert.student3.{suffix}@adityauniversity.in',
    'CERT TEST STUDENT THREE', UserRole.STUDENT, roll_number='CERT003')
custom_roll = f'26B21CS9{suffix[-3:]}'
unknown_roll = f'26B21CS8{suffix[-3:]}'
student4 = UserModel.create(
    f'test-student-4-{suffix}', f'cert.student4.{suffix}@adityauniversity.in',
    'CERT TEST STUDENT FOUR', UserRole.STUDENT, roll_number=custom_roll)

group_a = ClassModel.create(
    f'Cert Test A {suffix}', faculty.id, section_code='A',
    academic_year='2026-27', kind=KIND_PROCTOR)
group_b = ClassModel.create(
    f'Cert Test B {suffix}', faculty.id, section_code='B',
    academic_year='2026-27', kind=KIND_PROCTOR)

MemberModel.add_members(group_a.id, ['CERT001', 'CERT002'])
MemberModel.add_members(group_b.id, ['CERT001', 'CERT003'])

class_c = ClassModel.create(
    f'Cert Class C {suffix}', faculty.id, section_code=f'Z{suffix}',
    academic_year='2026-27', kind=KIND_CLASS)
class_d = ClassModel.create(
    f'Cert Class D {suffix}', faculty.id, section_code=f'Y{suffix}',
    academic_year='2026-27', kind=KIND_CLASS)
MemberModel.add_members(class_c.id, ['CERT001', 'CERT002'])
MemberModel.add_members(class_d.id, ['CERT002', 'CERT003'])

check('test faculty created', faculty.id > 0)
check('two proctor lists created',
      len(ClassModel.find_for_faculty(faculty.id, kind=KIND_PROCTOR)) == 2)
check('group A roster has two students',
      len(MemberModel.find_by_class(group_a.id)) == 2)
check('group B roster has two students',
      len(MemberModel.find_by_class(group_b.id)) == 2)

# The live VM copy carries the real list; the seeded harness does not, so this
# is a bonus check rather than a precondition.
live_group = ClassModel.find_by_id(125)
if live_group is not None:
    live_rolls = {m.roll_number for m in MemberModel.find_by_class(125)}
    check('live list 125 is still present', live_group.is_proctor_group)
    check('live list 125 still carries 26B21CS058',
          '26B21CS058' in live_rolls, sorted(live_rolls))

print()
print('=' * 70)
print('2. ACCESS')
print('=' * 70)

anonymous = app.test_client()
for path in ('/faculty/certificates', '/student/certificates'):
    response = anonymous.get(path)
    check(f'GET {path} redirects anonymous', response.status_code == 302,
          f'got {response.status_code}')

faculty_client = app.test_client()
login(faculty_client, faculty.email)
response = faculty_client.get('/faculty/certificates')
check('faculty Certificates page loads', response.status_code == 200,
      f'got {response.status_code}')
check('  -> it offers a create form', 'Create Certificate' in text(response))
check('  -> it lists the seeded proctor lists',
      str(group_a.id) in text(response) and str(group_b.id) in text(response))

student_client = app.test_client()
login(student_client, student1.email)
response = student_client.get('/student/certificates')
check('student Certificates page loads', response.status_code == 200,
      f'got {response.status_code}')

print()
print('=' * 70)
print('3. CREATE')
print('=' * 70)

title = f'Agile Certificate {suffix}'
response = post(faculty_client, '/faculty/certificates/new', {
    'group_ids': [str(group_a.id), str(group_b.id)],
    'title': title,
    'semester': '3-1',
    'due_date': (date.today() + timedelta(days=2)).isoformat(),
    'instructions': 'Upload the completion certificate.',
})
check('create redirects', response.status_code == 302,
      f'got {response.status_code}')

requirements = [
    r for r in CertificateModel.find_for_faculty(faculty.id)
    if r.title == title
]
check('one requirement per selected list', len(requirements) == 2,
      len(requirements))
req_a = next(r for r in requirements if r.group_id == group_a.id)
req_b = next(r for r in requirements if r.group_id == group_b.id)
check('  -> both carry the same semester and due date',
      req_a.semester == req_b.semester == '3-1'
      and req_a.due_date == req_b.due_date)
check('  -> each measures its own roster',
      req_a.group_members == 2 and req_b.group_members == 2)

# Re-posting the same form must not make a second round for either list.
response = post(faculty_client, '/faculty/certificates/new', {
    'group_ids': [str(group_a.id), str(group_b.id)],
    'title': title,
    'semester': '3-1',
    'due_date': (date.today() + timedelta(days=2)).isoformat(),
})
response = faculty_client.get(response.headers.get('Location', '/faculty/certificates'))
check('duplicate create makes no second round',
      len([r for r in CertificateModel.find_for_faculty(faculty.id)
           if r.title == title]) == 2)
check('  -> and says it was skipped', 'already exists' in text(response).lower(),
      text(response)[:200])

print()
print('=' * 70)
print('4. STUDENT UPLOAD')
print('=' * 70)

response = student_client.get('/student/certificates')
body = text(response)
check('student sees the certificate on both lists',
      body.count(title) == 2, body.count(title))
check('  -> status starts Pending', 'Pending' in body)

stored = []


def fake_store(file_storage):
    stored.append(file_storage.filename)
    index = len(stored)
    return {
        'original_filename': file_storage.filename,
        'stored_filename': f'stored-{index}.pdf',
        'file_path': f'2026/12/certificate-{index}.pdf',
        'file_type': 'pdf',
        'file_size': 14,
    }


import app.student.routes as student_routes  # noqa: E402

student_routes.validate_and_store = fake_store
student_routes.fetch_proof = lambda path: b'%PDF-1.4\n%%EOF'

response = upload(student_client, req_a.id, 'first.pdf')
check('upload succeeds', response.status_code == 200)
check('  -> row recorded', CertificateModel.submission_count(req_a.id) == 1,
      CertificateModel.submission_count(req_a.id))
check('  -> only the selected list is marked submitted',
      CertificateModel.submission_count(req_b.id) == 0)
check('  -> page now says Submitted', 'Submitted' in text(response))

response = student_client.get('/student/certificates')
check('reload still shows the upload', 'first.pdf' in text(response))

# Replace: one row, new filename, old object deleted.
deleted = []
student_routes.delete_proof = lambda path: deleted.append(path) or True
response = upload(student_client, req_a.id, 'second.pdf')
submission = CertificateModel.find_submission(req_a.id, student1.id)
check('replace keeps one row', CertificateModel.submission_count(req_a.id) == 1,
      CertificateModel.submission_count(req_a.id))
check('  -> filename is replaced', submission.original_filename == 'second.pdf',
      submission.original_filename)
check('  -> old object is deleted',
      '2026/12/certificate-1.pdf' in deleted, deleted)

# A failed validation must leave the previous submission alone.
student_routes.validate_and_store = lambda file_storage: (_ for _ in ()).throw(
    UploadError('Only PDF, JPG, JPEG and PNG proof documents are accepted.'))
response = upload(student_client, req_a.id, 'bad.txt', b'nope')
check('invalid upload is rejected with a message',
      'Only PDF' in text(response), text(response)[:160])
check('  -> previous file is untouched',
      CertificateModel.find_submission(req_a.id, student1.id).original_filename
      == 'second.pdf')

student_routes.validate_and_store = fake_store

print()
print('=' * 70)
print('5. PROCTOR VIEW AND EXCEL')
print('=' * 70)

response = faculty_client.get(f'/faculty/certificates/{req_a.id}')
body = text(response)
check('proctor detail loads', response.status_code == 200)
check('  -> shows the submitted student', 'CERT001' in body)
check('  -> shows the missing student', 'CERT002' in body)
check('  -> counts one submitted and one missing',
      '1 of 2 submitted' in body, 'count line missing')
check('  -> no Round Details panel', 'Round Details' not in body)
check('  -> edit opens in a dialog',
      'id="editCertificateModal"' in body
      and 'data-bs-target="#editCertificateModal"' in body)
check('  -> delete opens in a dialog',
      'id="deleteCertificateModal"' in body
      and 'data-bs-target="#deleteCertificateModal"' in body)

extra = CertificateModel.create_for_groups(
    [group_a], faculty.id, f'Cloud Certificate {suffix}',
    req_a.semester, due_date=req_a.due_date)[0]

response = faculty_client.get(f'/faculty/certificates/{req_a.id}/export')
check('Excel export downloads', response.status_code == 200,
      f'got {response.status_code}')
check('  -> as an xlsx attachment',
      'spreadsheetml.sheet' in response.headers.get('Content-Type', ''),
      response.headers.get('Content-Type', ''))

workbook = load_workbook(io.BytesIO(response.data))
check('  -> workbook is one proctor-list sheet',
      workbook.sheetnames == ['Certificates'],
      workbook.sheetnames)

sheet = workbook['Certificates']
info = {
    sheet.cell(row=row, column=1).value: sheet.cell(row=row, column=2).value
    for row in range(3, 9)
}
check('  -> names the proctor', info.get('Proctor') == faculty.name,
      info.get('Proctor'))
check('  -> carries the proctor contact',
      info.get('Proctor contact') == faculty.email,
      info.get('Proctor contact'))
check('  -> names the proctor list',
      info.get('Proctor list') == f'{group_a.name} - {group_a.section_code}',
      info.get('Proctor list'))
check('  -> shows the list strength', info.get('Strength') == 2,
      info.get('Strength'))
check('  -> shows the semester', info.get('Semester') == req_a.semester,
      info.get('Semester'))

headers = [sheet.cell(row=10, column=column).value for column in range(1, 7)]
check('  -> header is S.No, roll, name, certificates, total',
      headers == ['S.No', 'Roll Number', 'Name', title,
                  extra.title, 'Total Submitted'],
      headers)

check('  -> students are sorted by roll number',
      sheet['B11'].value == 'CERT001' and sheet['B12'].value == 'CERT002',
      (sheet['B11'].value, sheet['B12'].value))
check('  -> submitted cell is green',
      sheet['D11'].fill.fgColor.rgb.endswith('C6EFCE'),
      sheet['D11'].fill.fgColor.rgb)
check('  -> missing cell is red',
      sheet['D12'].fill.fgColor.rgb.endswith('FFC7CE'),
      sheet['D12'].fill.fgColor.rgb)
check('  -> second certificate is a missing column',
      sheet['E11'].value == 'Missing'
      and sheet['E11'].fill.fgColor.rgb.endswith('FFC7CE'),
      (sheet['E11'].value, sheet['E11'].fill.fgColor.rgb))
check('  -> total submitted counts each student',
      sheet['F11'].value == 1 and sheet['F12'].value == 0,
      (sheet['F11'].value, sheet['F12'].value))
check('  -> table uses Times New Roman',
      sheet['D10'].font.name == 'Times New Roman'
      and sheet['D11'].font.name == 'Times New Roman'
      and sheet['B11'].font.name == 'Times New Roman',
      (sheet['D10'].font.name, sheet['D11'].font.name,
       sheet['B11'].font.name))

response = faculty_client.get('/faculty/certificates/export-all')
check('overall Excel export downloads', response.status_code == 200,
      f'got {response.status_code}')
overall = load_workbook(io.BytesIO(response.data))
check('  -> splits the workbook by proctor list',
      overall.sheetnames == [
          f'{group_a.name} - {group_a.section_code}',
          f'{group_b.name} - {group_b.section_code}',
      ], overall.sheetnames)

sheet_a = overall[overall.sheetnames[0]]
headers_a = [sheet_a.cell(row=10, column=column).value
             for column in range(1, 7)]
check('  -> the first list keeps both certificate columns',
      headers_a == ['S.No', 'Roll Number', 'Name', title,
                    extra.title, 'Total Submitted'],
      headers_a)

sheet_b = overall[overall.sheetnames[1]]
headers_b = [sheet_b.cell(row=10, column=column).value
             for column in range(1, 6)]
check('  -> the other list gets its own headcount and columns',
      headers_b == ['S.No', 'Roll Number', 'Name', title,
                    'Total Submitted'],
      headers_b)
check('  -> each sheet carries its own list strength',
      sheet_a.cell(row=6, column=2).value == 2
      and sheet_b.cell(row=6, column=2).value == 2,
      (sheet_a.cell(row=6, column=2).value,
       sheet_b.cell(row=6, column=2).value))

CertificateModel.delete(extra.id)

other_faculty_client = app.test_client()
login(other_faculty_client, other_faculty.email)

print()
print('=' * 70)
print('6. CLASS AND BROAD AUDIENCES')
print('=' * 70)

class_title = f'Class Activity Certificate {suffix}'
response = post(faculty_client, '/faculty/certificates/new', {
    'audience_type': 'CLASS',
    'class_ids': [str(class_c.id), str(class_d.id)],
    'title': class_title,
    'semester': '3-1',
    'due_date': (date.today() + timedelta(days=2)).isoformat(),
})
check('a class round is created', response.status_code == 302,
      f'got {response.status_code}')
class_req = next(
    (row for row in CertificateModel.find_for_faculty(faculty.id)
     if row.title == class_title), None)
check('  -> one combined round, not one per class', class_req is not None)
check('  -> the combined audience de-duplicates the student in two classes',
      class_req.group_members == 3, class_req.group_members)
check('  -> both classes are held on the round', class_req.class_count == 2,
      class_req.class_count)
check('  -> a class student sees the round',
      class_req.id in {row.id for row in
                       CertificateModel.find_for_student(student1.id)})

response = upload(student_client, class_req.id, 'class-upload.pdf')
refreshed_class = CertificateModel.find_by_id(class_req.id)
check('a class student uploads once for both classes',
      refreshed_class.submitted_count == 1,
      refreshed_class.submitted_count)
breakdown = CertificateModel.class_breakdown(refreshed_class)
check('  -> the breakdown is class-wise',
      len(breakdown) == 2
      and sum(item['members'] for item in breakdown) == 4
      and sum(item['submitted'] for item in breakdown) == 1,
      [(item['group'].name, item['members'], item['submitted'])
       for item in breakdown])

response = faculty_client.get(
    f'/faculty/certificates/{class_req.id}')
body = text(response)
check('class detail page shows the class-wise breakdown',
      'Class-wise Breakdown' in body
      and class_c.name in body and class_d.name in body)

response = faculty_client.get(
    f'/faculty/certificates/{class_req.id}/export')
class_book = load_workbook(io.BytesIO(response.data))
check('the class round exports one sheet per class',
      class_book.sheetnames == [
          sheet_label(class_c),
          sheet_label(class_d),
      ], class_book.sheetnames)
check('  -> each class sheet carries its own strength',
      class_book[class_book.sheetnames[0]].cell(row=6, column=2).value == 2
      and class_book[class_book.sheetnames[1]].cell(row=6, column=2).value == 2,
      [class_book[name].cell(row=6, column=2).value
       for name in class_book.sheetnames])

# A coordinator is the effective coordinator of an event. That assignment is
# what lets them create a section round, without a second approval step.
event = EventModel.create(f'Cert Activity {suffix}', coordinator_id=faculty.id)
section_title = f'Section Certificate {suffix}'
response = post(faculty_client, '/faculty/certificates/new', {
    'audience_type': 'SECTION',
    'section_code': class_c.section_code,
    'event_id': str(event.id),
    'title': section_title,
    'semester': '3-1',
})
check('a coordinator can create a section round',
      response.status_code == 302, f'got {response.status_code}')
section_req = next(
    (row for row in CertificateModel.find_for_faculty(faculty.id)
     if row.title == section_title), None)
check('  -> the section roster is the union of its classes',
      section_req is not None and section_req.group_members == 2,
      section_req.group_members if section_req else None)
check('  -> the activity is recorded on the round',
      section_req.event_name == event.name, section_req.event_name)

# An uploaded roll list may contain a roll that has no account yet. It stays on
# the roster as Not provisioned rather than disappearing from the count.
custom_title = f'Roll List Certificate {suffix}'
rolls_csv = f'{custom_roll}\n{unknown_roll}\n'.encode()
response = faculty_client.post(
    '/faculty/certificates/new',
    data={
        '_csrf_token': csrf(faculty_client),
        'audience_type': 'CUSTOM',
        'event_id': str(event.id),
        'title': custom_title,
        'semester': '3-1',
        'rolls_file': (io.BytesIO(rolls_csv), 'rolls.csv'),
    },
    content_type='multipart/form-data',
)
check('a coordinator can create a roll-list round',
      response.status_code == 302, f'got {response.status_code}')
custom_req = next(
    (row for row in CertificateModel.find_for_faculty(faculty.id)
     if row.title == custom_title), None)
check('  -> both the known and unknown roll are on the audience',
      custom_req is not None and custom_req.group_members == 2,
      custom_req.group_members if custom_req else None)
custom_rows = CertificateModel.roster(custom_req)
check('  -> the unknown roll is marked Not provisioned',
      any(row.student_name == 'Not provisioned'
          and row.roll_number == unknown_roll for row in custom_rows))
check('  -> the known roll is linked to the student',
      any(row.student_id == student4.id for row in custom_rows))

# The HOD may act for the department without attaching an activity.
hod = UserModel.create(
    f'test-hod-{suffix}', f'cert.hod.{suffix}@adityauniversity.in',
    'CERT TEST HOD', UserRole.HOD, department='CSE')
hod_client = app.test_client()
login(hod_client, hod.email)
response = hod_client.get('/faculty/certificates')
check('the HOD page offers the broad audiences',
      'All department students' in text(response)
      and 'Whole timetable section' in text(response))
department_title = f'Department Certificate {suffix}'
response = post(hod_client, '/faculty/certificates/new', {
    'audience_type': 'DEPARTMENT',
    'department': 'CSE',
    'title': department_title,
    'semester': '3-1',
})
check('the HOD creates a department round without an activity',
      response.status_code == 302, f'got {response.status_code}')
department_req = next(
    (row for row in CertificateModel.find_for_faculty(
        hod.id, is_hod=True) if row.title == department_title), None)
check('  -> it covers the department students',
      department_req is not None and department_req.group_members >= 3,
      department_req.group_members if department_req else None)

# A plain lecturer who is neither the HOD nor a coordinator cannot create a
# broad round, even by posting the hidden audience type.
response = post(other_faculty_client, '/faculty/certificates/new', {
    'audience_type': 'SECTION',
    'section_code': class_c.section_code,
    'title': f'Not Allowed {suffix}',
    'semester': '3-1',
})
check('a plain lecturer cannot create a section round',
      response.status_code == 403, f'got {response.status_code}')

response = other_faculty_client.get(
    f'/faculty/certificates/{class_req.id}')
check("another class teacher cannot open a class they do not own",
      response.status_code == 403, f'got {response.status_code}')

# The same plain lecturer cannot seed a class round by posting a class id that
# was never offered to them.
response = post(other_faculty_client, '/faculty/certificates/new', {
    'audience_type': 'CLASS',
    'class_ids': [str(class_c.id)],
    'title': f'Not My Class {suffix}',
    'semester': '3-1',
})
check('a class id outside the picker is refused',
      response.status_code == 403, f'got {response.status_code}')

print()
print('=' * 70)
print('7. OWNERSHIP')
print('=' * 70)

submission = CertificateModel.find_submission(req_a.id, student1.id)
other_student = app.test_client()
login(other_student, student2.email)
response = other_student.get(
    f'/student/certificates/submissions/{submission.id}/download')
check("another student cannot download someone else's file",
      response.status_code == 404, f'got {response.status_code}')

response = upload(other_student, req_a.id, 'student2.pdf')
check('the second student can upload to the same round',
      CertificateModel.submission_count(req_a.id) == 2,
      CertificateModel.submission_count(req_a.id))

# Removing a student from the list must also remove them from the round's
# denominator, rather than leaving a submission counted against a roster they
# are no longer on.
member2 = next(m for m in MemberModel.find_by_class(group_a.id)
               if m.roll_number == 'CERT002')
MemberModel.delete_member(member2.id)
refreshed = CertificateModel.find_by_id(req_a.id)
check('a removed student leaves the roster count',
      refreshed.group_members == 1, refreshed.group_members)
check('  -> and their old submission no longer counts as submitted',
      refreshed.submitted_count == 1, refreshed.submitted_count)
check('  -> without deleting the submission record',
      CertificateModel.find_submission(req_a.id, student2.id) is not None)

outsider = app.test_client()
login(outsider, student3.email)
before_outsider = CertificateModel.submission_count(req_a.id)
response = upload(outsider, req_a.id)
check('a student not on the list cannot upload to it',
      response.status_code == 404, f'got {response.status_code}')
check('  -> and no row was written',
      CertificateModel.submission_count(req_a.id) == before_outsider)

other_faculty_client = app.test_client()
login(other_faculty_client, other_faculty.email)
response = other_faculty_client.get(f'/faculty/certificates/{req_a.id}')
check("another faculty cannot open someone else's certificate",
      response.status_code == 403, f'got {response.status_code}')

print()
print('=' * 70)
print('7. DEADLINE AND DELETE')
print('=' * 70)

CertificateModel.update(req_a.id, req_a.title, req_a.semester,
                        req_a.instructions or '',
                        date.today() - timedelta(days=1))
response = upload(student_client, req_a.id, 'late.pdf')
check('upload after the due date is refused',
      'deadline' in text(response).lower(), text(response)[:160])
check('  -> the earlier file is retained',
      CertificateModel.find_submission(req_a.id, student1.id).original_filename
      == 'second.pdf')

extended = date.today() + timedelta(days=2)
response = post(faculty_client, f'/faculty/certificates/{req_a.id}/edit', {
    'title': req_a.title,
    'semester': req_a.semester,
    'due_date': extended.isoformat(),
    'instructions': req_a.instructions or '',
})
check('a proctor can extend the deadline',
      response.status_code == 302
      and CertificateModel.find_by_id(req_a.id).due_date == extended,
      f'got {response.status_code}')
response = upload(student_client, req_a.id, 'extended.pdf')
check('  -> and the student can upload again',
      CertificateModel.find_submission(req_a.id, student1.id).original_filename
      == 'extended.pdf', text(response)[:160])

response = post(faculty_client,
                f'/faculty/certificates/{req_a.id}/delete', {})
response = faculty_client.get(response.headers.get('Location', '/faculty/certificates'))
check('a round with submissions cannot be deleted',
      CertificateModel.find_by_id(req_a.id) is not None)
check('  -> and says why', 'cannot be deleted' in text(response).lower())

# A round with no submissions can be deleted.
response = post(faculty_client,
                f'/faculty/certificates/{req_b.id}/delete', {})
check('an empty round can be deleted',
      CertificateModel.find_by_id(req_b.id) is None)
check('  -> its submissions were none',
      CertificateModel.submission_count(req_b.id) == 0)

response = upload(student_client, req_a.id, 'late.pdf')
check('deleted list no longer appears for the student', req_b.id not in {
    r.id for r in CertificateModel.find_for_student(student1.id)})

print()
print('=' * 70)
print('8. NAVIGATION AND PERMISSIONS')
print('=' * 70)

response = faculty_client.get('/faculty/certificates')
body = text(response)
check('faculty sidebar links to Certificates',
      '/faculty/certificates' in body)
check('certificates page offers the overall export',
      'Download Overall Excel' in body
      and '/faculty/certificates/export-all' in body)

response = faculty_client.get('/faculty/certificates/export-all')
one_list = load_workbook(io.BytesIO(response.data))
check('overall export carries every audience as its own sheet',
      {
          sheet_label(class_c),
          sheet_label(class_d),
          f'{group_a.name} - {group_a.section_code}',
          f'Section {class_c.section_code}',
          'Uploaded roll list (2 students)',
      } <= set(one_list.sheetnames), one_list.sheetnames)

response = student_client.get('/student/dashboard')
body = text(response)
check('student sidebar links to Certificates',
      '/student/certificates' in body)

with app.test_request_context():
    from flask import url_for
    endpoints = {rule.endpoint for rule in app.url_map.iter_rules()}
    expected = {
        'student.certificates', 'student.upload_certificate',
        'student.download_certificate',
        'faculty.certificates', 'faculty.create_certificates',
        'faculty.certificate_detail', 'faculty.update_certificate',
        'faculty.delete_certificate', 'faculty.export_certificates',
        'faculty.export_all_certificates',
        'faculty.download_certificate',
    }
    check('every certificate endpoint is registered',
          expected <= endpoints, sorted(expected - endpoints))
    url_args = {
        'student.certificates': {},
        'student.upload_certificate': {'requirement_id': 1},
        'student.download_certificate': {'submission_id': 1},
        'faculty.certificates': {},
        'faculty.create_certificates': {},
        'faculty.certificate_detail': {'requirement_id': 1},
        'faculty.update_certificate': {'requirement_id': 1},
        'faculty.delete_certificate': {'requirement_id': 1},
        'faculty.export_certificates': {'requirement_id': 1},
        'faculty.export_all_certificates': {},
        'faculty.download_certificate': {'submission_id': 1},
    }
    for endpoint, args in url_args.items():
        check(f'  -> {endpoint} builds a URL',
              bool(url_for(endpoint, **args)))

print()
print('=' * 70)
print('RESULT')
print('=' * 70)
print(f'{len(passes)} passed, {len(failures)} failed')
for failure in failures:
    print(f'  FAILED: {failure}')

sys.exit(1 if failures else 0)
