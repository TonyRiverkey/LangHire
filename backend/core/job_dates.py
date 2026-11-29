"""Posting dates from source evidence, anchored to when that evidence was read."""
import re
from datetime import datetime, timedelta, timezone


_RELATIVE = re.compile(
    r"\b(?P<reposted>reposted\s+)?(?P<count>\d+)\+?\s+"
    r"(?P<unit>minute|hour|day|week|month|year)s?\s+ago\b", re.I,
)


def parse_posted_at(value):
    if not isinstance(value, str) or not re.match(r"^\d{4}-\d{2}-\d{2}(?:T|$)", value):
        return None
    try:
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return date.replace(tzinfo=timezone.utc) if date.tzinfo is None else date
    except ValueError:
        return None


def posting_date_fields(job, *, observed_at=None):
    """Use source dates, or estimate a relative date against its capture time, never today.

    Existing LinkedIn jobs retain the header in source_metadata, allowing read-only
    enrichment without rewriting stored jobs or treating collection as publication.
    """
    evidence = job.get("posting_date_text") or job.get("source_metadata") or ""
    match = _RELATIVE.search(evidence) if isinstance(evidence, str) else None
    date = parse_posted_at(job.get("posted_at"))
    estimated = bool(job.get("posted_at_estimated"))
    if date is None:
        reference = parse_posted_at(observed_at or job.get("collected_at"))
        if not match or reference is None:
            return {}
        seconds = {"minute": 60, "hour": 3600, "day": 86400, "week": 604800,
                   "month": 30 * 86400, "year": 365 * 86400}
        try:
            date = reference - timedelta(seconds=int(match["count"]) * seconds[match["unit"].lower()])
        except OverflowError:
            return {}
        estimated = True
    return {"posted_at": date.isoformat(), "posted_at_estimated": estimated,
            "posting_date_text": match[0] if match else job.get("posting_date_text", ""),
            "reposted": bool(job.get("reposted") or (match and match["reposted"]))}
