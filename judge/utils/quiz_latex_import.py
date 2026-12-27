"""Read exam/ex_test sources into the existing versioned Quiz draft.

This parser reads supported markup without executing TeX or project code.
"""

import hashlib
import io
import posixpath
import re
import stat
import zlib
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile

from judge.utils.quiz_paper import MAX_QUESTIONS, PaperError
from judge.utils.quiz_tikz import MAX_DRAWINGS, scan

MAX_UPLOAD = 30 * 1024 * 1024
MAX_EXPANDED = 48 * 1024 * 1024
MAX_SOURCE = 400_000
MAX_FILES = 120
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
EXTRA_EXTENSIONS = {
    ".sty",
    ".cls",
    ".clo",
    ".def",
    ".cfg",
    ".ldf",
    ".bib",
    ".bst",
}
TIKZ_MARK = "[HÌNH TIKZ CẦN THAY]"
TIKZ = re.compile(r"\\begin\{tikzpicture\}.*?\\end\{tikzpicture\}", re.S)
SIZES = (
    "tiny|scriptsize|footnotesize|small|normalsize|large|Large|LARGE|huge|Huge"
    "|sffamily|bfseries|itshape|centering|noindent|smallskip|medskip|bigskip"
    "|newpage|clearpage|par|hfill|bf|it"
)


def shrink_image(content, limit=1_500_000, side=1800):
    """Scale down a large picture so that a long exam stays light to open."""
    if len(content) <= limit:
        return content
    from PIL import Image, ImageOps

    try:
        with Image.open(io.BytesIO(content)) as picture:
            if picture.width * picture.height > 40_000_000 or picture.format == "GIF":
                return content
            fmt = picture.format
            if fmt not in {"PNG", "JPEG", "WEBP"}:
                return content
            # Saving drops the orientation tag of a phone photo: turn it first.
            picture = ImageOps.exif_transpose(picture)
            picture.thumbnail((side, side))
            for kind in (fmt, "WEBP"):
                out = io.BytesIO()
                frame = picture
                if kind == "JPEG" and frame.mode not in {"RGB", "L"}:
                    frame = frame.convert("RGB")
                frame.save(out, kind, quality=88)
                if len(out.getvalue()) <= limit:
                    break
            return min((content, out.getvalue()), key=len)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return content


def strip_comments(value):
    lines = []
    for line in value.splitlines(keepends=True):
        for match in re.finditer("%", line):
            prefix = line[: match.start()]
            if (len(prefix) - len(prefix.rstrip("\\"))) % 2 == 0:
                line = prefix + ("\n" if line.endswith("\n") else "")
                break
        lines.append(line)
    return "".join(lines)


def project_entries(raw):
    """Return the readable files of a ZIP after checking every path and size."""
    files = {}
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            if (
                len(entries) > MAX_FILES
                or sum(e.file_size for e in entries) > MAX_EXPANDED
            ):
                raise PaperError("Project tối đa 120 tệp và 48 MB sau giải nén.")
            for entry in entries:
                name = entry.filename.replace("\\", "/")
                if (
                    name.startswith("/")
                    or ".." in PurePosixPath(name).parts
                    or ":" in name
                    or stat.S_ISLNK(entry.external_attr >> 16)
                    or entry.flag_bits & 1
                ):
                    raise PaperError(
                        "Project có đường dẫn, liên kết hoặc tệp mã hóa không hợp lệ."
                    )
                if entry.is_dir():
                    continue
                path = PurePosixPath(name)
                # Finder ZIPs include binary AppleDouble sidecars named like
                # the real files. They are metadata, never TeX or image input.
                # Validate paths/symlinks/encryption above even for sidecars.
                if (
                    "__MACOSX" in path.parts
                    or path.name == ".DS_Store"
                    or path.name.startswith("._")
                ):
                    continue
                if name in files:
                    raise PaperError(f"Project có đường dẫn trùng: {name}.")
                suffix = path.suffix.lower()
                if suffix in (
                    IMAGE_EXTENSIONS | EXTRA_EXTENSIONS | {".tex", ".md", ".txt"}
                ):
                    files[name] = archive.read(entry)
    except (BadZipFile, EOFError, RuntimeError, zlib.error) as error:
        raise PaperError(
            "Không đọc được ZIP project. Hãy xuất lại nguồn từ Overleaf."
        ) from error
    return files


