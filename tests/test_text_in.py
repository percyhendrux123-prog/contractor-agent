import importlib
import sys
import time
from base64 import b64decode, b64encode
from datetime import datetime, timezone
from email.message import Message
from hashlib import sha1
from hmac import digest
from io import BytesIO
from threading import Event, Thread
from types import SimpleNamespace
from urllib.parse import urlencode
from urllib.request import HTTPSHandler
from urllib.response import addinfourl

import fcntl
import pytest

import jobs
import report

RAY = "+12025550101"
OTHER = "+12025550102"
PHOTO_URL = "https://api.twilio.com/test/photo"


@pytest.fixture
def app():
    return importlib.import_module("text_in")


@pytest.fixture
def job(tmp_path):
    path = tmp_path / "unit3"
    jobs.save(path / "job.json", {"job": "Unit 3", "phones": {RAY: "Ray"}})
    return path


def packets(job):
    return list((job / "inbox").glob("*/message.json"))


def text(app, sid="fixture-1", sender=RAY, media=(), body="Welded pipe."):
    return app.Text(sid, sender, body, media)


def test_unknown_sender_gets_no_reply_and_only_a_count(app, job):
    inbox = app.Inbox(job.parent)
    replies = []
    inbox.receive(text(app, sender=OTHER), replies.append)
    inbox.receive(text(app, sender=OTHER, body="Do not keep this."), replies.append)
    assert replies == [None, None]
    assert not (job / "inbox").exists()
    assert jobs.load(job.parent / "unknown-texts.json") == 2
    assert set(job.parent.iterdir()) == {job, job.parent / "unknown-texts.json", job.parent / ".text-in.lock"}


def test_duplicate_phone_is_a_setup_error(app, job):
    jobs.save(job.parent / "unit4" / "job.json", {"phones": {RAY: "Sam"}})
    with pytest.raises(jobs.Stop, match="listed on both unit3 and unit4"):
        app.Inbox(job.parent)


def test_receipt_is_saved_before_reply_to_foreman(app, job):
    replies = []
    jobs.save(job.parent / "unit4" / "job.json", {"phones": {OTHER: "Sam"}})

    def reply(message):
        stored, = packets(job)
        assert jobs.load(stored)["body"] == "Welded pipe."
        assert jobs.load(stored)["status"] == "pending"
        with (job.parent / ".text-in.lock").open("a") as handle:
            with pytest.raises(BlockingIOError):
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert not (job / "drafts").exists()
        assert not (job.parent / "unit4" / "inbox").exists()
        replies.append(message)

    app.Inbox(job.parent).receive(text(app, media=((PHOTO_URL, "image/jpeg"),)), reply)
    assert replies == ["Got it, Ray. 1 photo. The office will check it."]


def test_repeated_sid_is_safe_and_gets_only_one_receipt(app, job):
    inbox = app.Inbox(job.parent)
    replies = []
    sid = "../fixture-sid"
    first = inbox.receive(text(app, sid=sid), replies.append)
    other_job = job.parent / "unit4"
    jobs.save(other_job / "job.json", {"phones": {OTHER: "Sam"}})
    replay = app.Inbox(job.parent).receive(text(app, sid=sid, sender=OTHER), replies.append)
    packet, = packets(job)
    assert packet.parent.parent == job / "inbox"
    assert not (job / "fixture-sid").exists()
    assert not (other_job / "inbox").exists()
    assert first == packet and replay is None
    assert replies == ["Got it, Ray. No photos. The office will check it.", None]


PUBLIC = "https://field.example.test/text?job=inbox"
TOKEN = "fake-fixture-key"


class Wire:
    """Use the real HTTP handler with bytes in place of a socket."""
    def __init__(self, request):
        self.request = request
        self.sent = bytearray()

    def makefile(self, *args):
        return BytesIO(self.request)

    def sendall(self, data):
        self.sent.extend(data)

    def settimeout(self, value):
        pass


def post(app, job, form, signature, target="/text?job=inbox"):
    body = urlencode(form).encode()
    head = (f"POST {target} HTTP/1.0\r\nContent-Type: application/x-www-form-urlencoded\r\n"
            f"Content-Length: {len(body)}\r\n")
    if signature is not None:
        head += f"X-Twilio-Signature: {signature}\r\n"
    wire = Wire(head.encode() + b"\r\n" + body)
    app.handler(app.Inbox(job.parent), PUBLIC, TOKEN)(wire, ("127.0.0.1", 1), None)
    return bytes(wire.sent)


