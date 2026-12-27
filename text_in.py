"""Take in a foreman's text and leave a daily report for the office to check."""

import argparse
import os
import re
import sys
from base64 import b64encode
from dataclasses import dataclass
from datetime import date, datetime, timezone
from hashlib import sha256
from hmac import compare_digest, digest
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from urllib.parse import parse_qsl, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import jobs
import report

NORMAL_PHOTO = "Please text a JPEG, PNG or WebP photo instead."
MAX_FORM = 128 * 1024
MAX_PAGES = 10
PHOTO_LIMIT = 10_000_000
TOO_BIG = "The photos are over 10 MB. Send smaller photos."


@dataclass(frozen=True)
class Text:
    sid: str
    sender: str
    body: str
    media: tuple = ()  # (URL, advertised content type), in page order


def twilio_text(form: bytes, signature: str, public_url: str, token: str) -> Text:
    """The carrier boundary: verify Twilio's form signature, then map to a text."""
    pairs = parse_qsl(form.decode("utf-8"), keep_blank_values=True, strict_parsing=True,
                      errors="strict", max_num_fields=100)
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Repeated form field.")
    signed = public_url + "".join(key + fields[key] for key in sorted(fields))
    expected = b64encode(digest(token.encode(), signed.encode(), "sha1"))
    if not compare_digest(expected, signature.encode()):
        raise PermissionError("Bad signature.")
    try:
        count = int(fields["NumMedia"])
        if not 0 <= count <= MAX_PAGES or not fields["MessageSid"] or not fields["From"] or not fields["To"]:
            raise ValueError("Bad text fields.")
        media = tuple((fields[f"MediaUrl{i}"], fields[f"MediaContentType{i}"].split(";", 1)[0].strip().lower())
                      for i in range(count))
        return Text(fields["MessageSid"], fields["From"], fields["Body"], media)
    except KeyError as err:
        raise ValueError("Missing text fields.") from err


def webhook_config():
    url = os.getenv("PUBLIC_URL", "")
    token = os.getenv("TWILIO_AUTH_TOKEN", "")
    if not url or not token:
        raise jobs.Stop("Set TWILIO_AUTH_TOKEN and PUBLIC_URL before serving texts.")
    try:
        parts = urlsplit(url)
        if (not url.isascii() or any(c.isspace() for c in url) or parts.scheme != "https"
                or not parts.hostname or "@" in parts.netloc or "#" in url):
            raise ValueError
        _ = parts.port
    except ValueError:
        raise jobs.Stop("PUBLIC_URL must be the full public HTTPS webhook URL.") from None
    return url, token


def handler(inbox, public_url, token):
    path = urlsplit(public_url)
    target = (path.path or "/") + ("?" + path.query if "?" in public_url else "")

    class Webhook(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, *args):
            pass  # Do not log request data, headers or URLs.

        def do_POST(self):
            if self.path != target:
                return self.send_error(404)
            if self.headers.get_content_type() != "application/x-www-form-urlencoded":
                return self.send_error(415)
            try:
                lengths = self.headers.get_all("Content-Length", [])
                if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,6}", lengths[0])
                        or self.headers.get("Transfer-Encoding") is not None):
                    return self.send_error(400)
                length = int(lengths[0])
                if not 0 < length <= MAX_FORM:
                    return self.send_error(413)
                body = self.rfile.read(length)
                if len(body) != length:
                    return self.send_error(400)
                signatures = self.headers.get_all("X-Twilio-Signature", [])
                if len(signatures) != 1:
                    return self.send_error(403)
                message = twilio_text(body, signatures[0], public_url, token)
            except PermissionError:
                return self.send_error(403)
            except (ValueError, TimeoutError):
                return self.send_error(400)
            inbox.receive(message, self.reply)

        def reply(self, message):
            inner = f"<Message>{escape(message)}</Message>" if message else ""
            body = f"<Response>{inner}</Response>".encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/xml; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()

    return Webhook


class PhotoError(jobs.Stop):
    pass


