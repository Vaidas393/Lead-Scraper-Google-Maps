"""Local, restartable public-contact collector. No model/API tokens required."""
from __future__ import annotations

import asyncio
import argparse
import html
import ipaddress
import json
import logging
from logging.handlers import RotatingFileHandler
import re
import sqlite3
import sys
import signal
import socket
import os
from campaign_contacts import irish_phone, lithuanian_phone, maps_contact_url
from campaign_storage import CampaignLock, export_country, init_business_contacts
from campaign_schedule import scheduled_queries, campaign_deadline
from campaign_recovery import CityOnlyResult, without_feed, init_retries, defer_query, retry_ready
from playwright.async_api import TimeoutError as PlaywrightTimeoutError
import time
from contextlib import suppress
from email.utils import parseaddr
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import dns.resolver
import dns.asyncresolver
import httpx
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from scraper.browser import BrowserManager
from scraper.parsers import is_valid_email

def parse_options():
    parser = argparse.ArgumentParser(description="Collect public business contacts, with separate country progress.")
    parser.add_argument("--plan", choices=("full", "month"), default="full")
    parser.add_argument("--country", choices=("lithuania", "scotland", "ireland"), default="lithuania")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--test-limit", type=int, default=10)
    mode.add_argument("--pilot-specialties", type=int)
    mode.add_argument("--overnight", action="store_true")
    parser.add_argument("--output-dir", type=Path, help="Override the country CSV directory")
    parser.add_argument("--results-dir", type=Path, help="Use this directory for the country SQLite database")
    parser.add_argument("--only-specialty", action="append", default=[],
                        help="Search an exact configured specialty; repeat to select several")
    parser.add_argument("--max-queries", type=int, help="Stop after this many new Maps searches")
    parser.add_argument("--max-places", type=int, help="Search only the first N configured places (largest first for Ireland)")
    parser.add_argument("--maps-workers", type=int, choices=range(1, 17),
                        help="Parallel Maps searches (overnight default: 8 for Lithuania, 4 for Ireland; otherwise 1)")
    parser.add_argument("--query-concurrency", type=int,
                        help="Searches in progress, including website checks (default: 4 per Maps worker for Ireland overnight, otherwise 1)")
    parser.add_argument("--site-concurrency", type=int, default=8)
    parser.add_argument("--max-businesses", type=int, default=1000000)
    parser.add_argument("--max-emails", type=int, default=300000)
    parser.add_argument("--export-only", action="store_true", help="Regenerate country CSVs from saved progress without scraping")
    parser.add_argument("--describe", action="store_true", help="Show campaign without starting or writing progress")
    args = parser.parse_args()
    if args.max_places is not None and args.max_places < 1:
        parser.error("--max-places must be at least 1")
    parallel_campaign = args.country in ("lithuania", "ireland") and args.overnight
    if args.maps_workers is None:
        args.maps_workers = {"lithuania": 8, "ireland": 4}[args.country] if parallel_campaign else 1
    if args.maps_workers > 1 and not parallel_campaign:
        parser.error("--maps-workers above 1 requires --country lithuania or ireland with --overnight")
    if args.query_concurrency is None:
        args.query_concurrency = args.maps_workers * (4 if args.country == "ireland" and args.overnight else 1)
    if args.query_concurrency < args.maps_workers:
        parser.error("--query-concurrency must be at least --maps-workers")
    return args

options = parse_options()
COUNTRY = options.country
INCLUDE_CONTACTS = COUNTRY in ("lithuania", "ireland")
contact_phone = irish_phone if COUNTRY == "ireland" else lithuanian_phone
if COUNTRY == "lithuania":
    PROFILE = {"country": "Lithuania", "gl": "lt", "locale": "lt-LT", "timezone": "Europe/Vilnius"}
    CITIES = json.loads((ROOT / "cities.json").read_text(encoding="utf-8-sig"))["cities"]
    SPECIALTIES_FILE = ROOT / "specialties.json"
    OUT_DIR = ROOT.parent / "leads" / COUNTRY
    RESULTS = ROOT / "results"
    STOP = ROOT / "STOP"
