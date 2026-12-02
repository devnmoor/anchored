"""Offline simulator: how fast does each policy find a person's best prompt style?

Synthetic users have a different typical return latency for each style (log-normal, with a
timeout). In the ``habituation`` scenario, a style gets less effective every time it is used
and slowly recovers when rested. "fixed" is the old behaviour (always urgency).

    anchored simulate --users 500 --alerts 60 --plot curves.png
"""

from __future__ import annotations

import bisect
import math
import random
import statistics
from dataclasses import dataclass, field
from typing import Any

from anchored.bandit import Policy, ThompsonSampling, latency_reward, make_policy
from anchored.styles import STYLE_NAMES

SIGMA = 0.8
TIMEOUT = 300.0
TAU = 60.0
SOCIAL_AVAILABILITY = 0.3  # fraction of alerts that happen during a shared session


def _quadrature_points(n: int = 400) -> list[float]:
    nd = statistics.NormalDist()
    return [nd.inv_cdf((i + 0.5) / n) for i in range(n)]


_Z = _quadrature_points()


def _expected_reward_exact(median: float) -> float:
    total = 0.0
    for z in _Z:
        lat = median * math.exp(SIGMA * z)
        total += latency_reward(lat if lat <= TIMEOUT else None, TAU)
    return total / len(_Z)


# Expected reward as a function of median latency, tabulated on a log grid.
_GRID = [math.exp(math.log(0.5) + i * (math.log(5000) - math.log(0.5)) / 1999) for i in range(2000)]
_GRID_R = [_expected_reward_exact(m) for m in _GRID]


def expected_reward(median: float) -> float:
    i = bisect.bisect_left(_GRID, median)
    if i <= 0:
        return _GRID_R[0]
    if i >= len(_GRID):
        return _GRID_R[-1]
    x0, x1 = _GRID[i - 1], _GRID[i]
    y0, y1 = _GRID_R[i - 1], _GRID_R[i]
    return y0 + (y1 - y0) * (median - x0) / (x1 - x0)


@dataclass
class SimUser:
    base_median: dict[str, float]
    habituation: float = 0.0  # multiplicative slow-down per use
    recovery: float = 0.95  # per alert, fatigue relaxes toward 1 by this factor
    fatigue: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.fatigue = {a: 1.0 for a in self.base_median}

    @classmethod
    def random(cls, rng: random.Random, habituation: float) -> SimUser:
        medians = {a: math.exp(rng.uniform(math.log(10), math.log(120))) for a in STYLE_NAMES}
        return cls(medians, habituation=habituation)

    def median(self, arm: str) -> float:
        return self.base_median[arm] * self.fatigue[arm]

    def respond(self, arm: str, rng: random.Random) -> float | None:
        lat = self.median(arm) * math.exp(SIGMA * rng.gauss(0, 1))
        for a in self.fatigue:
            self.fatigue[a] = 1.0 + (self.fatigue[a] - 1.0) * self.recovery
        self.fatigue[arm] *= 1.0 + self.habituation
        return lat if lat <= TIMEOUT else None


def _new_policy(name: str) -> Policy:
    if name == "thompson-discounted":
        return ThompsonSampling(STYLE_NAMES, "urgency", discount=0.97)
    return make_policy(name, STYLE_NAMES, "urgency")


POLICIES = ("fixed", "random", "ucb1", "thompson-discounted", "thompson")


