import asyncio
import csv
import json
import sqlite3
from types import SimpleNamespace

import httpx
import pytest

import ai_people
import enrich_leads
import offers
import people_rules
from campaign_storage import init_business_contacts
from site_signals import observations, page_signals, site_signals
from people_rules import clean_email, decision_maker, email_kind, lithuanian_person, opening_fact, specialities


def page(text, **extra):
    return {"url": "https://a.ie/about", "title": "", "description": "", "text": text, **extra}


def who(business, text, emails=(), **extra):
    person = decision_maker(business, [page(text, **extra)], list(emails))
    return person["first"], person["last"], person["role"]


@pytest.mark.parametrize(("text", "expected"), [
    ("Mary Coleman\nFounder of Beauty Regain", ("Mary", "Coleman", "Founder")),
    ("Our team\nShane Lawless\nClinical Director\nConor Gibson\nSenior Therapist", ("Shane", "Lawless", "Clinical Director")),
    ("The clinic is run by Jacqueline McDonnell, a nurse.", ("Jacqueline", "McDonnell", "")),
    ("Hi, I'm Shelley, founder and owner of the studio.", ("Shelley", "", "Founder and owner")),
    ("Oisín McCabe is the founder and lead physiotherapist here.", ("Oisín", "McCabe", "Founder and lead physiotherapist")),
])
def test_stated_owner_is_found(text, expected):
    assert who("Beauty Regain", text) == expected


@pytest.mark.parametrize("text", [
    "“Brilliant service.”\nMichael Lenihan\nCEO of National Maternity Hospital",
    "Michael Lenihan\nCEO of National Maternity Hospital",
    "Testimonials\nNick Beard\nSales Director",
    "In the 1930s local man Thomas Donnegan, founder, opened his garage.",
    "Kieran Murray\nPhysiotherapist\nEvan Moran\nPhysiotherapist",
    "Asha is a fantastic teacher and the school is wonderful.",
    "In 2014 President Michael Higgins opened the centre.",
    "Emma O'Neill\nCEO, Belfast Tech Solutions, UK",
    "About Us\nContact Dublin\nRead More",
])
def test_customers_history_and_unclear_teams_give_no_name(text):
    assert who("Reflex Clinic", text) == ("", "", "")


def test_name_in_business_name():
    assert who("My Psychology Ireland | Dr Patricia Barber", "")[:2] == ("Patricia", "Barber")
    assert who("Leo Daniel Ryan Rehab & Fitness", "")[:2] == ("Leo", "Daniel Ryan")
    assert who("New Ross Recycling Centre", "") == who("Grace Beauty Salon", "") == ("", "", "")


def test_mailbox_confirms_a_name_on_the_site():
    assert who("Training Ltd", "Call Edwin O'Sullivan today", ["edwin@training.ie"])[:2] == ("Edwin", "O'Sullivan")
    assert who("Training Ltd", "Call Edwin O'Sullivan today", ["info@training.ie"]) == ("", "", "")
    assert who("Farm Cottages", "Site by Oisin Curran", ["oisin@curran.ie"]) == ("", "", "")


def test_email_kinds_and_choice():
    assert email_kind("bcrowe@a.ie", "Brian", "Crowe") == "named"
    assert email_kind("info@a.ie") == email_kind("reception.dublin@a.ie") == "shared"
    assert email_kind("clinic1@gmail.com") == "shared" and email_kind("oakroom@gmail.com") == "free"
    assert email_kind("val@a.ie", "Valerie", "Hillen") == "named"
    assert email_kind("ed@a.ie", "Ed", "Horan") == "named"
    assert email_kind("john.makoni@a.ie", "John", "Beatty") == "another"
    assert email_kind("darragh.elliott@a.ie", "Noel", "Elliott") == "another"
    assert email_kind("stuartheenan@gmail.com", "Jennifer", "Murphy") == "another"
    assert enrich_leads.best_email(["kevin.burke@a.ie", "info@a.ie"], "https://a.ie", "Phil", "Thompson") == "info@a.ie"
    emails = ["info@a.ie", "sean@webdesign.ie", "mary@a.ie"]
    assert enrich_leads.best_email(emails, "https://www.a.ie/", "Mary", "Coleman") == "mary@a.ie"
    assert enrich_leads.best_email(emails[:2], "https://www.a.ie/") == "info@a.ie"
    assert clean_email("%20Info@Example-Clinic.ie") == "info@example-clinic.ie"


