import re
from datetime import datetime
from fractions import Fraction
from urllib.parse import urlsplit

from providers import clean_text, download, parse_pce_report


RATE = r"\d{1,2}(?:[- ]\d/\d|\.\d+)?"
FED_DECISION = re.compile(
    rf"\b(?:committee|fomc) (?:has )?decided to (maintain|hold|lower|reduce|raise|increase) "
    rf"(?:the )?target range for the federal funds rate\b.{{0,100}}?\b(?:to|at)\s+({RATE})\s+(?:to|[–—-])\s+({RATE})\s*percent",
    re.I,
)
DISSENT = re.compile(r"\b(?:preferred to|voted to)\s+(raise|increase|lower|reduce|maintain)\b.{0,45}\b(?:rate|range)\b", re.I)
FED_ACTIONS = {"maintain": "hold", "hold": "hold", "raise": "raise", "increase": "raise", "lower": "cut", "reduce": "cut"}


def rate(raw):
    fields = re.split(r"[- ]", raw)
    return float(sum(Fraction(value) for value in fields))


def parse_fed_report(content):
    page = clean_text(content.decode("utf-8"), 240000)
    decision = FED_DECISION.search(page)
    if not decision:
        return None
    low, high = rate(decision[2]), rate(decision[3])
    if not 0 <= low <= high <= 25 or high - low > 1:
        return None
    statement = page[decision.start():decision.end() + 3500].split("For media inquiries", 1)[0]
    dissent = [FED_ACTIONS[match.lower()] for match in DISSENT.findall(statement) if match.lower() != "maintain"]
    vote = re.search(r"by a (\d{1,2})\s*[-–—]\s*(\d{1,2}) vote", page[max(0, decision.start() - 360):decision.start()], re.I)
    return {"kind": "fed", "action": FED_ACTIONS[decision[1].lower()], "low": low, "high": high, "dissent": dissent,
            "vote": [int(vote[1]), int(vote[2])] if vote else None,
            "inflationElevated": bool(re.search(r"\binflation (?:remains|is still) elevated\b", statement, re.I))}


def source_fact(feed, row):
    url = urlsplit(row["link"])
    if url.scheme != "https" or url.username or url.password or url.port not in (None, 443):
        return None
    if feed == "fed" and url.hostname == "www.federalreserve.gov" and re.fullmatch(
        r"/newsevents/pressreleases/monetary\d{8}[a-z]\.htm", url.path
    ) and "fomc statement" in row["title"].lower():
        return parse_fed_report(download(row["link"], timeout=9, limit=3_000_000))
    if feed == "bea" and url.hostname in {"www.bea.gov", "bea.gov"} and re.fullmatch(
        r"/news/\d{4}/personal-income-and-outlays-[a-z]+-\d{4}", url.path
    ) and row["title"].lower().startswith("personal income and outlays, "):
        pce = parse_pce_report(download(row["link"], timeout=9, limit=3_000_000))
        period = datetime.strptime(row["title"].rsplit(", ", 1)[1], "%B %Y").date().isoformat()
        return {"kind": "pce", "period": period, **pce} if pce else None
    return None
