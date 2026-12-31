#!/usr/bin/env bash
# Offline. Python 3.12 and the project's PyYAML dependency must be installed.
set -euo pipefail
cd "$(dirname "$0")/.."
unset DEEPSEEK_API_KEY DEPESEEK_API_KEY GEMINI_API_KEY PYTHONSTAN_LLM_API_KEY PYTHONSTAN_LLM_ENDPOINT
export PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 PYXIS_MAX_API_BUDGET_USD=0 PYTHONPATH="$PWD"
python -ISB scripts/v31/check_public.py
python -m scripts.v31.replay_micro
python -m scripts.v31.replay_contracts
python -m scripts.v31.replay_native
python -m scripts.v31.replay_binding
python -m scripts.v31.replay_safety
python -m scripts.v31.extended_trials
python -m scripts.v31.replay_entry
python -m scripts.v31.cost_audit
python -m scripts.v31.order_report
python -m scripts.v31.site_alignment
python -m scripts.v31.pilot_sites
python -m scripts.v31.line_contrasts
python -m scripts.v31.replay_hooks
python -m scripts.v31.archive_probes
python -m scripts.v31.replay_assignment
python -m scripts.v31.replay_coordinates
python -m scripts.v31.type_withdrawals
python -m scripts.v31.construction_report
python -m scripts.v31.path_report
python -m scripts.v31.path_validation
python -m scripts.v31.path_compat
python -m scripts.v31.replay_indirect native
python -m scripts.v31.replay_indirect_edges native
python -m scripts.v31.replay_dispatch
python -m scripts.v31.replay_furl global
python -m scripts.v31.replay_queue
python -m scripts.v31.queue_alignment
python -m scripts.v31.replay_projection
python -m scripts.v31.furl_switches
python -m scripts.v31.replay_transport
python -m scripts.v31.supplement_lock
python -m scripts.v31.replay_supplement
python -m scripts.v31.flow_report method
python -m scripts.v31.method_effect
python -m scripts.v31.method_rows
python -m scripts.v31.replay_anchor global
python -m scripts.v31.anchor_cross
python -m scripts.v31.replay_nested
python -m scripts.v31.registry_lock
python -m scripts.v31.replay_registry
python -m scripts.v31.replay_registry_model
python -m scripts.v31.replay_breadth
python -m scripts.v31.replay_exchanges
python -m scripts.v31.replay_isolate
python -m scripts.v31.replay_library
python -m scripts.v31.library_replication
python -m scripts.v31.replay_exposure
python -m scripts.v31.replay_complete
python -m scripts.v31.replay_grid
python -m scripts.v31.extension_rows
