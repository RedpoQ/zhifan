"""JSON worker for isolated deterministic compute kernel execution.

The parent validates the request and enforces a wall-clock timeout; this
process executes exactly one pure kernel handler and prints one JSON result.
It performs no storage, model or network access.
"""

from __future__ import annotations

import importlib.metadata
import json
import sys
from collections.abc import Callable, Mapping

from app.services import compute_kernel_numeric, compute_kernel_symbolic
from app.services.compute_kernel_contract import (
    KernelExecutionError,
    KernelInputError,
    KernelSpec,
)
from app.services.compute_kernel_registry import (
    kernel_by_id,
    validate_kernel_payload,
)

Handler = Callable[[Mapping[str, object]], dict[str, object]]

HANDLERS: Mapping[str, Handler] = {
    "symbolic.differentiate": compute_kernel_symbolic.differentiate,
    "symbolic.simplify": compute_kernel_symbolic.simplify,
    "symbolic.solve": compute_kernel_symbolic.solve,
    "numeric.integrate": compute_kernel_numeric.integrate,
    "numeric.linear_solve": compute_kernel_numeric.linear_solve,
}


def _library_versions(spec: KernelSpec) -> list[list[str]]:
    versions: list[list[str]] = []
    for package in spec.library_packages:
        try:
            version = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            version = "unknown"
        versions.append([package, version])
    return versions


def _failure(
    kernel_id: str,
    kernel_version: int,
    status: str,
    diagnostics: list[tuple[str, str, str | None]],
    library_versions: list[list[str]] | None = None,
) -> dict[str, object]:
    return {
        "kernel_id": kernel_id,
        "kernel_version": kernel_version,
        "status": status,
        "value": None,
        "text": "",
        "diagnostics": [
            {"code": code, "message": message, "parameter": parameter}
            for code, message, parameter in diagnostics
        ],
        "library_versions": library_versions or [],
    }


def execute(kernel_id: object, payload: object) -> dict[str, object]:
    spec = kernel_by_id(kernel_id) if isinstance(kernel_id, str) else None
    if spec is None:
        return _failure(
            kernel_id if isinstance(kernel_id, str) else "",
            0,
            "error",
            [("unknown_kernel", "kernel id is not registered", None)],
        )
    handler = HANDLERS.get(spec.kernel_id)
    if handler is None:
        return _failure(
            spec.kernel_id,
            spec.version,
            "error",
            [("kernel_handler_missing", "no handler is registered", None)],
        )
    try:
        normalized = validate_kernel_payload(spec, payload)
    except KernelInputError as exc:
        return _failure(
            spec.kernel_id,
            spec.version,
            "rejected_input",
            [(exc.code, str(exc), exc.parameter)],
            _library_versions(spec),
        )
    try:
        outcome = handler(normalized)
    except KernelExecutionError as exc:
        return _failure(
            spec.kernel_id,
            spec.version,
            "error",
            [(exc.code, str(exc), None)],
            _library_versions(spec),
        )
    except Exception as exc:
        return _failure(
            spec.kernel_id,
            spec.version,
            "error",
            [
                (
                    "kernel_execution_failed",
                    f"kernel execution failed: {type(exc).__name__}",
                    None,
                )
            ],
            _library_versions(spec),
        )
    return {
        "kernel_id": spec.kernel_id,
        "kernel_version": spec.version,
        "status": "ok",
        "value": outcome.get("value"),
        "text": outcome.get("text"),
        "diagnostics": [],
        "library_versions": _library_versions(spec),
    }


def main() -> int:
    try:
        request = json.loads(sys.stdin.read())
        if not isinstance(request, Mapping):
            raise TypeError("request must be a mapping")
        result = execute(request.get("kernel_id"), request.get("payload"))
    except (json.JSONDecodeError, KeyError, TypeError):
        result = _failure(
            "",
            0,
            "error",
            [("kernel_request_invalid", "worker request is not valid JSON", None)],
        )
    try:
        output = json.dumps(result, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError):
        output = json.dumps(
            _failure(
                "",
                0,
                "error",
                [("kernel_output_not_json", "kernel output is not JSON", None)],
            ),
            sort_keys=True,
        )
    sys.stdout.write(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
