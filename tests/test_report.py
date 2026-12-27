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
    fields.update(date="Dec 14", area="Unit 3", crew_size="6")
    return report.DailyReport(**fields)


def test_renders_as_draft():
    text = report.render(report.make_report(fake_client("end_turn", empty_report()), SAMPLE))
    assert text.startswith("DRAFT")
    assert "Follow-ups (not sent)\n- none" in text


def test_refusal_is_not_shown_as_a_report():
    with pytest.raises(RuntimeError):
        report.make_report(fake_client("refusal", None), SAMPLE)


def test_photo_is_sent_as_image(tmp_path):
    photo = tmp_path / "note.JPG"
    photo.write_bytes(b"x")
    assert report.note_block(photo)["source"]["media_type"] == "image/jpeg"