else:
    PROFILE = json.loads((ROOT / "campaigns" / f"{COUNTRY}.json").read_text(encoding="utf-8"))
    CITIES = PROFILE["cities"]
    SPECIALTIES_FILE = ROOT / "campaigns" / "specialties-en.json"
    OUT_DIR = ROOT.parent / "leads" / COUNTRY
    RESULTS = ROOT / "results" / COUNTRY
    STOP = RESULTS / "STOP"
OUT_DIR = options.output_dir or OUT_DIR
RESULTS = options.results_dir or RESULTS
if options.results_dir:
    STOP = RESULTS / "STOP"
SPECIALTIES = json.loads(SPECIALTIES_FILE.read_text(encoding="utf-8-sig"))["specialties"]
PLAN = None
if options.plan == "month":
    if COUNTRY != "scotland":
        raise SystemExit("The month plan is currently defined only for Scotland")
    PLAN = json.loads((ROOT / "campaigns" / "scotland-month.json").read_text(encoding="utf-8"))
    by_id = {p["geoname_id"]: p for p in CITIES}
    CITIES = [by_id[city_id] for city_id in PLAN["city_ids"]]
    SPECIALTIES = PLAN["specialties"]
if options.max_places is not None:
    CITIES = CITIES[:options.max_places]
if options.only_specialty:
    unknown = set(options.only_specialty).difference(SPECIALTIES)
    if unknown:
        raise SystemExit("Unknown specialties: " + ", ".join(sorted(unknown)))
    if PLAN:
        raise SystemExit("--only-specialty requires the full plan")
    SPECIALTIES = list(dict.fromkeys(options.only_specialty))
if options.describe:
    print(json.dumps({"country": COUNTRY, "places": len(CITIES), "specialties": len(SPECIALTIES),
                      "plan": options.plan, "duration_days": PLAN["duration_days"] if PLAN else None, "queries": len(CITIES)*len(SPECIALTIES), "maps_workers": options.maps_workers, "output": str(OUT_DIR), "results": str(RESULTS)}))
    raise SystemExit(0)
