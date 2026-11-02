"""Generate the designed AI-POD monetization PDFs from their Markdown sources.

Requires ReportLab. Run: py -3.13 scripts/export_monetization_pdfs.py
"""
from __future__ import annotations

import re
import sys
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".pdf_build_deps"))

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import CondPageBreak, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

NAVY = colors.HexColor("#10243B")
BLUE = colors.HexColor("#24558A")
CYAN = colors.HexColor("#34A4B2")
TEXT = colors.HexColor("#23354B")
MUTED = colors.HexColor("#53687C")
RULE = colors.HexColor("#D9E4EC")
PALE = colors.HexColor("#F1F6FA")
WHITE = colors.white
PAGE_W, PAGE_H = A4
MARGIN = 52
WIDTH = PAGE_W - 2 * MARGIN

fonts = Path("C:/Windows/Fonts")
pdfmetrics.registerFont(TTFont("UI", str(fonts / "segoeui.ttf")))
pdfmetrics.registerFont(TTFont("UI-Bold", str(fonts / "segoeuib.ttf")))
pdfmetrics.registerFontFamily("UI", normal="UI", bold="UI-Bold")


def style(name, size, leading, color=TEXT, bold=False, **kwargs):
    return ParagraphStyle(name, fontName="UI-Bold" if bold else "UI", fontSize=size,
                          leading=leading, textColor=color, **kwargs)


S = {
    "brand": style("Brand", 9, 13, colors.HexColor("#96DCE1"), True, spaceAfter=18),
    "cover_title": style("CoverTitle", 25, 31, WHITE, True, spaceAfter=12),
    "cover_sub": style("CoverSub", 10.5, 16, colors.HexColor("#E6F0F7"), spaceAfter=17),
    "cover_label": style("CoverLabel", 8.2, 12, WHITE, True),
    "eyebrow": style("Eyebrow", 8.4, 11, CYAN, True, spaceBefore=14, spaceAfter=7),
    "summary": style("Summary", 11.2, 17, spaceAfter=17),
    "flow": style("Flow", 8.5, 12, NAVY, True, alignment=TA_CENTER),
    "fact_label": style("FactLabel", 8, 11, MUTED, True, alignment=TA_CENTER),
    "fact_value": style("FactValue", 13, 17, BLUE, True, alignment=TA_CENTER),
    "h1": style("H1", 13.2, 18, NAVY, True, spaceBefore=18, spaceAfter=8, keepWithNext=True),
    "h2": style("H2", 10.4, 15, BLUE, True, spaceBefore=13, spaceAfter=5, keepWithNext=True),
    "h2_tight": style("H2Tight", 10.4, 15, BLUE, True, spaceBefore=9, spaceAfter=3, keepWithNext=True),
    "body": style("Body", 9.3, 14.4, spaceAfter=8, allowWidows=0, allowOrphans=0),
    "body_tight": style("BodyTight", 9.3, 14.4, spaceAfter=5, allowWidows=0, allowOrphans=0),
    "numbered": style("Numbered", 9.2, 14.2, leftIndent=24, firstLineIndent=-24, spaceAfter=7),
    "bullet": style("Bullet", 9, 13.7, leftIndent=15, firstLineIndent=-15, spaceAfter=5),
    "cell": style("Cell", 8.4, 12),
    "cell_bold": style("CellBold", 8.4, 12, NAVY, True),
    "cell_head": style("CellHead", 8.2, 11.5, WHITE, True),
    "note": style("Note", 9, 13.5, NAVY),
    "small": style("Small", 8, 11, MUTED, spaceAfter=6),
}


def inline(value: str) -> str:
    tick = chr(96)
    pattern = r"([*][*][^*]+[*][*]|" + tick + r"[^" + tick + r"]+" + tick + r"|https?://[^\s;]+)"
    chunks = re.split(pattern, value)
    out = []
    for chunk in chunks:
        if chunk.startswith("**") and chunk.endswith("**"):
            out.append("<b>" + escape(chunk[2:-2]) + "</b>")
        elif chunk.startswith(tick) and chunk.endswith(tick):
            out.append('<font color="#24558A">' + escape(chunk[1:-1]) + "</font>")
        elif chunk.startswith(("https://", "http://")):
            out.append(f'<link href="{escape(chunk, quote=True)}" color="#24558A">{escape(chunk)}</link>')
        else:
            out.append(escape(chunk))
    return "".join(out)


