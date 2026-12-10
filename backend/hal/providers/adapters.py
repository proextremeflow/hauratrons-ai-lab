"""Adapters for the supported providers, using each vendor's official REST API.

* OpenAI      - Responses API (``POST /v1/responses``), model list ``GET /v1/models``
* Anthropic   - Messages API (``POST /v1/messages``), model list ``GET /v1/models``
* Gemini      - ``POST /v1beta/models/{model}:generateContent``, ``GET /v1beta/models``
* Ollama      - ``POST /api/chat``, ``GET /api/tags`` (private network only)
* ComfyUI     - ``POST /prompt``, ``GET /history/{id}``, ``GET /view`` (private network only)

Codex and Claude Code are agent harnesses (CLIs), not HTTP APIs. In this
version their models are reachable through the OpenAI and Anthropic
adapters; running the CLIs themselves needs an egress-restricted agent
sandbox that is planned but not built (see docs/ROADMAP.md).
"""

from __future__ import annotations

import time
import uuid
from typing import Any
from urllib.parse import quote

from .base import Adapter, ChatRequest, ChatResult, ProviderError, Stopwatch, TestResult


class OpenAIAdapter(Adapter):
    kind = "openai"
    default_base_url = "https://api.openai.com/v1"

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._require_secret()}", "Content-Type": "application/json"}

    def test(self) -> TestResult:
        data = self._json(self._request("GET", f"{self.base_url}/models", headers=self._headers()))
        models = sorted(m.get("id", "") for m in data.get("data", []) if isinstance(m, dict))
        return TestResult(True, f"Authenticated. {len(models)} models visible to this key.", models)

    def chat(self, req: ChatRequest) -> ChatResult:
        body: dict[str, Any] = {
            "model": req.model,
            "instructions": req.system,
            "input": req.user,
            "max_output_tokens": req.max_output_tokens,
            "store": False,
        }
        if req.json_mode:
            body["text"] = {"format": {"type": "json_object"}}
        if req.temperature is not None:
            body["temperature"] = req.temperature
        sw = Stopwatch()
        data = self._json(self._request("POST", f"{self.base_url}/responses", headers=self._headers(), json=body))
        text = data.get("output_text") if isinstance(data.get("output_text"), str) else ""
        if not text:
            parts: list[str] = []
            for item in data.get("output", []) or []:
                if isinstance(item, dict) and item.get("type") == "message":
                    for c in item.get("content", []) or []:
                        if isinstance(c, dict) and c.get("type") == "output_text":
                            parts.append(str(c.get("text", "")))
            text = "".join(parts)
        usage = data.get("usage") or {}
        stop = ""
        if data.get("status") == "incomplete":
            stop = str((data.get("incomplete_details") or {}).get("reason", "incomplete"))
        return ChatResult(
            text=text,
            model=str(data.get("model", req.model)),
            input_tokens=int(usage.get("input_tokens", 0) or 0),
            output_tokens=int(usage.get("output_tokens", 0) or 0),
            latency_ms=sw.ms,
            response_id=str(data.get("id", "")),
            stop_reason=stop or str(data.get("status", "")),
        )


class AnthropicAdapter(Adapter):
    kind = "anthropic"
    default_base_url = "https://api.anthropic.com/v1"
    API_VERSION = "2023-06-01"

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self._require_secret(),
            "anthropic-version": self.API_VERSION,
            "content-type": "application/json",
        }

    def test(self) -> TestResult:
        data = self._json(self._request("GET", f"{self.base_url}/models?limit=100", headers=self._headers()))
        models = sorted(m.get("id", "") for m in data.get("data", []) if isinstance(m, dict))
        return TestResult(True, f"Authenticated. {len(models)} models visible to this key.", models)

    def chat(self, req: ChatRequest) -> ChatResult:
        system = req.system
        if req.json_mode:
            system += "\n\nReply with a single JSON object and nothing else."
        body: dict[str, Any] = {
            "model": req.model,
            "max_tokens": req.max_output_tokens,
            "system": system,
            "messages": [{"role": "user", "content": req.user}],
        }
        if req.temperature is not None:
            body["temperature"] = req.temperature
        sw = Stopwatch()
        data = self._json(self._request("POST", f"{self.base_url}/messages", headers=self._headers(), json=body))
        text = "".join(
            str(b.get("text", "")) for b in data.get("content", []) or [] if isinstance(b, dict) and b.get("type") == "text"
        )
        usage = data.get("usage") or {}
        return ChatResult(
            text=text,
            model=str(data.get("model", req.model)),
            input_tokens=int(usage.get("input_tokens", 0) or 0)
            + int(usage.get("cache_creation_input_tokens", 0) or 0)
            + int(usage.get("cache_read_input_tokens", 0) or 0),
            output_tokens=int(usage.get("output_tokens", 0) or 0),
            latency_ms=sw.ms,
            response_id=str(data.get("id", "")),
            stop_reason=str(data.get("stop_reason", "")),
        )


