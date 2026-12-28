"""Downloadable teacher templates and original local QA papers."""

from html import escape
from io import BytesIO
import re
from zipfile import ZIP_DEFLATED, ZipFile

SAMPLE_MD = """# Mẫu nhập đề Quiz
@scale10
@section A | Phần A. Đọc hiểu
@shuffle_choices
@group passage | Đọc đoạn văn và trả lời
Lan takes the bus to school. On Fridays she walks with her friend.

@question A01 | MC | 5
How does Lan usually get to school?
@option a | By bus
@option b | By bike
@option c | On foot
@option d | By train
@answer a

@section B | Phần B. Đáp số
@question B01 | NU | 5
Tính $(-2)^2/8$. Ghi một chữ số thập phân.
@answer 0,5
@decimals 1
"""
SAMPLE_KEY = "# Bảng đáp án mẫu\nA/A01 | a\nB/B01 | 0,5\n"


BORDER = 'w:val="single" w:sz="4" w:space="0" w:color="808080"'


def _word_table(rows):
    """Markdown table rows as a Word table, the way answer sheets come."""
    cells = [
        [cell.strip() for cell in row.strip().strip("|").split("|")]
        for row in rows
        if not re.fullmatch(r"[-:| ]+", row.strip())
    ]
    sides = "".join(
        f"<w:{side} {BORDER}/>"
        for side in ("top", "left", "bottom", "right", "insideH", "insideV")
    )
    grid = '<w:gridCol w:w="1600"/>' * max(map(len, cells))
    body = "".join(
        "<w:tr>"
        + "".join(
            f'<w:tc><w:p><w:r><w:t xml:space="preserve">{escape(cell)}</w:t></w:r></w:p></w:tc>'
            for cell in row
        )
        + "</w:tr>"
        for row in cells
    )
    return (
        f'<w:tbl><w:tblPr><w:tblW w:w="0" w:type="auto"/><w:tblBorders>{sides}'
        f"</w:tblBorders></w:tblPr><w:tblGrid>{grid}</w:tblGrid>{body}</w:tbl>"
    )


def word_document(source):
    paragraphs = []
    table = []
    for line in [*source.splitlines(), ""]:
        if line.startswith("|"):
            table.append(line)
            continue
        if table:
            paragraphs.append(_word_table(table))
            table = []
        style = (
            "Title"
            if line.startswith(("Tên đề:", "# "))
            else "Heading1" if re.match(r"Phần\s", line, re.I) else "Normal"
        )
        bold = "<w:rPr><w:b/></w:rPr>" if re.match(r"Câu\s+\d+", line) else ""
        paragraphs.append(
            f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr><w:r>{bold}<w:t xml:space="preserve">{escape(line)}</w:t></w:r></w:p>'
        )
    result = BytesIO()
    with ZipFile(result, "w", compression=ZIP_DEFLATED) as zipfile:
        zipfile.writestr(
            "[Content_Types].xml",
            """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>""",
        )
        zipfile.writestr(
            "_rels/.rels",
            """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>""",
        )
        zipfile.writestr(
            "word/document.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:body>"""
            + "".join(paragraphs)
            + '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="1080" w:right="1080" w:bottom="1080" w:left="1080"/></w:sectPr></w:body></w:document>',
        )
        zipfile.writestr(
            "word/_rels/document.xml.rels",
            """<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="styles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>""",
        )
        zipfile.writestr(
            "word/styles.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/><w:sz w:val="24"/><w:color w:val="000000"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="60" w:line="276" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:after="240"/></w:pPr><w:rPr><w:b/><w:sz w:val="32"/><w:color w:val="000000"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="180" w:after="100"/></w:pPr><w:rPr><w:b/><w:sz w:val="27"/><w:color w:val="000000"/></w:rPr></w:style>
</w:styles>""",
        )
    return result.getvalue()


SIMPLE_MD = """Phần I. Trắc nghiệm

Câu 1. Số nào bằng một nửa?
A. 0,25
B. 0,5
C. 2
Đáp án: B
Điểm: 1
Kiến thức: Phân số
Thẻ: phân số, số thập phân

Câu 2. Chọn các số chẵn.
A. 2
B. 3
C. 4
Đáp án: A, C

Phần II. Trả lời

Câu 3. Viết phân số một phần tư dưới dạng số thập phân.
Loại: Đáp số
Đáp án: 0,25
Điểm: 1

Câu 4. Giải thích cách đổi phân số thành số thập phân.
Loại: Tự luận
Điểm: 2
"""

SIMPLE_KEY = """Câu | Đáp án
--- | ---
1 | B
2 | A, C
3 | 0,25
"""
