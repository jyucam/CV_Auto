import hashlib
import json
import os
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from uuid import uuid4

import typst

from cvauto.db.store import Repository, Row, Store, canonical_json, now
from cvauto.domain.models import CVDocument

from .ats_check import check_pdf
from .overflow import Layout, measure_end

TEMPLATE = Path(__file__).parent / 'templates' / 'classic.typ'


@cache
def _arial_fonts() -> TemporaryDirectory | None:
    fonts = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'
    files = [fonts / name for name in ('arial.ttf', 'arialbd.ttf', 'ariali.ttf', 'arialbi.ttf')]
    if not all(file.is_file() for file in files):
        return None
    # Typst scans directories, not individual font paths. Stage only Arial, once per process.
    directory = TemporaryDirectory(prefix='cvauto-arial-')
    for file in files:
        copyfile(file, Path(directory.name) / file.name)
    return directory


@dataclass(frozen=True)
class RenderedCV:
    pdf: bytes
    pdf_sha256: str
    layout: Layout
    ats_text_ok: int


def render_cv(document: dict | CVDocument) -> RenderedCV:
    model = document if isinstance(document, CVDocument) else CVDocument.model_validate(document)
    return render_document(model.model_dump(), TEMPLATE, 'cv')


def render_document(doc: dict, template: Path, key: str, *, expected: list[str | None] | None = None) -> RenderedCV:
    arial = _arial_fonts()
    compiler = typst.Compiler(template, sys_inputs={key: canonical_json(doc)},
                              font_paths=[arial.name] if arial else [], ignore_system_fonts=arial is not None)
    pdf = compiler.compile(timestamp=0)
    marker, = json.loads(compiler.query(f'<{key}-end>', field='value'))
    pages, ats_ok = check_pdf(pdf, doc, expected=expected)
    return RenderedCV(pdf, hashlib.sha256(pdf).hexdigest(), measure_end(marker, pages), ats_ok)


def save_version(repo: Repository, store: Store, role: Row, document: dict | CVDocument, *, variant: str,
                 origin: str, parent_id: int | None = None, rendered: RenderedCV | None = None) -> Row:
    model = document if isinstance(document, CVDocument) else CVDocument.model_validate(document)
    return save_rendered(repo, store, role, model.model_dump(), rendered or render_cv(model), table='cv_versions',
                         suffix='CV', variant=variant, origin=origin, parent_id=parent_id)


def save_rendered(repo: Repository, store: Store, role: Row, doc: dict, result: RenderedCV, *,
                  table: str, suffix: str, variant: str, origin: str, parent_id: int | None) -> Row:
    label = f"{doc['contact'].get('name') or 'Candidate'}_{role['company']}_{suffix}"
    filename = re.sub(r'[^\w-]+', '_', label).strip('_')[:120] + '.pdf'
    path = store.artifacts / 'pdf' / uuid4().hex / filename
    path.parent.mkdir(parents=True)
    path.write_bytes(result.pdf)
    return repo.insert(table, role_id=role['id'], parent_id=parent_id, variant=variant, doc_json=doc,
                       pdf_path=str(path.relative_to(store.artifacts)), pdf_sha256=result.pdf_sha256, filename=filename,
                       pages=result.layout.pages, overflow_lines=result.layout.overflow_lines,
                       slack_lines=result.layout.slack_lines, ats_text_ok=result.ats_text_ok, origin=origin, created_at=now())
