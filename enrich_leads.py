"""Turn collected businesses into personal outreach rows: who decides, what they do, best public email.

Restartable steps, free except `ai`, and safe to run while the Maps campaign is still collecting:
  collect  read the public about/team/contact pages of every business with an email
  ai       optional and paid: let Claude Haiku read saved pages, 100 businesses unless --limit or --all is given
  export   apply the rules in people_rules.py and write leads/<country>/personal_leads.csv
Only addresses published on the business's own pages are used; none are guessed.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import ipaddress
import json
import re
import sqlite3
from pathlib import Path
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import dns.asyncresolver
import httpx
from bs4 import BeautifulSoup

import ai_people
from campaign_contacts import SOCIAL_HOSTS
from people_rules import FREE_MAIL, clean_email, decision_maker, email_kind, opening_fact, specialities
from scraper.parsers import email_from_mailto, find_emails

ROOT = Path(__file__).resolve().parent
USER_AGENT = "PublicBusinessContacts/1.0 (polite contact-page crawler)"
MAX_PAGES = 6
PAGE_CHARS = 12000
SITE_TIMEOUT = 90
CHAIN_LISTINGS = 4  # One website shared by this many listings is a chain, not a local owner.

PEOPLE_PAGE = re.compile(r"about|team|staff|people|meet|who-we|our-story|founder|owner|director|therapists?|practitioner", re.I)
USEFUL_PAGE = re.compile(PEOPLE_PAGE.pattern + r"|contact|service|counsell|psycholog", re.I)


def best_email(emails, website, first="", last=""):
    """Prefer the decision maker's own address, then an owner-type mailbox, and shared boxes last."""
    host = (urlparse(website).hostname or "").removeprefix("www.")
    order = {"named": 0, "free": 1, "other": 2, "shared": 3, "another": 4}

    def rank(item):
        index, email = item
        domain = email.rpartition("@")[2]
        own = domain == host or host.endswith("." + domain) or domain.startswith(FREE_MAIL)
        # An unrelated domain is usually the web designer or a supplier.
        return not own, order[email_kind(email, first, last)], index

    return min(enumerate(emails), key=rank)[1] if emails else ""


async def public_host(host):
    async def lookup(kind):
        try:
            return [str(item) for item in await dns.asyncresolver.resolve(host, kind, lifetime=3)]
        except Exception:
            return []

    found = sum(await asyncio.gather(lookup("A"), lookup("AAAA")), [])
    return bool(found) and all(ipaddress.ip_address(address).is_global for address in found)


async def read_site(website, transport, is_public=public_host):
    """Return (pages, emails) from the homepage and its most useful public pages."""
    parsed = urlparse(website)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or not await is_public(parsed.hostname):
        return [], []
    http = httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(9, connect=5), follow_redirects=True,
                             headers={"User-Agent": USER_AGENT}, max_redirects=4)
    robots = None
    try:
        response = await http.get(f"{parsed.scheme}://{parsed.netloc}/robots.txt")
        if response.status_code < 400:
            robots = RobotFileParser()
            robots.parse(response.text.splitlines())
    except Exception:
        pass
    pages, emails, seen_lines, queue, visited = [], [], set(), [website], set()
    while queue and len(visited) < MAX_PAGES:
        url = queue.pop(0)
        if url in visited or robots and not robots.can_fetch(USER_AGENT, url):
            continue
        visited.add(url)
        try:
            response = await http.get(url)
            if response.status_code >= 400 or "html" not in response.headers.get("content-type", "").lower():
                continue
            host = (response.url.host or "").lower()
            if host != parsed.hostname and not await is_public(host):
                continue
            soup = BeautifulSoup(response.text[:1_000_000], "html.parser")
        except Exception:
            continue
        if len(visited) == 1:
            queue += useful_links(soup, str(response.url))
        description = soup.select_one('meta[name="description" i]')
        title = soup.title.get_text(" ", strip=True) if soup.title else ""
        people = structured_people(soup)
        for node in soup(["script", "style", "noscript", "svg"]):
            node.decompose()
        linked = [email_from_mailto(link["href"]) for link in soup.select('a[href^="mailto:" i]')]
        text = soup.get_text("\n", strip=True)
        for email in [*filter(None, linked), *find_emails(text)]:
            email = clean_email(email)
            if email and email not in emails:
                emails.append(email)
        # Menus and footers repeat on every page; keep each line once per site.
        fresh = [line for line in text.splitlines() if line not in seen_lines]
        seen_lines.update(fresh)
        pages.append({"url": str(response.url), "title": title,
                      "description": (description or {}).get("content", ""), "text": "\n".join(fresh)[:PAGE_CHARS], "people": people})
    return pages, emails