def media_host(url, *, from_host=None):
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (not url.isascii() or re.search(r"[\x00-\x20\x7f\\]", url)
                or parts.scheme != "https" or parts.port not in (None, 443) or "@" in parts.netloc or not host):
            raise ValueError
        if from_host is None and not re.fullmatch(r"(?:[a-z0-9-]+\.)*twilio\.com", host):
            raise ValueError
    except ValueError:
        raise PhotoError("The photo link must be on Twilio over HTTPS.") from None
    if from_host is not None and host not in (from_host, "mms.twiliocdn.com"):
        raise PhotoError("The photo link redirected to a different host.")
    return host


class NoRedirect(HTTPRedirectHandler):
    def http_error_302(self, req, fp, code, msg, headers):
        return fp  # Read the Location ourselves. Do not read the redirect body.

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


def download(url, authorization, *, open_request=None):
    host = media_host(url)
    open_request = open_request or build_opener(ProxyHandler({}), NoRedirect()).open
    for hop in range(5):
        request = Request(url)
        if hop == 0 and authorization:
            request.add_header("Authorization", authorization)
        try:
            with open_request(request, timeout=10) as response:
                if response.status in (301, 302, 303, 307, 308):
                    location = response.headers.get("Location")
                    if not location:
                        raise PhotoError("The photo link redirected without a destination.")
                    url = urljoin(url, location)
                    host = media_host(url, from_host=host)
                    continue
                data = response.read(PHOTO_LIMIT + 1)
                if len(data) > PHOTO_LIMIT:
                    raise PhotoError(TOO_BIG)
                return data
        except (OSError, HTTPException, ValueError):
            raise PhotoError("Could not download the photo. Check the Twilio media access and try again.") from None
    raise PhotoError("The photo link redirected too many times.")


def check_photo(data, advertised=None):
    """Check image container markers, not filenames or HTTP headers."""
    suffix = None
    if len(data) >= 8 and data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
        suffix = ".jpg"
    elif (len(data) >= 45 and data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
          and data.endswith(b"\x00\x00\x00\x00IEND\xaeB`\x82")):
        suffix = ".png"
    elif (len(data) >= 20 and data.startswith(b"RIFF") and data[8:12] == b"WEBP"
          and int.from_bytes(data[4:8], "little") == len(data) - 8
          and data[12:16] in (b"VP8 ", b"VP8L", b"VP8X")):
        suffix = ".webp"
    if not suffix or (advertised and report.IMAGE_TYPES[suffix] != advertised):
        raise PhotoError(NORMAL_PHOTO)
    return suffix


