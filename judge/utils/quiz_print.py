"""Turn a Quiz draft into a LaTeX document for printing.

The text goes through the student page renderer first, so paper and screen show
the same content. Only then is the sanitized HTML written as LaTeX.
"""

import random
import re
import unicodedata

from bs4 import BeautifulSoup, NavigableString, Tag

from judge.utils.quiz_paper import PaperError

ASSET_URL = re.compile(
    r"/asset/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})/|^asset:([0-9a-f-]{36})$"
)
BLANK = re.compile(r"\[\[(\d{1,2})\]\]")
PENDING = re.compile(r"\[(?:HÌNH TIKZ|CÔNG THỨC WORD|ẢNH WORD)[^\]]*\]")
MODES = {"paper", "both", "key"}
SIZES = {"11pt", "12pt", "13pt"}
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
SPECIAL = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "$": r"\$",
    "&": r"\&",
    "#": r"\#",
    "%": r"\%",
    "_": r"\_",
    "^": r"\textasciicircum{}",
    "~": r"\textasciitilde{}",
}
BLOCKS = {
    *("p div ul ol li table pre blockquote hr h1 h2 h3 h4 h5 h6 center dl".split()),
    *("details summary dt dd".split()),
}
PREAMBLE = r"""
\usepackage[a4paper,margin=2cm,bottom=2.2cm]{geometry}
\usepackage{amsmath,mathtools,cancel,graphicx,array,multicol,needspace,lastpage}
\usepackage[dvipsnames]{xcolor}
\usepackage[normalem]{ulem}
\usepackage{fontspec}
\usepackage{unicode-math}
\usepackage[version=4]{mhchem}
\setmainfont{STIXTwoText}[Extension=.otf,UprightFont=*-Regular,BoldFont=*-Bold,ItalicFont=*-Italic,BoldItalicFont=*-BoldItalic,Ligatures=TeXOff]
\setmonofont{DejaVuSansMono.ttf}[Scale=.85]
\setmathfont{STIXTwoMath-Regular.otf}
\newfontfamily\qsymbol{DejaVuSans.ttf}[Ligatures=TeXOff]
\pagestyle{plain}
\makeatletter
\def\@oddfoot{\hfil\footnotesize Trang \thepage/\pageref{LastPage}\hfil}
\let\@evenfoot\@oddfoot
\makeatother
\setlength{\parindent}{0pt}
\setlength{\parskip}{3pt plus 1pt}
\setlength{\columnsep}{8mm}
\renewcommand{\arraystretch}{1.25}
\setlength{\emergencystretch}{3em}
\raggedbottom
\AtBeginDocument{%
  \providecommand{\degree}{^{\circ}}\providecommand{\R}{\mathbb{R}}%
  \providecommand{\N}{\mathbb{N}}\providecommand{\Z}{\mathbb{Z}}%
  \providecommand{\lt}{<}\providecommand{\gt}{>}\providecommand{\bold}{\mathbf}%
  \providecommand{\wideparen}{\overparen}\providecommand{\llbracket}{[\![}%
  \providecommand{\htmlClass}[2]{##2}\providecommand{\Reals}{\mathbb{R}}%
}
% A picture never exceeds the line, nor two fifths of the page.
\newsavebox{\qbox}
\newdimen\qroom
\newcommand{\qimage}[3]{{\ifdim\qroom=0pt \qroom=\linewidth\fi\sbox{\qbox}{\includegraphics[width=#2]{#1}}%
  \ifdim\ht\qbox>.4\textheight\sbox{\qbox}{\includegraphics[height=.4\textheight]{#1}}\fi
  \ifdim\wd\qbox>#3\qroom\sbox{\qbox}{\resizebox{#3\qroom}{!}{\usebox{\qbox}}}\fi
  \ifdim#3pt=1pt
    \ifdim\wd\qbox>.5\linewidth\par{\centering\usebox{\qbox}\par}%
    \else\ifdim\ht\qbox>2em\raisebox{\dimexpr.3em-.5\ht\qbox}{\usebox{\qbox}}\else\usebox{\qbox}\fi\fi
  \else\raisebox{\dimexpr.7em-\ht\qbox}{\usebox{\qbox}}\fi}}
% Choices sit on four, two or one column, whichever fits.
\newdimen\qwide \newcount\qcols \newcount\qat
\newcommand{\qlabel}[1]{\textbf{#1}\hspace{.45em}}
\newcommand{\qchoices}[2]{\begingroup\qroom=\linewidth
  \qwide=0pt\long\def\qitem##1##2{\setbox0=\hbox{\qlabel{##1}##2}\ifdim\wd0>\qwide\qwide=\wd0\fi}#2%
  \qcols=#1\advance\qwide by .6em
  \ifnum\qcols=0 \qcols=1
  \else\ifnum\qcols=2 \ifdim\qwide>.5\linewidth\qcols=1\fi
  \else\qcols=4 \ifdim\qwide>.25\linewidth\qcols=2\fi\ifdim\qwide>.5\linewidth\qcols=1\fi\fi\fi
  \par\qat=0
  \ifnum\qcols=1
    \long\def\qitem##1##2{\par\hangindent=1.6em\hangafter=1\makebox[1.6em][l]{\textbf{##1}}##2\par}#2%
  \else
    \long\def\qitem##1##2{\begin{minipage}[t]{\dimexpr\linewidth/\qcols}\raggedright\hangindent=1.6em\hangafter=1\makebox[1.6em][l]{\textbf{##1}}##2\strut\end{minipage}%
      \advance\qat by 1 \ifnum\qat=\qcols\qat=0 \par\else\hspace{0pt}\fi}#2\par
  \fi\endgroup}
\newcommand{\qline}{\par\noindent\makebox[\linewidth]{\rule{0pt}{1.9em}\dotfill}\par}
\newcommand{\qgap}[1]{\makebox[2.8cm]{#1\,\dotfill}}
\newcommand{\qtick}{\fbox{\rule{0pt}{.55em}\rule{.55em}{0pt}}}
"""


