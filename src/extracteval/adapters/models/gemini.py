"""Google Gemini generateContent adapter for structured output."""

import json
import re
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
    ResponseFormat,
    TokenUsage,
)

ADAPTER_ID = "gemini-generate-content"
API_URL = "https://generativelanguage.googleapis.com/v1beta/models/"
UNSUPPORTED_SCHEMA_CONSTRAINTS = {"minLength", "maxLength", "pattern"}


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


def validate_model_id(model_id: str) -> None:
    if not re.fullmatch(r"gemini-[a-z0-9][a-z0-9.-]*", model_id):
        raise ValueError("Use the Gemini model ID without the models/ prefix")


def gemini_transport(key: str) -> Callable[[str, dict[str, Any], float], dict[str, Any]]:
    if not key:
        raise ValueError("GEMINI_API_KEY is required")
    opener = build_opener(_NoRedirects())

    def send(model_id: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        validate_model_id(model_id)
        request = Request(
            f"{API_URL}{model_id}:generateContent",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"x-goog-api-key": key, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with opener.open(request, timeout=timeout) as response:
                result = json.load(response)
        except HTTPError as error:
            status = f"http_{error.code}"
            raise ProviderFailure("unavailable", errors=(status,)) from None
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


def _gemini_schema(schema: Any) -> Any:
    """Adapt the JSON schema subset while leaving local contract validation intact."""
    if isinstance(schema, list):
        return [_gemini_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    if "$ref" in schema:
        return {"$ref": schema["$ref"]}
    result: dict[str, Any] = {}
    for key, value in schema.items():
        if key in UNSUPPORTED_SCHEMA_CONSTRAINTS:
            continue
        if key in {"properties", "$defs"}:
            result[key] = {name: _gemini_schema(node) for name, node in value.items()}
        elif key == "const":
            result["enum"] = [value]
        else:
            result[key] = _gemini_schema(value)
    return result


class GeminiModel:
    def __init__(
        self, model_id: str, send: Callable[[str, dict[str, Any], float], dict[str, Any]]
    ) -> None:
        validate_model_id(model_id)
        self._identity = ModelIdentity(engine="gemini", model_id=model_id)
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
        if request.response_schema is None or request.parameters.response_format != (
            ResponseFormat.STRUCTURED
        ):
            raise ProviderFailure("invalid_response")
        generation: dict[str, Any] = {
            "responseMimeType": "application/json",
            "responseJsonSchema": _gemini_schema(request.response_schema),
        }
        if request.parameters.max_output_tokens is not None:
            generation["maxOutputTokens"] = request.parameters.max_output_tokens
        if request.parameters.temperature is not None:
            generation["temperature"] = request.parameters.temperature
        payload = {
            "systemInstruction": {"parts": [{"text": request.instructions}]},
            "contents": [{"role": "user", "parts": [{"text": request.content}]}],
            "generationConfig": generation,
        }
        result = self._send(self.identity.model_id, payload, request.timeout_seconds)
        try:
            candidate = result["candidates"][0]
            if candidate["finishReason"] != "STOP":
                raise ValueError
            text = "".join(
                part["text"]
                for part in candidate["content"]["parts"]
                if "text" in part and not part.get("thought")
            )
            if not isinstance(json.loads(text), dict):
                raise ValueError
            raw_usage = result.get("usageMetadata")
            usage = (
                TokenUsage(
                    input_tokens=raw_usage.get("promptTokenCount"),
                    output_tokens=raw_usage.get("candidatesTokenCount"),
                    reasoning_tokens=raw_usage.get("thoughtsTokenCount"),
                )
                if raw_usage
                else None
            )
            return ModelResponse(
                execution_id=request.execution_id,
                request_id=request.request_id,
                provider_request_id=_response_id(result.get("responseId")),
                model=ModelIdentity(engine="gemini", model_id=result["modelVersion"]),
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


def _response_id(value: Any) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,118}", value):
        return "gemini:" + value
    return None
