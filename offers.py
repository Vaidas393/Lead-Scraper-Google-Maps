"""What Partnerly could usefully offer a business, judged by its type. Free rules, Lithuanian texts."""
from __future__ import annotations

import re

from people_rules import fold

# The first matching kind wins. Patterns see Google categories (English) or Lithuanian names and search terms without diacritics.
KINDS = (
    ("none", r"\b(?:bank|atm|municipal|government|state |public (?:library|school|health)|city hall|embassy|police|court|fire station|post office|"
             r"parcel|courier|library|church|cathedral|cemetery|hospital|supermarket|grocery|pharmacy|bus stop|parking|gas station|museum|"
             r"kindergarten|preschool|primary school|high school|secondary school|general education|gymnasium school|university|college|"
             r"non-profit|association|foundation|wholesal\w*|manufacturer|factory|corporate office|holding|shopping mall|savivaldyb\w*|"
             r"seniunij\w*|bibliotek\w*|gimnazij\w*|progimnazij\w*|ligonin\w*|vaistin\w*|muziejus|parapij\w*|bankas|bankomat\w*|degalin\w*|"
             r"lopselis|darzelis|paštas|pastas|pastomat\w*)\b"),
    ("stays", r"\b(?:hotel|motel|hostel|guest ?house|lodg\w+|cottage|holiday (?:home|apartment|park)|vacation|bed & breakfast|b&b|campground|"
              r"camping|cabin|villa|farmstay|homestay|resort|inn|apartments?|viesbutis|sodyb\w*|stovyklaviet\w*|kempingas|svečių|sveciu|"
              r"apartament\w*|nakvyn\w*|poilsiaviet\w*)\b"),
    ("calendar", r"hair ?dress|hair|barber|beaut|nail|manicur|pedicur|eyelash|lash|brow|make-?up|waxing|sugaring|\bspa\b|massage|tattoo|pierc|cosmet|"
                 r"skin care|facial|tanning|aesthetic|dent|orthodont|doctor|clinic|medical|physio|physical therap|osteopath|chiroprac|psycho|"
                 r"therap|counsel|nutrition|dieti|podiat|dermatolog|gynecolog|personal train|coach|veterinar|groom|dog train|photograph|videograph|"
                 r"driving instruct|tutor|private teacher|music teacher|stylist|kirpykl|plauk|grozi|nagu|manikiur|pedikiur|blakstien|antaki|makiaz|"
                 r"vizazist|depiliac|soliarium|masaz|tatuiruo|auskaru|kosmetolog|odos klinik|odontolog|ortodont|dantu|klinik|kineziterap|fizioterap|"
                 r"reabilitac|osteopat|chiroprakt|psicholog|psichoterap|terapeut|dietolog|mitybos|podolog|pedu|treneris|trenere|asmeninis trener|"
                 r"veterinar|gyvunu kirp|fotograf|videograf|korepetitor|instruktor|sunu dresur"),
    ("classes", r"\bgym\b|fitness|yoga|pilates|dance|music school|art (?:school|studio|cent)|pottery|ceramic|language school|driving school|swim|martial|"
                r"boxing|crossfit|tennis|riding|equestrian|horse|children'?s? (?:club|cent)|after school|learning cent|education cent|sports? (?:club|school|complex)|"
                r"sporto klub|jogos|sokiu|muzikos mokykl|kalbu mokykl|vairavimo mokykl|dailes|keramik|meno studij|bureli|zirgyn|jojimo|rankdarb|stovykl|treniruo"),
    ("rental", r"rental|\brent|event venue|wedding venue|banquet|conference cent|party (?:venue|equipment)|bounce|photo booth|costume|boat|canoe|kayak|"
               r"nuoma|renginiu viet|vakareliu sal|konferenciju|fotobudel|baidar|pokyliu"),
    ("food", r"restaurant|cafe|café|coffee|\bbar\b|\bpub\b|pizz|bistro|cater|kebab|sushi|steak|diner|ice cream|restoran|kavin|baras|maitinim|ledain|uzeig|valgykl"),
    ("carservice", r"auto (?:repair|body|electric|glass|detail|tun)|car (?:repair|wash|detail|service|inspection)|mechanic|tire|wheel align|oil change|motorcycle repair|"
                   r"bicycle repair|autoserv|autoelektr|automobili\w* (?:remont|diagnost|plov|detail|polirav|apklij|lang|stikl|techn)|padang|ratu suved|kebulu|plovykl|"
                   r"dviraciu remont|motociklu remont"),
    ("shop", r"\b(?:store|shop|boutique|florist|bakery|confection\w*|pastry|jewel\w*|gift\w*|candle|craft\w*|furniture|optician|nursery)\b|parduotuv|geli|florist|kepykl|"
             r"konditer|juvelyr|dovan|zvaki|baldu gam|optik|akiniu|salonas"),
    ("experts", r"lawyer|attorney|legal|notary|account|bookkeep|tax|consult|insurance|real estate|architect|interior design|translat|mediat|advokat|teisinink|notar|"
                r"buhalter|apskait|konsultant|draudim|nekilnojam|architekt|interjer|vertim"),
    ("visits", r"electric|plumb|construct|contractor|roof|clean|moving|repair|locksmith|landscap|garden|tree serv|carpent|paint|floor|heating|air condition|hvac|solar|install|"
               r"handyman|chimney|window|door|welding|tailor|sewing|laundry|shoe|watch|computer|phone|remont|statyb|santechn|elektrik|valym|meistr|stog|dazym|staliu|"
               r"montavim|plyteli|grindu|izoliac|suvirin|siuvykl|siuvim|taisym|perkraust|kraustym|spynu|kamin|dumtrauk|aplinkos tvark|vejapjov|medziu"),
)
KINDS = tuple((kind, re.compile(pattern)) for kind, pattern in KINDS)

