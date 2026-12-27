from io import BytesIO

from pypdf import PdfReader

from .models import Page, printable

MAX_PAGES = 200


class PdfError(Exception):
    """Has a message that is safe to show to the user."""


def read_pages(filename: str, data: bytes, is_exam: bool) -> list[Page]:
    if not data.startswith(b"%PDF"):
        raise PdfError(f"{filename} is not a PDF.")
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise PdfError(f"{filename} is password protected.")
        if len(reader.pages) > MAX_PAGES:
            raise PdfError(f"{filename} has more than {MAX_PAGES} pages.")
        # Broken fonts can leave half characters in the text.
        texts = [printable(page.extract_text() or "") for page in reader.pages]
    except PdfError:
        raise
    except Exception as error:  # pypdf raises many different types on broken files
        raise PdfError(f"{filename} could not be read.") from error
    pages = [
        Page(file=filename, number=number, text=text.strip(), is_exam=is_exam)
        for number, text in enumerate(texts, start=1)
        if text.strip()
    ]
    if not pages:
        raise PdfError(f"{filename} has no selectable text. Scanned PDFs are not supported yet.")
    return pages
