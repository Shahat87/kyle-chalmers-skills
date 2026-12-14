#!/usr/bin/env python3
"""Watch a per-session Codex mailbox file; one stdout line per new message."""
import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

SID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
MAX_TEXT = 6000
SEEN_KEEP = 500


def mailbox_dir() -> Path:
    override = os.getenv("CLAUDE_MAILBOX_DIR")
    return Path(override) if override else Path.home() / ".claude" / "mailbox"


def atomic_write(path: Path, data: str) -> None:
    tmp = path.with_name(path.name + ".tmp%d" % os.getpid())
    tmp.write_text(data, encoding="utf-8")
    os.replace(tmp, path)


def err(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", required=True)
    ap.add_argument("--poll", type=float, default=1.0)
    a = ap.parse_args()
    if not SID_RE.match(a.session):
        err("invalid session id")
        return 2
    d = mailbox_dir()
    d.mkdir(parents=True, exist_ok=True)
    box = d / (a.session + ".jsonl")
    state_p = d / (a.session + ".state.json")
    alive_p = d / (a.session + ".alive")

    offset, seen = 0, []
    try:
        st = json.loads(state_p.read_text(encoding="utf-8"))
        offset = int(st.get("offset", 0))
        seen = [x for x in st.get("seen", []) if isinstance(x, str)][-SEEN_KEEP:]
    except (OSError, ValueError, TypeError):
        pass
    seen_set = set(seen)

    def save() -> None:
        atomic_write(state_p, json.dumps({"offset": offset, "seen": seen[-SEEN_KEEP:]}))

    print("MAILBOX_READY session=%s offset=%d" % (a.session, offset), flush=True)
    last_hb = -1e9
    while True:
        now = time.monotonic()
        if now - last_hb >= 10:
            try:
                atomic_write(alive_p, "%s %d\n" % (datetime.now(timezone.utc).isoformat(), os.getpid()))
                last_hb = now
            except OSError as e:
                err("heartbeat failed: %s" % e)
        try:
            size = box.stat().st_size if box.exists() else 0
            if size < offset:
                offset = 0
            if size > offset:
                with open(box, "rb") as f:
                    f.seek(offset)
                    chunk = f.read()
                base = offset
                pos = 0
                while True:
                    nl = chunk.find(b"\n", pos)
                    if nl < 0:
                        break
                    line = chunk[pos:nl]
                    rec_off = base + pos
                    pos = nl + 1
                    new_off = base + pos
                    try:
                        rec = json.loads(line.decode("utf-8"))
                        if not (isinstance(rec, dict) and isinstance(rec.get("id"), str)
                                and isinstance(rec.get("text"), str)):
                            raise ValueError
                    except (ValueError, UnicodeDecodeError):
                        if line.strip():
                            print("MAILBOX_SKIP bad record at offset %d" % rec_off, flush=True)
                        offset = new_off
                        save()
                        continue
                    if rec["id"] not in seen_set:
                        text = rec["text"]
                        out = {"id": rec["id"], "from_name": str(rec.get("from_name", "")),
                               "reply_thread": str(rec.get("reply_thread", ""))}
                        if len(text) > MAX_TEXT:
                            text = text[:MAX_TEXT]
                            out["truncated"] = True
                        out["text"] = text
                        print("MAILBOX " + json.dumps(out, ensure_ascii=False), flush=True)
                        seen.append(rec["id"])
                        seen_set.add(rec["id"])
                        if len(seen) > SEEN_KEEP:
                            seen = seen[-SEEN_KEEP:]
                            seen_set = set(seen)
                    offset = new_off
                    save()
        except OSError as e:
            err("poll error: %s" % e)
        time.sleep(a.poll)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
