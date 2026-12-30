"""Recover the small static control matrix. Score only after solver runs."""
from dataclasses import asdict
from pathlib import Path
import json
from scripts.v3.arms import solve
from benchmark.pydysem.evaluate_pydysem import discover_pydysem_cases,isolated_case_workspace,score_callgraph_predictions,aggregate_case_scores
def evaluate():
    arms=('B','H','U')
    by_arm={a:[] for a in arms}
    details={a:{} for a in arms}
    for case in discover_pydysem_cases():
        with isolated_case_workspace(case) as root:
            for arm in arms:
                res=solve(root,arm)
                scores=score_callgraph_predictions(case,[(u,v) for u,v,*_ in res['edges']])
                by_arm[arm].append(scores)
                details[arm][case.case_id]={**res,'score':asdict(scores)}
        print(case.case_id,flush=True)
    overall={arm:asdict(aggregate_case_scores('ALL',scores)) for arm,scores in by_arm.items()}
    path=Path('artifacts/v3')
    path.mkdir(parents=True,exist_ok=True)
    (path/'static_controls.json').write_text(json.dumps(dict(overall=overall,details=details),sort_keys=True)+'\n')
    print(overall)
if __name__=='__main__':evaluate()
