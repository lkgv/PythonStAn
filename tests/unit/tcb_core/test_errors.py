"""Check the trusted core's diagnostic and fallback exception contracts."""

from __future__ import annotations

import pytest

from pythonstan.tcb_core.errors import (
    FrontendSyntaxIsolationError,
    GateRejectedProposalSignal,
    PythonStAnError,
    SliceBudgetExceededSignal,
    SmtTimeoutFallbackSignal,
    TCBInvariantViolationError,
    UnsupportedSyntaxFallbackError,
    format_diagnostic_context,
)


@pytest.mark.parametrize(
    "error_type",
    [
        PythonStAnError,
        FrontendSyntaxIsolationError,
        UnsupportedSyntaxFallbackError,
        SliceBudgetExceededSignal,
        SmtTimeoutFallbackSignal,
        TCBInvariantViolationError,
    ],
)
def test_structured_diagnostic(error_type: type[PythonStAnError]) -> None:
    """Keep fallback and invariant diagnostics structured and readable."""
    error = error_type("CODE", "sample.py:3", "Evidence")
    assert isinstance(error, PythonStAnError)
    assert (error.code, error.location, error.detail) == ("CODE", "sample.py:3", "Evidence")
    assert str(error) == "[CODE] sample.py:3: Evidence"


def test_rejected_proposal_carries_readonly_evidence() -> None:
    """Record gate evidence independently of the shared diagnostic code."""
    error = GateRejectedProposalSignal("GATE", "sample.py:3", "Rejected", "UNPROVEN", "x != 0")
    assert isinstance(error, PythonStAnError)
    assert str(error) == "[GATE] sample.py:3: Rejected"
    assert error.reason_code == "UNPROVEN"
    assert error.diagnostic_payload == "x != 0"
    for attribute in ("code", "location", "detail", "reason_code", "diagnostic_payload"):
        with pytest.raises(AttributeError):
            setattr(error, attribute, "replacement")


@pytest.mark.parametrize(("line", "position"), [(6, "6"), (0, "<module>"), (-1, "<module>")])
def test_format_diagnostic_context(line: int, position: str) -> None:
    """Render positive lines and module scope consistently."""
    assert format_diagnostic_context("pkg.py", line, "value", "missing") == (
        f"pkg.py:{position} (value): missing"
    )
