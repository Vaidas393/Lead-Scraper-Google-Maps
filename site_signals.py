"""Facts about how a business website works, read from its public HTML. Useful for a relevant first email."""
from __future__ import annotations

import re

BOOKING = re.compile(
    r"treatwell|booksy\.|calendly\.com|fresha\.com|simplybook|setmore|acuityscheduling|squareup\.com/appointments|bookly|ameliabooking|"
    r"wp-content/plugins/(?:booking|amelia|bookly|easy-appointments|motopress-hotel)|manodaktaras|registruokis|e-?registratura|"
    r"eversports|mindbody|glofox|tablein|opentable|beds24|smoobu|cloudbeds|hotres|sirvoy|partnerly\.", re.I)
BOOKING_TEXT = re.compile(
    r"(?:registr|rezerv|užsak)\w* (?:vizit\w* )?(?:internetu|online)|(?:online|internetin\w+) (?:registracij|rezervacij)\w*|"
    r"book (?:online|now|an appointment)|online booking", re.I)
SHOP = re.compile(r"woocommerce|cdn\.shopify|prestashop|opencart|/cart\b|/krepselis|add[-_]to[-_]cart|į krepšelį", re.I)
BUILDERS = {"WordPress": r"wp-content|wp-includes", "Wix": r"static\.wixstatic|wix\.com", "Squarespace": r"squarespace", "Webflow": r"webflow",
            "Shopify": r"cdn\.shopify", "Weebly": r"weebly", "Joomla": r"/media/jui|joomla", "Hostinger/Zyro": r"zyro|hostinger-website|zyrosite",
            "Google Sites": r"sites\.google\.com"}
SOCIAL = re.compile(r"https?://(?:www\.)?((?:facebook|instagram|linkedin|tiktok|youtube)\.com/(?:profile\.php\?id=\d+|[\w./%@-]+))", re.I)
COPYRIGHT = re.compile(r"(?:©|&copy;|copyright)[^<\d]{0,40}((?:19|20)\d\d)(?:\s*[-–]\s*((?:19|20)\d\d))?", re.I)


def page_signals(markup, text):
    years = [int(last or first) for first, last in COPYRIGHT.findall(markup)]
    social = {}
    for link in SOCIAL.findall(markup):
        network = link.split(".")[0].lower()
        if not re.search(r"sharer|/share|/plugins|/tr\b|/embed|/watch|/p/|/reel|/intent|/2008/|profile\.php$|\.com/(?:tr|dialog)?/?$", link, re.I):
            social.setdefault(network, link.rstrip("/"))
    return {
        "booking": bool(BOOKING.search(markup) or BOOKING_TEXT.search(text)), "shop": bool(SHOP.search(markup)),
        "builder": next((name for name, pattern in BUILDERS.items() if re.search(pattern, markup, re.I)), ""),
        "mobile": bool(re.search(r"<meta[^>]+name=[\"']?viewport", markup, re.I)), "year": max(years, default=0), "social": social,
    }


def site_signals(pages):
    """Combine pages. Absent features mean 'not seen on the pages read', not proof that they do not exist."""
    found = [page["signals"] for page in pages if page.get("signals")]
    if not found:
        return {}
    social = {}
    for item in reversed(found):
        social |= item["social"]
    return {"booking": any(item["booking"] for item in found), "shop": any(item["shop"] for item in found),
            "builder": next((item["builder"] for item in found if item["builder"]), ""), "mobile": found[0]["mobile"],
            "year": max(item["year"] for item in found), "https": pages[0]["url"].startswith("https:"), "social": social}


def observations(signals, this_year):
    """Short Lithuanian notes on what the website lacks."""
    if not signals:
        return []
    notes = []
    if not signals["mobile"]:
        notes.append("puslapis nepritaikytas telefonui")
    if not signals["booking"]:
        notes.append("nerasta registracijos internetu")
    if 2000 < signals["year"] <= this_year - 3:
        notes.append(f"puslapio apačioje nurodyti {signals['year']} metai")
    if not signals["https"]:
        notes.append("puslapis be saugaus ryšio (https)")
    return notes