def project_files(filename, raw, main=None, *, inventory=False):
    if len(raw) > MAX_UPLOAD:
        raise PaperError("Tệp phải nhỏ hơn 30 MB.")
    if filename.lower().endswith(".tex"):
        files = {PurePosixPath(filename.replace("\\", "/")).name: raw}
    else:
        files = {
            name: content
            for name, content in project_entries(raw).items()
            if PurePosixPath(name).suffix.lower()
            in IMAGE_EXTENSIONS | EXTRA_EXTENSIONS | {".tex"}
        }
    if main:
        if main not in files or not main.lower().endswith(".tex"):
            raise PaperError("File chính đã chọn không có trong project.")
        pending, selected = [main], set()
        while pending:
            name = pending.pop()
            if name in selected:
                continue
            selected.add(name)
            try:
                value = files[name].decode("utf-8-sig")
            except UnicodeDecodeError as error:
                raise PaperError(f"{name} cần dùng mã hóa UTF-8.") from error
            for target in re.findall(
                r"\\(?:input|include)\s*\{([^{}]+)\}", strip_comments(value)
            ):
                path = posixpath.normpath(
                    posixpath.join(posixpath.dirname(name), target.strip())
                )
                if not path.endswith(".tex"):
                    path += ".tex"
                if path not in files:
                    raise PaperError(f"{name}: không tìm thấy file {path}.")
                pending.append(path)
        files = {
            name: value
            for name, value in files.items()
            if not name.lower().endswith(".tex") or name in selected
        }
    sources = {}
    for name, content in files.items():
        if name.lower().endswith(".tex"):
            try:
                sources[name] = content.decode("utf-8-sig")
            except UnicodeDecodeError as error:
                raise PaperError(f"{name} cần dùng mã hóa UTF-8.") from error
    if not sources or sum(len(s) for s in sources.values()) > (
        MAX_EXPANDED if inventory else MAX_SOURCE
    ):
        raise PaperError("Project cần có .tex, tổng nguồn tối đa 400.000 ký tự.")
    return files, sources


def main_candidates(sources):
    return [
        name
        for name, source in sources.items()
        if re.search(
            r"\\(?:documentclass(?:\[.*?\])?\s*\{|begin\s*\{document\})",
            strip_comments(source),
        )
    ]


def choose_main(sources, requested=None):
    if requested:
        if requested not in sources:
            raise PaperError("File chính đã chọn không có trong project.")
        return requested
    candidates = main_candidates(sources)
    if len(candidates) == 1:
        return candidates[0]
    if len(sources) == 1:
        return next(iter(sources))
    raise PaperError("Chọn file chính của project trước khi nhập.")


def group_at(source, start, opening="{", closing="}"):
    while start < len(source) and source[start].isspace():
        start += 1
    if start >= len(source) or source[start] != opening:
        raise PaperError("Thiếu nhóm nội dung LaTeX. Kiểm tra dấu ngoặc tại nguồn.")
    depth, index = 1, start + 1
    while index < len(source):
        char = source[index]
        if char == "\\":
            index += 2
            continue
        if char == opening:
            depth += 1
        if char == closing:
            depth -= 1
            if not depth:
                return source[start + 1 : index], index + 1
        index += 1
    raise PaperError("Nhóm nội dung LaTeX chưa đóng dấu ngoặc.")


TABLE = re.compile(
    r"\\begin\{(tabular\*?|tabularx|longtable)\}(?:\s*\[[^\]]*\])?(.*?)\\end\{\1\}",
    re.S,
)
BOX = re.compile(r"\{\{\{(.*?)\}\}\}", re.S)


def table_rows(match):
    """Mark the cells of a table; ruled tables become Markdown tables."""
    content = match[2].lstrip()
    for _ in range(2 if match[1] in {"tabular*", "tabularx"} else 1):
        if content.startswith("{"):
            _, end = group_at(content, 0)
            content = content[end:].lstrip()
    ruled = bool(re.search(r"\\(?:hline|cline|toprule|midrule)", content))
    content = re.sub(
        r"\\(?:hline|toprule|midrule|bottomrule|endhead|endfirsthead|centering)(?![A-Za-z])"
        r"|\\(?:cline|cmidrule)(?:\([a-z]+\))?\{[^{}]*\}",
        " ",
        content,
    )
    content = re.sub(
        r"\\multicolumn\s*\{\s*(\d+)\s*\}\s*\{[^{}]*\}\s*",
        "",
        content,
    )
    rows = [
        [re.sub(r"\s+", " ", cell).strip() for cell in re.split(r"(?<!\\)&", row)]
        for row in re.split(r"\\\\(?:\s*\[[^\]]*\])?|\\tabularnewline", content)
    ]
    rows = [row for row in rows if any(row)]
    if not rows:
        return ""
    if not ruled:
        # Columns only line the text up: keep one line per row.
        return (
            "\n\n"
            + "\n\n".join("   ".join(c for c in row if c) for row in rows)
            + "\n\n"
        )
    width = max(map(len, rows))
    lines = [
        "\x0e" + "\x0f".join(row + [""] * (width - len(row))) + "\x0e" for row in rows
    ]
    lines.insert(1, "\x0e" + "\x0f".join(["---"] * width) + "\x0e")
    return "\n\n" + "\n".join(lines) + "\n\n"


