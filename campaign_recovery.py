"""Distinguish single-place responses from actual search failures."""
from urllib.parse import unquote_plus

from campaign_contacts import maps_contact_url
from scraper.extract import extract_detail


class CityOnlyResult(RuntimeError):
    """The search opened the requested city instead of listing businesses."""


def address_from_place_url(url, name):
    """Read the address Maps puts after the business name in a place URL."""
    label = unquote_plus(url.partition('/maps/place/')[2].split('/', 1)[0])
    prefix = name + ', '
    return label[len(prefix):].strip() if label.casefold().startswith(prefix.casefold()) else ''


async def without_feed(page, *, include_contacts=False, city=None):
    text = (await page.locator('body').inner_text(timeout=5000)).lower()
    if '/sorry/' in page.url or any(s in text for s in ('unusual traffic', 'verify you are human', 'before you continue to google')):
        raise RuntimeError('Maps access/consent page; query remains pending')
    heading = page.locator('div[role="main"] h1')
    contact = page.locator('button[data-item-id="address"], button[data-item-id^="phone"], a[data-item-id="authority"]')
    if await heading.count() and await contact.count():
        detail = await extract_detail(page)
        if not detail.get('name'):
            raise RuntimeError('Single place did not expose a name')
        website = detail.get('websiteUrl') or ''
        if include_contacts:
            return [{
                'name': detail['name'],
                'website': website if website.startswith(('https://', 'http://')) else '',
                'address': detail.get('address') or '',
                'phone': detail.get('phone') or '',
                'email': detail.get('email') or '',
                'maps_url': maps_contact_url(page.url),
            }]
        if website.startswith(('https://', 'http://')):
            return [{'name': detail['name'], 'website': website, 'address': detail.get('address') or ''}]
        return []  # Valid listing without a public website to crawl.
    if city and '/maps/place/' in page.url and await heading.count():
        headings = await heading.all_inner_texts()
        if 'quick facts' in text or any(
            heading.strip().casefold() == city.strip().casefold() for heading in headings
        ):
            raise CityOnlyResult(city)
        panels = await page.locator('div[role="main"]:has(h1)').all_inner_texts()
        if any('municipality' in panel.lower() and 'directions' in panel.lower() for panel in panels):
            raise CityOnlyResult(city)
    if include_contacts and '/maps/place/' in page.url and await heading.count():
        # Maps can open one business without any contact buttons. Towns do not
        # offer "Suggest an edit on <name>", so they never match here.
        for name in await heading.all_inner_texts():
            name = name.strip()
            if name and f'suggest an edit on {name.lower()}' in text:
                return [{'name': name, 'website': '', 'address': address_from_place_url(page.url, name),
                         'phone': '', 'email': '', 'maps_url': maps_contact_url(page.url)}]
    if "google maps can't find" in text or 'no results found' in text:
        return []
    raise RuntimeError('Unrecognized Maps response: ' + text[:250])


def init_retries(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS query_retries(city TEXT,specialty TEXT,attempts INTEGER,next_retry REAL,PRIMARY KEY(city,specialty))')
    conn.commit()


def defer_query(conn, city, specialty, now):
    row=conn.execute('SELECT attempts FROM query_retries WHERE city=? AND specialty=?',(city,specialty)).fetchone()
    attempts=(row[0] if row else 0)+1
    delay=min(86400, 900 * 2**min(attempts-1,7))
    conn.execute('INSERT OR REPLACE INTO query_retries VALUES(?,?,?,?)',(city,specialty,attempts,now+delay))
    conn.commit()
    return delay


def retry_ready(conn, city, specialty, now):
    row=conn.execute('SELECT next_retry FROM query_retries WHERE city=? AND specialty=?',(city,specialty)).fetchone()
    return row is None or row[0]<=now
