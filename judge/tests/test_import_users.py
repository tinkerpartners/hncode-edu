"""Import users page: Excel (.xlsx) upload, CSV encodings, and the
"lock full name" option that stops imported users from renaming themselves.
"""

import datetime
import io
import json
import unicodedata
import zipfile
from unittest import mock

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from judge.forms import UserForm
from judge.models import Language, Profile
from judge.tasks import import_users as import_task

VN_NAME = "Nguyễn Thị Ánh Tuyết"
VN_SCHOOL = "THPT Chuyên Hà Nội - Amsterdam"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def make_xlsx(rows):
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def rewrite_sheet(data, change):
    """Rewrite xl/worksheets/sheet1.xml inside an .xlsx with change(bytes)."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w") as dst:
        for item in src.infolist():
            content = src.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                content = change(content)
            dst.writestr(item, content)
    return out.getvalue()


def make_user(username, **kw):
    user = User.objects.create_user(username, f"{username}@x.com", "pw", **kw)
    Profile.objects.get_or_create(
        user=user, defaults={"language": Language.objects.first()}
    )
    return user


def run_import(users, **kwargs):
    with mock.patch.object(import_task.import_users, "update_state"):
        return import_task.import_users(users, **kwargs)


class ReadXlsxTest(TestCase):
    def test_reads_vietnamese_names_and_numeric_cells(self):
        data = make_xlsx(
            [
                ["Username", "password", "name", "school", "email", "organizations"],
                ["hs01", "0123", VN_NAME, VN_SCHOOL, None, "lop10&clb"],
                [None, None, None, None, None, None],
                ["hs02", "abc", "Đặng Văn Đức", None, "d@x.com", None],
            ]
        )
        users = import_task.xlsx_to_dict(io.BytesIO(data))
        self.assertEqual(len(users), 2)
        self.assertEqual(users[0]["username"], "hs01")
        self.assertEqual(users[0]["password"], "0123")
        self.assertEqual(users[0]["name"], VN_NAME)
        self.assertEqual(users[0]["school"], VN_SCHOOL)
        self.assertEqual(users[0]["email"], "")
        self.assertEqual(users[0]["organizations"], "lop10&clb")
        self.assertEqual(users[1]["name"], "Đặng Văn Đức")
        self.assertEqual(users[1]["school"], "")

    def test_partial_columns_and_trailing_empty_header(self):
        data = make_xlsx([["username", "name", None], ["hs03", VN_NAME]])
        users = import_task.xlsx_to_dict(io.BytesIO(data))
        self.assertEqual(len(users), 1)
        self.assertEqual(users[0]["name"], VN_NAME)
        self.assertEqual(users[0]["password"], "")

    def test_missing_username_column(self):
        data = make_xlsx([["name"], [VN_NAME]])
        self.assertEqual(import_task.xlsx_to_dict(io.BytesIO(data)), [])

    def test_broken_files_raise_readable_error(self):
        with self.assertRaises(import_task.ImportFileError):
            import_task.xlsx_to_dict(io.BytesIO(b"not a zip"))
        # A valid zip whose sheet XML is broken.
        data = rewrite_sheet(
            make_xlsx([["username"], ["hs01"]]), lambda xml: xml[: len(xml) // 2]
        )
        with self.assertRaises(import_task.ImportFileError):
            import_task.xlsx_to_dict(io.BytesIO(data))

    def test_stale_dimension_does_not_drop_rows(self):
        rows = [["username", "name", "email"]]
        rows += [[f"hs{i}", VN_NAME, f"hs{i}@x.com"] for i in range(30)]
        data = rewrite_sheet(
            make_xlsx(rows),
            lambda xml: xml.replace(
                b'<dimension ref="A1:C31"/>', b'<dimension ref="A1:A2"/>'
            ),
        )
        users = import_task.xlsx_to_dict(io.BytesIO(data))
        self.assertEqual(len(users), 30)
        self.assertEqual(users[-1]["email"], "hs29@x.com")

    def test_too_many_rows_is_an_error_not_a_cut(self):
        data = make_xlsx([["username"]] + [[f"hs{i}"] for i in range(4)])
        with mock.patch.object(import_task, "MAX_ROWS", 3):
            with self.assertRaises(import_task.ImportFileError):
                import_task.xlsx_to_dict(io.BytesIO(data))
            with self.assertRaises(import_task.ImportFileError):
                import_task.csv_to_dict(io.BytesIO(b"username\na\nb\nc\nd\n"))
        self.assertEqual(len(import_task.xlsx_to_dict(io.BytesIO(data))), 4)

    def test_data_after_long_gap_is_reported(self):
        rows = [["username"], ["hs01"]] + [[None]] * 5 + [["hs02"]]
        with mock.patch.object(import_task, "XLSX_MAX_EMPTY_RUN", 3):
            with self.assertRaisesRegex(import_task.ImportFileError, "3 .* 7"):
                import_task.xlsx_to_dict(io.BytesIO(make_xlsx(rows)))

    def test_long_blank_tail_stops_scanning(self):
        # Data within the look-ahead after the gap is reported; past it the
        # sheet is taken to have ended.
        rows = [["username"], ["hs01"]] + [[None]] * 10 + [["hs02"]]
        with mock.patch.multiple(
            import_task, XLSX_MAX_EMPTY_RUN=3, XLSX_LOOKAHEAD_ROWS=4
        ):
            users = import_task.xlsx_to_dict(io.BytesIO(make_xlsx(rows)))
        self.assertEqual([u["username"] for u in users], ["hs01"])

    def test_number_in_username_or_password_is_reported(self):
        data = make_xlsx([["username", "password"], ["hs01", 123456]])
        with self.assertRaisesRegex(import_task.ImportFileError, r"2 \(password\)"):
            import_task.xlsx_to_dict(io.BytesIO(data))
        # Numbers elsewhere are fine.
        data = make_xlsx([["username", "school"], ["hs01", 10]])
        self.assertEqual(import_task.xlsx_to_dict(io.BytesIO(data))[0]["school"], "10")

    def test_note_rows_do_not_count_as_users(self):
        rows = [["username"]] + [[f"hs{i}"] for i in range(3)] + [["#tong: 3"]]
        with mock.patch.object(import_task, "MAX_ROWS", 3):
            users = import_task.xlsx_to_dict(io.BytesIO(make_xlsx(rows)))
        self.assertEqual(len(users), 3)

    def test_upload_size_limit(self):
        upload = SimpleUploadedFile("ds.xlsx", b"x" * 20)
        with mock.patch.object(import_task, "MAX_UPLOAD_BYTES", 10):
            with self.assertRaises(import_task.ImportFileError):
                import_task.file_to_dict(upload)

    def test_password_kept_exactly(self):
        data = make_xlsx([["username", "password"], ["hs01", " a b "]])
        users = import_task.xlsx_to_dict(io.BytesIO(data))
        self.assertEqual(users[0]["password"], " a b ")

    def test_date_or_long_number_cell_is_reported(self):
        for bad in (datetime.datetime(2010, 2, 1), 12345678901234567.0, 3.5):
            data = make_xlsx([["username", "password"], ["hs01", "x"], ["hs02", bad]])
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(import_task.ImportFileError, "3"):
                    import_task.xlsx_to_dict(io.BytesIO(data))

    def test_decomposed_names_are_normalized(self):
        nfd = unicodedata.normalize("NFD", VN_NAME)
        data = make_xlsx([["username", "name"], ["hs01", nfd]])
        self.assertEqual(import_task.xlsx_to_dict(io.BytesIO(data))[0]["name"], VN_NAME)
        csv_data = f"username,name\nhs01,{nfd}\n".encode()
        users = import_task.csv_to_dict(io.BytesIO(csv_data))
        self.assertEqual(users[0]["name"], VN_NAME)

    def test_sample_has_header_and_guide(self):
        workbook = load_workbook(io.BytesIO(import_task.sample_xlsx_bytes()))
        users_sheet = workbook.worksheets[0]
        header = [c.value for c in users_sheet[1]]
        self.assertEqual(header, import_task.fields)
        self.assertEqual(users_sheet["C2"].value, "Nguyễn Văn An")
        self.assertEqual(len(workbook.sheetnames), 2)
        # The example row is a note: importing the sample as is creates nobody.
        self.assertTrue(users_sheet["A2"].value.startswith("#"))
        users = import_task.xlsx_to_dict(io.BytesIO(import_task.sample_xlsx_bytes()))
        self.assertEqual(users, [])


class ReadCsvTest(TestCase):
    def csv(self, text, encoding):
        return import_task.csv_to_dict(io.BytesIO(text.encode(encoding)))

    def test_utf8_with_bom_and_crlf(self):
        text = f"username,password,name\r\nhs01,1,{VN_NAME}\r\n"
        users = self.csv(text, "utf-8-sig")
        self.assertEqual(len(users), 1)
        self.assertEqual(users[0]["name"], VN_NAME)

    def test_plain_utf8(self):
        users = self.csv(f"username,name\nhs01,{VN_NAME}\n", "utf-8")
        self.assertEqual(users[0]["name"], VN_NAME)

    def test_undecodable_csv_is_an_error(self):
        # 0x81 is undefined in both UTF-8 (as a lead byte) and cp1258.
        with self.assertRaises(import_task.ImportFileError):
            import_task.csv_to_dict(io.BytesIO(b"username,name\nhs01,a\x81b\n"))

    def test_windows_1258_falls_back(self):
        # Excel's plain "CSV" on Vietnamese Windows: ỗ = ô + combining tilde.
        users = self.csv("username,name\nhs01,Đỗ Văn Tú\n", "cp1258")
        self.assertEqual(users[0]["name"], "Đỗ Văn Tú")


class ImportTaskLockTest(TestCase):
    fixtures = ["language_small"]

    def row(self, username, name=VN_NAME):
        row = {f: "" for f in import_task.fields}
        row.update(username=username, password="pw123", name=name)
        return row

    def test_new_user_gets_lock_and_name(self):
        run_import([self.row("lock_new")], lock_display_name=True)
        profile = Profile.objects.get(user__username="lock_new")
        self.assertTrue(profile.lock_display_name)
        self.assertEqual(profile.user.first_name, VN_NAME)

    def test_default_does_not_lock(self):
        run_import([self.row("lock_off")])
        self.assertFalse(
            Profile.objects.get(user__username="lock_off").lock_display_name
        )

    def test_existing_user_gets_locked(self):
        make_user("lock_old")
        run_import([self.row("lock_old")], lock_display_name=True)
        self.assertTrue(
            Profile.objects.get(user__username="lock_old").lock_display_name
        )

    def test_reimport_without_option_keeps_lock(self):
        make_user("lock_keep")
        Profile.objects.filter(user__username="lock_keep").update(
            lock_display_name=True
        )
        run_import([self.row("lock_keep")], lock_display_name=False)
        self.assertTrue(
            Profile.objects.get(user__username="lock_keep").lock_display_name
        )

    def test_row_without_name_is_not_locked(self):
        run_import([self.row("lock_noname", name="")], lock_display_name=True)
        self.assertFalse(
            Profile.objects.get(user__username="lock_noname").lock_display_name
        )


class UsernameKeyTest(TestCase):
    def test_folds_case_and_accents(self):
        self.assertEqual(
            import_task.username_key("HS_Đỗ"), import_task.username_key("hs_do")
        )
        self.assertNotEqual(
            import_task.username_key("hs01"), import_task.username_key("hs02")
        )

    def test_task_skips_lookalike_username(self):
        self.assertFalse(import_task.is_valid_username("\u0430dmin"))
        self.assertTrue(import_task.is_valid_username("Phụng_Nguyễn"))


class ImportTaskPasswordTest(TestCase):
    fixtures = ["language_small"]

    def row(self, username, password):
        row = {f: "" for f in import_task.fields}
        row.update(username=username, password=password, name=VN_NAME)
        return row

    def test_new_account_without_password_is_skipped(self):
        count = run_import([self.row("pw_missing", ""), self.row("pw_given", "abc")])
        self.assertEqual(count, 1)
        self.assertFalse(User.objects.filter(username="pw_missing").exists())
        self.assertTrue(User.objects.get(username="pw_given").check_password("abc"))

    def test_existing_account_keeps_password_when_empty(self):
        make_user("pw_old")  # password "pw"
        run_import([self.row("pw_old", "")])
        user = User.objects.get(username="pw_old")
        self.assertTrue(user.check_password("pw"))
        self.assertEqual(user.first_name, VN_NAME)

    def test_one_failing_row_does_not_stop_the_import(self):
        real = import_task._import_row

        def flaky(row, *args):
            if row["username"] == "row_bad":
                raise ValueError("boom")
            return real(row, *args)

        rows = [self.row(n, "pw") for n in ("row_a", "row_bad", "row_b")]
        with mock.patch.object(import_task, "_import_row", side_effect=flaky):
            count = run_import(rows, profile_id=987654)
        self.assertEqual(count, 2)
        self.assertTrue(User.objects.filter(username="row_b").exists())
        log = import_task.cache.get("import_users_log_987654")
        self.assertIn("row_bad: Error (ValueError), skipped", log)
        self.assertTrue(log.endswith("FINISH"))


@override_settings(LANGUAGE_CODE="en")
class ImportViewsTest(TestCase):
    fixtures = ["language_small"]

    @classmethod
    def setUpTestData(cls):
        cls.root = make_user("import_root", is_staff=True, is_superuser=True)
        cls.normal = make_user("import_normal")

    def test_preview_accepts_xlsx(self):
        self.client.force_login(self.root)
        data = make_xlsx([["username", "password", "name"], ["hs01", "pw", VN_NAME]])
        upload = SimpleUploadedFile("ds.xlsx", data, content_type=XLSX_TYPE)
        response = self.client.post(
            reverse("import_users_post_file"), {"csv_file": upload}
        )
        body = response.json()
        self.assertTrue(body["done"])
        self.assertEqual(body["data"][0]["name"], VN_NAME)
        self.assertIn(VN_NAME, body["html"])

    def test_preview_still_accepts_csv(self):
        self.client.force_login(self.root)
        upload = SimpleUploadedFile(
            "ds.csv",
            f"username,password,name\nhs01,pw,{VN_NAME}\n".encode("utf-8-sig"),
        )
        body = self.client.post(
            reverse("import_users_post_file"), {"csv_file": upload}
        ).json()
        self.assertTrue(body["done"])
        self.assertEqual(body["data"][0]["name"], VN_NAME)

    def preview_csv(self, text):
        self.client.force_login(self.root)
        upload = SimpleUploadedFile("ds.csv", text.encode())
        return self.client.post(
            reverse("import_users_post_file"), {"csv_file": upload}
        ).json()

    def test_preview_rejects_new_account_without_password(self):
        body = self.preview_csv("username,password\nhs_new,\nhs_ok,pw\n")
        self.assertFalse(body["done"])
        self.assertIn("hs_new", body["msg"])
        self.assertNotIn("hs_ok", body["msg"])

    def test_preview_allows_existing_account_without_password(self):
        body = self.preview_csv("username,password\nimport_normal,\n")
        self.assertTrue(body["done"])

    def test_existing_account_check_ignores_case(self):
        # Real lookup: the test DB is MariaDB with a case-insensitive collation.
        body = self.preview_csv("username,password\nIMPORT_NORMAL,\n")
        self.assertTrue(body["done"])

    def test_preview_rejects_duplicate_usernames(self):
        body = self.preview_csv("username,password\nhs_An,pw1\nHS_Ân,pw2\nhs02,pw\n")
        self.assertFalse(body["done"])
        self.assertIn("hs_An = HS_Ân", body["msg"])

    def test_preview_rejects_lookalike_usernames(self):
        # Cyrillic a (U+0430), refused at registration too.
        body = self.preview_csv("username,password\nhs_\u0430n,pw\n")
        self.assertFalse(body["done"])
        self.assertIn("Invalid usernames", body["msg"])

    def test_preview_rejects_invalid_usernames(self):
        body = self.preview_csv(
            'username,password\n"<img src=x onerror=alert(1)>",pw\n'
        )
        self.assertFalse(body["done"])
        self.assertIn("Invalid usernames", body["msg"])

    def test_preview_rejects_too_long_values(self):
        body = self.preview_csv("username,password,name\nhs01,pw," + "a" * 151 + "\n")
        self.assertFalse(body["done"])
        self.assertIn("too long", body["msg"])

    def test_page_renders_messages_as_text(self):
        self.client.force_login(self.root)
        content = self.client.get(reverse("import_users")).content.decode()
        self.assertIn(".text(response.msg)", content)
        self.assertNotIn(".html(response.msg)", content)

    def test_preview_reports_file_errors(self):
        self.client.force_login(self.root)
        upload = SimpleUploadedFile("ds.xlsx", b"not a zip", content_type=XLSX_TYPE)
        body = self.client.post(
            reverse("import_users_post_file"), {"csv_file": upload}
        ).json()
        self.assertFalse(body["done"])
        self.assertIn("cannot be read", body["msg"])

    def test_sample_xlsx_requires_superuser(self):
        self.client.force_login(self.normal)
        url = reverse("import_users_sample_xlsx")
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.root)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], XLSX_TYPE)
        load_workbook(io.BytesIO(response.content))

    def test_page_shows_lock_option(self):
        self.client.force_login(self.root)
        content = self.client.get(reverse("import_users")).content.decode()
        self.assertIn('id="lock_display_name"', content)
        self.assertIn(reverse("import_users_sample_xlsx"), content)

    def test_submit_passes_lock_option(self):
        self.client.force_login(self.root)
        payload = {
            "users": [{"username": "hs01"}],
            "muted": False,
            "lock_display_name": True,
        }
        fake = mock.Mock(id="abc")
        with mock.patch.object(
            import_task.import_users, "delay", return_value=fake
        ) as delay:
            self.client.post(
                reverse("import_users_submit"), {"user_data": json.dumps(payload)}
            )
        kwargs = delay.call_args.kwargs
        self.assertIs(kwargs["lock_display_name"], True)
        self.assertIs(kwargs["muted"], False)


@override_settings(LANGUAGE_CODE="en")
class LockedNameProfileEditTest(TestCase):
    fixtures = ["language_small"]

    def setUp(self):
        self.user = make_user("locked_student")
        self.user.first_name = VN_NAME
        self.user.last_name = "Old school"
        self.user.save()
        self.profile = self.user.profile

    def post_edit(self, first_name, last_name):
        self.client.force_login(self.user)
        return self.client.post(
            reverse("user_edit_profile"),
            {
                "first_name": first_name,
                "last_name": last_name,
                "timezone": self.profile.timezone,
                "language": self.profile.language_id,
                "ace_theme": "github",
                "code_theme": "",
                "tshirt_size": "",
                "date_of_birth": "",
                "address": "",
            },
        )

    def test_locked_user_cannot_change_name_by_post(self):
        Profile.objects.filter(pk=self.profile.pk).update(lock_display_name=True)
        response = self.post_edit("Hacker Name", "New school")
        self.assertEqual(response.status_code, 302)
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, VN_NAME)
        # Other fields in the same form still save.
        self.assertEqual(self.user.last_name, "New school")

    def test_locked_name_input_is_disabled(self):
        Profile.objects.filter(pk=self.profile.pk).update(lock_display_name=True)
        self.client.force_login(self.user)
        content = self.client.get(reverse("user_edit_profile")).content.decode()
        self.assertIn("cannot be changed", content)
        form = UserForm(instance=self.user, lock_display_name=True)
        self.assertTrue(form.fields["first_name"].disabled)

    def test_unlocked_user_can_change_name(self):
        self.post_edit("Tên Mới", "School")
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "Tên Mới")