def test_facts_and_specialities_come_from_the_site():
    pages = [page("We use cookies for over 2 years.\nWe have over 20 years of experience with sports injuries.\nEMDR and couples counselling")]
    assert opening_fact(pages) == "We have over 20 years of experience with sports injuries."
    assert set(specialities(pages)) == {"sports injuries", "trauma / EMDR", "couples therapy"}


def test_collect_and_export(tmp_path, monkeypatch):
    results = tmp_path / "results"
    results.mkdir()
    leads = sqlite3.connect(results / "leads.sqlite3")
    init_business_contacts(leads, refresh=False)
    leads.execute("CREATE TABLE email_categories (email TEXT, name TEXT, specialty TEXT)")
    leads.execute("INSERT INTO business_contacts VALUES('1','Regain','https://a.ie','Cork','+35311','')")
    leads.execute("INSERT INTO business_emails VALUES('1','%20info@a.ie')")
    leads.execute("INSERT INTO email_categories VALUES('%20info@a.ie','Regain','IT services')")
    leads.execute("INSERT INTO business_details VALUES('1','Skin care clinic; Facial spa',4.9,31)")
    for index in range(4):  # The same website on many listings is a chain.
        leads.execute("INSERT INTO business_contacts VALUES(?,'Chain','https://chain.ie','','','')", (f"c{index}",))
        leads.execute("INSERT INTO business_emails VALUES(?,'mary@chain.ie')", (f"c{index}",))
    leads.execute("INSERT INTO email_categories VALUES('mary@chain.ie','Chain','cafe')")
    leads.commit()
    leads.close()

    def site(request):
        body = {"/": '<a href="/about">About</a> info@a.ie', "/about": "<p>Mary Coleman</p><p>Founder</p>=mary@a.ie"}
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private")
        return httpx.Response(200, html=body.get(request.url.path, ""))

    async def public(host):
        return True

    rows = enrich_leads.businesses(results / "leads.sqlite3")
    assert [row["name"] for row in rows] == ["Regain"]
    pages, emails = asyncio.run(enrich_leads.read_site("https://a.ie", httpx.MockTransport(site), public))
    state = enrich_leads.open_state(results / "enrichment.sqlite3")
    state.execute("INSERT INTO sites VALUES(?,?,?)", ("https://a.ie", json.dumps(pages), json.dumps(emails)))
    enrich_leads.write_csv(tmp_path / "out.csv", enrich_leads.personal_rows(state, rows))
    with (tmp_path / "out.csv").open(encoding="utf-8-sig") as handle:
        saved, = csv.DictReader(handle)
    assert (saved["Kokybė"], saved["Vardas"], saved["Pareigos"], saved["El. paštas"]) == ("A", "Mary", "Founder", "mary@a.ie")
    assert (saved["Veikla"], saved["Specializacija"], saved["Google įvertinimas"]) == ("Skin care clinic", "Facial spa", "4.9")
    state.close()


def answer(**changes):
    return dict.fromkeys(ai_people.FIELDS, "") | {"organisation": "company", "fit": "high"} | changes


def test_ai_answers_must_be_supported_by_the_site():
    pages = [page("Mary Coleman founded Beauty Regain. We won an award.")]
    good = answer(first_name="Mary", last_name="Coleman", role="Founder", decision_maker_quote="Mary Coleman founded",
                  decision_maker_email="mary@a.ie", opening_fact="They won an award", opening_fact_quote="We won an award")
    assert ai_people.verified(good, "Regain", pages, ["mary@a.ie"]) == good
    invented = good | {"last_name": "Smith", "opening_fact_quote": "Best in Cork", "decision_maker_email": "m@b.ie"}
    checked = ai_people.verified(invented, "Regain", pages, ["mary@a.ie"])
    assert checked["last_name"] == checked["opening_fact"] == checked["decision_maker_email"] == ""
    assert ai_people.verified(good | {"first_name": "Anna"}, "Regain", pages, ["mary@a.ie"])["first_name"] == ""


