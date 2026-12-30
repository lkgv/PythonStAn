"""Structured diagnostics and conservative fallback signals for the trusted core."""

from __future__ import annotations

from dataclasses import dataclass

from pythonstan.graph.cfg_model import SourceSpan


@dataclass(frozen=True, slots=True)
class SyntaxResidualRecord:
    """Source coordinates and fallback port for one unsupported statement."""

    file_path: str
    scope_qualname: str
    span: SourceSpan
    node_type: str
    fallback_port_id: int

    def __str__(self) -> str:
        return format_diagnostic_context(
            self.file_path,
            self.span.start_line,
            self.scope_qualname,
            f"{self.node_type} requires fallback port {self.fallback_port_id}",
        )


class PythonStAnError(Exception):
    """An analysis diagnostic with a stable code and source location."""

    def __init__(self, code: str, location: str, detail: str) -> None:
        super().__init__(f"[{code}] {format_diagnostic_context(location, None, '', detail)}")
        self._code = code
        self._location = location
        self._detail = detail

    @property
    def code(self) -> str:
        """Return the stable diagnostic code."""
        return self._code

    @property
    def location(self) -> str:
        """Return the source location attached to the diagnostic."""
        return self._location

    @property
    def detail(self) -> str:
        """Return the diagnostic detail for the caller."""
        return self._detail


class FrontendSyntaxIsolationError(PythonStAnError):
    """Signal that parsing or decoding failed and the module needs isolation."""


class UnsupportedSyntaxFallbackError(PythonStAnError):
    """Signal that unmodeled syntax requires an open boundary."""


class SliceBudgetExceededSignal(PythonStAnError):
    """Signal that backward slicing reached the function or slice budget."""


class SmtTimeoutFallbackSignal(PythonStAnError):
    """Signal an inconclusive SMT timeout so the branch is preserved."""


class GateRejectedProposalSignal(PythonStAnError):
    """Carry a verification gate's rejection reason and diagnostic payload."""

    def __init__(
        self, code: str, location: str, detail: str, reason_code: str, diagnostic_payload: str
    ) -> None:
        super().__init__(code, location, detail)
        self._reason_code = reason_code
        self._diagnostic_payload = diagnostic_payload

    @property
    def reason_code(self) -> str:
        """Return the gate-specific rejection category."""
        return self._reason_code

    @property
    def diagnostic_payload(self) -> str:
        """Return the associated diagnostic payload as text."""
        return self._diagnostic_payload


class TCBInvariantViolationError(PythonStAnError):
    """Raise when a trusted invariant fails so the analysis can stop."""


def format_diagnostic_context(file_path: str, line: int | None, symbol: str, msg: str) -> str:
    """Format source evidence, or use a preformatted location when line is None."""
    if line is None:
        return f"{file_path}: {msg}"
    position = str(line) if line > 0 else "<module>"
    return f"{file_path}:{position} ({symbol}): {msg}"
