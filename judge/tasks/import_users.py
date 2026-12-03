import csv
import datetime
import io
import re
import unicodedata

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.utils.translation import gettext as _

from celery import shared_task
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from judge.models import Profile, Language, Organization
from judge.utils.celery import Progress

fields = ["username", "password", "name", "school", "email", "organizations"]
descriptions = [
    "my_username(edit old one if exist)",
    "123456 (must have)",
    "Le Van A (can be empty)",
    "Le Quy Don (can be empty)",
    "email@email.com (can be empty)",
    "org1&org2&org3&... (can be empty - org slug in URL)",
]

MAX_ROWS = 5000
# Stop scanning a sheet after this many empty rows in a row: formatting that
# reaches far down makes openpyxl walk up to ~1M blank rows otherwise.
XLSX_MAX_EMPTY_RUN = 1000
MAX_REPORTED_PROBLEMS = 5

# Passwords are kept exactly as typed: no trimming, no Unicode normalisation.
RAW_FIELDS = {"password"}

# Example row for the downloadable Excel sample.
xlsx_example = [
    "hs_nguyenvana",
    "MatKhau@123",
    "Nguyễn Văn An",
    "THPT Chuyên Hà Nội - Amsterdam",
    "an.nguyen@example.com",
    "lop10tin&clb-tin",
]


class ImportFileError(Exception):
    """The uploaded file cannot be imported; the message is shown to the admin."""


class _CellTypeError(Exception):
    pass


def _unreadable():
    return ImportFileError(
        _("The file cannot be read. Save it again as .xlsx (Excel) or CSV UTF-8.")
    )


def _clean_text(field, value):
    if field in RAW_FIELDS:
        return value
    return unicodedata.normalize("NFC", value).strip()


def _rows_to_dict(rows):
    rows = iter(rows)
    try:
        header = next(rows)
    except StopIteration:
        return []
    header = [str(i).strip().lower() for i in header]

    if "username" not in header:
        return []

    res = []
    for row in rows:
        if len(row) != len(header):
            continue
        cur_dict = {i: "" for i in fields}
        for i in range(len(header)):
            if header[i] not in fields:
                continue
            cur_dict[header[i]] = _clean_text(header[i], row[i])
        if cur_dict["username"]:
            res.append(cur_dict)
            if len(res) > MAX_ROWS:
                raise _too_many_rows()
    return res


def _too_many_rows():
    return ImportFileError(
        _(
            "The file has more than %(limit)d users. Split it into several "
            "files of at most %(limit)d users and import them one by one."
        )
        % {"limit": MAX_ROWS}
    )


def _decode_csv(raw):
    # Excel saves "CSV UTF-8" with a BOM; plain "CSV" on Vietnamese Windows
    # uses code page 1258 (tones as combining marks, composed later by NFC).
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1258", errors="replace")


def csv_to_dict(csv_file):
    text = _decode_csv(csv_file.read())
    return _rows_to_dict(csv.reader(io.StringIO(text, newline="")))


