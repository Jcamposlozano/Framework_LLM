"""Anthropic Messages adapter with native JSON-schema output for Claude."""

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

ADAPTER_ID = "anthropic-messages"
API_URL = "https://api.anthropic.com/v1/messages"
# These constraints are checked by the application after decoding.
LOCAL_SCHEMA_CONSTRAINTS = {"format", "minimum", "maximum", "minLength", "maxLength", "pattern"}


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


def validate_model_id(model_id: str) -> None:
    if not re.fullmatch(r"claude-[a-z0-9][a-z0-9.-]*", model_id):
        raise ValueError("Use the exact Claude model ID from the Anthropic API")


def anthropic_transport(key: str) -> Callable[[dict[str, Any], float], dict[str, Any]]:
    if not key:
        raise ValueError("ANTHROPIC_API_KEY is required")
    opener = build_opener(_NoRedirects())

    def send(payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        request = Request(
            API_URL,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with opener.open(request, timeout=timeout) as response:
                result = json.load(response)
        except HTTPError as error:
            raise ProviderFailure("unavailable", errors=(f"http_{error.code}",)) from None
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


def _anthropic_schema(schema: Any) -> Any:
    if isinstance(schema, list):
        return [_anthropic_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    result: dict[str, Any] = {}
    for key, value in schema.items():
        if key in LOCAL_SCHEMA_CONSTRAINTS:
            continue
        if key in {"properties", "$defs"}:
            result[key] = {name: _anthropic_schema(node) for name, node in value.items()}
        elif key == "const":
            result["enum"] = [value]
        else:
            result[key] = _anthropic_schema(value)
    return result


class ClaudeModel:
    def __init__(
        self, model_id: str, send: Callable[[dict[str, Any], float], dict[str, Any]]
    ) -> None:
        validate_model_id(model_id)
        self._identity = ModelIdentity(engine="claude", model_id=model_id)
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
        parameters = request.parameters
        self.capabilities.validate_parameters(parameters)
        if (
            request.response_schema is None
            or parameters.response_format != ResponseFormat.STRUCTURED
            or parameters.max_output_tokens is None
        ):
            raise ProviderFailure("invalid_response")
        payload: dict[str, Any] = {
            "model": self.identity.model_id,
            "system": request.instructions,
            "messages": [{"role": "user", "content": request.content}],
            "max_tokens": parameters.max_output_tokens,
            "output_config": {
                "format": {
                    "type": "json_schema",
                    "schema": _anthropic_schema(request.response_schema),
                }
            },
        }
        if parameters.temperature is not None:
            payload["temperature"] = parameters.temperature
        result = self._send(payload, request.timeout_seconds)
        stop_reason = result.get("stop_reason")
        if stop_reason in ("refusal", "max_tokens"):
            raise ProviderFailure(
                "invalid_response",
                errors=(stop_reason,),
                elapsed_seconds=perf_counter() - started,
            )
        try:
            if stop_reason != "end_turn":
                raise ValueError
            text = "".join(block["text"] for block in result["content"] if block["type"] == "text")
            if not isinstance(json.loads(text), dict):
                raise ValueError
            raw_usage = result.get("usage")
            usage = (
                TokenUsage(
                    input_tokens=sum(
                        raw_usage.get(field, 0)
                        for field in (
                            "input_tokens",
                            "cache_creation_input_tokens",
                            "cache_read_input_tokens",
                        )
                    ),
                    output_tokens=raw_usage.get("output_tokens"),
                )
                if raw_usage
                else None
            )
            return ModelResponse(
                execution_id=request.execution_id,
                request_id=request.request_id,
                provider_request_id=result.get("id"),
                model=ModelIdentity(engine=self.identity.engine, model_id=result["model"]),
                effective_parameters=parameters,
                capabilities_used=self.capabilities.used_by(parameters),
                text=text,
                structured_json=text,
                usage=usage,
                elapsed_seconds=perf_counter() - started,
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            raise ProviderFailure(
                "invalid_response", elapsed_seconds=perf_counter() - started
            ) from None