def test_ai_batch_is_sent_once_and_stored(tmp_path):
    state = enrich_leads.open_state(tmp_path / "e.sqlite3")
    text = "Mary Coleman founded Beauty Regain. " * 10
    state.execute("INSERT INTO sites VALUES('https://a.ie',?,?)", (json.dumps([page(text)]), '["mary@a.ie"]'))
    row = dict(name="Regain", website="https://a.ie", categories="Spa", emails=[])
    reply = answer(first_name="Mary", last_name="Coleman", decision_maker_quote="Mary Coleman founded")
    sent = []

    class Batches:
        def create(self, requests):
            sent.extend(requests)
            return SimpleNamespace(id="b1")

        def retrieve(self, batch_id):
            return SimpleNamespace(processing_status="ended")

        def results(self, batch_id):
            message = SimpleNamespace(stop_reason="end_turn", usage=SimpleNamespace(input_tokens=1000, output_tokens=100),
                                      content=[SimpleNamespace(type="text", text=json.dumps(reply))])
            yield SimpleNamespace(custom_id=sent[0]["custom_id"], result=SimpleNamespace(type="succeeded", message=message))

    client = SimpleNamespace(messages=SimpleNamespace(batches=Batches()))
    ai_people.submit(state, client, ai_people.unextracted(state, [row], 100))
    assert ai_people.unextracted(state, [row], 100) == []  # Waiting for its answer, so never paid for twice.
    ai_people.receive(state, client, [row])
    assert json.loads(state.execute("SELECT result FROM people").fetchone()[0])["last_name"] == "Coleman"
    assert ai_people.unextracted(state, [row], 100) == []
    assert sent[0]["params"]["model"] == "claude-haiku-5-5"
    state.close()


def test_lithuanian_name_endings_are_accepted_but_other_people_are_not():
    pages = [page("Studijos vadovės Linos Petraitienės komanda dirba nuo 2010 metų.")]
    good = answer(first_name="Lina", last_name="Petraitienė", greeting_name="Lina", decision_maker_quote="vadovės Linos Petraitienės komanda",
                  opening_fact_quote="dirba nuo 2010 metų", opening_fact="Dirba nuo 2010 m.", opening_line="Matau, kad dirbate nuo 2010 metų.")
    assert ai_people.verified(good, "Studija", pages, [], "lithuania") == good
    assert ai_people.verified(good, "Studija", pages, [])["first_name"] == ""  # English names do not change endings.
    wrong = ai_people.verified(good | {"last_name": "Kazlauskienė", "opening_fact_quote": "dirba nuo 1990 metų"}, "Studija", pages, [], "lithuania")
    assert wrong["last_name"] == wrong["opening_line"] == "" and wrong["first_name"] == "Lina"
    pages = [page("Direktorė RIMVYDA ALIŠAUSKIENĖ")]
    typo = answer(first_name="Rimvyda", last_name="Aliošauskienė", decision_maker_quote="Direktorė RIMVYDA ALIŠAUSKIENĖ")
    assert ai_people.verified(typo, "Mokykla", pages, [], "lithuania")["last_name"] == "Ališauskienė"
    assert ai_people.verified(typo | {"last_name": "Petraitė"}, "Mokykla", pages, [], "lithuania")["last_name"] == ""
    assert "in Lithuanian, naturally" in ai_people.request_params("Studija", "", pages, [], "lithuania")["system"]


def test_website_signals():
    old = page_signals('<footer>© 2015-2019 Studija <a href="https://www.facebook.com/studija/">F</a></footer>', "Skambinkite")
    assert observations(site_signals([{"url": "http://a.lt/", "signals": old}]), 2026) == [
        "puslapis nepritaikytas telefonui", "nerasta registracijos internetu", "puslapio apačioje nurodyti 2019 metai",
        "puslapis be saugaus ryšio (https)"]
    assert old["social"] == {"facebook": "facebook.com/studija"}
    new = page_signals('<meta name="viewport" content="x"><script src="/wp-content/plugins/bookly/a.js"></script>', "")
    assert observations(site_signals([{"url": "https://a.lt/", "signals": new}]), 2026) == [] and new["builder"] == "WordPress"


def test_addresses_on_dead_domains_are_not_used(tmp_path):
    state = enrich_leads.open_state(tmp_path / "e.sqlite3")
    state.execute("INSERT INTO sites VALUES('https://a.lt','[]','[\"mary@dead.lt\"]')")
    row = dict(name="A", website="https://a.lt", address="", phone="", emails=["info@a.lt"], categories="", rating=None, reviews=None)
    saved, = enrich_leads.personal_rows(state, [row])
    assert saved[enrich_leads.HEADERS.index("El. paštas")] == "info@a.lt" and "dead.lt" not in " ".join(saved)
    state.close()


def test_offer_depends_on_the_business():
    kind = lambda categories="", name="", terms=(): offers.business_kind(categories, name, terms)
    assert kind("Personal trainer; Gym") == kind("Barber shop") == kind(name="Kristinos grožio salonas") == kind(terms=["masažuotojas"]) == "calendar"
    assert kind("Gym") == kind(name="Šokių studija Ritmas") == "classes"
    assert kind("Holiday home") == kind(name="Ežero sodyba") == "stays"
    assert kind("Auto repair shop") == "carservice" and kind("Restaurant") == "food" and kind("Florist") == "shop"
    assert kind("Library") == kind(name="Kauno rajono savivaldybė") == "none"
    assert "kalendorius" in offers.OFFERS["calendar"][0]
    assert offers.priority("calendar", False, False, "telefonas", False, "") == 1
    assert offers.priority("calendar", False, False, "", False, "") == 4


