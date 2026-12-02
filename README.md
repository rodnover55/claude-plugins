# claude-plugins

A Claude Code plugin marketplace.

| Plugin | Description |
| :- | :- |
| [live-comments](plugins/live-comments) | Live discussion pages for a Claude Code session: a tree of questions answered in the same session, comments on HTML pages, and a VS Code-like review of git changes |

## Install

In a shell:

```bash
claude plugin marketplace add rodnover55/claude-plugins
claude plugin install live-comments@rodnover55
```

Or inside a Claude Code session:

```
/plugin marketplace add rodnover55/claude-plugins
/plugin install live-comments@rodnover55
```

To try a local checkout instead of GitHub, pass its path: `claude plugin marketplace add ./claude-plugins`.

## live-comments

Run `/live-comments:start`, optionally with the path to an HTML page to comment on, or ask Claude to start a discussion page. Claude starts the discussion server, or connects the session to the running one, and prints the link to the session page.

- **Session page** — a tree of questions, one question per topic. Ask a question there, and Claude answers it in the same session; replies appear without a page reload. Select text in a topic's discussion and press “Quote” to add it to the reply as a quote. Pasted text goes in as a quote too, and Ctrl+Z (Cmd+Z on macOS) right after pasting removes the quoting. Several questions in one message are split: Claude answers the first one in the topic itself, and the others become its subquestions. The same goes for questions that Claude's answer raises for you: Claude asks the first one in the topic itself, and the others become its subquestions. When no question waits for your reply, the next reply of Claude opens by itself.
- **Images** — paste a PNG, JPEG, GIF, WebP or SVG image, such as a screenshot, into any field of the pages: it is uploaded to the session and shown in the message, and Claude looks at it when it answers; an SVG Claude reads as its code. Claude shows local images in its replies the same way: screenshots, charts, pictures it made. The images are deleted together with the discussion by `/live-comments:stop`.
- **Decisions** — “Resolve” asks Claude to record the topic's decision as a plan item, and with text in the reply field to phrase the plan item from this text; “Close” closes a question without a decision. Each question is resolved or closed on its own, and its subquestions are resolved or closed separately. Resolve and Close exclude each other, and “Reopen” opens a resolved or closed question again. Until Claude records the decision, “Cancel Resolve” in place of “Resolve” cancels a press by mistake: the question stays open, and the typed decision returns to the reply field. “Apply resolved” hands Claude the plan of the branches where every question is resolved, applied or closed to carry out. The questions stay in the discussion with the badge “applying…”: as soon as Claude carries out an item, it marks its question “applied” and answers in it with what was done, or leaves it resolved with the reason if the item could not be carried out. A branch with an open question waits. Not to wait, choose “Resolve and apply” in the “▾” menu of “Resolve”: the decision of this question, with its resolved subquestions, is carried out right after Claude records it. “Apply each as soon as resolved” in the “▾” menu of “Apply resolved” does so for every decision; “Apply when all questions are resolved” applies the resolved ones by itself once no open questions are left.
- **Deleting** — the “Delete” button of an applied or closed question deletes it with its subquestions, when they are all applied or closed too; “Clean up” on the session page deletes all such applied and closed questions at once. An applied question is not reopened. While the discussion is connected, Claude changes nothing until you press “Apply resolved”: words in topics or in the chat confirm nothing, except a single request in the chat while no topics are open (see **Chat**) and a reply sent with “Reply and carry out now” from the “▾” menu of “Reply”: Claude carries it out right away and answers with the result in the topic, which stays open.
- **HTML pages** — Claude writes a script tag into a local HTML page (a report, a mockup); select a fragment in the browser to ask a question about it. To add a page later, run `/live-comments:embed` with the path to the HTML file or to its source — a template, a layout, a generator script or a Markdown document: Claude writes the tag into the source and into the page built from it, so a rebuild keeps it. The tag is tied to the session; remove it from a source before committing if it should not stay in the repository.
- **Changes page** — a VS Code-like review of the repository's git changes: stage or discard files, blocks and selected lines, and ask questions on lines.
- **Chat** — while the discussion is connected, questions and requests you write in the chat become topics on the page. When no topics are open, a message with a single question or request is answered or carried out right away in the chat; a message with several becomes topics.

