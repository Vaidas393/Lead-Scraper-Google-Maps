"""Free, strict rules for finding the person behind a business website.

A wrong name in an email is worse than none, so every name needs explicit wording on the
business's own pages (or in its own name), and unclear cases stay empty.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from urllib.parse import unquote

from scraper.parsers import find_emails

FIRST_NAMES = frozenset((Path(__file__).resolve().parent / "campaigns" / "first_names.txt").read_text(encoding="utf-8").split())


def fold(value):
    return unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode().lower()


SHARED = set("""accounts admin appointments bookings booking careers care clinic contact contactus customercare
customerservice desk eolas email enquire enquiries enquiry events frontdesk general hello help hi hire hr info
information inquiries inquiry jobs mail manager marketing membership office oifig orders post privacy dpo gdpr
query queries reception reservations sales school secretary service services shop stay studio salon support team
web webmaster welcome book connect boxoffice principal
administracija registratura uzsakymai uzsakymas pardavimai pardavimas biuras parduotuve klientai rezervacija rezervacijos sekretore sekretoriatas
rastine mokykla darzelis biblioteka buhalterija direktorius direktore vadovas vadybininkas prekyba servisas paslaugos labas kontaktai
registracija priimamasis klinika salonas studija muziejus viesbutis""".split())
FREE_MAIL = ("gmail.", "googlemail.", "hotmail.", "yahoo.", "outlook.", "live.", "icloud.", "me.com", "msn.", "eircom.net",
             "btinternet.com", "aol.", "inbox.lt", "one.lt", "mail.ru", "takas.lt", "proton.me", "protonmail.")


def clean_email(value):
    """Undo URL encoding left in addresses such as '%20info@example.ie'."""
    return next(iter(find_emails(unquote(value or ""))), "").lower()


def email_kind(email, first="", last=""):
    """named: carries the person's name; free: a Gmail-type box; shared: info@ and similar;
    another: a different person's; other: unclear."""
    local, _, domain = email.lower().partition("@")
    words = [word for word in re.split(r"[^a-z]+", local) if word]
    first, last = (re.sub(r"[^a-z]", "", fold(part)) for part in (first, last))
    joined = "".join(words)
    if last and len(words) > 1 and words[0] in FIRST_NAMES and len(words[1]) > 2 and (
            last not in joined or not first.startswith(words[0])):
        return "another"  # john.makoni@ is not John Beatty, darragh.elliott@ is not Noel Elliott.
    if first and (first in words or joined.startswith(first) and joined[len(first):] in ("", last, last[:1])):
        return "named"
    if len(last) > 2 and (last in words or joined in (first[:1] + last, first + last, last + first)):
        return "named"
    if len(first) > 2 and len(last) > 2 and first in joined and last in joined:
        return "named"
    if first and len(words) == 1 and len(joined) > 2 and first.startswith(joined):  # val@ for Valerie
        return "named"
    if first and (words and words[0] in FIRST_NAMES or any(joined.startswith(name) for name in FIRST_NAMES if len(name) > 4)):
        return "another"  # Someone else's own mailbox.
    if SHARED.intersection(words) or joined in SHARED:
        return "shared"
    return "free" if domain.startswith(FREE_MAIL) else "other"


TITLE = r"(?:(?:Dr|Mr|Mrs|Ms|Miss|Prof)\.? )?"
WORD = r"(?:O['’]|Mc|Mac|Fitz)?[A-ZÁÉÍÓÚŁŚŻ][a-záéíóúąćęłńśźżăîșț]+(?:-[A-ZÁÉÍÓÚ][a-záéíóú]+)?"
SURNAME = rf"(?:(?:[A-Z]\.?|Ó|Ní|Nic|Uí|Mac|Mc|De|de|Van|van) )?{WORD}"
FULL = rf"(?P<first>{WORD}) (?P<last>{SURNAME})"
NAME = rf"{TITLE}{FULL}"

LEADERS = (r"owner[ /&-]+operator|co-?owner|owner|co-?founder|founder|proprietor|managing director|clinical director|clinic director|"
           r"creative director|company director|managing partner|ceo|chief executive(?: officer)?|director|principal(?: (?!of\b|at\b|and\b)\w+)?|"
           r"general manager|practice manager|salon manager|manager")
