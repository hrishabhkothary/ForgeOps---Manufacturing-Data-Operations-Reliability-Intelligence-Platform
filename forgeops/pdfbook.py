"""Build the complete ForgeOps documentation as one PDF: ``docs/ForgeOps_Complete_Documentation.pdf``.

Everything in the PDF comes from the repository, so it stays in step with the project: the Markdown documentation
(README, ARCHITECTURE, BUILD_PROGRESS, docs 00-17, the module documents, the scenarios, the runbooks in
``knowledge_base/``, the drop-folder README) and the references generated from the code (``docs/reference/``).
Mermaid diagrams in the Markdown are drawn natively (flowcharts), rendered as sequence charts, or tabulated (entity
relationships). Links between documents become links inside the PDF. Any Markdown document not placed explicitly in
the book is appended automatically, so nothing can be left out silently.

Run:  python -m forgeops.cli docs all    (refresh the generated references)
      python -m forgeops.cli docs pdf    (build the PDF)
"""

from __future__ import annotations

import datetime as dt
import os
import posixpath
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from forgeops import __version__
from forgeops.paths import PROJECT_ROOT

try:
    from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (
        BaseDocTemplate,
        CondPageBreak,
        Flowable,
        Frame,
        HRFlowable,
        KeepTogether,
        NextPageTemplate,
        PageBreak,
        PageTemplate,
        Paragraph,
        Spacer,
        Table,
        TableStyle,
        XPreformatted,
    )
    from reportlab.platypus.tableofcontents import TableOfContents
except ImportError as exc:  # pragma: no cover - reportlab is a development dependency
    raise ImportError("Building the PDF needs reportlab: python -m pip install -r requirements-dev.txt") from exc

OUTPUT = PROJECT_ROOT / "docs" / "ForgeOps_Complete_Documentation.pdf"

NAVY = colors.HexColor("#1F3A5F")
BLUE = colors.HexColor("#257DE0")
INK = colors.HexColor("#191919")
MUTED = colors.HexColor("#5F6B7A")
LINE_C = colors.HexColor("#D5DBE3")
SOFT = colors.HexColor("#F3F6FA")
CODE_BG = colors.HexColor("#F4F6F9")
HEADER_BG = colors.HexColor("#E8EEF6")
ACCENT = {
    "app": colors.HexColor("#E3EEFB"),
    "svc": colors.HexColor("#EAF6F1"),
    "ext": colors.HexColor("#FDF1E9"),
    "db": colors.HexColor("#F1ECFB"),
    "warn": colors.HexColor("#FDEDED"),
    "plain": colors.white,
}
STROKE = {
    "app": colors.HexColor("#257DE0"),
    "svc": colors.HexColor("#00A37A"),
    "ext": colors.HexColor("#F47230"),
    "db": colors.HexColor("#6A4CE2"),
    "warn": colors.HexColor("#DC3C3D"),
    "plain": colors.HexColor("#8A96A6"),
}

PAGE_W, PAGE_H = A4
MARGIN_X = 18 * mm
MARGIN_TOP = 22 * mm
MARGIN_BOTTOM = 18 * mm
CONTENT_W = PAGE_W - 2 * MARGIN_X


# =========================================================================== book structure


@dataclass
class Chapter:
    source: str  # repository-relative path of the main Markdown document
    title: str | None = None  # override of the document's first heading
    extras: list[str] = field(default_factory=list)  # appended as sections (headings shifted one level down)


@dataclass
class Part:
    label: str
    title: str
    description: str
    chapters: list[Chapter]
    appendix: bool = False


RUNBOOK_ORDER = [
    "sop-investigating-a-support-request",
    "runbook-partner-integration-failures",
    "runbook-duplicate-serial-numbers",
    "runbook-missing-production-data",
    "sop-performing-reconciliation",
    "sop-conducting-a-root-cause-analysis",
    "sop-validating-a-release",
    "sop-escalating-unresolved-issues",
    "runbook-partner-schema-changes",
    "runbook-delayed-data-synchronisation",
    "runbook-production-shipment-mismatch",
    "runbook-event-sequence-anomalies",
    "runbook-dead-letter-queue-operations",
]


def _runbooks() -> list[str]:
    files = {p.stem: p for p in (PROJECT_ROOT / "knowledge_base").glob("*.md")}
    ordered = [s for s in RUNBOOK_ORDER if s in files] + sorted(set(files) - set(RUNBOOK_ORDER))
    return [f"knowledge_base/{s}.md" for s in ordered]


def book_structure() -> list[Part]:
    modules = sorted((PROJECT_ROOT / "docs" / "03_Module_Documentation").glob("0*.md"))
    return [
        Part(
            "Part I",
            "Understanding ForgeOps",
            "What ForgeOps is, which industry problem it solves and how, its requirements, and the seven realistic "
            "problem scenarios that the demonstration data contains.",
            [
                Chapter("README.md", "ForgeOps at a glance"),
                Chapter("docs/00_Project_Overview.md"),
                Chapter("docs/01_Requirements_and_Functional_Specifications.md"),
                Chapter("docs/scenarios/Demonstration_Scenarios_and_Sample_RCAs.md"),
            ],
        ),
        Part(
            "Part II",
            "Getting started: install, run and use ForgeOps",
            "A hand-held, step-by-step installation and usage guide for Windows (every command, what it does, what "
            "success looks like and what to do if it fails), a screen-by-screen guide to the web interface and a "
            "one-page quick reference.",
            [
                Chapter("docs/12_Beginner_Installation_and_Setup_Handbook.md"),
                Chapter("docs/15_User_Interface_Guide.md"),
                Chapter("docs/16_Quick_Reference.md"),
            ],
        ),
        Part(
            "Part III",
            "Architecture and technology",
            "How the system is built: components, data flows, security architecture, how the modules communicate, and "
            "why every technology in the stack was chosen.",
            [
                Chapter("ARCHITECTURE.md", "Architecture at a glance"),
                Chapter("docs/02_System_Architecture.md"),
                Chapter("docs/04_Technology_Stack_and_Justification.md"),
            ],
        ),
        Part(
            "Part IV",
            "The modules",
            "One chapter per module - purpose, problem, how it works, components, inputs and outputs, database and API "
            "dependencies, interactions, business rules, usage, example workflows and implementation files.",
            [Chapter("docs/03_Module_Documentation/README.md", "Module overview")]
            + [Chapter(p.relative_to(PROJECT_ROOT).as_posix()) for p in modules],
        ),
        Part(
            "Part V",
            "Technical handbooks",
            "Deep dives: the database, the REST API, the SQL investigations, partner integrations, and ResolveIQ with "
            "its Model Context Protocol server.",
            [
                Chapter("docs/05_Database_Documentation.md"),
                Chapter("docs/06_API_Documentation.md"),
                Chapter("docs/07_SQL_Investigation_Handbook.md"),
                Chapter("docs/08_PartnerSync_Integration_Handbook.md", extras=["data/inbound/README.md"]),
                Chapter("docs/09_ResolveIQ_and_MCP_Technical_Handbook.md"),
            ],
        ),
        Part(
            "Part VI",
            "Operations, quality and the future",
            "Standard operating procedures and all runbooks, the executed test and UAT results, deployment guidance, the "
            "roadmap, the final build status and a glossary with frequently asked questions.",
            [
                Chapter("docs/11_SOP_and_Operational_Runbooks.md", extras=_runbooks()),
                Chapter("docs/10_Testing_and_UAT_Report.md"),
                Chapter("docs/13_Deployment_Guide.md"),
                Chapter("docs/14_Future_Roadmap.md"),
                Chapter("BUILD_PROGRESS.md", "Build progress and final status"),
                Chapter("docs/17_Glossary_and_FAQ.md"),
            ],
        ),
        Part(
            "Appendices",
            "Reference generated from the code",
            "These appendices are generated from the source code by `python -m forgeops.cli docs all` and checked by an "
            "automated test, so they always describe exactly what exists.",
            [
                Chapter("docs/reference/cli_and_scripts_reference.md"),
                Chapter("docs/reference/configuration_reference.md"),
                Chapter("docs/reference/api_endpoint_reference.md"),
                Chapter("docs/reference/sql_catalog_reference.md"),
                Chapter("docs/reference/database_schema_reference.md"),
                Chapter("docs/reference/dependency_reference.md"),
                Chapter("docs/reference/project_structure.md"),
            ],
            appendix=True,
        ),
    ]


def all_markdown_documents() -> list[str]:
    """Every Markdown document of the project (the PDF must contain all of them)."""
    paths = [PROJECT_ROOT / "README.md", PROJECT_ROOT / "ARCHITECTURE.md", PROJECT_ROOT / "BUILD_PROGRESS.md"]
    paths += list((PROJECT_ROOT / "docs").rglob("*.md"))
    paths += list((PROJECT_ROOT / "knowledge_base").glob("*.md"))
    paths += list((PROJECT_ROOT / "data").rglob("README.md"))
    return sorted({p.relative_to(PROJECT_ROOT).as_posix() for p in paths if p.is_file()})


def complete_structure() -> list[Part]:
    parts = book_structure()
    placed = {c.source for p in parts for c in p.chapters} | {e for p in parts for c in p.chapters for e in c.extras}
    missing = [d for d in all_markdown_documents() if d not in placed]
    if missing:
        parts.insert(
            len(parts) - 1,
            Part(
                "Part VII",
                "Additional documents",
                "Documents added to the repository after this book was structured.",
                [Chapter(d) for d in missing],
            ),
        )
    return parts


# =========================================================================== fonts