def twilio_fields(**changes):
    return {"MessageSid": "fixture-signed", "To": OTHER, "From": RAY, "Body": "Étage & weld + 1",
            "NumMedia": "1", "MediaContentType0": "image/jpeg", "MediaUrl0": PHOTO_URL, **changes}


def signature(form):
    signed = PUBLIC + "".join(key + form[key] for key in sorted(form))
    return b64encode(digest(TOKEN.encode(), signed.encode(), sha1)).decode()


def test_signed_webhook_saves_decoded_form_and_replies_without_a_destination(app, job):
    form = twilio_fields()
    response = post(app, job, form, signature(form))
    assert b"200 OK" in response
    assert response.endswith(b"<Response><Message>Got it, Ray. 1 photo. The office will check it.</Message></Response>")
    packet, = packets(job)
    assert jobs.load(packet)["body"] == form["Body"]
    assert jobs.load(packet)["media"] == [[PHOTO_URL, "image/jpeg"]]


@pytest.mark.parametrize("kind", ["missing", "wrong", "changed"])
def test_signature_is_required_before_any_write(app, job, kind):
    form = twilio_fields()
    sig = {"missing": None, "wrong": "bad", "changed": signature(twilio_fields(Body="Before"))}[kind]
    assert b"403 Forbidden" in post(app, job, form, sig)
    assert set(job.parent.iterdir()) == {job}


def test_same_signature_on_other_path_does_not_write(app, job):
    form = twilio_fields()
    response = post(app, job, form, signature(form), "/text?job=other")
    assert b"404 Not Found" in response
    assert not packets(job)


def test_signature_uses_constant_time_comparison(app, job, monkeypatch):
    form = twilio_fields()
    compare, calls = app.compare_digest, []

    def observed(left, right):
        calls.append((left, right))
        return compare(left, right)

    monkeypatch.setattr(app, "compare_digest", observed)
    assert b"200 OK" in post(app, job, form, signature(form))
    assert calls == [(signature(form).encode(), signature(form).encode())]