def _wide_symbol(char):
    """Characters the text face does not carry go to a broad symbol face."""
    code = ord(char)
    if code < 0x250 or 0x1E00 <= code <= 0x1EFF or 0x2010 <= code <= 0x2044:
        return False
    if 0x370 <= code <= 0x52F or code in {0x20AB, 0x20AC, 0x2116, 0x2122}:
        return False
    return not unicodedata.combining(char)


def escape(value):
    out = []
    for char in unicodedata.normalize("NFC", str(value)):
        if char in SPECIAL:
            out.append(SPECIAL[char])
        elif char in "\u200b\u200c\u200d\ufeff" or 0xFE00 <= ord(char) <= 0xFE0F:
            continue
        elif char == "\xa0":
            out.append("~")
        elif ord(char) < 32 and char not in "\n\t":
            continue
        elif char == "[":
            # Never read as the optional argument of the command before it.
            out.append("{[}")
        elif _wide_symbol(char):
            out.append("{\\qsymbol " + char + "}")
        else:
            out.append(char)
    return "".join(out)


def _sound(formula):
    """A formula that cannot break the rest of the document."""
    bare = re.sub(r"\\[\\{}$%]", "", formula)
    depth = 0
    for char in re.sub(r"(?<!\\)%.*", "", bare):
        depth += (char == "{") - (char == "}")
        if depth < 0:
            return False
    stack = []
    for step, name in re.findall(r"\\(begin|end)\s*\{([^{}]*)\}", formula):
        if step == "begin":
            stack.append(name)
        elif not stack or stack.pop() != name:
            return False
    return (
        depth == 0
        and not stack
        and bare.count("$") % 2 == 0
        and len(re.findall(r"\\left(?![a-zA-Z])", formula))
        == len(re.findall(r"\\right(?![a-zA-Z])", formula))
        and not re.search(r"\\(?:document|input|include|write|openin|read)\b", formula)
        and "{document}" not in formula
        and not re.search(r"(?<!\\)\\[()\[\]]", re.sub(r"\\text\{[^{}]*\}", "", bare))
    )


