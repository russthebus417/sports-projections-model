"""Pin the pre-fit blend weights so tests of tiering, sizing and shopping have signals to work on.

Production weights are fitted from past games and are mostly zero, which would leave these tests with nothing to check.
"""
from models.distributions import load_quant_defaults

_W = {"NFL": (0.25, 0.25, 0.25), "NBA": (0.25, 0.25, 0.3), "NHL": (0.3, 0.3, 0.3), "MLB": (0.3, 0.3, 0.3)}
load_quant_defaults()["weighting"]["market_anchor"]["model_weight_w"] = {
    k: dict(zip(("moneyline", "spread", "total"), v)) for k, v in _W.items()}
