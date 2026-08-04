"""Headless check that everything wires up: no Tk, no model calls.

    python scripts/smoke_test.py

Verifies that the documents MCP server starts and exposes its tools, that the
Playwright MCP server can be reached when Chrome is connected, and that the
agent is constructed with the CV pinned into its instructions.
"""

from __future__ import annotations

import asyncio
import sys
from contextlib import AsyncExitStack
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agents import RunContextWrapper  # noqa: E402

from apply_assistant import agent_factory, browser_bridge, cv_store  # noqa: E402
from apply_assistant.agent_factory import BrowserPolicy  # noqa: E402
from apply_assistant.config import load_settings  # noqa: E402


def ok(label: str, detail: str = "") -> None:
    print(f"  [ok]   {label}" + (f" — {detail}" if detail else ""))


def warn(label: str, detail: str = "") -> None:
    print(f"  [warn] {label}" + (f" — {detail}" if detail else ""))


def fail(label: str, detail: str = "") -> None:
    print(f"  [FAIL] {label}" + (f" — {detail}" if detail else ""))


async def main() -> int:
    problems = 0
    settings = load_settings()

    print("\n1. Configuration")
    print(f"  project root : {settings.project_root}")
    print(f"  model        : {settings.model or 'SDK default'}")
    print(f"  browser mode : {settings.browser_mode} ({settings.cdp_endpoint})")
    if settings.openai_api_key:
        ok("OPENAI_API_KEY present")
    else:
        warn("OPENAI_API_KEY missing", "the UI will start but the model will not answer")

    print("\n2. CV")
    record = cv_store.load_or_ingest(settings)
    if record is None:
        sample = settings.project_root / "samples" / "sample_cv.md"
        if sample.exists():
            warn("no CV in cv/", "falling back to samples/sample_cv.md for this check")
            record = cv_store.ingest(settings, sample, copy_into_cv_dir=False)
        else:
            warn("no CV found", f"drop one into {settings.cv_dir}")
    if record:
        ok(f"CV loaded: {record.source_name}", f"{record.char_count:,} chars")
        print(f"         preview: {record.preview[:120]}...")

    print("\n3. Documents MCP server")
    policy = BrowserPolicy(allow_page_writes=False)
    async with AsyncExitStack() as stack:
        servers = []
        try:
            documents = agent_factory.build_documents_server(settings)
            await stack.enter_async_context(documents)
            tools = await documents.list_tools()
            ok(f"{len(tools)} tools", ", ".join(sorted(t.name for t in tools)))
            servers.append(documents)
        except Exception as exc:  # noqa: BLE001
            fail("documents server did not start", repr(exc))
            problems += 1

        print("\n4. Browser MCP server")
        browser = None
        if not browser_bridge.npx_available():
            warn("npx not found", "install Node 18+ for browser tools")
        elif not browser_bridge.is_cdp_available(settings) and settings.browser_mode == "cdp":
            warn(
                "no debuggable Chrome",
                "run scripts/launch_chrome.ps1, then re-run this check",
            )
        else:
            candidate, problem = agent_factory.build_browser_server(settings, policy)
            if candidate is None:
                warn("browser server unavailable", problem or "")
            else:
                try:
                    await stack.enter_async_context(candidate)
                    browser = candidate
                    servers.append(candidate)
                    ok("connected to Playwright MCP")
                    for tab in browser_bridge.list_tabs(settings):
                        print(f"         open tab: {tab}")
                except Exception as exc:  # noqa: BLE001
                    fail("browser server did not start", repr(exc))
                    problems += 1

        print("\n5. Agent")
        agent = None
        try:
            agent = agent_factory.build_agent(
                settings, record, servers, policy, browser_connected=browser is not None
            )
            instructions = agent.instructions or ""
            ok(f"agent built: {agent.name}", f"{len(agent.tools)} local tools, "
                                             f"{len(agent.mcp_servers)} MCP servers")
            if record and record.text[:200] in instructions:
                ok("CV text is pinned into the system prompt")
            elif record:
                fail("CV text missing from the system prompt")
                problems += 1
        except Exception as exc:  # noqa: BLE001
            fail("agent construction failed", repr(exc))
            problems += 1

        if browser is not None and agent is not None:
            print("\n6. Page-write guard")
            context: RunContextWrapper = RunContextWrapper(context=None)
            try:
                policy.allow_page_writes = False
                names = {t.name for t in await browser.list_tools(context, agent)}
                ok(f"{len(names)} browser tools visible while read-only")
                leaked = agent_factory.PAGE_WRITE_TOOLS & names
                if leaked:
                    fail("write tools leaked through the filter", ", ".join(sorted(leaked)))
                    problems += 1
                else:
                    ok("page-write tools hidden while read-only")

                policy.allow_page_writes = True
                unlocked = {t.name for t in await browser.list_tools(context, agent)}
                gained = sorted(unlocked - names)
                if gained:
                    ok("write tools appear once permitted", ", ".join(gained))
                else:
                    fail("toggling the switch did not expose any write tools")
                    problems += 1
            except Exception as exc:  # noqa: BLE001
                fail("tool filter check failed", repr(exc))
                problems += 1
            finally:
                policy.allow_page_writes = False

    print("\n" + ("All good.\n" if problems == 0 else f"{problems} problem(s) found.\n"))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
