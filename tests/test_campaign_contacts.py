import asyncio
import runpy
import shutil
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from campaign_contacts import lithuanian_phone
from campaign_storage import export_country, init_business_contacts
from tests.test_campaign_storage import read


@pytest.mark.parametrize("value", ["(0-675) 99093", "8 675 99093", "+370 675 99093", "00370 675 99093"])
def test_lithuanian_dialing_formats(value):
    assert lithuanian_phone(value) == "+37067599093"


def test_invalid_and_foreign_numbers_are_not_promoted():
    assert not lithuanian_phone("+44 7890 123456")
    assert not lithuanian_phone("8 675 990938")


@pytest.mark.asyncio
async def test_lithuania_campaign_exports_contacts_for_both_kinds_of_listing(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("fast_leads.py", "cities.json", "specialties.json"):
        shutil.copy2(root / name, repo / name)
    monkeypatch.setattr(sys, "argv", ["fast_leads.py", "--overnight", "--max-queries", "1"])
    state = runpy.run_path(str(repo / "fast_leads.py"), run_name="campaign_test")["run"].__globals__

    listing = [None] * 179
    listing[10] = "0x12:0x34"
    listing[11] = "Without a site"
    listing[18] = "Business address"
    listing[178] = [["(0-675) 99093"]]
    listing[13] = ["Psychologist", "Child psychologist"]
    listing[4] = [None, None, 4.7, 31]
    with_site = listing.copy()
    with_site[7] = ["https://business.test"]
    with_site[10] = "0x12:0x35"
    with_site[11] = "With a site"
    with_site[178] = None

    async def maps(*args):
        return state["records_from_state"]([listing, with_site], include_contacts=True)

    async def site(*args):
        return "contact@business.test", "+37061234567", "https://business.test/kontaktai"

    async def valid_domain(*args):
        return True

    class Browser:
        def __init__(self, **kwargs):
            pass

        async def start(self):
            return object()

        async def close(self):
            pass

    state.update(CITIES=["Vilnius"], SPECIALTIES=["kirpykla"], BrowserManager=Browser,
                 maps_records=maps, website_contacts=site, mx_exists=valid_domain)
    try:
        await state["run"]()
    finally:
        state["campaign_lock"].close()

    out = tmp_path / "leads" / "lithuania"
    details = sqlite3.connect(repo / "results" / "leads.sqlite3").execute(
        "SELECT categories, rating, reviews FROM business_details").fetchall()
    assert set(details) == {("Psychologist; Child psychologist", 4.7, 31)}
    businesses = {row[0]: row for row in read(out / "all_businesses.csv")[1:]}
    assert businesses["Without a site"][1:5] == ["", "+37067599093", "Nenurodyta Google Maps", ""]
    assert businesses["With a site"][1:5] == ["contact@business.test", "+37061234567", "Nurodyta", "https://business.test"]
    assert businesses["Without a site"][-1] == "https://www.google.com/maps?cid=52"
    assert read(out / "all_leads.csv")[1:] == [businesses["With a site"]]
    assert read(out / "categories" / "kirpykla.csv")[1:] == [businesses["With a site"]]


def test_upgrade_preserves_existing_emails_and_refreshes_completed_queries_once(tmp_path):
    with sqlite3.connect(":memory:") as conn:
        conn.executescript("""
            CREATE TABLE queries (done INTEGER);
            INSERT INTO queries VALUES (1);
            CREATE TABLE checked_business_categories (id TEXT);
            INSERT INTO checked_business_categories VALUES ('old');
            CREATE TABLE query_retries (attempts INTEGER);
            CREATE TABLE emails (name TEXT, email TEXT);
            INSERT INTO emails VALUES ('Legacy business', 'old@business.test');
            CREATE TABLE email_categories (name TEXT, email TEXT, specialty TEXT);
        """)
        init_business_contacts(conn, refresh=False)
        assert conn.execute("SELECT done FROM queries").fetchone() == (1,)
        init_business_contacts(conn, refresh=True)
        assert conn.execute("SELECT done FROM queries").fetchone() == (0,)
        assert not conn.execute("SELECT * FROM checked_business_categories").fetchall()
        export_country(conn, tmp_path, include_contacts=True)
        assert read(tmp_path / "all_leads.csv")[1] == ["Legacy business", "old@business.test", "", "", "", "", ""]
        conn.execute("UPDATE queries SET done = 1")
        init_business_contacts(conn, refresh=True)
        assert conn.execute("SELECT done FROM queries").fetchone() == (1,)


def test_describe_limits_campaign_to_named_specialty():
    import json
    import subprocess

    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "fast_leads.py", "--only-specialty", "psichologas", "--describe"],
        cwd=root, capture_output=True, text=True, check=True,
    )
    plan = json.loads(result.stdout)
    assert plan["specialties"] == 1
    assert plan["queries"] == plan["places"]