class Inbox:
    def __init__(self, root: Path):
        if os.name != "posix":
            raise jobs.Stop("Text-in needs a POSIX system such as Linux or macOS.")
        if not root.is_dir():
            raise jobs.Stop("No jobs folder. Start a job with jobs.py new or jobs.py demo.")
        self.root = root
        self.jobs = sorted(p.parent for p in root.glob("*/job.json"))
        self.phones = {}
        self.timezones = {}
        for job in self.jobs:
            settings = jobs.settings(job)
            try:
                self.timezones[job] = ZoneInfo(settings["timezone"]) if "timezone" in settings else None
            except (TypeError, ValueError, ZoneInfoNotFoundError):
                raise jobs.Stop(f"Set timezone in {job.name}/job.json to a name such as America/Chicago.") from None
            phones = settings.get("phones", {})
            if not isinstance(phones, dict):
                raise jobs.Stop(f"Put a number-to-name map in {job.name}/job.json as phones.")
            for number, name in phones.items():
                if not re.fullmatch(r"\+[1-9][0-9]{6,14}", number) or not isinstance(name, str) or not name.strip():
                    raise jobs.Stop(f"Check the phone numbers and names in {job.name}/job.json.")
                if number in self.phones:
                    other, _ = self.phones[number]
                    raise jobs.Stop(f"A phone number is listed on both {other.name} and {job.name}. List it once.")
                self.phones[number] = job, name.strip()
        self.lock = root / ".text-in.lock"

    def receive(self, message, reply, *, photo=None, demo=False):
        """Save first. Keep this receipt out of the worker's batch until the reply is written."""
        with jobs.locked(self.lock):
            if message.sender not in self.phones:
                count = self.root / "unknown-texts.json"
                jobs.save(count, jobs.load(count, 0) + 1)
                reply(None)
                return None
            job, name = self.phones[message.sender]
            key = sha256(message.sid.encode("utf-8")).hexdigest()
            if any((p / "inbox" / key / "message.json").exists() for p in self.jobs):
                reply(None)
                return None
            packet = job / "inbox" / key / "message.json"
            media = message.media
            if photo is not None:
                suffix, data = photo
                save_photo(packet.parent / f"page-1{suffix}", data)
                media = ((None, report.IMAGE_TYPES[suffix]),)
            rejected = any(kind not in report.IMAGE_TYPES.values() for _, kind in media)
            count = len(media)
            pages = "No photos" if not count else f"{count} photo" + ("s" if count != 1 else "")
            at = datetime.now(timezone.utc).astimezone(self.timezones[job])
            record = {"body": message.body, "media": media, "demo": demo,
                      "by": name, "at": at.isoformat(timespec="seconds"),
                      "status": "rejected" if rejected else "pending"}
            if rejected:
                record["reason"] = NORMAL_PHOTO
            jobs.save(packet, record)
            reply(NORMAL_PHOTO if rejected else f"Got it, {name}. {pages}. The office will check it.")
            return packet

    def work(self, *, retry=False, only=None, client=None, fetch=None):
        with jobs.locked(self.lock):
            batch = [only] if only else [p for job in self.jobs for p in sorted((job / "inbox").glob("*/message.json"))]
        results = []
        for packet in batch:
            job = packet.parents[2]
            try:
                with jobs.locked(job / ".text-work.lock"):
                    record = jobs.load(packet)
                    if record and (record["status"] == "pending" or (retry and record["status"] == "failed")):
                        results.append((packet, draft_text(job, packet, record, client or live_client,
                                                           fetch or fetch_photo)))
            except (OSError, ValueError):
                # A disk error may prevent even recording an error in the inbox. Leave it for another pass.
                print("Could not read or update a text in the inbox. Check the job folder.", file=sys.stderr)
        return results


def save_photo(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def read_photo(path):
    with path.open("rb") as handle:
        return handle.read(PHOTO_LIMIT + 1)


def pages_for(packet, record, fetch):
    paths, total = [], 0
    for i, (url, kind) in enumerate(record["media"], 1):
        suffix = next(s for s, t in report.IMAGE_TYPES.items() if t == kind)
        path = packet.parent / f"page-{i}{suffix}"
        cached = path.exists()
        if not cached and (record["demo"] or not url):
            raise PhotoError("The local photo is missing from the inbox.")
        data = read_photo(path) if cached else fetch(url)
        total += len(data)
        if total > PHOTO_LIMIT:
            raise PhotoError(TOO_BIG)
        check_photo(data, kind)
        if not cached:
            save_photo(path, data)
        paths.append(path)
    return paths


def saved_draft(job, key):
    # Approval writes to reports before removing the draft. Check those folders in that order of removal.
    for folder in ("drafts", "reports"):
        for path in (job / folder).glob("*.json"):
            try:
                prior = jobs.load(path, {})
            except FileNotFoundError:
                continue  # A person approved the draft while we were looking.
            if prior.get("text_in", {}).get("id") == key:
                return path
    return None


def draft_text(job, packet, record, client, fetch):
    key = packet.parent.name
    path = saved_draft(job, key)
    if path is None:
        try:
            photos = pages_for(packet, record, fetch)
            note = photos[0] if photos else packet.parent / "note.txt"
            if not photos:
                note.write_text(record["body"], encoding="utf-8")
            today = record["at"][:10]
            try:
                reader = demo_client(today) if record["demo"] else client()
                rep = report.make_report(reader, note, today, jobs.open_text(job), jobs.history(job),
                                         more_photos=photos[1:], text=record["body"] if photos else "").model_dump()
            except jobs.Stop:
                raise
            except Exception:
                # Provider exceptions can include request data. Keep only a plain, local reason.
                raise jobs.Stop("Could not read the note. Check the model setup and try again.") from None
            try:
                date.fromisoformat(rep["date"])
            except ValueError:
                raise jobs.Stop("Could not tell what day the note is for. Check the note and try again.") from None
            rep["text_in"] = {"id": key, "by": record["by"], "at": record["at"]}
            path = jobs.add_draft(job, rep, bool(photos))
        except jobs.Stop as err:
            jobs.save(packet, {**record, "status": "failed", "reason": str(err)})
            return None
        except OSError:
            jobs.save(packet, {**record, "status": "failed", "reason": "Could not save the draft or photos. Check the job folder."})
            return None
    record.pop("reason", None)
    jobs.save(packet, {**record, "status": "drafted", "draft": path.stem})
    return path


def fetch_photo(url):
    sid = os.getenv("TWILIO_ACCOUNT_SID", "")
    token = os.getenv("TWILIO_AUTH_TOKEN", "")
    auth = "Basic " + b64encode(f"{sid}:{token}".encode()).decode("ascii") if sid and token else ""
    return download(url, auth)


def live_client():
    if sys.version_info < (3, 10):
        raise jobs.Stop("Live note reading needs Python 3.10 or newer. Run text_in.py work there.")
    import anthropic

    return anthropic.Anthropic(timeout=600)


def demo_client(today):
    def parse(**kwargs):
        fields = {name: [] for name in report.DailyReport.model_fields}
        photos = sum(b["type"] == "image" for b in kwargs["messages"][0]["content"])
        fields.update(note_text="\n".join(["[unreadable]"] * photos), date=today, area="Offline example",
                      crew_size="not checked", open_questions=["This is a demo. No model read the note."])
        return SimpleNamespace(stop_reason="end_turn", parsed_output=report.DailyReport(**fields))

    return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(parse=parse)))


