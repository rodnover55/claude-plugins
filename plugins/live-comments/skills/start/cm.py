#!/usr/bin/env python3
"""Live discussions of a Claude Code session: a server for the browser and commands for Claude.

One server serves all sessions: http://127.0.0.1:8765. Each session has its
own page /<session id> — a tree of topics. A topic is the discussion of one
question; its page is /<session id>/<topic id>. The page /<session id>/diff
reviews the changes of the session's git repository: file diffs, staging of
files, blocks and selected lines, discarding changes of files and blocks,
comments on lines. The server does not serve the HTML file: the file is
opened as file://, and the embed.js script written into it (the embed
command) creates topics from selected fragments and highlights fragments
that have topics.
The default session is CLAUDE_CODE_SESSION_ID.

    cm.py open [--label TEXT]   start the server if it is not running
                                (detached from the session), connect the
                                session, print the link
    cm.py embed PAGE            write the session's embed.js script into an
                                HTML file or a template with </body>: before
                                the last </body>, without it at the end; an
                                embed.js script written before is replaced
    cm.py embed --print         print the script line without writing it
    cm.py wait                  wait for the first topic of the session where
                                something awaits Claude, or for the "Apply
                                resolved" plan, and print it; after the
                                SessionEnd hook it does not end
    cm.py reply ID [-f FILE] [--title TEXT] [--followup] [--working]
                                reply in a topic (Markdown from FILE or stdin);
                                --title — the topic's question in one line;
                                --followup — an addition to the previous reply;
                                --working — Claude keeps working on the topic
                                after this reply
    cm.py branch ID -f FILE [--message MID] [--title TEXT]
                                open subquestions of a topic: one or more
                                questions after the first one — of user
                                message MID, which still awaits the reply to
                                the first question, or without MID — raised
                                by Claude, whose reply in the topic asks the
                                first one; --title — the topic's question in
                                one line
    cm.py resolve ID (--decision TEXT | -f FILE)
                                record the decision and resolve the topic;
                                -f — the decision from FILE
    cm.py close ID              close the topic without a decision at the
                                user's request
    cm.py applied ID [-f FILE] [--failed]
                                mark the resolved topic of the "Apply
                                resolved" plan applied, with the report of
                                what was done (Markdown from FILE or stdin)
                                as a reply in it; --failed — the item was not
                                carried out: the report says why, and the
                                topic stays resolved and leaves the plan
    cm.py ask -f FILE           top-level topics on behalf of Claude: questions
                                the user decides
    cm.py chat -f FILE          top-level topics on behalf of the user: the
                                user's questions from the chat
    cm.py thread ID             the whole topic
    cm.py show                  short tree of the session's topics
    cm.py activity [TEXT] [--topic ID]
                                what Claude is doing now, in the header of the
                                session's pages instead of "Claude is
                                listening"; --topic — also above the reply
                                field of topic ID; without TEXT — the default
                                phrases
    cm.py image FILE...         upload images to the session and print their
                                addresses for messages; leave deletes them
                                with the session
    cm.py leave                 close the session: delete its discussion and
                                its images and print it; the last one stops
                                the server
    cm.py disconnect [--hook]   disconnect the session and keep its discussion;
                                the last one stops the server; --hook — the
                                SessionEnd hook: the session from the hook JSON
                                on stdin, quiet, never starts the server; the
                                session's wait does not end
    cm.py sessions              the sessions that have files on the disk, the
                                oldest first: label, state, the directory
                                where the Claude Code session was started,
                                size, last activity
    cm.py purge ID...           delete sessions with all their files for good:
                                the discussion, the images, the kept
                                auto-apply; the last connected one stops the
                                server
    cm.py serve                 the server in the current process (open starts
                                it by itself)
    cm.py stop                  stop the server; wait commands restart it from
                                the current cm.py

FILE of branch, ask and chat is a JSON list [{"title": question in one line,
"text": question text}]. All commands except serve, stop, sessions and
purge accept --session ID. Storage: ~/.local/share/live-comments/sessions/<session id>.json
($XDG_DATA_HOME/live-comments/sessions when XDG_DATA_HOME is set), the
images of a session in ~/.local/share/live-comments/images/<session id>. The
fonts of the pages: ~/.config/live-comments/fonts.json ($XDG_CONFIG_HOME
when set), their files in ~/.local/share/live-comments/fonts; the colors of
the pages: ~/.config/live-comments/theme.json.
"""

import argparse
import base64
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import statusfeed

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "live-comments/sessions"
SERVER_LOG = DATA.parent / "server.log"
# Auto-apply of each session closed by leave: the next open of the session takes it.
KEPT_AUTO_APPLY = DATA / "auto-apply"
# Auto-apply last chosen by the user in any session: new sessions start with it.
AUTO_APPLY_DEFAULT = DATA.parent / "auto-apply-default"
# The user's fonts of the pages and the copies of their font files.
FONTS_FILE = statusfeed.BAR_DIR / "fonts.json"
FONTS_DIR = DATA.parent / "fonts"
# The font roles of the pages and the CSS variable of each.
FONT_ROLES = {"text": "--lc-font", "mono": "--lc-mono"}
FONT_TYPES = {".woff2": ("font/woff2", "woff2"), ".woff": ("font/woff", "woff"),
              ".ttf": ("font/ttf", "truetype"), ".otf": ("font/otf", "opentype")}
FONT_FAMILY = re.compile(r'^[^"\\;{}<>\n\r]{1,80}$')
# The images of each session's messages, uploaded by the image command: deleted with the session.
IMAGES_DIR = DATA.parent / "images"
IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp",
               "avif": "image/avif", "svg": "image/svg+xml"}
IMAGE_MAX = 20 * 1024 * 1024
# How many first bytes of a file image_type needs.
IMAGE_HEAD = 65536
IMAGE_NAME = re.compile(r"^i[0-9a-f]{1,40}\.(?:png|jpg|gif|webp|avif|svg)$")
# The user's colors of the pages, the names of the colors of the palette and
# the CSS values of --lc-scheme for the schemes the theme may force.
THEME_FILE = statusfeed.BAR_DIR / "theme.json"
THEME_COLORS = ("bg", "card", "text", "muted", "line", "accent", "accent-soft", "bad", "good", "warn",
                "user", "on-accent", "add", "del", "hl", "hl-answered", "hl-resolved", "code-keyword",
                "code-string", "code-number", "code-comment", "code-title", "code-type")
THEME_SCHEMES = {"light": "light", "dark": "dark"}
COLOR = re.compile(r"^(#[0-9a-fA-F]{3,8}|[a-zA-Z]{3,30}|[a-z-]{3,12}\([-\w\s.,%/#+]{1,120}\))$")
HOST = "127.0.0.1"
PORT = 8765
ORIGIN = f"http://{HOST}:{PORT}"
# The address of an image of a session in the text of a message: 1 — the session, 2 — the name.
IMAGE_URL = re.compile(re.escape(ORIGIN) + r"/api/([A-Za-z0-9_-]{1,80})/images/(i[0-9a-f]{1,40}\.(?:png|jpg|gif|webp|avif|svg))")
VERSION = 41
STATIC = {"app.js": "text/javascript", "app.css": "text/css", "diff.js": "text/javascript",
          "embed.js": "text/javascript", "embed.css": "text/css"}
SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
STATE_NAME = {"open": "open", "resolved": "resolved", "applied": "applied", "closed": "closed"}
# The line of the embed.js script of a session that embed writes into a page:
# a script of 127.0.0.1 with data-session, its attributes in any order and on
# any lines, taking whole lines — a template that trims whitespace may glue it
# to the text before it. Other scripts and examples inside a line stay.
EMBED_LINE = re.compile(r'(?:^[ \t]*|(?<=\S))<script\b'
                        r'(?=[^>]*\bsrc=["\']http://127\.0\.0\.1:\d+/embed\.js["\'])'
                        r'(?=[^>]*\bdata-session=["\'][A-Za-z0-9_-]{1,80}["\'])[^>]*>\s*</script>'
                        r'[ \t]*(?:\r?\n|\Z|(?=</[Bb][Oo][Dd][Yy]\s*>))', re.M)

# Comments of HTML and of template engines (Jinja and Django, Handlebars and
# Mustache, ERB, Go templates): a </body> in them is not the end of the body.
RAW_TEXT = re.compile(r"(<(script|style|textarea)\b[^>]*>)(.*?)(</\2\s*>)", re.S | re.I)
PAGE_COMMENT = re.compile(r"<!--.*?-->|\{#.*?#\}|\{%-?\s*comment\s*-?%\}.*?\{%-?\s*endcomment\s*-?%\}"
                          r"|\{\{!--.*?--\}\}|\{\{!.*?\}\}|<%#.*?%>|\{\{-?\s*/\*.*?\*/\s*-?\}\}", re.S)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def new_id(prefix):
    return prefix + format(int(time.time() * 1000), "x") + os.urandom(2).hex()


# This run of the server: a page that has the state of another run gets the whole state.
BOOT = new_id("b")


def title_of(t):
    """Returns the topic's question in one line: the topic title, and without
    it the beginning of the first message, at most 90 characters."""
    if t.get("title"):
        return t["title"]
    line = " ".join((t["messages"][0]["text"] if t["messages"] else "").split())
    return line[:89] + "…" if len(line) > 90 else line


def read_auto_apply(path):
    """Returns auto-apply recorded in file path: "all" — the resolved ones
    apply when no open questions are left, "each" — each decision applies as
    soon as it is recorded, "off", None — no file. An empty file, the mark of
    earlier versions, means "all"."""
    try:
        text = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    return text if text in ("off", "each") else "all"


def write_auto_apply(path, mode):
    """Records auto-apply mode (see read_auto_apply) in file path; "all" is
    written as "on", which earlier versions read too."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("on" if mode == "all" else mode, encoding="utf-8")


def auto_apply_mode(s):
    """Returns the auto-apply of session s that the session's next discussion
    and new sessions take: auto-apply turned on for one time is off."""
    if not s.get("autoApply") or s.get("autoApplyOnce"):
        return "off"
    return "each" if s.get("autoApplyEach") else "all"


def answered(t):
    """Returns the ids of user messages in topic t that Claude has answered."""
    done = set()
    for m in t["messages"]:
        if m["author"] == "claude":
            done.update(m.get("answers") or [])
    return done


def pending(t):
    """Returns what awaits Claude in the open topic t, or None.

    Unanswered user messages and a request to record the decision await
    Claude; the user's decision of Resolve is a part of the request. Result:
    tid — the topic; since — the time of the oldest waiting item; questions —
    ids of unanswered messages; resolve — whether the user requested the
    decision; apply — whether by "Resolve and apply"; carryOut — whether an
    unanswered message was sent by "Reply and carry out now". A resolved or
    closed topic gives None.
    """
    if t["state"] != "open":
        return None
    done = answered(t)
    waiting = [m for m in t["messages"] if m["author"] == "user" and m.get("kind") != "resolve"
               and m["id"] not in done]
    req = t.get("resolveRequested")
    if not waiting and not req:
        return None
    since = min([m["created"] for m in waiting] + ([req] if req else []))
    return {"tid": t["id"], "since": since, "questions": [m["id"] for m in waiting],
            "resolve": bool(req), "apply": bool(req and t.get("resolveApply")),
            "carryOut": any(m.get("carryOut") for m in waiting)}


def open_on_desktop(path):
    """Opens path with the default application of the desktop: xdg-open, open
    on macOS, the shell on Windows. Returns the error text or None."""
    if os.name == "nt":
        try:
            os.startfile(path)
        except OSError as e:
            return str(e)
        return None
    cmd = ["open" if sys.platform == "darwin" else "xdg-open", path]
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                             start_new_session=True)
    except OSError as e:
        return str(e)
    try:
        code = p.wait(timeout=3)
    except subprocess.TimeoutExpired:
        # The opener keeps running together with the application it started.
        return None
    if code:
        return p.stderr.read().decode("utf-8", "replace").strip() or f"{cmd[0]} exited with code {code}"
    return None


# SVG of PlantUML diagrams by the hash of their source: messages are shown again on every update of the page.
PLANTUML_CACHE = {}
PLANTUML_LOCK = threading.Lock()


def plantuml_svg(source):
    """The SVG of PlantUML diagram source, made by the local plantuml without
    access to files and network. Source without @start… is taken as the body
    of @startuml. A syntax error gives an SVG with the error. Returns (svg,
    error): error is the text of a failure, svg is then None."""
    if not re.match(r"\s*@start", source):
        source = "@startuml\n" + source + "\n@enduml\n"
    key = hashlib.sha256(source.encode("utf-8")).hexdigest()
    with PLANTUML_LOCK:
        if key in PLANTUML_CACHE:
            return PLANTUML_CACHE[key], None
    env = dict(os.environ, PLANTUML_SECURITY_PROFILE="SANDBOX")
    try:
        p = subprocess.run(["plantuml", "-tsvg", "-charset", "UTF-8", "-pipe"], input=source.encode("utf-8"),
                           capture_output=True, timeout=60, env=env)
    except FileNotFoundError:
        return None, "plantuml is not installed"
    except subprocess.TimeoutExpired:
        return None, "plantuml did not finish in 60 s"
    svg = p.stdout.decode("utf-8", "replace")
    if "<svg" not in svg:
        return None, p.stderr.decode("utf-8", "replace").strip() or f"plantuml exited with code {p.returncode}"
    with PLANTUML_LOCK:
        if len(PLANTUML_CACHE) >= 200:
            PLANTUML_CACHE.clear()
        PLANTUML_CACHE[key] = svg
    return svg, None


def image_type(data):
    """Returns the extension of IMAGE_TYPES for image bytes data by their
    signature, or None if data is not such an image."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[4:8] == b"ftyp":
        # The brands of the ftyp box: the major one and the compatible ones after the version.
        size = int.from_bytes(data[:4], "big")
        brands = {data[8:12]} | {data[i:i + 4] for i in range(16, min(size, len(data)), 4)}
        if brands & {b"avif", b"avis"}:
            return "avif"
    head = data[:IMAGE_HEAD].lstrip(b"\xef\xbb\xbf \t\r\n")
    if head.startswith(b"<") and re.search(rb"<svg[\s>]", head):
        return "svg"
    return None


