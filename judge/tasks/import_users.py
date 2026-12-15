import csv
import datetime
import io
import unicodedata

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from celery import shared_task
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from judge.models import Profile, Language, Organization
from judge.utils.celery import Progress
from judge.validators import validate_username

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
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
# Formatting that reaches far down makes openpyxl walk up to ~1M blank rows.
# After this many blank rows in a row the sheet is taken to have ended...
XLSX_MAX_EMPTY_RUN = 1000
# ...but this many more rows are still checked, so data after a long gap is
# reported instead of being dropped silently.
XLSX_LOOKAHEAD_ROWS = 20000
# Non-empty rows scanned at most (users plus notes/totals rows).
XLSX_MAX_SCANNED_ROWS = 2 * MAX_ROWS
MAX_REPORTED_PROBLEMS = 5

# Passwords are kept exactly as typed: no trimming, no Unicode normalisation.
RAW_FIELDS = {"password"}
# Columns where a number cell is refused: Excel drops leading zeros (0123).
TEXT_ONLY_FIELDS = {"username", "password"}
# Database limits of auth.User.
FIELD_MAX_LENGTH = {"username": 150, "name": 150, "school": 150, "email": 254}
# Rows whose username starts with this are notes, e.g. the sample's example.
COMMENT_PREFIX = "#"

# Example row for the downloadable Excel sample; skipped on import.
xlsx_example = [
    COMMENT_PREFIX + "hs_nguyenvana",
    "MatKhau@123",
    "Nguyễn Văn An",
    "THPT Chuyên Hà Nội - Amsterdam",
    "an.nguyen@example.com",
    "lop10tin&clb-tin",
]


class ImportFileError(Exception):
    """The uploaded file cannot be imported; the message is shown to the admin
    as plain text (it may quote cell values)."""


class _CellTypeError(Exception):
    pass


def _unreadable():
    return ImportFileError(
        _("The file cannot be read. Save it again as .xlsx (Excel) or CSV UTF-8.")
    )


def _too_many_rows():
    return ImportFileError(
        _(
            "The file has more than %(limit)d users. Split it into several "
            "files of at most %(limit)d users and import them one by one."
        )
        % {"limit": MAX_ROWS}
    )


def _shorten(items):
    shown = ", ".join(items[:MAX_REPORTED_PROBLEMS])
    if len(items) > MAX_REPORTED_PROBLEMS:
        shown += ", …"
    return shown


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
        username = cur_dict["username"]
        if username and not username.startswith(COMMENT_PREFIX):
            res.append(cur_dict)
            if len(res) > MAX_ROWS:
                raise _too_many_rows()
    return res


