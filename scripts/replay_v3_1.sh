#!/usr/bin/env bash
# Offline. Python 3.12 and the project's PyYAML dependency must be installed.
set -euo pipefail
if [[ $# -gt 1 || ( $# -eq 1 && $1 != --isolated ) ]]; then
    echo 'usage: bash scripts/replay_v3_1.sh [--isolated]' >&2
    exit 2
fi
if [[ -n ${PYTHONOPTIMIZE:-} && $PYTHONOPTIMIZE != 0 ]]; then
    echo 'Replay requires assertions' >&2
    exit 2
fi
cd "$(dirname "$0")/.."
unset DEEPSEEK_API_KEY DEPESEEK_API_KEY GEMINI_API_KEY PYTHONSTAN_LLM_API_KEY PYTHONSTAN_LLM_ENDPOINT
export PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 PYXIS_MAX_API_BUDGET_USD=0 PYTHONPATH="$PWD"
python -ISB scripts/v31/check_public.py
if [[ $# -eq 0 ]]; then
    python -m scripts.v31.replay_all
else
    checks=$(python -m scripts.v31.replay_all --list)
    while IFS= read -r check; do
        python -m scripts.v31.replay_all --one "$check"
    done <<<"$checks"
fi

# S2R full-build input adapter and active inference cohort
python -m scripts.s3.launch
python -m scripts.v31.s3_api
python -m scripts.s3.inference
python -m scripts.s3.report_inference

# All protected pairs, including every frozen P0 and L failure
python -m scripts.s3.anchors
python -m scripts.s3.report_anchors

# Account for selected descriptors and bounded producer clusters separately
python -m scripts.s3.cluster_accounting

# S4 and S5. Cross-check every signed comparison, then regenerate all five reports in memory.
python -m scripts.s3.reconcile
python -m scripts.s3.support
python -m scripts.s3.native_controls
python -m scripts.s3.origin_review
python -m scripts.s3.control_paths
python -m scripts.s3.report_scheduling
python -m scripts.s3.report_bridge
python -m scripts.s3.report_seeds
python -m scripts.s3.report_safety
python -m scripts.s3.case_review
python -m scripts.s3.case_matched
python -m scripts.s3.report_cases
python -m scripts.s3.rechecks

# S6 source locks and both QA histories. Apply each patch only to scratch copies.
python -m scripts.s3.study_qa

# S6. Verify the raw baseline audit, the extra Scan cells and the final offline lock.
python -m scripts.s3.study_types s2r
python -m scripts.s3.study_links s2r
python -m scripts.s3.study_provenance
python -m scripts.s3.study_strata s2r
python -m scripts.s3.scan_extension
python -m scripts.s3.sprint_descriptors
python -m scripts.s3.sprint_plan

# The supplemental DeepSeek design, accounting and reachability audit. Offline only.
python -m scripts.s3.campaign_cap
python -m scripts.s3.demand_headroom
python -m scripts.s3.live_plan

# Static feedback grammar and masked method commitments.
python -m scripts.s3.feedback_plan --check-syntax

# S6A. Compare the projection change with the matched S2R treatments.
python -m scripts.s3.study_results s6a
python -m scripts.s3.study_rechecks s6a
python -m scripts.s3.study_types s6a
python -m scripts.s3.study_modules s6a
python -m scripts.s3.study_links s6a
python -m scripts.s3.study_hosts s6a
python -m scripts.s3.study_figures s6a
python -m scripts.s3.study_strata s6a
python -m scripts.s3.report_strata
python -m scripts.s3.report_projection

# Study C first turn, the independent diagnostic population and the second-turn lock.
python -m scripts.s3.live_ledger
python -m scripts.s3.feedback_plan
python -m scripts.s3.trial_plan s6cl
python -m scripts.s3.live_outcomes --first
python -m scripts.s3.report_live --first

# Complete live accounting, matched limits and feedback
python -m scripts.s3.feedback_ledger
python -m scripts.s3.trial_plan s6cr
python -m scripts.s3.live_outcomes
python -m scripts.s3.report_live

# Independent mapping of witnessed proposals to pair identities
python -m scripts.s3.trial_alignment
python -m scripts.s3.trial_opportunity
python -m scripts.s3.report_opportunity

# Original D lock and suspension. New trials require separate records.
python -m scripts.s3.trial_preflight
python -m scripts.s3.trial_interruptions
python -m scripts.s3.demand_plan
python -m scripts.s3.trial_restart
python -m scripts.s3.trial_checkpoint
python -m scripts.s3.agile_admissions
python -m scripts.s3.agile_pause