Code blocks ```` ```mermaid ```` and ```` ```plantuml ```` (or ```` ```puml ````) in messages and decisions are shown as diagrams: Mermaid is drawn in the browser (loaded from the jsDelivr CDN), PlantUML by the local `plantuml` command, which must be installed for it. Code blocks with a language (```` ```python ````, ```` ```js ```` and other common languages) are highlighted by highlight.js, loaded from the jsDelivr CDN. A code block ```` ```diff ```` is shown as a diff with a switch between the “Side by side” and “Inline” views. The “Full screen” button of a code block, a diagram or an image shows it in a window over the whole page, where a diagram and an image are zoomed by the wheel and moved by dragging.

Press `?` on any discussion page for keyboard shortcuts. Run `/live-comments:stop`, or ask Claude to finish the discussion, to disconnect the session and close its discussion on the server: Claude lists the decisions and the open questions in the chat, and the server stops when no connected sessions are left. The “Stop discussion” button on the session page does the same from the browser; until `/live-comments:start` in the chat, the pages take no messages of the session.

When the Claude Code session ends (exit or `/clear`), the plugin's `SessionEnd` hook disconnects it from the discussion: the topics stay on the server, and the server stops when no connected sessions are left. `/live-comments:start` in a resumed session with the same id connects it again with the same topics.

Run `/live-comments:clear` to clean up the discussions left on the disk by sessions that were never stopped: Claude lists every session with the directory where it was started, its size and its last activity, the oldest first, chooses the ones without activity for more than a week, or by your filter such as `/live-comments:clear older than 3 days`, and deletes them with their images after you confirm.

### Status line

Run `/live-comments:statusline` to show the session's discussion in the Claude Code status line:

```
[2] http://127.0.0.1:8765/<session id> ⧉
```

The number is the count of open topics; Ctrl+click (Cmd+click on macOS) on ⧉ copies the link. Claude adds the line below your current status line, or makes it the status line if there is none, and installs the handler of `lc-copy:` links for the ⧉ icon: a `.desktop` file on Linux, an AppleScript applet on macOS. `/live-comments:statusline remove` undoes it. How it works, the requirements and the manual steps are in [the skill's instructions](plugins/live-comments/skills/statusline/SKILL.md).

### Status bar of the discussion pages

Every discussion page can have a status bar at the bottom: by default the model and effort, the context window and the 5-hour and 7-day rate limits with gauges and reset countdowns, the prompt cache, the cost, changed lines, the pull request and the repository.

To turn it on, run `/live-comments:statusbar`: Claude creates your bar file `~/.config/live-comments/statusbar.py` from [the plugin's default](plugins/live-comments/skills/statusbar/statusbar.py). For JavaScript run `/live-comments:statusbar js`: the file is `statusbar.js`, run with Node.

While a discussion page is open, the server keeps the bar current by itself, once a minute: it reads the session transcript and gets the rate limits with a small background `claude -p` request at most once in 5 minutes (about $0.003 at list price; `LIVE_COMMENTS_LIMITS_POLL=0` in the environment of the server turns it off). The transcript has no session cost, so the default bar has no cost, durations or pull request; to get them, send the data of your status line to the server (see [Data from outside](#data-from-outside)).

#### Changing the bar

The easiest way is to ask Claude, for example `/live-comments:statusbar add a disk usage gauge`, `/live-comments:statusbar remove the cache`, `/live-comments:statusbar make the context red from 70%`. Claude edits your file and checks it. `reset` returns the default bar, `remove` removes the bar, `python` and `js` switch the language.

To edit the file yourself: it is a plain program that reads a status line JSON of the session ([its fields](https://code.claude.com/docs/en/statusline#available-data); by default the server builds it from the session transcript, see [the protocol](plugins/live-comments/skills/statusbar/protocol.md)) on stdin and prints the bar. Each item of the bar is a function that returns `item(...)`, and `bar()` lists them from left to right:

```python
def bar(d):
    items = [model(d), context(d), *limits(d), cache(d), cost(d), lines(d), pull_request(d), place(d), age(d)]
    return {"items": [it for it in items if it]}
```

An item is made of standard blocks; the pages draw nothing else:

| Block | Example | Shows |
| :- | :- | :- |
| text | `{"text": "Load", "style": "strong"}` | Text |
| chip | `{"chip": "prod"}` | A short label in a rounded frame |
| meter | `{"meter": 73, "warn": 80, "bad": 95}` | A gauge of a percentage 0–100 with the number: green, yellow from `warn`, red from `bad` |
| dot | `{"dot": "good"}` | A colored dot |
| link | `{"link": "CI", "href": "https://…"}` | A link that opens in a new tab |
| countdown | `{"countdown": 1791488126, "prefix": "in "}` | The time left until a Unix time; the page recounts it |
| age | `{"age": true}` | How long ago the bar came |

`style` takes `good`, `warn`, `bad`, `accent`, `muted`, `strong` and `mono`, several separated by spaces. The full format is in [the protocol](plugins/live-comments/skills/statusbar/protocol.md).

#### Your own data

A text and a gauge with data the session does not have:

```python
def disk(d):
    """Home disk usage: a gauge, yellow from 80%, red from 95%."""
    u = shutil.disk_usage(os.path.expanduser("~"))
    return item({"text": "Disk"},
                {"meter": u.used / u.total * 100, "warn": 80, "bad": 95},
                {"text": f"{u.free / 1e9:.0f} GB free", "style": "muted"},
                title=f"Home disk: {u.used / 1e9:.0f} of {u.total / 1e9:.0f} GB used")
```

Add `disk(d)` to the list in `bar()` and `import shutil` at the top of the file.

- `item(*blocks, title=None, fill=False)` leaves out empty blocks, so an optional block is written as `condition and {...}`. A function with nothing to show returns `None`. With `fill=True` the item takes the free space of the line and is cut first.
- A gauge takes a percentage: convert your value, for example `spent / budget * 100`, and show the value itself in a text block next to it.
- The file has 1 second for everything. Keep slow data, such as a command or an HTTP request, in a cache file; this helper needs `import time` and `from pathlib import Path`:

  ```python
  def cached(path, ttl, fetch):
      """Returns fetch() and keeps it in the file path for ttl seconds."""
      p = Path(path).expanduser()
      try:
          if time.time() - p.stat().st_mtime < ttl:
              return json.loads(p.read_text())
      except (OSError, ValueError):
          pass
      value = fetch()
      p.parent.mkdir(parents=True, exist_ok=True)
      p.write_text(json.dumps(value))
      return value
  ```

- If the file fails or runs longer, the pages keep the previous bar, and the error goes to the server log `~/.local/share/live-comments/server.log`. Wrap a function that can fail in `try`/`except` and return `None` from it: then only its item disappears.
- While a page is open, the server runs your file once a minute, so your own data stay current while Claude is idle too, and a changed file shows within a minute.
- `statusbar.js` is built the same way, with the same functions.
- Check the file: `python3 <plugin directory>/skills/statusbar/check.py` prints the bar as text, or the errors. The plugin directory of an installed plugin is `~/.claude/plugins/cache/rodnover55/live-comments/<version>/`.

#### Data from outside

Data the server cannot read by itself — the cost, the durations and the pull request from the Claude Code status line, or values of your own programs — can be sent to the server: a JSON object of at most 64 KB at `POST http://127.0.0.1:8765/api/<session id>/statusline`. Your bar file gets the sent fields together with the data from the transcript.

- A sent field is added only where the server computes no such field: the model, the context, the cache, the changed lines, the rate limits and the other fields it builds from the transcript can't be changed by sending.
- Each send updates only the fields it contains; fields sent before stay, so several programs can send different fields.
- A sent field drops when its last send is more than 10 minutes older than the last change of the session transcript.

One line in your status line script sends the data of Claude Code, and the bar shows the cost:

```bash
printf '%s' "$input" | curl -s --max-time 0.3 -X POST -H 'Content-Type: application/json' --data-binary @- "http://127.0.0.1:8765/api/$(printf '%s' "$input" | jq -r .session_id)/statusline"
```

A field of your own is sent the same way, from any program, and drawn in your bar file with the standard blocks:

```bash
curl -s -X POST -H 'Content-Type: application/json' -d '{"my_metric": 5}' http://127.0.0.1:8765/api/<session id>/statusline
```

Your status line is outside the plugin: ask Claude to add the line to it if you want this.

How the bar works inside is in [docs/statusbar.md](plugins/live-comments/docs/statusbar.md).

### Fonts and theme of the discussion pages

Ask Claude in your own words, or run `/live-comments:config` with the request, for example `/live-comments:config change the monospace font to Terminus` or `/live-comments:config green accent, always dark`. The settings stay in your own files in `~/.config/live-comments/`, outside the plugin and any repository. Reload the open pages to see a change; ask to reset the fonts or the colors to return the defaults.

- **Fonts.** The pages use two fonts: the text font and the monospace font of code, the changes page, paths and the status bar values. A font can be installed in the system or embedded from a `.ttf`, `.otf`, `.woff` or `.woff2` file: Claude finds the font, copies its file to `~/.local/share/live-comments/fonts/` and records the choice in `~/.config/live-comments/fonts.json`; the server hands the file to the pages.
- **Theme.** The pages paint with a palette of named colors — background, cards, text, accent, the user's questions, added and removed lines and others — each with a value for the light and the dark scheme; by default the pages follow the scheme of the system. Claude records the colors you change, and the scheme if you want it fixed, in `~/.config/live-comments/theme.json`. The theme also colors the comment controls on the HTML pages with comments, not the pages themselves.

### Requirements

- Linux or macOS
- Python 3.8+ as `python3` in the standard `PATH` of the system (`getconf PATH`)
- git
- A browser on the same machine: the server listens on `http://127.0.0.1:8765`

Discussions are stored in `~/.local/share/live-comments/` (`$XDG_DATA_HOME/live-comments/` when `XDG_DATA_HOME` is set). When Claude Code auto memory is on, Claude also records decisions in the project's memory directory.