PRACTITIONERS = (r"psychologist|psychotherapist|counsell?or|therapist|physiotherapist|osteopath|chiropractor|podiatrist|nutritionist|"
                 r"dietitian|acupuncturist|reflexologist|personal trainer|yoga teacher|pilates instructor|instructor|solicitor|barrister|"
                 r"accountant|architect|photographer|videographer|dentist|orthodontist|optometrist|tutor|teacher|coach|hairdresser|barber|"
                 r"beautician|makeup artist|tattoo artist|electrician|plumber|carpenter|gardener|horticulturist|arborist|designer|mediator|"
                 r"surveyor|engineer|jeweller|florist|celebrant|groomer|dog trainer|vet|veterinary surgeon")
ADJECTIVES = r"(?:(?:[A-Za-z]+(?:ed|al|ic|or|ior|ead)|&|and|sports?|massage|beauty|holistic|family|child|head|wedding|yoga) ){0,4}"
ROLE = rf"(?P<role>{ADJECTIVES}(?:{LEADERS}|{PRACTITIONERS})(?:(?: ?[/&,] ?| and )(?:{LEADERS}|{ADJECTIVES}(?:{PRACTITIONERS})))?)"
LEADER = re.compile(rf"\b(?:{LEADERS})\b", re.I)

SENTENCES = tuple(re.compile(pattern) for pattern in (
    rf"\b(?i:my name is|my name's|i am|i['’]m) {NAME}\b(?:[ ,.–|-]+(?i:and )?(?i:i am |i['’]m )?(?i:an?|the)? ?(?i:{ROLE}))?",
    rf"\b(?i:(?:(?P<verb>founded|owned|run|established|set up|started|opened)(?: and (?:run|managed|operated|owned|founded))?) by)"
    rf" (?i:(?:our |the )?(?P<between>{ADJECTIVES}(?:{LEADERS}|{PRACTITIONERS})),? )?{NAME}\b",
    rf"{NAME},? (?i:is|as) (?i:the|an?|our) (?i:{ROLE})\b",
    rf"\b(?i:(?:our|the) )?(?i:(?P<role>{LEADERS}))[ :,–-]+{NAME}\b",
    rf"\b{NAME} ?[,–|(-] ?(?i:{ROLE})\b",
    rf"\b{NAME} (?i:(?P<verb>founded|established|set up)) (?i:the|our|this|his|her)\b",
))
NAME_LINE = re.compile(rf"^(?i:meet |about |hi,? i['’]m )?{NAME}(?:,? (?:[A-Z][A-Za-z.()]*[A-Z.][A-Za-z.()]*,? ?)*)?$")
ROLE_LINE = re.compile(rf"^(?i:(?:our |the )?{ROLE})\b(?P<rest>.*)$")
PRAISE = re.compile(r"fantastic|brilliant|amazing|wonderful|excellent|great|exceptional|incredible|best", re.I)
HISTORY = re.compile(r"\b1[89]\d\d")
FIRST_ONLY = (
    (3, re.compile(rf"\b(?i:my name is|my name['’]s|hi,? i['’]m|hello,? i['’]m) (?P<first>{WORD})\b(?! [A-Z])(?: ?[,–—-]? ?(?i:(?:and )?(?:i am |i['’]m )?(?:the|an?)? ?{ROLE}))?")),
    (1, re.compile(rf"^(?:(?i:about|meet) )?(?P<first>{WORD}) (?i:is) (?i:the|an?|our) (?i:{ROLE})\b")),
)
QUOTE = re.compile(r"[“”\"★]|testimonial|reviews?\b|what (?:our )?(?:clients|customers|people|patients) say", re.I)
OF_ELSEWHERE = re.compile(r"^[\s,]*(?:of|at|for|with|in|,|@|\|)\s+(?:the )?(?P<place>[A-Z][\w&'’.-]*(?: [A-Z][\w&'’.-]*)*)")


def is_name(first, last):
    return fold(first) in FIRST_NAMES and not NOT_SURNAMES.intersection(fold(last).split())


NOT_SURNAMES = frozenset("""clinic studio salon hair beauty therapy ireland dublin cork galway limerick waterford road street house centre
center school academy team group recycling museum park tyre tyres motors garage bar pub cafe restaurant hotel lodge farm church
memorial community family practice medical dental pharmacy veterinary law solicitors accountants architects electrical plumbing
construction building builders contractors fitness gym training rehab health wellness care art arts music dance driving barber barbers
nails spa interiors furniture kitchens flooring roofing landscapes gardens cleaning transport travel tours events catering bakery
foods flowers jewellers opticians insurance financial consulting consultancy solutions systems store stores shop market court lane
avenue square national international north south east west city town village manor abbey valley river lake beach bay view our us
the my your cross green university college society trust foundation association
university services services photography designs design ltd limited county council rugby gaa club company bridge hill
island castle saint home about contact read more book online here now therapist counselling yoga pilates physiotherapy
modular hygiene trailer trailers bespoke coastal maris pan senior junior minor paul""".split())


