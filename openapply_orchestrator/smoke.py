"""Read-only Phase 0 smoke test.

It starts the real OpenApply MCP server against a temporary copy of
~/.openapply-test/profile.json, lists tools, and calls only read-only tools.
It never syncs, fills, or submits anything, and never touches the production
profile.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
from pathlib import Path
import shutil
import sys
import tempfile

from .candidate_profile import DEFAULT_CANDIDATE
from .field_policy import FieldAction, classify_field
from .market_policy import Market, all_policies, detect_market
from .mcp_client import OpenApplyMcpClient, McpError
from .salary import check_floor, parse_salary


DEFAULT_OPENAPPLY_ROOT = Path("/Users/kunhu/Projects/openapply")
DEFAULT_MCP = DEFAULT_OPENAPPLY_ROOT / "dist" / "mcp.js"
DEFAULT_TEST_HOME = Path.home() / ".openapply-test"


def _print_header(title: str) -> None:
    print()
    print(title)
    print("-" * len(title))


def _json(value: object) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False, default=str)


def _market_demo() -> None:
    _print_header("Market policy")
    for policy in all_policies():
        print(
            f"{policy.market.value}: {policy.country_name} | {policy.currency} "
            f"{policy.target_salary:,}/{policy.salary_period} "
            f"(annual {policy.annual_target:,}) | auth={policy.work_authorization_answer} "
            f"| sponsorship={policy.sponsorship_answer} | page={policy.page_size}"
        )

    print()
    for location in (
        "Singapore",
        "Hong Kong SAR",
        "Kowloon, Hong Kong",
        "New York, NY, USA",
        "Remote - APAC",
        "Remote (US)",
    ):
        print(f"detect_market({location!r}) -> {detect_market(location)}")


def _salary_demo() -> None:
    _print_header("Salary normalization")
    cases = (
        ("S$8,500 per month", "SGD", "month"),
        ("HK$45,000/month", "HKD", "month"),
        ("USD 8,000 per month", "USD", "month"),
        ("SGD 102,000 - 120,000 per annum", "SGD", "year"),
        ("HK$540,000 per annum", "HKD", "year"),
        ("$8,000 per month", "SGD", "month"),
        ("$120,000 - $150,000", "USD", "year"),
    )
    for text, currency, period in cases:
        salary = parse_salary(text, default_currency=currency, default_period=period)
        if salary is None:
            print(f"{text!r} -> unparsed")
            continue
        print(
            f"{text!r} -> {salary.currency} {salary.min_amount:,.0f}-{salary.max_amount:,.0f} "
            f"per {salary.period} | annual {salary.annual_min:,.0f}-{salary.annual_max:,.0f} "
            f"| inferred={salary.currency_inferred}"
        )

    print()
    for policy in all_policies():
        salary = parse_salary(policy.salary_answer, default_currency=policy.currency, default_period=policy.salary_period)
        if salary is None:
            raise AssertionError(f"could not parse policy salary {policy.salary_answer!r}")
        floor = check_floor(salary, policy)
        print(f"{policy.market.value} target check: {floor.passes} | {floor.reason}")


def _field_demo() -> None:
    _print_header("Form field policy")
    print(
        f"candidate: location={DEFAULT_CANDIDATE.current_location!r} "
        f"notice={DEFAULT_CANDIDATE.notice_period!r}"
    )
    cases = (
        (Market.SG, "Are you authorized to work in Singapore?"),
        (Market.SG, "Do you require a work pass?"),
        (Market.SG, "Expected salary"),
        (Market.SG, "Notice period"),
        (Market.SG, "Where are you currently based?"),
        (Market.SG, "Country of residence"),
        (Market.HK, "Are you currently based in Singapore?"),
        (Market.HK, "Do you have the right to work in Hong Kong?"),
        (Market.HK, "Will you require sponsorship?"),
        (Market.HK, "Current visa status"),
        (Market.US, "Are you legally authorized to work in the United States?"),
        (Market.US, "Will you now or in the future require sponsorship?"),
        (Market.US, "Are you authorized to work in the US without sponsorship?"),
        (Market.US, "First name"),
        (Market.US, "Nationality"),
        (Market.US, "Home address"),
    )
    for market, label in cases:
        decision = classify_field(label, market)
        print(
            f"{market.value} | {label!r} -> {decision.action.value} "
            f"[{decision.category}] value={decision.value!r}"
        )


async def _mcp_smoke(args: argparse.Namespace) -> None:
    mcp_path = Path(args.mcp).expanduser().resolve()
    if not mcp_path.exists():
        raise FileNotFoundError(f"OpenApply MCP server not found: {mcp_path}")

    source_home = Path(args.test_home).expanduser().resolve()
    source_profile = source_home / "profile.json"
    if not source_profile.exists():
        raise FileNotFoundError(
            f"Test profile not found: {source_profile}. "
            "Set OPENAPPLY_TEST_HOME or pass --test-home."
        )

    with tempfile.TemporaryDirectory(prefix="openapply-phase0-") as tmp:
        home = Path(tmp)
        shutil.copy2(source_profile, home / "profile.json")

        # Do not copy the DB, packs, screenshots, or browser profile. A fresh
        # DB makes the smoke test deterministic and keeps the test profile
        # untouched.
        env = os.environ.copy()
        env.update(
            {
                "OPENAPPLY_HOME": str(home),
                "OPENAPPLY_AUTOSYNC": "0",
                "OPENAPPLY_HEADLESS": "1",
                "OPENAPPLY_TEX": "off",
            }
        )

        client = OpenApplyMcpClient(
            [args.node, str(mcp_path)],
            env=env,
            cwd=str(Path(args.openapply_root).expanduser().resolve()),
        )

        _print_header("MCP smoke test")
        print(f"node: {args.node}")
        print(f"server: {mcp_path}")
        print(f"temporary OPENAPPLY_HOME: {home}")
        print("mode: read-only; no sync, fill, or submit")

        try:
            await client.start()
            init = await client.initialize()
            print()
            print(f"protocol: {init.get('protocolVersion')}")
            print(f"serverInfo: {_json(init.get('serverInfo'))}")
            print(f"instructions: {len(init.get('instructions') or '')} chars")

            tools = await client.list_tools()
            names = [tool.get("name") for tool in tools]
            required = {
                "get_started",
                "get_profile",
                "search_jobs",
                "list_matches",
                "inspect_application",
                "fill_application",
                "submit_application",
            }
            missing = required.difference(names)
            if missing:
                raise AssertionError(f"missing MCP tools: {sorted(missing)}")
            print(f"tools: {len(names)}")
            print("tool names: " + ", ".join(names))

            started = await client.call_tool("get_started", timeout=args.timeout)
            if started.is_error:
                raise McpError(None, started.text)
            started_data = started.json()
            print()
            print("get_started:")
            print(_json({
                "profile": started_data.get("profile"),
                "index": started_data.get("index"),
                "next": started_data.get("next"),
            }))

            profile = await client.call_tool("get_profile", timeout=args.timeout)
            if profile.is_error:
                raise McpError(None, profile.text)
            profile_data = profile.json()
            # Print only status, not the profile contents.
            print()
            print("get_profile status:")
            print(_json(profile_data.get("status")))

            stats = await client.call_tool("index_stats", timeout=args.timeout)
            if stats.is_error:
                raise McpError(None, stats.text)
            stats_data = stats.json()
            print()
            print("index_stats:")
            print(_json(stats_data))

            search = await client.call_tool(
                "search_jobs",
                {"query": "engineer", "limit": 3},
                timeout=args.timeout,
            )
            if search.is_error:
                raise McpError(None, search.text)
            search_data = search.json()
            print()
            print("search_jobs:")
            print(_json({"total": search_data.get("total"), "jobs": search_data.get("jobs")}))
            if search_data.get("total") != 0:
                raise AssertionError("fresh test index should have 0 jobs; did the smoke test sync?")

            _market_demo()
            _salary_demo()
            _field_demo()

            print()
            print("PASS: MCP handshake, tool listing, and read-only calls succeeded.")
        except Exception:
            if client.stderr_tail:
                print()
                print("MCP stderr tail:")
                print(client.stderr_tail)
            raise
        finally:
            await client.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 0 read-only smoke test for OpenApply MCP")
    parser.add_argument("--mcp", default=os.environ.get("OPENAPPLY_MCP", str(DEFAULT_MCP)))
    parser.add_argument("--node", default=os.environ.get("OPENAPPLY_NODE", "node"))
    parser.add_argument("--openapply-root", default=os.environ.get("OPENAPPLY_ROOT", str(DEFAULT_OPENAPPLY_ROOT)))
    parser.add_argument("--test-home", default=os.environ.get("OPENAPPLY_TEST_HOME", str(DEFAULT_TEST_HOME)))
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )

    try:
        asyncio.run(_mcp_smoke(args))
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
