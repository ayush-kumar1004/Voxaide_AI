import os
from typing import List, Dict, Any, Optional
from app.providers.gemini_http import ProviderError, invoke, output_parts
from app.providers.base import LLMProvider, LLMResponse, ToolCallRequest

FLASH_LITE = "gemini-3.1-flash-lite"


class GeminiProvider(LLMProvider):
    """
    Google Gemini implementation of LLMProvider with automatic rate-limit cascade.
    Defaults to models/gemini-2.5-flash with fallback to gemini-3.1-flash-lite.
    """

    def __init__(self, model_name: Optional[str] = None, api_key: Optional[str] = None):
        self.model_name = model_name or os.getenv("GEMINI_MODEL") or "models/gemini-2.5-flash"
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY")

    def generate(
        self,
        prompt: str,
        system_instruction: str = "",
        tools: Optional[List[Dict[str, Any]]] = None,
        history: Optional[List[Dict[str, str]]] = None,
        temperature: float = 0.3,
        *,
        low_latency: bool = False,
    ) -> LLMResponse:
        contents = [{"role": "user" if t.get("role") == "user" else "model",
                     "parts": [{"text": t.get("content", "")}]} for t in history or []]
        contents.append({"role": "user", "parts": [{"text": prompt}]})
        payload = {"contents": contents, "generationConfig": {"temperature": temperature}}
        if system_instruction:
            payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}
        if tools:
            payload["tools"] = [{"functionDeclarations": tools}]
        configured_model = self.model_name.removeprefix("models/")
        primary, fallback = ((FLASH_LITE, configured_model) if low_latency else (configured_model, FLASH_LITE))
        if low_latency:
            payload["generationConfig"]["thinkingConfig"] = {"thinkingLevel": "MINIMAL"}
        try:
            result = invoke(self.api_key, primary, "generateContent", payload)
        except ProviderError as exc:
            if exc.status not in (404, 429, 503) or primary == fallback:
                raise
            payload["generationConfig"] = {"temperature": temperature}
            if low_latency and fallback in ("gemini-2.5-flash", "gemini-2.5-flash-lite"):
                payload["generationConfig"]["thinkingConfig"] = {"thinkingBudget": 0}
            result = invoke(self.api_key, fallback, "generateContent", payload)
        parts = output_parts(result)
        calls = [ToolCallRequest(name=fc["name"], arguments=fc.get("args", {}))
                 for part in parts if (fc := part.get("functionCall"))]
        text = "".join(part.get("text", "") for part in parts).strip()
        if not text and not calls:
            raise ProviderError("empty")
        return LLMResponse(content=text, tool_calls=calls, finish_reason="stop")