class LatexProject:
    def __init__(self, sources, main, image_refs=None):
        # Styles and bibliographies only matter to the compiler.
        self.extra = {
            name: value
            for name, value in sources.items()
            if not name.lower().endswith(".tex")
        }
        sources = {k: v for k, v in sources.items() if k not in self.extra}
        self.sources = sources
        self.main = choose_main(sources, main)
        self.image_refs = image_refs or {}
        self.locations = []
        self.warnings = []
        self.macros = {}
        self.image_dirs = []
        self.drawings = set()
        self.codes = {}
        self.points = None
        self.expanded_chars = 0

    def collect_macros(self, source):
        reserved = {"shortans", "answer", "quizpassage", "quizendpassage"}
        pattern = re.compile(
            r"\\(?:newcommand|renewcommand|providecommand)\*?\s*\{\\([A-Za-z]+)\}\s*(?:\[([0-3])\])?\s*"
        )
        source = self.clean_markers(source)
        for match in re.finditer(r"\\graphicspath\s*", source):
            paths, _ = group_at(source, match.end())
            self.image_dirs.extend(re.findall(r"\{([^{}]+)\}", paths))
        for match in pattern.finditer(source):
            if match[1] in reserved:
                continue
            try:
                content, _ = group_at(source, match.end())
            except PaperError:
                continue
            if re.search(r"\\(?:tikz|pgf|def|draw|node|pic|path)", content):
                self.drawings.add(match[1])
                continue
            self.macros[match[1]] = (int(match[2] or 0), content)

    def expand_macros(self, value):
        if not self.macros:
            return value
        pattern = re.compile(r"\\(" + "|".join(map(re.escape, self.macros)) + r")\b")
        for _ in range(8):
            matches = list(pattern.finditer(value))
            if not matches:
                return value
            parts, position, size = [], 0, 0
            for match in matches:
                if match.start() < position:
                    continue
                count, replacement = self.macros[match[1]]
                end = match.end()
                for i in range(count):
                    argument, end = group_at(value, end)
                    if (
                        len(replacement)
                        + replacement.count(f"#{i + 1}") * len(argument)
                        > MAX_SOURCE
                    ):
                        raise PaperError("Macro LaTeX sinh nội dung quá lớn.")
                    replacement = replacement.replace(f"#{i + 1}", argument)
                size += match.start() - position + len(replacement)
                if size > MAX_SOURCE:
                    raise PaperError("Macro LaTeX sinh nội dung quá lớn.")
                parts.extend((value[position : match.start()], replacement))
                position = end
            parts.append(value[position:])
            value = "".join(parts)
            if len(value) > MAX_SOURCE:
                raise PaperError("Macro LaTeX sinh nội dung quá lớn.")
        raise PaperError("Macro LaTeX tham chiếu vòng hoặc vượt mức mở rộng.")

    def expand(self, name, chain=()):
        if name in chain or len(chain) >= 16:
            raise PaperError(f"File tham chiếu vòng hoặc quá sâu: {name}.")
        source = strip_comments(self.sources[name])
        output, position = [], 0
        pattern = re.compile(r"\\(?:input|include)\s*\{([^{}]+)\}")
        for match in pattern.finditer(source):
            output.append(
                self.located(
                    source[position : match.start()],
                    name,
                    source[:position].count("\n") + 1,
                )
            )
            target = posixpath.normpath(
                posixpath.join(posixpath.dirname(name), match[1].strip())
            )
            if not target.endswith(".tex"):
                target += ".tex"
            if target not in self.sources:
                raise PaperError(f"{name}: không tìm thấy file {target}.")
            output.append(self.expand(target, chain + (name,)))
            position = match.end()
        output.append(
            self.located(source[position:], name, source[:position].count("\n") + 1)
        )
        return "".join(output)

    def located(self, source, name, line):
        self.expanded_chars += len(source)
        if self.expanded_chars > MAX_SOURCE:
            raise PaperError("Nội dung sau khi ghép file LaTeX vượt 400.000 ký tự.")
        if len(self.locations) + source.count("\n") > 20000:
            raise PaperError("Nguồn LaTeX vượt 20.000 dòng.")
        output = []
        for text in source.splitlines(keepends=True):
            token = len(self.locations)
            self.locations.append({"file": name, "line": line})
            output.append(f"\x01{token}\x02" + text)
            line += 1
        return "".join(output)

    def location(self, source, position):
        matches = list(re.finditer(r"\x01(\d+)\x02", source[:position]))
        return (
            self.locations[int(matches[-1][1])]
            if matches
            else {"file": self.main, "line": 1}
        )

    @staticmethod
    def clean_markers(source):
        return re.sub(r"\x01\d+\x02", "", source)

    def drawing_names(self, source, drawings):
        """Name each drawing after its code and its turn among equal names."""
        names, turns = [], {}
        for first, last in drawings:
            code = re.sub(r"\s+", " ", self.clean_markers(source[first:last])).strip()
            stem = hashlib.sha256(code.encode()).hexdigest()[:4]
            turns[stem] = turns.get(stem, 0) + 1
            names.append(f"{stem}-{turns[stem]}")
        return names

    def expanded(self):
        """Return the joined source with its drawing spans and drawing macros."""
        source = self.expand(self.main)
        opening = re.search(r"\\begin\{document\}", source)
        start = opening.end() if opening else 0
        stop = source.find(r"\end{document}", start)
        drawings, hidden = scan(source, start)
        if stop >= 0:
            drawings = [span for span in drawings if span[0] < stop]
        return source, drawings, hidden

    def mark_drawings(self):
        """Swap every drawing for a short token that the converter keeps."""
        source, drawings, hidden = self.expanded()
        if len(drawings) > MAX_DRAWINGS:
            self.warnings.append(
                f"Project có {len(drawings)} hình; chỉ dựng {MAX_DRAWINGS} hình đầu."
            )
        names, output, at = self.drawing_names(source, drawings), [], 0
        spans = [(a, b, i) for i, (a, b) in enumerate(drawings)]
        spans += [(a, b, None) for a, b in hidden]
        for first, last, index in sorted(spans, key=lambda s: s[0]):
            if first < at:
                continue
            output.append(source[at:first])
            at = last
            if index is None:
                continue
            if index >= MAX_DRAWINGS:
                output.append(TIKZ_MARK)
                continue
            name = names[index]
            self.codes[name] = self.clean_markers(source[first:last])
            output.append(f"\x05{name}\x06")
        output.append(source[at:])
        return "".join(output)

    def drop_drawings(self, raw, issues):
        """Replace TikZ with a visible mark. No TeX is executed here."""
        raw, found = TIKZ.subn(TIKZ_MARK, raw)
        found += raw.count("\x05")
        output, position = [], 0
        for match in re.finditer(r"\\tikz(?![A-Za-z])", raw):
            if match.start() < position:
                continue
            end = match.end()
            try:
                while end < len(raw) and raw[end].isspace():
                    end += 1
                if end < len(raw) and raw[end] == "[":
                    _, end = group_at(raw, end, "[", "]")
                while end < len(raw) and raw[end].isspace():
                    end += 1
                if end < len(raw) and raw[end] == "{":
                    _, end = group_at(raw, end)
                else:
                    end = raw.index(";", end) + 1
            except (PaperError, ValueError):
                end = match.end()
            output.append(raw[position : match.start()] + TIKZ_MARK)
            position = end
            found += 1
        raw = "".join(output) + raw[position:]
        for name in self.drawings:
            raw, used = re.subn(r"\\" + name + r"(?![A-Za-z])", "", raw)
            found += used
        raw = re.sub(r"(?:" + re.escape(TIKZ_MARK) + r"\s*){2,}", TIKZ_MARK + "\n", raw)
        if found:
            issues.append(
                "Câu có hình vẽ bằng TikZ. Bấm Dựng hình, hoặc dán ảnh thay vào chỗ đánh dấu."
            )
        return raw.strip()

    def convert(self, raw, location, issues):
        raw = self.drop_drawings(self.clean_markers(raw), issues)
        raw = re.sub(
            r"\\renewcommand\*?\s*\{?\\arraystretch\}?\s*\{[^{}]*\}"
            r"|\\setlength\s*\{?\\tabcolsep\}?\s*\{[^{}]*\}",
            "",
            raw,
        )
        raw = self.expand_macros(raw)
        maths = []
        math_pattern = re.compile(
            r"\$\$.*?\$\$|(?<!\\)\$(?:\\.|[^$])*?(?<!\\)\$|\\\[.*?\\\]|\\\(.*?\\\)",
            re.S,
        )

        def keep_math(match):
            value = match[0]
            inner = (
                value[2:-2] if value.startswith(("$$", r"\[", r"\(")) else value[1:-1]
            )
            # Common print layouts center a picture in display-math delimiters.
            # It is still an image, not a formula for KaTeX to interpret.
            picture = re.fullmatch(
                r"\s*\\includegraphics(?:\[[^\]]*\])?\s*\{([^{}]+)\}\s*", inner
            )
            if picture:
                return "\n\n" + image(picture) + "\n\n"
            if r"\includegraphics" in value:
                issues.append(
                    "Ảnh nằm lẫn trong công thức LaTeX. Tách ảnh khỏi công thức để hiển thị đúng."
                )
            maths.append(match[0])
            return f"\x03{len(maths) - 1}\x04"

        def image(match):
            name = posixpath.normpath(
                posixpath.join(posixpath.dirname(location["file"]), match[1].strip())
            )
            bases = [name, posixpath.normpath(match[1].strip())]
            bases.extend(
                posixpath.normpath(posixpath.join(folder, match[1].strip()))
                for folder in self.image_dirs
            )
            candidates = [
                candidate
                for base in bases
                for candidate in (
                    [base]
                    if PurePosixPath(base).suffix
                    else [base + ext for ext in sorted(IMAGE_EXTENSIONS)]
                )
            ]
            for candidate in candidates:
                if candidate in self.image_refs:
                    return f"![Hình minh họa]({self.image_refs[candidate]})"
            issues.append(f"Chưa đọc được ảnh {name}. Chèn ảnh lại trong trình soạn.")
            return f"[Cần bổ sung ảnh {name}]"

        raw = math_pattern.sub(keep_math, raw)
        raw = re.sub(r"\\includegraphics(?:\[[^\]]*\])?\s*\{([^{}]+)\}", image, raw)
        raw = TABLE.sub(table_rows, raw)
        raw = re.sub(r"\\begin\{(?:center|flushleft|flushright)\}\s*", "\n", raw)
        raw = re.sub(
            r"\\(?:rule|hspace|vspace)\*?(?:\[[^\]]*\])?(?:\{[^{}]*\}){1,2}", "", raw
        )
        raw = re.sub(r"\\\\\[[^\]]*\]", "\n", raw)
        wrappers = re.compile(
            r"\\(textbf|emph|textit|underline|text|mbox|texttt|textrm|textsf)\s*(?=\{)|\\textcolor\s*\{[^{}]*\}\s*(?=\{)"
        )
        for _ in range(400):
            match = wrappers.search(raw)
            if not match:
                break
            content, end = group_at(raw, match.end())
            content = content.strip() if match[1] else content
            opening, closing = {
                "textbf": ("**", "**"),
                "emph": ("*", "*"),
                "textit": ("*", "*"),
                "underline": ("<u>", "</u>"),
            }.get(match[1], ("", ""))
            if not content.strip():
                opening = closing = ""
            raw = raw[: match.start()] + opening + content + closing + raw[end:]
        # Keep the reference labels of multi-part questions, while dropping
        # enumitem print settings such as [label=\bf (\alph*)].
        lists = []

        def list_item(match):
            if match[1]:
                options = match[2] or ""
                start = re.search(r"\bstart\s*=\s*(\d{1,4})\b", options)
                if re.search(r"\bstart\s*=", options) and not start:
                    issues.append("Số bắt đầu của danh sách cần kiểm tra lại.")
                lists.append([match[1], options, int(start[1]) - 1 if start else 0])
                return "\n"
            if match[3]:
                if lists:
                    lists.pop()
                return "\n"
            if match[4]:
                return "\n- **" + match[4] + "** "
            if not lists or lists[-1][0] == "itemize":
                return "\n- "
            current = lists[-1]
            current[2] += 1
            number = current[2]
            if r"\alph" in current[1] and 1 <= number <= 26:
                label = chr(96 + number)
            elif r"\Alph" in current[1] and 1 <= number <= 26:
                label = chr(64 + number)
            else:
                label = str(number)
            return "\n- **(" + label + ")** "

        raw = re.sub(
            r"\\begin\{(itemize|enumerate)\}(?:\s*\[([^\]]*)\])?"
            r"|\\end\{(itemize|enumerate)\}|\\item(?:\[([^\]]*)\])?\s*",
            list_item,
            raw,
        )
        raw = re.sub(r"\\(?:begin|end)\{(?:center|flushleft|flushright)\}", "", raw)
        raw = re.sub(r"\\(?:" + SIZES + r")(?![A-Za-z])\s?", "", raw)
        raw = re.sub(r"\\qquad|\\quad", "   ", raw)
        raw = raw.replace("``", "“").replace("''", "”")
        raw = re.sub(r"(?<!\\)~", " ", raw)
        # Grouping braces carry no text of their own.
        raw = re.sub(r"(?<!\\)[{}]", "", raw)
        raw = (
            raw.replace("\\\\", "\n")
            .replace(r"\%", "%")
            .replace(r"\&", "&")
            .replace(r"\_", "_")
        )
        unknown = sorted(set(re.findall(r"\\[A-Za-z]+", raw)))
        if unknown:
            issues.append("Rà các lệnh chưa chuyển đổi: " + ", ".join(unknown[:8]))
        # A bar inside a formula would split the table cell.
        raw = re.sub(
            r"\x0e[^\n]*\x0e",
            lambda row: "| "
            + re.sub(
                r"\x03(\d+)\x04",
                lambda m: maths[int(m[1])].replace("|", r"\vert "),
                row[0][1:-1],
            ).replace("\x0f", " | ")
            + " |",
            raw,
        )
        raw = re.sub(r"\x03(\d+)\x04", lambda m: maths[int(m[1])], raw)
        raw = "\n".join(line.strip() for line in raw.splitlines())
        raw = re.sub(r"\x05([^\x06]*)\x06", r"[HÌNH TIKZ \1]", raw)
        return re.sub(r"\n{3,}", "\n\n", raw).strip()

    def boxed_question(self, content, qid, points, location):
        """problem / proof / solution, with the answer inside {{{ }}}."""
        from judge.utils.quiz_paper_import import _split_inline_options, OPTION_LINE

        issues, notes = [], []
        stem, _, after = content.partition(r"\end{problem}")
        proof = re.search(
            r"\\begin\{proof\}(?:\[[^\]]*\])?(.*?)\\end\{proof\}", after, re.S
        )
        box = re.search(
            r"\\begin\{solution\}\s*(?:\{[^{}]*\})?(.*?)\\end\{solution\}", after, re.S
        )
        stem = self.clean_markers(stem).strip()
        if stem.startswith("{"):
            try:
                inner, end = group_at(stem, 0)
                if not stem[end:].strip():
                    stem = inner
            except PaperError:
                pass
        body = self.convert(stem, location, issues)
        explanation = self.convert(proof[1], location, notes) if proof else ""
        if after.strip() and not proof and not box:
            # Do not guess keys from prose or expose it in the student's stem.
            # Preserve the material for the teacher instead of silently losing
            # answers written after \end{problem} without a solution wrapper.
            tail = self.convert(after, location, notes).strip()
            if tail:
                explanation = (
                    "**Nội dung sau câu hỏi trong nguồn — cần rà:**\n\n" + tail
                )
                issues.append(
                    "Có nội dung sau khối problem chưa có cấu trúc đáp án; đã giữ riêng trong lời giải để đối chiếu."
                )
        if notes:
            self.warnings.append(f"Câu {qid}: lời giải có nội dung cần xem lại.")
        answer, full = "", ""
        if box:
            raw = self.clean_markers(box[1]).strip()
            found = BOX.search(raw)
            answer = re.sub(r"\s+", " ", found[1] if found else raw).strip().strip("$")
            answer = answer.replace("{,}", ",").strip()
            full = re.sub(
                r"\\\\(?:\[[^\]]*\])?", "; ", raw.replace("{", "").replace("}", "")
            )
            full = (
                re.sub(r"\s+", " ", full).replace(":;", ":").replace(" ;", ";").strip()
            )
        q = {"id": qid, "points": points or "1", "source": location}
        rows = [
            piece
            for line in body.split("\n")
            for piece in (_split_inline_options(line) if line.strip() else [line])
        ]
        marks = [OPTION_LINE.fullmatch(row.strip()) for row in rows]
        first = next((i for i, m in enumerate(marks) if m and m[2] == "A"), None)
        options = []
        if first is not None:
            for row, mark in zip(rows[first:], marks[first:]):
                if mark and mark[2] == chr(65 + len(options)):
                    options.append({"id": mark[2].lower(), "text": mark[4].strip()})
                elif row.strip() and options:
                    options[-1]["text"] += "\n" + row.strip()
        blanks = []
        if box and len(options) < 2:
            for value in BOX.findall(raw):
                value = re.sub(r"\s+", " ", value).strip().strip("$")
                blanks.append([value.replace("{,}", ",").strip()])
        if 2 <= len(blanks) <= 20 and all(v[0] for v in blanks):
            # Several answer boxes: every one of them must be answered.
            count = iter(range(1, len(blanks) + 1))
            sheet = BOX.sub(lambda m: f" \x10{next(count)}\x11 ", raw)
            sheet = self.convert(sheet, location, notes)
            sheet = re.sub(r" *\x10(\d+)\x11 *", r" [[\1]] ", sheet)
            sheet = re.sub(r" +([,;.)])", r"\1", re.sub(r"[ \t]+", " ", sheet))
            body = f"{body}\n\n**Trả lời:**\n\n" + "\n".join(
                line.strip() for line in sheet.split("\n")
            )
            q.update(kind="FB", key=blanks)
        elif len(options) >= 2:
            body = "\n".join(rows[:first]).strip()
            key = [o["id"] for o in options if o["id"] == answer.lower()]
            same = [o["id"] for o in options if o["text"].strip("$ ") == answer]
            if len(same) == 1 and key and same != key:
                issues.append("Đáp án vừa là chữ cái vừa là giá trị phương án khác.")
                key = []
            q.update(kind="MC", options=options, key=key or same)
        elif re.fullmatch("[A-H]", answer):
            last = max("D", answer, self.last_label(stem))
            q.update(
                kind="MC",
                fixed=True,
                key=[answer.lower()],
                options=[
                    {"id": chr(c).lower(), "text": chr(c)}
                    for c in range(65, ord(last) + 1)
                ],
            )
        elif re.fullmatch(r"-?(?:0|[1-9]\d{0,8})(?:[.,]\d{1,8})?", answer):
            q.update(kind="NU", key=answer.replace(",", "."))
        elif answer:
            q.update(kind="SA", key=[[answer]])
        else:
            q.update(kind="SA", key=None)
            issues.append("Chưa đọc được đáp án trong khối solution.")
        if answer and full and full != answer:
            explanation = f"Đáp án: {full}\n\n{explanation}".strip()
        q.update(body=body, explanation=explanation)
        if issues:
            q["import_issues"] = list(dict.fromkeys(issues))
        return q

    def last_label(self, stem):
        """Last letter that labels a choice inside the drawings of a question."""
        code = "".join(
            self.codes.get(n, "") for n in re.findall("\x05([^\x06]*)\x06", stem)
        )
        seen = set(re.findall(r"\{\s*(?:\\[A-Za-z]+\s*\{?\s*)*([A-H])\s*\}", code))
        last = "A"
        while chr(ord(last) + 1) in seen:
            last = chr(ord(last) + 1)
        return last if "A" in seen else "A"

    def safe_question(self, builder, content, qid, points, location):
        """One unreadable question must not stop the rest of the project."""
        try:
            return builder(content, qid, points, location)
        except (PaperError, RecursionError) as error:
            if str(error).startswith("Macro LaTeX"):
                raise  # expansion limits protect the server, not one question
            return {
                "id": qid,
                "kind": "ES",
                "key": None,
                "points": points or "1",
                "source": location,
                "body": re.sub(
                    r"\x05([^\x06]*)\x06",
                    r"[HÌNH TIKZ \1]",
                    self.clean_markers(content),
                ).strip()[:4000],
                "explanation": "",
                "import_issues": [f"Chưa chuyển đổi được câu này: {error}"],
            }

    def question(self, body, qid, points, location):
        issues = []
        explanation = ""
        solution = re.search(
            r"\\begin\{solution\}(.*?)\\end\{solution\}|\\loigiai\s*", body, re.S
        )
        if solution:
            if solution[1] is not None:
                explanation = solution[1]
                body = body[: solution.start()] + body[solution.end() :]
            else:
                explanation, end = group_at(body, solution.end())
                body = body[: solution.start()] + body[end:]
        q = {"id": qid, "points": points or "1", "source": location}
        choices = re.search(
            r"\\begin\{(choices|checkboxes|oneparchoices|oneparcheckboxes)\}(.*?)\\end\{\1\}",
            body,
            re.S,
        )
        if choices:
            content = choices[2]
            markers = list(
                re.finditer(r"\\(CorrectChoice|correctchoice|choice)\b\s*", content)
            )
            options, answers = [], []
            for index, marker in enumerate(markers):
                stop = (
                    markers[index + 1].start()
                    if index + 1 < len(markers)
                    else len(content)
                )
                option_id = chr(97 + index)
                options.append(
                    {
                        "id": option_id,
                        "text": self.convert(
                            content[marker.end() : stop], location, issues
                        ),
                    }
                )
                if marker[1].lower() == "correctchoice":
                    answers.append(option_id)
            q.update(
                kind="MA" if "checkboxes" in choices[1] else "MC",
                options=options,
                key=answers,
            )
            body = body[: choices.start()] + body[choices.end() :]
        else:
            choice = re.search(r"\\(choice|choiceTF|choiceTFt)\b\s*", body)
            if choice:
                count = 4
                start, options, answers, truth = choice.end(), [], [], {}
                for index in range(count):
                    value, start = group_at(body, start)
                    correct = bool(re.search(r"\\True\b", value))
                    value = re.sub(r"\\True\b\s*", "", value)
                    option_id = chr(97 + index)
                    options.append(
                        {"id": option_id, "text": self.convert(value, location, issues)}
                    )
                    if correct:
                        answers.append(option_id)
                    truth[option_id] = correct
                is_tf = choice[1] != "choice"
                q.update(
                    kind="TG" if is_tf else "MC",
                    options=options,
                    key=truth if is_tf else answers,
                )
                body = body[: choice.start()] + body[start:]
            else:
                answer = re.search(r"\\(?:shortans|answer)(?:\[[^\]]*\])?\s*", body)
                if answer:
                    value, end = group_at(body, answer.end())
                    plain = value.strip().strip("$").strip().replace("{,}", ",")
                    q.update(kind="SA", key=[[plain or value.strip()]])
                    body = body[: answer.start()] + body[end:]
                else:
                    q.update(kind="ES", key=None)
        q["body"] = self.convert(body, location, issues)
        q["explanation"] = self.convert(explanation, location, issues)
        if issues:
            q["import_issues"] = list(dict.fromkeys(issues))
        return q

    def parse(self):
        source = self.mark_drawings()
        self.collect_macros(source)
        document = re.search(r"\\begin\{document\}(.*?)\\end\{document\}", source, re.S)
        if document:
            start, end = document.span(1)
        else:
            start, end = 0, len(source)
        body = source[start:end]
        if re.search(r"\\begin\{tmquestion\}", body):
            from judge.utils.quiz_thinkmath_import import parse_thinkmath

            return parse_thinkmath(self, source, body, start)
        # Keep offsets into the expanded source for source navigation.
        marker = re.compile(
            r"\\section\*?\s*\{([^{}]+)\}|\\question(?:\[([^\]]+)\])?\s*|\\begin\{ex\}(?:\[([^\]]*)\])?|\\(quizpassage|quizendpassage)\b|\\begin\{(problem)\}(?:\[[^\]]*\])?\s*(?:\{[^{}]*\})?|\\subsection\*?\s*\{([^{}]+)\}"
        )
        boxed = bool(re.search(r"\\begin\{problem\}", body))
        each = re.search(
            r"mỗi câu (?:trả lời )?đúng được ([0-9]+(?:[.,][0-9]+)?) điểm",
            self.clean_markers(body),
            re.I,
        )
        self.points = each[1].replace(",", ".") if each else None
        matches = [
            m
            for m in marker.finditer(body)
            if (boxed and (m[5] or m[6] or m[1])) or (not boxed and not m[6])
        ]
        sections, section, passage = [], None, None
        count = 0
        covered = []
        for index, match in enumerate(matches):
            if match[1] is not None or match[6] is not None:
                section = {
                    "id": f"S{len(sections) + 1}",
                    "title": self.clean_markers(match[1] or match[6]).strip()[:255],
                    "groups": [],
                }
                sections.append(section)
                passage = None
                continue
            if match[4]:
                if match[4] == "quizendpassage":
                    passage = None
                    continue
                if section is None:
                    section = {"id": "S1", "title": "Phần 1", "groups": []}
                    sections.append(section)
                prompt, prompt_end = group_at(body, match.end())
                location = self.location(source, start + match.start())
                passage_issues = []
                passage = {
                    "id": f"g{len(section['groups']) + 1}",
                    "prompt": self.convert(prompt, location, passage_issues),
                    "questions": [],
                }
                if passage_issues:
                    self.warnings.extend(passage_issues)
                section["groups"].append(passage)
                covered.append((match.end(), prompt_end))
                continue
            count += 1
            if count > MAX_QUESTIONS:
                raise PaperError(f"Mỗi đề tối đa {MAX_QUESTIONS} câu.")
            if section is None:
                section = {"id": "S1", "title": "Phần 1", "groups": []}
                sections.append(section)
            stop = matches[index + 1].start() if index + 1 < len(matches) else len(body)
            content = body[match.end() : stop]
            content = re.sub(r"\\end\{(?:ex|questions)\}", "", content)
            location = self.location(source, start + match.start())
            qid = str(sum(len(g["questions"]) for g in section["groups"]) + 1)
            question = self.safe_question(
                self.boxed_question if match[5] else self.question,
                content,
                qid,
                match[2] or self.points,
                location,
            )
            if passage is not None:
                passage["questions"].append(question)
            else:
                section["groups"].append(
                    {"id": f"g{len(section['groups']) + 1}", "questions": [question]}
                )
            covered.append((match.end(), stop))
        if not count:
            raise PaperError(
                "Chưa nhận diện được câu hỏi. Dùng mẫu LaTeX exam hoặc ex_test và kiểm tra file chính."
            )
        # A source review is required when non-structural text falls outside questions.
        outside = body
        for begin, stop in reversed(covered):
            outside = outside[:begin] + outside[stop:]
        outside = marker.sub("", outside)
        outside = self.clean_markers(outside)
        outside = re.sub(r"\\(?:begin|end)\{questions\}", "", outside).strip()
        if boxed:
            # Page headings around a boxed exam are not part of any question.
            outside = ""
        sections = [s for s in sections if s["groups"]]
        if outside:
            self.warnings.append(
                "Có nội dung ngoài câu hỏi. Rà lời dẫn/ngữ liệu trong nguồn và bổ sung vào đề nếu cần."
            )
        for section in sections:
            section.setdefault("instructions", "")
            for group in section["groups"]:
                group.setdefault("prompt", "")
        return {
            "sections": sections,
            "scale10": False,
            "_tikz": self.codes,
            "_source": {
                "format": "latex",
                "main": self.main,
                "files": {**self.sources, **self.extra},
                "images": self.image_refs,
                "warnings": self.warnings,
            },
        }