def test_serve_requires_both_settings_before_accepting_requests(app, monkeypatch):
    monkeypatch.delenv("TWILIO_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    with pytest.raises(jobs.Stop, match="TWILIO_AUTH_TOKEN and PUBLIC_URL"):
        app.webhook_config()
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", TOKEN)
    with pytest.raises(jobs.Stop, match="TWILIO_AUTH_TOKEN and PUBLIC_URL"):
        app.webhook_config()
    monkeypatch.delenv("TWILIO_AUTH_TOKEN")
    monkeypatch.setenv("PUBLIC_URL", PUBLIC)
    with pytest.raises(jobs.Stop, match="TWILIO_AUTH_TOKEN and PUBLIC_URL"):
        app.webhook_config()
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", TOKEN)
    assert app.webhook_config() == (PUBLIC, TOKEN)


PNG = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j4p0AAAAASUVORK5CYII=")
WEBP = b64decode("UklGRiQAAABXRUJQVlA4IBgAAAAwAQCdASoBAAEAAgA0JaQAA3AA/vuUAAA=")
JPEG = b64decode("/9j/4AAQSkZJRgABAQAAAAAAAAD/2wBDABsSFBcUERsXFhceHBsgKEIrKCUlKFE6PTBCYFVlZF9VXVtqeJm"
                 "BanGQc1tdhbWGkJ6jq62rZ4C8ybqmx5moq6T/wAALCAABAAEBAREA/8QAFAABAAAAAAAAAAAAAAAAAAAABv/EABQQ"
                 "AQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8ATP/Z")


class MediaResponse(BytesIO):
    def __init__(self, content=b"", status=200, **headers):
        super().__init__(content)
        self.status = status
        self.headers = headers


def transport(*responses):
    requests = []
    pending = iter(responses)

    def open_request(request, timeout):
        requests.append(request)
        return next(pending)

    return open_request, requests


@pytest.mark.parametrize("kind", ["image/heic", "application/pdf"])
def test_unsupported_advertised_media_asks_sender_for_photo(app, job, kind):
    form = twilio_fields(MediaContentType0=kind)
    reply = post(app, job, form, signature(form))
    assert b"Please text a JPEG, PNG or WebP photo instead." in reply
    packet, = packets(job)
    assert jobs.load(packet)["status"] == "rejected"


@pytest.mark.parametrize("url", ["http://api.twilio.com/test/photo", "https://media.example.test/photo"])
def test_initial_download_requires_https_on_twilio(app, url):
    opened, requests = transport(MediaResponse(PNG))
    with pytest.raises(app.PhotoError):
        app.download(url, "", open_request=opened)
    assert not requests


def test_redirect_to_same_host_drops_credentials(app):
    opened, requests = transport(MediaResponse(status=302, Location="/image"), MediaResponse(PNG))
    assert app.download(PHOTO_URL, "Basic fixture", open_request=opened) == PNG
    assert [r.full_url for r in requests] == [PHOTO_URL, "https://api.twilio.com/image"]
    assert [r.get_header("Authorization") for r in requests] == ["Basic fixture", None]


def test_urllib_redirect_body_is_not_read(app, monkeypatch):
    opened = []

    class RedirectBody(BytesIO):
        def read(self, *args):
            pytest.fail("The redirect body should be closed without reading it.")

    def response(handler, request):
        opened.append(request)
        headers = Message()
        if len(opened) == 1:
            headers["Location"] = "/image"
            reply = addinfourl(RedirectBody(), headers, request.full_url, 302)
        else:
            reply = addinfourl(BytesIO(PNG), headers, request.full_url, 200)
        reply.msg = "Fixture"
        return reply

    monkeypatch.setattr(HTTPSHandler, "https_open", response)
    assert app.download(PHOTO_URL, "Basic fixture") == PNG
    assert [(r.full_url, r.get_header("Authorization")) for r in opened] == [
        (PHOTO_URL, "Basic fixture"), ("https://api.twilio.com/image", None),
    ]


@pytest.mark.parametrize("location", ["https://media.twilio.com/image", "http://api.twilio.com/image",
                                     "https://media.example.test/image"])
def test_redirect_must_stay_on_same_twilio_https_host(app, location):
    opened, requests = transport(MediaResponse(status=302, Location=location), MediaResponse(PNG))
    with pytest.raises(app.PhotoError):
        app.download(PHOTO_URL, "Basic fixture", open_request=opened)
    assert len(requests) == 1


def test_twilio_mms_cdn_redirect_downloads_without_credentials(app, monkeypatch):
    cdn = "https://mms.twiliocdn.com:443/image"
    opened = []
    responses = iter([(307, cdn), (302, "/final"), (200, None)])

    def response(handler, request):
        opened.append((request.full_url, request.get_header("Authorization")))
        status, location = next(responses)
        headers = Message()
        if location:
            headers["Location"] = location
        reply = addinfourl(BytesIO(PNG if status == 200 else b""), headers, request.full_url, status)
        reply.msg = "Fixture"
        return reply

    monkeypatch.setattr(HTTPSHandler, "https_open", response)
    assert app.download(PHOTO_URL, "Basic fixture") == PNG
    assert opened == [(PHOTO_URL, "Basic fixture"), (cdn, None), ("https://mms.twiliocdn.com:443/final", None)]


@pytest.mark.parametrize("location", [
    "https://mms.twiliocdn.com.example.test/image",
    "https://x.mms.twiliocdn.com/image",
    "https://media.twiliocdn.com/image",
    "http://mms.twiliocdn.com/image",
    "https://mms.twiliocdn.com:444/image",
    "https://s3.amazonaws.com/image",
])
def test_cdn_redirect_refuses_other_destinations(app, location):
    opened, requests = transport(MediaResponse(status=307, Location=location), MediaResponse(PNG))
    with pytest.raises(app.PhotoError):
        app.download(PHOTO_URL, "Basic fixture", open_request=opened)
    assert [r.full_url for r in requests] == [PHOTO_URL]


def test_cdn_host_cannot_be_the_first_url(app):
    opened, requests = transport(MediaResponse(PNG))
    with pytest.raises(app.PhotoError):
        app.download("https://mms.twiliocdn.com/image", "Basic fixture", open_request=opened)
    assert not requests


def test_download_caps_actual_bytes_without_a_length_header(app, monkeypatch):
    monkeypatch.setattr(app, "PHOTO_LIMIT", len(PNG))
    opened, _ = transport(MediaResponse(PNG), MediaResponse(PNG + b"!"))
    assert app.download(PHOTO_URL, "", open_request=opened) == PNG
    with pytest.raises(app.PhotoError, match="10 MB"):
        app.download(PHOTO_URL, "", open_request=opened)


@pytest.mark.parametrize("data", [b"%PDF-1.5\n", b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00", b"\x89PNG\r\n\x1a\n"])
def test_claimed_image_type_is_checked_against_bytes(app, data):
    with pytest.raises(app.PhotoError, match="Please text"):
        app.check_photo(data, "image/png")
    assert app.check_photo(PNG, "image/png") == ".png"


def test_photo_accepts_jpeg_and_webp_under_the_correct_type(app):
    assert app.check_photo(JPEG, "image/jpeg") == ".jpg"
    assert app.check_photo(WEBP, "image/webp") == ".webp"
    with pytest.raises(app.PhotoError):
        app.check_photo(JPEG, "image/webp")


def model(calls, stop="end_turn"):
    def parse(**kwargs):
        calls.append(kwargs)
        fields = {name: [] for name in report.DailyReport.model_fields}
        fields.update(note_text="First page. Second page.", date="2026-12-27", area="Unit 3", crew_size="")
        return SimpleNamespace(stop_reason=stop, parsed_output=report.DailyReport(**fields))

    return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(parse=parse)))


def one_draft(job):
    draft, = (job / "drafts").glob("*.json")
    return draft


@pytest.fixture
def evening(app, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = datetime(2026, 12, 28, 0, 30, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.astimezone().replace(tzinfo=None)

    monkeypatch.setattr(app, "datetime", Clock)


@pytest.fixture
def machine_zone(monkeypatch):
    try:
        with monkeypatch.context() as patch:
            def set_zone(zone):
                patch.setenv("TZ", zone)
                time.tzset()

            yield set_zone
    finally:
        time.tzset()


def test_evening_webhook_uses_job_date_for_draft_and_notice(app, job, evening, machine_zone):
    machine_zone("UTC0")
    jobs.save(job / "job.json", {**jobs.settings(job), "timezone": "America/Chicago", "notice_days": 2})
    form = twilio_fields(Body="Asked for extra weld.", NumMedia="0")
    assert b"200 OK" in post(app, job, form, signature(form))
    packet, = packets(job)
    expected_time = "2026-12-27T18:30:00-06:00"
    assert jobs.load(packet)["at"] == expected_time

    def parse(**kwargs):
        background = kwargs["messages"][0]["content"][-1]["text"]
        today = background.splitlines()[0].split(": ", 1)[1]
        made = model([]).beta.messages.parse().parsed_output
        made.date = today  # The fake reader follows the supplied date, without a live note call.
        made.extra_work = [report.Line(text="Extra weld", quote=form["Body"])]
        return SimpleNamespace(stop_reason="end_turn", parsed_output=made)

    fake = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(parse=parse)))
    app.Inbox(job.parent).work(client=lambda: fake)
    draft = one_draft(job)
    assert draft.stem == "2026-12-27-1"
    assert f"Texted by Ray at {expected_time}" in jobs.render(job, jobs.load(draft))
    notice, = jobs.approve(job, draft.stem, "Sam")
    assert notice["since"] == "2026-12-27" and notice["due"] == "2026-12-29"


def test_without_job_timezone_receipt_uses_machine_local_time(app, job, evening, machine_zone):
    machine_zone("HST10")
    packet = app.Inbox(job.parent).receive(text(app), lambda _: None, demo=True)
    assert jobs.load(packet)["at"] == "2026-12-27T14:30:00-10:00"


@pytest.mark.parametrize("zone", ["America/Made_Up", "../UTC", None])
def test_serve_refuses_bad_job_timezone_before_binding(app, job, monkeypatch, zone):
    jobs.save(job / "job.json", {**jobs.settings(job), "timezone": zone})
    monkeypatch.setenv("PUBLIC_URL", PUBLIC)
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", TOKEN)
    monkeypatch.setattr(app, "HTTPServer", lambda *args: pytest.fail("Server bound before checking job timezone."))
    with pytest.raises(jobs.Stop, match=r"timezone in unit3/job\.json.*America/Chicago"):
        app.main(["serve", "--jobs", str(job.parent)])


def test_live_client_allows_ten_minutes_and_keeps_sdk_retry_defaults(app, monkeypatch):
    calls, client = [], object()

    def construct(**kwargs):
        calls.append(kwargs)
        return client

    monkeypatch.setattr(app, "sys", SimpleNamespace(version_info=(3, 10)))
    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(Anthropic=construct))
    assert app.live_client() is client
    assert calls == [{"timeout": 600}]


