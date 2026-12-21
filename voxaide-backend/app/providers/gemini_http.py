"""Shared bounded transport. Provider errors never include prompts, keys or URLs."""
import re
import requests


class ProviderError(RuntimeError):
    def __init__(self, status):
        self.status = status
        super().__init__(f"Gemini request failed ({status})")


def invoke(key, model, operation, payload):
    model = model.removeprefix("models/")
    if not key or not re.fullmatch(r"[A-Za-z0-9._-]+", model):
        raise ProviderError("configuration")
    try:
        response = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:{operation}",
            headers={"x-goog-api-key": key}, json=payload, timeout=(5, 30), allow_redirects=False)
        if response.status_code != 200:
            raise ProviderError(response.status_code)
        return response.json()
    except (requests.RequestException, ValueError):
        raise ProviderError("transport") from None


def output_parts(result):
    candidates = result.get("candidates", [])
    if not candidates or candidates[0].get("finishReason") != "STOP":
        raise ProviderError("incomplete")
    return [p for p in candidates[0].get("content", {}).get("parts", []) if not p.get("thought")]
