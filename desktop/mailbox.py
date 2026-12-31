#!/usr/bin/env python3
"""Email tool: read, triage, reply and send mail for any provider over IMAP/SMTP - standard library only.

Works with Gmail (app password), Outlook/Hotmail, Yahoo, iCloud, GMX, Zoho and any private IMAP server.

    python mailbox.py --selftest       # runs against an in-process fake IMAP/SMTP server

Sending is off by default (replies are saved to the Drafts folder instead). Enable with allow_send=True
(`--allow-send-email` in pilot.py). Deleting only ever moves a message to Trash; nothing is expunged.
"""
from __future__ import annotations

import email
import email.header
import email.policy
import email.utils
import imaplib
import re
import smtplib
import ssl
import sys
import time
from email.message import EmailMessage

PROVIDERS = {
    "gmail.com": ("imap.gmail.com", 993, "smtp.gmail.com", 587),
    "googlemail.com": ("imap.gmail.com", 993, "smtp.gmail.com", 587),
    "outlook.com": ("outlook.office365.com", 993, "smtp-mail.outlook.com", 587),
    "hotmail.com": ("outlook.office365.com", 993, "smtp-mail.outlook.com", 587),
    "live.com": ("outlook.office365.com", 993, "smtp-mail.outlook.com", 587),
    "msn.com": ("outlook.office365.com", 993, "smtp-mail.outlook.com", 587),
    "yahoo.com": ("imap.mail.yahoo.com", 993, "smtp.mail.yahoo.com", 587),
    "icloud.com": ("imap.mail.me.com", 993, "smtp.mail.me.com", 587),
    "me.com": ("imap.mail.me.com", 993, "smtp.mail.me.com", 587),
    "gmx.com": ("imap.gmx.com", 993, "mail.gmx.com", 587),
    "gmx.net": ("imap.gmx.com", 993, "mail.gmx.com", 587),
    "zoho.com": ("imap.zoho.com", 993, "smtp.zoho.com", 587),
}
TRASH_NAMES = ["Trash", "[Gmail]/Trash", "Deleted Items", "Deleted Messages", "INBOX.Trash"]
ARCHIVE_NAMES = ["Archive", "[Gmail]/All Mail", "Archives", "INBOX.Archive"]
DRAFTS_NAMES = ["Drafts", "[Gmail]/Drafts", "INBOX.Drafts"]


class MailError(RuntimeError):
    pass


def provider_for(address):
    domain = (address or "").rsplit("@", 1)[-1].lower().strip()
    return PROVIDERS.get(domain)


def decode_mime(value):
    if value is None:
        return ""
    try:
        return str(email.header.make_header(email.header.decode_header(value)))
    except Exception:
        return str(value)


def html_to_text(html):
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html or "")
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = (text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
                .replace("&quot;", '"').replace("&#39;", "'"))
    return re.sub(r"[ \t]+", " ", text)


def message_text(msg, limit=4000):
    """Best-effort plain text of an email.message.Message."""
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get("Content-Disposition") or "")
            if "attachment" in disp:
                continue
            if ctype == "text/plain":
                payload = part.get_payload(decode=True) or b""
                charset = part.get_content_charset() or "utf-8"
                return payload.decode(charset, "replace")[:limit]
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                payload = part.get_payload(decode=True) or b""
                charset = part.get_content_charset() or "utf-8"
                return html_to_text(payload.decode(charset, "replace"))[:limit]
        return ""
    payload = msg.get_payload(decode=True) or b""
    charset = msg.get_content_charset() or "utf-8"
    text = payload.decode(charset, "replace")
    if msg.get_content_type() == "text/html":
        text = html_to_text(text)
    return text[:limit]


def strip_quoted(body):
    """Drops quoted history ('> ...', 'On ... wrote:') so replies quote only new text."""
    out, cut = [], False
    for line in (body or "").splitlines():
        if line.startswith(">"):
            continue
        if re.match(r"^\s*On .+wrote:\s*$", line) or line.strip() == "-- ":
            cut = True
        if cut:
            continue
        out.append(line)
    return "\n".join(out).strip()


def reply_subject(subject):
    s = (subject or "").strip()
    if not s:
        return "Re: (no subject)"
    return s if s.lower().startswith("re:") else "Re: " + s


