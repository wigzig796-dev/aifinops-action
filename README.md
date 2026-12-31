# AI FinOps Gate

A GitHub Action that checks pull requests for LLM code that can run up your bill.  
Catch LLM calls inside `for`/`while` loops, unbounded `@retry` decorators, and missing agent `max_iterations` **before they merge**. Analysis runs inside your GitHub Runner.

![AI FinOps Gate PR Comment Demo](assets/pr-comment-demo.png)

## 30-Second Setup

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
          github-token: ${{ secrets.GITHUB_TOKEN }}
          fail-on-critical: "false" # Set to "true" to block merges on CRITICAL risks
```

## What It Catches

| Rule | Severity | Description |
| :--- | :--- | :--- |
| `LLM_CALL_IN_LOOP` | CRITICAL | Direct LLM SDK or custom wrapper call inside `for` / `async for` / `while` loops |
| `UNBOUNDED_RETRY` | CRITICAL | `@retry` / `@on_exception` on LLM functions without `stop` / `max_tries` |
| `MISSING_AGENT_MAX_ITERATIONS` | CRITICAL | `AgentExecutor`, `Agent`, `ConversableAgent`, `Runner` missing loop caps |
| `MISSING_MAX_TOKENS` | WARNING | Direct SDK call missing `max_tokens` / `max_completion_tokens` / `max_output_tokens` |

## Silencing False Positives & Custom Wrappers

- **Inline ignore:** Add `# aifinops: ignore` (or `# aifinops: ignore[LLM_CALL_IN_LOOP]`) on the line or line above.
- **Custom wrappers:** Add `.aifinops.yml` at your repo root:

```yaml
custom_llm_functions:
  - ask_gpt
  - call_claude
```

## Planned

The Action is free and open source (MIT). Multi-repo and Slack support is planned, not built yet. If you'd use it, [leave your email here](https://tally.so/r/Dq5bWj).

## Disclaimer

- **Best-Effort Static Analysis:** AI FinOps Gate uses static AST analysis to detect common LLM cost anti-patterns. It does not guarantee the detection of every possible cost risk, nor is it immune to false positives.
- **Estimates Only:** All cost projections are non-binding estimates based on public model pricing (sourced from LiteLLM, MIT Licensed) and static/historical assumptions.
- **No Liability:** Provided "as is" under the MIT License without warranty of any kind. Users remain solely responsible for code reviews and setting hard billing limits with their AI providers.