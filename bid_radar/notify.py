"""Morning heads-up: save a Gmail draft (never send) listing new high-scoring bids.

Runs after the sweep. It reads the digest JSON the sweep just wrote, keeps the rows that
are new since the previous run, score at or above `min_score` and sit in one of `states`,
drops any it has already put in an earlier draft, and saves one draft to the account's own
mailbox over IMAP. A quiet day saves nothing.

Settings live under `notify.draft` in config. The account address belongs in
config.local.yaml (this repository is public). The password is a Google App Password read
from the environment variable named by `password_env`; it is never printed or logged."""
from __future__ import annotations

import datetime as dt
import html
import imaplib
import json
import os
import time
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from pathlib import Path

_ABBREV = {
    "AZ": "Arizona", "CA": "California", "CO": "Colorado", "KS": "Kansas", "NE": "Nebraska",
    "NM": "New Mexico", "NV": "Nevada", "OK": "Oklahoma", "TX": "Texas", "UT": "Utah",
    "WY": "Wyoming", "ID": "Idaho", "MT": "Montana", "SD": "South Dakota",
}
DRAFTS_MAILBOX = '"[Gmail]/Drafts"'


def _state(location: str) -> str:
    loc = (location or "").strip()
    return _ABBREV.get(loc.upper(), loc)


def pick(digest: dict, states: list[str], min_score: int, already: set[str]) -> list[dict]:
    """New rows worth a draft, best first."""
    wanted = {s.lower() for s in states}
    rows = [r for r in digest.get("new", [])
            if r.get("score", 0) >= min_score
            and _state(r.get("location", "")).lower() in wanted
            and r["uid"] not in already]
    return sorted(rows, key=lambda r: (-r.get("score", 0), r.get("closing") or "9999", r.get("title", "")))


def _closing(value: str | None) -> str:
    if not value:
        return ""
    try:
        d = dt.datetime.fromisoformat(value)
    except ValueError:
        return value
    return f"{d:%a} {d.month}/{d.day}" + ("" if (d.hour, d.minute) == (0, 0) else f" {d:%I:%M %p}".replace(" 0", " "))


def _title(r: dict) -> str:
    return " ".join((r.get("title") or "").split())


def build_message(rows: list[dict], digest: dict, account: str, as_of: dt.datetime,
                  digest_path: str = "") -> EmailMessage:
    n = len(rows)
    day = f"{as_of:%a} {as_of.month}/{as_of.day}"
    subject = f"Bid Radar: {n} new bid{'s' if n != 1 else ''} worth a look ({day})"
    down = [f"{name} ({info.get('health')})" for name, info in sorted(digest.get("sources", {}).items())
            if info.get("health") not in ("ok", None)]

    lead = (f"{n} new since the last sweep, score 4 and up, in Colorado and nearby states. "
            "Run /bid-radar-triage in Claude Code to add any of them to VOS.")
    text = [lead, ""]
    for r in rows:
        text += [f"[{r.get('score')}] {_title(r)}",
                 f"    {r.get('agency') or 'agency not listed'} | {_state(r.get('location', ''))} | closes {_closing(r.get('closing')) or 'not listed'}",
                 f"    {r.get('url')}"]
        if r.get("score_note"):
            text.append(f"    {r['score_note']}")
        text.append("")
    if down:
        text.append("Not checked this morning: " + ", ".join(down) + ".")
    if digest_path:
        text.append(f"Full digest: {digest_path}")

    cell = 'style="padding:6px 10px;border-bottom:1px solid #ddd;vertical-align:top"'
    trs = []
    for r in rows:
        note = f'<br><span style="color:#777">{html.escape(r["score_note"])}</span>' if r.get("score_note") else ""
        trs.append(
            f"<tr><td {cell}><b>{r.get('score')}</b></td>"
            f'<td {cell}><a href="{html.escape(r.get("url") or "", quote=True)}">{html.escape(_title(r))}</a>{note}</td>'
            f"<td {cell}>{html.escape(r.get('agency') or '')}</td>"
            f"<td {cell}>{html.escape(_state(r.get('location', '')))}</td>"
            f"<td {cell}>{html.escape(_closing(r.get('closing')))}</td></tr>")
    head = 'style="text-align:left;padding:6px 10px;border-bottom:2px solid #999"'
    body = [f"<p>{html.escape(lead)}</p>",
            '<table style="border-collapse:collapse;font-family:Arial,sans-serif;font-size:13px">',
            f"<tr><th {head}>Score</th><th {head}>Bid</th><th {head}>Agency</th><th {head}>State</th><th {head}>Closes</th></tr>",
            *trs, "</table>"]
    if down:
        body.append(f"<p>Not checked this morning: {html.escape(', '.join(down))}.</p>")
    if digest_path:
        body.append(f'<p style="color:#777">Full digest: {html.escape(digest_path)}</p>')

    msg = EmailMessage()
    msg["From"] = account
    msg["To"] = account
    msg["Subject"] = subject
    msg["Date"] = format_datetime(as_of.astimezone())
    msg["Message-ID"] = make_msgid(domain=account.split("@")[-1])
    msg.set_content("\n".join(text))
    msg.add_alternative('<div style="font-family:Arial,sans-serif;font-size:13px">' + "\n".join(body) + "</div>",
                        subtype="html")
    return msg