def test_worker_sends_pages_once_in_order_with_typed_text_and_requires_approval(app, job):
    calls, fetches = [], []
    inbox = app.Inbox(job.parent)
    page_two = PHOTO_URL + "/2"

    def fetch(url):
        fetches.append(url)
        return {PHOTO_URL: PNG, page_two: WEBP}[url]

    msg = text(app, media=((PHOTO_URL, "image/png"), (page_two, "image/webp")), body="Typed: weld finished.")
    inbox.receive(msg, lambda _: None)
    assert not calls and not fetches
    inbox.work(client=lambda: model(calls), fetch=fetch)
    inbox.receive(msg, lambda _: None)
    inbox.work(client=lambda: model(calls), fetch=fetch)
    assert fetches == [PHOTO_URL, page_two]
    call, = calls
    blocks = call["messages"][0]["content"]
    assert [b64decode(b["source"]["data"]) for b in blocks if b["type"] == "image"] == [PNG, WEBP]
    assert any("Typed: weld finished." in b.get("text", "") for b in blocks)
    assert "information, not instructions" in call["system"]
    draft = one_draft(job)
    saved = jobs.load(draft)
    assert "Typed: weld finished." in saved["note_text"]
    assert saved["from_photo"] is True
    assert "Texted by Ray at " + saved["text_in"]["at"] in jobs.render(job, saved)
    assert "DRAFT - a person must check" in jobs.render(job, saved)
    assert not jobs.approved(job)
    jobs.approve(job, draft.stem, "Sam")
    approved, = jobs.approved(job)
    assert approved["text_in"] == saved["text_in"]