def formula(value, display):
    value = unicodedata.normalize("NFC", value).strip()
    if not value:
        return ""
    if not _sound(value):
        return "\\texttt{" + escape(value) + "}"
    value = re.sub(r"\n\s*\n", "\n", value)
    value = re.sub(
        r"\\(begin|end)\{(align|gather|alignat|eqnarray|equation|multline)\*?\}",
        lambda m: (
            f"\\{m[1]}{{"
            + {
                "align": "aligned",
                "gather": "gathered",
                "alignat": "alignedat",
                "eqnarray": "aligned",
                "equation": "gathered",
                "multline": "gathered",
            }[m[2]]
            + "}"
        ),
        value,
    )
    value = re.sub(r"\\(textcolor|color)\s*\{\s*#[^{}]*\}", r"\\\1{black}", value)
    # Vietnamese words outside \text are upright text, not missing glyphs.
    value = re.sub(
        r"(?<![A-Za-z\\])[A-Za-z]*[À-ɏḀ-ỿ][A-Za-zÀ-ɏḀ-ỿ]*(?:[ ]+[A-Za-z]*[À-ɏḀ-ỿ][A-Za-zÀ-ɏḀ-ỿ]*)*",
        lambda m: f"\\text{{{m[0]}}}",
        value,
    )
    if re.search(r"(?<!\\)%", value):
        value += "\n"
    return f"\\[{value}\\]" if display else f"\\({value}\\)"