class GeminiAdapter(Adapter):
    kind = "gemini"
    default_base_url = "https://generativelanguage.googleapis.com/v1beta"

    def _headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self._require_secret(), "Content-Type": "application/json"}

    def test(self) -> TestResult:
        data = self._json(self._request("GET", f"{self.base_url}/models?pageSize=200", headers=self._headers()))
        models = sorted(
            str(m.get("name", "")).removeprefix("models/")
            for m in data.get("models", []) or []
            if isinstance(m, dict) and "generateContent" in (m.get("supportedGenerationMethods") or [])
        )
        return TestResult(True, f"Authenticated. {len(models)} text generation models visible.", models)

    def chat(self, req: ChatRequest) -> ChatResult:
        gen: dict[str, Any] = {"maxOutputTokens": req.max_output_tokens}
        if req.json_mode:
            gen["responseMimeType"] = "application/json"
        if req.temperature is not None:
            gen["temperature"] = req.temperature
        body = {
            "systemInstruction": {"parts": [{"text": req.system}]},
            "contents": [{"role": "user", "parts": [{"text": req.user}]}],
            "generationConfig": gen,
        }
        model = quote(req.model.removeprefix("models/"), safe="-._")
        sw = Stopwatch()
        data = self._json(
            self._request("POST", f"{self.base_url}/models/{model}:generateContent", headers=self._headers(), json=body)
        )
        candidates = data.get("candidates") or []
        if not candidates:
            reason = (data.get("promptFeedback") or {}).get("blockReason", "no candidates returned")
            raise ProviderError(f"gemini: {reason}")
        first = candidates[0] or {}
        parts = ((first.get("content") or {}).get("parts")) or []
        text = "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict) and not p.get("thought"))
        usage = data.get("usageMetadata") or {}
        return ChatResult(
            text=text,
            model=str(data.get("modelVersion", req.model)),
            input_tokens=int(usage.get("promptTokenCount", 0) or 0),
            # Thinking tokens are billed as output tokens.
            output_tokens=int(usage.get("candidatesTokenCount", 0) or 0) + int(usage.get("thoughtsTokenCount", 0) or 0),
            latency_ms=sw.ms,
            response_id=str(data.get("responseId", "")),
            stop_reason=str(first.get("finishReason", "")),
        )


class OllamaAdapter(Adapter):
    kind = "ollama"
    default_base_url = ""  # must be a private address, e.g. http://100.x.y.z:11434
    needs_secret = False

    def _headers(self) -> dict[str, str]:
        # Optional bearer token when Ollama sits behind an authenticating proxy.
        return {"Authorization": f"Bearer {self.cfg.secret}"} if self.cfg.secret else {}

    def _check_url(self) -> None:
        if not self.base_url:
            raise ProviderError("ollama: base URL is not configured")

    def test(self) -> TestResult:
        self._check_url()
        data = self._json(self._request("GET", f"{self.base_url}/api/tags", headers=self._headers()))
        models = sorted(m.get("name", "") for m in data.get("models", []) or [] if isinstance(m, dict))
        return TestResult(True, f"Reachable. {len(models)} local models installed.", models)

    def chat(self, req: ChatRequest) -> ChatResult:
        self._check_url()
        options: dict[str, Any] = {"num_predict": req.max_output_tokens}
        if req.temperature is not None:
            options["temperature"] = req.temperature
        body: dict[str, Any] = {
            "model": req.model,
            "stream": False,
            "messages": [{"role": "system", "content": req.system}, {"role": "user", "content": req.user}],
            "options": options,
        }
        if req.json_mode:
            body["format"] = "json"
        sw = Stopwatch()
        data = self._json(self._request("POST", f"{self.base_url}/api/chat", headers=self._headers(), json=body))
        return ChatResult(
            text=str((data.get("message") or {}).get("content", "")),
            model=str(data.get("model", req.model)),
            input_tokens=int(data.get("prompt_eval_count", 0) or 0),
            output_tokens=int(data.get("eval_count", 0) or 0),
            latency_ms=sw.ms,
            stop_reason=str(data.get("done_reason", "")),
        )


