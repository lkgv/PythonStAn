__all__ = ["entry"]
from pathlib import Path
import tomllib
import service

def invoke_hook(svc):
    raw = Path(__file__).with_name("pyproject.toml").read_text(encoding="utf-8")
    mname = tomllib.loads(raw)["tool"]["runner"]["lifecycle_hook"]
    fn = getattr(svc, mname)
    return fn()

def entry():
    return invoke_hook(service.RunnerService())