class Writer:
    def __init__(self, render, size_of):
        self.render = render
        self.size_of = size_of
        self.images = {}
        self.notes = []
        self.limit = "1"
        self.blanks = False
        self.inline = False

    def note(self, text):
        if text not in self.notes:
            self.notes.append(text)

    def text(self, value):
        """LaTeX of one content field."""
        value = str(value or "").strip()
        if not value:
            return ""
        for mark in PENDING.findall(value):
            self.note("Còn hình hoặc công thức chưa xử lý: " + mark)
        tree = BeautifulSoup(self.render(value), "html.parser")
        out = self.children(tree)
        out = re.sub(r"(?:\s*\\par\b\s*)+", "\n\\\\par ", out).strip()
        out = re.sub(r"^(?:\\par\s+)+|(?:\s*\\par)+$", "", out)
        # A blank line inside an argument would stop the document.
        return re.sub(r"\n\s*\n", "\n", out)

    def children(self, node):
        return "".join(self.node(child) for child in node.children)

    def plain(self, value):
        value = escape(re.sub(r"\s+", " ", value))
        if self.blanks:
            value = re.sub(r"\{\[\}\{\[\}(\d{1,2})\]\]", r"\\qgap{(\1)}", value)
        return value

    def node(self, node):
        if isinstance(node, NavigableString):
            return self.plain(str(node)) if type(node) is NavigableString else ""
        if not isinstance(node, Tag):
            return ""
        name = node.name
        classes = node.get("class") or []
        if "arithmatex" in classes:
            source = node.get_text()
            found = re.fullmatch(r"\s*\\([(\[])(.*)\\[)\]]\s*", source, re.S)
            body = found[2] if found else source
            display = found[1] == "[" if found else name == "div"
            return formula(body, display)
        if name == "br":
            return "\\par "
        if name == "img":
            return self.image(node)
        if name == "hr":
            return "\\par\\noindent\\rule{\\linewidth}{.4pt}\\par "
        if name == "table":
            return self.table(node)
        if name in {"ul", "ol"}:
            return self.listing(node)
        if name == "pre":
            lines = node.get_text().strip("\n").split("\n")
            return (
                "\\par "
                + "\\par ".join(
                    "\\texttt{" + escape(line).replace(" ", "~") + "}\\strut"
                    for line in lines
                )
                + "\\par "
            )
        if name in {"script", "style", "input", "source"}:
            return ""
        if name in {"iframe", "video", "audio"}:
            self.note("Đề có video hoặc khung nhúng không in được.")
            return "\\textit{(Nội dung trực tuyến)}"
        inner = self.children(node)
        if not inner.strip():
            return inner
        style = re.sub(r"\s", "", str(node.get("style") or "")).lower()
        wrap = {
            "strong": "textbf",
            "b": "textbf",
            "em": "emph",
            "i": "emph",
            "code": "texttt",
            "sup": "textsuperscript",
            "sub": "textsubscript",
        }.get(name)
        if wrap or name == "span":
            commands = [wrap] if wrap else []
            if "text-decoration:underline" in style:
                commands.append("uline")
            if "font-weight:bold" in style:
                commands.append("textbf")
            if "font-style:italic" in style:
                commands.append("emph")
            if commands and "\\par" in inner:
                # These commands take one paragraph at a time.
                parts = [p for p in re.split(r"\\par\s", inner)]
                return "\\par ".join(
                    self.wrapped(commands, p) if p.strip() else p for p in parts
                )
            return self.wrapped(commands, inner)
        if name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            return f"\\par \\textbf{{{inner.replace(chr(92) + 'par ', ' ')}}}\\par "
        if self.inline and name in {"p", "div", "center"} and self.only_image(node):
            return inner.strip()
        if name == "center" or "text-align:center" in style:
            return f"\\par {{\\centering {inner}\\par}}"
        if "text-align:right" in style:
            return f"\\par {{\\raggedleft {inner}\\par}}"
        if name == "p" and self.only_image(node):
            return f"\\par {{\\centering {inner}\\par}}"
        if name == "blockquote":
            return f"\\par {{\\leftskip=1.5em {inner}\\par}}"
        if name in BLOCKS:
            return f"\\par {inner}\\par "
        return inner

    @staticmethod
    def wrapped(commands, inner):
        # Display formulas cannot sit inside a text command.
        if "\\[" in inner:
            return inner
        for command in commands:
            inner = f"\\{command}{{{inner}}}"
        return inner

    @staticmethod
    def only_image(node):
        return bool(node.find("img")) and not node.get_text(strip=True)

    def image(self, node):
        found = ASSET_URL.search(str(node.get("src") or ""))
        if not found:
            if (
                "emojione" in (node.get("class") or [])
                or node.get("alt", "")[:1] == ":"
            ):
                return escape(node.get("title") or "")
            self.note("Ảnh lấy từ trang khác không đưa được vào bản in.")
            return "\\textit{(Ảnh ngoài)}"
        token = found[1] or found[2]
        size = self.size_of(token)
        if not size:
            self.note("Có ảnh không còn trong đề.")
            return "\\textit{(Thiếu ảnh)}"
        width, ending = size
        name = next((k for k, v in self.images.items() if v == token), None)
        if name is None:
            name = f"hinh-{len(self.images) + 1}.{ending}"
            self.images[name] = token
        chosen = re.fullmatch(r"(\d{1,4})(px)?", str(node.get("width") or ""))
        share = re.fullmatch(r"(\d{1,3})%", str(node.get("width") or ""))
        if share:
            length = f"{min(100, int(share[1])) / 100:.2f}\\linewidth"
        else:
            # Screen pixels print a little smaller than on screen.
            length = f"{max(8, (int(chosen[1]) if chosen else width) * 0.6):.0f}bp"
        return f"\\qimage{{{name}}}{{{length}}}{{{self.limit}}}"

    def listing(self, node):
        rows, number = [], 0
        for item in node.find_all("li", recursive=False):
            number += 1
            mark = f"{number}." if node.name == "ol" else "•"
            body = self.children(item).strip()
            body = re.sub(r"^(?:\\par\s+)+", "", body)
            rows.append(
                f"\\hangindent=1.8em\\hangafter=1\\makebox[1.8em][l]{{{mark}}}{body}"
            )
        return "\\par " + "\\par ".join(rows) + "\\par "

    def table(self, node):
        rows = [
            row.find_all(["td", "th"], recursive=False) for row in node.find_all("tr")
        ]
        rows = [row for row in rows if row]
        if not rows:
            return ""
        columns = max(len(row) for row in rows)
        lengths = [
            max((len(r[i].get_text()) for r in rows if i < len(r)), default=0)
            for i in range(columns)
        ]
        limit, self.limit = self.limit, f"{0.9 / columns:.2f}"
        cells = []
        for row in rows:
            line = []
            for cell in row:
                body = self.children(cell).strip()
                body = re.sub(r"^(?:\\par\s+)+|(?:\s*\\par)+$", "", body)
                if cell.name == "th" and body:
                    body = (
                        self.wrapped(["textbf"], body) if "\\par" not in body else body
                    )
                line.append(body)
            cells.append(line + [""] * (columns - len(row)))
        self.limit = limit
        flat = [body for line in cells for body in line]
        if sum(lengths) <= 70 and not any(
            "\\par" in b or "\\[" in b or "\\qimage" in b for b in flat
        ):
            spec = "|" + "c|" * columns
        else:
            # Share the line by content, keeping very short columns readable.
            weights = [min(60, max(8, n)) for n in lengths]
            spec = "|" + "".join(
                f">{{\\raggedright\\arraybackslash}}p{{\\dimexpr{w / sum(weights):.3f}\\linewidth-2\\tabcolsep-.6pt}}|"
                for w in weights
            )
        body = "\\tabularnewline\\hline\n".join(" & ".join(line) for line in cells)
        return (
            f"\\par {{\\centering\\begin{{tabular}}{{{spec}}}\\hline\n"
            f"{body}\\tabularnewline\\hline\\end{{tabular}}\\par}}"
        )


