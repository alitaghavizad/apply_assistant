# Apply Assistant

A desktop job-application copilot built on the **OpenAI Agents SDK** and **MCP**.

It opens a chat window, keeps your CV in the agent's context for the whole session, reads the
job application page open in your Chrome, and does one of two things on request:

| Button | What it does |
| --- | --- |
| ① **Give me the answers** | Reads the open application form, lists every question it asks, and drafts answers grounded in your CV. |
| ② **Generate CV & cover letter** | Reads the job posting and writes a tailored CV and cover letter, saved as `.md` and `.docx` in `output/`. |

You can also just type. The mode you last picked stays active, and the conversation carries
over between modes.

There are two ways to run it:

* **Docker** — one command, nothing else to install. The container brings its own browser and
  serves the chat window at `http://localhost:8099`.
* **Natively** — a desktop window that drives the Chrome already on your machine.

---

## Quick start with Docker

```bash
copy .env.example .env
```

Put your `OPENAI_API_KEY` in `.env`, drop your CV into `cv/` (or upload it later from the chat
window), then:

```bash
docker compose up --build
```

Open **http://localhost:8099**. You get the chat on the left and the container's browser on the
right — navigate to the job posting in that panel exactly as you would in your own browser, then
press ① or ②.

The first build takes a while (it downloads Node, Chromium and the Python deps, ~2 GB image).
After that, `docker compose up` starts in seconds.

**Log in once.** The browser panel is a real Chromium with a persistent profile in a named
volume, so signing in to LinkedIn / Workday / a company portal sticks across restarts.

```bash
docker compose down          # stop
docker compose down -v       # stop and forget the browser logins too
docker compose logs -f app   # follow the app's output
```

### What's in the container

