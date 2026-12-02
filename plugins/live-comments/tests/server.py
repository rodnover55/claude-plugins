"""A live-comments server of its own for the tests: on a free port, with its
storage, settings and Claude Code directory inside a work directory, so the
user's server on port 8765 and the user's discussions are not touched.

    server.py PORT          the server in the current process; the
                            directories come from the environment
"""

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

START = Path(__file__).resolve().parent.parent / "skills" / "start"

# The bar file of the tests: one item with the sent field "note".
STATUSBAR = """import json, sys
data = json.load(sys.stdin)
print(json.dumps({"items": [{"blocks": [{"text": "note"}, {"text": str(data.get("note", "none")), "style": "strong"}],
                             "title": "the note"}]}))
"""


class Server:
    """The server process and requests to it.

    work — the work directory, port — the port to listen on. sessions — the
    ids of Claude Code sessions that get a transcript, so their pages have
    the status bar.
    """

    def __init__(self, work, port, sessions=()):
        self.origin = f"http://127.0.0.1:{port}"
        work = Path(work)
        config = work / "config" / "live-comments"
        config.mkdir(parents=True)
        (config / "statusbar.py").write_text(STATUSBAR, encoding="utf-8")
        for sid in sessions:
            project = work / "claude" / "projects" / "tests"
            project.mkdir(parents=True, exist_ok=True)
            (project / f"{sid}.jsonl").write_text(json.dumps({"cwd": str(work)}) + "\n", encoding="utf-8")
        env = dict(os.environ, XDG_DATA_HOME=str(work / "data"), XDG_CONFIG_HOME=str(work / "config"),
                   CLAUDE_CONFIG_DIR=str(work / "claude"), LIVE_COMMENTS_LIMITS_POLL="0")
        self.proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), str(port)], env=env,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        # The server prints its address once it listens on the port.
        line = self.proc.stdout.readline().decode("utf-8", "replace")
        if not line.startswith(self.origin):
            self.close()
            raise RuntimeError(f"the test server did not start: {line.strip() or 'no output'}")

    def request(self, method, path, data=None):
        body = json.dumps(data).encode("utf-8") if data is not None else None
        req = urllib.request.Request(self.origin + path, data=body, method=method,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, data=None):
        return self.request("POST", path, data or {})

    def close(self):
        """Stops the server at once: its storage is thrown away with the work directory."""
        self.proc.kill()
        self.proc.wait()
        self.proc.stdout.close()


def serve(port):
    """Runs the server of skills/start on port. The status bar of a session
    is built at once, inside the request that needs it: when a page of the
    session polls the server for the first time and when data are sent to
    the session's status line; the thread that builds the bars on its own
    does not run, so a bar changes only by the tests."""
    sys.path.insert(0, str(START))
    import cm
    import statusfeed
    cm.PORT = port
    cm.ORIGIN = f"http://{cm.HOST}:{port}"
    seen, sent = statusfeed.Feed.page_seen, statusfeed.Feed.statusline

    def page_seen(feed, sid):
        seen(feed, sid)
        if sid not in feed.updated:
            feed.updated[sid] = time.time()
            feed.update(sid)

    def statusline(feed, sid, data):
        sent(feed, sid, data)
        feed.update(sid)

    statusfeed.Feed.start = lambda feed: None
    statusfeed.Feed.page_seen = page_seen
    statusfeed.Feed.statusline = statusline
    return cm.cmd_serve(None)


if __name__ == "__main__":
    sys.exit(serve(int(sys.argv[1])))
