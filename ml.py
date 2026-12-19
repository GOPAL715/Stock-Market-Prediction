"""Lightweight ML residual model for ensemble forecast correction.

Uses pure numpy ridge regression (no hard scikit-learn dependency) to predict
log(actual / pred_ensemble) from origin-only features.
"""
import math
import numpy as np

from prediction import _log_returns, _mean, _pstdev


def _rsi14(closes):
    if len(closes) < 15:
        return 50.0
    gains, losses = 0.0, 0.0
    for i in range(len(closes) - 14, len(closes)):
        d = closes[i] - closes[i - 1]
        if d > 0:
            gains += d
        else:
            losses -= d
    if losses == 0:
        return 100.0 if gains > 0 else 50.0
    rs = (gains / 14.0) / (losses / 14.0)
    return 100.0 - (100.0 / (1.0 + rs))


def extract_features(closes, volumes=None):
    """Extract origin-only feature vector from closes (and optional volumes).

    Features:
      0: 5d momentum
      1: 20d momentum
      2: 60d momentum
      3: 20d log-return volatility
      4: RSI14 (scaled to [-1, 1] around 50)
      5: distance from SMA200
      6: volume z-score (20d, 0.0 if unavailable)
      7: regime flag (+1 trend_up, -1 trend_down, 0 chop)
    """
    c = closes[-1]
    mom5 = (c / closes[-6] - 1.0) if len(closes) >= 6 and closes[-6] > 0 else 0.0
    mom20 = (c / closes[-21] - 1.0) if len(closes) >= 21 and closes[-21] > 0 else 0.0
    mom60 = (c / closes[-61] - 1.0) if len(closes) >= 61 and closes[-61] > 0 else 0.0

    rets = _log_returns(closes[-21:])
    vol20 = _pstdev(rets) if rets else 0.02

    rsi = (_rsi14(closes) - 50.0) / 50.0

    sma200 = _mean(closes[-200:]) if len(closes) >= 200 else _mean(closes)
    dist_sma200 = (c / sma200 - 1.0) if sma200 > 0 else 0.0

    vol_z = 0.0
    if volumes and len(volumes) >= 20:
        v20 = volumes[-20:]
        mu_v = _mean(v20)
        sd_v = _pstdev(v20)
        if sd_v > 0:
            vol_z = (volumes[-1] - mu_v) / sd_v

    ret50 = (c / closes[-51] - 1.0) if len(closes) >= 51 and closes[-51] > 0 else 0.0
    if c > sma200 and ret50 > 0:
        regime = 1.0
    elif c < sma200 and ret50 < 0:
        regime = -1.0
    else:
        regime = 0.0

    return [mom5, mom20, mom60, vol20, rsi, dist_sma200, vol_z, regime]


class RidgeResidualModel:
    """Closed-form L2-regularised linear model on origin features."""

    def __init__(self, alpha=10.0):
        self.alpha = float(alpha)
        self.weights = None
        self.bias = 0.0

    def fit(self, X, y):
        if len(X) < 3:
            self.weights = None
            self.bias = 0.0
            return self
        Xa = np.asarray(X, dtype=float)
        ya = np.asarray(y, dtype=float)
        mean_x = Xa.mean(axis=0)
        mean_y = float(ya.mean())
        Xc = Xa - mean_x
        yc = ya - mean_y
        n_feat = Xc.shape[1]
        gram = Xc.T @ Xc + self.alpha * np.eye(n_feat)
        self.weights = np.linalg.solve(gram, Xc.T @ yc)
        self.bias = mean_y - float(mean_x @ self.weights)
        return self

    def predict(self, x):
        if self.weights is None:
            return 0.0
        xa = np.asarray(x, dtype=float)
        val = float(xa @ self.weights + self.bias)
        return max(-0.5, min(0.5, val))