def _decode_csv(raw):
    # Excel saves "CSV UTF-8" with a BOM; plain "CSV" on Vietnamese Windows
    # uses code page 1258 (tones as combining marks, composed later by NFC).
    # Both strictly: a guessed wrong character in a password locks a student
    # out without anyone noticing.
    for encoding in ("utf-8-sig", "cp1258"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise _unreadable()


def csv_to_dict(csv_file):
    text = _decode_csv(csv_file.read())
    try:
        return _rows_to_dict(list(csv.reader(io.StringIO(text, newline=""))))
    except csv.Error:
        raise _unreadable()


def _cell_to_str(value, text_only=False):
    """Text of a cell as the admin typed it. Raises _CellTypeError for values
    whose text Excel may have changed: dates, long or decimal numbers, and any
    number in a text-only column (leading zeros are gone)."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)) and text_only:
        raise _CellTypeError
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        # Numbers typed in a General cell come back as 123.0. Beyond 15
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
    gap_start = None
    for number, values in enumerate(sheet.iter_rows(values_only=True), start=1):
        if _is_empty(values):
            empty_run += 1
            if rows and gap_start is None and empty_run >= XLSX_MAX_EMPTY_RUN:
                gap_start = number - empty_run + 1
            if gap_start is not None and number - gap_start >= XLSX_LOOKAHEAD_ROWS:
                break
            continue
        if gap_start is not None:
            raise ImportFileError(
                _(
                    "Rows %(start)d to %(end)d are empty and there is more data "
                    "below them. Delete the empty rows and re-upload."
                )
                % {"start": gap_start, "end": number - 1}
            )
        empty_run = 0
        rows.append((number, values))
        if len(rows) > XLSX_MAX_SCANNED_ROWS:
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
    header = []
    for value in rows[0][1]:
        try:
            header.append(_cell_to_str(value).strip())
        except _CellTypeError:
            header.append("")
    while header and not header[-1]:
        header.pop()
    width = len(header)
    columns = [h.lower() for h in header]

    table = [header]
    problems = []
    for number, values in rows[1:]:
        row = []
        for i in range(width):
            value = values[i] if i < len(values) else None
            try:
                row.append(_cell_to_str(value, columns[i] in TEXT_ONLY_FIELDS))
            except _CellTypeError:
                row.append("")
                if columns[i] in fields:
                    problems.append((number, header[i]))
        table.append(row)

    if problems:
        cells = [
            _("row %(row)d (%(column)s)") % {"row": r, "column": c} for r, c in problems
        ]
        raise ImportFileError(
            _(
                "Some cells hold a date or a number that Excel may have "
                "changed: %(cells)s. Format these columns as Text, type the "
                "values again and re-upload."
            )
            % {"cells": _shorten(cells)}
        )
    return _rows_to_dict(table)


def file_to_dict(uploaded_file):
    if (getattr(uploaded_file, "size", 0) or 0) > MAX_UPLOAD_BYTES:
        raise ImportFileError(
            _("The file is larger than %(size)d MB.")
            % {"size": MAX_UPLOAD_BYTES // (1024 * 1024)}
        )
    name = (getattr(uploaded_file, "name", "") or "").lower()
    if name.endswith(".xlsx"):
        return xlsx_to_dict(uploaded_file)
    return csv_to_dict(uploaded_file)


def is_valid_username(username):
    """Same rule as registration and social auth: Latin letters (with
    Vietnamese accents), digits and _; Cyrillic/Greek look-alikes refused."""
    try:
        validate_username(username)
    except ValidationError:
        return False
    return True


def username_key(username):
    """What the database treats as the same username: MariaDB's
    utf8mb4_general_ci ignores case and most accents. Folding a little more
    than the collation only makes the checks stricter."""
    decomposed = unicodedata.normalize(
        "NFD", username.replace("đ", "d").replace("Đ", "D")
    )
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return stripped.casefold()


def _existing_usernames(usernames):
    """username_key() of those among these usernames that already have an
    account; the lookup itself is case- and accent-insensitive."""
    if not usernames:
        return set()
    found = User.objects.filter(username__in=list(usernames)).values_list(
        "username", flat=True
    )
    return {username_key(name) for name in found}


def validate_users(users):
    """Check the rows before anything is imported; raises ImportFileError
    listing what to fix. New accounts must come with a password (there is no
    default one); existing accounts may leave it empty to keep theirs."""
    invalid = [u["username"] for u in users if not is_valid_username(u["username"])]
    if invalid:
        raise ImportFileError(
            _(
                "Invalid usernames (use only letters, digits and _): %(users)s. "
                "Fix them and re-upload."
            )
            % {"users": _shorten(invalid)}
        )

    groups = {}
    for u in users:
        groups.setdefault(username_key(u["username"]), []).append(u["username"])
    duplicates = [" = ".join(names) for names in groups.values() if len(names) > 1]
    if duplicates:
        raise ImportFileError(
            _(
                "Some usernames appear more than once (letter case and accents "
                "do not make them different): %(users)s. Give each student a "
                "different username and re-upload."
            )
            % {"users": _shorten(duplicates)}
        )

    too_long = []
    for u in users:
        for field, limit in FIELD_MAX_LENGTH.items():
            if len(u[field]) > limit:
                too_long.append(
                    _("%(user)s (%(column)s, max %(limit)d)")
                    % {"user": u["username"], "column": field, "limit": limit}
                )
    if too_long:
        raise ImportFileError(
            _("Some values are too long: %(cells)s. Shorten them and re-upload.")
            % {"cells": _shorten(too_long)}
        )

    missing = [u["username"] for u in users if not u["password"]]
    existing = _existing_usernames(missing)
    new = [name for name in missing if username_key(name) not in existing]
    if new:
        raise ImportFileError(
            _(
                "New accounts need a password: %(users)s. Fill in the password "
                "column for them and re-upload."
            )
            % {"users": _shorten(new)}
        )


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
                    "Only the first sheet (users) is read. Keep the header row "
                    "and fill in from row 3. Rows whose username starts with # "
                    "are skipped, like the example in row 2. Save as .xlsx."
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


def _import_row(row, existing, muted, lock_display_name):
    """Import one row; returns its log text (without the leading number)."""
    username = row["username"]
    pwd = row["password"]
    if not pwd and username_key(username) not in existing:
        return "Missing password for a new account, skipped"

    log = ""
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
        log += "Create new - "
    else:
        log += "Edit - "
        profile.mute = muted

    if pwd:
        user.set_password(pwd)

    if row.get("name"):
        user.first_name = row["name"]

    # Only ever lock, and only rows that set the name: re-importing without
    # the option must not unlock names locked earlier, and a row without a
    # name must not freeze an empty or self-chosen name.
    if lock_display_name and row.get("name") and not profile.lock_display_name:
        profile.lock_display_name = True
        log += "Name locked - "

    if row.get("school"):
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
            log += "Added to " + ", ".join(added_orgs) + " - "

    if row["email"]:
        user.email = row["email"]

    user.save()
    profile.save()
    return log + "Saved"


@shared_task(bind=True)
def import_users(self, users, profile_id=None, muted=True, lock_display_name=False):
    log = ""
    processed_count = 0
    try:
        existing = _existing_usernames(
            {row["username"] for row in users if not row["password"]}
        )
        with Progress(self, len(users), stage="Importing users") as progress:
            for i, row in enumerate(users):
                username = row["username"]
                if not is_valid_username(username):
                    log += username + ": Invalid username\n"
                    continue

                cur_log = f"{i + 1}. {username}: "
                try:
                    with transaction.atomic():
                        result = _import_row(row, existing, muted, lock_display_name)
                except Exception as e:
                    # One bad row must not stop the rest of the import.
                    result = f"Error ({type(e).__name__}), skipped"
                else:
                    if result.endswith("Saved"):
                        processed_count += 1
                log += cur_log + result + "\n"
                progress.did(1)
        log += "FINISH"
    finally:
        # Store the log even when the import stops part-way.
        if profile_id:
            cache_key = f"import_users_log_{profile_id}"
            cache.set(cache_key, log, timeout=3600)  # Cache for 1 hour

    return processed_count
