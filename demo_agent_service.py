from openai import OpenAI
from tenacity import retry, wait_exponential
from langchain.agents import AgentExecutor

client = OpenAI()


# [오탐 방지 1] LLM 호출이 없는 일반 DB 함수 -> 무시됨
@retry
def fetch_pending_tickets(db):
    return db.query("SELECT id, content FROM tickets WHERE status = 'open'")


# [탐지 1 - CRITICAL] 상한선(stop) 없는 @retry + [탐지 2 - WARNING] max_tokens 누락
@retry(wait=wait_exponential(multiplier=1, min=2, max=10))
def classify_ticket(ticket_text: str):
    return client.chat.completions.create(
        model="gpt-4o",
        messages=[
            {"role": "system", "content": "Classify this support ticket."},
            {"role": "user", "content": ticket_text},
        ],
    )


# [탐지 3 - CRITICAL] for 루프 내부에서 직접 LLM API 호출
def batch_summarize_documents(documents: list[str]):
    summaries = []
    for doc in documents:
        res = client.chat.completions.create(
            model="gpt-4o",
            max_tokens=512,
            messages=[{"role": "user", "content": f"Summarize:\n{doc}"}],
        )
        summaries.append(res.choices[0].message.content)
    return summaries


# [오탐 방지 2] 인라인 ignore 주석 -> 무시됨
def translate_fixed_headers():
    headers = ["Title", "Summary", "Next Steps"]
    translated = []
    for h in headers:
        res = client.chat.completions.create(  # aifinops: ignore
            model="gpt-4o-mini",
            max_tokens=64,
            messages=[{"role": "user", "content": f"Translate to Korean: {h}"}],
        )
        translated.append(res.choices[0].message.content)
    return translated


# [탐지 4 - CRITICAL] AI 에이전트 반복 상한(max_iterations) 누락
def build_support_agent(agent, tools):
    return AgentExecutor(
        agent=agent,
        tools=tools,
        verbose=True,
    )
# trigger english screenshot
