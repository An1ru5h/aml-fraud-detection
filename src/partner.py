"""LightGBM's half of the best model, kept apart from the training code so the demo installs quickly."""
from pathlib import Path

import numpy as np

CATS = ["payment_format", "payment_currency"]


def logit(p):
    p = np.clip(np.asarray(p, "float64"), 1e-7, 1 - 1e-7)
    return np.log(p / (1 - p))


def mix(a, b, w):
    """Two models' opinions together: w of the first, the rest of the second."""
    return 1 / (1 + np.exp(-(w * logit(a) + (1 - w) * logit(b))))


class Partner:
    """Takes the features and the graph model's scores, and returns the pair's scores."""

    def __init__(self, path, graph_weight):
        try:
            import lightgbm as lgb
        except ImportError:
            raise SystemExit("LightGBM is not installed. Run: pip install lightgbm") from None
        self.model = lgb.Booster(model_str=Path(path).read_text())
        self.names, self.weight = self.model.feature_name(), graph_weight

    def __call__(self, X, graph_scores):
        X = X[self.names].copy()
        for c in X.columns:  # the same types as in training
            X[c] = X[c].astype("category" if c in CATS else "float32")
        return mix(graph_scores, self.model.predict(X), self.weight)