class ComfyUIAdapter(Adapter):
    """Image generation through a ComfyUI instance reachable over the private network.

    The provider settings hold ``workflow`` (an API-format workflow JSON exported
    from ComfyUI with "Save (API format)"). Every string value equal to
    ``{{prompt}}`` is replaced with the asset prompt, and ``{{seed}}`` with a seed.
    """

    kind = "comfyui"
    default_base_url = ""
    needs_secret = False
    supports_chat = False

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.cfg.secret}"} if self.cfg.secret else {}

    def test(self) -> TestResult:
        if not self.base_url:
            raise ProviderError("comfyui: base URL is not configured")
        data = self._json(self._request("GET", f"{self.base_url}/system_stats", headers=self._headers()))
        devices = [d.get("name", "?") for d in data.get("devices", []) or [] if isinstance(d, dict)]
        version = (data.get("system") or {}).get("comfyui_version", "unknown")
        has_workflow = isinstance(self.cfg.settings.get("workflow"), dict)
        msg = f"Reachable. ComfyUI {version}; devices: {', '.join(devices) or 'none reported'}."
        if not has_workflow:
            msg += " No workflow template stored yet, so asset generation will be skipped."
        return TestResult(True, msg, [])

    @staticmethod
    def _fill(node: Any, prompt: str, seed: int) -> Any:
        if isinstance(node, dict):
            return {k: ComfyUIAdapter._fill(v, prompt, seed) for k, v in node.items()}
        if isinstance(node, list):
            return [ComfyUIAdapter._fill(v, prompt, seed) for v in node]
        if node == "{{prompt}}":
            return prompt
        if node == "{{seed}}":
            return seed
        return node

    def generate_images(self, prompt: str, *, timeout_s: int = 600, poll_s: float = 2.0) -> list[tuple[str, bytes]]:
        workflow = self.cfg.settings.get("workflow")
        if not isinstance(workflow, dict):
            raise ProviderError("comfyui: no workflow template configured")
        seed = uuid.uuid4().int % 2**31
        graph = self._fill(workflow, prompt, seed)
        client_id = uuid.uuid4().hex
        data = self._json(
            self._request("POST", f"{self.base_url}/prompt", headers=self._headers(), json={"prompt": graph, "client_id": client_id})
        )
        prompt_id = data.get("prompt_id")
        if not prompt_id:
            raise ProviderError(f"comfyui: prompt rejected: {data.get('error') or data.get('node_errors')}")
        deadline = time.monotonic() + timeout_s
        outputs: dict[str, Any] = {}
        while time.monotonic() < deadline:
            hist = self._json(self._request("GET", f"{self.base_url}/history/{quote(str(prompt_id))}", headers=self._headers()))
            entry = hist.get(str(prompt_id))
            if entry:
                status = (entry.get("status") or {}).get("status_str")
                if status == "error":
                    raise ProviderError("comfyui: workflow execution failed")
                outputs = entry.get("outputs") or {}
                if outputs:
                    break
            time.sleep(poll_s)
        else:
            raise ProviderError("comfyui: timed out waiting for images", transient=True)
        images: list[tuple[str, bytes]] = []
        for node_out in outputs.values():
            for img in (node_out or {}).get("images", []) or []:
                params = {"filename": img.get("filename", ""), "subfolder": img.get("subfolder", ""), "type": img.get("type", "output")}
                resp = self._request("GET", f"{self.base_url}/view", headers=self._headers(), params=params)
                images.append((str(img.get("filename", "image.png")), resp.content))
        if not images:
            raise ProviderError("comfyui: workflow finished without image outputs")
        return images


ADAPTERS: dict[str, type[Adapter]] = {
    a.kind: a for a in (OpenAIAdapter, AnthropicAdapter, GeminiAdapter, OllamaAdapter, ComfyUIAdapter)
}

PROVIDER_KINDS = {
    "openai": {"label": "OpenAI API", "needs_secret": True, "private_only": False, "chat": True},
    "anthropic": {"label": "Anthropic API", "needs_secret": True, "private_only": False, "chat": True},
    "gemini": {"label": "Google Gemini API", "needs_secret": True, "private_only": False, "chat": True},
    "ollama": {"label": "Ollama (private network)", "needs_secret": False, "private_only": True, "chat": True},
    "comfyui": {"label": "ComfyUI (private network)", "needs_secret": False, "private_only": True, "chat": False},
    "github": {"label": "GitHub (Actions and repositories)", "needs_secret": True, "private_only": False, "chat": False},
}
