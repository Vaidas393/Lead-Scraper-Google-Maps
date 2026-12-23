from pathlib import Path
import hashlib,json,subprocess,sys
ROOT=Path(__file__).resolve().parents[1]

def describe(country, *args):
    result=subprocess.run([sys.executable,str(ROOT/'fast_leads.py'),'--country',country,*args,'--describe'],capture_output=True,text=True,check=True)
    return json.loads(result.stdout)

def test_country_storage_isolation():
    lt,sc=describe('lithuania'),describe('scotland')
    assert lt['places']==103 and lt['specialties']==238
    assert lt['output']!=sc['output'] and lt['results']!=sc['results']
    assert sc['specialties']==238

def test_scotland_coverage_and_unique_ids():
    profile=json.loads((ROOT/'campaigns/scotland.json').read_text(encoding='utf8'))
    places=profile['cities']
    assert len(places)>6000
    assert len({p['geoname_id'] for p in places})==len(places)
    assert {'Glasgow','Edinburgh','Aberdeen','Dundee','Inverness','Stirling','Perth','Dunfermline'} <= {p['name'] for p in places}
    assert all(54.5<p['latitude']<61 and -9<p['longitude']<0 for p in places)


def test_ireland_profile_covers_the_country_largest_places_first():
    profile = json.loads((ROOT/'campaigns/ireland.json').read_text(encoding='utf8'))
    places = profile['cities']
    assert len({p['geoname_id'] for p in places}) == len(places)
    assert {'Dublin', 'Cork', 'Limerick', 'Galway', 'Waterford'} <= {p['name'] for p in places[:300]}
    assert all(51 < p['latitude'] < 55.6 and -11 < p['longitude'] < -5.9 for p in places)
    assert profile['phase_ends'][-1] == len(places)
    assert describe('ireland')['places'] == len(places)
    assert describe('ireland', '--max-places', '996')['places'] == 996


def test_place_limit_schedules_every_pair_once():
    from campaign_schedule import scheduled_queries

    profile = json.loads((ROOT/'campaigns/ireland.json').read_text(encoding='utf8'))
    ids = [p['geoname_id'] for p in profile['cities'][:996]]
    pairs = list(scheduled_queries(ids, list(range(238)), profile['phase_ends'], workers=4))
    assert len(pairs) == len(set(pairs)) == 996 * 238
    assert {city for city, _ in pairs[:300 * 238]} == set(ids[:300])