def build_reply(address, original, body_text):
    """Builds an EmailMessage replying to `original` (an email.message.Message with parsed headers)."""
    msg = EmailMessage()
    msg["From"] = address
    msg["To"] = original.get("Reply-To") or original.get("From") or ""
    msg["Subject"] = reply_subject(original.get("Subject"))
    orig_id = original.get("Message-ID")
    if orig_id:
        msg["In-Reply-To"] = orig_id
        refs = original.get("References")
        msg["References"] = (refs + " " + orig_id).strip() if refs else orig_id
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg.set_content(body_text)
    return msg


def summary_line(uid, msg):
    frm = decode_mime(msg.get("From"))
    subj = decode_mime(msg.get("Subject")) or "(no subject)"
    date = (msg.get("Date") or "").strip()
    flags = msg.get("X-Keywords") or ""
    return f"uid {uid} | {frm[:60]} | {subj[:80]} | {date[:31]}{(' | ' + flags) if flags else ''}"


class Mailbox:
    """Thin IMAP/SMTP wrapper. Factories injectable for tests."""

    def __init__(self, address, password, imap_host=None, imap_port=None, smtp_host=None, smtp_port=None,
                 allow_send=False, imap_factory=None, smtp_factory=None, timeout=30):
        preset = provider_for(address) or (None, None, None, None)
        self.address = address
        self.password = password
        self.imap_host = imap_host or preset[0]
        self.imap_port = int(imap_port or preset[1] or 993)
        self.smtp_host = smtp_host or preset[2]
        self.smtp_port = int(smtp_port or preset[3] or 587)
        if not self.imap_host or not self.smtp_host:
            raise MailError("unknown email provider for %s - set imap_host and smtp_host explicitly" % address)
        self.allow_send = bool(allow_send)
        self.timeout = timeout
        self._imap_factory = imap_factory or (lambda h, p, t: imaplib.IMAP4_SSL(h, p, ssl_context=ssl.create_default_context(), timeout=t))
        self._smtp_factory = smtp_factory
        self._box = None

    # ---------------------------------------------------------------- connections

    def _imap(self):
        if self._box is None:
            box = self._imap_factory(self.imap_host, self.imap_port, self.timeout)
            box.login(self.address, self.password)
            box.select("INBOX")
            self._box = box
        return self._box

    def close(self):
        if self._box is not None:
            try:
                self._box.logout()
            except Exception:
                pass
            self._box = None

    def _smtp(self):
        if self._smtp_factory:
            smtp = self._smtp_factory(self.smtp_host, self.smtp_port, self.timeout)
        else:
            smtp = smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=self.timeout)
            smtp.starttls(context=ssl.create_default_context())
        smtp.login(self.address, self.password)
        return smtp

    def _folder(self, names):
        for name in names:
            try:
                typ, _ = self._imap().select(name)
                if typ == "OK":
                    self._imap().select("INBOX")
                    return name
            except Exception:
                continue
        return None

    # ---------------------------------------------------------------- reading

    def list_messages(self, query="UNSEEN", limit=10):
        box = self._imap()
        typ, data = box.search(None, query or "UNSEEN")
        if typ != "OK":
            raise MailError("search failed")
        ids = (data[0] or b"").split()
        ids = ids[-max(1, min(int(limit), 50)):]
        out = []
        for uid in ids:
            typ, fetched = box.fetch(uid, "(RFC822.HEADER)")
            raw = b""
            if fetched:
                for part in fetched:
                    if isinstance(part, tuple):
                        raw = part[1]
                        break
            msg = email.message_from_bytes(raw)
            out.append(summary_line(uid.decode() if isinstance(uid, bytes) else uid, msg))
        return "\n".join(out) if out else "(no messages match %s)" % query

    def read_message(self, uid):
        typ, fetched = self._imap().fetch(str(uid), "(BODY.PEEK[])")
        raw = b""
        if fetched:
            for part in fetched:
                if isinstance(part, tuple):
                    raw = part[1]
                    break
        if not raw:
            raise MailError("message %s not found" % uid)
        msg = email.message_from_bytes(raw)
        header = "From: %s\nTo: %s\nSubject: %s\nDate: %s\n\n" % (
            decode_mime(msg.get("From")), decode_mime(msg.get("To")),
            decode_mime(msg.get("Subject")), msg.get("Date") or "")
        return header + strip_quoted(message_text(msg))

    # ---------------------------------------------------------------- acting

    def _fetch_message(self, uid):
        typ, fetched = self._imap().fetch(str(uid), "(BODY.PEEK[])")
        raw = b""
        if fetched:
            for part in fetched:
                if isinstance(part, tuple):
                    raw = part[1]
                    break
        if not raw:
            raise MailError("message %s not found" % uid)
        return email.message_from_bytes(raw)

    def reply(self, uid, body_text):
        """Replies to message `uid`. Sends when sending is allowed, otherwise saves a draft."""
        original = self._fetch_message(uid)
        msg = build_reply(self.address, original, body_text)
        if self.allow_send:
            smtp = self._smtp()
            try:
                smtp.send_message(msg)
            finally:
                try:
                    smtp.quit()
                except Exception:
                    pass
            return "sent reply to %s (subject: %s)" % (msg["To"], msg["Subject"])
        folder = self._folder(DRAFTS_NAMES)
        if not folder:
            raise MailError("no Drafts folder found and sending is disabled")
        self._imap().append(folder, "\\Draft", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        return "sending is disabled - saved the reply to %s as a draft (subject: %s)" % (folder, msg["Subject"])

    def send(self, to, subject, body_text):
        if not self.allow_send:
            return "sending is disabled (start with --allow-send-email to let the agent send new mail)"
        msg = EmailMessage()
        msg["From"] = self.address
        msg["To"] = to
        msg["Subject"] = subject or "(no subject)"
        msg["Date"] = email.utils.formatdate(localtime=True)
        msg.set_content(body_text)
        smtp = self._smtp()
        try:
            smtp.send_message(msg)
        finally:
            try:
                smtp.quit()
            except Exception:
                pass
        return "sent to %s (subject: %s)" % (to, msg["Subject"])

    def mark_read(self, uid):
        self._imap().store(str(uid), "+FLAGS", "(\\Seen)")
        return "marked uid %s as read" % uid

    def _move(self, uid, folder_names, what):
        box = self._imap()
        target = self._folder(folder_names)
        if not target:
            raise MailError("no %s folder found" % what)
        typ, _ = box.copy(str(uid), target)
        if typ != "OK":
            raise MailError("could not move message %s to %s" % (uid, target))
        box.store(str(uid), "+FLAGS", "(\\Deleted)")
        return "moved uid %s to %s (%s)" % (uid, target, what)

    def trash(self, uid):
        """Moves a message to Trash. Never expunges - it stays recoverable."""
        return self._move(uid, TRASH_NAMES, "trash")

    def archive(self, uid):
        """Moves a message out of the inbox into Archive / All Mail."""
        box = self._imap()
        target = self._folder(ARCHIVE_NAMES)
        if not target:
            self.mark_read(uid)
            return "no Archive folder - marked uid %s as read instead" % uid
        typ, _ = box.copy(str(uid), target)
        if typ != "OK":
            raise MailError("could not archive message %s" % uid)
        box.store(str(uid), "+FLAGS", "(\\Deleted)")
        return "archived uid %s to %s" % (uid, target)


# --------------------------------------------------------------------------- selftest (fake IMAP + SMTP)

_INBOX = {
    b"1": (b"From: Alice <alice@example.com>\r\nTo: me@gmail.com\r\nSubject: Invoice question\r\n"
          b"Message-ID: <msg1@example.com>\r\nDate: Tue, 30 Dec 2026 10:00:00 +0000\r\n"
          b"Content-Type: text/plain; charset=utf-8\r\n\r\n"
          b"Hi, could you send the invoice for November?\r\n\r\nOn Mon, someone wrote:\r\n> old quoted text\r\n"),
    b"2": (b"From: Shop News <news@shop.example>\r\nTo: me@gmail.com\r\nSubject: 50% off today\r\n"
          b"Message-ID: <msg2@example.com>\r\nDate: Tue, 30 Dec 2026 11:00:00 +0000\r\n"
          b"Content-Type: text/html; charset=utf-8\r\n\r\n<b>Big sale</b> only today!<br><a href='#'>Open</a>"),
}


class FakeIMAP:
    def __init__(self, host, port, timeout=None, **kw):
        self.host, self.port = host, port
        self.selected = None
        self.stored = []
        self.copied = []
        self.appended = []
        self.searched = []

    def login(self, user, password):
        if password != "pw":
            raise imaplib.IMAP4.error("bad credentials")
        return "OK", [b"logged in"]

    def select(self, folder):
        self.selected = folder
        return "OK", [b"1"]

    def search(self, charset, query):
        self.searched.append(query)
        return "OK", [b" ".join(_INBOX.keys()) if query == "ALL" else b"1 2"]

    def fetch(self, uid, spec):
        uid = uid.encode() if isinstance(uid, str) else uid
        raw = _INBOX.get(uid)
        if raw is None:
            return "OK", [None]
        if "HEADER" in spec:
            head = raw.split(b"\r\n\r\n", 1)[0] + b"\r\n\r\n"
            return "OK", [(b"1 (RFC822.HEADER {%d}" % len(head), head), b")"]
        return "OK", [(b"1 (BODY[] {%d}" % len(raw), raw), b")"]

    def store(self, uid, op, flags):
        self.stored.append((uid, op, flags))
        return "OK", []

    def copy(self, uid, folder):
        self.copied.append((uid, folder))
        return "OK", []

    def append(self, folder, flags, date, raw):
        self.appended.append((folder, raw))
        return "OK", []

    def logout(self):
        return "BYE", []


class FakeSMTP:
    def __init__(self, host, port, timeout):
        self.sent = []

    def starttls(self, context=None):
        pass

    def login(self, user, password):
        pass

    def send_message(self, msg):
        self.sent.append(msg)

    def quit(self):
        pass


def selftest():
    ok = True
    smtp_seen = []

    def smtp_factory(host, port, timeout):
        s = FakeSMTP(host, port, timeout)
        smtp_seen.append(s)
        return s

    box = Mailbox("me@gmail.com", "pw", allow_send=False, imap_factory=FakeIMAP, smtp_factory=smtp_factory)
    print("provider preset:", provider_for("someone@outlook.com"))
    listing = box.list_messages("ALL", 10)
    print("list:\n" + listing)
    ok = ok and "uid 1" in listing and "Invoice question" in listing and "uid 2" in listing
    body = box.read_message(1)
    print("read uid 1:\n" + body)
    ok = ok and "send the invoice" in body and "old quoted text" not in body
    r = box.reply(1, "Sure - invoice attached.\n\nBest, me")
    print("reply (send disabled):", r)
    folder, raw = box._box.appended[0]
    ok = ok and "draft" in r.lower() and folder == "Drafts" and b"Re: Invoice question" in raw \
        and b"In-Reply-To: <msg1@example.com>" in raw and b"To: Alice <alice@example.com>" in raw
    print("send (disabled):", box.send("bob@example.com", "Hi", "text"))
    ok = ok and len(smtp_seen) == 0
    box.allow_send = True
    r = box.reply(1, "Sending for real now")
    print("reply (send enabled):", r)
    ok = ok and len(smtp_seen) == 1 and len(smtp_seen[0].sent) == 1
    sent = smtp_seen[0].sent[0]
    ok = ok and sent["Subject"] == "Re: Invoice question" and sent["In-Reply-To"] == "<msg1@example.com>"
    print("send (enabled):", box.send("bob@example.com", "Hello Bob", "Body text"))
    ok = ok and len(smtp_seen) == 2 and len(smtp_seen[1].sent) == 1 and smtp_seen[1].sent[0]["To"] == "bob@example.com"
    print("mark_read:", box.mark_read(2), "| trash:", box.trash(2), "| archive:", box.archive(1))
    ok = ok and ("2", "+FLAGS", "(\\Seen)") in box._box.stored
    ok = ok and box._box.copied[0][1] in TRASH_NAMES and box._box.copied[1][1] in ARCHIVE_NAMES
    ok = ok and not any("EXPUNGE" in str(s).upper() for s in box._box.stored)
    bad = Mailbox("me@gmail.com", "wrong", imap_factory=FakeIMAP, smtp_factory=smtp_factory)
    try:
        bad.list_messages("UNSEEN")
        ok = False
    except Exception as e:
        print("bad login refused:", type(e).__name__)
    try:
        Mailbox("x@unknown-domain.test", "pw", imap_factory=FakeIMAP, smtp_factory=smtp_factory)
        ok = False
    except MailError as e:
        print("unknown provider handled:", e)
    print("MAILBOX SELFTEST", "OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    print("usage: python mailbox.py --selftest")