def elsewhere(rest, business):
    """'CEO of Some Hospital' on another firm's site is a customer, not the owner."""
    match = OF_ELSEWHERE.match(rest)
    if not match:
        return False
    words = [word for word in re.split(r"\W+", fold(match["place"])) if len(word) > 2]
    own = re.split(r"\W+", fold(business))
    return bool(words) and not any(word in own for word in words)


def clean_role(role):
    role = re.sub(r"\s+", " ", role or "").strip(" ,-–|")
    return role[:1].upper() + role[1:]


def candidates(business, pages):
    """Yield (strength, first, last, role, quote); a higher strength is closer to the decision."""
    for page in pages:
        for person in page.get("people", ()):  # schema.org data written by the business itself
            match = re.fullmatch(NAME, person.get("name", "").strip())
            role = person.get("role", "")
            if match and is_name(match["first"], match["last"]) and re.search(rf"\b(?:{LEADERS}|{PRACTITIONERS})\b", role, re.I):
                yield (4 if LEADER.search(role) else 2), match["first"], match["last"], clean_role(role), person["name"] + ", " + role
        lines = [re.sub(r"\s+", " ", line).strip() for line in page["text"].splitlines()]
        lines = [line for line in lines if re.search(r"\w", line)]
        for index, line in enumerate(lines):
            nearby = " ".join(lines[max(0, index - 2):index + 1])
            if len(line) < 70 and (name := NAME_LINE.match(line)) and is_name(name["first"], name["last"]):
                for other in (index + 1, index - 1):
                    if not 0 <= other < len(lines) or len(lines[other]) > 80:
                        continue
                    role = ROLE_LINE.match(lines[other])
                    # A role above a name belongs to that name only when the name is not followed by its own role.
                    if role and not QUOTE.search(nearby) and not elsewhere(role["rest"], business):
                        yield (4 if LEADER.search(role["role"]) else 2), name["first"], name["last"], clean_role(role["role"]), \
                            f"{line} – {lines[other]}"
                        break
            if (name := NAME_LINE.match(line)) and line.lower().startswith("meet ") and is_name(name["first"], name["last"]):
                yield 3, name["first"], name["last"], "", line
            if not QUOTE.search(nearby):
                for strength, pattern in FIRST_ONLY:
                    match = pattern.search(line)
                    if match and fold(match["first"]) in FIRST_NAMES and not PRAISE.search(match["role"] or ""):
                        role = clean_role(match["role"])
                        yield (4 if LEADER.search(role) else strength), match["first"], "", role, line[max(0, match.start() - 20):match.end() + 80]
            if HISTORY.search(line):
                continue
            for pattern in SENTENCES:
                for match in pattern.finditer(line):
                    if not is_name(match["first"], match["last"]) or QUOTE.search(nearby) or elsewhere(line[match.end():], business):
                        continue
                    groups = match.groupdict()
                    role = groups.get("role") or groups.get("between") or ("founder" if groups.get("verb") else "")
                    if role.lower().startswith("principal") and pattern is SENTENCES[3] and match.start():
                        continue  # '… school principal Mick Daly' in a story is about somebody else.
                    if PRAISE.search(role):
                        continue
                    if groups.get("verb") in ("owned", "run"):
                        role = groups.get("between") or ("owner" if groups["verb"] == "owned" else "")
                    strength = 4 if LEADER.search(role) or groups.get("verb") else 3 if pattern is SENTENCES[0] else 2
                    yield strength, match["first"], match["last"], clean_role(role), line[max(0, match.start() - 40):match.end() + 80]


LT_WORD = r"[A-ZĄČĘĖĮŠŲŪŽ][a-ząčęėįšųūž]+"
LT_SURNAME = re.compile(r"(?:as|is|ys|us|ienė|iene|aitė|aite|ytė|yte|utė|ute|ūtė|ova|eva|ska|skaja)$")
LT_TRADES = frozenset(fold(word) for term in json.loads((Path(__file__).resolve().parent / "specialties.json")
                      .read_text(encoding="utf-8-sig"))["specialties"] for word in term.split())