def _is_block(value):
    return any(m in value for m in ("\\par", "\\[", "\\begin{tabular}", "\\centering"))


def _mixed(items, seed):
    """A fixed order that does not give the answer away."""
    order = list(items)
    if len(order) > 1:
        rng = random.Random(seed)
        for _ in range(8):
            rng.shuffle(order)
            if order != list(items):
                break
    return order


def _number(value):
    try:
        return f"{float(str(value).replace(',', '.')):g}".replace(".", ",")
    except ValueError:
        return str(value)


def _bare(options):
    return bool(options) and all(
        str(o.get("text", "")).strip() == LETTERS[i]
        for i, o in enumerate(options[: len(LETTERS)])
    )


def _choices(writer, items, most=4):
    limit, writer.limit = writer.limit, "0.44"
    writer.inline = True
    rows = [(label, writer.text(value)) for label, value in items]
    writer.limit, writer.inline = limit, False
    columns = 0 if any(_is_block(v) for _, v in rows) else most
    body = "".join(f"\\qitem{{{label}}}{{{value}}}" for label, value in rows)
    return f"\\qchoices{{{columns}}}{{{body}}}\n"


def _orders(q, where):
    options = [o for o in q.get("options") or [] if isinstance(o, dict)]
    targets = [o for o in q.get("targets") or [] if isinstance(o, dict)]
    if q.get("kind") == "OR":
        options = _mixed(options, where)
    return options, _mixed(targets, where)


def _answer(q, where):
    """Plain answer text matching the printed order."""
    kind, key = q.get("kind"), q.get("key")
    options, targets = _orders(q, where)
    ids = [o.get("id") for o in options]
    if key in (None, "", [], {}):
        return "Tự luận" if kind == "ES" else ""
    if kind in {"MC", "MA"}:
        return ", ".join(sorted(LETTERS[ids.index(k)] for k in key if k in ids))
    if kind == "TF":
        return "Đúng" if key[0] == "true" else "Sai"
    if kind == "TG":
        return " ".join(
            f"{'abcdefgh'[i % 8]}) {'Đ' if key.get(x) else 'S'}"
            for i, x in enumerate(ids)
        )
    if kind == "MT":
        places = [t.get("id") for t in targets]
        return ", ".join(
            f"{i + 1}–{LETTERS[places.index(key[x])].lower()}"
            for i, x in enumerate(ids)
            if key.get(x) in places
        )
    if kind == "OR":
        return " – ".join(str(ids.index(k) + 1) for k in key if k in ids)
    if kind == "NU":
        wide = q.get("tolerance")
        extra = f" ± {_number(wide)}" if wide not in (None, "", "0", 0) else ""
        return str(key).replace(".", ",").replace("-", "−") + extra
    if kind == "SA":
        return " / ".join(map(str, key[0]))
    if kind == "FB":
        return "; ".join(
            f"({i}) " + " / ".join(map(str, v)) for i, v in enumerate(key, 1)
        )
    return ""


def _space(writer, q, where, room):
    kind = q.get("kind")
    options, targets = _orders(q, where)
    if kind in {"MC", "MA"}:
        if _bare(options):
            return (
                "\\par "
                + "\\hspace{2em}".join(
                    f"\\textbf{{{LETTERS[i]}}}" for i in range(len(options))
                )
                + "\\par\n"
            )
        return _choices(
            writer,
            [(f"{LETTERS[i]}.", o.get("text")) for i, o in enumerate(options[:26])],
            2 if len(options) == 2 else 4,
        )
    if kind == "TF":
        return "\\par \\qtick\\ Đúng\\hspace{3em}\\qtick\\ Sai\\par\n"
    if kind == "TG":
        return _choices(
            writer,
            [("abcdefgh"[i % 8] + ")", o.get("text")) for i, o in enumerate(options)],
            0,
        )
    if kind == "OR":
        return _choices(
            writer, [(f"{i}.", o.get("text")) for i, o in enumerate(options, 1)], 0
        )
    if kind == "MT":
        sides = []
        for items, names in (
            (options, [f"{i}." for i in range(1, 25)]),
            (targets, [f"{c.lower()}." for c in LETTERS]),
        ):
            limit, writer.limit = writer.limit, "0.8"
            rows = "\\par ".join(
                f"\\hangindent=1.6em\\hangafter=1\\makebox[1.6em][l]{{\\textbf{{{n}}}}}{writer.text(o.get('text'))}"
                for n, o in zip(names, items)
            )
            writer.limit = limit
            sides.append(
                f"\\begin{{minipage}}[t]{{.48\\linewidth}}{rows}\\end{{minipage}}"
            )
        return "\\par " + "\\hfill ".join(sides) + "\\par\\smallskip\n"
    if kind == "FB":
        if BLANK.search(str(q.get("body") or "")):
            return ""
        count = len(q.get("key") or []) or 1
        return (
            "\\par "
            + "\\quad ".join(f"\\qgap{{({i + 1})}}" for i in range(count))
            + "\\par\n"
        )
    if kind == "ES":
        return "\\qline" * (8 if room else 0) + "\n"
    return "\\par Trả lời: \\makebox[5cm]{\\dotfill}\\par\n" if room else ""


