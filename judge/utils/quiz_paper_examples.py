"""Downloadable teacher templates and original local QA papers."""

from html import escape
from io import BytesIO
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


def word_document(source):
    paragraphs = "".join(
        '<w:p><w:r><w:t xml:space="preserve">' + escape(line) + "</w:t></w:r></w:p>"
        for line in source.splitlines()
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
<w:body>""" + paragraphs + "</w:body></w:document>",
        )
    return result.getvalue()