def _cell_to_str(value):
    """Text of a cell as the admin typed it. Raises _CellTypeError for values
    whose text Excel has already changed (dates, long or decimal numbers)."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        # Numbers typed in a General cell come back as 123456.0. Beyond 15
        # digits Excel has already lost precision, so the text is unknown.
        if value.is_integer() and abs(value) < 1e15:
            return str(int(value))
        raise _CellTypeError
    if isinstance(value, (datetime.date, datetime.time, datetime.timedelta)):
        raise _CellTypeError
    return str(value)


def _is_empty(values):
    return all(v is None or (isinstance(v, str) and not v.strip()) for v in values)


def _read_sheet(sheet):
    """(row number, values) for each non-empty row of the sheet."""
    # Some generators write a stale <dimension>; in read-only mode openpyxl
    # would then silently skip rows and columns outside it.
    sheet.reset_dimensions()
    rows = []
    empty_run = 0
    for number, values in enumerate(sheet.iter_rows(values_only=True), start=1):
        if _is_empty(values):
            empty_run += 1
            if rows and empty_run >= XLSX_MAX_EMPTY_RUN:
                break
            continue
        empty_run = 0
        rows.append((number, values))
        # Header plus MAX_ROWS users at most.
        if len(rows) > MAX_ROWS + 1:
            raise _too_many_rows()
    return rows


def xlsx_to_dict(xlsx_file):
    """Read the first sheet of an .xlsx file. Returns [] if there is no
    username column; raises ImportFileError for anything to show the admin."""
    try:
        workbook = load_workbook(xlsx_file, read_only=True, data_only=True)
    except Exception:
        raise _unreadable()
    try:
        rows = _read_sheet(workbook.worksheets[0])
    except ImportFileError:
        raise
    except Exception:
        raise _unreadable()
    finally:
        workbook.close()

    if not rows:
        return []
    header_values = rows[0][1]
    header = []
    for value in header_values:
        try:
            header.append(_cell_to_str(value).strip())
        except _CellTypeError:
            header.append("")
    while header and not header[-1]:
        header.pop()
    width = len(header)
    known = [h.lower() in fields for h in header]

    table = [header]
    problems = []
    for number, values in rows[1:]:
        row = []
        for i in range(width):
            value = values[i] if i < len(values) else None
            try:
                row.append(_cell_to_str(value))
            except _CellTypeError:
                row.append("")
                if known[i]:
                    problems.append((number, header[i]))
        table.append(row)

    if problems:
        shown = ", ".join(
            _("row %(row)d (%(column)s)") % {"row": r, "column": c}
            for r, c in problems[:MAX_REPORTED_PROBLEMS]
        )
        if len(problems) > MAX_REPORTED_PROBLEMS:
            shown += ", …"
        raise ImportFileError(
            _(
                "Some cells hold a date or a number that Excel has changed: "
                "%(cells)s. Format these columns as Text, type the values "
                "again and re-upload."
            )
            % {"cells": shown}
        )
    return _rows_to_dict(table)


def check_new_users_have_passwords(users):
    """New accounts must come with a password; there is no default one.
    Existing accounts may leave it empty to keep their current password."""
    missing = [u["username"] for u in users if not u["password"]]
    if not missing:
        return
    existing = set(
        User.objects.filter(username__in=missing).values_list("username", flat=True)
    )
    new = [name for name in missing if name not in existing]
    if not new:
        return
    shown = ", ".join(new[:MAX_REPORTED_PROBLEMS])
    if len(new) > MAX_REPORTED_PROBLEMS:
        shown += ", …"
    raise ImportFileError(
        _(
            "New accounts need a password: %(users)s. Fill in the password "
            "column for them and re-upload."
        )
        % {"users": shown}
    )


def file_to_dict(uploaded_file):
    name = (getattr(uploaded_file, "name", "") or "").lower()
    if name.endswith(".xlsx"):
        return xlsx_to_dict(uploaded_file)
    return csv_to_dict(uploaded_file)


def _xlsx_guide():
    return [
        (
            "username",
            _("Required"),
            _(
                "Login name: unaccented letters, digits and _. An existing "
                "username is updated instead of created."
            ),
        ),
        (
            "password",
            _("Required for new accounts"),
            _(
                "Password, kept exactly as typed. Required for new accounts; "
                "empty keeps the password of an existing account."
            ),
        ),
        ("name", _("Optional"), _("Full name, Vietnamese with accents is fine.")),
        ("school", _("Optional"), _("School or unit.")),
        ("email", _("Optional"), _("Email address.")),
        (
            "organizations",
            _("Optional"),
            _(
                "Group slugs from the URL, several joined by &, for example "
                "lop10tin&clb-tin."
            ),
        ),
    ]


def sample_xlsx_bytes():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "users"
    sheet.append(fields)
    sheet.append(xlsx_example)
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="1F6FB2")
    for cell in sheet[1]:
        cell.font = header_font
        cell.fill = header_fill
    # Every column as Text, so Excel keeps 0123, long numbers and dates as typed.
    for column in "ABCDEF":
        for row in range(2, 1001):
            sheet[f"{column}{row}"].number_format = "@"
    for column, width in zip("ABCDEF", (20, 16, 26, 32, 28, 26)):
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes = "A2"

    guide = workbook.create_sheet(str(_("Guide"))[:31])
    guide.append([str(_("Column")), str(_("Requirement")), str(_("Notes"))])
    for cell in guide[1]:
        cell.font = Font(bold=True)
    for row in _xlsx_guide():
        guide.append([str(v) for v in row])
    guide.append([])
    guide.append(
        [
            "",
            "",
            str(
                _(
                    "Only the first sheet (users) is read. Keep the header row, "
                    "delete the example row and fill in from row 2. Save as .xlsx."
                )
            ),
        ]
    )
    guide.column_dimensions["A"].width = 16
    guide.column_dimensions["B"].width = 16
    guide.column_dimensions["C"].width = 90

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def is_valid_username(username):
    match = re.match(r"\w+", username)
    return match is not None and match.group() == username


@shared_task(bind=True)
def import_users(self, users, profile_id=None, muted=True, lock_display_name=False):
    log = ""
    processed_count = 0

    with Progress(self, len(users), stage="Importing users") as progress:
        for i, row in enumerate(users):
            cur_log = str(i + 1) + ". "

            username = row["username"]
            if not is_valid_username(username):
                log += username + ": Invalid username\n"
                continue

            cur_log += username + ": "
            pwd = row["password"]
            if not pwd and not User.objects.filter(username=username).exists():
                log += cur_log + "Missing password for a new account, skipped\n"
                progress.did(1)
                continue
            user, created = User.objects.get_or_create(
                username=username,
                defaults={
                    "is_active": True,
                },
            )
            profile, _profile_created = Profile.objects.get_or_create(
                user=user,
                defaults={
                    "language": Language.get_python3(),
                    "timezone": settings.DEFAULT_USER_TIME_ZONE,
                    "mute": muted,
                },
            )

            if created:
                cur_log += "Create new - "
            else:
                cur_log += "Edit - "
                profile.mute = muted

            # Only ever lock: re-importing without the option must not unlock
            # names locked earlier (by an import or by hand in the admin).
            if lock_display_name and not profile.lock_display_name:
                profile.lock_display_name = True
                cur_log += "Name locked - "

            if pwd:
                user.set_password(pwd)

            if "name" in row.keys() and row["name"]:
                user.first_name = row["name"]

            if "school" in row.keys() and row["school"]:
                user.last_name = row["school"]

            if row["organizations"]:
                orgs = row["organizations"].split("&")
                added_orgs = []
                for o in orgs:
                    try:
                        org = Organization.objects.get(slug=o)
                        profile.organizations.add(org)
                        added_orgs.append(org.name)
                    except Organization.DoesNotExist:
                        continue
                if added_orgs:
                    cur_log += "Added to " + ", ".join(added_orgs) + " - "

            if row["email"]:
                user.email = row["email"]

            user.save()
            profile.save()
            processed_count += 1
            cur_log += "Saved\n"
            log += cur_log
            progress.did(1)

    log += "FINISH"

    # Store the log in cache if a profile_id was provided
    if profile_id:
        cache_key = f"import_users_log_{profile_id}"
        cache.set(cache_key, log, timeout=3600)  # Cache for 1 hour

    return processed_count
