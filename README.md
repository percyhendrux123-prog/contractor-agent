# contractor-agent

For contractors working with Claude.

A foreman sends a note or a photo of one. Out comes a draft daily report, and the job remembers what is
still open: the x-ray that never came back, the permit nobody signed, the extra work nobody wrote up.

Nothing is sent. A person checks every report before it counts. All data in `sample_data/` is made up.

## Who it is for

Specialty contractors with crews in the field: pipe, welding, mechanical, electrical, scaffold, concrete.

| Who | What they get |
|---|---|
| Foreman | Writes the note the way they already do. No form. |
| Project manager | One list of what is still open, and the day written notice is due for lost time and extra work. |
| Safety lead | Every hazard, including ones already fixed, and which ones keep happening. Injuries go to the top. |
| Owner or office | One page for the week: hours lost, extra work, what is waiting on whom. |

## Try it, no key needed

```bash
pip install -r requirements.txt
python jobs.py demo
python jobs.py approve jobs/demo 2026-12-14-1 --by YOUR-NAME
python jobs.py open jobs/demo --date 2026-12-14
python jobs.py week jobs/demo --date 2026-12-14
```

## Use it on a job

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
python jobs.py new jobs/unit3
python jobs.py report jobs/unit3 note.jpg
python jobs.py approve jobs/unit3 2026-12-14-1 --by Ray --drop 4 7
python jobs.py close jobs/unit3 3 --by Ray --how "permit signed"
```

`--drop` removes lines that are wrong. Put the number of days your contract gives you for written notice in
`job.json` as `notice_days`. Until you do, no deadline is shown.

## What keeps it honest

- Every line about the day carries the foreman's own words. If those words are not in the note, the report
  can't be approved until that line is dropped.
- "Seen before" has to point to a report a person approved.
- Hours count only when somebody wrote them down.
- Dates, totals and deadlines are plain code. Only reading the note uses Claude.
- A photo is typed out at the top so you can compare it with the page. The check above runs against that
  typed copy, so a misread word can still get through.

## What it does not do

It does not send anything, sign anything, price extra work, or decide whether something must be reported to
OSHA. It does not read your contract. Deadlines count calendar days from the day it happened.

## Test

```bash
pip install pytest
python -m pytest
```

## Before real data

- Ask the company's IT what may be sent to Claude. The model used here requires 30-day data retention.
- Keep client files out of this repo. `jobs/` is ignored by git for that reason.