def structured_people(soup):
    """People with a stated job in the site's schema.org data; blog authors without one are ignored."""
    people = []

    def walk(node, role=""):
        if isinstance(node, list):
            for child in node:
                walk(child, role)
        elif isinstance(node, dict):
            if node.get("@type") == "Person" and isinstance(node.get("name"), str):
                title = node.get("jobTitle") or role
                if isinstance(title, str) and title:
                    people.append({"name": node["name"], "role": title})
            for key, child in node.items():
                if isinstance(child, (dict, list)):
                    walk(child, "Founder" if key in ("founder", "founders") else "")

    for script in soup.select('script[type="application/ld+json"]'):
        try:
            walk(json.loads(script.get_text()))
        except (ValueError, RecursionError):
            continue
    return people[:10]


def useful_links(soup, base):
    host = urlparse(base).hostname
    links = {}
    for link in soup.select("a[href]"):
        try:
            url = urljoin(base, link["href"]).split("#")[0]
            path = urlparse(url)
        except ValueError:
            continue
        label = path.path + " " + link.get_text(" ", strip=True)
        if path.hostname != host or not USEFUL_PAGE.search(label) or re.search(r"\.(pdf|jpe?g|png|docx?)$", path.path, re.I):
            continue
        kind = 0 if PEOPLE_PAGE.search(label) else 1 if "contact" in label.lower() else 2
        links.setdefault(url, (kind, len(url)))
    ordered = sorted(links, key=links.get)
    contact = [url for url in ordered if links[url][0] == 1][:1]
    return [url for url in ordered if url not in contact][:MAX_PAGES - 1 - len(contact)] + contact


# --- Storage -----------------------------------------------------------------

