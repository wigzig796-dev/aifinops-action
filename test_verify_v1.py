import openai

client = openai.OpenAI()

def run_batch(items):
    for item in items:
        client.chat.completions.create(
            model="gpt-4o",
            messages=[{"role": "user", "content": item}]
        )
