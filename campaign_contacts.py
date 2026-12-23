import re
from urllib.parse import urlsplit

# Social profiles are often entered in the Maps website field.
SOCIAL_HOSTS = ("facebook.com", "fb.com", "instagram.com", "linkedin.com", "tiktok.com", "youtube.com", "linktr.ee")
LT_PHONE = re.compile(r"(?<!\d)(?:\+370|00370|[08])(?:[\s().-]*\d){8}(?![\s().-]*\d)")


def lithuanian_phone(value):
    """Return a Lithuanian public contact number in international format."""
    match = LT_PHONE.search(value or "")
    if match:
        digits = re.sub(r"\D", "", match.group())
        return "+370" + digits[-8:]
    return ""


IE_PHONE = re.compile(
    r"(?<![\d+])(?:(?:\+353|00353)[\s().-]*(?:0[\s().-]*)?|0)([1-9](?:[\s().-]*\d){6,8})(?![\s().-]*\d)"
)
IE_SERVICE_PHONE = re.compile(r"(?<![\d+])(1[58]\d0(?:[\s().-]*\d){6})(?![\s().-]*\d)")


def irish_phone(value):
    """Return an Irish public contact number, international where dialable."""
    match = IE_PHONE.search(value or "")
    if match:
        return "+353" + re.sub(r"\D", "", match[1])
    match = IE_SERVICE_PHONE.search(value or "")
    return re.sub(r"\D", "", match[1]) if match else ""


def website_status(website):
    if not website:
        return "Nenurodyta Google Maps"
    host = (urlsplit(website).hostname or "").lower()
    if any(host == domain or host.endswith("." + domain) for domain in SOCIAL_HOSTS):
        return "Tik socialinis profilis nurodytas"
    return "Nurodyta"



def maps_contact_url(value):
    """Use Maps' stable business identifier when it is available."""
    match = re.search(r"0x[0-9a-f]+:0x([0-9a-f]+)", str(value), re.IGNORECASE)
    return f"https://www.google.com/maps?cid={int(match[1], 16)}" if match else ""
