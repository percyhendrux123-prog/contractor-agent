"""Keep one job's paperwork straight: draft a report, check it, and carry what is still open.

  python jobs.py demo                               make a made-up job to try, no key needed
  python jobs.py new jobs/unit3                     start a job
  python jobs.py report jobs/unit3 note.jpg         draft today's report from a note or photo
  python jobs.py approve jobs/unit3 DRAFT --by Ray  a person checked it; drop wrong lines with --drop 4 7
  python jobs.py open jobs/unit3                    what is still open, oldest deadline first
  python jobs.py close jobs/unit3 3 --by Ray --how "permit signed"
  python jobs.py week jobs/unit3                    the last 7 days on one page

Only `report` uses Claude. Everything else is plain code, so dates, counts and totals are never guessed.
"""

import argparse
import json
import os
import shutil
import sys
from collections import Counter
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

import report as ai

HERE = Path(__file__).parent
SECTIONS = [  # field, title, kind of open item it becomes when approved
    ("safety_flags", "Safety flags", None),
    ("missing_signoffs", "Missing sign-offs", "sign-off"),
    ("delays", "Lost time", "notice"),
    ("extra_work", "Extra work", "notice"),
    ("materials_needed", "Materials needed", "material"),
    ("work_done", "Work done", None),
]
SETTINGS = {"job": "", "notice_days": None}


class Stop(Exception):
    """Something a person has to fix. Shown as one plain line."""


