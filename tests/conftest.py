"""Tests run without Postgres, Mailpit or a model: SQLite, a fake SMTP server and a scripted LLM."""
import os

os.environ["CLOCK_NOW"] = "2027-01-11T09:00:00+00:00"  # Monday; calendar seeded around it

import pytest  # noqa: E402

from app import db, tools  # noqa: E402
from app.seed import seed  # noqa: E402


class FakeMailbox:
    """Stands in for SMTP + the Mailpit API."""

    def __init__(self):
        self.messages = []

    def smtp(self, *a, **kw):
        box = self

        class _SMTP:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def send_message(self, msg):
                box.messages.append(msg)

        return _SMTP()

    def _addr(self, header):
        h = str(header)
        return (h.split("<")[-1].rstrip(">") if "<" in h else h).lower()

    def _summary(self, i, m):
        return {"id": str(i), "message_id": m["Message-ID"], "subject": m["Subject"], "to": [self._addr(m["To"])],
                "from": self._addr(m["From"]), "attachments": sum(1 for _ in m.iter_attachments())}

    def find(self, message_id):
        for i, m in enumerate(self.messages):
            if m["Message-ID"].strip("<>") == message_id.strip("<>"):
                return self._summary(i, m)
        return None

    def latest_from(self, sender, to):
        for i in range(len(self.messages) - 1, -1, -1):
            m = self.messages[i]
            if self._addr(m["From"]) == sender.lower() and self._addr(m["To"]) == to.lower():
                return {"id": str(i), "message_id": m["Message-ID"], "subject": m["Subject"],
                        "text": m.get_body(("plain",)).get_content(), "from": sender, "date": None}
        return None


@pytest.fixture()
def mailbox(monkeypatch, tmp_path):
    db.configure(f"sqlite:///{tmp_path}/test.db")
    seed(reset=True)
    box = FakeMailbox()
    monkeypatch.setattr(tools.smtplib, "SMTP", box.smtp)
    monkeypatch.setattr(tools.Tools, "email_find", lambda self, mid: box.find(mid))

    def latest_from(self, sender):
        out = box.latest_from(sender, tools.config.SALES_EMAIL)
        self.tracer.record(self.agent, "tool", "email_latest_from", {"from": sender}, {"result": out})
        return out

    monkeypatch.setattr(tools.Tools, "email_latest_from", latest_from)
    monkeypatch.setattr(tools.Tools, "email_thread", lambda self, a: [])
    return box


def scripted(classify=None, paragraph="Thanks for getting in touch about automating your document intake. "
             "An intro call is the best next step to understand your process.", reply=None):
    """A FakeLLM responder that answers by which agent is asking."""
    def respond(system, user):
        if "Classify the enquiry" in system:
            return classify or {"category": "buyer", "need": "strong", "need_summary": "automate document intake",
                                "timeline": "now", "evidence": "automate"}
        if "main paragraph" in system:
            return {"paragraph": paragraph}
        if "offered meeting times" in system:
            return reply or {"intent": "accept", "option": 2, "weekday": None, "part_of_day": None, "time": None}
        raise AssertionError("unexpected prompt")
    return respond
