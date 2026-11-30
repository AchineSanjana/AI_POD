"""Export the two editable monetization Markdown guides as readable A4 PDFs.

Run: py -3.13 scripts/export_monetization_pdfs.py
Requires reportlab. The source Markdown remains the editable version.
"""

from __future__ import annotations

import re
import sys
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".pdf_build_deps"))

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    HRFlowable,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

DOCS = [
    "monetization_work_process_simple",
    "monetization_supervisor_proposal_simple",
]
INK = colors.HexColor("#16243B")
BLUE = colors.HexColor("#194783")
LIGHT = colors.HexColor("#EAF1F8")
MUTED = colors.HexColor("#50627A")

fonts = Path("C:/Windows/Fonts")
pdfmetrics.registerFont(TTFont("ArialDoc", str(fonts / "arial.ttf")))
pdfmetrics.registerFont(TTFont("ArialDoc-Bold", str(fonts / "arialbd.ttf")))
pdfmetrics.registerFontFamily("ArialDoc", normal="ArialDoc", bold="ArialDoc-Bold")

styles = {
    "title": ParagraphStyle("Title", fontName="ArialDoc-Bold", fontSize=19, leading=24,
                            textColor=INK, spaceAfter=12),
    "h2": ParagraphStyle("H2", fontName="ArialDoc-Bold", fontSize=12, leading=16,
                         textColor=BLUE, spaceBefore=14, spaceAfter=7),
    "h3": ParagraphStyle("H3", fontName="ArialDoc-Bold", fontSize=10.5, leading=14,
                         textColor=INK, spaceBefore=10, spaceAfter=5),
    "body": ParagraphStyle("Body", fontName="ArialDoc", fontSize=9.4, leading=14,
                           textColor=INK, spaceAfter=7),
    "small": ParagraphStyle("Small", fontName="ArialDoc", fontSize=8.3, leading=11.5,
                            textColor=INK, spaceAfter=4),
    "cell": ParagraphStyle("Cell", fontName="ArialDoc", fontSize=8.1, leading=11,
                           alignment=TA_LEFT, textColor=INK),
    "cellhead": ParagraphStyle("CellHead", fontName="ArialDoc-Bold", fontSize=8.1,
                               leading=11, textColor=colors.white),
}


def inline(text: str) -> str:
    """Escape ordinary text, then restore a small safe Markdown inline subset."""
    parts = re.split(r"([*][*][^*]+[*][*]|`[^`]+`)", text)
    out = []
    for part in parts:
        if part.startswith("**") and part.endswith("**"):
            out.append(f"<b>{escape(part[2:-2])}</b>")
        elif part.startswith("`") and part.endswith("`"):
            out.append(f'<font color="#194783">{escape(part[1:-1])}</font>')
        else:
            out.append(escape(part))
    return "".join(out)


def footer(canvas, doc) -> None:
    canvas.saveState()
    width, _ = A4
    canvas.setStrokeColor(colors.HexColor("#D8E1EB"))
    canvas.line(42, 38, width - 42, 38)
    canvas.setFont("ArialDoc", 8)
    canvas.setFillColor(MUTED)
    canvas.drawString(42, 25, "AI-POD | Monetization sandbox")
    canvas.drawRightString(width - 42, 25, f"Page {doc.page}")
    canvas.restoreState()


def render(source: Path, target: Path) -> None:
    lines = source.read_text(encoding="utf-8").splitlines()
    story = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line:
            i += 1
            continue
        if line.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [cell.strip() for cell in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", cell) for cell in cells):
                    rows.append(cells)
                i += 1
            if rows:
                columns = len(rows[0])
                available = A4[0] - 84
                widths = [available / columns] * columns
                if columns == 3:
                    widths = [available * 0.25, available * 0.25, available * 0.50]
                elif columns == 4:
                    widths = [available * 0.20, available * 0.23, available * 0.23, available * 0.34]
                data = [
                    [Paragraph(inline(cell), styles["cellhead"] if row_num == 0 else styles["cell"])
                     for cell in row]
                    for row_num, row in enumerate(rows)
                ]
                table = Table(data, colWidths=widths, hAlign="LEFT", repeatRows=1)
                table.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), BLUE),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT]),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 7),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ("LINEBELOW", (0, -1), (-1, -1), 0.5, colors.HexColor("#CBD7E4")),
                ]))
                story.extend([table, Spacer(1, 7)])
            continue
        if line.startswith("# "):
            story.append(Paragraph(inline(line[2:]), styles["title"]))
            story.append(HRFlowable(width="100%", thickness=1.2, color=BLUE, spaceAfter=11))
        elif line.startswith("## "):
            story.append(Paragraph(inline(line[3:]), styles["h2"]))
        elif line.startswith("### "):
            story.append(Paragraph(inline(line[4:]), styles["h3"]))
        elif re.match(r"^\d+\. ", line):
            story.append(Paragraph(inline(line), styles["body"]))
        elif line.startswith("- "):
            story.append(Paragraph("&#8226; " + inline(line[2:]), styles["small"]))
        else:
            story.append(Paragraph(inline(line), styles["body"]))
        i += 1

    doc = SimpleDocTemplate(
        str(target), pagesize=A4, leftMargin=42, rightMargin=42,
        topMargin=42, bottomMargin=54,
        title=source.stem.replace("_", " ").title(),
        author="AI-POD project",
    )
    doc.build(story, onFirstPage=footer, onLaterPages=footer)


if __name__ == "__main__":
    for stem in DOCS:
        source = ROOT / "docs" / f"{stem}.md"
        target = ROOT / "docs" / f"{stem}.pdf"
        render(source, target)
        print(f"{target.name}: {target.stat().st_size:,} bytes")
