"""Unit contracts for standalone RSS and ICS bootstrap parsing."""

from datetime import datetime, timezone
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import bridge_api


def test_rss_parser_returns_bounded_sanitized_items():
    feed = "<rss><channel><title>Source</title><item><title>Headline</title></item></channel></rss>"
    assert bridge_api._rss_items(feed) == [{"title": "Headline", "source": "Source"}]
    assert bridge_api._rss_items("not xml") == []


def test_atom_feed_is_parsed():
    atom = (
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        "<title>Atom News</title>"
        "<entry><title>Pi 5 Release</title></entry>"
        "</feed>"
    )
    assert bridge_api._rss_items(atom) == [{"title": "Pi 5 Release", "source": "Atom News"}]


def test_ics_parser_extracts_display_fields():
    calendar = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nDTSTART:20260805T143000Z\nSUMMARY:Demo\nLOCATION:Lab\nEND:VEVENT\nEND:VCALENDAR"
    assert bridge_api._ics_items(calendar) == [{"title": "Demo", "when": "14:30", "location": "Lab"}]


def test_ics_parser_filters_past_events_when_now_provided():
    calendar = (
        "BEGIN:VCALENDAR\n"
        "BEGIN:VEVENT\nDTSTART:20250101T090000Z\nSUMMARY:Old Event\nEND:VEVENT\n"
        "BEGIN:VEVENT\nDTSTART:20261217T180000Z\nSUMMARY:Upcoming Event\nLOCATION:Home\nEND:VEVENT\n"
        "END:VCALENDAR"
    )
    now = datetime(2026, 12, 17, 12, 0, 0, tzinfo=timezone.utc)
    assert bridge_api._ics_items(calendar, now=now) == [
        {"title": "Upcoming Event", "when": "18:00", "location": "Home"}
    ]


def test_sign_off_phrase_avoids_english_substring_false_positives():
    assert bridge_api.is_sign_off_phrase("Happy Thanksgiving everyone") is False
    assert bridge_api.is_sign_off_phrase("Thanks Jarvis!") is True
    assert bridge_api.is_sign_off_phrase("ขอบคุณจารวิสนะ") is True


def test_bootstrap_urls_are_configuration_only():
    source = (ROOT / "backend" / "bridge_api.py").read_text(encoding="utf-8")
    assert 'os.environ.get("JARVIS_NEWS_FEED_URL"' in source
    assert 'os.environ.get("JARVIS_CALENDAR_URL"' in source
    assert "Query(" not in source[source.index("def get_mirror_bootstrap"):source.index("MIRROR_UI_DIR")]