OFFERS = {
    "calendar": ("Registracijos kalendorius (svetainė kaip priedas)",
                 "Klientai patys pasirinktų laisvą laiką bet kuriuo paros metu, todėl mažiau skambučių ir žinučių darbo metu."),
    "classes": ("Užsiėmimų registracija ir kalendorius (svetainė kaip priedas)",
                "Dalyviai patys užsiregistruotų į treniruotę ar užsiėmimą, o vietų skaičius ir sąrašai tvarkytųsi automatiškai."),
    "stays": ("Nakvynės rezervacijų kalendorius ir svetainė",
              "Svečiai patys matytų laisvas datas bei sezonines kainas ir rezervuotų tiesiogiai."),
    "rental": ("Nuomos rezervacijų kalendorius ir svetainė",
               "Klientai patys matytų laisvas datas ir rezervuotų internetu, be derinimo skambučiais."),
    "carservice": ("Vizitų registracijos kalendorius (svetainė kaip priedas)",
                   "Vairuotojai patys pasirinktų laiką vizitui, todėl nereikėtų atsitraukti nuo darbo prie skambučių."),
    "experts": ("Konsultacijų kalendorius ir svetainė",
                "Klientai patys pasirinktų konsultacijos laiką, o svetainė aiškiai pristatytų paslaugas."),
    "food": ("Svetainė ir švenčių ar salės rezervacijos",
             "Lankytojai vienoje vietoje rastų meniu ir darbo laiką, o šventėms galėtų rezervuoti datą internetu."),
    "shop": ("Internetinė parduotuvė",
             "Prekes būtų galima užsisakyti ir apmokėti internetu, su krepšeliu ir pristatymu."),
    "visits": ("Svetainė su užklausomis ir vizitų kalendoriumi",
               "Klientai pamatytų paslaugas ir patys pasirinktų meistro atvykimo ar konsultacijos laiką."),
    "other": ("Svetainė", "Klientai vienoje vietoje rastų paslaugas, kontaktus ir užklausos formą."),
    "none": ("", ""),
}
CORE = frozenset(("calendar", "classes", "stays", "rental", "carservice"))


def business_kind(categories, name, terms):
    """Google's main category decides; without it the name, and only then the search terms, which are often loose."""
    main, _, more = categories.partition("; ")
    for text in filter(None, (main, more, name)):
        for kind, pattern in KINDS:
            if pattern.search(fold(text)):
                return kind
    if categories:
        return "other"
    votes = [next((kind for kind, pattern in KINDS if pattern.search(fold(term))), "other") for term in terms]
    return max(dict.fromkeys(votes), key=votes.count) if votes else "other"


def reviews_phrase(count):
    if count % 10 == 0 or 10 < count % 100 < 20:
        return f"{count} atsiliepimų"
    return f"{count} atsiliepimą" if count % 10 == 1 else f"{count} atsiliepimus"


def rating_line(name, rating, reviews):
    """A true, checkable first sentence for a business that has no website to quote."""
    if not rating or not reviews or rating < 4.5 or reviews < 5:
        return ""
    return f"„{name.strip()}“ „Google“ žemėlapyje turi {reviews_phrase(reviews)}, o įvertinimas – {rating:.1f}".replace(".", ",") + " iš 5."


def vocative(first):
    """Lithuanian form of address: Tomas – Tomai, Andrius – Andriau, Eglė – Egle."""
    for ending, replacement in (("ius", "iau"), ("jas", "jau"), ("us", "au"), ("as", "ai"), ("is", "i"), ("ys", "y"), ("ė", "e")):
        if first.endswith(ending):
            return first[:-len(ending)] + replacement
    return first


DIRECTORIES = ("rekvizitai.vz.lt", "info.lt", "118.lt", "treatwell.lt", "watalook.lt", "booking.com", "paslaugos.lt", "nevaziuoja.lt", "auto.lt", "imones.lt",
               "visalietuva.lt", "airbnb.com", "bluepillow.com", "aplankyk.eu", "pamatyklietuvoje.lt", "booksy.com", "fresha.com", "manodaktaras.lt")


def priority(kind, has_site, booking, contact, chain, fit):
    """1 = contact first … 4 = not a customer for Partnerly."""
    if kind == "none" or chain or not contact or fit == "low" and has_site:
        return 4
    if kind in CORE:
        return 1 if not booking and (not has_site or fit == "high") else 2
    return 2 if not has_site or fit == "high" else 3