def save_draft(msg: EmailMessage, account: str, password: str) -> None:
    """Append the message to Gmail's Drafts folder. Nothing is sent."""
    with imaplib.IMAP4_SSL("imap.gmail.com") as m:
        m.login(account, password.replace(" ", ""))
        typ, data = m.append(DRAFTS_MAILBOX, r"(\Draft)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        if typ != "OK":
            raise RuntimeError(f"IMAP append refused: {data!r}")


def load_ledger(path: Path) -> set[str]:
    try:
        return set(json.loads(path.read_text(encoding="utf-8")).get("uids", []))
    except (FileNotFoundError, ValueError):
        return set()


def save_ledger(path: Path, uids: set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"updated": dt.datetime.now().isoformat(timespec="seconds"),
                                "uids": sorted(uids)}, indent=1), encoding="utf-8")


def latest_digest(output_dir: Path) -> Path | None:
    files = sorted(output_dir.glob("bid-radar-*.json"))
    return files[-1] if files else None


def run(cfg: dict, data_dir: Path, output_dir: Path, now: dt.datetime, dry_run: bool = False,
        digest_file: Path | None = None, saver=save_draft) -> int:
    """Returns 0 when it saved a draft or had nothing to say, non-zero on a real failure."""
    opts = (cfg.get("notify") or {}).get("draft") or {}
    if not opts.get("enabled") and not dry_run:
        print("draft: off (notify.draft.enabled is false)")
        return 0
    path = digest_file or latest_digest(output_dir)
    if not path:
        print("draft: no digest found")
        return 0
    digest = json.loads(path.read_text(encoding="utf-8"))
    as_of = dt.datetime.fromisoformat(digest["as_of"])
    if digest_file is None and as_of.date() != now.date():
        print(f"draft: newest digest is from {as_of.date()}, not today; nothing saved")
        return 0
    ledger_path = data_dir / "drafted.json"
    already = load_ledger(ledger_path)
    rows = pick(digest, opts.get("states", ["Colorado"]), int(opts.get("min_score", 4)), already)
    if not rows:
        print("draft: nothing new at the threshold; no draft")
        return 0
    account = opts.get("account") or ""
    msg = build_message(rows, digest, account or "me@example.com", as_of, str(path.with_suffix(".md")))
    if dry_run:
        print(msg.get_body(("plain",)).get_content())
        print(f"draft (dry run): {len(rows)} rows, subject: {msg['Subject']}")
        return 0
    password = os.environ.get(opts.get("password_env") or "SMTP_APP_PASSWORD", "")
    if not account or not password:
        print("draft: account or app password missing; no draft saved")
        return 4
    try:
        saver(msg, account, password)
    except (imaplib.IMAP4.error, OSError, RuntimeError) as e:
        print(f"draft: could not save ({type(e).__name__}); will retry these rows next run")
        return 3
    save_ledger(ledger_path, already | {r["uid"] for r in rows})
    print(f"draft: saved to Gmail Drafts, {len(rows)} rows, subject: {msg['Subject']}")
    return 0