`supervisord` runs six things: `Xvfb` (virtual display), `fluxbox` (window manager), `chromium`
(with the DevTools port open), `x11vnc`, `websockify`+`noVNC` (that's the panel you see), and the
app itself. Everything logs to `docker compose logs`.

Ports are published on `127.0.0.1` only — the VNC bridge has no password, so the container must
not be reachable from your network. Processes run as a non-root user; Chromium still needs
`--no-sandbox` because its setuid sandbox does not work in an unprivileged container, which
makes the container itself the security boundary. Don't point it at pages you wouldn't open
in a throwaway browser.

### Why the container has its own browser

A container cannot drive the Chrome on your desktop. Chrome binds its debugging port to
loopback, and current builds reject DevTools requests whose `Host` header isn't `localhost` —
so `host.docker.internal` gets a 404 even with the port exposed. Rather than ask you to weaken
Chrome's settings, the image ships its own browser and shows it to you in the page. If you want
the assistant on your *own* Chrome with your own logins, run it natively instead.

---

## How it is put together

```
chat window     ──commands──▶  AssistantRuntime (asyncio, background thread)
(Tk or web)                           │
    ▲                                 │
    └──────events (stream deltas,─────┘
              tool calls, status)          │
                                           ▼
                                    Agent (OpenAI Agents SDK)
                                           │
                    ┌──────────────────────┼──────────────────────┐
                    ▼                      ▼                      ▼
             local tools           MCP: documents          MCP: browser
        (tab list, permission     (our FastMCP stdio     (@playwright/mcp over
         check, open folder)       server — CV access,    CDP to your Chrome —
                                   docx/markdown output,  snapshot, click, type)
                                   application log)
```

* **`mcp_servers/documents_server.py`** — a FastMCP stdio server we own. It exposes
  `get_cv_text`, `search_cv`, `save_document`, `save_docx`, `save_answer_sheet`,
  `read_document`, `list_documents`, `log_application`, `list_applications`. All writes are
  confined to `output/`.
* **Playwright MCP** — launched via `npx @playwright/mcp`, attached to your Chrome over the
  DevTools protocol, giving the agent `browser_snapshot`, `browser_tabs`, `browser_click`,
  `browser_type`, `browser_fill_form` and friends (21 tools).
* **CV in context** — the CV is extracted once at startup and pinned into the agent's system
  prompt, so it is available on every turn without a tool call. `search_cv` exists for exact
  lookups ("does the CV actually mention Kubernetes?").
* **Chat memory** — `SQLiteSession` in `data/chat_history.db`, one session per app launch.

---

The runtime is UI-agnostic: it takes a callback for events and accepts commands from any thread.
The Tk window and the web server are two thin front ends over the same `AssistantRuntime`.

---

## Running natively (no Docker)

### 1. Requirements

* Python 3.10+ (tested on 3.13)
* Node.js 18+ — `npx` must be on PATH, for the Playwright MCP server
* Google Chrome
* An OpenAI API key

### 2. Install

```bash
pip install -r requirements.txt
```

### 3. Configure

```bash
copy .env.example .env
```

Then edit `.env` and set `OPENAI_API_KEY`. Everything else has a working default.

### 4. Add your CV

Drop a `.pdf`, `.docx`, `.txt` or `.md` CV into `cv/`. The app picks the most recently modified
one at startup. If the folder is empty it asks you to pick a file, and copies it into `cv/`.

Scanned image-only PDFs have no extractable text — export a text PDF or a `.docx`.

### 5. Run

```bash
python run.py
```

That opens the native desktop window. To get the browser-based UI instead (same features, no
Docker), set `APPLY_UI=web` and open `http://localhost:8099`.

---

## Connecting Chrome (native runs only)

The agent reads **the tab that is open in the Chrome it is attached to**. There are two ways to
attach, set with `APPLY_BROWSER_MODE` in `.env`.

### `cdp` (default)

Chrome only opens its debugging port for the instance that owns its profile directory, so the
launcher starts Chrome against a dedicated profile at `data/chrome-profile`:

```bash
powershell -ExecutionPolicy Bypass -File scripts/launch_chrome.ps1
```

or just press **Connect Chrome** in the app's toolbar, which does the same thing.

Sign in to LinkedIn / Workday / the company portal once in that window — the profile persists,
so from then on it behaves like your normal browser. Open the job page there and the assistant
can read it.

To use your *everyday* profile instead, close every Chrome window first, then:

```bash
powershell -ExecutionPolicy Bypass -File scripts/launch_chrome.ps1 -UseDefaultProfile
```

### `extension`

Install the [Playwright MCP Chrome extension](https://github.com/microsoft/playwright-mcp#browser-extension),
set `APPLY_BROWSER_MODE=extension` in `.env`, and restart. This attaches to your normal running
Chrome with nothing to relaunch.

There is no debugging port and no dedicated profile in this mode, so **Connect Chrome** has
nothing to launch — it just explains the bridge. The assistant reads tabs through Playwright's
`browser_tabs` / `browser_snapshot` tools. If it cannot see your page, open the extension in
Chrome and make sure it is connected to the tab you want read.

---

## Safety rails

Job applications are consequential, so the assistant is deliberately constrained:

* **Read-only by default.** The page-editing tools (`browser_click`, `browser_type`,
  `browser_fill_form`, `browser_press_key`, `browser_select_option`, `browser_file_upload`,
  `browser_evaluate`, …) are hidden from the model entirely until you tick **"Let assistant
  type into the page"**. This is an MCP tool filter, not a prompt instruction — the model
  cannot call what it cannot see.
* **It never presses Submit.** Even with typing enabled, it fills the form and hands it back to
  you to review and submit.
* **It asks before typing.** It shows you what it will put in which field and waits for a yes.
* **It does not invent experience.** Every claim has to trace to your CV or to something you
  said in the chat. Where a posting asks something your CV does not answer (salary, notice
  period, visa status), it asks you instead of guessing.
* **No credentials.** It will not enter passwords, ID numbers or payment details.

---

## Checking your setup

```bash
python scripts/smoke_test.py
```

This boots both MCP servers without calling the model and reports what connected:

```
3. Documents MCP server
  [ok]   9 tools — get_cv_text, list_applications, list_documents, ...
4. Browser MCP server
  [ok]   connected to Playwright MCP
         open tab: Senior QA Engineer — https://boards.greenhouse.io/...
5. Agent
  [ok]   agent built: Apply Assistant — 3 local tools, 2 MCP servers
  [ok]   CV text is pinned into the system prompt
6. Page-write guard
  [ok]   page-write tools hidden while read-only
  [ok]   write tools appear once permitted — browser_click, browser_type, ...
```

---

## Layout

```
Dockerfile                    the whole stack in one image
docker-compose.yml            ports, volumes, env
docker/
  entrypoint.sh               fixes mount ownership, then starts supervisor
  supervisord.conf            Xvfb, fluxbox, chromium, x11vnc, noVNC, app
  start-chrome.sh             waits for the display, launches chromium with CDP
run.py                        native launcher
.env.example                  configuration template
cv/                           your CV goes here
output/                       generated CVs, cover letters, answer sheets
data/                         CV cache, chat history, Chrome profile
samples/sample_cv.md          a fake CV for trying things out
mcp_servers/
  documents_server.py         our MCP server (CV + document generation)
scripts/
  launch_chrome.ps1           starts a debuggable Chrome (native runs)
  smoke_test.py               headless wiring check
src/apply_assistant/
  __main__.py                 entry point, picks the UI
  config.py                   paths, env, Chrome discovery, container detection
  cv_store.py                 PDF/DOCX/TXT extraction + caching
  prompts.py                  system prompt, mode guidance, kickoff messages
  browser_bridge.py           CDP probing, Chrome launch, Playwright MCP command
  agent_factory.py            MCP servers, local tools, agent construction
  session_runtime.py          asyncio engine + streaming bridge to the UI
  ui/chat_window.py           the desktop (Tk) chat window
  web/server.py               FastAPI + WebSocket front end
  web/static/                 the web chat window (no CDN, no build step)
```

---

## Configuration reference

| Variable | Default | Meaning |
| --- | --- | --- |
| `OPENAI_API_KEY` | — | Required. |
| `APPLY_MODEL` | SDK default | e.g. `gpt-5.4`, `gpt-4.1`. |
| `APPLY_DISABLE_TRACING` | `0` | `1` disables Agents SDK trace upload. |
| `APPLY_UI` | `web` in Docker, else `desktop` | Which chat window to open. |
| `APPLY_WEB_PORT` | `8099` | Chat window port. Published 1:1 by Compose. |
| `APPLY_NOVNC_PORT` | `6099` | Browser panel port. Published 1:1 by Compose. |
| `APPLY_START_URL` | Google | Page the container's browser opens on. |
| `SCREEN_GEOMETRY` | `1600x1000x24` | Virtual screen for the container's browser. |
| `APPLY_BROWSER_MODE` | `cdp` | Native only: `cdp` or `extension`. |
| `APPLY_CDP_PORT` | `9222` | DevTools port. |
| `APPLY_CHROME_PATH` | auto-detected | Full path to `chrome.exe`. |
| `APPLY_CHROME_PROFILE_DIR` | `data/chrome-profile` | Profile used by the launcher. |
| `APPLY_PLAYWRIGHT_MCP_PACKAGE` | `@playwright/mcp@latest` | Pin a version if you want. |

---

## Troubleshooting

**"No debuggable Chrome"** — press **Connect Chrome**, or run `scripts/launch_chrome.ps1`. If it
reports that the port never opened, another Chrome instance already owns that profile directory;
close all Chrome windows and retry.

**Note on `localhost` vs `127.0.0.1`** — current Chrome builds reject DevTools requests whose
`Host` header is a bare IP and return `404`. The app always uses `http://localhost:<port>`, and
bypasses any configured HTTP proxy for loopback requests. If you change the endpoint by hand,
keep `localhost`.

**"npx not found"** — install Node.js 18+ and restart the app. Without it the documents tools
still work; only the browser tools are missing.

**The assistant cannot see my tab** — it sees the Chrome it is attached to, not every Chrome on
the machine. Open the job page in the window that `Connect Chrome` launched. Ask it to
"list my open tabs" to confirm what it can see.

**"No text could be extracted"** — the PDF is a scan. Export a text-based PDF or `.docx`.

**Docker: port already in use** — set `APPLY_WEB_PORT` / `APPLY_NOVNC_PORT` in `.env` and run
`docker compose up` again. They are published 1:1, so the page builds the right panel URL.

**Docker: the browser panel is grey or won't connect** — press *Reconnect* above the panel.
If it stays blank, `docker compose logs` and look for the `chrome`, `x11vnc` or `novnc`
programs. A tab that dies with `Out of memory` usually means `shm_size` was lowered.

**Docker: "no CV" even though the file is in `cv/`** — the bind mount only picks up what was
there when the container started for that path; add the file and click **Reload CV** in the
toolbar, or upload it with **Load CV**.
