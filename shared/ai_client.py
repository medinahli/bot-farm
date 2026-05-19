import os
import json
import hashlib
import anthropic
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / "config" / ".env")

client = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))
CACHE_DIR = Path(__file__).parent.parent / "cache"
CACHE_DIR.mkdir(exist_ok=True)

def ask_ai(prompt, system="You are a helpful assistant.", use_cache=True, max_tokens=1024):
    cache_key = hashlib.md5(f"{system}{prompt}".encode()).hexdigest()
    cache_file = CACHE_DIR / f"{cache_key}.json"

    if use_cache and cache_file.exists():
        return json.loads(cache_file.read_text())["response"]

    message = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": prompt}]
    )

    response = message.content[0].text

    if use_cache:
        cache_file.write_text(json.dumps({"response": response}))

    return response