def load(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


@contextmanager
def locked(path: Path):
    if os.name != "posix":
        yield  # Preserve the standalone CLI on non-POSIX systems; text-in uses POSIX locks.
        return
    import fcntl

    with path.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def settings(job: Path) -> dict:
    found = load(job / "job.json")
    if found is None:
        raise Stop(f"{job} is not a job folder. Start one with: python jobs.py new {job}")
    return {**SETTINGS, **found}


def approved(job: Path) -> list:
    return [load(p) for p in sorted((job / "reports").glob("*.json"))]


def items(job: Path) -> list:
    return load(job / "open_items.json", [])


def still_open(job: Path) -> list:
    return sorted((i for i in items(job) if not i["closed"]), key=lambda i: (i["due"] or "9999", i["since"], i["id"]))


def numbered(rep: dict) -> list:
    """Every line a person can drop, in the order it is printed: (number, field, position)."""
    spots = [(f, n) for f, _, _ in SECTIONS for n in range(len(rep[f]))]
    spots += [(f, n) for f in ("seen_before", "closes", "draft_followups") for n in range(len(rep[f]))]
    return [(k, f, n) for k, (f, n) in enumerate(spots, 1)]


def problems(job: Path, rep: dict) -> dict:
    """Lines that cannot be backed up. Approval is refused until a person drops them."""
    dates = {r["date"] for r in approved(job)}
    ids = {i["id"] for i in still_open(job)}
    bad = {}
    for k, field, n in numbered(rep):
        line = rep[field][n]
        if field == "seen_before" and line["date"] not in dates:
            bad[k] = "NO APPROVED REPORT ON THAT DATE"
        elif field == "closes" and line["id"] not in ids:
            bad[k] = "NO SUCH OPEN ITEM"
        elif "quote" in line and not ai.in_note(line["quote"], rep["note_text"]):
            bad[k] = "NOT IN THE NOTE"
    return bad


def render(job: Path, rep: dict, draft: bool = True) -> str:
    bad = problems(job, rep) if draft else {}
    tomorrow = (date.fromisoformat(rep["date"]) + timedelta(days=1)).isoformat()
    sources = " ".join([rep["note_text"], rep["date"], tomorrow, history(job), open_text(job)])
    label = {(f, n): k for k, f, n in numbered(rep)}
    names = {i["id"]: i["text"] for i in items(job)}

    def show(field, n, text):
        k = label[field, n]
        odd = ai.new_numbers(text, sources) if draft else []
        note = f"  << {bad[k]}: drop it" if k in bad else f"  << check the number {', '.join(odd)}" if odd else ""
        return f"{k:>3}. {text}{note}"

    out = ["DRAFT - a person must check this before it is used" if draft else f"Checked by {rep['approved_by']}",
           f"Date: {rep['date']}   Area: {rep['area']}   Crew: {rep['crew_size']}"]
    if "text_in" in rep:
        source = rep["text_in"]
        out.append(f"Texted by {source['by']} at {source['at']}")
    if rep["from_photo"]:
        out += ["", "Read from a photo. Compare this with the page:", rep["note_text"]]
    if any(s["injury"] for s in rep["safety_flags"]):
        out += ["", "SOMEONE WAS HURT. Call your safety lead now. OSHA's reporting clock can be 8 or 24 hours",
                "(29 CFR 1904.39). This tool does not decide whether it applies."]
    for field, title, _ in SECTIONS:
        out += ["", title]
        for n, line in enumerate(rep[field]):
            hours = f" ({line['hours']:g} hours)" if line.get("hours") is not None else ""
            out += [show(field, n, line["text"] + hours), f'     note: "{line["quote"]}"']
        out += [] if rep[field] else ["     none"]
    for field, title, text in [
        ("seen_before", "Seen before", lambda x: f"{x['date']}: {x['text']}"),
        ("closes", "Closes an open item", lambda x: f"#{x['id']} {names.get(x['id'], '')} - \"{x['quote']}\""),
        ("draft_followups", "Follow-ups (not sent)", lambda x: f"To {x['to']}: {x['message']}"),
    ]:
        out += ["", title] + ([show(field, n, text(x)) for n, x in enumerate(rep[field])] or ["     none"])
    return "\n".join(out + ["", "Open questions"] + ([f"   - {q}" for q in rep["open_questions"]] or ["     none"]))


def history(job: Path) -> str:
    lines = []
    for rep in approved(job)[-60:]:
        for field, title, _ in SECTIONS:
            for x in rep[field]:
                hazard = f" [{x['hazard']}]" if "hazard" in x else ""
                lines.append(f"{rep['date']}, {rep['area']}, {title.lower()}{hazard}: {x['text']}")
    return "\n".join(lines)


def open_text(job: Path) -> str:
    return "\n".join(f"#{i['id']} ({i['kind']}, since {i['since']}): {i['text']}" for i in still_open(job))


def add_draft(job: Path, rep: dict, from_photo: bool) -> Path:
    try:
        date.fromisoformat(rep["date"])
    except ValueError:
        raise Stop(f"Could not tell what day the note is for ({rep['date']!r}). Run it again with --date YYYY-MM-DD.")
    with locked(job / ".drafts.lock"):
        n = 1
        while any((job / d / f"{rep['date']}-{n}.json").exists() for d in ("drafts", "reports")):
            n += 1
        path = job / "drafts" / f"{rep['date']}-{n}.json"
        save(path, {**rep, "from_photo": from_photo})
    return path


def approve(job: Path, name: str, by: str, drop=()) -> list:
    path = job / "drafts" / f"{name}.json"
    rep = load(path)
    if rep is None:
        waiting = ", ".join(p.stem for p in sorted((job / "drafts").glob("*.json"))) or "none"
        raise Stop(f"No draft called {name}. Waiting to be checked: {waiting}")
    if not by.strip():
        raise Stop("Say who checked it: --by NAME")
    spots = numbered(rep)
    unknown = set(drop) - {k for k, _, _ in spots}
    if unknown:
        raise Stop(f"No line {', '.join(map(str, sorted(unknown)))} in this draft.")
    left = {k: why for k, why in problems(job, rep).items() if k not in drop}
    if left:
        raise Stop("Not approved. Drop these lines first: " + ", ".join(f"{k} ({why.lower()})" for k, why in left.items()))
    for _, field, n in sorted((s for s in spots if s[0] in drop), reverse=True):
        del rep[field][n]
    rep.update(approved_by=by.strip(), approved_on=date.today().isoformat())

    ledger, days, added = items(job), settings(job)["notice_days"], []
    for c in rep["closes"]:
        for i in ledger:
            if i["id"] == c["id"]:
                i["closed"] = {"on": rep["date"], "by": by.strip(), "how": c["quote"]}
    for field, _, kind in SECTIONS:
        for line in rep[field] if kind else []:
            due = None
            if kind == "notice" and days is not None:
                due = (date.fromisoformat(rep["date"]) + timedelta(days=days)).isoformat()
            added.append({"id": max([i["id"] for i in ledger + added], default=0) + 1, "kind": kind,
                          "text": line["text"], "quote": line["quote"], "report": name, "since": rep["date"],
                          "due": due, "closed": None})
    save(job / "reports" / path.name, rep)
    save(job / "open_items.json", ledger + added)
    path.unlink()
    return added


def close(job: Path, number: int, by: str, how: str) -> None:
    ledger = items(job)
    match = [i for i in ledger if i["id"] == number and not i["closed"]]
    if not match:
        raise Stop(f"#{number} is not an open item.")
    if not by.strip() or not how.strip():
        raise Stop("Say who closed it and how: --by NAME --how \"permit signed\"")
    match[0]["closed"] = {"on": date.today().isoformat(), "by": by.strip(), "how": how.strip()}
    save(job / "open_items.json", ledger)


def render_open(job: Path, today: date) -> str:
    rows = still_open(job)
    out = [f"{settings(job)['job'] or job.name}: {len(rows)} open"]
    for i in rows:
        age = (today - date.fromisoformat(i["since"])).days
        when = ""
        if i["due"]:
            left = (date.fromisoformat(i["due"]) - today).days
            when = f", written notice due {i['due']} " + (f"({left} days left)" if left > 0 else "(TODAY)" if left == 0 else f"({-left} days LATE)")
        out += [f"#{i['id']} {i['kind']}: {i['text']}", f"     open {age} days{when}, from report {i['report']}"]
    if any(i["kind"] == "notice" for i in rows) and settings(job)["notice_days"] is None:
        out += ["", "No notice deadlines shown. Put the number of days from your contract in job.json as notice_days."]
    elif any(i["due"] for i in rows):
        out += ["", "Deadlines count calendar days from the day it happened. Check your contract's wording."]
    return "\n".join(out)


def render_week(job: Path, today: date) -> str:
    start = (today - timedelta(days=6)).isoformat()
    every = approved(job)
    week = [r for r in every if start <= r["date"] <= today.isoformat()]
    delays = [d for r in week for d in r["delays"]]
    known = [d["hours"] for d in delays if d["hours"] is not None]
    out = [f"{settings(job)['job'] or job.name}: {start} to {today.isoformat()}, {len(week)} approved reports", "",
           f"Lost time: {len(delays)} times, {sum(known):g} hours written down"
           + (f", {len(delays) - len(known)} with no hours written" if len(known) < len(delays) else "")]
    for field, title, _ in SECTIONS:
        if field != "safety_flags" and any(r[field] for r in week):
            out += ["", title] + [f"- {r['date']}: {x['text']}" for r in week for x in r[field]]
    now = Counter(x["hazard"].lower() for r in week for x in r["safety_flags"])
    ever = Counter(x["hazard"].lower() for r in every for x in r["safety_flags"])
    if now:
        out += ["", "Safety flags"] + [f"- {h}: {n} this week, {ever[h]} on this job" for h, n in now.most_common()]
    repeat = [h for h in now if ever[h] > 1]
    if repeat:
        out += ["", "Toolbox talk to consider: " + max(repeat, key=lambda h: ever[h])]
    return "\n".join(out + ["", render_open(job, today)])


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    cmds = {c: sub.add_parser(c) for c in ("demo", "new", "report", "approve", "open", "close", "week")}
    for name, c in cmds.items():
        if name == "demo":
            c.add_argument("job", type=Path, nargs="?", default=Path("jobs/demo"))
        else:
            c.add_argument("job", type=Path)
    for name in ("report", "open", "week"):
        cmds[name].add_argument("--date", type=date.fromisoformat, default=date.today(), help="use this as today")
    cmds["report"].add_argument("note", type=Path)
    cmds["approve"].add_argument("draft")
    cmds["approve"].add_argument("--by", required=True)
    cmds["approve"].add_argument("--drop", type=int, nargs="*", default=[])
    cmds["close"].add_argument("item", type=int)
    cmds["close"].add_argument("--by", required=True)
    cmds["close"].add_argument("--how", required=True)
    o = p.parse_args(argv)

    if o.cmd in ("demo", "new"):
        if o.job.exists():
            raise Stop(f"{o.job} already exists.")
        if o.cmd == "demo":
            shutil.copytree(HERE / "sample_data" / "job", o.job)
            print(f"Made-up job in {o.job}. One draft is waiting:\n")
            draft = next((o.job / "drafts").glob("*.json"))
            print(render(o.job, load(draft)))
            print(f"\nNext: python jobs.py approve {o.job} {draft.stem} --by YOUR-NAME")
        else:
            save(o.job / "job.json", {**SETTINGS, "job": o.job.name})
            print(f"Started {o.job}. Put notice_days from your contract in {o.job / 'job.json'}.")
        return
    settings(o.job)
    if o.cmd == "report":
        import anthropic
        try:
            rep = ai.make_report(anthropic.Anthropic(), o.note, o.date.isoformat(), open_text(o.job), history(o.job))
        except (anthropic.AnthropicError, RuntimeError, ValueError, TypeError) as err:
            raise Stop(f"Could not make the report: {err}")
        path = add_draft(o.job, rep.model_dump(), o.note.suffix.lower() in ai.IMAGE_TYPES)
        print(render(o.job, load(path)))
        print(f"\nNext: python jobs.py approve {o.job} {path.stem} --by YOUR-NAME")
    elif o.cmd == "approve":
        added = approve(o.job, o.draft, o.by, o.drop)
        print(f"Approved {o.draft}. {len(added)} new open items.")
    elif o.cmd == "open":
        print(render_open(o.job, o.date))
    elif o.cmd == "close":
        close(o.job, o.item, o.by, o.how)
        print(f"Closed #{o.item}.")
    elif o.cmd == "week":
        print(render_week(o.job, o.date))


if __name__ == "__main__":
    try:
        main()
    except (Stop, OSError) as err:
        sys.exit(str(err))