class Fonts:
    """Registers Segoe UI / Consolas / Segoe UI Symbol when available (Windows) and checks glyph coverage."""

    FILES = {
        "Body": "segoeui.ttf",
        "Body-Bold": "segoeuib.ttf",
        "Body-Italic": "segoeuii.ttf",
        "Body-BoldItalic": "segoeuiz.ttf",
        "Body-Semibold": "seguisb.ttf",
        "Code": "consola.ttf",
        "Code-Bold": "consolab.ttf",
        "Sym": "seguisym.ttf",
    }
    FALLBACK_CHARS = {
        "\u2714": "yes",
        "\u2705": "[x]",
        "\u26a0": "!",
        "\u2192": "->",
        "\u2190": "<-",
        "\u21c4": "<->",
        "\u2265": ">=",
        "\u2264": "<=",
        "\u2248": "~",
        "\u2014": "-",
        "\u2013": "-",
        "\u2026": "...",
        "\u2022": "*",
        "\u00d7": "x",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2212": "-",
    }

    def __init__(self) -> None:
        font_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        self.truetype = all((font_dir / f).is_file() for f in self.FILES.values())
        self.cmaps: dict[str, set[int]] = {}
        if self.truetype:
            for name, file in self.FILES.items():
                if name not in pdfmetrics.getRegisteredFontNames():
                    pdfmetrics.registerFont(TTFont(name, str(font_dir / file)))
                self.cmaps[name] = set(pdfmetrics.getFont(name).face.charToGlyph)
            from reportlab.pdfbase.pdfmetrics import registerFontFamily

            registerFontFamily(
                "Body", normal="Body", bold="Body-Bold", italic="Body-Italic", boldItalic="Body-BoldItalic"
            )
            registerFontFamily("Code", normal="Code", bold="Code-Bold", italic="Code", boldItalic="Code-Bold")
            self.body, self.bold, self.italic, self.semibold = "Body", "Body-Bold", "Body-Italic", "Body-Semibold"
            self.code, self.code_bold, self.symbol = "Code", "Code-Bold", "Sym"
        else:  # portable fallback: standard PDF fonts (Latin-1 only)
            self.body, self.bold, self.italic, self.semibold = (
                "Helvetica",
                "Helvetica-Bold",
                "Helvetica-Oblique",
                "Helvetica-Bold",
            )
            self.code, self.code_bold, self.symbol = "Courier", "Courier-Bold", None

    def supports(self, font: str, ch: str) -> bool:
        if font in self.cmaps:
            return ord(ch) in self.cmaps[font]
        return ord(ch) < 256

    ESCAPES = str.maketrans({"&": "&amp;", "<": "&lt;", ">": "&gt;", "\t": " "})
    SPECIAL = re.compile(r"[^\x20-\x7e\n]")  # every character except printable ASCII and newlines

    def _glyph(self, ch: str, font: str, markup: bool) -> str:
        if markup and ord(ch) < 32:
            return ""  # control characters cannot be shown
        if self.supports(font, ch):
            return ch
        if markup and self.symbol and self.supports(self.symbol, ch):
            return f'<font name="{self.symbol}">{ch}</font>'
        return self.FALLBACK_CHARS.get(ch, "?")

    def markup(self, text: str, font: str) -> str:
        """Escape ``text`` for a Paragraph and make every character renderable in ``font``."""
        return self.SPECIAL.sub(lambda m: self._glyph(m.group(0), font, True), text.translate(self.ESCAPES))

    def plain(self, text: str, font: str) -> str:
        """Make text renderable without markup (for drawings and preformatted code)."""
        return self.SPECIAL.sub(lambda m: self._glyph(m.group(0), font, False), text.replace("\t", "    "))


# =========================================================================== styles


def make_styles(f: Fonts) -> dict[str, ParagraphStyle]:
    base = ParagraphStyle("Body", fontName=f.body, fontSize=9.4, leading=13.6, textColor=INK, spaceAfter=5)
    s = {
        "body": base,
        "small": ParagraphStyle("Small", parent=base, fontSize=8, leading=11, textColor=MUTED),
        "caption": ParagraphStyle(
            "Caption", parent=base, fontSize=7.8, leading=10.5, textColor=MUTED, alignment=TA_CENTER
        ),
        "source": ParagraphStyle("Source", parent=base, fontSize=8, leading=11, textColor=MUTED, spaceAfter=8),
        "chapter_label": ParagraphStyle(
            "ChapterLabel", parent=base, fontName=f.semibold, fontSize=9, textColor=BLUE, spaceAfter=2, leading=12
        ),
        "h1": ParagraphStyle(
            "H1", parent=base, fontName=f.bold, fontSize=21, leading=26, textColor=NAVY, spaceBefore=0, spaceAfter=4
        ),
        "h2": ParagraphStyle(
            "H2", parent=base, fontName=f.bold, fontSize=13.6, leading=18, textColor=NAVY, spaceBefore=12, spaceAfter=5
        ),
        "h3": ParagraphStyle(
            "H3", parent=base, fontName=f.bold, fontSize=11.2, leading=15, textColor=NAVY, spaceBefore=9, spaceAfter=4
        ),
        "h4": ParagraphStyle(
            "H4", parent=base, fontName=f.bold, fontSize=9.8, leading=13.5, textColor=INK, spaceBefore=7, spaceAfter=3
        ),
        "part_label": ParagraphStyle(
            "PartLabel", parent=base, fontName=f.semibold, fontSize=14, leading=18, textColor=BLUE, spaceAfter=6
        ),
        "part_title": ParagraphStyle(
            "PartTitle", parent=base, fontName=f.bold, fontSize=28, leading=34, textColor=NAVY, spaceAfter=14
        ),
        "part_desc": ParagraphStyle("PartDesc", parent=base, fontSize=11, leading=16, textColor=INK, spaceAfter=14),
        "part_item": ParagraphStyle("PartItem", parent=base, fontSize=10, leading=15, leftIndent=12, textColor=INK),
        "cell": ParagraphStyle("Cell", parent=base, fontSize=8, leading=10.4, spaceAfter=0),
        "cell_head": ParagraphStyle("CellHead", parent=base, fontName=f.bold, fontSize=8, leading=10.4, spaceAfter=0),
        "quote": ParagraphStyle(
            "Quote",
            parent=base,
            fontSize=9,
            leading=13,
            leftIndent=10,
            rightIndent=6,
            borderPadding=(6, 8, 6, 8),
            backColor=colors.HexColor("#FFF7E6"),
            borderColor=colors.HexColor("#F2A600"),
            borderWidth=0.6,
            spaceBefore=6,
            spaceAfter=10,
        ),
        "code": ParagraphStyle(
            "Code",
            fontName=f.code,
            fontSize=7.5,
            leading=9.6,
            textColor=colors.HexColor("#1B2633"),
            backColor=CODE_BG,
            borderColor=LINE_C,
            borderWidth=0.5,
            borderPadding=(5, 6, 5, 6),
            leftIndent=6,
            rightIndent=6,
            spaceBefore=5,
            spaceAfter=9,
        ),
        "toc0": ParagraphStyle(
            "TOC0", parent=base, fontName=f.bold, fontSize=10.5, leading=15, spaceBefore=7, textColor=NAVY
        ),
        "toc1": ParagraphStyle("TOC1", parent=base, fontSize=9.2, leading=12.5, leftIndent=14, spaceAfter=0),
    }
    return s


# =========================================================================== Markdown parsing


@dataclass
class Block:
    kind: str  # heading | para | list | table | code | quote | hr | anchor
    text: str = ""
    level: int = 0
    lang: str = ""
    items: list[tuple[int, str, str]] = field(default_factory=list)  # (indent, marker, text)
    rows: list[list[str]] = field(default_factory=list)
    align: list[str] = field(default_factory=list)


LIST_RE = re.compile(r"^(\s*)([-*]|\d+\.)\s+(.*)$")
HR_RE = re.compile(r"^(-{3,}|\*{3,}|_{3,})$")
ANCHOR_RE = re.compile(r'^<a id="([^"]+)"></a>$')
SEP_CELL = re.compile(r"^:?-+:?$")  # GitHub tables: at least one hyphen, optional alignment colons


def split_row(row: str) -> list[str]:
    cells = re.split(r"(?<!\\)\|", row.strip())
    if cells and not cells[0].strip():
        cells = cells[1:]
    if cells and not cells[-1].strip():
        cells = cells[:-1]
    return [c.strip().replace("\\|", "|") for c in cells]


def parse_markdown(text: str) -> tuple[list[Block], dict[str, str]]:
    lines = text.replace("\r\n", "\n").split("\n")
    front: dict[str, str] = {}
    if lines and lines[0].strip() == "---":
        end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
        if end:
            for ln in lines[1:end]:
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    front[k.strip()] = v.strip()
            lines = lines[end + 1 :]
    blocks: list[Block] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if not s:
            i += 1
            continue
        if s.startswith("<!--"):
            while i < len(lines) and "-->" not in lines[i]:
                i += 1
            i += 1
            continue
        m = ANCHOR_RE.match(s)
        if m:
            blocks.append(Block("anchor", m.group(1)))
            i += 1
            continue
        if s.startswith("```"):
            lang, body = s[3:].strip(), []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                body.append(lines[i])
                i += 1
            i += 1
            blocks.append(Block("code", "\n".join(body).rstrip("\n"), lang=lang))
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", s)
        if m:
            blocks.append(Block("heading", m.group(2).strip(), level=len(m.group(1))))
            i += 1
            continue
        if HR_RE.match(s):
            blocks.append(Block("hr"))
            i += 1
            continue
        if s.startswith("|"):
            raw_rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                raw_rows.append(lines[i])
                i += 1
            rows = [split_row(r) for r in raw_rows]
            if len(rows) >= 2 and rows[1] and all(SEP_CELL.match(c) for c in rows[1]):
                align = [
                    "center" if c.startswith(":") and c.endswith(":") else ("right" if c.endswith(":") else "left")
                    for c in rows[1]
                ]
                body = [rows[0]] + rows[2:]
                width = len(rows[0])
                body = [(r + [""] * width)[:width] for r in body]
                blocks.append(Block("table", rows=body, align=align))
            else:
                blocks.append(Block("para", " ".join(r.strip() for r in raw_rows)))
            continue
        if s.startswith(">"):
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip()[1:].strip())
                i += 1
            blocks.append(Block("quote", " ".join(q for q in quote if q)))
            continue
        if LIST_RE.match(line):
            items: list[list[Any]] = []
            while i < len(lines):
                current = lines[i]
                m = LIST_RE.match(current)
                if m:
                    items.append([len(m.group(1).expandtabs(4)), m.group(2), m.group(3).strip()])
                    i += 1
                    continue
                if not current.strip():
                    j = i + 1
                    while j < len(lines) and not lines[j].strip():
                        j += 1
                    if j < len(lines) and LIST_RE.match(lines[j]):
                        i = j
                        continue
                    break
                if current.startswith((" ", "\t")) and items and not current.strip().startswith(("```", "|")):
                    items[-1][2] += " " + current.strip()
                    i += 1
                    continue
                break
            blocks.append(Block("list", items=[(a, b, c) for a, b, c in items]))
            continue
        para = [s]
        i += 1
        while i < len(lines):
            nxt = lines[i]
            ns = nxt.strip()
            if not ns or ns.startswith(("```", "#", "|", ">", "<!--")) or LIST_RE.match(nxt) or HR_RE.match(ns):
                break
            para.append(ns)
            i += 1
        blocks.append(Block("para", " ".join(para)))
    return blocks, front


