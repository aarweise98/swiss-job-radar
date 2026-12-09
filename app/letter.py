"""Cover letter as PDF and Word file, with the same letterhead in both.

Letterhead (as in Aaron's earlier application documents): the name large in the
accent colour, a grey contact line beneath it and a rule in the accent colour.
"""
import io
import re

from .textutil import norm

DEFAULT_COLOR = "#1F5C99"
_SUBJECT = re.compile(r"^(betreff|subject|bewerbung|application|re:)\b", re.I)


def contact_line(cfg: dict) -> str:
    addr = ", ".join(l.strip() for l in (cfg.get("address") or "").splitlines() if l.strip())
    parts = [cfg.get("email"), cfg.get("phone"), addr, (cfg.get("linkedin_url") or "").replace("https://", "")]
    return "   |   ".join(p for p in parts if p)


def strip_sender(text: str, cfg: dict) -> str:
    """Drop a sender block at the top that the letterhead already shows."""
    known = {norm(x).strip() for x in [cfg.get("full_name"), cfg.get("email"), cfg.get("phone"),
                                       cfg.get("linkedin_url"), *(cfg.get("address") or "").splitlines()] if x}
    lines = text.strip("\n").splitlines()
    i = 0
    while i < len(lines) and (not lines[i].strip() or norm(lines[i]).strip() in known):
        i += 1
    return "\n".join(lines[i:]) if i < len(lines) else text


def _color(cfg: dict) -> str:
    c = (cfg.get("letter_color") or DEFAULT_COLOR).strip()
    return c if re.fullmatch(r"#[0-9a-fA-F]{6}", c) else DEFAULT_COLOR


def _paragraphs(body: str) -> list[list[str]]:
    """Blank lines separate blocks; single line breaks stay (address, greeting)."""
    blocks, cur = [], []
    for line in body.splitlines():
        if line.strip():
            cur.append(line.rstrip())
        elif cur:
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    return blocks


def build_pdf(text: str, cfg: dict) -> bytes:
    from reportlab.lib.colors import HexColor
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Flowable, Paragraph, SimpleDocTemplate, Spacer
    from xml.sax.saxutils import escape

    accent = HexColor(_color(cfg))
    grey = HexColor("#555555")
    dark = HexColor("#222222")
    name = cfg.get("full_name") or ""
    contact = contact_line(cfg)

    class Rule(Flowable):
        def __init__(self, width):
            super().__init__()
            self.width, self.height = width, 2

        def draw(self):
            self.canv.setStrokeColor(accent)
            self.canv.setLineWidth(1.2)
            self.canv.line(0, 0, self.width, 0)

    s_name = ParagraphStyle("name", fontName="Helvetica-Bold", fontSize=20, leading=24, textColor=accent)
    s_contact = ParagraphStyle("contact", fontName="Helvetica", fontSize=9.5, leading=13, textColor=grey)
    s_body = ParagraphStyle("body", fontName="Helvetica", fontSize=11, leading=15.5, textColor=dark,
                            alignment=TA_LEFT, spaceAfter=9)
    s_subject = ParagraphStyle("subject", parent=s_body, fontName="Helvetica-Bold")

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=25 * mm, rightMargin=25 * mm,
                            topMargin=22 * mm, bottomMargin=22 * mm,
                            title=f"Anschreiben {name}".strip(), author=name)
    story = []
    if name:
        story.append(Paragraph(escape(name), s_name))
    if contact:
        story.append(Paragraph(escape(contact), s_contact))
    if name or contact:
        story += [Spacer(1, 5), Rule(doc.width), Spacer(1, 16)]
    for block in _paragraphs(strip_sender(text, cfg)):
        style = s_subject if len(block) == 1 and _SUBJECT.match(block[0].strip()) else s_body
        story.append(Paragraph("<br/>".join(escape(l) for l in block), style))
    doc.build(story)
    return buf.getvalue()


def build_docx(text: str, cfg: dict) -> bytes:
    import docx
    from docx.enum.text import WD_BREAK
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt, RGBColor

    accent = RGBColor.from_string(_color(cfg)[1:].upper())
    d = docx.Document()
    sec = d.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    sec.left_margin = sec.right_margin = Mm(25)
    sec.top_margin = sec.bottom_margin = Mm(22)
    st = d.styles["Normal"]
    st.font.name = "Arial"
    st.font.size = Pt(11)
    st.paragraph_format.space_after = Pt(8)

    name, contact = cfg.get("full_name") or "", contact_line(cfg)
    if name:
        p = d.add_paragraph()
        r = p.add_run(name)
        r.bold, r.font.size, r.font.color.rgb = True, Pt(20), accent
        p.paragraph_format.space_after = Pt(2)
    if contact:
        p = d.add_paragraph()
        r = p.add_run(contact)
        r.font.size, r.font.color.rgb = Pt(9.5), RGBColor(0x55, 0x55, 0x55)
        # accent-coloured rule under the letterhead
        pPr = p._p.get_or_add_pPr()
        bdr = OxmlElement("w:pBdr")
        bottom = OxmlElement("w:bottom")
        for k, v in (("w:val", "single"), ("w:sz", "8"), ("w:space", "6"), ("w:color", _color(cfg)[1:])):
            bottom.set(qn(k), v)
        bdr.append(bottom)
        pPr.append(bdr)
        p.paragraph_format.space_after = Pt(18)
    for block in _paragraphs(strip_sender(text, cfg)):
        p = d.add_paragraph()
        subject = len(block) == 1 and _SUBJECT.match(block[0].strip())
        for i, line in enumerate(block):
            r = p.add_run(line)
            r.bold = bool(subject)
            if i < len(block) - 1:
                r.add_break(WD_BREAK.LINE)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def filename(cfg: dict, company: str, ext: str) -> str:
    who = re.sub(r"[^A-Za-z0-9]+", "_", (cfg.get("full_name") or "").strip()) or "Anschreiben"
    comp = re.sub(r"[^A-Za-z0-9]+", "_", company or "").strip("_")[:40]
    return f"Anschreiben_{who}_{comp}.{ext}".replace("__", "_")
