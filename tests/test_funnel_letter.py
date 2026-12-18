from app import funnel, letter

CFG = {"full_name": "Aaron Weise", "email": "aaron@example.ch", "phone": "+41 79 000 00 00",
       "address": "Musterweg 1\n79415 Bad Bellingen", "linkedin_url": "https://www.linkedin.com/in/aaron"}


def test_paths():
    assert funnel.path_for([], "neu") == ["gefunden", "ungesichtet"]
    assert funnel.path_for([{"s": "interessant"}], "ausgeblendet") == ["gefunden", "interessant", "verworfen"]
    assert funnel.path_for([{"s": "beworben"}], "abgesagt") == ["gefunden", "beworben", "absage"]
    h = [{"s": "interessant"}, {"s": "beworben"}, {"s": "interview"}]
    assert funnel.path_for(h, "abgesagt")[-2:] == ["interview", "absage"]
    assert funnel.path_for(h + [{"s": "angebot"}], "angebot")[-1] == "angebot"


def test_flows_and_svg():
    rows = [([], "neu")] * 5 + [([{"s": "interessant"}, {"s": "beworben"}], "beworben")] * 3 \
        + [([{"s": "beworben"}, {"s": "interview"}], "interview")]
    links, totals = funnel.flows(rows)
    assert "ungesichtet" not in totals and totals["beworben"] == 4
    assert links[("beworben", "interview")] == 1 and links[("beworben", "wartet")] == 3
    svg = funnel.render_svg(links, totals)
    assert svg.startswith("<svg") and "Warte auf Antwort" in svg
    _, all_t = funnel.flows(rows, include_unseen=True)
    assert all_t["ungesichtet"] == 5 and funnel.kpis(all_t)["interview_rate"] == 25


def test_letter_files():
    text = ("Aaron Weise\nMusterweg 1\n79415 Bad Bellingen\n\nMuster AG\nBasel\n\nBasel, 9. Dezember 2026\n\n"
            "Bewerbung als PMO Lead\n\nSehr geehrte Damen und Herren\n\nGrüsse „aus“ Basel – 100 €.\n\n"
            "Freundliche Grüsse\nAaron Weise")
    body = letter.strip_sender(text, CFG)
    assert body.startswith("Muster AG")
    pdf = letter.build_pdf(text, CFG)
    assert pdf[:4] == b"%PDF" and len(pdf) > 1500
    docx = letter.build_docx(text, CFG)
    assert docx[:2] == b"PK"
    assert letter.filename(CFG, "Muster AG", "pdf") == "Anschreiben_Aaron_Weise_Muster_AG.pdf"


def test_spider_svg():
    from app import skillmap
    areas = [{"name": n, "level": 3 + i % 4, "required": 5, "evidence": "Beleg"} for i, (n, _) in enumerate(skillmap.AREAS)]
    svg = skillmap.render_svg(areas)
    assert svg.startswith("<svg") and "Branche &amp; Regulierung" in svg and svg.count("<polygon") == 5 + 3
    assert "▲" in svg   # gap marker for areas 2+ below target
