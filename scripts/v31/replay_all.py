"""Offline execution of the published experiment checks in their declared order.

Each entry point has a fresh __main__ namespace. Dependencies are shared in
the default mode. The shell wrapper also supports a new interpreter per check.
Never accept external file paths, recording flags or experiment names as input.
"""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

CHECKS = (
    "replay_micro",
    "replay_contracts",
    "replay_native",
    "replay_binding",
    "replay_safety",
    "extended_trials",
    "replay_entry",
    "cost_audit",
    "order_report",
    "site_alignment",
    "pilot_sites",
    "line_contrasts",
    "replay_hooks",
    "archive_probes",
    "replay_assignment",
    "replay_coordinates",
    "type_withdrawals",
    "construction_report",
    "path_report",
    "path_validation",
    "path_compat",
    "replay_indirect native",
    "replay_indirect_edges native",
    "replay_dispatch",
    "replay_furl global",
    "replay_queue",
    "queue_alignment",
    "replay_projection",
    "furl_switches",
    "replay_transport",
    "supplement_lock",
    "replay_supplement",
    "flow_report method",
    "method_effect",
    "method_rows",
    "replay_anchor global",
    "anchor_cross",
    "replay_nested",
    "registry_lock",
    "replay_registry",
    "replay_registry_model",
    "replay_breadth",
    "replay_exchanges",
    "replay_isolate",
    "replay_library",
    "library_replication",
    "replay_exposure",
    "replay_complete",
    "replay_grid",
    "extension_rows",
    "replay_pycg_index",
    "replay_budget",
    "replay_swap",
    "replay_entry_contrast",
    "replay_furl local",
    "descriptor_trials",
    "replay_property",
    "replay_recursive",
    "replay_runtime",
    "replay_loop",
    "getter_replication",
    "tuple_inventory",
    "replay_tuple",
    "replay_tuple_model",
    "sentinel_jobs",
    "replay_sentinel",
    "sentinel_control",
    "replay_sentinel_model",
    "repeated_inputs",
    "replay_type_witness",
    "replay_identity",
    "replay_positions",
    "replay_locales",
    "replay_completion",
    "replay_inheritance",
    "fp_micro_tables",
    "fp_paired_intervals",
    "fp_micro_report",
    "fp_dev_menu",
    "fp_invocation_witness",
    "fp_receiver_effect",
    "fp_receiver_summary",
    "fp_project_contrasts",
    "fp_dev_tables",
    "fp_lexical_receipts",
    "fp_generator_evidence",
    "fp_body_inputs",
    "fp_body_tables",
    "fp_body_inference",
    "fp_nominations",
    "fp_package_preflight",
    "fp_property_probes",
    "fp_decorator_footprint",
    "fp_lowering_library",
    "fp_lowering_tables",
    "fp_rebound_tables",
    "fp_rebound_evidence",
    "fp_exposure_tables",
    "fp_invocation_receipts",
    "fp_identity_tables",
    "fp_identity_library",
    "s3_calibration",
    "s3_commitments",
    "s3_dependencies",
    "s3_diagnostic",
    "fp_bounded_tables",
    "fp_bounded_evidence",
    "s3_freeze",
    "s3_alignment",
    "s3_negative",
    "s3_census",
    "s3_micro_gate",
)


def offline(event, _args):
    # Fail fast for accidental networking in ordinary Python clients.
    # This diagnostic is not a sandbox for executing untrusted code.
    if event in ("socket.connect", "socket.sendto", "socket.bind", "socket.getaddrinfo"):
        raise RuntimeError("Network activity during offline replay")


def environment():
    if not __debug__:
        raise RuntimeError("Replay requires assertions")
    if os.getenv("PYTHONHASHSEED") != "0" or os.getenv("PYXIS_MAX_API_BUDGET_USD") != "0":
        raise RuntimeError("Use bash scripts/replay_v3_1.sh")
    for k in (
        "DEEPSEEK_API_KEY",
        "DEPESEEK_API_KEY",
        "GEMINI_API_KEY",
        "PYTHONSTAN_LLM_API_KEY",
        "PYTHONSTAN_LLM_ENDPOINT",
    ):
        if os.getenv(k):
            raise RuntimeError("Remove provider credentials before replay")


def run_case(row):
    if row not in CHECKS:
        raise ValueError("Unknown offline check")
    name, *args = row.split()
    path = Path(__file__).with_name(name + ".py")
    original = sys.argv
    try:
        sys.argv = [str(path), *args]
        runpy.run_path(str(path), run_name="__main__")
    finally:
        sys.argv = original


def run(args):
    environment()
    if len(CHECKS) != len(set(CHECKS)) or not CHECKS:
        raise RuntimeError("Missing or repeated offline checks")
    if args == ["--list"]:
        print(*CHECKS, sep="\n")
        return
    if args and not (len(args) == 2 and args[0] == "--one" and args[1] in CHECKS):
        raise ValueError("Unknown replay arguments")
    sys.addaudithook(offline)
    for row in CHECKS if not args else args[1:]:
        run_case(row)


if __name__ == "__main__":
    run(sys.argv[1:])