def tidy_preamble(source):
    """Give repeated packages their options first, so TeX sees no option clash.

    Every line stays where it was; only the first line gains a prefix.
    """
    start = re.search(r"\\documentclass", source)
    stop = source.find(r"\begin{document}")
    if not start or stop < 0 or "PassOptionsToPackage" in source[:stop]:
        return source
    seen, wanted = {}, {}
    for options, names in re.findall(
        r"^[^%\n]*?\\usepackage\s*(?:\[([^\]]*)\])?\s*\{([^{}]*)\}",
        source[:stop],
        re.M,
    ):
        for name in map(str.strip, names.split(",")):
            seen[name] = seen.get(name, 0) + 1
            if options.strip():
                wanted.setdefault(name, []).append(options.strip())
    prefix = "".join(
        f"\\PassOptionsToPackage{{{','.join(dict.fromkeys(options))}}}{{{name}}}"
        for name, options in wanted.items()
        if name in {"xcolor", "tcolorbox"}
        or (seen[name] > 1 and len(set(options)) < seen[name])
    )
    return source[: start.start()] + prefix + source[start.start() :]


def read_latex(filename, raw, save_image, main=None):
    files, sources = project_files(filename, raw, main)
    extra, budget = {}, MAX_SOURCE - sum(len(s) for s in sources.values())
    for name, content in files.items():
        if PurePosixPath(name).suffix.lower() in EXTRA_EXTENSIONS:
            value = content.decode("utf-8", errors="replace")
            if len(value) <= budget:
                extra[name] = value
                budget -= len(value)
    project = LatexProject({**sources, **extra}, main)
    used = [strip_comments(source) for source in sources.values()]
    for name, content in files.items():
        path = PurePosixPath(name)
        if path.suffix.lower() in IMAGE_EXTENSIONS and any(
            path.stem in source for source in used
        ):
            try:
                project.image_refs[name] = save_image(shrink_image(content))
            except PaperError as error:
                project.warnings.append(f"{name}: {error}")
    data = project.parse()
    kept = data.get("_source") or {}
    if kept.get("main") in kept.get("files", {}):
        kept["files"][kept["main"]] = tidy_preamble(kept["files"][kept["main"]])
    return data, project.warnings
