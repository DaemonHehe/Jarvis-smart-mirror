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


def test_wake_word_silence_gate_skips_extended_silence_and_preserves_hangover():
    run, last = bridge_api.should_run_wake_inference(0.05, 10.0, 0.0, silence_gate=0.02, hangover_seconds=1.6)
    assert run is True and last == 10.0

    # Still inside hangover window after speech stops
    run, last = bridge_api.should_run_wake_inference(0.0, 11.0, last, silence_gate=0.02, hangover_seconds=1.6)
    assert run is True and last == 10.0

    # Past hangover window in quiet room: skip ONNX inference
    run, last = bridge_api.should_run_wake_inference(0.0, 12.0, last, silence_gate=0.02, hangover_seconds=1.6)
    assert run is False and last == 10.0

    # Gate disabled always runs inference
    run, _ = bridge_api.should_run_wake_inference(0.0, 50.0, 0.0, silence_gate=0.0)
    assert run is True


def test_cached_html_reloads_when_file_changes(tmp_path):
    html_file = tmp_path / "index.html"
    html_file.write_text("<h1>v1</h1>", encoding="utf-8")
    assert bridge_api._read_cached_html(html_file) == "<h1>v1</h1>"

    html_file.write_text("<h1>v2</h1>", encoding="utf-8")
    stat = html_file.stat()
    import os
    os.utime(html_file, (stat.st_atime + 2, stat.st_mtime + 2))
    assert bridge_api._read_cached_html(html_file) == "<h1>v2</h1>"


def test_bootstrap_urls_are_configuration_only():
    source = (ROOT / "backend" / "bridge_api.py").read_text(encoding="utf-8")
    assert 'os.environ.get("JARVIS_NEWS_FEED_URL"' in source
    assert 'os.environ.get("JARVIS_CALENDAR_URL"' in source
    assert "Query(" not in source[source.index("def get_mirror_bootstrap"):source.index("MIRROR_UI_DIR")]