OUT = OUT_DIR / "all_leads.csv"
BY_SPECIALTY = OUT_DIR / "categories"
DB = RESULTS / "leads.sqlite3"
RESULTS.mkdir(parents=True, exist_ok=True)
MAX_BUSINESSES = options.max_businesses
MAX_EMAILS = options.max_emails
LEAD_LIMIT = None if options.overnight or options.pilot_specialties else max(1, options.test_limit)
SPECIALTY_LIMIT_COUNT = options.pilot_specialties
EXPORT_BATCH_SIZE = 200 if COUNTRY == "ireland" else 10
SITE_TIMEOUT = 120
SCROLL_ROUNDS = 8 if COUNTRY == "scotland" else 2
USER_AGENT = "PublicBusinessContacts/1.0 (polite contact-page crawler)"
logging.basicConfig(handlers=[RotatingFileHandler(RESULTS / "fast-leads.log", maxBytes=10_000_000,
                                                   backupCount=5, encoding="utf-8")], level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

campaign_lock = CampaignLock(RESULTS / "campaign.lock")
conn = sqlite3.connect(DB)
conn.execute("PRAGMA journal_mode=WAL")
conn.execute("PRAGMA synchronous=FULL")
conn.execute("CREATE TABLE IF NOT EXISTS queries (city TEXT, specialty TEXT, done INTEGER DEFAULT 0, PRIMARY KEY(city,specialty))")
conn.execute("CREATE TABLE IF NOT EXISTS businesses (id TEXT PRIMARY KEY, name TEXT, website TEXT, city TEXT)")
conn.execute("CREATE TABLE IF NOT EXISTS checked_business_categories (id TEXT, specialty TEXT, PRIMARY KEY(id,specialty))")
conn.execute("CREATE TABLE IF NOT EXISTS emails (email TEXT PRIMARY KEY, name TEXT, mx_ok INTEGER, source TEXT)")
conn.execute("CREATE TABLE IF NOT EXISTS email_categories (email TEXT, name TEXT, specialty TEXT, PRIMARY KEY(email,specialty))")
conn.commit()
init_retries(conn)
if INCLUDE_CONTACTS:
    init_business_contacts(conn, refresh=not options.export_only)

site_sem = asyncio.Semaphore(max(1, options.site_concurrency))
domain_locks: dict[str, asyncio.Lock] = {}
website_contact_cache: dict[tuple[str, bool], tuple[str | None, str, str]] = {}
robots_cache: dict[str, RobotFileParser | None] = {}
mx_cache: dict[str, bool] = {}
email_write_lock = asyncio.Lock()
dirty_specialties: set[str] = set()
pending_export_rows = 0
http_transport = httpx.AsyncHTTPTransport()


def website_client():
    """Give each website its own cookies; httpx copies the whole jar on every request.

    Connections are shared through http_transport, so only http_transport is closed.
    """
    return httpx.AsyncClient(transport=http_transport, timeout=httpx.Timeout(9, connect=5), follow_redirects=True,
                             headers={"User-Agent": USER_AGENT}, max_redirects=4)


def safe_candidates(raw: str):
    raw = unquote(html.unescape(raw)).replace("mailto:", " ")
    for candidate in re.findall(r"(?i)(?<![\w.+-])[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+", raw):
        candidate = candidate.strip(".,;:!?()[]{}<>\"'").lower()
        _, addr = parseaddr(candidate)
        if not is_valid_email(addr):
            continue
        local = addr.split("@", 1)[0]
        if local.startswith(("noreply", "no-reply", "donotreply", "example", "test@")):
            continue
        if any(word in addr for word in ("sentry.io", "wixpress.com", "schema.org", "example.com")):
            continue
        yield addr


def records_from_state(state, *, include_contacts=False):
    found = {}
    seen = set()
    seen_refs = []

    def walk(node):
        if isinstance(node, str):
            if node.startswith(")]}'"):
                try:
                    walk(json.loads(node[5:]))
                except (ValueError, TypeError):
                    pass
            return
        if not isinstance(node, list):
            if isinstance(node, dict):
                for value in node.values():
                    walk(value)
            return
        marker = id(node)
        if marker in seen:
            return
        seen.add(marker)
        seen_refs.append(node)
        if len(node) > 78 and isinstance(node[11], str) and isinstance(node[18], str):
            name = node[11].strip()
            address = node[18]
            details = node[7] if isinstance(node[7], list) else []
            website = details[0] if details and isinstance(details[0], str) else ""
            if not website.startswith(("http://", "https://")):
                website = ""
            if name and (website or include_contacts):
                item = {"name": name, "website": website, "address": address}
                if include_contacts:
                    phones = node[178] if len(node) > 178 and isinstance(node[178], list) else []
                    item["phone"] = next((
                        phone for fields in phones if isinstance(fields, list)
                        for value in fields if isinstance(value, str)
                        if (phone := contact_phone(value))
                    ), "")
                    item["maps_url"] = maps_contact_url(node[10])
                    categories = node[13] if isinstance(node[13], list) else []
                    item["categories"] = "; ".join(value for value in categories if isinstance(value, str))
                    score = [value for value in node[4] if type(value) in (int, float)] if isinstance(node[4], list) else []
                    item["rating"], item["reviews"] = score[:2] if len(score) >= 2 else (None, None)
                found.setdefault(business_id(item), item)
            return
        for child in node:
            walk(child)

    walk(state)
    return list(found.values())


async def public_host(host: str) -> bool:
    resolver = dns.asyncresolver.Resolver()

    async def lookup(record_type):
        try:
            answer = await resolver.resolve(host, record_type, lifetime=3)
            return [str(item) for item in answer]
        except Exception:
            return []

    answers = await asyncio.gather(lookup("A"), lookup("AAAA"))
    addresses = [address for group in answers for address in group]
    try:
        return bool(addresses) and all(ipaddress.ip_address(address).is_global for address in addresses)
    except ValueError:
        return False


async def mx_exists(domain: str) -> bool:
    if domain not in mx_cache:
        try:
            answer = await asyncio.to_thread(dns.resolver.resolve, domain, "MX", lifetime=4)
            mx_cache[domain] = bool(answer)
        except Exception:
            try:
                answer = await asyncio.to_thread(dns.resolver.resolve, domain, "A", lifetime=3)
                mx_cache[domain] = bool(answer)
            except Exception:
                mx_cache[domain] = False
    return mx_cache[domain]


async def robots_for(origin: str, http):
    if origin not in robots_cache:
        parser = RobotFileParser()
        try:
            response = await http.get(urljoin(origin, "/robots.txt"))
            if response.status_code < 400:
                parser.parse(response.text.splitlines())
                robots_cache[origin] = parser
            else:
                robots_cache[origin] = None
        except Exception:
            robots_cache[origin] = None
    return robots_cache[origin]


def business_id(item):
    if INCLUDE_CONTACTS:
        return item.get("maps_url") or "|".join(
            item.get(key, "").casefold() for key in ("name", "address", "website")
        )
    return item["name"].casefold() + "|" + item["website"].casefold()


async def checked_crawl(item):
    identity = business_id(item)
    if INCLUDE_CONTACTS:
        email = next(safe_candidates(item.get("email", "")), None)
        if email:
            await save_email(email, item["name"], item.get("maps_url", ""), item["specialty"], identity)
    if item["website"]:
        try:
            async with site_sem:  # Waiting for a slot does not count towards the timeout.
                await asyncio.wait_for(crawl_business(item), timeout=SITE_TIMEOUT)
        except TimeoutError:
            # One unresponsive website must not stop the campaign; its Maps details are already saved.
            logging.warning("Website check timed out, skipping: %s", item["website"][:200])
    conn.execute("INSERT OR IGNORE INTO checked_business_categories(id,specialty) VALUES(?,?)", (identity,item["specialty"]))
    conn.commit()


async def crawl_business(item):
    website = item["website"]
    parsed = urlparse(website)
    host = (parsed.hostname or "").lower()
    if not host or parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
        return
    needs_phone = INCLUDE_CONTACTS and not contact_phone(item.get("phone"))
    site_key = website if INCLUDE_CONTACTS else host.removeprefix("www.")
    cache_key = (site_key, needs_phone)
    lock = domain_locks.setdefault(site_key, asyncio.Lock())
    async with lock:
        if cache_key not in website_contact_cache:
            website_contact_cache[cache_key] = await website_contacts(website, host, parsed, needs_phone)
        email, phone, source = website_contact_cache[cache_key]
        identity = business_id(item) if INCLUDE_CONTACTS else None
        if phone and identity:
            conn.execute("UPDATE business_contacts SET phone=? WHERE id=? AND phone=''", (phone, identity))
            conn.commit()
        if email:
            await save_email(email, item["name"], source, item["specialty"], identity)


async def website_contacts(website, host, parsed, needs_phone):
    if not await public_host(host):
        return None, "", website
    origin = f"{parsed.scheme}://{parsed.netloc}"
    http = website_client()
    robots = await robots_for(origin, http)
    paths = [website]
    contact_paths = ("/kontaktai", "/apie-mus", "/contact", "/contact-us", "/about") if COUNTRY == "lithuania" else ("/contact", "/contact-us", "/about", "/about-us")
    for page in contact_paths:
        paths.append(urljoin(origin, page))
    discovered = None
    phone = ""
    source = website
    for url in paths:
        if robots and not robots.can_fetch(USER_AGENT, url):
            continue
        try:
            response = await http.get(url)
            if response.status_code >= 400 or "html" not in response.headers.get("content-type", "").lower():
                continue
            page_host = (urlparse(str(response.url)).hostname or "").lower()
            if not await public_host(page_host):
                continue
            soup = BeautifulSoup(response.text[:1_000_000], "html.parser")
            for node in soup(["script", "style", "noscript", "svg"]):
                node.decompose()
            if needs_phone and not phone:
                phone = next((
                    number for link in soup.select('a[href^="tel:" i]')
                    if (number := contact_phone(link["href"]))
                ), "")
            if not discovered:
                discovered = next((
                    address for link in soup.select('a[href^="mailto:" i]')
                    for address in safe_candidates(link.get("href", ""))
                ), None)
                discovered = discovered or next(safe_candidates(soup.get_text(" ", strip=True)), None)
                if discovered:
                    source = str(response.url)
            if discovered and (phone or not needs_phone):
                break
        except Exception:
            continue
    return discovered, phone, source


async def save_email(email, name, source, specialty, identity=None):
    domain = email.rsplit("@", 1)[-1]
    if not await mx_exists(domain):
        return
    global pending_export_rows
    async with email_write_lock:
        if LEAD_LIMIT is not None and conn.execute("SELECT COUNT(*) FROM emails").fetchone()[0] >= LEAD_LIMIT:
            if not conn.execute("SELECT 1 FROM emails WHERE email=?", (email,)).fetchone():
                return
        email_cursor = conn.execute("INSERT OR IGNORE INTO emails(email,name,mx_ok,source) VALUES(?,?,1,?)", (email, name, source))
        category_cursor = conn.execute("INSERT OR IGNORE INTO email_categories(email,name,specialty) VALUES(?,?,?)", (email, name, specialty))
        associated = identity and conn.execute(
            "INSERT OR IGNORE INTO business_emails(id,email) VALUES(?,?)", (identity, email)
        ).rowcount
        if email_cursor.rowcount or category_cursor.rowcount or associated:
            conn.commit()
            if category_cursor.rowcount or associated:
                dirty_specialties.add(specialty)
            pending_export_rows += 1
            if pending_export_rows >= EXPORT_BATCH_SIZE:
                export_csv(sorted(dirty_specialties))
                dirty_specialties.clear()
                pending_export_rows = 0


def export_csv(changed_specialties=None, initialize_categories=False):
    return export_country(
        conn, OUT_DIR, None if initialize_categories else (changed_specialties or []),
        include_contacts=INCLUDE_CONTACTS, export_businesses=initialize_categories, skip_locked=True,
    )


def watchdog_ping():
    address = os.environ.get("NOTIFY_SOCKET")
    if address:
        if address.startswith("@"):
            address = "\0" + address[1:]
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.sendto(b"WATCHDOG=1", address)


async def maps_records(page, city, specialty):
    from urllib.parse import quote_plus

    place = city["query"] if isinstance(city, dict) else city
    location = f"/@{city['latitude']},{city['longitude']},13z" if isinstance(city, dict) else ""
    queries = [f"{specialty} in {place}, {PROFILE['country']}"]
    if INCLUDE_CONTACTS:
        queries.append(f"{specialty} {place}, {PROFILE['country']}")
    try:
        for query in queries:
            url = f"https://www.google.com/maps/search/{quote_plus(query)}{location}?hl=en&gl={PROFILE['gl']}"
            try:
                return await read_maps_listing(page, url, city["name"] if isinstance(city, dict) else city)
            except CityOnlyResult:
                continue
        logging.info("No business listings returned for %s | %s after both searches", place, specialty)
        return []
    except Exception as exc:
        logging.info("Maps query failed: %s / %s: %s", city, specialty, str(exc)[:180])
        return None


async def read_maps_listing(page, url, place):
    await page.goto(url, wait_until="domcontentloaded", timeout=25000)
    feed = page.locator('div[role="feed"]').first
    try:
        await feed.wait_for(state="visible", timeout=8000)
    except PlaywrightTimeoutError:
        return await without_feed(page, include_contacts=INCLUDE_CONTACTS, city=place if INCLUDE_CONTACTS else None)
    results = {}
    card_urls = {}
    for _ in range(SCROLL_ROUNDS + 1):
        state = await page.evaluate("window.APP_INITIALIZATION_STATE")
        for item in records_from_state(state, include_contacts=INCLUDE_CONTACTS):
            results.setdefault(business_id(item), item)
        if INCLUDE_CONTACTS and not results:
            links = await feed.locator('a[href*="/maps/place/"]').evaluate_all(
                "(links) => links.map(link => link.href)"
            )
            for link in links:
                if link.startswith("https://www.google.com/maps/place/"):
                    card_urls[link] = None
        if len(results) >= 90:
            break
        await feed.evaluate("el => el.scrollTop = el.scrollHeight")
        await page.wait_for_timeout(950)
    if INCLUDE_CONTACTS and not results:
        if not card_urls:
            raise RuntimeError("Maps feed did not expose any readable businesses")
        return await read_maps_cards(page, card_urls)
    return list(results.values())


async def read_maps_cards(page, links):
    """Read visible business detail cards when Maps' embedded results are missing."""
    businesses = []
    for link in links:
        await page.goto(link, wait_until="domcontentloaded", timeout=25000)
        await page.locator('div[role="main"] h1').first.wait_for(state="visible", timeout=8000)
        businesses.extend(await without_feed(page, include_contacts=True))
    return businesses


async def process_query(page, place, city, specialty, count_businesses, release_page=None):
    found = await maps_records(page, place, specialty)
    if found is None:
        logging.warning("Retrying incomplete Maps search: %s | %s", city, specialty)
        await asyncio.sleep(2)
        found = await maps_records(page, place, specialty)
    if release_page:
        await release_page()
    if found is None:
        delay = defer_query(conn, city, specialty, time.time())
        logging.warning("Deferred %s | %s for %ds", city, specialty, delay)
        watchdog_ping()
        return False

    pending_sites: set[asyncio.Task] = set()
    try:
        query_complete = True
        for item in found:
            if LEAD_LIMIT is not None and conn.execute("SELECT COUNT(*) FROM emails").fetchone()[0] >= LEAD_LIMIT:
                query_complete = False
                break
            item["specialty"] = specialty
            identity = business_id(item)
            if INCLUDE_CONTACTS:
                conn.execute("""
                    INSERT INTO business_contacts(id,name,website,address,phone,maps_url)
                    VALUES(?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET name=excluded.name, website=excluded.website,
                        address=excluded.address, phone=COALESCE(NULLIF(excluded.phone,''), business_contacts.phone)
                """, (identity, item["name"], item["website"], item.get("address", ""),
                      contact_phone(item.get("phone")), item.get("maps_url", "")))
                if item.get("categories"):
                    conn.execute("INSERT OR REPLACE INTO business_details(id,categories,rating,reviews) VALUES(?,?,?,?)",
                                 (identity, item["categories"], item.get("rating"), item.get("reviews")))
            if conn.execute("SELECT 1 FROM checked_business_categories WHERE id=? AND specialty=?", (identity, specialty)).fetchone():
                conn.commit()
                continue
            legacy_id = item["name"].casefold() + "|" + (item["website"] or item.get("address", "")).casefold()
            conn.execute("INSERT OR IGNORE INTO businesses(id,name,website,city) VALUES(?,?,?,?)", (legacy_id, item["name"], item["website"], city))
            conn.commit()
            pending_sites.add(asyncio.create_task(checked_crawl(item)))
            if len(pending_sites) >= max(8, options.site_concurrency * 3):
                done, pending_sites = await asyncio.wait(pending_sites, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
        if pending_sites:
            await asyncio.gather(*pending_sites)
            pending_sites.clear()
        if query_complete:
            conn.execute("INSERT OR REPLACE INTO queries(city,specialty,done) VALUES(?,?,1)", (city,specialty))
            conn.execute("DELETE FROM query_retries WHERE city=? AND specialty=?", (city,specialty))
            conn.commit()
        watchdog_ping()
        business_count = conn.execute(count_businesses).fetchone()[0]
        email_count = conn.execute("SELECT COUNT(*) FROM emails").fetchone()[0]
        logging.info("%s | %s | %d map businesses | %d DNS-checked emails", place["query"] if isinstance(place, dict) else city, specialty, business_count, email_count)
        return True
    finally:
        if pending_sites:
            await asyncio.gather(*pending_sites, return_exceptions=True)


def ready_queries(cities, specialties, workers, phase_ends):
    if workers > 1:
        counts = dict(conn.execute("SELECT specialty, COUNT(*) FROM queries WHERE done=1 GROUP BY specialty"))
        specialties = [term for term in specialties if counts.get(term, 0) < len(cities)]
    for place, specialty in scheduled_queries(cities, specialties, phase_ends, workers=workers):
        city = str(place["geoname_id"]) if isinstance(place, dict) else place
        done = conn.execute("SELECT done FROM queries WHERE city=? AND specialty=?", (city, specialty)).fetchone()
        if not (done and done[0]) and retry_ready(conn, city, specialty, time.time()):
            yield place, city, specialty

async def run():
    cities = CITIES
    specialties = SPECIALTIES
    count_businesses = "SELECT COUNT(*) FROM business_contacts" if INCLUDE_CONTACTS else "SELECT COUNT(*) FROM businesses"
    business_count = conn.execute(count_businesses).fetchone()[0]
    email_count = export_csv(initialize_categories=True)
    deadline = campaign_deadline(conn, PLAN["name"], PLAN["duration_days"]) if PLAN else None
    if deadline is not None and time.time() >= deadline:
        logging.info("Campaign deadline reached; saved contacts are ready")
        await http_transport.aclose()
        conn.close()
        return
    browser = BrowserManager(headless=True, locale=PROFILE["locale"], timezone_id=PROFILE["timezone"],
                             lightweight=COUNTRY == "ireland")
    running: set[asyncio.Task] = set()
    try:
        page = await asyncio.wait_for(browser.start(), timeout=90)
        pages = [page]
        page_count = options.maps_workers
        if options.max_queries is not None:
            page_count = max(1, min(page_count, options.max_queries))
        for _ in range(page_count - 1):
            pages.append(await browser.new_page())
        watchdog_ping()
        logging.info("START cities=%d specialties=%d businesses=%d emails=%d maps_workers=%d",
                     len(cities), len(specialties), business_count, email_count, len(pages))
        failed_streak = 0
        searched = 0
        selected_specialties = specialties[:SPECIALTY_LIMIT_COUNT] if SPECIALTY_LIMIT_COUNT is not None else specialties
        ready = ready_queries(cities, selected_specialties, len(pages), PLAN["phase_ends"] if PLAN else PROFILE.get("phase_ends"))
        free_pages = asyncio.Queue()
        for page in pages:
            free_pages.put_nowait(page)

        async def run_query(place, city, specialty):
            page = await free_pages.get()
            held = True

            async def release_page():
                nonlocal held
                if held:
                    held = False
                    # An idle Maps tab keeps drawing, so blank it before the website checks.
                    with suppress(Exception):
                        await page.goto("about:blank")
                    free_pages.put_nowait(page)

            try:
                return await process_query(page, place, city, specialty, count_businesses, release_page)
            finally:
                await release_page()

        while True:
            while len(running) < options.query_concurrency and not STOP.exists() and (deadline is None or time.time() < deadline):
                if options.max_queries is not None and searched >= options.max_queries:
                    break
                query = next(ready, None)
                if query is None:
                    break
                searched += 1
                running.add(asyncio.create_task(run_query(*query)))
            if not running:
                break
            done, pending = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
            running.intersection_update(pending)
            for task in done:
                failed_streak = 0 if task.result() else failed_streak + 1
            if failed_streak >= 4:
                raise RuntimeError("Four consecutive Maps failures; restart the browser and retry unfinished queries")
            business_count = conn.execute(count_businesses).fetchone()[0]
            email_count = conn.execute("SELECT COUNT(*) FROM emails").fetchone()[0]
            if (LEAD_LIMIT is not None and email_count >= LEAD_LIMIT) or business_count >= MAX_BUSINESSES or email_count >= MAX_EMAILS:
                logging.info("Requested lead limit reached; stopping after the test batch.")
                return
        if options.max_queries is not None and searched >= options.max_queries:
            return
        if STOP.exists() or deadline is not None and time.time() >= deadline:
            return
        if SPECIALTY_LIMIT_COUNT is None:
            completed = sum(
                conn.execute("SELECT COUNT(*) FROM queries WHERE done=1 AND specialty=?", (term,)).fetchone()[0]
                for term in selected_specialties
            )
            if completed < len(cities) * len(specialties):
                raise RuntimeError("Incomplete searches remain; restart to retry them")
            logging.info("All city/specialty searches complete")
        else:
            logging.info("Requested specialty test complete: %d specialties", len(selected_specialties))
    finally:
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)
        export_csv(sorted(dirty_specialties), initialize_categories=True)
        await http_transport.aclose()
        await browser.close()
        conn.close()


if __name__ == "__main__":
    def request_stop(signum, frame):
        STOP.touch()
    signal.signal(signal.SIGTERM, request_stop)
    if options.export_only:
        print(f"Exported {export_csv(initialize_categories=True)} contacts to {OUT_DIR}")
        conn.close()
        campaign_lock.close()
        raise SystemExit(0)
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print(f"Stopped. Leads saved to: {OUT}")