def run(
    users: int = 500,
    alerts: int = 60,
    habituation: float = 0.0,
    seed: int = 7,
    policies: tuple[str, ...] = POLICIES,
) -> dict[str, dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    for name in policies:
        curve_lat = [0.0] * alerts
        curve_reward = [0.0] * alerts
        regret = 0.0
        best_late = 0
        late_n = 0
        timeouts = 0
        for u in range(users):
            # Every policy meets exactly the same users, with the same random streams.
            user = SimUser.random(random.Random(f"{seed}-user-{u}"), habituation)
            rng = random.Random(f"{seed}-env-{u}")
            prng = random.Random(f"{seed}-policy-{u}")
            policy = _new_policy(name)
            for t in range(alerts):
                avail = [a for a in STYLE_NAMES if a != "social" or rng.random() < SOCIAL_AVAILABILITY]
                arm = policy.select(avail, prng)
                exp_r = {a: expected_reward(user.median(a)) for a in avail}
                best = max(exp_r, key=lambda a: exp_r[a])
                regret += exp_r[best] - exp_r[arm]
                if t >= alerts - 20:
                    late_n += 1
                    best_late += arm == best
                lat = user.respond(arm, rng)
                r = latency_reward(lat, TAU)
                policy.update(arm, r)
                curve_lat[t] += lat if lat is not None else TIMEOUT
                curve_reward[t] += r
                timeouts += lat is None
        n = users
        results[name] = {
            "mean_latency": sum(curve_lat) / (n * alerts),
            "late_latency": sum(curve_lat[-20:]) / (n * min(20, alerts)),
            "mean_reward": sum(curve_reward) / (n * alerts),
            "regret_per_user": regret / n,
            "best_arm_rate_late": best_late / late_n if late_n else float("nan"),
            "timeout_rate": timeouts / (n * alerts),
            "curve_latency": [c / n for c in curve_lat],
        }
    return results


def format_table(results: dict[str, dict[str, Any]]) -> str:
    header = (
        f"{'policy':<21}{'mean latency':>13}{'last 20':>10}{'regret/user':>13}{'best style (last 20)':>22}"
    )
    lines = [header, "-" * len(header)]
    for name, r in results.items():
        lines.append(
            f"{name:<21}{r['mean_latency']:>12.1f}s{r['late_latency']:>9.1f}s"
            f"{r['regret_per_user']:>13.2f}{r['best_arm_rate_late']:>21.0%}"
        )
    return "\n".join(lines)


def plot(results_by_scenario: dict[str, dict[str, dict[str, Any]]], path: str) -> bool:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return False
    # Colour follows the policy, in the validated categorical order (blue is the story).
    colours = {
        "thompson": "#257de0",
        "fixed": "#f47230",
        "ucb1": "#00b894",
        "thompson-discounted": "#f2a600",
        "random": "#ee7fac",
    }
    text, muted, grid = "#191919", "#666666", "#e6e6e6"
    labels = {"thompson": "Thompson (default)", "fixed": "fixed: always urgency"}
    plt.rcParams.update({"font.size": 10, "text.color": text, "axes.labelcolor": muted})
    n = len(results_by_scenario)
    fig, axes = plt.subplots(1, n, figsize=(6.2 * n, 4.2), facecolor="white")
    if n == 1:
        axes = [axes]
    order = [p for p in colours if any(p in r for r in results_by_scenario.values())]
    for ax, (scenario, results) in zip(axes, results_by_scenario.items(), strict=False):
        for name in order:
            curve = results[name]["curve_latency"]
            k = 5
            smooth = [statistics.fmean(curve[max(0, i - k + 1) : i + 1]) for i in range(len(curve))]
            xs = range(1, len(curve) + 1)
            ax.plot(xs, smooth, color=colours[name], linewidth=2, solid_capstyle="round", label=name)
            if name in labels:
                ax.annotate(
                    labels[name],
                    (xs[-1], smooth[-1]),
                    xytext=(6, 0),
                    textcoords="offset points",
                    va="center",
                    color=text,
                    fontsize=9,
                )
        ax.set_title(scenario.capitalize(), loc="left", color=text, fontsize=11, fontweight="bold")
        ax.set_xlabel("alert number")
        ax.set_ylabel("return latency, seconds (5-alert avg)")
        ax.set_xlim(1, len(curve) * 1.38)
        ax.set_xticks([t for t in range(0, len(curve) + 1, 10) if t >= 1] or [len(curve)])
        ax.grid(axis="y", color=grid, linewidth=1)
        ax.set_axisbelow(True)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color("#cccccc")
        ax.tick_params(colors=muted, length=0)
    handles, names = axes[0].get_legend_handles_labels()
    fig.legend(
        handles, names, frameon=False, loc="lower center", ncol=len(names), fontsize=9, labelcolor=text
    )
    fig.tight_layout(rect=(0, 0.07, 1, 1))
    fig.savefig(path, dpi=150, facecolor="white")
    plt.close(fig)
    return True


def main(users: int, alerts: int, seed: int, plot_path: str | None) -> int:
    scenarios = {"stationary": 0.0, "habituation": 0.04}
    all_results = {}
    for label, hab in scenarios.items():
        res = run(users=users, alerts=alerts, habituation=hab, seed=seed)
        all_results[label] = res
        print(f"\nScenario: {label}  ({users} simulated users x {alerts} alerts, seed {seed})")
        print(format_table(res))
    if plot_path:
        if plot(all_results, plot_path):
            print(f"\nLearning curves saved to {plot_path}")
        else:
            print("\nInstall matplotlib to save a plot.")
    return 0