def page_art(canvas, doc, cover: bool, short_title: str) -> None:
    canvas.saveState()
    if cover:
        canvas.setFillColor(NAVY)
        canvas.rect(0, PAGE_H - 300, PAGE_W, 300, fill=1, stroke=0)
        canvas.setFillColor(CYAN)
        canvas.rect(0, PAGE_H - 300, 6, 300, fill=1, stroke=0)
    else:
        canvas.setFillColor(NAVY)
        canvas.rect(0, PAGE_H - 8, PAGE_W, 8, fill=1, stroke=0)
        canvas.setFont("UI-Bold", 8)
        canvas.setFillColor(MUTED)
        canvas.drawString(MARGIN, PAGE_H - 36, "AI-POD  /  MONETIZATION")
        canvas.setFont("UI", 8)
        canvas.drawRightString(PAGE_W - MARGIN, PAGE_H - 36, short_title)
        canvas.setStrokeColor(RULE)
        canvas.line(MARGIN, PAGE_H - 48, PAGE_W - MARGIN, PAGE_H - 48)
    canvas.setStrokeColor(RULE)
    canvas.line(MARGIN, 43, PAGE_W - MARGIN, 43)
    canvas.setFont("UI", 8)
    canvas.setFillColor(MUTED)
    canvas.drawString(MARGIN, 28, "Sandbox evidence  |  3 November 2026")
    canvas.drawRightString(PAGE_W - MARGIN, 28, f"{doc.page:02d}")
    canvas.restoreState()


class Report(SimpleDocTemplate):
    def afterFlowable(self, flowable) -> None:
        if isinstance(flowable, Paragraph) and flowable.style.name in {"H1", "H2"}:
            title = re.sub(r"<[^>]+>", "", flowable.text)
            bookmark = f"section-{self.page}-{self.seq.nextf('outline')}"
            self.canv.bookmarkPage(bookmark)
            self.canv.addOutlineEntry(title, bookmark, 0 if flowable.style.name == "H1" else 1)


def box(value: str) -> Table:
    table = Table([[Paragraph(inline(value), S["note"])]], colWidths=[WIDTH])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), PALE),
        ("LINEBEFORE", (0, 0), (0, -1), 3, CYAN),
        ("LEFTPADDING", (0, 0), (-1, -1), 13),
        ("RIGHTPADDING", (0, 0), (-1, -1), 13),
        ("TOPPADDING", (0, 0), (-1, -1), 10),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
    ]))
    return table


def table(rows: list[list[str]]) -> Table:
    n = len(rows[0])
    if n == 4 and rows[0][0] in {"Package", "Plan"} and "tracking events" in rows[0][-1].lower():
        widths = [.17, .29, .27, .27]
    else:
        widths = ({2: [.30, .70], 3: [.20, .20, .60], 4: [.18, .17, .17, .48]}
                  .get(n, [1 / n] * n))
    cells = [
        [Paragraph(inline(text), S["cell_head"] if row_i == 0 else
                   S["cell_bold"] if col_i == 0 else S["cell"])
         for col_i, text in enumerate(row)]
        for row_i, row in enumerate(rows)
    ]
    result = Table(cells, colWidths=[WIDTH * width for width in widths], repeatRows=1)
    result.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), BLUE),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [WHITE, PALE]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 9),
        ("RIGHTPADDING", (0, 0), (-1, -1), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LINEBELOW", (0, -1), (-1, -1), .5, RULE),
    ]))
    return result


def cover(title: str, supervisor: bool) -> list:
    if supervisor:
        purpose = ("A clear proposal for how AI-POD will sell API access, what the "
                   "sandbox test proved, and what must be decided before launch.")
        summary = ("Starter, Pro, and Advanced have priced Paddle sandbox checkout. "
                   "Enterprise is a custom proposal. Checkout, signed fulfillment, "
                   "plan changes, and cancellation rules were tested with sandbox data.")
        facts = [("CHECKOUT", "3 tiers"), ("CUSTOM", "Enterprise"), ("STATUS", "Sandbox tested")]
    else:
        purpose = ("A practical explanation of the customer journey, the tools used, "
                   "and the results of the Paddle sandbox test.")
        summary = ("The customer chooses a plan and pays in Paddle. A verified webhook "
                   "updates PostgreSQL. AI-POD then grants access that matches the subscription.")
        facts = [("CHECKOUT", "3 tiers"), ("CUSTOM", "Enterprise"), ("ACCESS", "Verified")]
    story = [
        Spacer(1, 10),
        Paragraph("AI-POD  /  PROJECT REPORT", S["brand"]),
        Paragraph(inline(title), S["cover_title"]),
        Paragraph(inline(purpose), S["cover_sub"]),
    ]
    label = Table([[Paragraph("PADDLE SANDBOX", S["cover_label"]),
                    Paragraph("TESTED  /  NOT LIVE", S["cover_label"])]],
                  colWidths=[WIDTH * .36, WIDTH * .64])
    label.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#28506C")),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
    ]))
    story.extend([label, Spacer(1, 76), Paragraph("THE STORY IN BRIEF", S["eyebrow"]),
                  Paragraph(inline(summary), S["summary"])])
    flow = Table([[Paragraph(word, S["flow"]) for word in
                   ["Choose plan", "Paddle checkout", "Signed webhook", "API access"]]],
                 colWidths=[WIDTH / 4] * 4)
    flow.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), PALE),
        ("BOX", (0, 0), (-1, -1), .7, RULE),
        ("INNERGRID", (0, 0), (-1, -1), .7, RULE),
        ("TOPPADDING", (0, 0), (-1, -1), 13),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 13),
    ]))
    story.extend([flow, Spacer(1, 20)])
    cards = Table([
        [Paragraph(value, S["fact_value"]) for _, value in facts],
        [Paragraph(name, S["fact_label"]) for name, _ in facts],
    ], colWidths=[WIDTH / 3] * 3)
    cards.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), .7, RULE),
        ("INNERGRID", (0, 0), (-1, -1), .7, RULE),
        ("TOPPADDING", (0, 0), (-1, 0), 13),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 12),
    ]))
    story.extend([cards, PageBreak()])
    return story


