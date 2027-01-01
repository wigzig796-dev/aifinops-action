import openai
from tenacity import retry

@retry
def call_llm(items):
    for item in items:
        openai.chat.completions.create(
            model="gpt-4o",
            messages=[{"role": "user", "content": item}]
        )
