import unicodedata
from io import BytesIO

from pypdf import PdfReader


def _normalized(text: str) -> str:
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().split())


def _font_embedded(font) -> bool:
    font = font.get_object()
    if '/DescendantFonts' in font:
        return all(_font_embedded(child) for child in font['/DescendantFonts'])
    descriptor = font.get('/FontDescriptor')
    return descriptor is not None and any(key in descriptor.get_object() for key in ('/FontFile', '/FontFile2', '/FontFile3'))


def check_pdf(pdf: bytes, doc: dict, *, expected: list[str | None] | None = None) -> tuple[int, int]:
    reader = PdfReader(BytesIO(pdf))
    pages = len(reader.pages)
    if pages != 1:
        return pages, 0
    page = reader.pages[0]
    text = _normalized(page.extract_text())
    fonts = page['/Resources'].get('/Font', {})
    fonts = fonts.get_object() if hasattr(fonts, 'get_object') else fonts
    if expected is None:
        name, email = (doc['contact'].get(field) for field in ('name', 'email'))
        expected = [name, email, *(section['heading'] for section in doc['sections'])]
    return pages, int(bool(fonts) and all(_font_embedded(font) for font in fonts.values())
                      and all(value and _normalized(value) in text for value in expected))