@pytest.mark.asyncio
async def test_parallel_campaign_runs_distinct_specialties_with_shared_progress(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("fast_leads.py", "cities.json", "specialties.json"):
        shutil.copy2(root / name, repo / name)
    monkeypatch.setattr(sys, "argv", ["fast_leads.py", "--overnight", "--maps-workers", "2", "--max-queries", "2"])
    state = runpy.run_path(str(repo / "fast_leads.py"), run_name="campaign_test")["run"].__globals__
    entered = []
    both_searching = asyncio.Event()

    class Browser:
        def __init__(self, **kwargs):
            pass

        async def start(self):
            return "first page"

        async def new_page(self):
            return "second page"

        async def close(self):
            pass

    async def maps(page, place, specialty):
        entered.append((page, place, specialty))
        if len(entered) == 2:
            both_searching.set()
        await asyncio.wait_for(both_searching.wait(), timeout=1)
        return [{"name": "Shared business", "website": "", "phone": "+37061234567"}]

    state.update(CITIES=["Vilnius", "Kaunas"], SPECIALTIES=["kirpykla", "barber"],
                 BrowserManager=Browser, maps_records=maps)
    try:
        await state["run"]()
    finally:
        state["campaign_lock"].close()

    assert entered == [("first page", "Vilnius", "kirpykla"), ("second page", "Vilnius", "barber")]
    database = repo / "results" / "leads.sqlite3"
    with sqlite3.connect(database) as check:
        assert check.execute("SELECT COUNT(*) FROM queries WHERE done=1").fetchone() == (2,)
        assert check.execute("SELECT COUNT(*) FROM business_contacts").fetchone() == (1,)
        assert check.execute("SELECT COUNT(*) FROM checked_business_categories").fetchone() == (2,)


@pytest.mark.asyncio
async def test_page_starts_the_next_search_while_websites_are_checked(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("fast_leads.py", "cities.json", "specialties.json"):
        shutil.copy2(root / name, repo / name)
    monkeypatch.setattr(sys, "argv", ["fast_leads.py", "--overnight", "--maps-workers", "1", "--query-concurrency", "2"])
    state = runpy.run_path(str(repo / "fast_leads.py"), run_name="campaign_test")["run"].__globals__
    page = SimpleNamespace(goto=AsyncMock())
    second_search = asyncio.Event()
    active = 0

    class Browser:
        def __init__(self, **kwargs):
            pass

        async def start(self):
            return page

        async def close(self):
            pass

    async def maps(used, place, specialty):
        nonlocal active
        assert used is page and active == 0
        active += 1
        await asyncio.sleep(0)
        active -= 1
        if specialty == "barber":
            second_search.set()
        return [{"name": specialty, "website": f"https://{specialty}.test"}]

    async def crawl(item):
        await asyncio.wait_for(second_search.wait(), timeout=1)

    state.update(CITIES=["Vilnius"], SPECIALTIES=["kirpykla", "barber", "spa"], BrowserManager=Browser,
                 maps_records=maps, crawl_business=crawl)
    try:
        await state["run"]()
    finally:
        state["campaign_lock"].close()
    assert page.goto.await_count == 3
    with sqlite3.connect(repo / "results" / "leads.sqlite3") as check:
        assert check.execute("SELECT COUNT(*) FROM queries WHERE done=1").fetchone() == (3,)


@pytest.mark.parametrize(("args", "expected"), [
    (["--country", "lithuania", "--overnight"], 8),
    (["--country", "lithuania", "--overnight", "--maps-workers", "4"], 4),
    (["--country", "lithuania"], 1),
    (["--country", "lithuania", "--overnight", "--maps-workers", "16"], 16),
    (["--country", "scotland", "--overnight"], 1),
    (["--country", "ireland", "--overnight"], 4),
])
def test_describe_reports_default_and_overridden_parallel_searches(args, expected):
    import json
    import subprocess

    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "fast_leads.py", *args, "--describe"],
        cwd=root, capture_output=True, text=True, check=True,
    )
    assert json.loads(result.stdout)["maps_workers"] == expected


