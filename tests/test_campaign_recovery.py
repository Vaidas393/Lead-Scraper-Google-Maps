import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
import campaign_recovery as recovery

class Locator:
    def __init__(self, text='', count=0): self.text,self.n=text,count
    async def inner_text(self, **kwargs): return self.text
    async def count(self): return self.n
class Page:
    url='https://www.google.com/maps/search/example'
    def __init__(self,text,detail=False): self.text,self.detail=text,detail
    def locator(self,selector): return Locator(self.text, int(self.detail))

@pytest.mark.asyncio
async def test_single_place_with_and_without_website(monkeypatch):
    detail={'name':'Business','websiteUrl':'https://business.test','address':'Address'}
    async def extract(page): return detail
    monkeypatch.setattr(recovery,'extract_detail',extract)
    assert (await recovery.without_feed(Page('Overview',True)))[0]['website']=='https://business.test'
    detail['websiteUrl']=None
    assert await recovery.without_feed(Page('Overview',True))==[]

@pytest.mark.asyncio
async def test_empty_and_blocked_are_not_confused():
    assert await recovery.without_feed(Page("Google Maps can't find this place"))==[]
    for text in ['unusual traffic','Unknown page','before you continue to Google']:
        with pytest.raises(RuntimeError): await recovery.without_feed(Page(text))

def test_retry_deferral_survives_restart_and_does_not_block_other_queries(tmp_path):
    path=tmp_path/'state.db'
    conn=sqlite3.connect(path); recovery.init_retries(conn)
    assert recovery.defer_query(conn,'city','failed',100)==900
    conn.close(); conn=sqlite3.connect(path)
    assert not recovery.retry_ready(conn,'city','failed',101)
    assert recovery.retry_ready(conn,'city','other',101)
    assert recovery.retry_ready(conn,'city','failed',1000)
    assert recovery.defer_query(conn,'city','failed',1000)==1800
    conn.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("heading", "body", "city"), [
    ("Seda", "Seda with Quick facts", "Seda"),
    ("Drulenai", "Drulenai in Kupiskis District Municipality with Directions", "Kupiskis"),
])
async def test_city_card_does_not_count_as_a_business_result(heading, body, city):
    locators = {
        'body': SimpleNamespace(inner_text=AsyncMock(return_value=body)),
        'div[role="main"] h1': SimpleNamespace(
            count=AsyncMock(return_value=1), all_inner_texts=AsyncMock(return_value=[heading])
        ),
        'div[role="main"]:has(h1)': SimpleNamespace(all_inner_texts=AsyncMock(return_value=[body])),
    }
    default = SimpleNamespace(count=AsyncMock(return_value=0))
    page = SimpleNamespace(url="https://www.google.com/maps/place/Seda/",
                           locator=lambda selector: locators.get(selector, default))
    with pytest.raises(recovery.CityOnlyResult):
        await recovery.without_feed(page, include_contacts=True, city=city)


def place_page(url, heading, body):
    locators = {
        'body': SimpleNamespace(inner_text=AsyncMock(return_value=body)),
        'div[role="main"] h1': SimpleNamespace(
            count=AsyncMock(return_value=1), all_inner_texts=AsyncMock(return_value=[heading])
        ),
        'div[role="main"]:has(h1)': SimpleNamespace(all_inner_texts=AsyncMock(return_value=[body])),
    }
    default = SimpleNamespace(count=AsyncMock(return_value=0))
    return SimpleNamespace(url=url, locator=lambda selector: locators.get(selector, default))


@pytest.mark.asyncio
async def test_single_business_without_contact_buttons_is_kept():
    page = place_page(
        "https://www.google.com/maps/place/Naas+Dental+Clinic,+Dublin+Rd,+Naas+East,+Naas,+Co.+Kildare/@53.2,-6.6,13z/data=!1s0x12:0x34",
        "Naas Dental Clinic", "Naas Dental Clinic Building Directions Suggest an edit on Naas Dental Clinic",
    )
    assert await recovery.without_feed(page, include_contacts=True, city="Naas") == [{
        "name": "Naas Dental Clinic", "website": "", "address": "Dublin Rd, Naas East, Naas, Co. Kildare",
        "phone": "", "email": "", "maps_url": "https://www.google.com/maps?cid=52",
    }]


@pytest.mark.asyncio
async def test_neighbouring_town_card_is_not_saved_as_a_business():
    page = place_page("https://www.google.com/maps/place/Kinsaley,+Co.+Dublin/@53.4,-6.2,13z",
                      "Kinsaley", "Kinsaley Co. Dublin Directions Save Nearby Share Photos")
    with pytest.raises(RuntimeError):
        await recovery.without_feed(page, include_contacts=True, city="Kinsealy-Drinan")
