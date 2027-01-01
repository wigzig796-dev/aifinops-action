from openai import OpenAI
from tenacity import retry, wait_exponential
from langchain.agents import AgentExecutor

client = OpenAI()

@retry
def fetch_pending_tickets(db):
    return db.query("SELECT id, content FROM tickets WHERE status = 'open'")

@retry(wait=wait_exponential(multiplier=1, min=2, max=10))
def classify_ticket(ticket_text: str):
    return client.chat.completions.create(
        model="gpt-4o",
        messages=[{"role": "user", "content": ticket_text}],
    )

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

def build_support_agent(agent, tools):
    return AgentExecutor(agent=agent, tools=tools, verbose=True)