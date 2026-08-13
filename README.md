# Apply Assistant

An agentic job-application copilot built with the **OpenAI Agents SDK**, **MCP**, **Playwright**, **FastAPI**, and **Docker**.

Apply Assistant reads the job page you have open, keeps your CV grounded in the agent context, drafts application answers, and generates tailored CVs and cover letters. It is designed around explicit user control: browser writes are opt-in, credentials are excluded, and the assistant never submits applications on the user's behalf.

## Why this project matters

This project demonstrates production-oriented agent engineering rather than a simple chat wrapper:

- OpenAI Agents SDK orchestration
- MCP integration for browser and document tools
- Playwright-based browser automation via CDP or Chrome extension
- Tool-level safety controls instead of prompt-only restrictions
- Persistent chat sessions with SQLite
- Desktop and browser UIs over the same runtime
- Dockerized Chromium + noVNC environment for reproducible execution
- CV-grounded generation to reduce unsupported claims

## Architecture

```text
Desktop / Web UI
       |
       v
AssistantRuntime
       |
       v
OpenAI Agent
   |         |
   v         v
Documents   Browser
MCP Server  MCP / Playwright
```

The runtime is UI-agnostic and communicates through streamed events. The documents MCP server handles CV search and generated artifacts, while Playwright MCP provides controlled access to the active browser session.

## Core workflows

| Workflow | Result |
| --- | --- |
| Application answers | Reads the open form and drafts CV-grounded responses |
| CV tailoring | Generates a role-specific CV |
| Cover letter | Produces a tailored cover letter from the job description and CV |
| Browser assistance | Can fill approved fields after explicit user permission |

## Safety design

- Browser editing tools are hidden from the model until the user enables them.
- The assistant never presses **Submit**.
- It asks before typing into a page.
- Claims must be grounded in the CV or information explicitly provided in chat.
- Passwords, payment information, and other credentials are excluded from automation.

## Quick start with Docker

```bash
copy .env.example .env
docker compose up --build
```

Set `OPENAI_API_KEY` in `.env`, add a CV to `cv/`, then open:

```text
http://localhost:8099
```

The container includes Chromium, a virtual display, noVNC, the application runtime, and both MCP integrations.

## Run natively

Requirements:

- Python 3.10+
- Node.js 18+
- Google Chrome
- OpenAI API key

```bash
pip install -r requirements.txt
copy .env.example .env
python run.py
```

For browser integration, use either:

- `APPLY_BROWSER_MODE=cdp` for a debuggable Chrome profile
- `APPLY_BROWSER_MODE=extension` for the Playwright MCP Chrome extension

## Validation

```bash
python scripts/smoke_test.py
```

The smoke test verifies document MCP connectivity, browser MCP connectivity, agent construction, CV loading, and browser-write guard behavior without making a model call.

## Technology stack

**Agentic AI:** OpenAI Agents SDK, MCP  
**Browser automation:** Playwright MCP, Chrome DevTools Protocol  
**Backend:** Python, FastAPI, WebSocket, asyncio  
**Persistence:** SQLite  
**UI:** Tkinter + browser UI  
**Infrastructure:** Docker, Chromium, Xvfb, noVNC, supervisord

## Repository layout

```text
mcp_servers/             document MCP server
scripts/                 Chrome launcher and smoke tests
src/apply_assistant/     runtime, tools, prompts, browser bridge, UIs
docker/                  container process configuration
cv/                      local CV input
output/                  generated documents
data/                     sessions, cache, browser profile
```

## Design principle

The central design goal is to make an AI agent useful on a consequential workflow while keeping the user in control of every external action.
