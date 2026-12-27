import json
import shutil
from datetime import date

import pytest

import jobs

DRAFT = "2026-12-14-1"


@pytest.fixture
def job(tmp_path):
    folder = tmp_path / "job"
    shutil.copytree(jobs.HERE / "sample_data" / "job", folder)
    return folder


def edit(job, change):
    path = job / "drafts" / f"{DRAFT}.json"
    rep = json.loads(path.read_text())
    change(rep)
    path.write_text(json.dumps(rep))


def line_of(job, field, n=0):
    rep = jobs.load(job / "drafts" / f"{DRAFT}.json")
    return next(k for k, f, i in jobs.numbered(rep) if (f, i) == (field, n))


def test_a_draft_counts_for_nothing_until_a_person_approves_it(job):
    before = jobs.open_text(job), jobs.history(job)
    assert "cable tray" not in before[1]
    jobs.approve(job, DRAFT, "Ray")
    assert "weld 17" in jobs.open_text(job)
    assert "cable tray" in jobs.history(job)
    assert jobs.approved(job)[-1]["approved_by"] == "Ray"


def test_approval_needs_a_name(job):
    with pytest.raises(jobs.Stop):
        jobs.approve(job, DRAFT, "  ")


def test_a_line_not_in_the_note_blocks_approval_until_dropped(job):
    edit(job, lambda r: r["extra_work"].append({"text": "Poured a slab", "quote": "poured a slab"}))
    k = line_of(job, "extra_work")
    assert "NOT IN THE NOTE" in jobs.render(job, jobs.load(job / "drafts" / f"{DRAFT}.json"))
    with pytest.raises(jobs.Stop, match="not in the note"):
        jobs.approve(job, DRAFT, "Ray")
    jobs.approve(job, DRAFT, "Ray", [k])
    assert "slab" not in jobs.open_text(job)


def test_a_made_up_past_event_blocks_approval(job):
    edit(job, lambda r: r["seen_before"].append({"text": "Same thing", "date": "2026-10-01"}))
    with pytest.raises(jobs.Stop, match="no approved report"):
        jobs.approve(job, DRAFT, "Ray")


def test_closing_an_item_that_is_not_open_blocks_approval(job):
    edit(job, lambda r: r["closes"].append({"id": 99, "quote": "Set 4 spools"}))
    with pytest.raises(jobs.Stop, match="no such open item"):
        jobs.approve(job, DRAFT, "Ray")


def test_dropping_a_line_that_does_not_exist_changes_nothing(job):
    with pytest.raises(jobs.Stop):
        jobs.approve(job, DRAFT, "Ray", [999])
    assert (job / "drafts" / f"{DRAFT}.json").exists()


def test_a_note_can_close_an_open_item(job):
    edit(job, lambda r: r["closes"].append({"id": 3, "quote": "Set 4 spools"}))
    jobs.approve(job, DRAFT, "Ray")
    assert 3 not in [i["id"] for i in jobs.still_open(job)]


def test_lost_time_gets_a_notice_date_counted_from_the_day_it_happened(job):
    added = jobs.approve(job, DRAFT, "Ray")
    crane = next(i for i in added if i["kind"] == "notice")
    assert crane["due"] == "2026-12-21"


def test_no_deadline_is_guessed_when_the_contract_days_are_not_set(job):
    (job / "job.json").write_text(json.dumps({"job": "x"}))
    added = jobs.approve(job, DRAFT, "Ray")
    assert all(i["due"] is None for i in added)
    assert "notice_days" in jobs.render_open(job, date(2026, 12, 14))


def test_open_list_says_what_is_late(job):
    assert "3 days left" in jobs.render_open(job, date(2026, 12, 14))
    assert "TODAY" in jobs.render_open(job, date(2026, 12, 17))
    assert "1 days LATE" in jobs.render_open(job, date(2026, 12, 18))


def test_closing_needs_a_reason_and_keeps_the_record(job):
    with pytest.raises(jobs.Stop):
        jobs.close(job, 3, "Ray", "")
    jobs.close(job, 3, "Ray", "gaskets arrived")
    assert jobs.items(job)[2]["closed"]["how"] == "gaskets arrived"
    with pytest.raises(jobs.Stop):
        jobs.close(job, 3, "Ray", "again")


def test_week_adds_only_hours_someone_wrote_down(job):
    jobs.approve(job, DRAFT, "Ray")
    text = jobs.render_week(job, date(2026, 12, 14))
    assert "Lost time: 2 times, 2 hours written down, 1 with no hours written" in text
    assert "2026-11-20" not in text


def test_an_injury_is_at_the_top(job):
    edit(job, lambda r: r["safety_flags"][0].update(injury=True))
    text = jobs.render(job, jobs.load(job / "drafts" / f"{DRAFT}.json"))
    assert text.index("SOMEONE WAS HURT") < text.index("Safety flags")


def test_two_crews_on_one_day_do_not_overwrite_each_other(job):
    rep = jobs.load(job / "drafts" / f"{DRAFT}.json")
    assert jobs.add_draft(job, rep, False).stem == "2026-12-14-2"


def test_demo_runs_without_a_key(tmp_path, capsys):
    jobs.main(["demo", str(tmp_path / "demo")])
    assert "DRAFT" in capsys.readouterr().out