def serve(inbox, url, token, listen, port):
    stop = Event()

    def worker():
        while not stop.is_set():
            try:
                inbox.work()
            except OSError:
                print("Could not open the inbox. Check the jobs folder.", file=sys.stderr)
            stop.wait(1)

    with HTTPServer((listen, port), handler(inbox, url, token)) as server:
        Thread(target=worker, name="text-in-worker", daemon=True).start()
        print("Ready to take texts. The office still checks each draft.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="cmd", required=True)
    web = subs.add_parser("serve", help="receive texts and draft reports")
    work = subs.add_parser("work", help="draft waiting texts and retry failures once")
    for cmd in (web, work):
        cmd.add_argument("--jobs", type=Path, default=Path("jobs"))
    web.add_argument("--listen", default="127.0.0.1")
    web.add_argument("--port", default=8080, type=int)
    trial = subs.add_parser("try", help="try the same inbox with no phone, key or network")
    trial.add_argument("job", type=Path)
    trial.add_argument("--from", dest="sender", required=True)
    trial.add_argument("--photo", type=Path)
    trial.add_argument("--text", default="")
    args = parser.parse_args(argv)

    if args.cmd == "serve":
        url, token = webhook_config()
        serve(Inbox(args.jobs), url, token, args.listen, args.port)
    elif args.cmd == "work":
        for packet, path in Inbox(args.jobs).work(retry=True):
            if path:
                label = "Already approved" if path.parent.name == "reports" else "Draft waiting for a person"
                print(f"{label}: {path}")
            else:
                print(f"{packet}: {jobs.load(packet)['reason']}")
    else:
        inbox = Inbox(args.job.parent)
        if inbox.phones.get(args.sender, (None,))[0] != args.job:
            raise jobs.Stop(f"That number is not listed for {args.job.name}. Check phones in job.json.")
        photo = None
        if args.photo:
            data = read_photo(args.photo)
            if len(data) > PHOTO_LIMIT:
                raise PhotoError(TOO_BIG)
            photo = check_photo(data), data
        elif not args.text.strip():
            raise jobs.Stop("Add --photo or --text to try a note.")
        packet = inbox.receive(Text(uuid4().hex, args.sender, args.text), print, photo=photo, demo=True)
        inbox.work(only=packet)
        record = jobs.load(packet)
        if record["status"] != "drafted":
            raise jobs.Stop(record.get("reason", "The text is saved, but no draft is ready yet."))
        draft = args.job / "drafts" / (record["draft"] + ".json")
        print(jobs.render(args.job, jobs.load(draft)))
        print(f"\nDraft: {draft}")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (jobs.Stop, OSError) as err:
        sys.exit(str(err))