def body(lines: list[str], supervisor: bool) -> list:
    story = []
    index = next(i for i, line in enumerate(lines) if line.startswith("## "))
    cover_sections = (
        {"Proposal in one paragraph", "Why this matters", "How the flow works", "Supporting files"}
        if supervisor else {"The idea in one minute"}
    )
    skipping = False
    speaking = False
    while index < len(lines):
        line = lines[index].strip()
        if line.startswith("## "):
            skipping = line[3:] in cover_sections
            if line[3:] == "How to explain it to the supervisor":
                speaking = True
        if skipping:
            index += 1
            continue
        if not line:
            index += 1
            continue
        if line.startswith("|"):
            rows = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                cells = [cell.strip() for cell in lines[index].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", cell) for cell in cells):
                    rows.append(cells)
                index += 1
            if rows:
                if len(rows[0]) == 4:
                    story.append(CondPageBreak(350))
                story.extend([table(rows), Spacer(1, 8)])
            continue
        if line.startswith("## "):
            heading = line[3:]
            story.append(CondPageBreak(220 if supervisor and heading == "How to explain it to the supervisor"
                                       else 160 if heading == "Supervisor questions and short answers" else 90))
            story.append(Paragraph(inline(heading), S["h1"]))
        elif line.startswith("### "):
            story.append(CondPageBreak(70))
            story.append(Paragraph(inline(line[4:]), S["h2_tight"] if speaking else S["h2"]))
        elif line.startswith("- "):
            story.append(Paragraph('<font color="#34A4B2">●</font>  ' + inline(line[2:]), S["bullet"]))
        elif re.match(r"^\d+\. ", line):
            number, words = line.split(". ", 1)
            story.append(Paragraph(f'<font color="#24558A"><b>{int(number):02d}</b></font>   ' +
                                   inline(words), S["numbered"]))
        elif line.startswith(("There is also an older", "A separate older idea",
                              "Annual allowance decision:", "**Keep the sandbox")):
            story.extend([box(line), Spacer(1, 8)])
        elif line.startswith(("Paddle references:", "Paddle reference:")):
            story.append(Paragraph(inline(line), S["small"]))
        else:
            story.append(Paragraph(inline(line), S["body_tight"] if speaking else S["body"]))
        index += 1
    return story


def render(stem: str) -> Path:
    source = ROOT / "docs" / f"{stem}.md"
    output = ROOT / "docs" / f"{stem}.pdf"
    lines = source.read_text(encoding="utf-8").splitlines()
    supervisor = "supervisor" in stem
    title = lines[0].removeprefix("# ")
    short = "Supervisor proposal" if supervisor else "Work process guide"
    report = Report(str(output), pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN,
                    topMargin=70, bottomMargin=58, title=title, author="AI-POD",
                    subject="Paddle sandbox monetization")
    report.build(cover(title, supervisor) + body(lines, supervisor),
                 onFirstPage=lambda canvas, doc: page_art(canvas, doc, True, short),
                 onLaterPages=lambda canvas, doc: page_art(canvas, doc, False, short))
    return output


if __name__ == "__main__":
    for stem in ("monetization_work_process_simple", "monetization_supervisor_proposal_simple"):
        target = render(stem)
        print(f"{target.name}: {target.stat().st_size:,} bytes")
