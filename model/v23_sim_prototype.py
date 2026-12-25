"""Backwards-compatibility re-export of models.simulator (promoted in V2.3)."""
import models.simulator as _sim

for _k, _v in vars(_sim).items():
    if _k not in ("__name__", "__doc__", "__package__", "__loader__", "__spec__", "__file__", "__cached__"):
        globals()[_k] = _v
