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
    ClassModel, MemberModel, KIND_PROCTOR,
)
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

group_a = ClassModel.create(
    f'Cert Test A {suffix}', faculty.id, section_code='A',
    academic_year='2026-27', kind=KIND_PROCTOR)
group_b = ClassModel.create(
    f'Cert Test B {suffix}', faculty.id, section_code='B',
    academic_year='2026-27', kind=KIND_PROCTOR)

MemberModel.add_members(group_a.id, ['CERT001', 'CERT002'])
MemberModel.add_members(group_b.id, ['CERT001', 'CERT003'])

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

print()
print('=' * 70)
print('6. OWNERSHIP')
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
check('overall export with one list stays a single sheet',
      one_list.sheetnames == [
          f'{group_a.name} - {group_a.section_code}',
      ], one_list.sheetnames)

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
