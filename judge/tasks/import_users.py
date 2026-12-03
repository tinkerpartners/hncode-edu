import csv
import io
import re
import unicodedata
import zipfile

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache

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

XLSX_MAX_ROWS = 5000

# Example row and per-column help for the downloadable Excel sample.
xlsx_example = [
    "hs_nguyenvana",
    "MatKhau@123",
    "Nguyễn Văn An",
    "THPT Chuyên Hà Nội - Amsterdam",
    "an.nguyen@example.com",
    "lop10tin&clb-tin",
]
xlsx_guide = [
    (
        "username",
        "Bắt buộc",
        "Tên đăng nhập: chỉ chữ cái không dấu, số, dấu _. "
        "Nếu đã có tài khoản này thì tài khoản sẽ được cập nhật.",
    ),
    (
        "password",
        "Nên có",
        "Mật khẩu. Để trống: tài khoản mới nhận mật khẩu lqdoj, "
        "tài khoản cũ giữ mật khẩu cũ.",
    ),
    ("name", "Không bắt buộc", "Họ và tên hiển thị, gõ tiếng Việt có dấu bình thường."),
    ("school", "Không bắt buộc", "Trường/đơn vị."),
    ("email", "Không bắt buộc", "Địa chỉ email."),
    (
        "organizations",
        "Không bắt buộc",
        "Mã nhóm (slug trong URL), nhiều nhóm nối "
        "bằng dấu &, ví dụ: lop10tin&clb-tin.",
    ),
]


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
            cur_dict[header[i]] = row[i]
        if cur_dict["username"]:
            res.append(cur_dict)
    return res


def _decode_csv(raw):
    # Excel saves "CSV UTF-8" with a BOM; plain "CSV" on Vietnamese Windows
    # uses code page 1258. Try UTF-8 first so correct files stay exact.
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        # cp1258 stores tones as combining marks; compose them again.
        return unicodedata.normalize("NFC", raw.decode("cp1258", errors="replace"))


def csv_to_dict(csv_file):
    text = _decode_csv(csv_file.read())
    return _rows_to_dict(csv.reader(io.StringIO(text, newline="")))


def _cell_to_str(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        # Numeric passwords/usernames typed in Excel come back as 123456.0.
        return str(int(value))
    return str(value).strip()


def xlsx_to_dict(xlsx_file):
    """Read the first sheet of an .xlsx file. Returns [] if the file is not a
    readable workbook or has no username column."""
    try:
        workbook = load_workbook(xlsx_file, read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, OSError, ValueError):
        return []
    try:
        sheet = workbook.worksheets[0]
        rows = []
        width = None
        for values in sheet.iter_rows(values_only=True):
            row = [_cell_to_str(v) for v in values]
            if width is None:
                # Header decides the width; drop trailing empty header cells.
                while row and not row[-1]:
                    row.pop()
                width = len(row)
            else:
                if not any(row):
                    continue
                row = (row + [""] * width)[:width]
            rows.append(row)
            if len(rows) > XLSX_MAX_ROWS:
                break
        return _rows_to_dict(rows)
    finally:
        workbook.close()


def file_to_dict(uploaded_file):
    name = (getattr(uploaded_file, "name", "") or "").lower()
    if name.endswith(".xlsx"):
        return xlsx_to_dict(uploaded_file)
    return csv_to_dict(uploaded_file)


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
    # Keep usernames/passwords as text so Excel does not turn 0123 into 123.
    for column in ("A", "B"):
        for row in range(2, 1001):
            sheet[f"{column}{row}"].number_format = "@"
    for column, width in zip("ABCDEF", (20, 16, 26, 32, 28, 26)):
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes = "A2"

    guide = workbook.create_sheet("Huong dan")
    guide.append(["Cột", "Yêu cầu", "Ghi chú"])
    for cell in guide[1]:
        cell.font = Font(bold=True)
    for row in xlsx_guide:
        guide.append(list(row))
    guide.append([])
    guide.append(
        [
            "",
            "",
            "Chỉ trang tính đầu tiên (users) được đọc. Giữ nguyên dòng tiêu đề, "
            "xóa dòng ví dụ rồi điền từ dòng 2. Lưu dưới dạng .xlsx.",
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
            user, created = User.objects.get_or_create(
                username=username,
                defaults={
                    "is_active": True,
                },
            )
            profile, _ = Profile.objects.get_or_create(
                user=user,
                defaults={
                    "language": Language.get_python3(),
                    "timezone": settings.DEFAULT_USER_TIME_ZONE,
                    "mute": muted,
                    "lock_display_name": lock_display_name,
                },
            )

            if created:
                cur_log += "Create new - "
            else:
                cur_log += "Edit - "
                profile.mute = muted
                profile.lock_display_name = lock_display_name

            if pwd:
                user.set_password(pwd)
            elif created:
                user.set_password("lqdoj")
                cur_log += "Missing password, set password = lqdoj - "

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
