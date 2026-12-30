import hashlib
import os
from io import BytesIO
from pathlib import Path

import pytest
from pypdf import PdfReader

from cvauto.render.render import render_cv


def _baseline(page, target):
    positions = []

    def visit(text, cm, tm, _font, _size):
        if target in text:
            positions.append(cm[5] + cm[3] * tm[5])

    page.extract_text(visitor_text=visit)
    y, = positions
    return y


def test_real_one_page_pdf_uses_black_embedded_fonts_and_reports_exact_slack(cv_doc):
    bullet = cv_doc['sections'][0]['bullets'][0]
    bullet['text'] = 'Analyst · Northbridge · 2026 — ' + bullet['text']
    cv_doc['sections'].append({'heading': 'Technical skills', 'bullets': [
        {'id': 'python', 'text': 'Python'}, {'id': 'sql', 'text': 'SQL'},
    ]})
    result = render_cv(cv_doc)
    assert result.pdf.startswith(b'%PDF-')
    reader = PdfReader(BytesIO(result.pdf))
    page = reader.pages[0]
    text = ' '.join(page.extract_text().split())
    assert all(field in text for field in (
        'Alex Morgan', 'alex.morgan@example.com | +44 7700 900123', 'EXPERIENCE',
        '• Analyst · Northbridge · 2026 — Built a Python parser', 'TECHNICAL SKILLS Python; SQL',
    ))
    arial = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts' / 'arial.ttf'
    if arial.is_file():
        assert any('Arial' in font.get_object()['/BaseFont'] for font in page['/Resources']['/Font'].values())
    colors = {tuple(args) for args, op in page.get_contents().operations
              if op in (b'g', b'G', b'rg', b'RG', b'k', b'K', b'sc', b'SC', b'scn', b'SCN')}
    assert colors and colors <= {(0,), (0, 0, 0), (0, 0, 0, 1)}
    assert result.layout.pages == len(reader.pages) == result.ats_text_ok == 1
    assert result.layout.slack_lines > 0 and result.layout.overflow_lines == 0
    # The body line box ends 2 pt below its baseline; the page has a 38 pt bottom margin.
    assert 12 * result.layout.slack_lines == pytest.approx(_baseline(page, 'Python; SQL') - 2 - 38)
    assert result.layout.slack_lines + result.layout.used_lines == pytest.approx(766 / 12)
    assert result.pdf_sha256 == hashlib.sha256(result.pdf).hexdigest()
    assert render_cv(cv_doc).pdf == result.pdf


def test_real_long_cv_records_second_page_overflow(cv_doc):
    cv_doc['sections'][0]['bullets'] = [
        {'id': f'long.{i}', 'text': f'Built and tested a separate pricing model for synthetic scenario {i}.'}
        for i in range(75)
    ]
    result = render_cv(cv_doc)
    reader = PdfReader(BytesIO(result.pdf))
    assert result.layout.pages == len(reader.pages) == 2
    assert result.layout.overflow_lines > 0 and result.layout.slack_lines == 0
    page = reader.pages[1]
    used = float(page.mediabox.height) - _baseline(page, 'synthetic scenario 74.') + 2 - 38
    assert 12 * result.layout.overflow_lines == pytest.approx(used)
    assert result.ats_text_ok == 0