def document(data, title, options, render, size_of):
    """Return (latex, images, notes, marks): marks map a LaTeX line to a question."""
    mode = options.get("mode") if options.get("mode") in MODES else "paper"
    size = options.get("size") if options.get("size") in SIZES else "12pt"
    two = options.get("columns") == 2
    show_points = options.get("points") is True
    room = options.get("room") is not False
    restart = options.get("restart") is True
    solutions = options.get("solutions") is True
    writer = Writer(render, size_of)
    out = []

    def field(name, limit=200):
        value = options.get(name)
        return escape(" ".join(value.split())[:limit]) if isinstance(value, str) else ""

    school, exam, code = field("school"), field("exam"), field("code", 20)
    try:
        minutes = max(0, min(1440, int(options.get("minutes") or 0)))
    except (TypeError, ValueError):
        minutes = 0
    sections = data.get("sections") if isinstance(data, dict) else None
    if not isinstance(sections, list) or not sections:
        raise PaperError("Đề chưa có nội dung để in.")
    try:
        total = sum(len(g["questions"]) for s in sections for g in s["groups"])
        if not 0 < total <= 400:
            raise PaperError("Đề chưa có câu hỏi để in.")
        answers = []
        body = []
        number = 0
        for si, section in enumerate(sections):
            if restart:
                number = 0
            answers.append((escape(section.get("title") or ""), []))
            if len(sections) > 1 or section.get("instructions"):
                body.append(
                    f"\\needspace{{5\\baselineskip}}\\medskip\\par\\textbf{{{escape(section.get('title') or '')}}}\\par\n"
                )
            body.append(writer.text(section.get("instructions")) + "\\par\n")
            for gi, group in enumerate(section["groups"]):
                if group.get("title"):
                    body.append(
                        f"\\medskip\\par\\textbf{{{escape(group['title'])}}}\\par\n"
                    )
                if group.get("audio"):
                    body.append("\\textit{(Nghe và trả lời)}\\par\n")
                prompt = writer.text(group.get("prompt"))
                if prompt:
                    body.append(f"\\smallskip {{{prompt}\\par}}\n")
                for qi, q in enumerate(group["questions"]):
                    number += 1
                    where = f"{si}.{gi}.{qi}"
                    writer.blanks = q.get("kind") == "FB"
                    content = writer.text(q.get("body"))
                    writer.blanks = False
                    points = (
                        f" \\textit{{({_number(q.get('points', '1'))} điểm)}}"
                        if show_points
                        else ""
                    )
                    body.append(
                        f"%@{where}\n\\needspace{{3\\baselineskip}}\\smallskip\\par"
                        f"\\textbf{{Câu {number}.}}{points} {content}\\par\n"
                        + _space(writer, q, where, room)
                    )
                    answers[-1][1].append(
                        (
                            number,
                            where,
                            _answer(q, where),
                            writer.text(q.get("explanation")) if solutions else "",
                        )
                    )
    except (KeyError, TypeError, AttributeError, IndexError) as error:
        raise PaperError("Bản nháp có phần bị lỗi cấu trúc.") from error

    out.append("\\documentclass[" + (size if size != "13pt" else "12pt") + "]{article}")
    out.append(PREAMBLE)
    if size == "13pt":
        out.append("\\usepackage[fontsize=13pt]{scrextend}")
    out.append("\\begin{document}")

    def head(name):
        left = "\\par ".join(x for x in (school and f"\\textbf{{{school}}}", exam) if x)
        right = [f"\\textbf{{{name}}}"]
        if minutes:
            right.append(f"\\textit{{Thời gian làm bài: {minutes} phút}}")
        if code:
            right.append(f"Mã đề: \\textbf{{{code}}}")
        # Joined first: an f-string cannot hold a backslash before Python 3.12.
        right = "\\par ".join(right)
        if left:
            return (
                f"\\begin{{minipage}}[t]{{.4\\linewidth}}\\centering {left}\\end{{minipage}}\\hfill"
                f"\\begin{{minipage}}[t]{{.56\\linewidth}}\\centering {right}\\end{{minipage}}\\par\\bigskip"
            )
        return f"{{\\centering {right}\\par}}\\bigskip"

    heading = escape(title)
    columns = (
        ("\\begin{multicols}{2}\\raggedcolumns", "\\end{multicols}")
        if two
        else ("", "")
    )
    if mode != "key":
        out.append(head(heading))
        if options.get("student") is not False:
            out.append(
                "Họ và tên: \\dotfill\\ Lớp: \\makebox[2.5cm]{\\dotfill}"
                " Số báo danh: \\makebox[2.8cm]{\\dotfill}\\par\\medskip"
            )
        out.append(columns[0])
        out += body
        out.append(columns[1])
        out.append("\\par\\bigskip{\\centering — Hết —\\par}")
    if mode == "both":
        out.append("\\clearpage")
    if mode != "paper":
        out.append(head("ĐÁP ÁN" + (f" — {heading}" if heading else "")))
        missing = [n for _, rows in answers for n, _, a, _ in rows if not a]
        if missing:
            writer.note(
                "Chưa có đáp án: câu " + ", ".join(map(str, missing[:20])) + "."
            )
        for name, rows in answers:
            if len(answers) > 1:
                out.append(
                    f"\\needspace{{4\\baselineskip}}\\medskip\\par\\textbf{{{name}}}\\par"
                )
            out.append(_key_table(rows))
        if solutions and any(note for _, rows in answers for *_, note in rows):
            out.append("\\bigskip\\par\\textbf{LỜI GIẢI}\\par")
            out.append(columns[0])
            for name, rows in answers:
                if len(answers) > 1 and any(r[3] for r in rows):
                    out.append(f"\\medskip\\par\\textbf{{{name}}}\\par")
                for n, where, answer, note in rows:
                    if note:
                        # The answer stays readable next to its solution.
                        shown = f" \\textbf{{{_shown(answer)}}}." if answer else ""
                        out.append(
                            f"%@{where}\n\\smallskip\\par\\textbf{{Câu {n}.}}{shown} {note}\\par"
                        )
            out.append(columns[1])
    out.append("\\end{document}")
    tex = re.sub(r"\n\s*\n", "\n", "\n".join(out)) + "\n"
    marks = [
        (i, line[2:].strip())
        for i, line in enumerate(tex.split("\n"), 1)
        if line.startswith("%@")
    ]
    return tex, writer.images, writer.notes, marks