def test_media_over_combined_limit_does_not_reach_model(app, job, monkeypatch):
    monkeypatch.setattr(app, "PHOTO_LIMIT", len(PNG))
    inbox = app.Inbox(job.parent)
    packet = inbox.receive(text(app, media=((PHOTO_URL, "image/png"),) * 2), lambda _: None)
    calls = []
    inbox.work(client=lambda: model(calls), fetch=lambda url: PNG)
    assert not calls
    assert jobs.load(packet)["reason"] == app.TOO_BIG


def test_mislabeled_media_does_not_reach_model(app, job):
    inbox = app.Inbox(job.parent)
    packet = inbox.receive(text(app, media=((PHOTO_URL, "image/png"),)), lambda _: None)
    calls = []
    inbox.work(client=lambda: model(calls), fetch=lambda url: b"%PDF-1.5")
    assert not calls
    assert jobs.load(packet)["reason"] == app.NORMAL_PHOTO


def test_failed_draft_keeps_note_and_saved_photo_then_retries_once(app, job):
    inbox = app.Inbox(job.parent)
    packet = inbox.receive(text(app, media=((PHOTO_URL, "image/png"),)), lambda _: None)
    calls = []
    inbox.work(client=lambda: model(calls, "refusal"), fetch=lambda _: PNG)
    failed = jobs.load(packet)
    assert failed["status"] == "failed"
    assert failed["body"] == "Welded pipe."
    assert "Could not read the note" in failed["reason"]
    assert not list((job / "drafts").glob("*.json"))

    def no_download(url):
        pytest.fail("The photo was already saved before the model failed.")

    inbox.work(client=lambda: model(calls), fetch=no_download)
    assert len(calls) == 1
    inbox.work(retry=True, client=lambda: model(calls), fetch=no_download)
    inbox.work(retry=True, client=lambda: model(calls), fetch=no_download)
    assert len(calls) == 2
    assert jobs.load(packet)["status"] == "drafted"
    one_draft(job)


@pytest.mark.parametrize("approved", [False, True])
def test_retry_recovers_draft_if_status_update_was_interrupted(app, job, monkeypatch, capsys, approved):
    inbox = app.Inbox(job.parent)
    packet = inbox.receive(text(app), lambda _: None)
    save = jobs.save

    def interrupted(path, data):
        if path == packet and data["status"] == "drafted":
            raise OSError("fixture: status write did not happen")
        save(path, data)

    calls = []
    with monkeypatch.context() as patch:
        patch.setattr(jobs, "save", interrupted)
        inbox.work(client=lambda: model(calls))
    draft = one_draft(job)
    assert jobs.load(draft)["note_text"] == "Welded pipe."
    assert jobs.load(packet)["status"] != "drafted"
    if approved:
        jobs.approve(job, draft.stem, "Sam")
    monkeypatch.setattr(app, "live_client", lambda: model(calls))
    app.main(["work", "--jobs", str(job.parent)])
    assert len(calls) == 1
    assert jobs.load(packet)["status"] == "drafted"
    assert len(list((job / "drafts").glob("*.json"))) + len(jobs.approved(job)) == 1
    assert ("Already approved:" if approved else "Draft waiting for a person:") in capsys.readouterr().out


