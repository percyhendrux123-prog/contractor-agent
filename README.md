# contractor-agent

For contractors working with Claude.

A foreman sends a note or a photo of one. Out comes a draft daily report, and the job remembers what is
still open: the x-ray that never came back, the permit nobody signed, the extra work nobody wrote up.

No report or follow-up is sent. A person checks every report before it counts. All data in `sample_data/` is made up.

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

## Text it in

Try the inbox with the made-up job. No account, phone or key is needed. The offline demo shows the draft
and who texted it; it does not read the photo. Text-in runs on Linux or macOS. The offline path supports
Python 3.9; live note reading needs Python 3.10 or newer for the Claude SDK.

```bash
python jobs.py demo
python text_in.py try jobs/demo --from +12025550101 --text "Welded pipe."
```

Add `--photo note.jpg` to try a local photo. On a real job, put a phone-to-name map in `job.json`, for
example `"phones": {"+12025550101": "Ray"}`. List a number on just one job.
Set the job's time zone there too, for example `"timezone": "America/Chicago"`, so evening texts get
the right report date and notice deadline. Without it, text-in uses the server's local time, often UTC.

A live setup needs a Twilio number that can receive photos, a public HTTPS address in front of this server,
and Claude access for the worker. Aim Twilio's incoming message POST at that exact address. Set `PUBLIC_URL`
to the same address, `TWILIO_AUTH_TOKEN` for signature checks and `TWILIO_ACCOUNT_SID` for private photo downloads.
Set `ANTHROPIC_API_KEY` for reading the notes. Keep keys out of `job.json` and keep the `jobs/` folder private.
Run `python text_in.py serve` behind the HTTPS proxy, keeping the webhook path and query unchanged.
Whoever runs it pays for the live number, US registration and the texts. The live webhook has **not** been tested with a real carrier.

The sender gets a receipt, not a report. Send JPEG, PNG or WebP, up to 10 MB in one text. Photo links must
start on `twilio.com` or a subdomain. Downloads use HTTPS on port 443 and can follow redirects on the same
host or to `mms.twiliocdn.com`, without sending credentials again. If the bytes turn out not to be a photo
after the receipt, the reason is left in `jobs/<job>/inbox/<id>/message.json` for the office.
`python text_in.py work` retries failed drafts once. A person still uses `jobs.py approve` to check and approve them.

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

It does not send reports or follow-ups, sign anything, price extra work, or decide whether something must be reported to
OSHA. It does not read your contract. Deadlines count calendar days from the day it happened.

## Test

```bash
pip install pytest
python -m pytest
```

## Before real data

- Ask the company's IT what may be sent to Claude. The model used here requires 30-day data retention.
- Keep client files out of this repo. `jobs/` is ignored by git for that reason.
