"""Private PDF source pages for teacher/AI intake, never student question images."""

from judge.utils.quiz_paper import PaperError

MAX_PAGES = 12


def read_pdf(raw, save_image):
    try:
        import pymupdf
    except ImportError as error:
        raise PaperError("Máy chủ cần cài PyMuPDF để nhập PDF.") from error
    try:
        with pymupdf.open(stream=raw, filetype="pdf") as document:
            if document.needs_pass or not 0 < len(document) <= MAX_PAGES:
                raise PaperError("PDF không được đặt mật khẩu và tối đa 12 trang.")
            pages = []
            for index, page in enumerate(document):
                source = page.get_text(sort=True).strip()
                if len(source) > 50000:
                    raise PaperError("Trang PDF vượt giới hạn văn bản.")
                rect = page.rect
                if not 0 < max(rect.width, rect.height) < 20000:
                    raise PaperError("Kích thước trang PDF không hợp lệ.")
                scale = 1400 / max(rect.width, rect.height)
                image = page.get_pixmap(
                    matrix=pymupdf.Matrix(scale, scale), alpha=False
                )
                token = save_image(image.tobytes("jpeg", jpg_quality=85))
                pages.append({"page": index + 1, "text": source, "image": token})
    except PaperError:
        raise
    except Exception as error:
        raise PaperError(
            "Không đọc được PDF. Hãy kiểm tra hoặc xuất lại tệp."
        ) from error
    text = "\n\n".join(
        p["text"] or f"[Trang PDF {p['page']}: đọc từ ảnh nguồn]" for p in pages
    )
    return {"_pdf": True, "text": text, "pdf_pages": pages}, [
        "PDF được giữ làm nguồn đối chiếu riêng tư. Bấm AI sửa định dạng để đọc; "
        "kiểm tra toàn đề, đặc biệt công thức, gạch chân và ngữ liệu, trước khi giao."
    ]
