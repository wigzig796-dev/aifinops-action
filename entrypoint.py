import asyncio
import json
import os
import sys
from pathlib import Path
from typing import List, Optional, Tuple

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


async def evaluate_with_cloud(
    client: httpx.AsyncClient,
    cloud_url: str,
    api_key: str,
    repo: str,
    pr_number: int,
    head_sha: str,
    findings: List[Finding],
) -> Optional[Tuple[str, bool]]:
    """소스코드 원문은 절대 보내지 않고 메타데이터만 Cloud로 전송합니다."""
    metadata_payload = {
        "repo": repo,
        "pr_number": pr_number,
        "head_sha": head_sha,
        "findings": [
            {
                "file_path": f.file_path,
                "line": f.line,
                "severity": f.severity,
                "rule": f.rule,
                "model": f.model or "unknown",
            }
            for f in findings
        ],
    }

    try:
        resp = await client.post(
            f"{cloud_url.rstrip('/')}/v1/evaluate",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=metadata_payload,
            timeout=15.0,
        )
        resp.raise_for_status()
        data = resp.json()
        return data["markdown_comment"], bool(data.get("should_block", False))
    except Exception as e:
        print(f"[AI FinOps] Cloud sync failed ({e}). Falling back to local mode.", file=sys.stderr)
        return None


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
        "💡 **Want exact monthly cost impact instead of static 1k/10k guesses?**  ",
        "Connect read-only OpenAI/Anthropic usage APIs + Slack 1-click budget override approvals for your team.  ",
        "👉 **[Join AI FinOps Cloud Early Access ($79/mo · 50% off for first 10 teams)](https://your-early-access-url.com?utm_source=pr_comment)**",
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
    api_key = os.getenv("AIFINOPS_API_KEY", "").strip()
    cloud_url = os.getenv("AIFINOPS_CLOUD_URL", "https://api.aifinops.dev")

    if not event_path or not Path(event_path).exists():
        print("[AI FinOps] Not running inside a GitHub Pull Request event. Exiting.")
        return

    event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    pr = event.get("pull_request")
    if not pr:
        print("[AI FinOps] No pull_request payload found. Exiting.")
        return

    pr_number = pr["number"]
    head_sha = pr["head"]["sha"]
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

        should_block = False
        comment_body = None

        if api_key:
            cloud_res = await evaluate_with_cloud(
                client, cloud_url, api_key, repo, pr_number, head_sha, all_findings
            )
            if cloud_res:
                comment_body, should_block = cloud_res

        if comment_body is None:
            comment_body = await format_comment(all_findings, pricing)
            has_critical = any(f.severity == "CRITICAL" for f in all_findings)
            should_block = has_critical and fail_on_critical

        await upsert_pr_comment(client, repo, pr_number, comment_body, headers)

    if should_block:
        print("[AI FinOps] CRITICAL AI cost risk detected. Failing workflow.")
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())