@pytest.mark.asyncio
async def test_maps_search_retries_when_google_returns_the_city(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("fast_leads.py", "cities.json", "specialties.json"):
        shutil.copy2(root / name, repo / name)
    monkeypatch.setattr(sys, "argv", ["fast_leads.py"])
    state = runpy.run_path(str(repo / "fast_leads.py"), run_name="campaign_test")["run"].__globals__
    urls = []

    async def read_listing(page, url, city):
        urls.append(url)
        if len(urls) == 1:
            raise state["CityOnlyResult"](city)
        return [{"name": "Business"}]

    state["read_maps_listing"] = read_listing
    try:
        assert await state["maps_records"](object(), "Seda", "bakery") == [{"name": "Business"}]
        assert "bakery+in+Seda" in urls[0]
        assert "bakery+Seda" in urls[1]
    finally:
        await state["http_transport"].aclose()
        state["conn"].close()
        state["campaign_lock"].close()


@pytest.mark.asyncio
async def test_maps_uses_visible_cards_when_embedded_results_are_missing(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("fast_leads.py", "cities.json", "specialties.json"):
        shutil.copy2(root / name, repo / name)
    monkeypatch.setattr(sys, "argv", ["fast_leads.py"])
    state = runpy.run_path(str(repo / "fast_leads.py"), run_name="campaign_test")["run"].__globals__

    listing = "https://www.google.com/maps/place/Business"
    links = SimpleNamespace(evaluate_all=AsyncMock(return_value=[listing, listing]))
    feed = SimpleNamespace(wait_for=AsyncMock(), evaluate=AsyncMock(), locator=Mock(return_value=links))
    page = SimpleNamespace(goto=AsyncMock(), evaluate=AsyncMock(return_value=[]),
                           wait_for_timeout=AsyncMock(), locator=Mock(return_value=SimpleNamespace(first=feed)))
    card = {"name": "Business"}
    state["without_feed"] = AsyncMock(return_value=[card])
    try:
        assert await state["read_maps_listing"](page, "https://www.google.com/maps/search/test", "Seda") == [card]
        assert [call.args[0] for call in page.goto.await_args_list] == [
            "https://www.google.com/maps/search/test", listing
        ]
    finally:
        await state["http_transport"].aclose()
        state["conn"].close()
        state["campaign_lock"].close()


@pytest.mark.asyncio
async def test_slow_website_is_skipped_without_failing_the_query(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("fast_leads.py", "cities.json", "specialties.json"):
        shutil.copy2(root / name, repo / name)
    monkeypatch.setattr(sys, "argv", ["fast_leads.py", "--overnight"])
    state = runpy.run_path(str(repo / "fast_leads.py"), run_name="campaign_test")["run"].__globals__

    async def hang(*args):
        await asyncio.sleep(60)

    state["SITE_TIMEOUT"] = 0.05
    state["website_contacts"] = hang
    state["maps_records"] = AsyncMock(return_value=[{
        "name": "Slow", "website": "https://slow.test", "address": "Street", "phone": "+37061234567", "maps_url": "",
    }])
    conn = state["conn"]
    try:
        assert await state["process_query"](None, "Vilnius", "Vilnius", "barber", "SELECT COUNT(*) FROM business_contacts")
        assert conn.execute("SELECT name, phone FROM business_contacts").fetchall() == [("Slow", "+37061234567")]
        assert conn.execute("SELECT done FROM queries").fetchall() == [(1,)]
        assert conn.execute("SELECT COUNT(*) FROM checked_business_categories").fetchone() == (1,)
    finally:
        await state["http_transport"].aclose()
        conn.close()
        state["campaign_lock"].close()


@pytest.mark.asyncio
async def test_websites_keep_their_own_cookies_and_do_not_share_them(tmp_path, monkeypatch):
    import httpx

    root = Path(__file__).resolve().parents[1]
    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("fast_leads.py", "cities.json", "specialties.json"):
        shutil.copy2(root / name, repo / name)
    monkeypatch.setattr(sys, "argv", ["fast_leads.py"])
    state = runpy.run_path(str(repo / "fast_leads.py"), run_name="campaign_test")["run"].__globals__
    clients = []

    def site(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        # A cookie wall: the page opens only after the redirect cookie comes back.
        if "seen=1" not in request.headers.get("cookie", ""):
            return httpx.Response(302, headers={"set-cookie": "seen=1; Path=/", "location": str(request.url)})
        return httpx.Response(200, html=f"<p>info@{request.url.host}</p>")

    real_client = state["website_client"]

    def tracked_client():
        clients.append(real_client())
        return clients[-1]

    async def public(host):
        return True

    await state["http_transport"].aclose()
    state.update(http_transport=httpx.MockTransport(site), website_client=tracked_client, public_host=public)
    try:
        for host in ("one.ie", "two.ie"):
            url = f"https://{host}/"
            found = await state["website_contacts"](url, host, state["urlparse"](url), False)
            assert found == (f"info@{host}", "", url)
        assert [{cookie.domain for cookie in client.cookies.jar} for client in clients] == [{"one.ie"}, {"two.ie"}]
    finally:
        state["conn"].close()
        state["campaign_lock"].close()


@pytest.mark.parametrize(("value", "expected"), [
    ("(01) 234 5678", "+35312345678"),
    ("+353 87 123 4567", "+353871234567"),
    ("tel:00353214123456", "+353214123456"),
    ("+353 (0)91 123 456", "+35391123456"),
    ("1800 123 456", "1800123456"),
    ("+44 28 9012 3456", ""),
    ("+370 612 34567", ""),
    (None, ""),
])
def test_irish_phone(value, expected):
    from campaign_contacts import irish_phone

    assert irish_phone(value) == expected
