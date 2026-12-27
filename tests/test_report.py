from pathlib import Path
from types import SimpleNamespace

import pytest

import report

SAMPLE = Path(__file__).parent.parent / "sample_data" / "note.txt"


def fake_client(stop_reason, parsed):
    response = SimpleNamespace(stop_reason=stop_reason, parsed_output=parsed)
    messages = SimpleNamespace(parse=lambda **kwargs: response)
    return SimpleNamespace(beta=SimpleNamespace(messages=messages))


def empty_report():
    fields = {name: [] for name in report.DailyReport.model_fields}
    fields.update(note_text="a copy that is wrong", date="2026-12-14", area="Unit 3", crew_size="6")
    return report.DailyReport(**fields)


def test_quotes_are_checked_against_the_real_note():
    made = report.make_report(fake_client("end_turn", empty_report()), SAMPLE, "2026-12-14")
    assert made.note_text == SAMPLE.read_text()


def test_refusal_is_not_shown_as_a_report():
    with pytest.raises(RuntimeError):
        report.make_report(fake_client("refusal", None), SAMPLE, "2026-12-14")


def test_photo_is_sent_as_image(tmp_path):
    photo = tmp_path / "note.JPG"
    photo.write_bytes(b"x")
    assert report.note_block(photo)["source"]["media_type"] == "image/jpeg"


def test_quote_must_be_in_the_note():
    note = "Crane was down\ntil 10. Didn\u2019t weld."
    assert report.in_note("crane was down til 10", note)
    assert report.in_note("Didn't weld", note)
    assert not report.in_note("Crane was down 3 hours", note)
    assert not report.in_note("  ", note)


def test_numbers_that_came_from_nowhere_are_found():
    assert report.new_numbers("Lost 3 hours on weld 17", "x-ray on weld 17") == ["3"]
