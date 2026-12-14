#!/usr/bin/env python3
"""Post a message to a Claude Code session's file mailbox (Windows-safe)."""
import argparse
import json
import os
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

SID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
MAX_TEXT = 100000
FRESH_S = 60


def mailbox_dir() -> Path:
    override = os.getenv("CLAUDE_MAILBOX_DIR")
    return Path(override) if override else Path.home() / ".claude" / "mailbox"


def fail(msg: str, code: int = 2) -> None:
    print(json.dumps({"status": "error", "error": msg}), file=sys.stderr)
    sys.exit(code)


def heartbeat(alive: Path):
    """Return (active, iso_time_or_None)."""
    try:
        raw = alive.read_text(encoding="utf-8").split()
        ts = datetime.fromisoformat(raw[0])
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - ts).total_seconds()
        return age < FRESH_S, raw[0]
    except (OSError, ValueError, IndexError):
        return False, None


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("post")
    p.add_argument("--session", required=True)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--message")
    g.add_argument("--message-file")
    p.add_argument("--from-name", default="Codex")
    p.add_argument("--reply-thread", default=os.getenv("CODEX_THREAD_ID", ""))
    s = sub.add_parser("status")
    s.add_argument("--session", required=True)
    a = ap.parse_args()

    if not SID_RE.match(a.session):
        fail("invalid session id")
    d = mailbox_dir()
    box = d / (a.session + ".jsonl")
    alive = d / (a.session + ".alive")

    if a.cmd == "status":
        active, hb = heartbeat(alive)
        print(json.dumps({"mailbox": str(box), "exists": box.exists(),
                          "watcher_active": active, "heartbeat": hb}))
        return

    if a.message_file:
        try:
            text = Path(a.message_file).read_text(encoding="utf-8")
        except OSError as e:
            fail("cannot read message file: %s" % e)
    else:
        text = a.message
    if not text.strip():
        fail("empty message")
    if len(text) > MAX_TEXT:
        fail("message too long (%d > %d)" % (len(text), MAX_TEXT))
    rec = {"id": uuid.uuid4().hex, "at": datetime.now(timezone.utc).isoformat(),
           "from_name": a.from_name, "reply_thread": a.reply_thread, "text": text}
    line = (json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8")
    try:
        d.mkdir(parents=True, exist_ok=True)
        with open(box, "ab") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
    except OSError as e:
        fail("write failed: %s" % e, 1)
    active, _ = heartbeat(alive)
    out = {"status": "posted", "id": rec["id"], "mailbox": str(box), "watcher_active": active}
    if not active:
        out["note"] = ("No active watcher; Claude reads this once someone tells that session "
                       "to watch the Codex mailbox.")
    print(json.dumps(out))


if __name__ == "__main__":
    main()
