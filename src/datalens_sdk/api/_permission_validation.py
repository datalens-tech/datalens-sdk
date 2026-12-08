from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

from pydantic import ValidationError

from datalens_sdk.errors import (
    DataLensAPIError,
    DataLensValidationError,
    translate_dto_validation_error,
    translate_invalid_response_error,
)
from datalens_sdk.http import JSONResponse

_T = TypeVar("_T")
_SAFE_VALIDATION_TYPES = frozenset(
    {
        "bool_type",
        "dict_type",
        "extra_forbidden",
        "float_type",
        "int_type",
        "list_type",
        "literal_error",
        "missing",
        "model_type",
        "none_required",
        "string_type",
        "too_long",
        "too_short",
    }
)


def _validation_reason(error: ValidationError) -> str:
    # Pydantic locations and messages can contain arbitrary map keys and input values.
    kinds = sorted({item["type"] for item in error.errors() if item["type"] in _SAFE_VALIDATION_TYPES})
    suffix = f": {', '.join(kinds)}" if kinds else ""
    return f"schema validation failed ({error.error_count()} issues{suffix})"


def build_permission_payload(operation: str, build: Callable[[], dict[str, object]]) -> dict[str, object]:
    try:
        return build()
    except ValidationError as exc:
        reason = _validation_reason(exc)
    except (ValueError, TypeError) as exc:
        raise DataLensValidationError(f"{operation}: {exc}") from exc
    raise DataLensValidationError(f"{operation}: {reason}")


def permission_response_error(
    operation: str,
    response: JSONResponse,
    reason: str,
    *,
    invalid_response: bool,
) -> DataLensAPIError:
    translate = translate_invalid_response_error if invalid_response else translate_dto_validation_error
    return translate(
        operation=operation,
        reason=reason,
        request_url=response.request_url,
        request_id=response.request_id,
        attempts=response.attempts,
        response_status_code=response.response_status_code,
    )


def parse_permission_response(
    operation: str,
    response: JSONResponse,
    convert: Callable[[object], _T],
    *,
    invalid_response: bool = False,
) -> _T:
    try:
        return convert(response.payload)
    except ValidationError as exc:
        reason = _validation_reason(exc)
    # Raise outside the handler so the raw validation error remains out of the exception chain.
    raise permission_response_error(operation, response, reason, invalid_response=invalid_response)
