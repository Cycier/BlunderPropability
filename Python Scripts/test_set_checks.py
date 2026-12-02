"""Extra checks on the saved test predictions (no model is refitted).

Input : data/FullResult/test_predictions.csv  (path given as first argument)
Output: printed tables
  1. Game-level (cluster) bootstrap intervals for the test metrics
  2. Expected calibration error with fixed 5 % bins
  3. Results by time control, relative to each control's own constant baseline
  4. Precision and recall for cost ratios 2, 3 and 5
Seed: 42. Baseline probability: training blunder rate 53,457 / 465,788.
"""
import sys
import numpy as np
import pandas as pd

SEED = 42
N_BOOT = 1000
P_BASE = 53457 / 465788

df = pd.read_csv(sys.argv[1], dtype={"game_id": str})
y = df["y"].to_numpy()
p = df["primary_probability"].to_numpy()
q = df["lag_probability"].to_numpy()


def log_loss(y, p):
    p = np.clip(p, 1e-15, 1 - 1e-15)
    return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())


def brier(y, p):
    return float(((p - y) ** 2).mean())


def average_precision(y, p):
    order = np.argsort(-p, kind="stable")
    ys, ps = y[order], p[order]
    tp = np.cumsum(ys)
    last = np.r_[ps[1:] != ps[:-1], True]          # one point per distinct score
    prec, rec = tp[last] / (np.flatnonzero(last) + 1), tp[last] / ys.sum()
    return float(np.sum(np.diff(np.r_[0, rec]) * prec))


def metrics(y, p, q):
    b = np.full(len(y), P_BASE)
    return {"ll_base": log_loss(y, b), "ll_primary": log_loss(y, p), "ll_lag": log_loss(y, q),
            "ap_primary": average_precision(y, p), "ap_lag": average_precision(y, q),
            "brier_primary": brier(y, p), "brier_lag": brier(y, q),
            "ll_gain_primary_vs_base": log_loss(y, b) - log_loss(y, p),
            "ll_gain_lag_vs_primary": log_loss(y, p) - log_loss(y, q),
            "ap_gain_lag_vs_primary": average_precision(y, q) - average_precision(y, p)}


# 1. cluster bootstrap: resample whole games with replacement
point = metrics(y, p, q)
codes, games = pd.factorize(df["game_id"])
rows_of = [np.flatnonzero(codes == g) for g in range(len(games))]
rng = np.random.default_rng(SEED)
boot = []
for _ in range(N_BOOT):
    pick = rng.integers(0, len(games), len(games))
    idx = np.concatenate([rows_of[g] for g in pick])
    boot.append(metrics(y[idx], p[idx], q[idx]))
boot = pd.DataFrame(boot)
print(f"1. Cluster bootstrap over {len(games)} test games, {N_BOOT} resamples, seed {SEED}")
for k, v in point.items():
    lo, hi = np.percentile(boot[k], [2.5, 97.5])
    print(f"   {k:26s} {v:.4f}   95% interval [{lo:.4f}, {hi:.4f}]")

# 2. expected calibration error, fixed 5 % bins
def ece(y, p):
    bins = np.minimum((p * 20).astype(int), 19)
    return float(sum((bins == b).mean() * abs(y[bins == b].mean() - p[bins == b].mean())
                     for b in range(20) if (bins == b).any()))
print(f"2. ECE (5 % bins): primary {ece(y, p):.4f}, lag {ece(y, q):.4f}")

# 3. by time control
print("3. By time control: positions, blunder rate, baseline / primary / lag log loss, reduction vs baseline")
for tc, g in df.groupby("time_control"):
    yy = g["y"].to_numpy(); b = log_loss(yy, np.full(len(yy), P_BASE))
    lp, lq = log_loss(yy, g["primary_probability"].to_numpy()), log_loss(yy, g["lag_probability"].to_numpy())
    print(f"   {tc:6s} {len(g):6d}  {yy.mean():.4f}  {b:.4f} / {lp:.4f} / {lq:.4f}   {100*(b-lp)/b:.1f}% / {100*(b-lq)/b:.1f}%")

# 4. cost ratios
print("4. Cost ratio (missed blunder : false alarm), threshold, share flagged, precision, recall")
for r in (2, 3, 5):
    t = 1 / (1 + r)
    for name, s in (("primary", p), ("lag", q)):
        f = s >= t
        print(f"   {r}:1  t={t:.3f}  {name:8s} flagged {f.mean():.3f}  precision {y[f].mean():.3f}  recall {y[f].sum()/y.sum():.3f}")
