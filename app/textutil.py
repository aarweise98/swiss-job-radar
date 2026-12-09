"""Text helpers: document extraction, HTML→text, language detection."""
import io
import re
import unicodedata

from bs4 import BeautifulSoup


def extract_text(filename: str, data: bytes) -> str:
    name = filename.lower()
    if name.endswith(".pdf"):
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        parts = []
        for page in reader.pages:
            try:
                parts.append(page.extract_text() or "")
            except Exception:  # damaged page
                continue
        return clean_ws("\n".join(parts))
    if name.endswith(".docx"):
        import docx
        d = docx.Document(io.BytesIO(data))
        parts = [p.text for p in d.paragraphs]
        for table in d.tables:
            for row in table.rows:
                parts.append(" | ".join(c.text for c in row.cells))
        return clean_ws("\n".join(parts))
    if name.endswith((".txt", ".md")):
        return clean_ws(data.decode("utf-8", errors="replace"))
    raise ValueError("Nur PDF, DOCX oder TXT werden unterstützt.")


def clean_ws(text: str) -> str:
    text = text.replace("\r", "")
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip()


def html_to_text(html: str) -> str:
    if not html:
        return ""
    if "<" not in html:
        return clean_ws(html)
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style"]):
        t.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for li in soup.find_all("li"):
        li.insert_before("\n• ")
    for blk in soup.find_all(["p", "div", "h1", "h2", "h3", "h4", "ul", "ol", "tr"]):
        blk.insert_after("\n")
    return clean_ws(soup.get_text())


def norm(text: str) -> str:
    """lowercase, umlauts folded, for matching."""
    t = text.lower().replace("ß", "ss")
    t = unicodedata.normalize("NFKD", t)
    return "".join(c for c in t if not unicodedata.combining(c))


_STOP = {
    "de": "und der die das mit für von wir sie ihre ihr eine einen einer im ist zu auf den des als bei oder sowie werden unsere uns sind kenntnisse erfahrung aufgaben",
    "en": "and the with for of we you your our are is to in on as an or will be this that experience skills team role responsibilities",
    "fr": "et le la les des pour vous nous avec une un du dans est sur en vos nos votre notre sont expérience compétences poste",
    "it": "e il la le per con di del della un una che sono nostro vostro esperienza competenze nel alla",
}
_STOPSETS = {k: set(v.split()) for k, v in _STOP.items()}


def detect_language(text: str) -> str:
    words = re.findall(r"[a-zA-Zàâäéèêëîïôöùûüçß]+", text.lower()[:6000])
    if len(words) < 15:
        return ""
    counts = {k: sum(1 for w in words if w in s) for k, s in _STOPSETS.items()}
    best = max(counts, key=counts.get)
    return best if counts[best] >= 3 else ""


_FR_REQ = [
    r"(fluent|fluency|proficien\w*|business|native|strong|good)\W+(\w+\W+){0,2}french",
    r"french\W+(\w+\W+){0,4}(is\s+)?(required|mandatory|a must|essential|necessary)",
    r"(fliessend|fliessende|verhandlungssicher\w*|sehr gute\w*|gute)\W+(\w+\W+){0,3}franzosisch",
    r"franzosisch\w*\W+(\w+\W+){0,3}(zwingend|erforderlich|vorausgesetzt|unabdingbar|muss|ein muss)",
    r"(deutsch|german)\s*(und|and|&|/)\s*(franzosisch|french)\s*(fliessend|fluent|zwingend|required|in wort und schrift)",
]
_IT_REQ = [
    r"(fluent|excellent|proficien\w*|native)\W+(\w+\W+){0,4}italian",
    r"(fliessend|verhandlungssicher\w*|sehr gute\w*)\W+(\w+\W+){0,3}italienisch",
]


_OPTIONAL = re.compile(r"\b(asset|plus|advantage|beneficial|desirable|nice to have|bonus|preferred|"
                       r"von vorteil|vorteilhaft|wunschenswert|erwunscht|willkommen|ideal)")


def _req(patterns: list[str], t: str) -> bool:
    for p in patterns:
        for m in re.finditer(p, t):
            tail = t[m.end(): m.end() + 45]
            head = t[max(0, m.start() - 25): m.start()]
            if _OPTIONAL.search(tail) or _OPTIONAL.search(head):
                continue
            return True
    return False


def required_languages(text: str) -> set[str]:
    """Languages other than DE/EN that the posting demands (not merely 'an asset')."""
    t = norm(text)
    out = set()
    if _req(_FR_REQ, t):
        out.add("fr")
    if _req(_IT_REQ, t):
        out.add("it")
    return out
