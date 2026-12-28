"""The complete documentation PDF (docs/ForgeOps_Complete_Documentation.pdf, built by ``forgeops.pdfbook``).

The book must contain every Markdown document of the project, its internal links must land on a document in the
book, and it must build. Rebuild the committed PDF with ``python -m forgeops.cli docs pdf``.
"""

from __future__ import annotations

import re

import pytest

pytest.importorskip("reportlab")

from forgeops import pdfbook  # noqa: E402

pytestmark = pytest.mark.unit

LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")


def _inline_texts(doc: pdfbook.Doc):
    for block in doc.blocks:
        if block.kind in ("para", "quote", "heading"):
            yield block.text
        elif block.kind == "list":
            yield from (text for _, _, text in block.items)
        elif block.kind == "table":
            for row in block.rows:
                yield from row


def _library() -> pdfbook.Library:
    library = pdfbook.Library()
    for part in pdfbook.book_structure():
        for chapter in part.chapters:
            for path in [chapter.source, *chapter.extras]:
                library.load(path)
    return library


def test_every_markdown_document_has_a_place_in_the_book():
    parts = pdfbook.book_structure()
    placed = {path for part in parts for chapter in part.chapters for path in [chapter.source, *chapter.extras]}
    missing = sorted(set(pdfbook.all_markdown_documents()) - placed)
    assert not missing, f"place these documents in pdfbook.book_structure(): {missing}"
    assert [p.label for p in pdfbook.complete_structure()] == [p.label for p in parts], "no 'Additional documents'"


def test_every_markdown_table_is_parsed_as_a_table():
    """A table whose delimiter row the parser does not recognise would be printed as a paragraph of pipes."""
    stray = []
    for path, doc in _library().docs.items():
        for block in doc.blocks:
            texts = [t for _, _, t in block.items] if block.kind == "list" else [block.text]
            if block.kind in ("para", "list", "quote") and any(t.lstrip().startswith("|") for t in texts):
                stray.append(f"{path}: {texts[0][:60]}")
    assert not stray, "\n".join(stray)


def test_links_between_documents_become_links_inside_the_pdf():
    library = _library()
    broken = []
    for path, doc in library.docs.items():
        for text in _inline_texts(doc):
            for _, target in LINK.findall(text):
                if target.startswith(("http://", "https://", "mailto:")):
                    continue
                file_part, _, fragment = target.partition("#")
                if file_part and not file_part.endswith(".md"):
                    continue  # scripts, JSON, folders and the PDF itself are named, not linked
                resolved = library.resolve(path, target)
                if resolved is None:
                    broken.append(f"{path}: {target} (document not in the book)")
                elif fragment and resolved == "#" + library.docs[_target_doc(path, file_part)].anchor:
                    broken.append(f"{path}: {target} (no heading or anchor '{fragment}')")
    assert not broken, "\n".join(broken)


def _target_doc(current: str, file_part: str) -> str:
    import posixpath

    if not file_part:
        return current
    return posixpath.normpath(posixpath.join(posixpath.dirname(current), file_part))


def test_identifier_columns_are_not_broken_inside_words():
    renderer = pdfbook.Renderer(pdfbook.Fonts(), pdfbook.make_styles(pdfbook.Fonts()), pdfbook.Library())
    rows = [
        ["Tool", "Description"],
        ["`run_approved_sql_diagnostic`", "Runs an approved, parameterised catalog query on the read-only role. " * 4],
    ]
    widths = renderer._column_widths(rows, pdfbook.CONTENT_W, 8)
    _, word = renderer._measure("`run_approved_sql_diagnostic`", 8)
    assert widths[0] >= word + 8
    assert sum(widths) == pytest.approx(pdfbook.CONTENT_W)


def test_a_long_identifier_does_not_squeeze_the_narrow_columns():
    renderer = pdfbook.Renderer(pdfbook.Fonts(), pdfbook.make_styles(pdfbook.Fonts()), pdfbook.Library())
    long_name = "`test_log_handler_masks_secrets_and_follows_the_current_stderr`"
    rows = [
        ["ID", "Severity", "Found by", "Defect", "Fix", "Verified by"],
        ["D-21", "Minor", "Documentation review", "A long description of the defect. " * 6, "The fix. " * 8, long_name],
    ]
    widths = renderer._column_widths(rows, pdfbook.CONTENT_W, 7.2)
    for column, text in enumerate(["D-21", "Severity", "Documentation"]):
        _, word = renderer._measure(text, 7.2, bold=column == 1)
        assert widths[column] >= word + 8, (text, widths)
    assert sum(widths) == pytest.approx(pdfbook.CONTENT_W)


@pytest.mark.slow
def test_the_complete_book_lays_out(tmp_path):
    """Every chapter and appendix fits the page layout (one layout pass; `docs pdf` runs the final passes)."""
    path, pages = pdfbook.build_pdf(tmp_path / "book.pdf", draft=True)
    data = path.read_bytes()
    assert data.startswith(b"%PDF-")
    assert pages >= 150, pages
    assert b"/Outlines" in data  # bookmarks for every part and chapter
