"""Explicit opt-in structured model calls for external operator experiments."""
import json
import os
import urllib.request


def decide(observation, model, instructions, schema, effort="low"):
    payload = {"model": model, "store": False, "reasoning": {"effort": effort},
               "max_output_tokens": 4096, "instructions": instructions,
               "input": json.dumps(observation),
               "text": {"format": {"type": "json_schema", "name": "decision",
                                    "strict": True, "schema": schema}}}
    request = urllib.request.Request(
        "https://api.openai.com/v1/responses", json.dumps(payload).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]})
    with urllib.request.urlopen(request, timeout=60) as response:
        result = json.load(response)
    if result["status"] != "completed":
        raise ValueError("model response incomplete")
    texts = [part["text"] for item in result["output"] if item["type"] == "message"
             for part in item["content"] if part["type"] == "output_text"]
    if len(texts) != 1:
        raise ValueError("no unique decision from model")
    return json.loads(texts[0])
