# 🛡️ AI FinOps Gate

**Shift-left AI cost circuit breaker for GitHub Pull Requests.**  
Catch LLM calls inside `for`/`while` loops, unbounded `@retry` decorators, and missing agent `max_iterations` **before** they merge—100% locally inside your GitHub Runner.

![AI FinOps Gate PR Comment Example](assets/pr-comment-demo.png)

## ⚡ 30-Second Setup

Create `.github/workflows/aifinops.yml` in your repository:

```yaml
name: AI FinOps Gate

on:
  pull_request:
    types: [opened, synchronize, reopened]

permissions:
  contents: read
  pull-requests: write

jobs:
  cost-check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: wigzig796-dev/aifinops-action@v1
        with:
          github-token: \${{ secrets.GITHUB_TOKEN }}
          fail-on-critical: "false" # Set to "true" to block merges on CRITICAL risks
```

## 🔍 What It Catches

| Rule | Severity | Description |
| :--- | :---: | :--- |
| `LLM_CALL_IN_LOOP` | 🔴 CRITICAL | Direct LLM SDK or custom wrapper call inside `for` / `async for` / `while` loops |
| `UNBOUNDED_RETRY` | 🔴 CRITICAL | `@retry` / `@on_exception` on LLM functions without `stop` / `max_tries` |
| `MISSING_AGENT_MAX_ITERATIONS` | 🔴 CRITICAL | `AgentExecutor`, `Agent`, `ConversableAgent`, `Runner` missing loop caps |
| `MISSING_MAX_TOKENS` | 🟡 WARNING | Direct SDK call missing `max_tokens` / `max_completion_tokens` |

## 🛠️ Silencing False Positives & Custom Wrappers

* **Inline ignore:** Add `# aifinops: ignore` (or `# aifinops: ignore[LLM_CALL_IN_LOOP]`) on the line or line above.
* **Custom wrappers:** Add `.aifinops.yml` at your repo root:

```yaml
custom_llm_functions:
  - ask_gpt
  - call_claude
```

## ☁️ AI FinOps Cloud (Early Access)

The open-source GitHub Action is 100% free and runs locally forever.  
For teams managing production AI budgets across multiple repos, **AI FinOps Cloud** adds:

* **Real Production Traffic Calibration:** Read-only OpenAI/Anthropic Usage API sync — see exact expected monthly bill delta, not static guesses.
* **Slack 1-Click Budget Overrides:** Block risky PRs automatically, let CTOs/Tech Leads unlock merges from Slack with full audit logs.
* **Zero Source Code Egress:** Even in Cloud mode, AST analysis runs locally in your GitHub Runner; only anonymized metadata is sent.

👉 **[Reserve Early Access ($79/mo · 50% off for first 10 teams)](https://your-early-access-url.com?utm_source=readme)**

## ⚠️ Disclaimer

* **Best-Effort Static Analysis:** AI FinOps Gate uses static AST analysis to detect common LLM cost anti-patterns. It does not guarantee the detection of every possible cost risk, nor is it immune to false positives.
* **Estimates Only:** All cost projections are non-binding estimates based on public model pricing (sourced from [LiteLLM](https://github.com/BerriAI/litellm), MIT Licensed) and static/historical assumptions.
* **No Liability:** Provided **"as is"** under the MIT License without warranty of any kind. Users remain solely responsible for code reviews and setting hard billing limits with their AI providers.