def test_lithuanian_wording():
    assert [offers.vocative(name) for name in ("Tomas", "Andrius", "Eglė", "Rasa", "Vytis", "Sergejus")] == ["Tomai", "Andriau", "Egle", "Rasa", "Vyti", "Sergejau"]
    assert [offers.reviews_phrase(n) for n in (5, 11, 21, 30)] == ["5 atsiliepimus", "11 atsiliepimų", "21 atsiliepimą", "30 atsiliepimų"]
    assert offers.rating_line("Džesė", 4.9, 57) == "„Džesė“ „Google“ žemėlapyje turi 57 atsiliepimus, o įvertinimas – 4,9 iš 5."
    assert offers.rating_line("Džesė", 3.9, 57) == offers.rating_line("Džesė", 5, 2) == offers.rating_line("Džesė", None, None) == ""
    assert people_rules.is_trade("Draudimas") and people_rules.is_trade("Barbershop") and not people_rules.is_trade("Kazlauskas")
    assert lithuanian_person("Masažistas Tomas Kazlauskas") == ("Tomas", "Kazlauskas")
    assert lithuanian_person("Viktorija Viešbutis") is lithuanian_person("Jonas Autoservisas") is lithuanian_person("Vilniaus Rūta Baldai") is None


def test_full_list_keeps_every_business(tmp_path):
    leads = sqlite3.connect(tmp_path / "leads.sqlite3")
    init_business_contacts(leads, refresh=False)
    leads.execute("CREATE TABLE checked_business_categories (id TEXT, specialty TEXT)")
    leads.executemany("INSERT INTO business_contacts VALUES(?,?,?,?,?,?)", [
        ("1", "Masažistas Tomas Kazlauskas", "", "Kaunas", "+37060000000", "m1"), ("2", "Nagai Rasa", "https://www.facebook.com/nagairasa", "Utena", "", "m2"),
        ("3", "Kirpykla", "https://k.lt", "Vilnius", "+3705", "m3"), ("4", "Miesto biblioteka", "", "Utena", "+3706", "m4"),
        *((f"c{i}", "Tinklas", "https://t.lt", "", "+370", "") for i in range(4))])
    leads.executemany("INSERT INTO business_emails VALUES(?,?)", [("3", "info@k.lt"), ("c1", "info@t.lt"), ("c2", "info@t.lt")])
    leads.execute("INSERT INTO business_details VALUES('1','Massage therapist',4.9,57)")
    leads.commit()
    leads.close()
    state = enrich_leads.open_state(tmp_path / "e.sqlite3")
    rows = [dict(zip(enrich_leads.FULL_HEADERS, row)) for row in enrich_leads.full_rows(state, enrich_leads.everyone(tmp_path / "leads.sqlite3"))]
    assert len(rows) == 8 and all(len(row) == len(enrich_leads.FULL_HEADERS) for row in rows)
    first = rows[0]
    assert (first["Eiliškumas"], first["Vardas"], first["Kreipinys"], first["Svetainės būklė"], first["Kaip susisiekti"]) == (
        "1", "Tomas", "Tomai", "Nėra svetainės", "telefonas")
    assert first["Ką siūlyti"].startswith("Registracijos kalendorius") and "57 atsiliepimus" in first["Pirmas sakinys"]
    by_name = {row["Pavadinimas"]: row for row in rows}
    assert (by_name["Nagai Rasa"]["Facebook"], by_name["Nagai Rasa"]["Svetainės būklė"]) == ("https://www.facebook.com/nagairasa", "Tik socialinis profilis")
    assert by_name["Miesto biblioteka"]["Eiliškumas"] == by_name["Tinklas"]["Eiliškumas"] == "4"
    assert enrich_leads.FULL_HEADERS[:7] == ("Pavadinimas", "El. paštas", "Telefonas", "Svetainės būklė", "Svetainė arba profilis",
                                             "Adresas", "Google Maps")
    assert len(set(enrich_leads.FULL_HEADERS)) == len(enrich_leads.FULL_HEADERS)
    assert (by_name["Kirpykla"]["El. paštas"], by_name["Kirpykla"]["Svetainė arba profilis"]) == ("info@k.lt", "https://k.lt")
    assert [row["Pasikartojantis el. paštas"] for row in rows].count("taip") == 1
    state.close()
