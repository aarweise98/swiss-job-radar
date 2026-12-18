"""CV tailoring for one posting, built for applicant tracking systems (ATS).

ATS parse the text of a CV and compare it with the posting. What gets a CV through is honest:
the posting's own wording for skills the person really has, standard section headings, one column,
no tables, text boxes, headers or images, real text rather than a scan. Hidden keywords (white or
tiny text) are flagged by current ATS and by recruiters, so this module never produces them.
"""
import io
import re

from .letter import DEFAULT_COLOR, _color, contact_line
from .scoring import SKILLS, skills_in
from .textutil import norm

HEADINGS = {
    "de": {"summary": "Profil", "experience": "Berufserfahrung", "education": "Ausbildung",
           "certifications": "Zertifikate", "skills": "Kompetenzen", "languages": "Sprachen"},
    "en": {"summary": "Profile", "experience": "Professional Experience", "education": "Education",
           "certifications": "Certifications", "skills": "Skills", "languages": "Languages"},
}


# ------------------------------------------------------------------ ATS check ---

def _phrase(skill: str, text_norm: str) -> str | None:
    for rx in SKILLS[skill]:
        m = re.search(rx, text_norm)
        if m:
            return m.group(0).strip()
    return None


def ats_check(cv_text: str, job, extra_skills: list[str] | None = None) -> dict:
    """Keyword coverage as an ATS would see it, plus format checks on the CV text."""
    jt = norm(f"{job.title}\n{job.description or ''}")
    cv = norm(cv_text or "")
    declared = skills_in("\n".join(extra_skills or []))
    rows = []
    for skill in sorted(skills_in(jt)):
        phrase = _phrase(skill, jt) or skill
        if phrase and phrase in cv:
            state = "exact"
        elif skill in skills_in(cv):
            state = "other"            # same skill, different wording
        elif skill in declared:
            state = "declared"         # the person has it, the CV does not say so
        else:
            state = "missing"
        rows.append({"skill": skill, "phrase": phrase, "state": state})
    weight = {"exact": 1.0, "other": 0.6, "declared": 0.2, "missing": 0.0}
    score = round(100 * sum(weight[r["state"]] for r in rows) / len(rows)) if rows else None

    raw = cv_text or ""
    words = len(raw.split())
    checks = [
        ("E-Mail-Adresse im Text", bool(re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", raw))),
        ("Telefonnummer im Text", bool(re.search(r"\+?\d[\d\s/().-]{7,}\d", raw))),
        ("Abschnitt Berufserfahrung", bool(re.search(r"(berufserfahrung|experience|werdegang)", cv))),
        ("Abschnitt Ausbildung", bool(re.search(r"(ausbildung|education|studium)", cv))),
        ("Abschnitt Kompetenzen", bool(re.search(r"(kompetenzen|skills|kenntnisse|competencies)", cv))),
        ("Datumsangaben im Format MM/JJJJ", len(re.findall(r"\b(0[1-9]|1[0-2])/(19|20)\d\d\b", raw)) >= 4),
        ("Text lesbar (kein Scan)", len(raw) > 1500),
        ("Länge 400 bis 1300 Wörter", 400 <= words <= 1300),
    ]
    return {"score": score, "rows": rows, "checks": [{"label": l, "ok": ok} for l, ok in checks],
            "words": words}


# ------------------------------------------------------------------ export ---

def _lang(cv: dict) -> str:
    return "de" if (cv.get("lang") or "de").startswith("de") else "en"


def build_docx(cv: dict, cfg: dict) -> bytes:
    """One column, Word heading styles, real list paragraphs, contact in the body (not in the header)."""
    import docx
    from docx.enum.style import WD_STYLE_TYPE  # noqa: F401
    from docx.shared import Mm, Pt, RGBColor

    h = HEADINGS[_lang(cv)]
    accent = RGBColor.from_string(_color(cfg)[1:].upper())
    d = docx.Document()
    sec = d.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    sec.left_margin = sec.right_margin = Mm(20)
    sec.top_margin = sec.bottom_margin = Mm(18)
    st = d.styles["Normal"]
    st.font.name, st.font.size = "Arial", Pt(10.5)
    st.paragraph_format.space_after = Pt(3)
    for name, size in (("Title", 20), ("Heading 1", 12.5), ("Heading 2", 11)):
        s = d.styles[name]
        s.font.name, s.font.size, s.font.bold = "Arial", Pt(size), True
        s.font.color.rgb = accent if name != "Heading 2" else RGBColor(0x1A, 0x1A, 0x1A)
        s.paragraph_format.space_before = Pt(0 if name == "Title" else 10 if name == "Heading 1" else 6)
        s.paragraph_format.space_after = Pt(2)

    d.add_paragraph(cfg.get("full_name") or cv.get("name") or "", style="Title")
    if cv.get("headline"):
        d.add_paragraph(cv["headline"])
    contact = contact_line(cfg).replace("   |   ", " | ")
    if contact:
        d.add_paragraph(contact)

    def heading(t):
        d.add_paragraph(t, style="Heading 1")

    if cv.get("summary"):
        heading(h["summary"])
        d.add_paragraph(cv["summary"])
    if cv.get("experience"):
        heading(h["experience"])
        for e in cv["experience"]:
            d.add_paragraph(" | ".join(x for x in [e.get("title"), e.get("company"), e.get("dates")] if x),
                            style="Heading 2")
            if e.get("location"):
                d.add_paragraph(e["location"])
            for b in e.get("bullets", []):
                d.add_paragraph(b, style="List Bullet")
    if cv.get("education"):
        heading(h["education"])
        for e in cv["education"]:
            d.add_paragraph(" | ".join(x for x in [e.get("degree"), e.get("school"), e.get("dates")] if x),
                            style="Heading 2")
            if e.get("details"):
                d.add_paragraph(e["details"])
    if cv.get("certifications"):
        heading(h["certifications"])
        for c in cv["certifications"]:
            d.add_paragraph(c, style="List Bullet")
    if cv.get("skills"):
        heading(h["skills"])
        for group in cv["skills"]:
            p = d.add_paragraph()
            if group.get("group"):
                p.add_run(group["group"] + ": ").bold = True
            p.add_run(", ".join(group.get("items", [])))
    if cv.get("languages"):
        heading(h["languages"])
        d.add_paragraph(", ".join(cv["languages"]))
    buf = io.BytesIO()
    d.core_properties.title = f"CV {cfg.get('full_name') or ''}".strip()
    d.core_properties.author = cfg.get("full_name") or ""
    d.save(buf)
    return buf.getvalue()


def build_pdf(cv: dict, cfg: dict) -> bytes:
    """Text-based PDF (selectable text, one column) for portals that want PDF."""
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer
    from xml.sax.saxutils import escape as x

    h = HEADINGS[_lang(cv)]
    accent = HexColor(_color(cfg) or DEFAULT_COLOR)
    base = ParagraphStyle("b", fontName="Helvetica", fontSize=10, leading=13.5, spaceAfter=2)
    title = ParagraphStyle("t", parent=base, fontName="Helvetica-Bold", fontSize=19, leading=23, textColor=accent)
    h1 = ParagraphStyle("h1", parent=base, fontName="Helvetica-Bold", fontSize=12, leading=15, textColor=accent,
                        spaceBefore=9, spaceAfter=3)
    h2 = ParagraphStyle("h2", parent=base, fontName="Helvetica-Bold", fontSize=10.5, spaceBefore=5)
    story = [Paragraph(x(cfg.get("full_name") or cv.get("name") or ""), title)]
    if cv.get("headline"):
        story.append(Paragraph(x(cv["headline"]), base))
    contact = contact_line(cfg).replace("   |   ", " | ")
    if contact:
        story.append(Paragraph(x(contact), base))

    def bullets(items):
        return ListFlowable([ListItem(Paragraph(x(b), base), leftIndent=10) for b in items],
                            bulletType="bullet", start="•", leftIndent=12, bulletFontSize=8)

    if cv.get("summary"):
        story += [Paragraph(h["summary"], h1), Paragraph(x(cv["summary"]), base)]
    if cv.get("experience"):
        story.append(Paragraph(h["experience"], h1))
        for e in cv["experience"]:
            story.append(Paragraph(x(" | ".join(v for v in [e.get("title"), e.get("company"), e.get("dates")] if v)), h2))
            if e.get("location"):
                story.append(Paragraph(x(e["location"]), base))
            if e.get("bullets"):
                story.append(bullets(e["bullets"]))
    if cv.get("education"):
        story.append(Paragraph(h["education"], h1))
        for e in cv["education"]:
            story.append(Paragraph(x(" | ".join(v for v in [e.get("degree"), e.get("school"), e.get("dates")] if v)), h2))
            if e.get("details"):
                story.append(Paragraph(x(e["details"]), base))
    if cv.get("certifications"):
        story += [Paragraph(h["certifications"], h1), bullets(cv["certifications"])]
    if cv.get("skills"):
        story.append(Paragraph(h["skills"], h1))
        for g in cv["skills"]:
            lead = f"<b>{x(g['group'])}:</b> " if g.get("group") else ""
            story.append(Paragraph(lead + x(", ".join(g.get("items", []))), base))
    if cv.get("languages"):
        story += [Paragraph(h["languages"], h1), Paragraph(x(", ".join(cv["languages"])), base)]
    story.append(Spacer(1, 2))
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm,
                      bottomMargin=18 * mm, title=f"CV {cfg.get('full_name') or ''}".strip(),
                      author=cfg.get("full_name") or "").build(story)
    return buf.getvalue()


def filename(cfg: dict, company: str, ext: str) -> str:
    def clean(s):
        return re.sub(r"[^A-Za-z0-9]+", "_", (s or "").replace("ü", "ue").replace("ä", "ae").replace("ö", "oe")).strip("_")
    return f"CV_{clean(cfg.get('full_name') or 'CV')}_{clean(company)[:40]}.{ext}"