LT_TRADE_STEMS = frozenset(word[:5] for word in LT_TRADES | {"baldai", "viesbutis", "barbershop", "beauty", "nails", "dental"} if len(word) >= 5)


def is_trade(word):
    """'Rasa Draudimas' and 'Ali Barbershop' are businesses, not people."""
    return any(part[:5] in LT_TRADE_STEMS or part in LT_TRADES | NOT_SURNAMES | TRADE_WORDS for part in fold(word).split())


def lithuanian_person(business):
    """'Laura Žvirgždė Photography' or 'Masažistas Tomas Kazlauskas': a known first name with a surname ending."""
    for match in re.finditer(rf"(?=\b({LT_WORD}) ({LT_WORD}(?:-{LT_WORD})?)\b)", business):
        first, last = match.groups()
        if fold(first) in FIRST_NAMES and LT_SURNAME.search(last) and fold(last) not in LT_TRADES | NOT_SURNAMES | FIRST_NAMES:
            return first, last
    return None


def person_in_business_name(business):
    """'Fiona Daly Counsellor' and 'My Psychology | Dr Patricia Barber' name their owner."""
    for part in re.split(r" [|/–-] | by |[|/(,]", business):
        titled = re.match(rf"(?:Dr|Mr|Mrs|Ms|Prof)\.? {FULL}\b", part.strip())
        if titled and fold(titled["first"]) in FIRST_NAMES:  # 'Dr Patricia Barber' is a person, not a barber.
            return titled["first"], titled["last"]
        match = re.match(NAME + r"(?: (?P<more>" + WORD + r"))?\b", part.strip())
        if match and is_name(match["first"], match["last"]):
            last, more = match["last"], match["more"]
            # 'Leo Daniel Ryan': the second word is a middle name.
            if more and fold(last) in FIRST_NAMES and not {fold(more), fold(more).rstrip("s")} & (NOT_SURNAMES | TRADE_WORDS):
                last = f"{last} {more}"
            if not TRADE_WORDS.intersection(fold(last).split()):
                return match["first"], last
    return None


TRADE_WORDS = frozenset(word for term in json.loads((Path(__file__).resolve().parent / "campaigns" / "specialties-en.json")
                        .read_text(encoding="utf-8-sig"))["specialties"] for word in term.lower().split())


WEB_DESIGNER = re.compile(r"\b(?:web)?site (?:design(?:ed)? |built |made |created )?by\b|\b(?:designed|developed|web design) by\b", re.I)


def person_with_mailbox(business, pages, emails):
    """A full name on the site that matches one of its mailboxes, such as Edwin O'Sullivan and edwin@…"""
    own = [email for email in emails if email_kind(email) != "shared"]
    for text in [business, *(page["title"] for page in pages), *(page["text"] for page in pages)]:
        for line in text.splitlines():
            if WEB_DESIGNER.search(line):
                continue
            for match in re.finditer(rf"(?=\b{NAME}\b)", line):
                if is_name(match["first"], match["last"]) and not TRADE_WORDS.intersection(fold(match["last"]).split()):
                    for email in own:
                        if email_kind(email, match["first"], match["last"]) == "named":
                            return match["first"], match["last"], f"{line[:160]} ({email})"
    for email in own:
        local, domain = email.split("@")
        parts = re.fullmatch(r"([a-z]{3,})[._]([a-z]{3,})", local)
        if parts and not domain.startswith(FREE_MAIL) and parts[1] in FIRST_NAMES and parts[2] not in NOT_SURNAMES | TRADE_WORDS:
            return parts[1].capitalize(), parts[2].capitalize(), email
    return None


