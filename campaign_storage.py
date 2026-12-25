"""Country CSV exports and a process lock released by the OS after a crash."""
import csv
import logging
import os
import re
import unicodedata
from pathlib import Path

from campaign_contacts import website_status


class CampaignLock:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open('a+b')
        self.handle.seek(0)
        if os.fstat(self.handle.fileno()).st_size == 0:
            self.handle.write(b'0')
            self.handle.flush()
        self.handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.handle.close()
            raise RuntimeError(f'Campaign already running: {self.path}') from None

    def close(self):
        if not self.handle.closed:
            self.handle.close()


def atomic_csv(path, rows, headers=('Pavadinimas', 'El. pa\u0161tas')):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.csv.tmp')
    with tmp.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        writer.writerows(rows)
        handle.flush()
        os.fsync(handle.fileno())
    tmp.replace(path)


BUSINESS_HEADERS = (
    "Pavadinimas", "El. pa\u0161tas", "Telefonas", "Svetain\u0117s b\u016bkl\u0117",
    "Svetain\u0117 arba profilis", "Adresas", "Google Maps",
)


def init_business_contacts(conn, *, refresh):
    """Preserve saved emails and recheck older Lithuanian searches once."""
    with conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS business_contacts (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, website TEXT NOT NULL,
            address TEXT NOT NULL, phone TEXT NOT NULL, maps_url TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS business_emails (
            id TEXT NOT NULL, email TEXT NOT NULL, PRIMARY KEY (id, email)
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS business_details (
            id TEXT PRIMARY KEY, categories TEXT NOT NULL, rating REAL, reviews INTEGER
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS business_emails_email ON business_emails(email)")
        if refresh and conn.execute("PRAGMA user_version").fetchone()[0] == 0:
            conn.execute("UPDATE queries SET done = 0")
            conn.execute("DELETE FROM checked_business_categories")
            conn.execute("DELETE FROM query_retries")
            conn.execute("PRAGMA user_version = 1")


def business_columns(website, phone, address, maps_url):
    return phone, website_status(website), website, address, maps_url


def with_business_columns(conn, rows):
    """Keep email rows unique and attach details only for an unambiguous match."""
    for name, email in rows:
        matches = conn.execute("""
            SELECT website, phone, address, maps_url
            FROM business_contacts JOIN business_emails USING (id)
            WHERE email = ? LIMIT 2
        """, (email,)).fetchall()
        details = business_columns(*matches[0]) if len(matches) == 1 else ("", "", "", "", "")
        yield name, email, *details


def all_business_rows(conn):
    for name, email, website, phone, address, maps_url in conn.execute("""
        SELECT name, COALESCE(group_concat(email, '; '), ''), website, phone, address, maps_url
        FROM business_contacts LEFT JOIN business_emails USING (id)
        GROUP BY id ORDER BY name COLLATE NOCASE, id
    """):
        yield name, email, *business_columns(website, phone, address, maps_url)


def export_country(conn, directory, specialties=None, *, include_contacts=False, export_businesses=True, skip_locked=False):
    def write(path, rows, headers):
        try:
            atomic_csv(path, rows, headers)
        except PermissionError as exc:
            if not skip_locked or getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            logging.getLogger(__name__).warning("Could not replace %s; saved SQLite data will be exported again", path)

    directory = Path(directory)
    rows = conn.execute('SELECT name,email FROM emails ORDER BY name COLLATE NOCASE,email').fetchall()
    headers = BUSINESS_HEADERS if include_contacts else BUSINESS_HEADERS[:2]
    lead_rows = with_business_columns(conn, rows) if include_contacts else rows
    write(directory / 'all_leads.csv', lead_rows, headers)
    if include_contacts and export_businesses:
        write(directory / 'all_businesses.csv', all_business_rows(conn), headers)
    if specialties is None:
        specialties = [r[0] for r in conn.execute('SELECT DISTINCT specialty FROM email_categories')]
    for specialty in specialties:
        slug = re.sub(r'[^a-z0-9]+', '-', unicodedata.normalize('NFKD', specialty.casefold()).encode('ascii', 'ignore').decode()).strip('-') or 'specialybe'
        group = conn.execute('SELECT name,email FROM email_categories WHERE specialty=? ORDER BY name COLLATE NOCASE,email', (specialty,)).fetchall()
        if include_contacts:
            group = with_business_columns(conn, group)
        write(directory / 'categories' / f'{slug}.csv', group, headers)
    return len(rows)

