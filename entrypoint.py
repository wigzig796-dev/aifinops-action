import asyncio
import json
import os
import sys
from pathlib import Path
from typing import List

import httpx

from analyzer import Finding, analyze_python_code
from pricing import PricingEngine

GITHUB_API_BASE = "https://api.github.com"
COMMENT_MARKER = "<!-- aifinops-gate-comment -->"


async def get_changed_py_files(
    client: httpx.AsyncClient,
    repo: str,
    pr_number: int,
    headers: dict,
) -> List[str]:
    url = f"{GITHUB_API_BASE}/repos/{repo}/pulls/{pr_number}/files"
    resp = await client.get(url, headers=headers, params={"per_page": 100})
    resp.raise_for_status()
    return [
        f["filename"]
        for f in resp.json()
        if f["filename"].endswith(".py") and f.get("status") != "removed"
    ]


async def format_comment(findings: List[Finding], pricing: PricingEngine) -> str:
    if not findings:
        return (
            f"{COMMENT_MARKER}\n"
            "### ✅ AI FinOps Gate: Passed\n"
            "No LLM cost anti-patterns (loops, unbounded retries, or missing agent guardrails) detected in changed Python files."
        )

    await pricing.load()

    crit_count = sum(1 for f in findings if f.severity == "CRITICAL")
    warn_count = sum(1 for f in findings if f.severity == "WARNING")

    lines = [
        COMMENT_MARKER,
        f"### 🚨 AI FinOps Gate Alert — `{crit_count} CRITICAL` · `{warn_count} WARNING`",
        "",
        "| Severity | File & Line | Rule | Model | Est. Cost (1k / 10k / 100k) | Details |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]

    for f in findings:
        badge = "🔴 CRITICAL" if f.severity == "CRITICAL" else "🟡 WARNING"
        est = pricing.estimate_scale_costs(f.model, f.rule)
        lines.append(
            f"| {badge} | `{f.file_path}:{f.line}` | `{f.rule}` | `{f.model or 'unknown'}` | {est} | {f.message} |"
        )

    lines.extend([
        "",
        "> **100% Local Execution:** Zero source code left your GitHub Runner. Static estimates use LiteLLM live pricing (1,000 in / 500 out tokens; 10x multiplier for loops). Use `# aifinops: ignore` to silence intentional calls.",
        "",
        "---",
        "Multi-repo and Slack support is planned. [Leave your email](https://tally.so/r/Dq5bWj) if you'd use it.",
    ])

    return "\n".join(lines)


async def upsert_pr_comment(
    client: httpx.AsyncClient,
    repo: str,
    pr_number: int,
    body: str,
    headers: dict,
) -> None:
    comments_url = f"{GITHUB_API_BASE}/repos/{repo}/issues/{pr_number}/comments"
    resp = await client.get(comments_url, headers=headers, params={"per_page": 100})
    resp.raise_for_status()

    existing_id = None
    for c in resp.json():
        if COMMENT_MARKER in (c.get("body") or ""):
            existing_id = c["id"]
            break

    if existing_id:
        patch_url = f"{GITHUB_API_BASE}/repos/{repo}/issues/comments/{existing_id}"
        await client.patch(patch_url, headers=headers, json={"body": body})
    else:
        await client.post(comments_url, headers=headers, json={"body": body})


async def main() -> None:
    token = os.getenv("GITHUB_TOKEN", "")
    event_path = os.getenv("GITHUB_EVENT_PATH", "")
    repo = os.getenv("GITHUB_REPOSITORY", "")
    fail_on_critical = os.getenv("FAIL_ON_CRITICAL", "false").lower() == "true"
    if not event_path or not Path(event_path).exists():
        print("[AI FinOps] Not running inside a GitHub Pull Request event. Exiting.")
        return

    event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    pr = event.get("pull_request")
    if not pr:
        print("[AI FinOps] No pull_request payload found. Exiting.")
        return

    pr_number = pr["number"]
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
    }

    pricing = PricingEngine()
    all_findings: List[Finding] = []

    async with httpx.AsyncClient(timeout=15.0) as client:
        py_files = await get_changed_py_files(client, repo, pr_number, headers)

        for file_path in py_files:
            path = Path(file_path)
            if path.exists():
                source_code = path.read_text(encoding="utf-8", errors="ignore")
                all_findings.extend(analyze_python_code(file_path, source_code))

        comment_body = await format_comment(all_findings, pricing)
        has_critical = any(f.severity == "CRITICAL" for f in all_findings)
        should_block = has_critical and fail_on_critical

        await upsert_pr_comment(client, repo, pr_number, comment_body, headers)

    if should_block:
        print("[AI FinOps] CRITICAL AI cost risk detected. Failing workflow.")
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())