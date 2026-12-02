"""Tests of "Apply resolved" on the server: the plan keeps its questions in
the discussion, Claude marks each one applied with the report of what was
done, and the user deletes applied questions.

    python3 -m unittest discover -s plugins/live-comments/tests
"""

import shutil
import sys
import tempfile
import unittest
import urllib.error
import uuid
from pathlib import Path

from browser import free_port
from server import START, Server

sys.path.insert(0, str(START))
import cm  # noqa: E402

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


class ApplyTest(unittest.TestCase):
    def setUp(self):
        self.sid = "s" + uuid.uuid4().hex[:12]
        server.post("/api/sessions", {"session": self.sid, "label": "Tests"})

    def topic(self, text, parent=None):
        """Creates a question, at the top level or as a subquestion of parent, and returns its id."""
        if parent:
            return self.post(f"/topics/{parent}/branch", {"questions": [{"title": text, "text": text}]})["topics"][0]["id"]
        return self.post("/topics", {"text": text})["id"]

    def post(self, path, data=None):
        return server.post(f"/api/{self.sid}{path}", data)

    def resolve(self, tid, decision="Decided"):
        self.post(f"/topics/{tid}/decision", {"decision": decision})

    def apply(self):
        return server.post(f"/api/sessions/{self.sid}/apply")

    def refused(self, path, data=None, session=False):
        """Returns the error of a request the server refuses with 409."""
        with self.assertRaises(urllib.error.HTTPError) as e:
            server.post(f"/api/sessions/{self.sid}{path}" if session else f"/api/{self.sid}{path}", data)
        self.assertEqual(e.exception.code, 409)
        with e.exception:
            return e.exception.read().decode()

    def state(self):
        return server.get(f"/api/{self.sid}/state")

    def states(self):
        """Returns topic id → [state, plan] of the session's topics."""
        return {t["id"]: [t["state"], t.get("applying")] for t in self.state()["topics"]}

    def next(self):
        return server.get(f"/api/{self.sid}/next?timeout=0")

    def test_plan_keeps_its_questions_and_is_given_once(self):
        first, second = self.topic("The first question"), self.topic("The second question")
        sub = self.topic("A subquestion", first)
        closed = self.topic("A closed subquestion", first)
        self.post(f"/topics/{closed}/close")
        self.resolve(sub, "Do the subquestion")
        self.resolve(first, "Do the first one")
        self.assertEqual(self.apply()["applied"], 2)
        states = self.states()
        plan = states[first][1]
        self.assertTrue(plan)
        self.assertEqual(states, {first: ["resolved", plan], second: ["open", None], sub: ["resolved", plan],
                                  closed: ["closed", None]})
        self.assertEqual(self.state()["plans"], 1)
        # The resolved ones of the plan are not applied again.
        self.assertIn("nothing to apply", self.refused("/apply", session=True))
        res = self.next()
        self.assertEqual(res["apply"]["ids"], [first, sub])
        text = cm.format_apply(res)
        self.assertIn("1. Do the first one", text)
        self.assertIn("1.1. Do the subquestion", text)
        self.assertIn("cm.py applied", text)
        self.assertIn(f"{first} [resolved] [IN THE PLAN]", text)
        self.assertNotIn(f"=== topic 3", text)
        self.assertEqual(self.state()["plans"], 0)
        self.assertNotIn("apply", self.next())

    def test_applied_report_comes_into_the_topic(self):
        tid = self.topic("A question")
        self.resolve(tid, "Do it")
        # A decision without a plan is not applied.
        self.assertIn("not in a plan", self.refused(f"/topics/{tid}/applied", {"text": "Done"}))
        self.apply()
        self.next()
        t = self.post(f"/topics/{tid}/applied", {"text": "Changed `a.py`"})
        self.assertEqual([t["state"], t.get("applying"), t["decision"]], ["applied", None, "Do it"])
        self.assertEqual([t["messages"][-1][k] for k in ("author", "kind", "text")], ["claude", "applied", "Changed `a.py`"])
        self.assertIn("topic applied", self.refused(f"/topics/{tid}/applied", {"text": "Again"}))
        # An applied question is not reopened: its decision is carried out.
        self.assertIn("this one is applied", self.refused(f"/topics/{tid}/reopen"))
        out = cm.format_topic(self.state()["topics"], t)
        self.assertIn("decision: Do it", out)
        self.assertIn("Claude · decision applied", out)

    def test_failed_item_stays_resolved_and_is_applied_again(self):
        tid = self.topic("A question")
        self.resolve(tid)
        self.apply()
        self.next()
        t = self.post(f"/topics/{tid}/applied", {"text": "The file is gone", "failed": True})
        self.assertEqual([t["state"], t.get("applying"), t["messages"][-1]["kind"]], ["resolved", None, "notApplied"])
        self.assertEqual(self.apply()["applied"], 1)
        self.assertEqual(self.next()["apply"]["ids"], [tid])

    def test_reopened_question_leaves_the_plan(self):
        first, second = self.topic("The first question"), self.topic("The second question")
        self.resolve(first)
        self.resolve(second)
        self.apply()
        self.post(f"/topics/{first}/reopen")
        self.assertEqual(self.states()[first], ["open", None])
        task = self.next()
        self.assertEqual(task["apply"]["ids"], [second])
        self.assertIn("reopened it", self.refused(f"/topics/{first}/applied", {"text": "Done"}))
        # A plan whose questions are all reopened is not given.
        self.post(f"/topics/{second}/reopen")
        self.resolve(second)
        self.apply()
        self.post(f"/topics/{second}/reopen")
        self.assertEqual(self.state()["plans"], 0)
        self.assertNotIn("apply", self.next())

    def test_auto_apply_hands_the_plan_and_keeps_the_questions(self):
        tid = self.topic("A question")
        server.post(f"/api/sessions/{self.sid}/auto-apply", {"on": True, "once": True})
        self.resolve(tid)
        self.assertEqual(self.states()[tid][0], "resolved")
        res = self.next()
        self.assertEqual(res["apply"]["by"], "all")
        self.assertEqual(res["apply"]["ids"], [tid])

    def test_resolve_and_apply_hands_the_thread_at_once(self):
        tid, other = self.topic("A question"), self.topic("Another question")
        done = self.topic("A resolved subquestion", tid)
        talk = self.topic("An open subquestion", tid)
        under_talk = self.topic("A resolved one under the open one", talk)
        closed = self.topic("A closed subquestion", tid)
        under_closed = self.topic("A resolved one under the closed one", closed)
        self.post(f"/topics/{closed}/close")
        for x in (done, under_talk, under_closed):
            self.resolve(x, "Do " + x)
        self.post(f"/topics/{tid}/resolve", {"apply": True})
        res = self.next()
        self.assertEqual([res["task"]["tid"], res["task"]["apply"]], [tid, True])
        text = cm.format_topic(res["topics"], next(t for t in res["topics"] if t["id"] == tid), res["task"])
        self.assertIn("the user pressed Resolve and apply · ", text)
        self.assertIn("the decision goes into a plan at once  ← RECORD DECISION", text)
        t = self.post(f"/topics/{tid}/decision", {"decision": "Do it"})
        self.assertEqual([t["applying"], t["planned"], t.get("resolveApply")], ["resolve", 3, None])
        # The thread goes without waiting for the open questions; the one under the open subquestion waits.
        plan = self.states()[tid][1]
        self.assertEqual({x: s for x, s in self.states().items() if s[1]}, {
            tid: ["resolved", plan], done: ["resolved", plan], under_closed: ["resolved", plan]})
        res = self.next()
        self.assertEqual([res["apply"]["by"], res["apply"]["ids"]], ["resolve", [tid, done, under_closed]])
        text = cm.format_apply(res)
        self.assertIn("The user pressed “Resolve and apply” on the question “A question”", text)
        self.assertIn("Do not wait for the other questions", text)
        self.assertIn("1. Do it", text)
        self.assertIn(f"1.1. Do {done}", text)
        self.assertIn(f"1.2. Do {under_closed}", text)
        self.assertEqual(self.states()[other], ["open", None])

    def test_cancelled_resolve_and_apply_applies_nothing(self):
        tid = self.topic("A question")
        self.post(f"/topics/{tid}/resolve", {"apply": True})
        self.post(f"/topics/{tid}/unresolve")
        self.post(f"/topics/{tid}/resolve")
        self.assertFalse(self.next()["task"]["apply"])
        t = self.post(f"/topics/{tid}/decision", {"decision": "Do it"})
        self.assertEqual([t["applying"], t["planned"]], [None, 0])
        self.assertEqual(self.state()["plans"], 0)

    def test_auto_apply_of_each_decision(self):
        first, second, third = self.topic("The first"), self.topic("The second"), self.topic("The third")
        sub = self.topic("A subquestion", first)
        self.resolve(sub, "Do the subquestion")
        self.addCleanup(server.post, f"/api/sessions/{self.sid}/auto-apply", {"on": False})
        # The resolved ones without a plan go at once, also with open questions.
        r = server.post(f"/api/sessions/{self.sid}/auto-apply", {"on": True, "each": True})
        self.assertEqual([bool(r["autoApply"]), r["applied"]], [True, True])
        self.assertEqual(self.state()["autoApplyEach"], True)
        self.assertEqual([self.next()["apply"]["by"], self.states()[sub][0]], ["each", "resolved"])
        self.post(f"/topics/{sub}/applied", {"text": "Done"})
        # Each decision goes at once without its parent and the other questions.
        self.resolve(second, "Do the second")
        self.assertEqual(self.next()["apply"]["ids"], [second])
        self.post(f"/topics/{second}/applied", {"text": "Not done", "failed": True})
        t = self.post(f"/topics/{third}/decision", {"decision": "Do the third"})
        self.assertEqual([t["applying"], t["planned"], t["autoApplied"]], ["each", 1, False])
        # The item that was not carried out waits for “Apply resolved”.
        res = self.next()
        self.assertEqual(res["apply"]["ids"], [third])
        self.assertIn("Auto-apply of each decision", cm.format_apply(res))
        self.assertEqual(self.states()[second], ["resolved", None])
        # New sessions start with it, and cancelling turns it off for them.
        new = "s" + uuid.uuid4().hex[:12]
        server.post("/api/sessions", {"session": new, "label": "Tests"})
        st = server.get(f"/api/{new}/state")
        self.assertEqual([bool(st["autoApply"]), st["autoApplyEach"]], [True, True])
        server.post(f"/api/sessions/{new}/auto-apply", {"on": False})
        newer = "s" + uuid.uuid4().hex[:12]
        server.post("/api/sessions", {"session": newer, "label": "Tests"})
        self.assertIsNone(server.get(f"/api/{newer}/state")["autoApply"])

    def test_delete_takes_finished_questions(self):
        first, second = self.topic("The first question"), self.topic("The second question")
        sub = self.topic("A subquestion", first)
        self.resolve(sub)
        self.resolve(first)
        self.assertIn("this one is resolved", self.refused(f"/topics/{first}/delete"))
        self.assertIn("this one is open", self.refused(f"/topics/{second}/delete"))
        self.apply()
        self.post(f"/topics/{first}/applied", {"text": "Done"})
        # An applied question waits for its subquestion that is not applied yet.
        self.assertIn("neither applied nor closed", self.refused(f"/topics/{first}/delete"))
        self.post(f"/topics/{sub}/applied", {"text": "Done"})
        self.assertEqual(self.post(f"/topics/{first}/delete")["deleted"], [first, sub])
        self.post(f"/topics/{second}/close")
        self.assertEqual(self.post(f"/topics/{second}/delete")["deleted"], [second])
        self.assertEqual(self.state()["topics"], [])

    def test_delete_applied_and_closed(self):
        done, waits, closed, closed_waits, open_ = (self.topic(x) for x in (
            "Applied", "Applied with an open one", "Closed", "Closed with an open one", "Open"))
        done_sub = self.topic("A closed subquestion", done)
        waits_sub = self.topic("An open subquestion", waits)
        applied_sub = self.topic("An applied subquestion", open_)
        closed_sub = self.topic("A closed subquestion of an open one", open_)
        closed_waits_sub = self.topic("An open subquestion of a closed one", closed_waits)
        for tid in (done_sub, closed, closed_waits, closed_sub, waits_sub, open_):
            self.post(f"/topics/{tid}/close")
        for tid in (done, waits, applied_sub):
            self.resolve(tid)
        self.apply()
        # The subquestion of an applied question and the parent of an applied subquestion are open again.
        self.post(f"/topics/{waits_sub}/reopen")
        self.post(f"/topics/{open_}/reopen")
        for tid in (done, waits, applied_sub):
            self.post(f"/topics/{tid}/applied", {"text": "Done"})
        res = server.post(f"/api/sessions/{self.sid}/delete-done")
        self.assertEqual(res["deleted"], [done, closed, done_sub, applied_sub, closed_sub])
        self.assertEqual(set(self.states()), {waits, waits_sub, closed_waits, closed_waits_sub, open_})
        self.assertIn("nothing deleted", self.refused("/delete-done", session=True))

    def test_plans_of_earlier_versions_come_back(self):
        parent = cm.new_topic(None, "user", "A question", title="A question")
        parent.update(state="resolved", decision="Do it")
        closed = cm.new_topic(parent["id"], "user", "A subquestion", title="A subquestion")
        closed.update(state="closed")
        left = cm.new_topic(None, "user", "An open one")
        s = cm.upgrade_session({"session": "old", "rev": 3, "topics": [left], "applied": [
            {"id": "a1", "created": "2026-11-01T00:00:00.000Z", "auto": False, "topics": [parent, closed]}]})
        self.assertNotIn("applied", s)
        self.assertEqual([t["id"] for t in s["topics"]], [left["id"], parent["id"], closed["id"]])
        self.assertEqual(s["plans"], [{"id": "a1", "created": "2026-11-01T00:00:00.000Z", "by": "button",
                                       "ids": [parent["id"]]}])
        self.assertEqual([parent.get("applying"), closed.get("applying")], ["a1", None])


if __name__ == "__main__":
    unittest.main()