def decision_maker(business, pages, emails):
    """Return first, last, role, quote and source, or empty strings when it is not clear."""
    found = {}
    for strength, first, last, role, quote in candidates(business, pages):
        key = (fold(first), fold(last))
        if key not in found or strength > found[key][0]:
            found[key] = (strength, first, last, role, quote.strip()[:240])
    for key in [key for key in found if not key[1]]:  # 'Fiona' is 'Fiona Daly' when the site says both.
        full = [other for other in found if other[0] == key[0] and other[1]]
        if full:
            short = found.pop(key)
            if short[0] > found[full[0]][0]:
                found[full[0]] = (short[0], *found[full[0]][1:3], short[3], short[4])

    def answer(first, last, role, quote, source):
        return dict(first=first, last=last, role=role, quote=quote, source=source)

    if named := person_in_business_name(business):
        same = found.get((fold(named[0]), fold(named[1])))
        return answer(*named, same[3] if same else "", same[4] if same else business, "Įmonės pavadinimas")
    best = max((item[0] for item in found.values()), default=0)
    leaders = [item for item in found.values() if item[0] == best]
    if best == 4:
        owners = [item for item in leaders if re.search(r"owner|founder|proprietor|managing director|ceo|chief exec", item[3], re.I)]
        return answer(*(owners or leaders)[0][1:], "Svetainė")
    if mailbox := person_with_mailbox(business, pages, emails):
        same = found.get((fold(mailbox[0]), fold(mailbox[1])))
        return answer(*mailbox[:2], same[3] if same else "", same[4] if same else mailbox[2], "Svetainė ir el. paštas")
    # Several equal practitioners do not tell us who decides.
    if len(leaders) == 1:
        return answer(*leaders[0][1:], "Svetainė")
    return answer("", "", "", "", "")


FACT = re.compile(r"\b(?:over|more than|almost|nearly)? ?(?:\d{1,3}|ten|twenty|thirty|forty|fifty)\+? years\b|\bsince (?:19|20)\d\d\b|"
                  r"\b(?:established|founded|opened) in (?:19|20)\d\d\b|\baward[- ]winning\b|\bfamily[- ](?:run|owned)\b|"
                  r"\bspeciali[sz](?:e|es|ing|ed) in\b", re.I)


NOT_FACT = re.compile(r"cookie|years old|under \d+|over \d+s|\bmonths\b|copyright|warranty|guarantee|privacy|\bdata\b|death|\bGDPR\b", re.I)


def opening_fact(pages):
    """One sentence copied from the site: experience, founding year, award or speciality."""
    for page in pages:
        for block in [page.get("description", ""), *page["text"].splitlines()]:
            for sentence in re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", block)):
                if (40 <= len(sentence) <= 220 and sentence[0].isupper() and sentence[-1] in ".!" and FACT.search(sentence)
                        and not QUOTE.search(block) and not NOT_FACT.search(sentence)):
                    return sentence.strip()
    return ""


SPECIALITIES = {label: re.compile(pattern, re.I) for label, pattern in {
    "couples therapy": r"\bcouples?(?:'|’)? (?:therapy|counselling|counseling)|relationship counsell?ing|marriage counsell?ing",
    "child and adolescent therapy": r"play therapy|(?:child|children|adolescent)s?(?:'s|’s)? (?:and \w+ )?(?:therapy|counselling|psycholog\w+|psychotherapy)",
    "family therapy": r"family therapy|systemic therapy", "anxiety and depression": r"\banxiety\b.{0,80}\bdepression|depression.{0,80}\banxiety",
    "trauma / EMDR": r"\bEMDR\b|trauma[- ](?:focused|informed|therapy)", "CBT": r"\bCBT\b|cognitive behaviou?ral",
    "bereavement counselling": r"bereavement|grief counsell?ing", "addiction counselling": r"addiction (?:counsell?ing|therapy|treatment)",
    "psychological assessments": r"(?:psychological|educational|autism|ADHD) assessments?", "art therapy": r"art therap(?:y|ist)",
    "sports injuries": r"sports? injur", "back and neck pain": r"(?:back|neck)(?: (?:and|&) (?:neck|back))? pain", "pelvic health": r"pelvic (?:health|floor)",
    "dry needling": r"dry needling", "post-surgery rehabilitation": r"post[- ]?(?:op|surgical|surgery|operative)\w* rehab",
    "pregnancy massage": r"pregnancy massage", "deep tissue massage": r"deep tissue", "reflexology": r"reflexology", "acupuncture": r"acupuncture",
    "reformer pilates": r"reformer pilates", "weight loss coaching": r"weight loss|fat loss", "strength training": r"strength (?:training|and conditioning)",
    "online coaching": r"online (?:coaching|personal training)", "nutrition coaching": r"nutrition(?:al)? (?:coaching|advice|plans?)",
    "bridal makeup and hair": r"bridal (?:make-?up|hair)", "wedding photography": r"wedding photograph",
}.items()}


def specialities(pages, limit=3):
    """Known specialities the site mentions, most often mentioned first."""
    text = "\n".join(" ".join((page["title"], page.get("description", ""), page["text"])) for page in pages)
    counts = {label: len(pattern.findall(text)) for label, pattern in SPECIALITIES.items()}
    return sorted((label for label in counts if counts[label]), key=lambda label: -counts[label])[:limit]