def slugify(text: str) -> str:
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = text.strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


# A code span: a run of backticks, the code, the same run again (CommonMark), so ``a`b`` and `` ` `` work.
CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")


def strip_inline(text: str) -> str:
    """Plain text of an inline Markdown string (for widths, titles and outlines)."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = CODE_SPAN.sub(lambda m: m.group(2).strip() or m.group(2), text)
    return text.replace("**", "").replace("*", "")


# =========================================================================== documents and links


@dataclass
class Doc:
    path: str
    blocks: list[Block]
    front: dict[str, str]
    index: int
    anchor: str = ""
    slugs: list[str] = field(default_factory=list)  # one per heading, in order
    anchors: dict[str, str] = field(default_factory=dict)  # fragment -> PDF anchor name


class Library:
    def __init__(self) -> None:
        self.docs: dict[str, Doc] = {}

    def load(self, path: str) -> Doc:
        if path in self.docs:
            return self.docs[path]
        text = (PROJECT_ROOT / path).read_text(encoding="utf-8")
        blocks, front = parse_markdown(text)
        doc = Doc(path, blocks, front, len(self.docs))
        doc.anchor = f"doc{doc.index}"
        seen: dict[str, int] = {}
        for b in blocks:
            if b.kind == "heading":
                slug = slugify(b.text)
                if slug in seen:
                    seen[slug] += 1
                    slug = f"{slug}-{seen[slug]}"
                else:
                    seen[slug] = 0
                doc.slugs.append(slug)
                doc.anchors.setdefault(slug, f"{doc.anchor}-{len(doc.slugs)}")
            elif b.kind == "anchor":
                doc.anchors[b.text] = f"{doc.anchor}-a-{re.sub(r'[^A-Za-z0-9_-]', '_', b.text)}"
        self.docs[path] = doc
        return doc

    def resolve(self, current: str, target: str) -> str | None:
        if target.startswith(("http://", "https://", "mailto:")):
            return target
        path, _, fragment = target.partition("#")
        rel = posixpath.normpath(posixpath.join(posixpath.dirname(current), path)) if path else current
        doc = self.docs.get(rel)
        if doc is None:
            return None
        if fragment and fragment in doc.anchors:
            return "#" + doc.anchors[fragment]
        return "#" + doc.anchor


# =========================================================================== inline Markdown -> Paragraph markup


class Inline:
    def __init__(self, fonts: Fonts, library: Library) -> None:
        self.f = fonts
        self.lib = library

    def __call__(self, text: str, current: str, font: str | None = None) -> str:
        font = font or self.f.body
        codes: list[str] = []

        def keep_code(m: re.Match[str]) -> str:
            value = m.group(2)
            if len(value) > 2 and value[0] == value[-1] == " " and value.strip():  # CommonMark: `` ` `` shows `
                value = value[1:-1]
            codes.append(value)
            return f"\x00{len(codes) - 1}\x00"

        text = CODE_SPAN.sub(keep_code, text)
        links: list[str] = []

        def keep_link(m: re.Match[str]) -> str:
            label, target = m.group(1), m.group(2)
            resolved = self.lib.resolve(current, target)
            inner = self._format(label, font, codes)
            if resolved is None:
                shown = (
                    inner if target in label or target.startswith("#") else f"{inner} ({self.f.markup(target, font)})"
                )
                links.append(shown)
            else:
                links.append(f'<a href="{self.f.markup(resolved, font)}" color="#1F5FAF">{inner}</a>')
            return f"\x01{len(links) - 1}\x01"

        text = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", keep_link, text)
        text = self._format(text, font, codes)
        return re.sub(r"\x01(\d+)\x01", lambda m: links[int(m.group(1))], text)

    def _format(self, text: str, font: str, codes: list[str]) -> str:
        parts = re.split(r"(\x00\d+\x00|\x01\d+\x01)", text)
        out = []
        for part in parts:
            if re.fullmatch(r"\x00\d+\x00|\x01\d+\x01", part or ""):
                out.append(part)
            else:
                out.append(self.f.markup(part, font))
        text = "".join(out)
        text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
        text = re.sub(r"(?<![\*\w])\*(?!\s)(.+?)(?<!\s)\*(?![\*\w])", r"<i>\1</i>", text)

        def code(m: re.Match[str]) -> str:
            value = self.f.markup(codes[int(m.group(1))], self.f.code)
            return f'<font name="{self.f.code}" color="#1B3A5C" backcolor="#EEF2F7">{value}</font>'

        return re.sub(r"\x00(\d+)\x00", code, text)


# =========================================================================== diagrams


class Sketch:
    """Small helper to draw boxes and arrows with wrapped text."""

    def __init__(self, fonts: Fonts, width: float, height: float) -> None:
        self.f = fonts
        self.d = Drawing(width, height)

    def wrap(self, text: str, width: float, size: float, font: str) -> list[str]:
        lines: list[str] = []
        for raw in text.split("\n"):
            words, current = raw.split(" "), ""
            for w in words:
                trial = f"{current} {w}".strip()
                if pdfmetrics.stringWidth(trial, font, size) <= width or not current:
                    current = trial
                else:
                    lines.append(current)
                    current = w
            lines.append(current)
        return lines

    def text(
        self,
        x: float,
        y: float,
        text: str,
        size: float = 7.2,
        font: str | None = None,
        color: Any = INK,
        anchor: str = "middle",
        bg: Any = None,
    ) -> None:
        font = font or self.f.body
        value = self.f.plain(text, font)
        if bg is not None:  # a backing rectangle keeps lines behind the label from striking through it
            w = pdfmetrics.stringWidth(value, font, size)
            left = {"start": x, "middle": x - w / 2, "end": x - w}[anchor]
            self.d.add(Rect(left - 1.5, y - size * 0.3, w + 3, size * 1.22, fillColor=bg, strokeColor=None))
        self.d.add(String(x, y, value, fontName=font, fontSize=size, fillColor=color, textAnchor=anchor))

    def box(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        text: str,
        kind: str = "app",
        size: float = 7.2,
        dashed: bool = False,
        title_bold: bool = True,
    ) -> tuple[float, float, float, float]:
        rect = Rect(x, y, w, h, rx=4, ry=4, fillColor=ACCENT[kind], strokeColor=STROKE[kind], strokeWidth=0.9)
        if dashed:
            rect.strokeDashArray = [3, 2]
        self.d.add(rect)
        rows: list[tuple[str, str]] = []
        for n, part in enumerate(text.split("\n")):
            font = self.f.bold if (n == 0 and title_bold) else self.f.body
            for ln in self.wrap(part, w - 8, size, font):
                rows.append((ln, font))
        lead = size + 1.6
        top = y + h / 2 + (len(rows) * lead) / 2 - size + 0.6
        for k, (ln, font) in enumerate(rows):
            self.text(x + w / 2, top - k * lead, ln, size, font)
        return (x, y, w, h)

    def group(self, x: float, y: float, w: float, h: float, title: str, label_at: str = "top") -> None:
        rect = Rect(
            x,
            y,
            w,
            h,
            rx=6,
            ry=6,
            fillColor=colors.HexColor("#FAFBFD"),
            strokeColor=colors.HexColor("#B8C2CF"),
            strokeWidth=0.7,
        )
        rect.strokeDashArray = [4, 3]
        self.d.add(rect)
        label_y = y + h - 9 if label_at == "top" else y + 5
        self.text(x + 6, label_y, title, 7, self.f.semibold, MUTED, anchor="start")

    def arrow(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        label: str = "",
        dashed: bool = False,
        color: Any = colors.HexColor("#4A5868"),
        label_dx: float = 0,
        label_dy: float = 3,
    ) -> None:
        line = Line(x1, y1, x2, y2, strokeColor=color, strokeWidth=0.9)
        if dashed:
            line.strokeDashArray = [3, 2]
        self.d.add(line)
        import math

        ang = math.atan2(y2 - y1, x2 - x1)
        size = 4.6
        p1 = (x2 - size * math.cos(ang - 0.42), y2 - size * math.sin(ang - 0.42))
        p2 = (x2 - size * math.cos(ang + 0.42), y2 - size * math.sin(ang + 0.42))
        self.d.add(Polygon([x2, y2, p1[0], p1[1], p2[0], p2[1]], fillColor=color, strokeColor=color, strokeWidth=0.4))
        if label:
            self.text((x1 + x2) / 2 + label_dx, (y1 + y2) / 2 + label_dy, label, 6.3, self.f.italic, MUTED)

    def polyline_arrow(
        self, points: list[tuple[float, float]], label: str = "", dashed: bool = False, label_at: int = 0
    ) -> None:
        for (xa, ya), (xb, yb) in zip(points[:-2], points[1:-1], strict=False):
            seg = Line(xa, ya, xb, yb, strokeColor=colors.HexColor("#4A5868"), strokeWidth=0.9)
            if dashed:
                seg.strokeDashArray = [3, 2]
            self.d.add(seg)
        (xa, ya), (xb, yb) = points[-2], points[-1]
        self.arrow(xa, ya, xb, yb, dashed=dashed)
        if label:
            (lx1, ly1), (lx2, ly2) = points[label_at], points[label_at + 1]
            self.text((lx1 + lx2) / 2 + 3, (ly1 + ly2) / 2 + 3, label, 6.3, self.f.italic, MUTED, anchor="start")


def _mid(b: tuple[float, float, float, float], side: str) -> tuple[float, float]:
    x, y, w, h = b
    return {
        "top": (x + w / 2, y + h),
        "bottom": (x + w / 2, y),
        "left": (x, y + h / 2),
        "right": (x + w, y + h / 2),
    }[side]


def diagram_architecture(f: Fonts) -> Drawing:
    s = Sketch(f, 482, 372)
    s.group(110, 312, 372, 58, "Users and AI clients")
    postman = s.box(118, 320, 108, 38, "Postman / scripts\nREST clients", "plain")
    browser = s.box(234, 320, 112, 38, "Browser\nanalysts, admins, viewers, partners", "plain")
    claude = s.box(354, 320, 120, 38, "Claude Code\nor another MCP client", "plain")
    s.group(110, 56, 372, 246, "ForgeOps (local machine)", label_at="bottom")
    api = s.box(118, 250, 108, 38, "FastAPI backend\n:8000, 101 operations", "app")
    ui = s.box(234, 250, 112, 38, "Streamlit UI\n:8501, API client only", "app")
    mcp = s.box(354, 250, 120, 38, "ResolveIQ MCP server\nstdio, 12 read-only tools", "app")
    s.group(118, 72, 356, 166, "Service layer (forgeops package)")
    names = [
        ["Knowledge base", "ForgeOps Core", "Data quality", "SQL Lab"],
        ["PartnerSync", "Audit", "Auth & RBAC", "ResolveIQ"],
    ]
    subs = [
        [
            "runbooks,\nfull-text search",
            "dashboards, incidents,\nSLA, RCA",
            "13 rules,\nfindings",
            "27 queries,\nguard",
        ],
        [
            "ingest, validate, DLQ,\nschemas, reconcile",
            "append-only\ntrail",
            "4 roles,\n23 permissions",
            "agent, tools,\nsafety",
        ],
    ]
    boxes = {}
    for r, row in enumerate(names):
        for c, name in enumerate(row):
            boxes[name] = s.box(126 + c * 87, 166 - r * 84, 81, 50, f"{name}\n{subs[r][c]}", "svc", size=6.8)
    s.group(0, 56, 102, 246, "Partners (simulated)")
    partners = {
        "ACW": s.box(7, 246, 88, 42, "Altamira ACW\ndaily CSV files", "ext", size=6.8),
        "NDS": s.box(7, 193, 88, 42, "Nordhavn NDS\nsigned webhooks", "ext", size=6.8),
        "SPA": s.box(7, 140, 88, 42, "Sundara SPA\nstream + JSON files", "ext", size=6.8),
        "KAG": s.box(7, 86, 88, 42, "Kestrel KAG\nREST API, polled", "ext", size=6.8),
    }
    s.box(170, 0, 150, 44, "PostgreSQL\nowner / app / read-only roles\naudit triggers", "db", size=6.8)
    s.box(348, 0, 126, 44, "Anthropic API\noptional live mode,\nbilled separately", "ext", size=6.8, dashed=True)
    s.arrow(*_mid(postman, "bottom"), *_mid(api, "top"))
    s.arrow(*_mid(browser, "bottom"), *_mid(ui, "top"))
    s.arrow(*_mid(claude, "bottom"), *_mid(mcp, "top"))
    s.arrow(*_mid(ui, "left"), *_mid(api, "right"))
    # Files, webhooks and the stream reach PartnerSync through the API; the Kestrel REST API is polled.
    wire = colors.HexColor("#4A5868")
    for key in ("NDS", "SPA"):
        _, y_mid = _mid(partners[key], "right")
        s.d.add(Line(95, y_mid, 106, y_mid, strokeColor=wire, strokeWidth=0.9))
    s.d.add(Line(106, _mid(partners["SPA"], "right")[1], 106, 267, strokeColor=wire, strokeWidth=0.9))
    s.arrow(95, 267, 118, 267)
    kag_y = _mid(partners["KAG"], "right")[1]
    s.arrow(95, kag_y, boxes["PartnerSync"][0], kag_y, dashed=True)
    s.arrow(172, 250, 172, 238)
    s.text(178, 241, "service calls", 6.3, f.italic, MUTED, anchor="start")
    s.arrow(414, 250, 414, 238)
    s.text(420, 241, "same tools", 6.3, f.italic, MUTED, anchor="start")
    s.arrow(245, 72, 245, 44)
    s.text(251, 47, "SQL (3 roles)", 6.3, f.italic, MUTED, anchor="start")
    r = boxes["ResolveIQ"]
    s.arrow(r[0] + r[2] / 2, r[1], 411, 44, dashed=True)
    s.text(418, 47, "live mode only", 6.3, f.italic, MUTED, anchor="start")
    return s.d


def diagram_backend(f: Fonts) -> Drawing:
    s = Sketch(f, 482, 320)
    steps = [
        ("HTTP request", "plain"),
        ("RequestContextMiddleware\nrequest id, access log, security headers", "app"),
        ("CORS\nonly the UI origins", "app"),
        ("Router (13 router modules)\nPydantic validation of bodies and queries", "app"),
        ("Dependencies\nJWT + revocation check, require(permission) audits denials, DB sessions", "app"),
        ("Service function\nvalidation, business rules, partner scoping, audit (same transaction)", "svc"),
        ("SQLAlchemy 2 session (app or read-only role)\nPostgreSQL", "db"),
    ]
    boxes = []
    for n, (text, kind) in enumerate(steps):
        y = 280 - n * 46
        boxes.append(s.box(60, y, 250, 34, text, kind, size=7))
    for a, b in zip(boxes, boxes[1:], strict=False):
        s.arrow(*_mid(a, "bottom"), *_mid(b, "top"))
    _, service_y = _mid(boxes[5], "right")
    s.box(
        354,
        service_y - 24,
        126,
        48,
        "Error handlers\n{error: code, message, details,\nrequest_id} - no stack traces",
        "warn",
        size=6.8,
    )
    s.arrow(310, service_y, 354, service_y, "domain error", dashed=True)
    return s.d


def diagram_pipeline(f: Fonts) -> Drawing:
    s = Sketch(f, 482, 470)
    channels = [
        "REST poll\ncursor, retries",
        "Partner REST push\nAPI key",
        "CSV / JSON upload",
        "Signed webhook\nHMAC, 5 min window",
        "Drop-folder batch",
        "Event stream queue\nSKIP LOCKED",
    ]
    for n, text in enumerate(channels):
        y = 418 - n * 44
        s.box(0, y, 104, 36, text, "ext", size=6.6)
        s.arrow(104, y + 18, 122, y + 18)
    s.d.add(Line(122, 418 - 5 * 44 + 18, 122, 436, strokeColor=colors.HexColor("#4A5868"), strokeWidth=0.9))
    steps = [
        ("Ingestion run\nfile/body hash: duplicate run?", "app"),
        ("Parse\nCSV / JSON, malformed rows flagged", "app"),
        ("Store every raw record\ningestion_records", "app"),
        ("Select schema version\nACTIVE, then DEPRECATED", "app"),
        ("Validate and map to canonical\ntypes, formats, enums, time zones", "app"),
        ("Reference checks\nfacility, line, work order, batch, SKU", "app"),
        ("Business rules\ntimestamps, quantities, firmware version", "app"),
        ("Idempotency\nevent id / record hash", "app"),
        ("Apply (insert-only)\nevents, devices, reports, manifests, shipments", "svc"),
    ]
    boxes = []
    for n, (text, kind) in enumerate(steps):
        y = 424 - n * 52
        boxes.append(s.box(140, y, 178, 38, text, kind, size=6.8))
    s.arrow(122, 436, 140, 436)
    for a, b in zip(boxes, boxes[1:], strict=False):
        s.arrow(*_mid(a, "bottom"), *_mid(b, "top"))
    s.box(
        350,
        410,
        122,
        44,
        "Drift detection\ndrift event; a schema version\nis drafted from it on request",
        "warn",
        size=6.4,
    )
    s.box(350, 346, 122, 44, "Auto incident\n>= 10 records and\n>= 50 % rejected", "warn", size=6.6)
    dlq = s.box(350, 170, 122, 70, "Dead-letter queue\nraw payload + reason,\ncategory, attempts", "warn", size=6.8)
    rep = s.box(
        350, 40, 122, 70, "Reprocess / bulk /\ncorrected payload / discard;\nscheduled retries", "plain", size=6.6
    )
    s.arrow(318, 443, 350, 432)
    s.arrow(318, 436, 350, 372)
    # Validation, reference, business-rule failures and idempotency conflicts all go to the dead-letter queue.
    wire = colors.HexColor("#4A5868")
    rejected_y = [b[1] + b[3] / 2 for b in boxes[4:8]]
    for y in rejected_y:
        s.d.add(Line(318, y, 334, y, strokeColor=wire, strokeWidth=0.9))
    s.d.add(Line(334, min(rejected_y), 334, max(rejected_y), strokeColor=wire, strokeWidth=0.9))
    s.arrow(334, 205, 350, 205)
    s.text(338, 244, "fails / conflict", 6.3, f.italic, MUTED, anchor="start")
    s.arrow(*_mid(dlq, "bottom"), *_mid(rep, "top"))
    schema_y = boxes[3][1] + boxes[3][3] / 2
    s.polyline_arrow([(472, 75), (478, 75), (478, schema_y), (318, schema_y)], "replay", label_at=2)
    return s.d


def diagram_ai(f: Fonts) -> Drawing:
    s = Sketch(f, 482, 360)
    q = s.box(156, 320, 170, 32, "Question + optional ticket\nmode: auto / offline / live", "plain", size=7)
    agent = s.box(146, 268, 190, 34, "agent.investigate()\npermission check, persistence (RIQ-...)", "app", size=7)
    off = s.box(
        6, 196, 210, 46, "Offline engine\nentity extraction, intent,\ndeterministic analyzers (no LLM)", "svc", size=7
    )
    live = s.box(
        266,
        196,
        210,
        46,
        "AnthropicInvestigator\nMessages API tool loop, adaptive thinking,\nJSON-schema output, fallbacks",
        "ext",
        size=6.8,
    )
    s.box(346, 270, 130, 34, "Claude model\nlive mode only", "ext", size=6.8, dashed=True)
    s.box(
        106,
        128,
        270,
        44,
        "execute_tool()\npermission, Pydantic validation, read-only session,\ninjection scan, audit resolveiq.tool.*, evidence E1, E2 ...",
        "app",
        size=6.8,
    )
    tools = s.box(
        6,
        54,
        220,
        50,
        "12 approved tools\nincidents, runbooks, logs, health, DQ dry run, SQL catalog\n(50 rows), batch details, "
        "reconciliation, RCA draft,\nstakeholder update",
        "svc",
        size=6.6,
    )
    ro = s.box(266, 59, 210, 40, "PostgreSQL\nread-only role", "db", size=7)
    s.box(
        6,
        0,
        150,
        46,
        "validate_report()\nuncited findings -> hypotheses,\nunknown references removed,\nchanges -> human approval",
        "warn",
        size=6.5,
    )
    s.box(
        166,
        0,
        150,
        46,
        "Report\nlabelled LIVE / OFFLINE /\nOFFLINE_FALLBACK + warnings\n+ injection flags",
        "app",
        size=6.6,
    )
    s.box(326, 0, 150, 46, "Human actions (explicit)\nsave RCA draft,\nattach to ticket", "plain", size=6.6)
    s.arrow(*_mid(q, "bottom"), *_mid(agent, "top"))
    s.arrow(190, 268, 111, 242, "offline / fallback", label_dx=-26, label_dy=2)
    s.arrow(292, 268, 371, 242, "live", label_dx=10)
    s.arrow(411, 242, 411, 270, dashed=True)
    s.arrow(*_mid(off, "bottom"), 200, 172)
    s.arrow(*_mid(live, "bottom"), 282, 172)
    s.arrow(200, 128, 116, 104)
    s.arrow(*_mid(tools, "right"), *_mid(ro, "left"))
    s.arrow(156, 23, 166, 23)
    s.arrow(316, 23, 326, 23)
    s.polyline_arrow([(146, 285), (2, 285), (2, 23), (6, 23)], "report", label_at=1)
    return s.d


def diagram_sop(f: Fonts) -> Drawing:
    s = Sketch(f, 482, 166)
    t = s.box(0, 98, 104, 66, "Ticket arrives\nmanual, partner,\nmonitor, data quality", "plain", size=6.8)
    inv = s.box(126, 98, 104, 66, "SOP: Investigating\na support request", "app", size=6.8)
    rb = s.box(
        252,
        98,
        104,
        66,
        "Problem-specific runbook\nmissing data, schema change, duplicates, delay, shipment mismatch, event sequence, "
        "integration failure, dead letters",
        "svc",
        size=6.3,
    )
    rec = s.box(378, 98, 104, 66, "SOP: Performing\nreconciliation\n(validate the fix)", "svc", size=6.6)
    rel = s.box(
        0,
        4,
        104,
        54,
        "SOP: Validating\na release (before every\nchange to ForgeOps itself)",
        "plain",
        size=6.4,
        dashed=True,
    )
    esc = s.box(126, 4, 104, 54, "SOP: Escalating\nunresolved issues", "warn", size=6.8)
    close = s.box(252, 4, 104, 54, "Resolve and close", "plain", size=7)
    rca = s.box(378, 4, 104, 54, "SOP: Conducting\nan RCA\n(SEV1/SEV2, recurring)", "app", size=6.6)
    s.arrow(*_mid(t, "right"), *_mid(inv, "left"))
    s.arrow(*_mid(inv, "right"), *_mid(rb, "left"))
    s.arrow(*_mid(rb, "right"), *_mid(rec, "left"))
    s.arrow(*_mid(inv, "bottom"), *_mid(esc, "top"))
    s.text(184, 76, "SLA threshold / other team", 6.3, f.italic, MUTED, anchor="start")
    s.arrow(*_mid(rec, "bottom"), *_mid(rca, "top"))
    s.arrow(*_mid(rca, "left"), *_mid(close, "right"))
    s.arrow(*_mid(rel, "right"), 140, 98, dashed=True)
    return s.d


CUSTOM_DIAGRAMS: dict[tuple[str, int], tuple[str, Callable[[Fonts], Drawing]]] = {
    ("ARCHITECTURE.md", 0): ("ForgeOps at a glance: clients, application, services, database", diagram_architecture),
    ("docs/02_System_Architecture.md", 0): ("High-level architecture", diagram_architecture),
    ("docs/02_System_Architecture.md", 1): ("Backend request processing", diagram_backend),
    ("docs/02_System_Architecture.md", 2): ("PartnerSync ingestion pipeline", diagram_pipeline),
    ("docs/02_System_Architecture.md", 3): ("ResolveIQ investigation architecture", diagram_ai),
    ("docs/11_SOP_and_Operational_Runbooks.md", 0): ("How the SOPs fit together", diagram_sop),
}


def sequence_diagram(f: Fonts, source: str) -> Drawing | None:
    participants: list[str] = []
    labels: dict[str, str] = {}
    events: list[tuple[str, Any]] = []
    numbered = False
    for raw in source.splitlines():
        line = raw.strip()
        if not line or line == "sequenceDiagram":
            continue
        if line == "autonumber":
            numbered = True
            continue
        m = re.match(r"^participant\s+(\w+)(?:\s+as\s+(.+))?$", line)
        if m:
            participants.append(m.group(1))
            labels[m.group(1)] = m.group(2) or m.group(1)
            continue
        m = re.match(r"^loop\s+(.*)$", line)
        if m:
            events.append(("loop", m.group(1)))
            continue
        if line == "end":
            events.append(("end", None))
            continue
        m = re.match(r"^(\w+)\s*(-{1,2})>>?\s*(\w+)\s*:\s*(.*)$", line)
        if m:
            for p in (m.group(1), m.group(3)):
                if p not in participants:
                    participants.append(p)
                    labels.setdefault(p, p)
            events.append(("msg", (m.group(1), m.group(3), m.group(4), m.group(2) == "--")))
    if not participants:
        return None
    width = 482
    n = len(participants)
    margin = 48
    step = (width - 2 * margin) / max(n - 1, 1)
    xs = {p: margin + i * step for i, p in enumerate(participants)}
    size = 6.6
    rows: list[tuple[str, Any, list[str]]] = []
    for kind, data in events:
        if kind == "msg":
            a, b, text, dashed = data
            span = abs(xs[a] - xs[b]) or 110
            label_lines = Sketch(f, 1, 1).wrap(text, max(span - 8, 96), size, f.body)
            rows.append((kind, data, label_lines))
        else:
            rows.append((kind, data, []))
    header_h = 34
    row_heights = [10 + 8.2 * max(len(r[2]), 1) if r[0] == "msg" else (12 if r[0] == "loop" else 4) for r in rows]
    height = header_h + sum(row_heights) + 20
    s = Sketch(f, width, height)
    top = height - 4
    for p in participants:
        box_w = min(step - 8, 104) if n > 1 else 120
        s.box(xs[p] - box_w / 2, top - 28, box_w, 28, labels[p], "app", size=6.6, title_bold=False)
        line = Line(xs[p], top - 28, xs[p], 6, strokeColor=colors.HexColor("#9AA6B5"), strokeWidth=0.6)
        line.strokeDashArray = [2, 2]
        s.d.add(line)
    y = top - header_h
    counter = 0
    loop_stack: list[tuple[float, str]] = []
    for (kind, data, label_lines), rh in zip(rows, row_heights, strict=True):
        if kind == "loop":
            loop_stack.append((y, data))
            y -= rh
            continue
        if kind == "end":
            if loop_stack:
                y0, text = loop_stack.pop()
                rect = Rect(
                    10,
                    y + 2,
                    width - 20,
                    y0 - y - 2,
                    fillColor=None,
                    strokeColor=colors.HexColor("#B8C2CF"),
                    strokeWidth=0.7,
                )
                rect.strokeDashArray = [4, 3]
                s.d.add(rect)
                s.text(14, y0 - 8, f"loop: {text}", 6.3, f.semibold, MUTED, anchor="start", bg=colors.white)
            y -= rh
            continue
        a, b, _text, dashed = data
        counter += 1
        y -= rh
        line_y = y + 4
        if numbered:
            label_lines = [f"{counter}. {label_lines[0]}", *label_lines[1:]]
        if a == b:
            x = xs[a]
            s.polyline_arrow([(x, line_y + 6), (x + 22, line_y + 6), (x + 22, line_y), (x + 2, line_y)], dashed=dashed)
            for k, ln in enumerate(label_lines):
                y_text = line_y + 6 + (len(label_lines) - 1 - k) * 8.2
                s.text(x + 26, y_text, ln, size, f.body, INK, anchor="start", bg=colors.white)
            continue
        s.arrow(xs[a], line_y, xs[b], line_y, dashed=dashed)
        cx = (xs[a] + xs[b]) / 2
        for k, ln in enumerate(label_lines):
            s.text(cx, line_y + 3 + (len(label_lines) - 1 - k) * 8.2, ln, size, f.body, INK, bg=colors.white)
    return s.d


ER_REL = re.compile(r"^(\w+)\s+(\|\||\|o|\}o|\}\|)--(o\{|\|\{|o\||\|\|)\s+(\w+)\s*:\s*\"?(.*?)\"?\s*$")
CARD_LEFT = {"||": "exactly one", "|o": "zero or one", "}o": "zero or more", "}|": "one or more"}
CARD_RIGHT = {"o{": "zero or more", "|{": "one or more", "o|": "zero or one", "||": "exactly one"}


def er_relationships(source: str) -> list[list[str]]:
    """Mermaid ``A ||--o{ B : label`` as [A, B, how many B each A has, how many A each B has, label]."""
    rows = []
    for raw in source.splitlines():
        m = ER_REL.match(raw.strip())
        if m:
            left, lcard, rcard, right, label = m.groups()
            rows.append([f"`{left}`", f"`{right}`", CARD_RIGHT[rcard], CARD_LEFT[lcard], label])
    return rows


def flowchart_edges(source: str) -> list[list[str]]:
    labels: dict[str, str] = {}
    for m in re.finditer(r"(\w+)\[\"?([^\"\]]+)\"?\]", source):
        labels[m.group(1)] = re.sub(r"<br/?>", " ", m.group(2))
    rows = []
    for raw in source.splitlines():
        for m in re.finditer(r"(\w+)(?:\[[^\]]*\])?\s*(-->|-\.->|==>|-- [^-]+ -->|-\. [^.]+ \.->)\s*(\w+)", raw):
            arrow = m.group(2)
            label = re.sub(r"^(--|-\.)\s*|\s*(-->|\.->)$", "", arrow) if arrow not in ("-->", "-.->", "==>") else ""
            rows.append([labels.get(m.group(1), m.group(1)), label, labels.get(m.group(3), m.group(3))])
    return rows


# =========================================================================== flowables

FRAME_H = PAGE_H - MARGIN_TOP - MARGIN_BOTTOM


def keep_with_next(flowable: Flowable) -> Flowable:
    """Mark a heading (or a line that belongs to one) to stay on the page of what follows it."""
    flowable._fo_keep_with_next = True
    return flowable


def _measured_height(flowable: Flowable) -> float:
    start = getattr(flowable, "_fo_start_height", None)
    if start is not None:
        return float(start)
    try:
        height = flowable.wrap(CONTENT_W, FRAME_H)[1]
    except Exception:  # noqa: BLE001 - measuring is best effort; layout itself is done by ReportLab
        return 40.0
    return height + flowable.getSpaceBefore() + flowable.getSpaceAfter()


def _start_height(flowable: Flowable) -> float:
    """How much of a flowable must fit below a heading: a whole figure, or the first lines of anything else."""
    height = _measured_height(flowable)
    if getattr(flowable, "_fo_start_height", None) is not None:  # figure: kept whole when it fits on a page
        return height if height < FRAME_H * 0.9 else 80.0
    if isinstance(flowable, Table):
        return min(height, 80.0)
    if isinstance(flowable, XPreformatted):
        return min(height, 60.0)
    return min(height, 44.0)


def apply_keep_with_next(story: list[Flowable]) -> list[Flowable]:
    """Insert a conditional page break before every run of headings, so no heading is left alone at a page end."""
    out: list[Flowable] = []
    in_run = False
    for i, flowable in enumerate(story):
        if isinstance(flowable, Anchor):
            out.append(flowable)
            continue
        marked = getattr(flowable, "_fo_keep_with_next", False)
        if marked and not in_run:
            need = 0.0
            for nxt in story[i:]:
                if isinstance(nxt, Anchor):
                    continue
                if getattr(nxt, "_fo_keep_with_next", False):
                    need += _measured_height(nxt)
                    continue
                if isinstance(nxt, (PageBreak, CondPageBreak, NextPageTemplate)):
                    break
                if isinstance(nxt, (Spacer, HRFlowable)):
                    need += _measured_height(nxt)
                    continue
                need += _start_height(nxt)
                break
            out.append(CondPageBreak(min(need, FRAME_H * 0.9)))
        in_run = marked
        out.append(flowable)
    return out


class Anchor(Flowable):
    """Zero-size flowable that carries an outline / TOC entry and an anchor."""

    def __init__(
        self, key: str, title: str, level: int | None, toc_level: int | None = None, chapter: str | None = None
    ) -> None:
        super().__init__()
        self.key, self.title, self.level, self.toc_level, self.chapter = key, title, level, toc_level, chapter
        self.width = self.height = 0

    def wrap(self, *_: Any) -> tuple[float, float]:
        return (0, 0)

    def draw(self) -> None:
        # Destination slightly above this zero-size marker, so the heading just drawn is visible.
        self.canv.bookmarkHorizontal(self.key, 0, 22)


class Book(BaseDocTemplate):
    def __init__(self, path: Path, fonts: Fonts, built: str) -> None:
        super().__init__(
            str(path),
            pagesize=A4,
            leftMargin=MARGIN_X,
            rightMargin=MARGIN_X,
            topMargin=MARGIN_TOP,
            bottomMargin=MARGIN_BOTTOM,
            title="ForgeOps - Complete Project Documentation",
            author="ForgeOps project",
            subject="Manufacturing Data Operations & Reliability Intelligence Platform",
            keywords="ForgeOps, PartnerSync, ResolveIQ, FastAPI, PostgreSQL, Streamlit, MCP",
            creator="python -m forgeops.cli docs pdf",
        )
        self.fonts, self.built = fonts, built
        self.chapter_title = ""
        self._last_level = -1
        body = Frame(
            self.leftMargin,
            self.bottomMargin,
            self.width,
            self.height,
            id="body",
            leftPadding=0,
            rightPadding=0,
            topPadding=0,
            bottomPadding=0,
        )
        cover = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="cover")
        self.addPageTemplates(
            [
                PageTemplate("cover", [cover], onPage=self._draw_cover),
                PageTemplate("body", [body], onPageEnd=self._decorate),
            ]
        )

    def afterFlowable(self, flowable: Flowable) -> None:
        if isinstance(flowable, Anchor):
            if flowable.level is not None:
                level = min(flowable.level, self._last_level + 1)
                self.canv.addOutlineEntry(flowable.title, flowable.key, level=level, closed=level >= 1)
                self._last_level = level
            if flowable.toc_level is not None:
                title = self.fonts.markup(flowable.title, self.fonts.body)
                self.notify("TOCEntry", (flowable.toc_level, title, self.page, flowable.key))
            if flowable.chapter is not None:
                self.chapter_title = flowable.chapter

    def _draw_cover(self, canv: Any, _doc: Any) -> None:
        f = self.fonts
        canv.saveState()
        canv.setFillColor(NAVY)
        canv.rect(0, PAGE_H * 0.42, PAGE_W, PAGE_H * 0.58, stroke=0, fill=1)
        canv.setFillColor(BLUE)
        canv.rect(0, PAGE_H * 0.42 - 6, PAGE_W, 6, stroke=0, fill=1)
        canv.setFillColor(colors.white)
        canv.setFont(f.semibold, 13)
        canv.drawString(MARGIN_X, PAGE_H - 70 * mm, "COMPLETE PROJECT DOCUMENTATION")
        canv.setFont(f.bold, 54)
        canv.drawString(MARGIN_X, PAGE_H - 92 * mm, "ForgeOps")
        canv.setFont(f.body, 16)
        canv.drawString(MARGIN_X, PAGE_H - 104 * mm, "Manufacturing Data Operations &")
        canv.drawString(MARGIN_X, PAGE_H - 112 * mm, "Reliability Intelligence Platform")
        canv.setFont(f.body, 10.5)
        canv.setFillColor(colors.HexColor("#C9D6E8"))
        lines = [
            "ForgeOps Core  ·  PartnerSync  ·  ResolveIQ (AI copilot + MCP server)  ·  SQL Investigation Lab",
            "Python 3.12  ·  FastAPI  ·  PostgreSQL  ·  SQLAlchemy  ·  Alembic  ·  Streamlit  ·  Anthropic SDK  ·  MCP SDK",
        ]
        for n, text in enumerate(lines):
            canv.drawString(MARGIN_X, PAGE_H - 128 * mm - n * 6.2 * mm, f.plain(text, f.body))
        canv.setFillColor(INK)
        canv.setFont(f.bold, 12)
        canv.drawString(MARGIN_X, PAGE_H * 0.42 - 26 * mm, "What is inside")
        canv.setFont(f.body, 10)
        contents = [
            "What the project is, the problem it solves and its approach",
            "A hand-held installation and usage guide for Windows (every command)",
            "Architecture, every module and the significance of every technology",
            "Database, API, SQL, PartnerSync, ResolveIQ and MCP handbooks",
            "SOPs and runbooks, the executed test and UAT report, deployment and roadmap",
            "Appendices generated from the code: CLI, configuration, API, SQL, schema, dependencies, files",
        ]
        for n, text in enumerate(contents):
            canv.drawString(MARGIN_X + 4 * mm, PAGE_H * 0.42 - 35 * mm - n * 6.4 * mm, f.plain("•  " + text, f.body))
        canv.setFillColor(MUTED)
        canv.setFont(f.body, 9)
        canv.drawString(MARGIN_X, 30 * mm, f"Version {__version__}  ·  built {self.built} from the project repository")
        canv.drawString(
            MARGIN_X,
            24 * mm,
            f.plain("All data is synthetic. All organisations, products and people are fictional.", f.body),
        )
        canv.drawString(
            MARGIN_X,
            18 * mm,
            "ForgeOps is an independent portfolio project, not affiliated with or endorsed by any real company.",
        )
        canv.restoreState()

    def _decorate(self, canv: Any, doc: Any) -> None:
        f = self.fonts
        canv.saveState()
        canv.setStrokeColor(LINE_C)
        canv.setLineWidth(0.5)
        top = PAGE_H - MARGIN_TOP + 9 * mm
        canv.line(MARGIN_X, top - 2.5 * mm, PAGE_W - MARGIN_X, top - 2.5 * mm)
        canv.setFont(f.semibold, 7.6)
        canv.setFillColor(NAVY)
        canv.drawString(MARGIN_X, top, "ForgeOps  ·  Complete Project Documentation")
        canv.setFont(f.body, 7.6)
        canv.setFillColor(MUTED)
        title = f.plain(self.chapter_title, f.body)
        if pdfmetrics.stringWidth(title, f.body, 7.6) > CONTENT_W * 0.55:
            while title and pdfmetrics.stringWidth(title + "...", f.body, 7.6) > CONTENT_W * 0.55:
                title = title[:-1]
            title += "..."
        canv.drawRightString(PAGE_W - MARGIN_X, top, title)
        canv.line(MARGIN_X, MARGIN_BOTTOM - 6 * mm, PAGE_W - MARGIN_X, MARGIN_BOTTOM - 6 * mm)
        canv.drawString(MARGIN_X, MARGIN_BOTTOM - 10 * mm, f"Version {__version__}  ·  built {self.built}")
        canv.drawCentredString(PAGE_W / 2, MARGIN_BOTTOM - 10 * mm, f"Page {doc.page}")
        canv.drawRightString(PAGE_W - MARGIN_X, MARGIN_BOTTOM - 10 * mm, "Synthetic data  ·  fictional organisations")
        canv.restoreState()


# =========================================================================== rendering


class Renderer:
    def __init__(self, fonts: Fonts, styles: dict[str, ParagraphStyle], library: Library) -> None:
        self.f, self.s, self.lib = fonts, styles, library
        self.inline = Inline(fonts, library)
        self.figure_count = 0

    def para(self, markup: str, style: str) -> Paragraph:
        try:
            return Paragraph(markup, self.s[style])
        except ValueError:  # malformed markup: fall back to escaped plain text
            plain = re.sub(r"<[^>]+>", "", markup)
            return Paragraph(self.f.markup(plain, self.f.body), self.s[style])

    def heading(self, doc: Doc, text: str, level: int, slug_index: int, anchors: list[str]) -> list[Flowable]:
        key = f"{doc.anchor}-{slug_index + 1}"
        names = "".join(f'<a name="{a}"/>' for a in [key, *anchors])
        style = {2: "h2", 3: "h3"}.get(level, "h4")
        title = strip_inline(text)
        flows: list[Flowable] = [keep_with_next(self.para(names + self.inline(text, doc.path), style))]
        if level <= 3:
            flows.append(Anchor("o-" + key, title, level))
        return flows

    def table(self, doc: Doc, rows: list[list[str]], align: list[str]) -> Flowable:
        n = len(rows[0])
        font_size = 8 if n <= 5 else 7.2
        cell = ParagraphStyle("c", parent=self.s["cell"], fontSize=font_size, leading=font_size + 2.5)
        head = ParagraphStyle("h", parent=self.s["cell_head"], fontSize=font_size, leading=font_size + 2.5)
        styles_by_align = {}
        for a in set(align) | {"left"}:
            alignment = {"center": TA_CENTER, "right": 2, "left": TA_LEFT}[a]
            styles_by_align[a] = (
                ParagraphStyle(f"c{a}", parent=cell, alignment=alignment),
                ParagraphStyle(f"h{a}", parent=head, alignment=alignment),
            )
        data = []
        for r, row in enumerate(rows):
            line = []
            for c, value in enumerate(row):
                body_style, head_style = styles_by_align[align[c] if c < len(align) else "left"]
                markup = self.inline(value, doc.path)
                try:
                    line.append(Paragraph(markup, head_style if r == 0 else body_style))
                except ValueError:
                    line.append(Paragraph(self.f.markup(strip_inline(value), self.f.body), body_style))
            data.append(line)
        widths = self._column_widths(rows, CONTENT_W, font_size)
        t = Table(data, colWidths=widths, repeatRows=1, splitByRow=1, hAlign="LEFT")
        t.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), HEADER_BG),
                    ("LINEBELOW", (0, 0), (-1, 0), 0.8, NAVY),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, SOFT]),
                    ("GRID", (0, 0), (-1, -1), 0.35, LINE_C),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        return t

    def _measure(self, value: str, size: float, bold: bool = False) -> tuple[float, float]:
        """(width on one line, width of the widest unbreakable word) of an inline-Markdown table cell."""
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", value).replace("\\|", "|")
        segments: list[tuple[str, bool]] = []
        pos = 0
        for m in CODE_SPAN.finditer(text):
            segments += [(text[pos : m.start()], False), (m.group(2), True)]
            pos = m.end()
        segments.append((text[pos:], False))
        natural = widest = 0.0
        for part, is_code in segments:
            if is_code:
                font = self.f.code
            else:
                font = self.f.bold if bold else self.f.body
                part = part.replace("*", "")
            part = self.f.plain(part, font)
            natural += pdfmetrics.stringWidth(part, font, size)
            for word in part.split():
                widest = max(widest, pdfmetrics.stringWidth(word, font, size))
        return natural, widest

    def _column_widths(self, rows: list[list[str]], total: float, size: float) -> list[float]:
        """Automatic table layout: every column at least as wide as its longest word, then the remaining width
        shared in proportion to how much more each column needs to show its text on one line."""
        n = len(rows[0])
        padding = 9.0  # cell padding (4 + 4) and rounding
        natural = [0.0] * n
        minimum = [0.0] * n
        for r, row in enumerate(rows):
            for c in range(n):
                one_line, word = self._measure(row[c] if c < len(row) else "", size, bold=r == 0)
                natural[c] = max(natural[c], one_line + padding)
                minimum[c] = max(minimum[c], word + padding)
        # One very long identifier may not claim more than its share of a many-column table.
        cap = total * min(0.42, 1.6 / n)
        minimum = [min(max(m, 26.0), cap) for m in minimum]
        natural = [max(nat, low) for nat, low in zip(natural, minimum, strict=True)]
        if sum(natural) <= total:
            scale = total / sum(natural)
            return [w * scale for w in natural]
        if sum(minimum) >= total:
            # Keep the narrow columns (IDs, short words) whole and trim only the widest minimums to a common limit.
            low_limit, high_limit = 0.0, max(minimum)
            for _ in range(50):
                limit = (low_limit + high_limit) / 2
                if sum(min(m, limit) for m in minimum) > total:
                    high_limit = limit
                else:
                    low_limit = limit
            widths = [min(m, low_limit) for m in minimum]
            trimmed = [c for c, m in enumerate(minimum) if m > low_limit] or list(range(n))
            extra = (total - sum(widths)) / len(trimmed)
            return [w + (extra if c in trimmed else 0.0) for c, w in enumerate(widths)]
        spare = total - sum(minimum)
        wanted = [nat - low for nat, low in zip(natural, minimum, strict=True)]
        return [low + spare * want / sum(wanted) for low, want in zip(minimum, wanted, strict=True)]

    def code(self, text: str) -> Flowable:
        size = self.s["code"].fontSize
        max_chars = int((CONTENT_W - 24) / (size * 0.55))
        lines = []
        for raw in self.f.plain(text, self.f.code).split("\n"):
            while len(raw) > max_chars:
                cut = raw.rfind(" ", 0, max_chars)
                cut = cut if cut > max_chars * 0.5 else max_chars
                lines.append(raw[:cut])
                raw = "    " + raw[cut:].lstrip()
            lines.append(raw)
        return XPreformatted(self.f.markup("\n".join(lines) or " ", self.f.code), self.s["code"])

    def figure(self, drawing: Drawing, caption: str) -> Flowable:
        self.figure_count += 1
        cap = self.para(self.f.markup(f"Figure {self.figure_count}. {caption}", self.f.body), "caption")
        group = KeepTogether([Spacer(1, 4), drawing, Spacer(1, 3), cap, Spacer(1, 8)])
        group._fo_start_height = 4 + drawing.height + 3 + cap.wrap(CONTENT_W, FRAME_H)[1] + 8
        return group

    def mermaid(self, doc: Doc, index: int, source: str, section: str = "") -> list[Flowable]:
        kind = source.strip().split()[0] if source.strip() else ""
        custom = CUSTOM_DIAGRAMS.get((doc.path, index))
        if custom:
            return [self.figure(custom[1](self.f), custom[0])]
        if kind == "sequenceDiagram":
            drawing = sequence_diagram(self.f, source)
            if drawing is not None:
                caption = f"{section} (sequence of interactions)" if section else "Sequence of interactions"
                return [self.figure(drawing, caption)]
        if kind == "erDiagram":
            rows = er_relationships(source)
            if rows:
                head = ["Entity A", "Entity B", "Each A has … of B", "Each B has … of A", "Via / meaning"]
                note = "Entity relationships (from the ER diagram). Read each row as: each A has … B; each B has … A."
                return [
                    self.para(self.f.markup(note, self.f.body), "small"),
                    self.table(doc, [head, *rows], ["left"] * 5),
                ]
        rows = flowchart_edges(source)
        if rows:
            return [self.table(doc, [["From", "Label", "To"], *rows], ["left"] * 3)]
        return [self.code(source)]

    def blocks(self, doc: Doc, shift: int = 0, skip_first_h1: bool = True) -> list[Flowable]:
        flows: list[Flowable] = []
        pending: list[str] = []
        slug_i = -1
        mermaid_i = 0
        first_h1_skipped = False
        section = ""
        for b in doc.blocks:
            if b.kind == "heading":
                slug_i += 1
                section = re.sub(r"^\d+(\.\d+)*\.?\s+", "", strip_inline(b.text)).strip()
                if b.level == 1 and skip_first_h1 and not first_h1_skipped:
                    first_h1_skipped = True
                    continue
                level = min(b.level + shift, 6)
                level = max(level, 2)
                flows += self.heading(doc, b.text, level, slug_i, [doc.anchors[a] for a in pending])
                pending = []
            elif b.kind == "anchor":
                pending.append(b.text)
            elif b.kind == "para":
                names = "".join(f'<a name="{doc.anchors[a]}"/>' for a in pending)
                pending = []
                flows.append(self.para(names + self.inline(b.text, doc.path), "body"))
            elif b.kind == "list":
                flows += self.list_items(doc, b.items)
            elif b.kind == "table":
                flows.append(Spacer(1, 2))
                flows.append(self.table(doc, b.rows, b.align))
                flows.append(Spacer(1, 7))
            elif b.kind == "code":
                if b.lang == "mermaid":
                    flows += self.mermaid(doc, mermaid_i, b.text, section)
                    mermaid_i += 1
                else:
                    flows.append(self.code(b.text))
            elif b.kind == "quote":
                flows.append(self.para(self.inline(b.text, doc.path), "quote"))
            elif b.kind == "hr":
                flows.append(HRFlowable(width="100%", thickness=0.5, color=LINE_C, spaceBefore=4, spaceAfter=8))
        return flows

    def list_items(self, doc: Doc, items: list[tuple[int, str, str]]) -> list[Flowable]:
        flows: list[Flowable] = []
        indents: list[int] = []
        for indent, marker, text in items:
            while indents and indent < indents[-1]:
                indents.pop()
            if not indents or indent > indents[-1]:
                indents.append(indent)
            level = len(indents) - 1
            bullet = marker if marker[0].isdigit() else ("•" if level % 2 == 0 else "–")
            bullet = self.f.plain(bullet, self.f.body)
            style = ParagraphStyle(
                f"li{level}",
                parent=self.s["body"],
                leftIndent=14 + level * 14,
                bulletIndent=3 + level * 14,
                spaceAfter=2.2,
                bulletFontName=self.f.body,
            )
            try:
                flows.append(Paragraph(self.inline(text, doc.path), style, bulletText=bullet))
            except ValueError:
                flows.append(Paragraph(self.f.markup(strip_inline(text), self.f.body), style, bulletText=bullet))
        flows.append(Spacer(1, 3))
        return flows


# =========================================================================== assembly


ABOUT = """
This book is the complete documentation of **ForgeOps — Manufacturing Data Operations & Reliability Intelligence
Platform**, assembled from the project repository. It is written for anyone who meets ForgeOps for the first time:
a beginner who wants to install and run it, a technical analyst who will use it, an engineer who will change it, an
operations person who will run it, or a hiring manager who wants to understand what was built.

## How this book is organised

| Part | What you find there | Read it if you want to … |
|---|---|---|
| Part I — Understanding ForgeOps | What it is, the problem, the approach, requirements, the seven demo scenarios | understand the project and its value |
| Part II — Getting started | The hand-held Windows installation guide (25 steps), the screen-by-screen UI guide, a quick reference | install, run and use ForgeOps |
| Part III — Architecture and technology | Components, data flows, security, module communication, every technology and why it was chosen | understand how it is built |
| Part IV — The modules | ForgeOps Core, PartnerSync, ResolveIQ, SQL Lab, Auth & RBAC, Data quality, Audit, Reporting | understand each module in depth |
| Part V — Technical handbooks | Database, API, SQL investigations, partner integrations, ResolveIQ and MCP | work with the internals |
| Part VI — Operations, quality and the future | SOPs and all runbooks, executed test and UAT results, deployment, roadmap, build status, glossary and FAQ | operate, verify or extend it |
| Appendices | CLI and scripts, configuration, every API endpoint, every SQL query, the full schema, dependencies, every file | look up exact details |

**Fastest way to a running system:** Part II, chapter "Beginner Installation and Setup Handbook" — or, in short:

```powershell
cd E:\\ForgeOps
.\\scripts\\setup.ps1 -CreateDatabase
.\\scripts\\seed_demo_data.ps1
.\\scripts\\start.ps1
.\\scripts\\verify.ps1
```

then open http://127.0.0.1:8501 and sign in as `analyst` (password `ForgeOps-Demo-2026!`, set in `.env`).

## Conventions

- Commands are for **Windows PowerShell**, run in the project folder (`E:\\ForgeOps` in the examples). `python`
  means the project's interpreter (activate `.venv`, or use `.\\.venv\\Scripts\\python.exe`).
- Paths such as `docs/12_Beginner_Installation_and_Setup_Handbook.md` refer to files in the repository; each
  chapter names its source file under its title. References between documents are links inside this PDF.
- Diagrams that are Mermaid text in the Markdown sources are drawn as figures, sequence charts or relationship
  tables here.
- All data is synthetic. The brand owner, the four manufacturing partners and their eight facilities, the products
  and all people are fictional. ForgeOps is an independent portfolio project and is not affiliated with, developed
  for or endorsed by any real company.

## How this book stays in sync with the project

Nothing in this book is maintained separately. It is rebuilt from the repository with
`python -m forgeops.cli docs pdf`: every chapter is a Markdown document of the project, and the appendices are
generated from the source code (`python -m forgeops.cli docs all`) and verified by an automated test that fails when
they are out of date. Any new Markdown document added to the repository is included automatically.
"""


def _title_anchors(doc: Doc) -> str:
    """Link targets for a document's title: the document itself and its first heading (rendered as the title)."""
    names = [doc.anchor]
    if doc.blocks and doc.blocks[0].kind == "heading" and doc.blocks[0].level == 1:
        names.append(f"{doc.anchor}-1")
    return "".join(f'<a name="{n}"/>' for n in names)


def _chapter_title(doc: Doc, override: str | None) -> str:
    if override:
        return override
    if doc.front.get("title"):
        return doc.front["title"]
    first = next((b.text for b in doc.blocks if b.kind == "heading" and b.level == 1), doc.path)
    return re.sub(r"^\d{2}\s+[—-]\s+", "", strip_inline(first)).strip()


def build_pdf(output: Path = OUTPUT, *, draft: bool = False) -> tuple[Path, int]:
    """Build the documentation PDF and return (path, number of pages).

    The final build lays the book out until the table of contents is stable (two or three passes); a draft build
    (used by the tests) lays it out once, which proves that every page fits but leaves the contents page numbers empty.
    """
    fonts = Fonts()
    styles = make_styles(fonts)
    library = Library()
    parts = complete_structure()
    for part in parts:
        for chapter in part.chapters:
            library.load(chapter.source)
            for extra in chapter.extras:
                library.load(extra)
    about_doc = Doc("ABOUT", *parse_markdown(ABOUT), index=len(library.docs))
    about_doc.anchor = "about"
    renderer = Renderer(fonts, styles, library)
    built = dt.date.today().isoformat()

    story: list[Flowable] = [Spacer(1, 1), NextPageTemplate("body"), PageBreak()]
    story.append(renderer.para('<a name="about"/>About this book', "h1"))
    story.append(Anchor("o-about", "About this book", 0, chapter="About this book"))
    story.append(HRFlowable(width="100%", thickness=1.2, color=BLUE, spaceBefore=2, spaceAfter=10))
    story += renderer.blocks(about_doc, skip_first_h1=False)

    numbering: dict[str, str] = {}
    chapter_no = appendix_no = 0
    for part in parts:
        for chapter in part.chapters:
            if part.appendix:
                numbering[chapter.source] = f"Appendix {chr(ord('A') + appendix_no)}"
                appendix_no += 1
            else:
                chapter_no += 1
                numbering[chapter.source] = f"Chapter {chapter_no}"
    story.append(PageBreak())
    story += renderer.heading(about_doc, "Document map", 2, 999, [])
    story.append(document_map(renderer, parts, library, numbering))

    story.append(PageBreak())
    story.append(renderer.para('<a name="contents"/>Contents', "h1"))
    story.append(Anchor("o-contents", "Contents", 0, chapter="Contents"))
    story.append(HRFlowable(width="100%", thickness=1.2, color=BLUE, spaceBefore=2, spaceAfter=8))
    toc = TableOfContents()
    toc.levelStyles = [styles["toc0"], styles["toc1"]]
    toc.dotsMinLevel = 1
    story.append(toc)

    for p_index, part in enumerate(parts):
        key = f"part{p_index}"
        story.append(PageBreak())
        story.append(Spacer(1, 120))
        story.append(renderer.para(fonts.markup(part.label.upper(), fonts.semibold), "part_label"))
        story.append(renderer.para(f'<a name="{key}"/>' + fonts.markup(part.title, fonts.bold), "part_title"))
        story.append(Anchor("o-" + key, f"{part.label}: {part.title}", 0, toc_level=0, chapter=part.title))
        story.append(HRFlowable(width="40%", thickness=2, color=BLUE, spaceBefore=0, spaceAfter=14, hAlign="LEFT"))
        story.append(renderer.para(renderer.inline(part.description, "README.md"), "part_desc"))
        for chapter in part.chapters:
            doc = library.docs[chapter.source]
            story.append(
                renderer.para(
                    f'<a href="#{doc.anchor}" color="#1F5FAF">{fonts.markup(numbering[chapter.source], fonts.body)}. '
                    f"{fonts.markup(_chapter_title(doc, chapter.title), fonts.body)}</a>",
                    "part_item",
                )
            )
        for chapter in part.chapters:
            doc = library.docs[chapter.source]
            title = _chapter_title(doc, chapter.title)
            label = numbering[chapter.source]
            story.append(PageBreak())
            story.append(renderer.para(fonts.markup(label.upper(), fonts.semibold), "chapter_label"))
            story.append(renderer.para(_title_anchors(doc) + fonts.markup(title, fonts.bold), "h1"))
            story.append(Anchor("o-" + doc.anchor, f"{label}. {title}", 1, toc_level=1, chapter=f"{label}. {title}"))
            source_text = f"Source: `{chapter.source}`"
            if chapter.extras:
                source_text += " and " + ", ".join(f"`{e}`" for e in chapter.extras)
            story.append(renderer.para(renderer.inline(source_text, chapter.source), "source"))
            story.append(HRFlowable(width="100%", thickness=1.2, color=BLUE, spaceBefore=0, spaceAfter=10))
            story += renderer.blocks(doc)
            for extra in chapter.extras:
                extra_doc = library.docs[extra]
                extra_title = _chapter_title(extra_doc, None)
                heading = renderer.para(_title_anchors(extra_doc) + fonts.markup(extra_title, fonts.bold), "h2")
                story.append(keep_with_next(heading))
                story.append(Anchor("o-" + extra_doc.anchor, extra_title, 2))
                story.append(keep_with_next(renderer.para(renderer.inline(f"Source: `{extra}`", extra), "source")))
                story += renderer.blocks(extra_doc, shift=1)

    output.parent.mkdir(parents=True, exist_ok=True)
    book = Book(output, fonts, built)
    if draft:
        book.build(apply_keep_with_next(story))
    else:
        book.multiBuild(apply_keep_with_next(story))
    return output, book.page


def _sources_text(chapter: Chapter) -> str:
    """The repository files behind a chapter, one per line (a long list of extras is summarised by folder)."""
    lines = [chapter.source]
    if len(chapter.extras) <= 2:
        lines += [f"+ {extra}" for extra in chapter.extras]
    else:
        folder = posixpath.commonpath(chapter.extras)
        lines.append(f"+ {len(chapter.extras)} files in {folder}/")
    return "\n".join(lines)


def document_map(renderer: Renderer, parts: list[Part], library: Library, numbering: dict[str, str]) -> Table:
    """Table of every part and chapter with the repository file(s) it is built from."""
    f, s = renderer.f, renderer.s
    size = 7.4
    cell = ParagraphStyle("map", parent=s["cell"], fontSize=8, leading=10.2)
    head = ParagraphStyle("map_head", parent=s["cell_head"], fontSize=8, leading=10.2)
    code = ParagraphStyle("map_code", parent=cell, fontName=f.code, fontSize=size, leading=9.4)
    data: list[list[Any]] = [[Paragraph("Chapter", head), Paragraph("Source in the repository", head)]]
    commands: list[tuple[Any, ...]] = []
    widest = 0.0
    for part in parts:
        commands += [
            ("SPAN", (0, len(data)), (1, len(data))),
            ("BACKGROUND", (0, len(data)), (1, len(data)), HEADER_BG),
        ]
        title = f.markup(f"{part.label} — {part.title}", f.bold)
        data.append([Paragraph(f"<b>{title}</b>", cell), ""])
        for chapter in part.chapters:
            doc = library.docs[chapter.source]
            name = f"{numbering[chapter.source]}. {_chapter_title(doc, chapter.title)}"
            link = f'<a href="#{doc.anchor}" color="#1F5FAF">{f.markup(name, f.body)}</a>'
            sources = _sources_text(chapter)
            widest = max([widest, *(pdfmetrics.stringWidth(x, f.code, size) for x in sources.split("\n"))])
            data.append([Paragraph(link, cell), XPreformatted(f.markup(sources, f.code), code)])
    source_w = min(widest + 10, CONTENT_W * 0.56)
    table = Table(data, colWidths=[CONTENT_W - source_w, source_w], repeatRows=1, hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), HEADER_BG),
                ("LINEBELOW", (0, 0), (-1, 0), 0.8, NAVY),
                ("GRID", (0, 0), (-1, -1), 0.35, LINE_C),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 2.2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.2),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                *commands,
            ]
        )
    )
    return table
