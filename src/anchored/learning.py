"""Per-user style learner: wraps a bandit policy and persists what it has learned."""

from __future__ import annotations

import random
import statistics
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from anchored import storage
from anchored.bandit import Policy, latency_reward, make_policy
from anchored.styles import STYLE_NAMES

STATE_VERSION = 1


@dataclass
class StyleStats:
    alerts: int = 0
    returns: int = 0
    timeouts: int = 0
    latency_sum: float = 0.0

    @property
    def mean_latency(self) -> float | None:
        return self.latency_sum / self.returns if self.returns else None


class StyleLearner:
    def __init__(
        self,
        path: Path,
        policy_name: str = "thompson",
        default_style: str = "urgency",
        discount: float = 1.0,
        tau_seconds: float = 60.0,
        rng: random.Random | None = None,
    ) -> None:
        self.path = path
        self.tau_seconds = tau_seconds
        self.rng = rng or random.Random()
        self.policy: Policy = make_policy(policy_name, STYLE_NAMES, default_style, discount)
        self.stats = {s: StyleStats() for s in STYLE_NAMES}
        self._lock = threading.Lock()
        self._other_policies: dict[str, Any] = {}
        self._load()

    def _load(self) -> None:
        data = storage.read_json(self.path, default=None)
        if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
            return
        policies = data.get("policies", {})
        if self.policy.name in policies:
            self.policy.load_dict(policies[self.policy.name])
        for name, raw in data.get("stats", {}).items():
            if name in self.stats:
                self.stats[name] = StyleStats(**raw)
        self._other_policies = {k: v for k, v in policies.items() if k != self.policy.name}

    def save(self) -> None:
        policies = dict(self._other_policies)
        policies[self.policy.name] = self.policy.to_dict()
        data = {
            "version": STATE_VERSION,
            "policies": policies,
            "stats": {k: vars(v) for k, v in self.stats.items()},
        }
        storage.write_json_atomic(self.path, data)

    def select(self, available: list[str]) -> str:
        with self._lock:
            return self.policy.select(available, self.rng)

    def record(self, style: str, latency_seconds: float | None) -> float:
        """Record the outcome of an alert. ``None`` means the user never came back in time."""
        reward = latency_reward(latency_seconds, self.tau_seconds)
        with self._lock:
            self.policy.update(style, reward)
            st = self.stats[style]
            st.alerts += 1
            if latency_seconds is None:
                st.timeouts += 1
            else:
                st.returns += 1
                st.latency_sum += latency_seconds
            self.save()
        return reward

    def summary(self) -> list[dict[str, Any]]:
        """One row per style, best estimate first."""
        est = self.policy.estimates()
        rows = []
        for name in STYLE_NAMES:
            st = self.stats[name]
            rows.append(
                {
                    "style": name,
                    "estimate": est[name],
                    "alerts": st.alerts,
                    "returns": st.returns,
                    "timeouts": st.timeouts,
                    "mean_latency": st.mean_latency,
                }
            )
        rows.sort(key=lambda r: (-(r["estimate"] if r["estimate"] == r["estimate"] else -1), r["style"]))
        return rows

    def favourite(self, min_alerts: int = 3) -> str | None:
        """The style currently believed best, once there is some evidence."""
        if sum(st.alerts for st in self.stats.values()) < min_alerts:
            return None
        est = {k: v for k, v in self.policy.estimates().items() if v == v}
        if not est:
            return None
        return max(est, key=lambda k: est[k])

    def reset(self) -> None:
        with self._lock:
            self.policy = make_policy(
                self.policy.name,
                STYLE_NAMES,
                self.policy.default_arm,
                getattr(self.policy, "discount", 1.0),
            )
            self.stats = {s: StyleStats() for s in STYLE_NAMES}
            self._other_policies = {}
            self.save()


def median_or_none(values: list[float]) -> float | None:
    return statistics.median(values) if values else None
