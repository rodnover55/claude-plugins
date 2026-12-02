# Release changes

What the plugin versions being released change against their previous versions. Before every release the file is written anew for the versions being released.

## live-comments 1.13.0

### Applying resolved questions

- **The questions stay** — “Apply resolved” and auto-apply no longer remove the finished branches from the discussion. The resolved questions of the plan stay in the tree and in the “Plan of accepted decisions” block with the badge “applying…”, and pressing “Apply resolved” again hands only the resolved questions that are not in a plan yet.
- **The “applied” state** — as soon as Claude carries out an item of the plan, it marks its question “applied” with `cm.py applied` and answers in the question with what was done: what changed and where, with links to the files, and what was checked. The answer counts as a new reply. An item that could not be carried out is marked with `--failed`: the question stays resolved with Claude's answer on why, leaves the plan and goes to the next “Apply resolved”.
- **“Resolve and apply”** — the item in the menu of the “▾” arrow next to “Resolve”: Claude records the decision, and it goes to Claude for execution at once, without waiting for “Apply resolved” and the other questions, together with the resolved subquestions of the question that are not in a plan yet, except those under an open subquestion. While the request waits, the question has the badge “awaiting decision to apply”.
- **“Apply each as soon as resolved”** — a mode of auto-apply in the menu of “Apply resolved”, with the badge “applies each right away”: every decision Claude records is applied at once, as by “Resolve and apply”, and the resolved questions without a plan go when it is turned on. Like “Apply when all questions are resolved”, it stays until cancelled, carries over to the session's next discussion and becomes the auto-apply of new sessions.
- **Plan items under a closed question** — the decision of a subquestion of a closed question stands in the plan for Claude as a subitem of the decision above the closed question, as on the session page, not as an item of the top level.
- **Reopening** — an applied question is not reopened. A resolved question of a plan being carried out can be reopened: it leaves the plan, and Claude stops carrying out its item and says what of it was already done.

### Cancelling Resolve

- **“Cancel Resolve”** — after “Resolve” is pressed, the button stands in its place until Claude records the decision and cancels a press by mistake right away: the question stays open as before the press, and the typed decision leaves the discussion and returns to the reply field. The second click of a double click on “Resolve” does not press it. If Claude is already recording the decision, `cm.py resolve` answers that the user cancelled Resolve, and Claude records nothing and remembers nothing.

### Deleting questions

- **“Delete”** — the button on the page of an applied or closed question and in its row of the tree deletes the question with its subquestions, when they are all applied or closed too.
- **“Clean up (N)”** — the button in the header of the session page deletes at once every applied or closed question whose subquestions are all applied or closed too, together with them, also a closed subquestion of an open question.

### Upgrading

- The server version is 41, and `/live-comments:start` restarts a server left running by the previous version. Reload the open discussion pages.
- A plan of “Apply resolved” that waited for Claude in a discussion of the previous version returns its questions to the discussion as resolved questions of the plan.
