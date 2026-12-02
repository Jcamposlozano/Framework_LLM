"""DeepSeek Chat Completions with JSON mode and local contract validation."""

import json
from collections.abc import Callable
from time import perf_counter
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from extracteval.core.exceptions import ProviderFailure
from extracteval.core.models import (
    ModelCapabilities,
    ModelIdentity,
    ModelRequest,
    ModelResponse,
    TokenUsage,
)

ADAPTER_ID = "deepseek-chat-completions"
API_URL = "https://api.deepseek.com/chat/completions"


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


def deepseek_transport(key: str) -> Callable[[dict[str, Any], float], dict[str, Any]]:
    if not key:
        raise ValueError("DEEPSEEK_API_KEY is required")
    opener = build_opener(_NoRedirects())

    def send(payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        request = Request(
            API_URL,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with opener.open(request, timeout=timeout) as response:
                result = json.load(response)
        except HTTPError as error:
            if error.code == 429:
                raise ProviderFailure("unavailable", errors=("rate_limit",)) from None
            if error.code >= 500:
                raise ProviderFailure("unavailable", errors=("server_error",)) from None
            raise ProviderFailure("unavailable") from None
        except TimeoutError:
            raise ProviderFailure("timeout") from None
        except URLError as error:
            code = "timeout" if isinstance(error.reason, TimeoutError) else "unavailable"
            raise ProviderFailure(code) from None
        except (ValueError, UnicodeError):
            raise ProviderFailure("invalid_response") from None
        if not isinstance(result, dict):
            raise ProviderFailure("invalid_response")
        return result

    return send


class DeepSeekChatModel:
    def __init__(
        self, model_id: str, send: Callable[[dict[str, Any], float], dict[str, Any]]
    ) -> None:
        self._identity = ModelIdentity(engine="deepseek", model_id=model_id)
        self._send = send
        self._capabilities = ModelCapabilities(
            temperature=True, max_output_tokens=True, structured_output=True
        )

    @property
    def identity(self) -> ModelIdentity:
        return self._identity

    @property
    def capabilities(self) -> ModelCapabilities:
        return self._capabilities

    def generate(self, request: ModelRequest) -> ModelResponse:
        started = perf_counter()
        self.capabilities.validate_parameters(request.parameters)
        if request.response_schema is None or request.parameters.response_format != "structured":
            raise ProviderFailure("invalid_response")
        schema = json.dumps(request.response_schema, ensure_ascii=False, separators=(",", ":"))
        payload: dict[str, Any] = {
            "model": self.identity.model_id,
            "messages": [
                {
                    "role": "system",
                    "content": request.instructions
                    + "\nDevuelve únicamente un objeto JSON conforme a este esquema JSON:\n"
                    + schema,
                },
                {"role": "user", "content": request.content},
            ],
            "response_format": {"type": "json_object"},
            "stream": False,
        }
        if request.parameters.max_output_tokens is not None:
            payload["max_tokens"] = request.parameters.max_output_tokens
        if request.parameters.temperature is not None:
            payload["temperature"] = request.parameters.temperature
        result = self._send(payload, request.timeout_seconds)
        try:
            choice = result["choices"][0]
            text = choice["message"]["content"]
            if choice["finish_reason"] != "stop" or not isinstance(json.loads(text), dict):
                raise ValueError
            raw_usage = result.get("usage")
            usage = (
                TokenUsage(
                    input_tokens=raw_usage.get("prompt_tokens"),
                    output_tokens=raw_usage.get("completion_tokens"),
                    reasoning_tokens=(raw_usage.get("completion_tokens_details") or {}).get(
                        "reasoning_tokens"
                    ),
                )
                if raw_usage
                else None
            )
            return ModelResponse(
                execution_id=request.execution_id,
                request_id=request.request_id,
                provider_request_id=result.get("id"),
                model=ModelIdentity(engine="deepseek", model_id=result["model"]),
                effective_parameters=request.parameters,
                capabilities_used=self.capabilities.used_by(request.parameters),
                text=text,
                structured_json=text,
                usage=usage,
                elapsed_seconds=perf_counter() - started,
            )
        except (IndexError, KeyError, TypeError, ValueError, AttributeError):
            raise ProviderFailure(
                "invalid_response", elapsed_seconds=perf_counter() - started
            ) from None