def open_state(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    state = sqlite3.connect(path)
    state.execute("PRAGMA journal_mode=WAL")
    state.execute("CREATE TABLE IF NOT EXISTS sites (website TEXT PRIMARY KEY, pages TEXT, emails TEXT)")
    ai_people.prepare(state)
    return state


def businesses(leads_db, specialties=()):
    """Businesses with an email and an own website, one row each, chains left out."""
    leads = sqlite3.connect(f"file:{leads_db.as_posix()}?mode=ro", uri=True)
    try:
        details = {}
        if leads.execute("SELECT 1 FROM sqlite_master WHERE name='business_details'").fetchone():
            details = {row[0]: row[1:] for row in leads.execute("SELECT id, categories, rating, reviews FROM business_details")}
        listings = dict(leads.execute("SELECT website, COUNT(*) FROM business_contacts WHERE website<>'' GROUP BY website"))
        rows = {}
        for identity, name, website, address, phone, email, specialty in leads.execute("""
            SELECT b.id, b.name, b.website, b.address, b.phone, e.email, c.specialty
            FROM business_contacts b JOIN business_emails e USING (id) JOIN email_categories c ON c.email=e.email
            WHERE b.website<>'' ORDER BY b.id, e.email, c.specialty
        """):
            if specialties and specialty not in specialties:
                continue
            host = (urlparse(website).hostname or "").lower()
            if listings[website] >= CHAIN_LISTINGS or any(host == s or host.endswith("." + s) for s in SOCIAL_HOSTS):
                continue
            categories, rating, reviews = details.get(identity, ("", None, None))
            row = rows.setdefault(identity, dict(name=name, website=website, address=address, phone=phone, emails=[],
                                                 categories=categories, rating=rating, reviews=reviews))
            email = clean_email(email)
            if email and email not in row["emails"]:
                row["emails"].append(email)
        return list(rows.values())
    finally:
        leads.close()


async def collect(state, rows, concurrency, limit=None):
    known = {website for website, in state.execute("SELECT website FROM sites")}
    websites = [site for site in dict.fromkeys(row["website"] for row in rows) if site not in known][:limit]
    transport = httpx.AsyncHTTPTransport()
    pending = iter(websites)
    finished = 0

    async def worker():
        nonlocal finished
        for website in pending:
            try:
                pages, emails = await asyncio.wait_for(read_site(website, transport), SITE_TIMEOUT)
            except Exception:
                pages, emails = [], []
            state.execute("INSERT OR REPLACE INTO sites VALUES(?,?,?)", (website, json.dumps(pages), json.dumps(emails)))
            state.commit()
            finished += 1
            if finished % 100 == 0 or finished == len(websites):
                print(f"{finished}/{len(websites)} websites read", flush=True)

    await asyncio.gather(*(worker() for _ in range(concurrency)))
    await transport.aclose()


HEADERS = ("Kokybė", "Vardas", "Pavardė", "Pareigos", "El. paštas", "El. pašto tipas", "Įmonė", "Veikla (Google)",
           "Specializacija", "Faktas laiško pradžiai", "Google įvertinimas", "Atsiliepimų", "Telefonas", "Adresas", "Svetainė",
           "Kiti el. paštai", "Iš kur vardas", "Citata, kur rastas vardas")
KIND_LABELS = {"named": "Asmeninis", "free": "Gmail tipo", "other": "Neaišku", "shared": "Bendras", "another": "Kito žmogaus"}


def personal_rows(state, rows):
    """Best rows first: A = person found with an own mailbox, B = person found, C = no person found."""
    output = []
    for row in rows:
        site = state.execute("SELECT pages, emails FROM sites WHERE website=?", (row["website"],)).fetchone()
        pages, emails = map(json.loads, site) if site else ([], [])
        emails = list(dict.fromkeys([*emails, *row["emails"]]))
        person = decision_maker(row["name"], pages, emails)
        saved = state.execute("SELECT result FROM people WHERE website=?", (row["website"],)).fetchone()
        ai = json.loads(saved[0]) if saved else {}
        if ai.get("first_name"):
            person = dict(first=ai["first_name"], last=ai["last_name"], role=ai["role"],
                          quote=ai["decision_maker_quote"], source="AI pagal svetainę")
        email = best_email(emails, row["website"], person["first"], person["last"])
        kind = email_kind(email, person["first"], person["last"])
        categories = [part for part in row["categories"].split("; ") if part]
        focus = list(dict.fromkeys([*filter(None, [ai.get("specialisation")]), *categories[1:3], *specialities(pages)]))
        grade = "C" if not person["first"] else "A" if kind in ("named", "free") else "B"
        output.append((grade, person["first"], person["last"], person["role"], email, KIND_LABELS[kind], row["name"],
                       categories[0] if categories else ai.get("business_type", ""), "; ".join(focus), ai.get("opening_fact") or opening_fact(pages), str(row["rating"] or ""),
                       str(row["reviews"] or ""), row["phone"], row["address"], row["website"],
                       "; ".join(other for other in emails if other != email)[:300], person["source"], person["quote"]))
    unique = {}
    for item in sorted(output, key=lambda item: (item[0], item[6].casefold())):
        unique.setdefault(item[4], item)  # One email per mailbox, even when it has several listings.
    return list(unique.values())


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".csv.tmp")
    with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADERS)
        # Website text is untrusted: keep spreadsheet programs from running it as a formula.
        writer.writerows([["'" + cell if cell.startswith(("=", "+", "-", "@")) and not re.fullmatch(r"\+\d+", cell) else cell
                           for cell in row] for row in rows])
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=("collect", "ai", "export"))
    parser.add_argument("--country", choices=("lithuania", "scotland", "ireland"), required=True)
    parser.add_argument("--specialty", action="append", default=[], help="Only this search term; repeat to select several")
    parser.add_argument("--limit", type=int, help="Handle at most this many websites")
    parser.add_argument("--all", action="store_true", help="ai: send every collected business to the paid API")
    parser.add_argument("--concurrency", type=int, default=12)
    parser.add_argument("--results-dir", type=Path)
    parser.add_argument("--output-dir", type=Path)
    options = parser.parse_args()
    results = options.results_dir or ROOT / "results" / ("" if options.country == "lithuania" else options.country)
    output = options.output_dir or ROOT.parent / "leads" / options.country
    rows = businesses(results / "leads.sqlite3", set(options.specialty))
    state = open_state(results / "enrichment.sqlite3")
    try:
        if options.step == "collect":
            asyncio.run(collect(state, rows, options.concurrency, options.limit))
        elif options.step == "ai":
            chosen = ai_people.unextracted(state, rows, None if options.all else options.limit or 100)
            print(f"{len(chosen)} businesses will be sent to {ai_people.MODEL}")
            client = ai_people.connect()
            ai_people.receive(state, client, rows)
            if chosen:
                ai_people.submit(state, client, chosen)
                ai_people.receive(state, client, rows)
        else:
            found = personal_rows(state, rows)
            write_csv(output / "personal_leads.csv", found)
            print({grade: sum(row[0] == grade for row in found) for grade in "ABC"}, output / "personal_leads.csv")
    finally:
        state.close()


if __name__ == "__main__":
    main()
