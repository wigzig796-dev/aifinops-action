import hashlib
import json
import os
import time
from collections import defaultdict
from fastapi import FastAPI, Request, Response
import httpx

app = FastAPI()

UPSTREAM_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com").rstrip("/")
SESSION_CAP_USD = float(os.getenv("SESSION_CAP_USD", "5.00"))
MAX_SAME_PROMPT = int(os.getenv("MAX_SAME_PROMPT", "4"))
LOG_FILE = os.getenv("SHADOW_LOG_FILE", "shadow_logs.jsonl")

run_spend = defaultdict(float)
run_prompt_counts = defaultdict(lambda: defaultdict(int))

PRICE_PER_1M = {
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
}


def estimate_cost(model: str, usage: dict) -> float:
    in_p, out_p = PRICE_PER_1M.get(model, (2.50, 10.00))
    inp = usage.get("prompt_tokens", 0) / 1_000_000
    out = usage.get("completion_tokens", 0) / 1_000_000
    return round(inp * in_p + out * out_p, 6)


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def shadow_proxy(path: str, request: Request):
    body = await request.body()
    headers = dict(request.headers)
    headers.pop("host", None)

    agent_id = headers.get("x-aifinops-agent-id", "unknown")
    tenant_id = headers.get("x-aifinops-tenant-id", "unattributed")
    run_id = headers.get("x-aifinops-run-id", "no-run")
    policy_sha = headers.get("x-aifinops-policy-sha", "none")

    prompt_hash = hashlib.sha256(body).hexdigest()[:12]
    run_prompt_counts[run_id][prompt_hash] += 1
    repeat_cnt = run_prompt_counts[run_id][prompt_hash]

    start = time.time()
    clean_path = path.lstrip("/")
    async with httpx.AsyncClient(timeout=120.0) as client:
        upstream_resp = await client.request(
            method=request.method,
            url=f"{UPSTREAM_URL}/{clean_path}",
            content=body,
            headers=headers,
        )

    cost = 0.0
    model = "unknown"
    try:
        payload = upstream_resp.json()
        model = payload.get("model", "unknown")
        cost = estimate_cost(model, payload.get("usage", {}))
    except Exception:
        pass

    run_spend[run_id] += cost
    would_flag = (
        run_spend[run_id] > SESSION_CAP_USD or repeat_cnt > MAX_SAME_PROMPT
    )

    log_entry = {
        "ts": int(time.time()),
        "latency_ms": int((time.time() - start) * 1000),
        "agent_id": agent_id,
        "tenant_id": tenant_id,
        "run_id": run_id,
        "policy_sha": policy_sha,
        "model": model,
        "cost_usd": cost,
        "run_total_usd": round(run_spend[run_id], 6),
        "repeat_cnt": repeat_cnt,
        "shadow_mode": True,
        "would_flag": would_flag,
    }
    line = json.dumps(log_entry)
    print(line, flush=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")

    return Response(
        content=upstream_resp.content,
        status_code=upstream_resp.status_code,
        media_type=upstream_resp.headers.get("content-type", "application/json"),
    )