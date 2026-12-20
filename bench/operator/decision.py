"""Explicit opt-in structured model calls for external operator experiments."""
import json
import os
import re
import sys
import urllib.request


def _receipt(result, model, effort):
    """Keep only model identity and numeric usage, even on incomplete replies."""
    def name(value):
        if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._:/-]{1,160}", value):
            return value
        return None

    def count(*keys):
        value = result.get("usage")
        for key in keys:
            value = value.get(key) if isinstance(value, dict) else None
        return value if type(value) is int and value >= 0 else None

    return dict(requested_model=name(model), resolved_model=name(result.get("model")),
                effort=name(effort), status=name(result.get("status")), usage=dict(
                    input_tokens=count("input_tokens"),
                    output_tokens=count("output_tokens"),
                    total_tokens=count("total_tokens"),
                    cached_tokens=count("input_tokens_details", "cached_tokens"),
                    reasoning_tokens=count("output_tokens_details", "reasoning_tokens")))


def _log_receipt(receipt):
    print(json.dumps({"model_receipt": receipt}, sort_keys=True), file=sys.stderr, flush=True)


def decide(observation, model, instructions, schema, effort="low", *, report=_log_receipt):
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
    if not isinstance(result, dict):
        raise ValueError("invalid model response")
    report(_receipt(result, model, effort))
    if result.get("status") != "completed":
        raise ValueError("model response incomplete")
    texts = [part["text"] for item in result["output"] if item["type"] == "message"
             for part in item["content"] if part["type"] == "output_text"]
    if len(texts) != 1:
        raise ValueError("no unique decision from model")
    return json.loads(texts[0])
