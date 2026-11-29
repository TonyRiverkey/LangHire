from datetime import datetime, timedelta, timezone

import pytest

from core.job_dates import posting_date_fields


@pytest.mark.parametrize(("text", "days"), [("2 days ago", 2), ("1 week ago", 7),
    ("30+ days ago", 30), ("2 months ago", 60), ("1 year ago", 365), ("23 hours ago", 23 / 24)])
def test_relative_dates_are_anchored_to_capture_time(text, days):
    captured = datetime(2026, 11, 25, 12, tzinfo=timezone.utc)
    fields = posting_date_fields({"source_metadata": f"Vancouver, BC · {text} · 23 applicants",
                                  "collected_at": captured.isoformat()})
    assert datetime.fromisoformat(fields["posted_at"]) == captured - timedelta(days=days)
    assert fields["posted_at_estimated"] is True
    assert fields["posting_date_text"] == text
    assert fields["reposted"] is False


def test_reposting_never_claims_to_be_the_original_opening():
    fields = posting_date_fields({"source_metadata": "Surrey · Reposted 1 week ago · 50 applicants",
                                  "collected_at": "2026-11-28T10:00:00Z"})
    assert fields["reposted"] is True
    assert fields["posting_date_text"] == "Reposted 1 week ago"
    assert fields["posted_at"] == "2026-11-21T10:00:00+00:00"


@pytest.mark.parametrize("value", [None, "", "invalid", "2026-02-30", "1 week ago", 123])
def test_absent_or_invalid_dates_do_not_become_collection_dates(value):
    assert posting_date_fields({"posted_at": value, "collected_at": "2026-11-28T10:00:00Z"}) == {}


def test_relative_date_requires_its_observation_time():
    assert posting_date_fields({"posting_date_text": "2 days ago"}) == {}
    assert posting_date_fields({"posting_date_text": "999999999999999 days ago"},
                               observed_at="2026-11-28T10:00:00Z") == {}


@pytest.mark.parametrize("date", ["2026-11-20", "2026-11-20T00:00:00Z", "2026-11-20T00:00:00+00:00"])
def test_source_date_is_used_without_estimation(date):
    fields = posting_date_fields({"posted_at": date, "collected_at": "2026-11-28T10:00:00Z"})
    assert fields["posted_at"] == "2026-11-20T00:00:00+00:00"
    assert fields["posted_at_estimated"] is False


def test_repeated_reads_preserve_estimates():
    job = {"posting_date_text": "3 days ago", "collected_at": "2026-11-25T10:00:00Z"}
    fields = posting_date_fields(job)
    assert posting_date_fields({**job, **fields}, observed_at="2026-11-28T10:00:00Z") == fields
