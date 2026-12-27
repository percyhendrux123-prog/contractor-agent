# contractor-agent

For contractors working with Claude.

A foreman's note (text or photo) becomes a draft daily report: safety flags, missing sign-offs,
repeat events, open questions and follow-ups. Nothing is sent; a person checks every report.

All data in `sample_data/` is made up.

## Run

```bash
pip install -r requirements.txt
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
python report.py sample_data/note.txt --history sample_data/past_reports.txt
```

## Test

```bash
python -m pytest
```

## Before real data

- Ask the company's IT what may be sent to Claude. The model used here requires 30-day data retention.
- Keep client files out of this repo.
