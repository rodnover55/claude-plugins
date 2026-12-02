"""Tests of "Cancel Resolve" on the server: the request of Resolve is
cancelled before Claude records the decision, and the decision Claude
records for a request it has taken is refused once.

    python3 -m unittest discover -s plugins/live-comments/tests
"""

import shutil
import tempfile
import unittest
import urllib.error
import uuid
from pathlib import Path

from browser import free_port
from server import Server

HERE = Path(__file__).resolve().parent

server = None
work = None


def setUpModule():
    global server, work
    work = tempfile.mkdtemp(prefix="work-", dir=HERE)
    try:
        server = Server(Path(work) / "server", free_port())
    except Exception:
        tearDownModule()
        raise


def tearDownModule():
    if server:
        server.close()
    if work:
        shutil.rmtree(work, ignore_errors=True)


class UnresolveTest(unittest.TestCase):
    def setUp(self):
        self.sid = "s" + uuid.uuid4().hex[:12]
        server.post("/api/sessions", {"session": self.sid, "label": "Tests"})
        self.tid = self.post("", {"text": "A question"})["id"]
        self.post(f"/{self.tid}/claude", {"text": "A reply"})

    def post(self, path, data=None):
        return server.post(f"/api/{self.sid}/topics{path}", data)

    def refused(self, path, data=None):
        """Returns the error of a request the server refuses with 409."""
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.post(path, data)
        self.assertEqual(e.exception.code, 409)
        with e.exception:
            return e.exception.read().decode()

    def state(self):
        return server.get(f"/api/{self.sid}/state")

    def next(self):
        return server.get(f"/api/{self.sid}/next?timeout=0")

    def test_cancel_before_claude_takes_it(self):
        self.post(f"/{self.tid}/resolve", {"text": "My decision"})
        self.assertEqual(self.state()["queue"], [self.tid])
        t = self.post(f"/{self.tid}/unresolve")
        self.assertEqual(t["text"], "My decision")
        self.assertEqual([t["state"], t["resolveRequested"]], ["open", None])
        # The decision of the request leaves the discussion, and nothing awaits Claude.
        self.assertEqual([m["text"] for m in t["messages"]], ["A question", "A reply"])
        self.assertEqual(self.state()["queue"], [])
        self.assertIsNone(self.next()["task"])
        self.assertIn("Resolve is not requested", self.refused(f"/{self.tid}/unresolve"))
        # Close is available again, and a decision from the user's words is recorded.
        self.post(f"/{self.tid}/messages", {"text": "Agreed"})
        self.assertEqual(self.next()["task"]["tid"], self.tid)
        self.assertEqual(self.post(f"/{self.tid}/decision", {"decision": "Do it"})["state"], "resolved")

    def test_cancel_while_claude_records_the_decision(self):
        self.post(f"/{self.tid}/resolve")
        task = self.next()["task"]
        self.assertEqual([task["tid"], task["resolve"]], [self.tid, True])
        self.assertEqual(self.state()["working"]["tid"], self.tid)
        t = self.post(f"/{self.tid}/unresolve")
        self.assertEqual([t["state"], t["text"]], ["open", ""])
        # The page no longer shows Claude recording the decision.
        self.assertIsNone(self.state()["working"])
        # Claude's decision is refused once.
        self.assertIn("the user cancelled Resolve", self.refused(f"/{self.tid}/decision", {"decision": "Do it"}))
        t = next(x for x in self.state()["topics"] if x["id"] == self.tid)
        self.assertEqual([t["state"], t.get("resolveCancelled")], ["open", None])
        # Resolve pressed again is recorded.
        self.post(f"/{self.tid}/resolve")
        self.assertEqual(self.next()["task"]["tid"], self.tid)
        self.assertEqual(self.post(f"/{self.tid}/decision", {"decision": "Do it"})["state"], "resolved")
        self.assertIn("already recorded the decision", self.refused(f"/{self.tid}/unresolve"))

    def test_resolve_again_before_claude_records_the_cancelled_one(self):
        self.post(f"/{self.tid}/resolve", {"text": "The first decision"})
        self.next()
        self.post(f"/{self.tid}/unresolve")
        self.post(f"/{self.tid}/resolve", {"text": "The second decision"})
        # The decision of the cancelled request is refused; the new request comes through wait.
        self.assertIn("the user cancelled Resolve", self.refused(f"/{self.tid}/decision", {"decision": "The first"}))
        task = self.next()["task"]
        self.assertEqual([task["tid"], task["resolve"]], [self.tid, True])
        t = next(x for x in self.state()["topics"] if x["id"] == self.tid)
        self.assertEqual([m["text"] for m in t["messages"] if m.get("kind") == "resolve"], ["The second decision"])
        self.assertEqual(self.post(f"/{self.tid}/decision", {"decision": "The second"})["decision"], "The second")

    def test_cancel_keeps_the_questions_of_the_task(self):
        self.post(f"/{self.tid}/messages", {"text": "One more question"})
        self.post(f"/{self.tid}/resolve")
        self.next()
        self.post(f"/{self.tid}/unresolve")
        # Claude still answers the question of the task.
        self.assertEqual(self.state()["working"], {"tid": self.tid, "resolve": False, "carryOut": False})
        t = self.post(f"/{self.tid}/claude", {"text": "The answer"})
        self.assertEqual(t["messages"][-1]["answers"], [t["messages"][-2]["id"]])


if __name__ == "__main__":
    unittest.main()