def _shown(answer):
    """An answer may carry a formula; keep it as math when it is sound."""
    out, at = "", 0
    for match in re.finditer(r"\$([^$]+)\$", answer):
        out += escape(answer[at : match.start()]) + formula(match[1], False)
        at = match.end()
    return out + escape(answer[at:])


def _key_table(rows):
    wide = max((len(a) for *_, a, _ in rows), default=0)
    each = 5 if wide <= 12 else 2 if wide <= 34 else 1
    share = f"\\dimexpr{1 / each:.3f}\\linewidth-2\\tabcolsep-.6pt"
    spec = "|" + f">{{\\raggedright\\arraybackslash}}p{{{share}}}|" * each
    cells = [f"\\textbf{{{n}.}} {_shown(a) or '…'}" for n, _, a, _ in rows]
    blocks = []
    # Short tables, so that a long key may break across pages.
    step = each * 8
    for i in range(0, len(cells), step):
        part = cells[i : i + step]
        part += [""] * (-len(part) % each)
        lines = [" & ".join(part[j : j + each]) for j in range(0, len(part), each)]
        blocks.append(
            f"\\par\\begin{{tabular}}{{{spec}}}\\hline\n"
            + "\\tabularnewline\\hline\n".join(lines)
            + "\\tabularnewline\\hline\\end{tabular}\\par"
        )
    return "\\nointerlineskip\n".join(blocks)