# ---------------------------------------------------------------- storage

def write_session(s):
    """Increments the state number of session s and writes its file."""
    s["rev"] += 1
    path = DATA / (s["session"] + ".json")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def read_session(sid):
    """Returns session sid from its file, or None if there is no such file."""
    try:
        return json.loads((DATA / (sid + ".json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def session_files(sid):
    """Returns the files of session sid on the disk: its discussion, the
    discussion closed by leave and waiting for its report, the kept
    auto-apply and the images."""
    files = [DATA / (sid + ".json"), DATA / (sid + ".tmp"), DATA / "deleted" / (sid + ".json"), KEPT_AUTO_APPLY / sid]
    files += sorted((IMAGES_DIR / sid).rglob("*"))
    return [p for p in files if p.is_file()]


def purge_files(sid):
    """Deletes every file of session sid on the disk (see session_files)."""
    for p in (DATA / (sid + ".json"), DATA / (sid + ".tmp"), DATA / "deleted" / (sid + ".json"), KEPT_AUTO_APPLY / sid):
        p.unlink(missing_ok=True)
    shutil.rmtree(IMAGES_DIR / sid, ignore_errors=True)


def launch_dir(sid):
    """Returns the directory where Claude Code session sid was started: the
    first cwd of its transcript; None if there is no transcript."""
    for path in statusfeed.CLAUDE_DIR.glob(f"projects/*/{sid}.jsonl"):
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    cwd = json.loads(line).get("cwd") if '"cwd"' in line else None
                    if cwd:
                        return cwd
        except (OSError, ValueError, AttributeError):
            continue
    return None


def upgrade_session(s):
    """Brings session s read from a file of an earlier version to the current
    one and returns it. Earlier versions requested the parent's decision by
    themselves when its last open subquestion was resolved or closed
    (resolveAuto): such a request is not the user's Resolve and is dropped.
    The "declined" state of earlier versions is the "closed" state. A closed
    topic of earlier versions keeps no decision. An open topic with a
    recorded decision of earlier versions is resolved, and the message about
    its decision comes into its parent's discussion. The plans of "Apply
    resolved" of earlier versions (applied) removed their branches from the
    discussion and waited for Claude with the topics: the topics come back
    into the discussion, and their resolved ones are in the plan (plans)."""
    if "applied" in s:
        plans = s.setdefault("plans", [])
        for a in s.pop("applied") or []:
            back = a.get("topics") or []
            s.setdefault("topics", []).extend(back)
            ids = [t["id"] for t in back if t.get("state") == "resolved"]
            for t in back:
                if t["id"] in ids:
                    t["applying"] = a["id"]
            if ids:
                plans.append({"id": a["id"], "created": a.get("created") or now(),
                              "by": "all" if a.get("auto") else "button", "ids": ids})
    topics = s.get("topics") or []
    for t in topics:
        if t.pop("resolveAuto", False):
            t["resolveRequested"] = None
        if t.get("state") == "declined":
            t["state"] = "closed"
        if t.get("state") == "closed":
            t["decision"] = None
    for t in topics:
        if t.get("state") == "open" and t.get("decision"):
            t.update(state="resolved", closed=t.get("updated") or now(), resolveRequested=None, inWork=False)
            p = Store.topic(s, t["parent"]) if t["parent"] else None
            if p and not any(m.get("kind") == "subdecision" and m.get("topic") == t["id"] and not m.get("revoked")
                             for m in p["messages"]):
                p["messages"].append(subdecision(t))
    return s


def subdecision(t):
    """Returns the message about the decision of resolved topic t for its parent's discussion."""
    return {"id": new_id("m"), "author": "claude", "kind": "subdecision", "topic": t["id"], "created": now(),
            "answers": [], "text": f"Subquestion “{title_of(t)}” resolved: {t['decision']}"}


class Store:
    """Sessions and their topics in the server's memory.

    Every change of a session is saved to its file and wakes those waiting
    on cond. Access the store only under cond.
    """

    def __init__(self):
        self.cond = threading.Condition()
        self.sessions = {}
        # How many wait requests of each session are pending on the server now.
        self.listening = {}
        # What the session took from wait and has not finished yet: lives while the server lives.
        self.working = {}
        # Sessions closed by leave while the server lives.
        self.deleted = set()
        # The status bar of each session's pages from statusfeed; lives while
        # the server lives.
        self.status = {}
        # Session → topic id → (the digest of the topic, the state number at
        # which the topic got it); lives while the server lives.
        self.changed = {}
        DATA.mkdir(parents=True, exist_ok=True)
        for f in DATA.glob("*.json"):
            s = upgrade_session(json.loads(f.read_text(encoding="utf-8")))
            self.sessions[s["session"]] = s

    def delete(self, sid):
        """Deletes session sid — by leave or by the "Stop discussion" button —
        and wakes those waiting: their requests to the session get a 410
        response. The session file moves to deleted/, from
        where wait or leave of the session returns the closed_report to
        Claude and erases the file. The images of the session are deleted.
        Auto-apply of the session, on or off, is kept in KEPT_AUTO_APPLY:
        the next open of the session takes it. Auto-apply turned on for one
        time is kept as off."""
        s = self.sessions.pop(sid, None)
        self.working.pop(sid, None)
        self.status.pop(sid, None)
        self.changed.pop(sid, None)
        self.deleted.add(sid)
        if s:
            self.save(s)
            write_auto_apply(KEPT_AUTO_APPLY / sid, auto_apply_mode(s))
        path = DATA / (sid + ".json")
        if path.exists():
            (DATA / "deleted").mkdir(exist_ok=True)
            path.replace(DATA / "deleted" / path.name)
        shutil.rmtree(IMAGES_DIR / sid, ignore_errors=True)
        self.cond.notify_all()

    def purge(self, sid):
        """Deletes session sid and every file of it for good, also when only
        its files are left, and wakes those waiting: their requests to the
        session get a 410 response."""
        self.sessions.pop(sid, None)
        self.working.pop(sid, None)
        self.status.pop(sid, None)
        self.changed.pop(sid, None)
        self.deleted.add(sid)
        purge_files(sid)
        self.cond.notify_all()

    def missing(self, sid):
        """Returns the error text and code for a session sid that does not exist."""
        if sid in self.deleted:
            return f"session {sid} deleted: the discussion is closed", 410
        return f"no session {sid}: cm.py open", 404

    def save(self, s):
        """Increments the state number of session s, writes its file and wakes those waiting."""
        write_session(s)
        self.cond.notify_all()

    @staticmethod
    def topic(s, tid):
        return next((t for t in s["topics"] if t["id"] == tid), None)

    @staticmethod
    def children(s, tid):
        return [t for t in s["topics"] if t["parent"] == tid]

    def queue(self, s):
        """Returns the tasks of session s from pending: the tasks of "Reply
        and carry out now" first, and among them and among the others the
        oldest first."""
        return sorted(filter(None, map(pending, s["topics"])), key=lambda p: (not p["carryOut"], p["since"]))

    def public(self, s):
        sid = s["session"]
        w = self.working.get(sid)
        return {**s, "plans": len(s.get("plans") or []), "queue": [p["tid"] for p in self.queue(s)],
                "working": {"tid": w["tid"], "resolve": w["resolve"], "carryOut": w.get("carryOut", False)}
                if w else None,
                "listening": self.listening.get(sid, 0) > 0, "status": self.status.get(sid), "now": now()}

    def delta(self, s, rev, boot):
        """Returns public(s) for a page that has state number rev of the
        server run boot: topics — only the topics changed after that state,
        ids — the ids of all topics in their order, since — rev. A page
        without a state, or with the state of another run, gets all topics
        and no ids. boot in the result is this run."""
        marks = self.changed.setdefault(s["session"], {})
        for t in s["topics"]:
            digest = hashlib.sha1(json.dumps(t, ensure_ascii=False).encode("utf-8")).digest()
            if marks.get(t["id"], (None, 0))[0] != digest:
                marks[t["id"]] = (digest, s["rev"])
        ids = [t["id"] for t in s["topics"]]
        for tid in set(marks) - set(ids):
            del marks[tid]
        state = {**self.public(s), "boot": BOOT}
        if rev >= 0 and boot == BOOT:
            state.update(topics=[t for t in s["topics"] if marks[t["id"]][1] > rev], ids=ids, since=rev)
        return state

    def close(self, t):
        """Closes topic t without a decision; its subquestions stay as they are."""
        t.update(state="closed", closed=now(), updated=now(), resolveRequested=None, inWork=False)
        for sid, w in list(self.working.items()):
            if w["tid"] == t["id"]:
                del self.working[sid]

    def apply(self, s, by="button", todo=None):
        """"Apply resolved": queues for Claude the plan of the resolved
        topics todo that no plan has yet, by default of the finished
        branches. The topics stay in the discussion, resolved and marked with
        the plan (applying), until Claude marks each one applied; the others
        wait. by — what made the plan: "button" — the "Apply resolved"
        button, "all" — auto-apply when no open topics are left, "each" —
        auto-apply of each decision, "resolve" — "Resolve and apply". Returns
        the number of decisions in the plan; without such topics changes
        nothing and returns 0. Does not save the session."""
        todo = [t for t in (finished(s["topics"]) if todo is None else todo)
                if t["state"] == "resolved" and not t.get("applying")]
        if not todo:
            return 0
        plan = {"id": new_id("a"), "created": now(), "by": by, "ids": [t["id"] for t in todo]}
        for t in todo:
            t.update(applying=plan["id"], updated=now())
        s.setdefault("plans", []).append(plan)
        return len(todo)

    @staticmethod
    def unplan(s, t):
        """Takes topic t out of its plan of "Apply resolved": a plan left
        without topics is no longer given to Claude."""
        t["applying"] = None
        for plan in s.get("plans") or []:
            if t["id"] in plan["ids"]:
                plan["ids"].remove(t["id"])
        s["plans"] = [p for p in s.get("plans") or [] if p["ids"]]

    def removable(self, s, t):
        """Whether topic t can be deleted: it is applied or closed, and so
        are all its subquestions at any depth."""
        return t["state"] in ("applied", "closed") and all(self.removable(s, k) for k in self.children(s, t["id"]))

    def remove(self, s, roots):
        """Deletes topics roots with all their subquestions from the discussion
        and returns the ids of the deleted topics. Does not save the session."""
        gone = set()

        def walk(t):
            gone.add(t["id"])
            for k in self.children(s, t["id"]):
                walk(k)
        for t in roots:
            walk(t)
        ids = [t["id"] for t in s["topics"] if t["id"] in gone]
        s["topics"] = [t for t in s["topics"] if t["id"] not in gone]
        return ids

    def thread(self, s, t):
        """Returns the thread of topic t that "Resolve and apply" hands: t and
        its resolved subquestions at any depth that no plan has yet, except
        those under an open subquestion, which is still discussed."""
        out = [t] if t["state"] == "resolved" and not t.get("applying") else []
        for k in self.children(s, t["id"]):
            if k["state"] != "open":
                out += self.thread(s, k)
        return out

    def auto_apply(self, s):
        """Auto-apply when all questions are resolved: if the user turned it
        on, no open topics are left and at least one is resolved, applies the
        resolved ones. Auto-apply stays on until cancelled, and the one turned
        on for one time turns off. Auto-apply of each decision applies them
        in act_decision. Returns True if the resolved ones were applied. Does
        not save the session."""
        if not s.get("autoApply") or s.get("autoApplyEach") or any(t["state"] == "open" for t in s["topics"]) \
                or not self.apply(s, by="all"):
            return False
        s["autoApplied"] = now()
        if s.get("autoApplyOnce"):
            s.update(autoApply=None, autoApplyOnce=False)
        return True


def new_topic(parent, author, text, anchor=None, title="", created=None):
    """Returns a new open topic with the first message text. A topic is
    open, resolved or closed: closed without a decision. Each topic changes
    its state only by an action on it, whatever the states of its parent and
    its subquestions."""
    created = created or now()
    return {"id": new_id("t"), "parent": parent, "title": title, "anchor": anchor,
            "created": created, "updated": created, "state": "open", "closed": None,
            "resolveRequested": None, "decision": None,
            "messages": [{"id": new_id("m"), "author": author, "text": text, "created": created}]}


def questions_of(data, titled=True):
    """Checks the list of questions for branch, ask and chat; returns it or None.
    Without titled a question may have no title."""
    qs = data.get("questions")
    if not isinstance(qs, list) or not all(isinstance(q, dict) and (q.get("title") or not titled) and q.get("text")
                                           for q in qs):
        return None
    return qs


def anchor_of(a):
    """Returns the fields of anchor a that a topic keeps: of diff lines or of
    a fragment of an HTML page; without anchor — None."""
    if not isinstance(a, dict):
        return None
    keys = ("kind", "file", "staged", "side", "start", "end", "rows", "quote") if a.get("kind") == "diff" else \
        ("page", "pageTitle", "quote", "prefix", "suffix", "pos", "path", "anchor", "fig")
    return {k: a.get(k) for k in keys}


# -------------------------------------------------------------------- git

# Index changes must not run at the same time: git keeps the index locked.
GIT_LOCK = threading.Lock()
HUNK = re.compile(rb"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class GitError(Exception):
    """An error of git or of a line operation; the text is a message for the user."""


def git(repo, *args, data=b"", ok=(0,)):
    """Runs git in repository repo with data on stdin and returns the output
    as bytes; an exit code not in ok raises GitError with git's error text."""
    r = subprocess.run(["git", "-C", repo, "-c", "core.quotepath=off", *args], input=data,
                       capture_output=True, timeout=60)
    if r.returncode not in ok:
        raise GitError(r.stderr.decode("utf-8", "replace").strip() or f"git {args[0]}: exit code {r.returncode}")
    return r.stdout


def git_status(repo):
    """Returns the changes of repository repo: the branch, the HEAD commit
    (head, empty without commits) and the files; a file has its path from
    the repository root and the status letters in the index (index) and in
    the working tree (work), as in git status --porcelain."""
    out = git(repo, "status", "--porcelain=v1", "-z", "-uall", "--no-renames").decode("utf-8", "replace")
    files = [{"path": e[3:], "index": e[0], "work": e[1]} for e in out.split("\0") if len(e) > 3]
    branch = git(repo, "symbolic-ref", "--short", "-q", "HEAD", ok=(0, 1)).decode().strip()
    head = git(repo, "rev-parse", "-q", "--verify", "HEAD", ok=(0, 1)).decode().strip()
    return {"repo": repo, "branch": branch or "detached HEAD", "head": head, "files": files}


def git_path(path):
    """Checks a file path from a request: relative, inside the repository."""
    if not isinstance(path, str) or not path or path.startswith("/") or ".." in Path(path).parts:
        raise GitError(f"invalid file path: {path!r}")
    return path


def file_diff(repo, path, staged):
    """Returns the diff of file path: the index against HEAD (staged) or the
    working tree against the index; a file missing from the index is
    compared with an empty one.

    rows — diff lines {"t": " ", "+" or "-", "o", "n", "s": text}: o and n
    are the line numbers in the old and new version, and a line missing from
    a version gets the number of the next line of that version; noeol — no
    newline at the end of the line. A hunk header is {"t": "@", "s"}. info —
    diff header lines (new or deleted file, mode), binary — the file is
    binary. hash — the diff fingerprint: line operations check by it that
    the diff is the one the user saw."""
    opts = ["diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "-U3"]
    if staged:
        raw = git(repo, *opts, "--cached", "--", path)
    elif git(repo, "ls-files", "--", path).strip():
        raw = git(repo, *opts, "--", path)
    else:
        raw = git(repo, *opts, "--no-index", "--", "/dev/null", path, ok=(0, 1))
    rows, info, binary, o, n = [], [], False, 0, 0
    for line in raw.split(b"\n"):
        m = HUNK.match(line)
        if m:
            # The empty side of a hunk ("-5,0") points at the line before the hunk.
            o, n = int(m[1]) + (m[2] == b"0"), int(m[3]) + (m[4] == b"0")
            rows.append({"t": "@", "s": line.decode("utf-8", "replace")})
        elif not rows:
            text = line.decode("utf-8", "replace")
            binary = binary or text.startswith("Binary files ")
            if text and not text.startswith(("diff --git", "index ", "--- ", "+++ ")):
                info.append(text)
        elif line[:1] in (b" ", b"+", b"-"):
            t = line[:1].decode()
            rows.append({"t": t, "o": o, "n": n, "s": line[1:].decode("utf-8", "replace")})
            o += t != "+"
            n += t != "-"
        elif line[:1] == b"\\":
            rows[-1]["noeol"] = True
    return {"path": path, "staged": staged, "rows": rows, "info": info, "binary": binary,
            "hash": hashlib.sha1(raw).hexdigest()}


# File diffs: (repository, path, staged) → (state fingerprint, diff).
DIFF_CACHE = {}


def stat_of(path):
    """Returns the modification time and size of file path, or None if it does not exist."""
    try:
        st = os.stat(path)
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def group_diffs(repo, staged):
    """Returns the diffs (see file_diff) of all files of a group: staged
    changes (staged) or working tree changes, in git status order. A file's
    diff is recomputed only if HEAD, the index or (for the working tree) the
    file itself changed since the last time."""
    status = git_status(repo)
    files = [f["path"] for f in status["files"]
             if (f["index"] not in " ?" if staged else f["work"] != " ")]
    head = status["head"]
    index = stat_of(Path(repo) / git(repo, "rev-parse", "--git-path", "index").decode().strip())
    out = []
    for path in files:
        key = (head, index, None if staged else stat_of(Path(repo) / path))
        hit = DIFF_CACHE.get((repo, path, staged))
        if not hit or hit[0] != key:
            hit = DIFF_CACHE[(repo, path, staged)] = (key, file_diff(repo, path, staged))
        out.append(hit[1])
    return out


def split_lines(data):
    """Splits file contents into lines the same way git does: by \\n, with line ends."""
    return re.findall(rb"[^\n]*\n|[^\n]+\Z", data)


def pick_rows(old, new, rows, chosen, reverse):
    """Returns version old with only the diff lines rows whose indexes are in
    chosen carried over: "+" added, "-" removed. With reverse — version new
    with only the chosen changes undone. old and new are the contents of the
    versions as bytes."""
    old, new = split_lines(old), split_lines(new)
    base, other, bk, ok_ = (new, old, "n", "o") if reverse else (old, new, "o", "n")
    out, i = [], 0

    def add(line):
        if out and not out[-1].endswith(b"\n"):
            out[-1] += b"\n"
        out.append(line)

    for k, r in enumerate(rows):
        if r["t"] == "@":
            continue
        b = r[bk]
        for line in base[i:b - 1]:
            add(line)
        i = max(i, b - 1)
        if r["t"] == " ":
            add(base[b - 1])
            i = b
        elif (r["t"] == "-") != reverse:
            # The line of version base stays if its change is not chosen.
            if k not in chosen:
                add(base[b - 1])
            i = b
        elif k in chosen:
            add(other[r[ok_] - 1])
    for line in base[i:]:
        add(line)
    return b"".join(out)


def file_mode(repo, path):
    """Returns the mode of file path in the index, without it in HEAD, and
    without that by the working tree."""
    for args in (("ls-files", "-s", "--", path), ("ls-tree", "HEAD", "--", path)):
        out = git(repo, *args, ok=(0, 128)).split()
        if out:
            return out[0].decode()
    return "100755" if os.access(Path(repo) / path, os.X_OK) else "100644"


def chosen_rows(repo, path, staged, chosen, digest):
    """Returns the diff of file path (see file_diff), the chosen change lines
    in it and the file mode. chosen — indexes of lines in the diff's rows,
    digest — its hash that the user saw: if the diff has changed since then
    or the chosen lines contain no changes — GitError."""
    d = file_diff(repo, path, staged)
    if d["hash"] != digest:
        raise GitError("the file's diff has changed — select the lines again")
    rows = d["rows"]
    chosen = {k for k in chosen if isinstance(k, int) and 0 <= k < len(rows) and rows[k]["t"] in "+-"}
    if not chosen:
        raise GitError("the selected lines contain no changes")
    mode = file_mode(repo, path)
    if d["binary"] or mode in ("120000", "160000"):
        raise GitError("lines can be selected only in a text file")
    return d, chosen, mode


def stage_rows(repo, path, chosen, digest, staged):
    """Stages the chosen lines of the working tree diff of file path, and
    with staged unstages the chosen lines of the index diff against HEAD.
    chosen and digest — as in chosen_rows."""
    d, chosen, mode = chosen_rows(repo, path, staged, chosen, digest)
    rows = d["rows"]
    if staged:
        old, new = git(repo, "cat-file", "blob", "HEAD:" + path, ok=(0, 128)), git(repo, "cat-file", "blob", ":" + path, ok=(0, 128))
    else:
        f = Path(repo) / path
        old, new = git(repo, "cat-file", "blob", ":" + path, ok=(0, 128)), f.read_bytes() if f.is_file() else b""
    data = pick_rows(old, new, rows, chosen, staged)
    # Working tree lines pass through git filters (line endings and others), as with git add.
    sha = git(repo, "hash-object", "-w", "--stdin", *(["--no-filters"] if staged else ["--path", path]),
              data=data).decode().strip()
    git(repo, "update-index", "--add", "--cacheinfo", f"{mode},{sha},{path}")


def revert_rows(repo, path, chosen, digest):
    """Undoes in the working tree of file path the chosen lines of its diff
    against the index: removed lines come back, added ones go away. chosen
    and digest — as in chosen_rows."""
    d, chosen, _ = chosen_rows(repo, path, False, chosen, digest)
    f = Path(repo) / path
    data = pick_rows(git(repo, "cat-file", "blob", ":" + path, ok=(0, 128)),
                     f.read_bytes() if f.is_file() else b"", d["rows"], chosen, True)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(data)


def discard_file(repo, path):
    """Discards the working tree changes of file path: a file from the index
    returns to the working tree, and a file missing from the index is deleted."""
    if git(repo, "ls-files", "--", path).strip():
        git(repo, "checkout", "-q", "--", path)
    else:
        (Path(repo) / path).unlink()


def stage_all(repo, path, staged):
    """Stages all changes of file path, and without path of all files; with
    staged unstages them."""
    spec = ["--", path] if path else []
    if not staged:
        git(repo, "add", "-A", *spec)
    elif git(repo, "rev-parse", "-q", "--verify", "HEAD", ok=(0, 1)).strip():
        git(repo, "reset", "-q", "HEAD", *spec, ok=(0, 1))
    else:
        git(repo, "rm", "-r", "-q", "--cached", "--ignore-unmatch", *(spec or ["--", "."]))


# ------------------------------------------------------------------ fonts

def user_fonts():
    """Returns the fonts of the pages from the user's file FONTS_FILE: a
    dictionary role → {"family": name, "file": path or None}. Roles with an
    unsafe name and the whole unreadable file are skipped."""
    try:
        cfg = json.loads(FONTS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    fonts = {}
    for role in FONT_ROLES:
        f = cfg.get(role) if isinstance(cfg, dict) else None
        family = f.get("family") if isinstance(f, dict) else None
        if not isinstance(family, str) or not FONT_FAMILY.match(family):
            continue
        path = f.get("file")
        if isinstance(path, str) and path:
            path = FONTS_DIR / Path(path).expanduser()
            path = path if path.suffix.lower() in FONT_TYPES and path.is_file() else None
        else:
            path = None
        fonts[role] = {"family": family, "file": path}
    return fonts


def fonts_css():
    """Returns /fonts.css: the user's fonts before the default ones in the CSS
    variables of the roles, and a font file of a role is loaded from
    /fonts/<role>."""
    rules, names = [], []
    for role, f in user_fonts().items():
        name = f["family"]
        if f["file"]:
            fmt = FONT_TYPES[f["file"].suffix.lower()][1]
            rules.append(f'@font-face{{font-family:"{name}";src:url(/fonts/{role}) format("{fmt}");font-display:swap}}')
        names.append(f'{FONT_ROLES[role]}:"{name}",var({FONT_ROLES[role]}-default)')
    if names:
        rules.append(":root{" + ";".join(names) + "}")
    return "\n".join(rules) + "\n"


def font_file(role):
    """Returns the font file of role and its MIME type, or None."""
    f = user_fonts().get(role)
    if not f or not f["file"]:
        return None
    return f["file"], FONT_TYPES[f["file"].suffix.lower()][0]


# ------------------------------------------------------------------ theme

def theme_css():
    """Returns /theme.css: the user's colors of THEME_FILE in the variables
    --lc-NAME-light and --lc-NAME-dark of the palette, and the scheme the theme
    forces in --lc-scheme. Unknown names, unsafe values and the whole
    unreadable file are skipped."""
    try:
        cfg = json.loads(THEME_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(cfg, dict):
        return ""
    decls = []
    if cfg.get("scheme") in THEME_SCHEMES:
        decls.append(f"--lc-scheme:{THEME_SCHEMES[cfg['scheme']]}")
    for scheme in ("light", "dark"):
        colors = cfg.get(scheme)
        if not isinstance(colors, dict):
            continue
        for name, value in colors.items():
            if name in THEME_COLORS and isinstance(value, str) and COLOR.match(value):
                decls.append(f"--lc-{name}-{scheme}:{value}")
    return ":root{" + ";".join(decls) + "}\n" if decls else ""


# ----------------------------------------------------------------- server

APP_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Discussion</title><link rel="stylesheet" href="/app.css"><link rel="stylesheet" href="/fonts.css">
<link rel="stylesheet" href="/theme.css"></head>
<body><main id="lc-app"></main>
<script>window.LIVE_COMMENTS = %s;</script>
<script src="/diff.js"></script>
<script src="/app.js"></script></body></html>
"""


def index_page(store):
    rows = []
    for sid, s in sorted(store.sessions.items(), key=lambda kv: kv[1].get("lastSeen") or "", reverse=True):
        rows.append(f'<li><a href="/{sid}">{html.escape(s.get("label") or sid)}</a> · '
                    f'{"connected" if s.get("connected") else "not connected"} · {sid}</li>')
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Discussions</title>'
            '<link rel="stylesheet" href="/app.css"><link rel="stylesheet" href="/fonts.css">'
            '<link rel="stylesheet" href="/theme.css"></head><body><main id="lc-app"><h1>Session discussions</h1>'
            f'<ul class="lc-sessions">{"".join(rows) or "<li>No sessions.</li>"}</ul></main></body></html>')


def make_handler(store, feed):
    hosts = {f"{HOST}:{PORT}", f"localhost:{PORT}"}

    class Handler(BaseHTTPRequestHandler):
        server_version = f"live-comments/{VERSION}"

        def log_message(self, fmt, *args):
            pass

        def send_bytes(self, data, ctype, code=200, cors=False):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            # The embed.js script runs in a file opened as file://: such a
            # document sends the header Origin: null.
            if cors and self.headers.get("Origin") == "null":
                self.send_header("Access-Control-Allow-Origin", "null")
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                # The tab was closed in the middle of a long poll.
                pass

        def send_json(self, obj, code=200, cors=True):
            self.send_bytes(json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                            "application/json; charset=utf-8", code, cors)

        def fail(self, msg, code):
            self.send_json({"error": msg}, code)

        def allowed(self):
            """Lets through only requests to 127.0.0.1 (protection against DNS
            rebinding) and changes only from its own pages, from file:// and
            from cm.py: a foreign site in the browser must not write into a
            Claude session."""
            if self.headers.get("Host") not in hosts:
                return False
            origin = self.headers.get("Origin")
            return self.command in ("GET", "OPTIONS") or origin in (None, "null") or origin[7:] in hosts

        def body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")

        def do_OPTIONS(self):
            if not self.allowed():
                self.send_response(403)
                self.end_headers()
                return
            self.send_response(204)
            if self.headers.get("Origin") == "null":
                self.send_header("Access-Control-Allow-Origin", "null")
                self.send_header("Access-Control-Allow-Methods", "GET, POST")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                if self.headers.get("Access-Control-Request-Private-Network"):
                    self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            if not self.allowed():
                self.fail("forbidden", 403)
                return
            url = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(url.query)
            parts = [urllib.parse.unquote(p) for p in url.path.strip("/").split("/") if p]
            if not parts:
                with store.cond:
                    self.send_bytes(index_page(store).encode("utf-8"), "text/html; charset=utf-8")
            elif len(parts) == 1 and parts[0] in STATIC:
                self.send_bytes((HERE / parts[0]).read_bytes(), STATIC[parts[0]] + "; charset=utf-8", cors=True)
            elif parts == ["fonts.css"]:
                self.send_bytes(fonts_css().encode("utf-8"), "text/css; charset=utf-8", cors=True)
            elif parts == ["theme.css"]:
                self.send_bytes(theme_css().encode("utf-8"), "text/css; charset=utf-8", cors=True)
            elif len(parts) == 2 and parts[0] == "fonts":
                found = font_file(parts[1])
                if found:
                    self.send_bytes(found[0].read_bytes(), found[1], cors=True)
                else:
                    self.send_bytes("No such font".encode("utf-8"), "text/plain; charset=utf-8", 404)
            elif parts[0] == "api":
                self.api_get(parts[1:], q)
            else:
                with store.cond:
                    s = store.sessions.get(parts[0])
                    diff = len(parts) == 2 and parts[1] == "diff"
                    ok = s and len(parts) <= 2 and (len(parts) == 1 or diff or store.topic(s, parts[1]))
                if not ok:
                    self.send_bytes("No such page".encode("utf-8"), "text/plain; charset=utf-8", 404)
                    return
                cfg = {"session": parts[0], "topic": None if diff else parts[1] if len(parts) == 2 else None,
                       "view": "diff" if diff else None}
                self.send_bytes((APP_PAGE % json.dumps(cfg)).encode("utf-8"), "text/html; charset=utf-8")

        def api_get(self, parts, q):
            if parts == ["info"]:
                with store.cond:
                    self.send_json({"server": "live-comments", "version": VERSION, "sessions": {
                        sid: {"label": s.get("label"), "connected": s.get("connected"),
                              "listening": store.listening.get(sid, 0) > 0}
                        for sid, s in store.sessions.items()}}, cors=False)
                return
            if len(parts) >= 2 and parts[1] == "git":
                self.git_get(parts[0], parts[2:], q)
                return
            if len(parts) == 3 and parts[1] == "images":
                self.image_get(parts[0], parts[2])
                return
            if len(parts) != 2:
                self.fail("no such request", 404)
                return
            sid, what = parts
            with store.cond:
                s = store.sessions.get(sid)
                if not s:
                    self.fail(*store.missing(sid))
                elif what == "state":
                    self.send_json(store.public(s))
                elif what == "wait":
                    rev = int(q.get("rev", ["-1"])[0])
                    # A discussion page with the status bar: its bar is kept current while it polls.
                    bar = "bar" in q
                    # A page that keeps the state: it gets only what changed (see Store.delta).
                    delta = "delta" in q
                    boot = q.get("boot", [""])[0]
                    if bar:
                        feed.page_seen(sid)
                    store.cond.wait_for(lambda: s["rev"] != rev or delta and boot != BOOT
                                        or sid not in store.sessions, timeout=25)
                    if bar:
                        feed.page_seen(sid)
                    if sid in store.sessions:
                        self.send_json(store.delta(s, rev, boot) if delta else store.public(s))
                    else:
                        self.fail(*store.missing(sid))
                elif what == "next":
                    self.next_task(s, float(q.get("timeout", ["50"])[0]))
                else:
                    self.fail("no such request", 404)

        def next_task(self, s, timeout):
            """Gives Claude the "Apply resolved" plan first, and without it the
            session's oldest task, and remembers it as the current work. The
            plan is given once. While the request is pending, the session is
            "listening"; disconnect of the session ends it."""
            sid = s["session"]
            if not s.get("connected"):
                self.fail(f"session {sid} is not connected: cm.py open", 404)
                return
            # A new wait means the session's previous task is finished.
            store.working.pop(sid, None)
            store.listening[sid] = store.listening.get(sid, 0) + 1
            s["lastSeen"] = now()
            store.save(s)
            try:
                store.cond.wait_for(lambda: sid not in store.sessions or not s.get("connected")
                                    or bool(s.get("plans")) or bool(store.queue(s)), timeout=timeout)
                gone = sid not in store.sessions
                off = not gone and not s.get("connected")
                batch = s["plans"].pop(0) if not gone and not off and s.get("plans") else None
                tasks = [] if gone or off or batch else store.queue(s)
                task = tasks[0] if tasks else None
                if task:
                    store.working[sid] = task
                    # Claude takes the topic anew: what it did on it before is finished.
                    taken = store.topic(s, task["tid"])
                    taken.pop("resolveCancelled", None)
                    if task["resolve"]:
                        taken["resolveTaken"] = True
            finally:
                store.listening[sid] -= 1
                s["lastSeen"] = now()
            if gone:
                self.fail(*store.missing(sid))
                return
            store.save(s)
            if off:
                self.fail(f"session {sid} is not connected: cm.py open", 404)
            elif batch:
                self.send_json({"apply": batch, "label": s.get("label"), "topics": s["topics"]})
            elif task:
                self.send_json({"task": task, "queue": len(tasks), "topics": s["topics"]})
            else:
                self.send_json({"task": None})

        def image_get(self, sid, name):
            """An image of the session's messages. The name never changes its
            bytes, so the browser keeps it: the pages are rebuilt on every
            update. Scripts of an SVG opened by its address do not run."""
            with store.cond:
                missing = None if sid in store.sessions else store.missing(sid)
            path = IMAGES_DIR / sid / name
            if missing or not IMAGE_NAME.match(name) or not path.is_file():
                self.send_bytes("No such image".encode("utf-8"), "text/plain; charset=utf-8", 404)
                return
            data = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", IMAGE_TYPES[name.rsplit(".", 1)[1]])
            self.send_header("Cache-Control", "private, max-age=31536000, immutable")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; img-src data:; font-src data:; style-src 'unsafe-inline'; sandbox")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def repo_of(self, sid):
            """Returns the git repository of session sid; if there is none,
            responds with an error and returns None."""
            with store.cond:
                s = store.sessions.get(sid)
                if not s:
                    self.fail(*store.missing(sid))
                    return None
                repo = s.get("repo")
            if not repo:
                self.fail("the session has no git repository recorded: it is recorded by cm.py open "
                          "run inside a repository", 404)
            return repo

        def git_get(self, sid, rest, q):
            """Changes of the session's repository (/git) and diffs of all
            files of a group (/git/diffs?staged=0|1). Served only to its own
            pages."""
            repo = self.repo_of(sid)
            if not repo:
                return
            try:
                with GIT_LOCK:
                    if not rest:
                        res = git_status(repo)
                    elif rest == ["diffs"]:
                        res = {"files": group_diffs(repo, q.get("staged", ["0"])[0] == "1")}
                    else:
                        self.fail("no such request", 404)
                        return
            except (GitError, subprocess.TimeoutExpired) as e:
                self.send_json({"error": str(e)}, 409, cors=False)
                return
            self.send_json(res, cors=False)

        def git_post(self, sid, op, data):
            """Staging (op "stage") or unstaging ("unstage"): {path, rows,
            hash} — the chosen diff lines of a file, {path} — the whole file,
            {} — all files. Undo in the working tree: "revert" — the chosen
            lines of a file, "discard" — all changes of file {path}. Only from
            its own pages. Responds with the new changes of the repository."""
            if (self.headers.get("Origin") or "")[7:] not in hosts:
                self.fail("forbidden", 403)
                return
            repo = self.repo_of(sid)
            if not repo:
                return
            try:
                path = git_path(data["path"]) if data.get("path") else None
                rows = data.get("rows")
                if op == "revert" and (rows is None or not path) or op == "discard" and not path:
                    raise GitError("nothing to undo was given")
                with GIT_LOCK:
                    if op == "discard":
                        discard_file(repo, path)
                    elif op == "revert":
                        revert_rows(repo, path, rows, data.get("hash"))
                    elif rows is not None and path:
                        stage_rows(repo, path, rows, data.get("hash"), op == "unstage")
                    else:
                        stage_all(repo, path, op == "unstage")
                    res = git_status(repo)
            except (GitError, subprocess.TimeoutExpired, OSError) as e:
                self.send_json({"error": str(e)}, 409, cors=False)
                return
            self.send_json(res, cors=False)

        def do_POST(self):
            if not self.allowed():
                self.fail("forbidden", 403)
                return
            parts = [p for p in urllib.parse.urlparse(self.path).path.strip("/").split("/") if p]
            data = self.body()
            if parts == ["api", "shutdown"]:
                self.send_json({"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            if len(parts) == 4 and parts[0] == "api" and parts[2] == "git" and parts[3] in ("stage", "unstage", "revert", "discard"):
                self.git_post(parts[1], parts[3], data)
                return
            if len(parts) == 3 and parts[0] == "api" and parts[2] == "open":
                self.open_file(parts[1], data)
                return
            if parts == ["api", "plantuml"]:
                self.plantuml(data)
                return
            if len(parts) == 3 and parts[0] == "api" and parts[2] == "images":
                self.add_image(parts[1], data)
                return
            with store.cond:
                if parts == ["api", "sessions"]:
                    self.open_session(data)
                elif len(parts) == 4 and parts[:2] == ["api", "sessions"] and parts[3] == "delete":
                    self.delete_session(parts[2])
                elif len(parts) == 4 and parts[:2] == ["api", "sessions"] and parts[3] == "stop":
                    self.stop_session(parts[2])
                elif len(parts) == 4 and parts[:2] == ["api", "sessions"] and parts[3] == "purge":
                    self.purge_session(parts[2])
                elif len(parts) == 4 and parts[:2] == ["api", "sessions"] and parts[3] == "disconnect":
                    self.disconnect_session(parts[2], data)
                elif len(parts) == 4 and parts[:2] == ["api", "sessions"] and parts[3] == "apply":
                    self.apply_session(parts[2])
                elif len(parts) == 4 and parts[:2] == ["api", "sessions"] and parts[3] == "auto-apply":
                    self.auto_apply_session(parts[2], data)
                elif len(parts) == 4 and parts[:2] == ["api", "sessions"] and parts[3] == "delete-done":
                    self.delete_done(parts[2])
                elif len(parts) == 3 and parts[0] == "api" and parts[2] == "statusline":
                    self.set_statusline(parts[1], data)
                elif len(parts) == 3 and parts[0] == "api" and parts[2] == "activity":
                    self.set_activity(parts[1], data)
                elif len(parts) >= 3 and parts[0] == "api" and parts[2] == "topics":
                    s = store.sessions.get(parts[1])
                    if not s:
                        self.fail(*store.missing(parts[1]))
                    elif len(parts) == 3:
                        self.add_topic(s, data)
                    elif len(parts) == 5:
                        t = store.topic(s, parts[3])
                        action = getattr(self, "act_" + parts[4], None)
                        if not t or not action:
                            self.fail("no such topic or action", 404)
                        else:
                            action(s, t, data)
                    else:
                        self.fail("no such request", 404)
                else:
                    self.fail("no such request", 404)

        def open_file(self, sid, data):
            """A file:// link on a discussion page, {path}: the browser does not
            open local files from the server's pages, so the server opens the
            file with the default application of the desktop — an HTML page in
            the browser, as file://. Only the server's own pages may ask: not
            file:// pages and not sandboxed frames, whose Origin is null."""
            if (self.headers.get("Origin") or "")[7:] not in hosts:
                self.fail("files are opened only from the discussion pages", 403)
                return
            with store.cond:
                missing = None if sid in store.sessions else store.missing(sid)
            if missing:
                self.fail(*missing)
                return
            path = str(data.get("path") or "")
            if not os.path.isabs(path) or not os.path.exists(path):
                self.fail(f"no file {path}", 404)
                return
            err = open_on_desktop(path)
            if err:
                self.fail(f"could not open {path}: {err}", 500)
                return
            self.send_json({"ok": True})

        def plantuml(self, data):
            """A PlantUML diagram of a message, {source} → {svg}. Only the
            server's own pages may ask: the diagram runs a local program."""
            if (self.headers.get("Origin") or "")[7:] not in hosts:
                self.fail("diagrams are made only for the discussion pages", 403)
                return
            svg, err = plantuml_svg(str(data.get("source") or ""))
            if err:
                self.fail(err, 500)
            else:
                self.send_json({"svg": svg})

        def open_session(self, data):
            sid = data.get("session") or ""
            if not SAFE_ID.match(sid):
                self.fail("invalid session id", 400)
                return
            store.deleted.discard(sid)
            (DATA / "deleted" / (sid + ".json")).unlink(missing_ok=True)
            s = store.sessions.get(sid)
            if not s:
                # A new discussion of the session inherits auto-apply from the
                # previous one, and a new session takes the last one the user chose.
                kept = KEPT_AUTO_APPLY / sid
                mode = read_auto_apply(kept) or read_auto_apply(AUTO_APPLY_DEFAULT) or "off"
                s = store.sessions[sid] = {"session": sid, "created": now(), "rev": 0, "topics": [],
                                           "autoApply": now() if mode != "off" else None,
                                           "autoApplyEach": mode == "each"}
                kept.unlink(missing_ok=True)
            s.update(label=data.get("label") or s.get("label") or sid[:8], connected=True, ended=False,
                     lastSeen=now())
            # Only cm.py open sets the repository: pages in the browser send Origin.
            if self.headers.get("Origin") is None:
                s["repo"] = data.get("repo")
            store.save(s)
            self.send_json({"session": sid, "label": s["label"]})

        def delete_session(self, sid):
            """The leave command: disconnects the session and deletes its
            topics. If no connected sessions are left, stops the server."""
            if not store.sessions.get(sid):
                self.fail(*store.missing(sid))
                return
            store.delete(sid)
            self.send_connected()

        def stop_session(self, sid):
            """The "Stop discussion" button of the session page: closes the
            connected session as leave does and marks it stopped, so that its
            wait gives Claude the closed_report with the order to stop
            listening. Only the server's own pages stop. If no connected
            sessions are left, stops the server."""
            if (self.headers.get("Origin") or "")[7:] not in hosts:
                self.fail("the discussion is stopped only from the session page", 403)
                return
            s = store.sessions.get(sid)
            if not s:
                self.fail(*store.missing(sid))
                return
            if not s.get("connected"):
                self.fail("the session is not connected: Claude does not listen to the discussion — nothing changed", 409)
                return
            s["stopped"] = now()
            store.delete(sid)
            self.send_connected()

        def purge_session(self, sid):
            """The purge command: Store.purge. Only cm.py purges: pages in
            the browser send Origin. If no connected sessions are left, stops
            the server."""
            if self.headers.get("Origin") is not None:
                self.fail("sessions are purged only by cm.py purge", 403)
                return
            if not SAFE_ID.match(sid):
                self.fail("invalid session id", 400)
                return
            store.purge(sid)
            self.send_connected()

        def disconnect_session(self, sid, data):
            """The disconnect command, which the SessionEnd hook runs when the
            Claude Code session ends: the session is no longer connected, and
            its discussion stays on the server; open connects it again. From
            the hook ({ended: true}) the session is marked ended: its wait
            does not end (see sleep_till_killed). If no connected sessions are
            left, stops the server."""
            s = store.sessions.get(sid)
            if not s:
                self.fail(*store.missing(sid))
                return
            s["connected"] = False
            s["ended"] = bool(data.get("ended"))
            store.working.pop(sid, None)
            store.save(s)
            self.send_connected()

        def send_connected(self):
            """Answers with the number of connected sessions; if none are left, stops the server."""
            connected = sum(1 for x in store.sessions.values() if x.get("connected"))
            self.send_json({"connected": connected})
            if not connected:
                threading.Thread(target=self.server.shutdown, daemon=True).start()

        def apply_session(self, sid):
            """The "Apply resolved" button: Store.apply; at least one resolved
            topic without a plan in a finished branch is needed."""
            s = store.sessions.get(sid)
            if not s:
                self.fail(*store.missing(sid))
                return
            n = store.apply(s)
            if not n:
                self.fail("no resolved questions to apply in branches without open ones — nothing to apply", 409)
                return
            store.save(s)
            self.send_json({"applied": n, "listening": store.listening.get(sid, 0) > 0})

        def delete_done(self, sid):
            """The "Clean up" button: deletes every applied or closed topic
            whose subquestions at any depth are all applied or closed too,
            together with them, whatever the state of its parent. Responds
            with the ids of the deleted topics."""
            s = store.sessions.get(sid)
            if not s:
                self.fail(*store.missing(sid))
                return
            roots = [t for t in s["topics"] if store.removable(s, t)]
            if not roots:
                self.fail("no applied or closed questions without unfinished subquestions — nothing deleted", 409)
                return
            ids = store.remove(s, roots)
            store.save(s)
            self.send_json({"deleted": ids})

        def auto_apply_session(self, sid, data):
            """The menu of the "Apply resolved" button: {on: true} turns on
            auto-apply — the resolved ones are applied by themselves every time
            no open topics are left; {on: false} turns it off. If no open
            topics are left when it is turned on, the resolved ones are applied
            at once. The choice becomes the auto-apply of new sessions; other
            existing sessions keep theirs. {on: true, once: true} turns
            auto-apply on for one time: it turns off after the resolved ones
            are applied. Neither this choice nor its cancelling becomes the
            auto-apply of new sessions. {on: true, each: true} turns on
            auto-apply of each decision: every decision Claude records is
            applied at once, as by "Resolve and apply", without waiting for the
            other questions; the resolved ones without a plan are applied when
            it is turned on. This choice becomes the auto-apply of new sessions
            too."""
            s = store.sessions.get(sid)
            if not s:
                self.fail(*store.missing(sid))
                return
            on = bool(data.get("on"))
            once = on and bool(data.get("once"))
            each = on and not once and bool(data.get("each"))
            if not once and (on or not s.get("autoApplyOnce")):
                write_auto_apply(AUTO_APPLY_DEFAULT, "each" if each else "all" if on else "off")
            s["autoApply"] = now() if on else None
            s["autoApplyOnce"] = once
            s["autoApplyEach"] = each
            applied = bool(store.apply(s, by="each", todo=s["topics"])) if each else store.auto_apply(s)
            store.save(s)
            self.send_json({"autoApply": s["autoApply"], "applied": applied,
                            "listening": store.listening.get(sid, 0) > 0})

        def set_statusline(self, sid, data):
            """Custom data of the session's status bar: a JSON object of at most
            64 KB — for example the Claude Code status line JSON, or fields of
            one's own. statusfeed adds its fields to the input of the bar file
            where the server computes no such field."""
            if not store.sessions.get(sid):
                self.fail(*store.missing(sid))
                return
            if not isinstance(data, dict) or len(json.dumps(data, ensure_ascii=False).encode("utf-8")) > 65536:
                self.fail("the status line JSON is an object of at most 64 KB", 400)
                return
            feed.statusline(sid, data)
            self.send_json({"ok": True})

        def set_activity(self, sid, data):
            """The activity command: {text, topic} — what Claude is doing now,
            one line of at most 200 characters, shown in the header of the
            session's pages instead of "Claude is listening"; with topic — also
            above the reply field of that topic. An empty text returns the
            default phrases. Lives in the session until changed or leave."""
            s = store.sessions.get(sid)
            if not s:
                self.fail(*store.missing(sid))
                return
            text = " ".join(str(data.get("text") or "").split())[:200]
            tid = data.get("topic") or None
            if text and tid and not store.topic(s, tid):
                self.fail(f"no topic {tid}", 404)
                return
            s["activity"] = {"text": text, "since": now(), "topic": tid} if text else None
            store.save(s)
            self.send_json({"activity": s["activity"]})

        def add_image(self, sid, data):
            """The image command and an image pasted into a field of the
            discussion pages: {data} — the bytes of a PNG, JPEG, GIF, WebP,
            AVIF or SVG image of at most IMAGE_MAX in base64. Only cm.py,
            which sends no Origin, and the server's own pages upload: not
            file:// pages and not sandboxed frames, whose Origin is null. The
            image lives in the session until leave deletes it with the
            session. Responds with its address."""
            origin = self.headers.get("Origin")
            if origin is not None and origin[7:] not in hosts:
                self.fail("images are uploaded only by cm.py image and the discussion pages", 403)
                return
            try:
                raw = base64.b64decode(str(data.get("data") or ""), validate=True)
            except ValueError:
                raw = b""
            kind = image_type(raw)
            if not kind or len(raw) > IMAGE_MAX:
                self.fail(f"an image is a PNG, JPEG, GIF, WebP, AVIF or SVG file of at most "
                          f"{IMAGE_MAX // 1024 // 1024} MB", 400)
                return
            name = f"{new_id('i')}.{kind}"
            # Under the lock: leave of the session does not delete its images in the middle of the upload.
            with store.cond:
                missing = None if store.sessions.get(sid) else store.missing(sid)
                if not missing:
                    folder = IMAGES_DIR / sid
                    folder.mkdir(parents=True, exist_ok=True)
                    (folder / name).write_bytes(raw)
            if missing:
                self.fail(*missing)
                return
            self.send_json({"url": f"{ORIGIN}/api/{sid}/images/{name}"})

        def add_topic(self, s, data):
            """A new top-level topic from the user ({text, anchor}) or topics
            from a list of questions ({questions, author}): from Claude, and
            with author "user" on behalf of the user. A subquestion of a
            fragment is opened by branch. With carryOut — "Ask and carry out
            now" of a question on lines: its message is one of "Reply and
            carry out now"."""
            if "questions" in data:
                qs = questions_of(data)
                if not qs:
                    self.fail("a list of questions with title and text is required", 400)
                    return
                author = "user" if data.get("author") == "user" else "claude"
                made = [new_topic(None, author, q["text"], None, q["title"]) for q in qs]
                s["topics"] += made
                store.save(s)
                self.send_json({"topics": [{"id": x["id"], "title": x["title"]} for x in made]})
                return
            text = (data.get("text") or "").strip()
            if not text:
                self.fail("empty question", 400)
                return
            t = new_topic(None, "user", text, anchor_of(data.get("anchor")))
            if data.get("carryOut"):
                t["messages"][0]["carryOut"] = True
            s["topics"].append(t)
            store.save(s)
            self.send_json(t)

        def done(self, s, t, extra=None):
            t["updated"] = now()
            store.save(s)
            self.send_json({**t, **(extra or {})})

        def need_open(self, t):
            if t["state"] == "open":
                return True
            self.fail(f"topic {STATE_NAME[t['state']]} — nothing changed", 409)
            return False

        def need_unrequested(self, t):
            if not self.need_open(t):
                return False
            if not t.get("resolveRequested"):
                return True
            self.fail("Resolve is requested: the topic waits for Claude to record the decision — nothing changed", 409)
            return False

        # ---- user actions

        def act_messages(self, s, t, data):
            """The user's message in the topic. With carryOut — "Reply and
            carry out now": Claude carries out right away what the message
            asks or what the discussion came to and answers with the result
            in the topic, which stays open; the message goes first in the
            queue, and without text it is "Carry out now"."""
            text = (data.get("text") or "").strip()
            carry = bool(data.get("carryOut"))
            if not self.need_open(t):
                return
            if not text and not carry:
                self.fail("empty message", 400)
                return
            m = {"id": new_id("m"), "author": "user", "text": text or "Carry out now", "created": now()}
            if carry:
                m["carryOut"] = True
            t["messages"].append(m)
            self.done(s, t)

        def act_resolve(self, s, t, data):
            """The user's request to record the decision of the topic,
            whatever the states of its subquestions. With text — the user's
            decision: it comes into the topic as a user message of kind
            resolve, and Claude phrases the plan item from it. With apply —
            "Resolve and apply": once recorded, the decision goes to Claude
            for execution at once, without waiting for "Apply resolved"."""
            if not self.need_unrequested(t):
                return
            t["resolveRequested"] = now()
            t.pop("resolveTaken", None)
            if data.get("apply"):
                t["resolveApply"] = True
            else:
                t.pop("resolveApply", None)
            text = (data.get("text") or "").strip()
            if text:
                t["messages"].append({"id": new_id("m"), "author": "user", "kind": "resolve", "text": text,
                                      "created": t["resolveRequested"]})
            self.done(s, t)

        def act_unresolve(self, s, t, data):
            """Cancels Resolve while it waits for Claude: the topic is open
            as before the press, and the user's decision of the request
            leaves the discussion; the response has its text (text) for the
            reply field. If Claude has already taken the request from wait
            (resolveTaken), its decision is refused once (resolveCancelled),
            and the page no longer shows Claude recording it."""
            req = t.get("resolveRequested")
            if t["state"] == "resolved":
                self.fail("Claude has already recorded the decision — nothing changed; “Reopen” revokes it", 409)
                return
            if not self.need_open(t):
                return
            if not req:
                self.fail("Resolve is not requested — nothing changed", 409)
                return
            own = next((m for m in t["messages"] if m.get("kind") == "resolve" and m["created"] == req), None)
            if own:
                t["messages"].remove(own)
            t["resolveRequested"] = None
            t.pop("resolveApply", None)
            if t.pop("resolveTaken", None):
                t["resolveCancelled"] = now()
            sid = s["session"]
            work = store.working.get(sid)
            if work and work["tid"] == t["id"] and work["resolve"]:
                if work["questions"]:
                    work["resolve"] = False
                else:
                    del store.working[sid]
            self.done(s, t, {"text": own["text"] if own else ""})

        def act_close(self, s, t, data):
            """Closes the topic without a decision; unavailable while Resolve
            is requested. With claude — Claude closes it at the user's
            request: its message about closing answers the unanswered
            messages."""
            if not self.need_unrequested(t):
                return
            if data.get("claude"):
                t["messages"].append({"id": new_id("m"), "author": "claude", "kind": "closed", "created": now(),
                                      "answers": (pending(t) or {}).get("questions", []),
                                      "text": "Closed at the user's request"})
            store.close(t)
            self.done(s, t, {"autoApplied": store.auto_apply(s)})

        # The route of Close in earlier versions: pages opened before an update.
        act_decline = act_close

        def act_reopen(self, s, t, data):
            """Opens a resolved or closed topic again, whatever the state of
            its parent. For a resolved topic the previous decision in its
            discussion and in the parent's discussion is marked revoked, the
            topic leaves the plan of "Apply resolved" it is in, and the user
            message "Decision revoked" comes into the topic; for a closed
            topic the user message "Reopened" comes into it. The message
            awaits Claude's reply. An applied topic is not reopened: its
            decision is carried out."""
            if t["state"] not in ("resolved", "closed"):
                self.fail(f"only a resolved or closed question can be reopened, this one is {STATE_NAME[t['state']]}",
                          409)
                return
            if t["state"] == "closed":
                t["messages"].append({"id": new_id("m"), "author": "user", "kind": "reopened", "created": now(),
                                      "text": "Reopened"})
                t.update(state="open", decision=None, closed=None)
                self.done(s, t)
                return
            p = store.topic(s, t["parent"]) if t["parent"] else None
            for m in t["messages"]:
                if m.get("kind") in ("decision", "resolve"):
                    m["revoked"] = True
            if p:
                for m in p["messages"]:
                    if m.get("kind") == "subdecision" and m.get("topic") == t["id"] and not m.get("revoked"):
                        m.update(revoked=True, decision=t["decision"])
                p["updated"] = now()
            t["messages"].append({"id": new_id("m"), "author": "user", "kind": "reopen", "created": now(),
                                  "text": f"Decision revoked: {t['decision']}"})
            store.unplan(s, t)
            t.update(state="open", decision=None, closed=None)
            self.done(s, t)

        def act_delete(self, s, t, data):
            """Deletes an applied or closed topic from the discussion together
            with its subquestions, which must all be applied or closed too.
            Responds with the ids of the deleted topics."""
            if t["state"] not in ("applied", "closed"):
                self.fail(f"only an applied or closed question is deleted, this one is {STATE_NAME[t['state']]}", 409)
                return
            if not store.removable(s, t):
                self.fail("the question has subquestions that are neither applied nor closed — nothing deleted", 409)
                return
            ids = store.remove(s, [t])
            store.save(s)
            self.send_json({"deleted": ids})

        # ---- Claude actions

        def act_claude(self, s, t, data):
            """Claude's reply. Answers the messages of the session's current
            work, and if the topic is a different one, all unanswered ones; a
            followup answers nothing. With working the topic stays in Claude's
            work until its next reply without working, a decision or Close."""
            if not self.need_open(t):
                return
            sid = s["session"]
            work = store.working.get(sid)
            if data.get("followup"):
                answers = []
            elif work and work["tid"] == t["id"] and work["questions"]:
                answers = work["questions"]
            else:
                answers = (pending(t) or {}).get("questions", [])
                if not answers:
                    self.fail("the topic has no unanswered messages — reply not sent; "
                              "an addition to a reply goes with --followup", 409)
                    return
            t["messages"].append({"id": new_id("m"), "author": "claude", "text": data.get("text", ""),
                                  "created": now(), "answers": answers})
            if data.get("title"):
                t["title"] = data["title"]
            t["inWork"] = bool(data.get("working"))
            if work and work["tid"] == t["id"]:
                del store.working[sid]
            self.done(s, t)

        def act_decision(self, s, t, data):
            """Records the decision and resolves the topic, whatever the
            states of its subquestions. The message about the decision comes
            into the parent's discussion, whatever the parent's state. Refused
            once when the user cancelled Resolve that Claude had taken. After
            "Resolve and apply" or with auto-apply of each decision the topic's
            thread (see Store.thread) goes into a plan at once: the response
            has its maker (applying, see Store.apply) and the number of its
            decisions (planned)."""
            decision = (data.get("decision") or "").strip()
            if not decision:
                self.fail("empty decision", 400)
                return
            if not self.need_open(t):
                return
            if t.pop("resolveCancelled", None):
                store.save(s)
                self.fail("the user cancelled Resolve while you were recording the decision — the topic stays open, "
                          "nothing changed", 409)
                return
            t.pop("resolveTaken", None)
            by = "resolve" if t.pop("resolveApply", None) and t.get("resolveRequested") else \
                "each" if s.get("autoApply") and s.get("autoApplyEach") else None
            t["messages"].append({"id": new_id("m"), "author": "claude", "kind": "decision", "text": decision,
                                  "created": now(), "answers": (pending(t) or {}).get("questions", [])})
            t.update(state="resolved", decision=decision, closed=now(), resolveRequested=None, inWork=False)
            for sid, w in list(store.working.items()):
                if w["tid"] == t["id"]:
                    del store.working[sid]
            parent = store.topic(s, t["parent"]) if t["parent"] else None
            if parent:
                parent["messages"].append(subdecision(t))
                parent["updated"] = now()
            planned = store.apply(s, by=by, todo=store.thread(s, t)) if by else 0
            self.done(s, t, {"autoApplied": store.auto_apply(s), "applying": by if planned else None,
                             "planned": planned})

        def act_applied(self, s, t, data):
            """Claude's report on the decision of a resolved topic of the plan
            of "Apply resolved": the reply about what was done comes into the
            topic, and the topic becomes applied. With failed — the item was
            not carried out: the reply says why, and the topic stays resolved
            and leaves the plan, so "Apply resolved" hands it again."""
            text = (data.get("text") or "").strip()
            if not text:
                self.fail("empty report: say what was done, or with --failed why it was not", 400)
                return
            if t["state"] == "open":
                self.fail("topic open: the user reopened it, its decision is revoked — nothing changed", 409)
                return
            if t["state"] != "resolved":
                self.fail(f"topic {STATE_NAME[t['state']]} — nothing changed", 409)
                return
            if not t.get("applying"):
                self.fail("the topic's decision is not in a plan of “Apply resolved” — nothing changed", 409)
                return
            failed = bool(data.get("failed"))
            t["messages"].append({"id": new_id("m"), "author": "claude", "kind": "notApplied" if failed else "applied",
                                  "text": text, "created": now(), "answers": []})
            store.unplan(s, t)
            if not failed:
                t["state"] = "applied"
            self.done(s, t)

        def act_branch(self, s, t, data):
            """Opens subquestions of a topic: one or more questions after the
            first one, which stays in the topic itself. With message — the
            questions of this user message: subquestions on the user's behalf;
            the message is not answered by them and awaits Claude's reply to
            its first question in the topic. Without message — questions
            raised by Claude, whose reply in the topic asks the first one:
            subquestions on Claude's behalf that wait for the user's reply.
            With author "user" and without message — the user's questions
            about fragments of an HTML page, all of them subquestions:
            subquestions on the user's behalf with their anchors, which await
            Claude's reply; their title may be empty. With title — sets the
            topic's question in one line."""
            mid = data.get("message")
            page = data.get("author") == "user" and not mid
            qs = questions_of(data, titled=not page)
            if not qs and page:
                self.fail("a list of one or more questions with text is required", 400)
                return
            if not qs:
                self.fail("a list of one or more questions with title and text is required: the questions after "
                          "the first one, which stays in the topic itself — with message, the first question of "
                          "the message is answered in the topic; without message, Claude's reply in the topic "
                          "asks the first raised question", 400)
                return
            if not self.need_open(t):
                return
            if mid and not any(m["id"] == mid and m["author"] == "user" for m in t["messages"]):
                self.fail(f"the topic has no user message {mid}", 404)
                return
            made = [new_topic(t["id"], "user" if mid or page else "claude", q["text"], anchor_of(q.get("anchor")),
                              q.get("title") or "") for q in qs]
            s["topics"] += made
            if data.get("title"):
                t["title"] = data["title"]
            t["messages"].append({"id": new_id("m"), "author": "claude", "kind": "branch", "created": now(),
                                  "answers": [], "topics": [x["id"] for x in made],
                                  "text": "Subquestions: " + "; ".join(f"“{title_of(x)}”" for x in made)})
            work = store.working.get(s["session"])
            if work and work["tid"] == t["id"] and not work["resolve"] and set(work["questions"]) <= answered(t):
                del store.working[s["session"]]
            self.done(s, t, {"topics": [{"id": x["id"], "title": x["title"]} for x in made]})

    return Handler


def info():
    """Returns /api/info of the server on port PORT, or None if nobody answers there."""
    try:
        with urllib.request.urlopen(f"{ORIGIN}/api/info", timeout=1) as r:
            return json.loads(r.read())
    except Exception:
        return None


def session_ids(store):
    with store.cond:
        return list(store.sessions)


def publish_bar(store, sid, bar):
    """Hands the status bar bar of session sid to its pages: keeps it in
    memory with the time it came, not in the session file, and wakes the pages."""
    with store.cond:
        s = store.sessions.get(sid)
        if not s:
            return
        store.status[sid] = {**bar, "updated": now()}
        s["rev"] += 1
        store.cond.notify_all()


def cmd_serve(_):
    if info():
        print(f"already running: {ORIGIN}/")
        return 0
    store = Store()
    feed = statusfeed.Feed(lambda: session_ids(store), lambda sid, bar: publish_bar(store, sid, bar))
    try:
        httpd = ThreadingHTTPServer((HOST, PORT), make_handler(store, feed))
    except OSError as e:
        print(f"port {PORT} is busy: {e}")
        return 1
    httpd.daemon_threads = True
    feed.start()
    print(f"{ORIGIN}/  storage: {DATA}", flush=True)
    httpd.serve_forever()
    return 0


def start_server():
    """Starts the server from this file detached from the session, so that it
    outlives the session, and waits up to 5 seconds for it to answer. Returns
    whether the server answered."""
    DATA.mkdir(parents=True, exist_ok=True)
    log = open(SERVER_LOG, "a", encoding="utf-8")
    subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "serve"],
                     stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
    for _ in range(50):
        time.sleep(0.1)
        if info():
            return True
    return False


def ensure_server():
    """Starts the server if it is not on port PORT yet. Exits the program if
    the port is taken by a foreign server or an old version."""
    running = info()
    if running and running.get("version") == VERSION:
        return
    if running:
        raise SystemExit(f"another server version is on port {PORT}: stop it (cm.py stop)")
    if not start_server():
        raise SystemExit(f"the server did not start, log: {SERVER_LOG}")


# --------------------------------------------------------------- commands

def api(method, path, obj=None, timeout=70):
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8") if obj is not None else None
    req = urllib.request.Request(ORIGIN + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def call(method, path, obj=None):
    """Like api, but prints a server error or its absence and exits the
    program with code 1."""
    try:
        return api(method, path, obj)
    except urllib.error.HTTPError as e:
        print(json.loads(e.read()).get("error"))
        raise SystemExit(1)
    except (urllib.error.URLError, ConnectionError) as e:
        print(f"server {ORIGIN} is not answering ({e}): cm.py open")
        raise SystemExit(1)


def need_session(args):
    session = args.session or os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not session:
        raise SystemExit("no session: pass --session or run from Claude Code")
    return session


def read_text(args):
    if args.file:
        return Path(args.file).read_text(encoding="utf-8").strip()
    return sys.stdin.read().strip()


def lines_of(a):
    """Returns the file lines that a topic from the diff with anchor a is
    asked about: "lines 10–12 of the working tree"."""
    where = ("HEAD" if a.get("staged") else "the index") if a.get("side") == "old" else \
        ("the index" if a.get("staged") else "the working tree")
    span = f"line {a['start']}" if a["start"] == a["end"] else f"lines {a['start']}–{a['end']}"
    return f"{span} of {where}"


def image_files(text):
    """Returns the files of the session images that text shows, in the order
    of their addresses, without repeats; images deleted with their session
    are skipped."""
    files = []
    for sid, name in IMAGE_URL.findall(text or ""):
        path = IMAGES_DIR / sid / name
        if path not in files and path.is_file():
            files.append(path)
    return files


def format_topic(topics, t, task=None, hints=True):
    """Returns topic t as text for Claude: the path from the root, the quote,
    messages with ids, subquestions with decisions. With task marks what
    awaits Claude; hints — hints on what to do with the topic (new, no title)."""
    by = {x["id"]: x for x in topics}
    chain, p = [], t
    while p:
        chain.append(p)
        p = by.get(p["parent"])
    fresh = len(t["messages"]) == 1 and t["messages"][0]["author"] == "user"
    out = [f"topic: {t['id']} · {STATE_NAME[t['state']]}" + (" · new" if fresh and hints else "") +
           (" · in progress by Claude" if t["state"] == "open" and t.get("inWork") else "") +
           (" · in the plan of “Apply resolved”" if t["state"] == "resolved" and t.get("applying") else ""),
           "path: " + " › ".join(f"“{title_of(x)}”" for x in reversed(chain))]
    if hints and not t.get("title"):
        out.append("no title: set it with reply --title or branch --title")
    a = t.get("anchor")
    if a and a.get("kind") == "diff":
        out.append(f"file: {a['file']}, {lines_of(a)}")
        out.append("diff fragment " + ("of the index against HEAD:" if a.get("staged") else
                                       "of the working tree against the index:"))
        out += ["  " + r for r in a.get("rows") or []]
    elif a:
        out += [f"{name}: {a[k]}" for k, name in (("page", "page"), ("path", "section")) if a.get(k)]
        out += [f"anchor: #{a['anchor']}"] if a.get("anchor") else []
        out.append(f"quote: “{a.get('quote')}”")
    if t["state"] in ("resolved", "applied"):
        out.append(f"decision: {t['decision']}")
    kinds = {"decision": " · decision", "subdecision": " · subquestion decision", "branch": " · subquestions",
             "reopen": " · decision revoked", "reopened": " · reopened", "resolve": " · decision with Resolve",
             "closed": " · closed", "applied": " · decision applied", "notApplied": " · decision not applied"}
    for m in t["messages"]:
        who = "Claude" if m["author"] == "claude" else "User"
        kind = kinds.get(m.get("kind"), "") + (" (revoked)" if m.get("revoked") else "") + \
            (" (applied)" if m.get("applied") else "")
        if m.get("carryOut"):
            kind += " · carry out now"
        mark = ("  ← AWAITING REPLY · CARRY OUT NOW" if m.get("carryOut") else "  ← AWAITING REPLY") \
            if task and m["id"] in task["questions"] else ""
        out += ["", f"--- {who}{kind} · {m['created']} · {m['id']}{mark}", m["text"]]
        if m["author"] == "user":
            out += [f"image file: {p}" for p in image_files(m["text"])]
    kids = [x for x in topics if x["parent"] == t["id"]]
    if kids:
        out += ["", "subquestions:"]
        for k in kids:
            out.append(f"- {k['id']} “{title_of(k)}” · {STATE_NAME[k['state']]}" +
                       (f": {k['decision']}" if k["state"] in ("resolved", "applied") else ""))
    if task and task["resolve"]:
        own = next((m for m in t["messages"] if m.get("kind") == "resolve" and m["created"] == t["resolveRequested"]),
                   None)
        button = "Resolve and apply" if task.get("apply") else "Resolve"
        then = " · the decision goes into a plan at once" if task.get("apply") else ""
        out += ["", f"--- the user pressed {button} with the decision below, phrase the plan item from it · "
                    f"{t['resolveRequested']}{then}  ← RECORD DECISION", own["text"]] if own else \
            ["", f"--- the user pressed {button} · {t['resolveRequested']}{then}  ← RECORD DECISION"]
    return "\n".join(out)


def flag_of(t):
    """Returns the mark of topic t in the trees of show and of the dumps
    besides [WAITING]: Claude works on it or carries out its decision."""
    if t["state"] == "open" and t.get("inWork"):
        return " [IN PROGRESS]"
    return " [IN THE PLAN]" if t["state"] == "resolved" and t.get("applying") else ""


def finished(topics):
    """Returns the topics of the finished branches of topics in topic order.
    A branch is a top-level topic (see level) with all its subquestions at
    any depth; it is finished when none of its topics is open."""
    by = {x["id"]: x for x in topics}

    def root(t):
        while t["parent"] in by:
            t = by[t["parent"]]
        return t["id"]
    unfinished = {root(x) for x in topics if x["state"] == "open"}
    return [x for x in topics if root(x) not in unfinished]


def level(topics, parent, context=()):
    """Returns the topics from topics at level parent: whose nearest ancestor
    among topics is parent, the ancestors being found through the other
    topics of the session context; without parent — the topics without an
    ancestor among topics."""
    ids = {x["id"] for x in topics}
    by = {x["id"]: x for x in (*context, *topics)}

    def up(x):
        p = x["parent"]
        while p and p not in ids:
            p = by[p]["parent"] if p in by else None
        return p
    return [x for x in topics if up(x) == parent]


def dump(topics, context=()):
    """Returns the lines of the tree of topics with states and every topic in
    full; context — the other topics of the session, needed for the path
    from the root."""
    out, order = ["tree:"], []

    def walk(parent, depth):
        for t in sorted(level(topics, parent, context), key=lambda x: x["created"]):
            order.append(t)
            flag = " [WAITING]" if pending(t) else flag_of(t)
            out.append(f"{'  ' * depth}- {t['id']} [{STATE_NAME[t['state']]}]{flag} {title_of(t)}")
            walk(t["id"], depth + 1)

    walk(None, 0)
    if not order:
        out.append("(no topics)")
    for i, t in enumerate(order, 1):
        out += ["", f"=== topic {i} of {len(order)} ===", format_topic([*topics, *context], t, hints=False)]
    return out


def format_session(s, why, todo=""):
    """Returns the whole discussion of the deleted session s as text for
    Claude: a header with the deletion reason why and what Claude does next
    todo, the tree of topics with states and every topic in full."""
    return "\n".join([f"Discussion “{s.get('label')}” deleted: {why}. The session is disconnected. " +
                      (todo + " " if todo else "") + "Everything collected in it:", "", *dump(s["topics"])])


def format_apply(res):
    """Returns the text for Claude about applying the resolved ones — by the
    "Apply resolved" button, by auto-apply or by "Resolve and apply" — from
    the next response: the order to carry out the plan and to mark its
    questions applied, the plan from the decisions of its topics and every
    topic of the plan in full."""
    plan = res["apply"]
    ids = set(plan["ids"])
    todo = [t for t in res["topics"] if t["id"] in ids]
    rest_of = [t for t in res["topics"] if t["id"] not in ids]
    # Plans of earlier versions have auto instead of by.
    by = plan.get("by") or ("all" if plan.get("auto") else "button")
    why = {"all": "No open questions are left, and auto-apply, turned on by the user in the “Apply resolved” menu, "
                  "fired",
           "each": "Auto-apply of each decision, turned on by the user in the “Apply resolved” menu, applies the "
                   "decision right after it was recorded",
           "resolve": f"The user pressed “Resolve and apply” on the question “{title_of(todo[0])}”" if todo else
                      "The user pressed “Resolve and apply”"}.get(by, "The user pressed “Apply resolved”")
    rest = "Branches with open questions wait in the discussion" if by in ("button", "all") else \
        "Do not wait for the other questions: they stay in the discussion"
    return "\n".join([f"{why} in the discussion “{res.get('label')}”: carry out the plan. "
                      "Its questions stay in the discussion, resolved and marked [IN THE PLAN]: as soon as an item "
                      "is carried out, mark its question applied with the report of what was done — cm.py applied "
                      f"<id> -f <file>; an item that is not carried out — with --failed and the reason. {rest}; "
                      "the session is connected.",
                      "", "plan:", *format_plan(plan_of(todo, context=rest_of)), "", "questions of the plan:",
                      *dump(todo, rest_of)])


def plan_of(topics, parent=None, context=()):
    """Returns plan items from the decisions of topics at level parent (see
    level, context): a list of pairs (resolved or applied topic, its
    subitems) in topic order. Decisions of subquestions of a topic without a
    decision rise to its level."""
    items = []
    for t in level(topics, parent, context):
        sub = plan_of(topics, t["id"], context)
        if t["state"] in ("resolved", "applied"):
            items.append((t, sub))
        else:
            items += sub
    return items


def format_plan(items, prefix=""):
    """Returns the lines of a numbered plan from plan_of items: "1.", "1.1."
    and so on; an item has the decision, the question and its topic's id."""
    out = []
    for i, (t, sub) in enumerate(items, 1):
        num = f"{prefix}{i}."
        out.append(f"{'   ' * prefix.count('.')}{num} {t['decision']} [question “{title_of(t)}”, {t['id']}]")
        out += format_plan(sub, num)
    return out


def closed_report(session):
    """Returns the whole discussion of session session closed by leave or by
    the "Stop discussion" button and erases its file; None if the session is
    not closed or the text was already returned."""
    path = DATA / "deleted" / (session + ".json")
    if not path.exists():
        return None
    s = upgrade_session(json.loads(path.read_text(encoding="utf-8")))
    if s.get("stopped"):
        text = format_session(s, "the user stopped it with the “Stop discussion” button on the session page",
                              "Do not start wait again: list the outcome in the chat by step 3 of the stop skill "
                              "(/live-comments:stop); its steps 1 and 2 are done. Stopping closes only the "
                              "discussion and does not change your work. Carry on the work in progress, such as the "
                              "plan of “Apply resolved”, without asking, and give its results in the chat without "
                              "setting the activity and without marking questions applied.")
    else:
        text = format_session(s, "the session was closed by leave")
    path.unlink()
    return text


def cmd_open(args):
    session = need_session(args)
    ensure_server()
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    repo = top.stdout.strip() if top.returncode == 0 else None
    res = call("POST", "/api/sessions", {"session": session, "label": args.label, "repo": repo})
    print(f"session page: {ORIGIN}/{session}")
    print(f"change review: {ORIGIN}/{session}/diff" + ("" if repo else " (the session is not in a git repository)"))
    print(f"session: {session} “{res['label']}”")


def cmd_embed(args):
    session = need_session(args)
    tag = f'<script src="{ORIGIN}/embed.js" data-session="{session}"></script>'
    if args.print:
        print(tag)
        return 0
    if not args.page:
        print("no page: pass PAGE or --print")
        return 1
    page = Path(args.page).resolve()
    if not page.is_file():
        print(f"no page {page}")
        return 1
    # The file's own line endings stay: only the script line changes.
    try:
        with open(page, encoding="utf-8", newline="") as f:
            text = f.read()
    except UnicodeDecodeError:
        print(f"the page is not in UTF-8: {page}")
        return 1
    nl = "\r\n" if "\r\n" in text else "\n"
    text = EMBED_LINE.sub("", text)
    # </body> in a comment or in the text of a script, a style or a text field
    # is not the end of the body.
    markup = PAGE_COMMENT.sub(lambda m: " " * len(m.group()), text)
    markup = RAW_TEXT.sub(lambda m: m.group(1) + " " * len(m.group(3)) + m.group(4), markup)
    ends = list(re.finditer(r"</body\s*>", markup, re.I))
    if ends:
        # The line goes right before the last </body>: on the line of
        # </body> with its indent, if </body> starts its line.
        i = ends[-1].start()
        j = text.rfind("\n", 0, i) + 1
        if text[j:i].strip():
            text = text[:i] + nl + tag + nl + text[i:]
        else:
            text = text[:j] + text[j:i] + tag + nl + text[j:]
    else:
        # A blank line before the line: in Markdown the script is then a block
        # of its own, not a part of the last paragraph, list or footnote.
        if text.strip():
            text = text.rstrip("\r\n") + nl + nl
        text += tag + nl
    with open(page, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    print(f"page: {page.as_uri()}")
    print(f"written: {tag}" + ("" if ends else " (no </body>: at the end of the file)"))


def sleep_till_killed():
    """The wait of a session ended by the SessionEnd hook. On /clear Claude
    Code runs the hook and keeps background tasks in the new conversation, and
    the end of a background task starts a turn there. So the wait does not end:
    Claude Code kills it on exit; without its shell it ends by itself."""
    shell = os.getppid()
    while os.getppid() == shell:
        time.sleep(30)
    return 0


def cmd_wait(args):
    session = need_session(args)
    failures = 0
    while True:
        try:
            res = api("GET", f"/api/{session}/next?timeout=50")
            failures = 0
        except urllib.error.HTTPError as e:
            report = closed_report(session) if e.code == 410 else None
            if not report and (read_session(session) or {}).get("ended"):
                return sleep_till_killed()
            print(report or json.loads(e.read()).get("error"))
            return 0 if report else 1
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            # leave of the last session stops the server before it manages to
            # answer: the report is taken from the file.
            report = closed_report(session)
            if report:
                print(report)
                return 0
            # The server is stopped or crashed while the session is not
            # closed: the wait starts it again, and the session keeps listening.
            # A disconnected session does not start it.
            saved = read_session(session)
            if saved and saved.get("ended"):
                return sleep_till_killed()
            if saved and not saved.get("connected"):
                print(f"session {session} is not connected: cm.py open")
                return 1
            if saved and not info() and start_server():
                continue
            failures += 1
            if failures > 24:
                print(f"server {ORIGIN} is not answering: {e}")
                return 1
            time.sleep(5)
            continue
        if res.get("apply"):
            print(format_apply(res))
            return 0
        if res.get("task"):
            t = next(x for x in res["topics"] if x["id"] == res["task"]["tid"])
            print(f"Topics awaiting Claude: {res['queue']}. The first one:\n")
            print(format_topic(res["topics"], t, res["task"]))
            return 0


def cmd_reply(args):
    t = call("POST", f"/api/{need_session(args)}/topics/{args.id}/claude",
             {"text": read_text(args), "followup": args.followup, "working": args.working, "title": args.title})
    print(f"reply in topic {t['id']} “{title_of(t)}”")


def read_questions(args):
    qs = json.loads(Path(args.file).read_text(encoding="utf-8"))
    if not isinstance(qs, list):
        raise SystemExit("FILE is a JSON list [{\"title\": …, \"text\": …}]")
    return qs


def cmd_branch(args):
    res = call("POST", f"/api/{need_session(args)}/topics/{args.id}/branch",
               {"questions": read_questions(args), "message": args.message, "title": args.title})
    print(f"subquestions of topic {args.id}:")
    for x in res["topics"]:
        print(f"- {x['id']} “{x['title']}”")


def cmd_ask(args):
    res = call("POST", f"/api/{need_session(args)}/topics", {"questions": read_questions(args)})
    print("topics:")
    for x in res["topics"]:
        print(f"- {x['id']} “{x['title']}”")


def cmd_chat(args):
    session = need_session(args)
    res = call("POST", f"/api/{session}/topics", {"questions": read_questions(args), "author": "user"})
    print("topics:")
    for x in res["topics"]:
        print(f"- {x['id']} “{x['title']}” {ORIGIN}/{session}/{x['id']}")


def cmd_resolve(args):
    decision = args.decision if args.file is None else Path(args.file).read_text(encoding="utf-8")
    t = call("POST", f"/api/{need_session(args)}/topics/{args.id}/decision", {"decision": decision})
    print(f"topic {t['id']} resolved: {t['decision']}")
    if t.get("applying"):
        why = "the user pressed “Resolve and apply”" if t["applying"] == "resolve" else \
            "auto-apply of each decision, turned on by the user, applies it at once"
        print(f"{why}: the decision went into a plan of “Apply resolved”" +
              (f" with its resolved subquestions ({t['planned'] - 1})" if t["planned"] > 1 else "") +
              "; wait will give the plan — carry it out without waiting for the other questions")
    if t.get("autoApplied"):
        print("no open questions are left: auto-apply, turned on by the user, applied the resolved ones; "
              "wait will give the plan")


def cmd_close(args):
    t = call("POST", f"/api/{need_session(args)}/topics/{args.id}/close", {"claude": True})
    print(f"topic {t['id']} closed without a decision")
    if t.get("autoApplied"):
        print("no open questions are left: auto-apply, turned on by the user, applied the resolved ones; "
              "wait will give the plan")


def cmd_applied(args):
    t = call("POST", f"/api/{need_session(args)}/topics/{args.id}/applied",
             {"text": read_text(args), "failed": args.failed})
    if args.failed:
        print(f"topic {t['id']} not applied: it stays resolved, left the plan and goes to the next “Apply resolved”")
    else:
        print(f"topic {t['id']} applied: {t['decision']}")


def session_topics(args):
    return call("GET", f"/api/{need_session(args)}/state")


def cmd_thread(args):
    st = session_topics(args)
    t = next((x for x in st["topics"] if x["id"] == args.id), None)
    if not t:
        print(f"no topic {args.id}")
        return 1
    print(format_topic(st["topics"], t))


def cmd_show(args):
    st = session_topics(args)
    print(f"session {st['session']} “{st.get('label')}”" + (" — listening" if st.get("listening") else ""))
    a = st.get("activity")
    if a:
        print(f"activity: {a['text']}" + (f" (topic {a['topic']})" if a.get("topic") else ""))
    print(f"page: {ORIGIN}/{st['session']}")

    def walk(parent, depth):
        for t in (x for x in st["topics"] if x["parent"] == parent):
            flag = " [WAITING]" if t["id"] in st["queue"] else flag_of(t)
            print(f"{'  ' * depth}- {t['id']} [{STATE_NAME[t['state']]}]{flag} {title_of(t)}")
            walk(t["id"], depth + 1)

    walk(None, 0)


def cmd_activity(args):
    res = call("POST", f"/api/{need_session(args)}/activity", {"text": args.text, "topic": args.topic})
    a = res["activity"]
    print(f"activity: {a['text']}" + (f" (topic {a['topic']})" if a.get("topic") else "") if a
          else "activity cleared: the pages show the default phrases")


def cmd_image(args):
    session = need_session(args)
    files = [Path(f).expanduser().resolve() for f in args.files]
    for f in files:
        if not f.is_file():
            print(f"no file {f}")
            return 1
        if f.stat().st_size > IMAGE_MAX:
            print(f"the image is larger than {IMAGE_MAX // 1024 // 1024} MB: {f}")
            return 1
        with open(f, "rb") as h:
            if not image_type(h.read(IMAGE_HEAD)):
                print(f"not a PNG, JPEG, GIF, WebP, AVIF or SVG image: {f}")
                return 1
    print("images:")
    for f in files:
        res = call("POST", f"/api/{session}/images", {"data": base64.b64encode(f.read_bytes()).decode("ascii")})
        print(f"- {f}: {res['url']}")


def cmd_leave(args):
    session = need_session(args)
    res = call("POST", f"/api/sessions/{session}/delete", {})
    print(closed_report(session) or f"session {session} deleted")
    print(f"\nconnected sessions: {res['connected']}" + ("; server stopped" if res["connected"] == 0 else ""))


def stored_ids():
    """Returns the ids of the sessions that have files on the disk (see session_files)."""
    ids = {p.stem for p in DATA.glob("*.json")} | {p.stem for p in (DATA / "deleted").glob("*.json")}
    ids |= {p.name for p in IMAGES_DIR.glob("*") if p.is_dir()} | {p.name for p in KEPT_AUTO_APPLY.glob("*")}
    return {x for x in ids if SAFE_ID.match(x)}


def stored_session(sid):
    """Returns session sid from its file, also closed by leave and waiting for its report, or {}."""
    s = read_session(sid)
    if s:
        return s
    try:
        return json.loads((DATA / "deleted" / (sid + ".json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def size_text(n):
    """Returns size n in bytes as text: 512 B, 12.3 KB, 4.5 MB."""
    if n < 1024:
        return f"{n} B"
    for unit in ("KB", "MB", "GB"):
        n /= 1024
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}"


def files_stat(sid):
    """Returns the size of the files of session sid and the time of the
    latest change of them in Unix seconds: (bytes, mtime); without files —
    (0, None)."""
    size, latest = 0, None
    for p in session_files(sid):
        try:
            st = p.stat()
        except FileNotFoundError:
            continue
        size += st.st_size
        latest = max(latest or 0, st.st_mtime)
    return size, latest


def cmd_sessions(_):
    current = os.environ.get("CLAUDE_CODE_SESSION_ID")
    rows = []
    for sid in stored_ids():
        size, latest = files_stat(sid)
        if latest is None:
            continue
        s = stored_session(sid)
        state = ("connected" if s.get("connected") else "disconnected") if read_session(sid) else "closed"
        rows.append((latest, sid, s.get("label"), state, launch_dir(sid) or s.get("repo"), size))
    rows.sort()
    t = time.time()
    print(f"sessions: {len(rows)}, {size_text(sum(r[5] for r in rows))}")
    for latest, sid, label, state, where, size in rows:
        print(f"- {sid} “{label or '—'}” · {state}" + (" · this session" if sid == current else ""))
        print(f"  directory: {where or 'unknown'}")
        print(f"  size: {size_text(size)} · last activity: {datetime.fromtimestamp(latest):%Y-%m-%d %H:%M}, "
              f"{int((t - latest) // 86400)} days ago")


def cmd_purge(args):
    bad = next((x for x in args.ids if not SAFE_ID.match(x)), None)
    if bad:
        print(f"invalid session id: {bad}")
        return 1
    running = info()
    if running and running.get("version") != VERSION:
        print(f"another server version is on port {PORT}: stop it (cm.py stop)")
        return 1
    freed, connected = 0, None
    for sid in args.ids:
        size, latest = files_stat(sid)
        label = stored_session(sid).get("label")
        if latest is None and not (running and sid in running["sessions"]):
            print(f"- {sid}: no such session")
            continue
        if running:
            connected = call("POST", f"/api/sessions/{sid}/purge", {})["connected"]
            # Without connected sessions the server stops: the rest is deleted from the disk.
            if not connected:
                running = None
        else:
            purge_files(sid)
        freed += size
        print(f"- {sid} “{label or '—'}”: deleted, {size_text(size)}")
    print(f"freed: {size_text(freed)}")
    if connected is not None:
        print(f"connected sessions: {connected}" + ("; server stopped" if connected == 0 else ""))


def cmd_disconnect(args):
    if not args.hook:
        session = need_session(args)
        res = call("POST", f"/api/sessions/{session}/disconnect", {})
        print(f"session {session} disconnected, the discussion stays: {ORIGIN}/{session}")
        print(f"connected sessions: {res['connected']}" + ("; server stopped" if res["connected"] == 0 else ""))
        return 0
    # The SessionEnd hook: the end of a Claude Code session must not fail or
    # start the server, so errors are ignored.
    try:
        session = str(json.load(sys.stdin).get("session_id") or "")
    except (ValueError, AttributeError):
        return 0
    saved = read_session(session) if SAFE_ID.match(session) else None
    if not saved or not saved.get("connected"):
        return 0
    if info():
        try:
            api("POST", f"/api/sessions/{session}/disconnect", {"ended": True}, timeout=5)
        except Exception:
            pass
    else:
        saved.update(connected=False, ended=True)
        write_session(saved)
    return 0


def cmd_stop(_):
    api("POST", "/api/shutdown", {})
    print("server stopped")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def cmd(name, *args):
        sp = sub.add_parser(name)
        if name not in ("serve", "stop", "sessions", "purge"):
            sp.add_argument("--session")
        for a in args:
            sp.add_argument(a)
        return sp

    cmd("serve")
    cmd("stop")
    cmd("open").add_argument("--label")
    e = cmd("embed")
    e.add_argument("page", nargs="?")
    e.add_argument("--print", action="store_true")
    cmd("wait")
    cmd("leave")
    cmd("show")
    cmd("thread", "id")
    r = cmd("reply", "id")
    r.add_argument("-f", "--file")
    r.add_argument("--title")
    r.add_argument("--followup", action="store_true")
    r.add_argument("--working", action="store_true")
    b = cmd("branch", "id")
    b.add_argument("-f", "--file", required=True)
    b.add_argument("--message")
    b.add_argument("--title")
    d = cmd("resolve", "id").add_mutually_exclusive_group(required=True)
    d.add_argument("--decision")
    d.add_argument("-f", "--file")
    cmd("close", "id")
    ap = cmd("applied", "id")
    ap.add_argument("-f", "--file")
    ap.add_argument("--failed", action="store_true")
    cmd("ask").add_argument("-f", "--file", required=True)
    cmd("chat").add_argument("-f", "--file", required=True)
    a = cmd("activity")
    a.add_argument("text", nargs="?")
    a.add_argument("--topic")
    cmd("image").add_argument("files", nargs="+")
    cmd("sessions")
    cmd("purge").add_argument("ids", nargs="+")
    cmd("disconnect").add_argument("--hook", action="store_true")
    args = p.parse_args()
    handlers = {"serve": cmd_serve, "stop": cmd_stop, "open": cmd_open, "embed": cmd_embed, "wait": cmd_wait,
                "leave": cmd_leave, "show": cmd_show, "thread": cmd_thread, "reply": cmd_reply,
                "branch": cmd_branch, "resolve": cmd_resolve, "close": cmd_close, "applied": cmd_applied, "ask": cmd_ask,
                "chat": cmd_chat, "activity": cmd_activity, "image": cmd_image, "sessions": cmd_sessions, "purge": cmd_purge,
                "disconnect": cmd_disconnect}
    return handlers[args.cmd](args) or 0


if __name__ == "__main__":
    sys.exit(main())