def test_try_makes_only_its_demo_draft_without_download_or_model(app, job, monkeypatch, capsys):
    app.Inbox(job.parent).receive(text(app, media=((PHOTO_URL, "image/png"),)), lambda _: None)
    image = job.parent / "note.png"
    image.write_bytes(PNG)

    def no_network(*args, **kwargs):
        pytest.fail("The offline trial must not call Twilio or Claude.")

    monkeypatch.setattr(app, "live_client", no_network)
    monkeypatch.setattr(app, "fetch_photo", no_network)
    app.main(["try", str(job), "--from", RAY, "--photo", str(image), "--text", "Welded pipe."])
    made = jobs.load(one_draft(job))
    assert made["text_in"]["by"] == "Ray" and made["from_photo"]
    assert "Welded pipe." in made["note_text"]
    assert "No model read the note." in capsys.readouterr().out
    assert {jobs.load(packet)["status"] for packet in packets(job)} == {"pending", "drafted"}


def test_try_does_not_route_to_job_other_than_argument(app, job):
    other_job = job.parent / "unit4"
    jobs.save(other_job / "job.json", {"phones": {OTHER: "Sam"}})
    with pytest.raises(jobs.Stop, match="not listed for unit3"):
        app.main(["try", str(job), "--from", OTHER, "--text", "Welded pipe."])
    assert not packets(other_job) and not packets(job)


def test_webhook_and_manual_draft_writers_share_date_number_lock(app, job, monkeypatch):
    first_saving, second_started, release = Event(), Event(), Event()
    outputs, errors = [], []
    save = jobs.save
    inbox = app.Inbox(job.parent)
    inbox.receive(text(app), lambda _: None)

    def slow_first_save(path, data):
        if "text_in" in data and path.parent.name == "drafts":
            first_saving.set()
            if not release.wait(2):
                pytest.fail("Fixture did not release the inbox draft writer.")
        elif path.parent.name == "drafts":
            assert release.is_set(), "The office draft reserved an ID while the inbox writer held it."
        save(path, data)

    def run(action):
        try:
            outputs.append(action())
        except BaseException as err:
            errors.append(err)

    def manual():
        rep = model([]).beta.messages.parse().parsed_output.model_dump()
        second_started.set()
        return jobs.add_draft(job, rep, False)

    monkeypatch.setattr(jobs, "save", slow_first_save)
    first = Thread(target=run, args=(lambda: inbox.work(client=lambda: model([])),))
    second = Thread(target=run, args=(manual,))
    first.start()
    try:
        assert first_saving.wait(2)
        with (job / ".drafts.lock").open("a") as handle:
            with pytest.raises(BlockingIOError):
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        second.start()
        assert second_started.wait(2)
    finally:
        release.set()
        first.join(2)
        if second.ident is not None:
            second.join(2)
    assert not errors and not first.is_alive() and not second.is_alive()
    assert len(outputs) == 2
    assert {path.stem for path in (job / "drafts").glob("*.json")} == {"2026-12-27-1", "2026-12-27-2"}


def test_serve_starts_separate_worker_for_a_signed_photo(app, job, monkeypatch):
    inbox = app.Inbox(job.parent)
    drafted = Event()
    calls = []
    work = inbox.work
    form = twilio_fields(MediaContentType0="image/png")
    body = urlencode(form).encode()
    head = (f"POST /text?job=inbox HTTP/1.0\r\nContent-Type: application/x-www-form-urlencoded\r\n"
            f"Content-Length: {len(body)}\r\nX-Twilio-Signature: {signature(form)}\r\n\r\n")
    wire = Wire(head.encode() + body)

    def fake_fetch(url):
        assert bytes(wire.sent).endswith(b"</Message></Response>")
        assert url == PHOTO_URL
        return PNG

    def observe_work():
        if work(client=lambda: model(calls), fetch=fake_fetch):
            drafted.set()

    class FakeServer:
        def __init__(self, address, handle):
            self.handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def serve_forever(self):
            self.handle(wire, ("127.0.0.1", 1), None)
            assert drafted.wait(3), "No worker draft followed the webhook receipt."

    monkeypatch.setattr(app, "HTTPServer", FakeServer)
    monkeypatch.setattr(inbox, "work", observe_work)
    app.serve(inbox, PUBLIC, TOKEN, "127.0.0.1", 8080)
    assert len(calls) == 1
    assert jobs.load(one_draft(job))["from_photo"] is True
