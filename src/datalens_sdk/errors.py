from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, TypeAlias

from httpx import HTTPStatusError

if TYPE_CHECKING:
    from datalens_sdk.domain.lakehouse_operation import LakehouseOperation
    from datalens_sdk.domain.permissions import EntryPermissionsModificationResult


@dataclass(slots=True)
class APIErrorContext:
    status_code: int
    code: str | None
    message: str
    details: dict[str, object] | list[object] | None = None
    request_url: str | None = None
    request_id: str | None = None
    request_method: str | None = None
    attempts: int = 1
    retry_after: float | None = None
    response_status_code: int | None = None  # Actual HTTP status when status_code is synthetic.


class DataLensError(Exception):
    """Base class for SDK exceptions."""


class DataLensValidationError(DataLensError, ValueError):
    """Client-side validation failed before a request was sent."""


class DataLensConfigurationError(DataLensError):
    """The client is missing configuration required for an operation."""


class DataLensJobTimeoutError(DataLensError, TimeoutError):
    """The Job submission deadline expired before an operation was available."""


class _PollDeadlineExceeded(Exception):
    """The polling cutoff prevented a new refresh from starting."""


class DataLensOperationTimeoutError(DataLensError, TimeoutError):
    """A Lakehouse operation remained pending past the local polling deadline."""

    operation_id: str
    timeout: float
    last_operation: LakehouseOperation

    def __init__(
        self,
        *,
        operation_id: str,
        timeout: float,
        last_operation: LakehouseOperation,
    ) -> None:
        self.operation_id = operation_id
        self.timeout = timeout
        self.last_operation = last_operation
        super().__init__(f"Lakehouse operation {operation_id!r} did not finish within {timeout} seconds")


class NotSupportedError(DataLensError, AttributeError):
    """The selected installation does not support the requested SDK surface."""


class DataLensAPIError(DataLensError):
    def __init__(self, context: APIErrorContext) -> None:
        self.context = context
        code = f" code={context.code}" if context.code else ""
        request_id = f" x-request-id={context.request_id}" if context.request_id else ""
        request = ""
        if context.request_method or context.request_url:
            request = f" request={context.request_method or '<unknown>'} {context.request_url or '<unknown>'}"
        attempts = f" attempts={context.attempts}" if context.attempts > 1 else ""
        super().__init__(
            f"DataLens API error ({context.status_code}{code}{request_id}{request}{attempts}): {context.message}"
        )


class DataLensTransportError(DataLensError):
    def __init__(self, *, method: str, url: str, attempts: int, reason: str) -> None:
        self.method = method
        self.url = url
        self.attempts = attempts
        self.reason = reason
        super().__init__(f"DataLens transport error (request={method} {url} attempts={attempts}): {reason}")


RecursivePermissionsFailurePhase: TypeAlias = Literal["page", "continuation"]


class RecursivePermissionsError(DataLensError):
    """A recursive ACL write stopped during page handling or continuation decoding."""

    def __init__(
        self,
        *,
        entry_id: str,
        page: int | None,
        acknowledged: tuple[EntryPermissionsModificationResult, ...],
        error: Exception,
        phase: RecursivePermissionsFailurePhase = "page",
    ) -> None:
        self.entry_id = entry_id
        self.page = page
        self.acknowledged = acknowledged
        self.error = error
        self.phase: RecursivePermissionsFailurePhase = phase
        self.request_id = self._request_id(error)
        position = "the initial page" if page is None else f"page {page}"
        request_id = f" x-request-id={self.request_id}" if self.request_id else ""
        super().__init__(
            f"Recursive ACL write for {entry_id!r} stopped at {position} during {phase} handling "
            f"with {len(acknowledged)} acknowledged writes ({type(error).__name__}){request_id}"
        )

    @staticmethod
    def _request_id(error: Exception) -> str | None:
        if isinstance(error, DataLensAPIError):
            return error.context.request_id
        # The HTTP transport chains the original status error when a transformer maps it.
        underlying = error.__cause__ if error.__cause__ is not None else error.__context__
        if isinstance(underlying, HTTPStatusError):
            request_id = underlying.response.headers.get("x-request-id")
            return request_id if isinstance(request_id, str) else None
        return None


class BadRequestError(DataLensAPIError):
    pass


class UnauthorizedError(DataLensAPIError):
    pass


class ForbiddenError(DataLensAPIError):
    pass


class NotFoundError(DataLensAPIError):
    pass


class DashboardStateNotFoundError(NotFoundError):
    """No state is stored for this hash and entry (``NOT_EXIST_STATE_BY_HASH``)."""


class ConflictError(DataLensAPIError):
    pass


class LockedError(DataLensAPIError):
    pass


class RateLimitError(DataLensAPIError):
    pass


class ServerError(DataLensAPIError):
    pass


class InvalidResponseError(DataLensAPIError):
    def __init__(
        self,
        context: APIErrorContext,
        *,
        operation_id: str | None = None,
    ) -> None:
        super().__init__(context)
        self.operation_id = operation_id


class DTOValidationError(DataLensAPIError):
    pass


def translate_invalid_response_error(
    *,
    operation: str,
    reason: str,
    request_url: str | None = None,
    request_id: str | None = None,
    attempts: int = 1,
    response_status_code: int | None = None,
    operation_id: str | None = None,
) -> InvalidResponseError:
    return InvalidResponseError(
        APIErrorContext(
            status_code=502,
            code="ERR.DATALENS_SDK.INVALID_RESPONSE",
            message=f"Invalid response for {operation}: {reason}",
            request_url=request_url,
            request_id=request_id,
            request_method="POST" if request_url is not None else None,
            attempts=attempts,
            response_status_code=response_status_code,
        ),
        operation_id=operation_id,
    )


def translate_dto_validation_error(
    *,
    operation: str,
    reason: str,
    request_url: str | None = None,
    request_id: str | None = None,
    attempts: int = 1,
    response_status_code: int | None = None,
) -> DTOValidationError:
    return DTOValidationError(
        APIErrorContext(
            status_code=502,
            code="ERR.DATALENS_SDK.DTO_VALIDATION",
            message=f"Failed to parse response for {operation}: {reason}",
            request_url=request_url,
            request_id=request_id,
            request_method="POST" if request_url is not None else None,
            attempts=attempts,
            response_status_code=response_status_code,
        )
    )
