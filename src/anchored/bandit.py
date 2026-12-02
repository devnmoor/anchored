"""Multi-armed bandit policies for choosing a prompt style.

Each prompt style is an arm. After an alert, the reward is derived from *return latency*,
the seconds between dismissing the alert and being back in your focus app (and staying there):

    reward = exp(-latency / tau)        latency = None (never came back) -> reward 0

Rewards live in [0, 1], which lets Thompson sampling use Beta posteriors with fractional
updates. An optional discount (< 1) fades old evidence toward the prior on every update, for
people whose response to a style drifts over time. In simulation (``anchored simulate``)
plain Thompson sampling did best, including when styles wear off with use, so the default
discount is 1.0.
"""

from __future__ import annotations

import math
import random
from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import Any


def latency_reward(latency_seconds: float | None, tau_seconds: float) -> float:
    if latency_seconds is None:
        return 0.0
    return math.exp(-max(0.0, latency_seconds) / tau_seconds)


class Policy(ABC):
    name: str = "policy"

    def __init__(self, arms: Sequence[str], default_arm: str) -> None:
        if default_arm not in arms:
            raise ValueError(f"default arm {default_arm!r} is not one of {list(arms)}")
        self.arms = list(arms)
        self.default_arm = default_arm

    def _check(self, available: Sequence[str]) -> list[str]:
        avail = [a for a in available if a in self.arms]
        if not avail:
            raise ValueError("no available arms")
        return avail

    @abstractmethod
    def select(self, available: Sequence[str], rng: random.Random) -> str: ...

    @abstractmethod
    def update(self, arm: str, reward: float) -> None: ...

    @abstractmethod
    def estimates(self) -> dict[str, float]:
        """Current estimate of each arm's mean reward (for display)."""

    @abstractmethod
    def to_dict(self) -> dict[str, Any]: ...

    @abstractmethod
    def load_dict(self, data: dict[str, Any]) -> None: ...


class ThompsonSampling(Policy):
    """Beta-Bernoulli Thompson sampling with fractional rewards and optional discounting.

    New users start from a weak prior that slightly favours the default style, so the first
    alerts are sensible but every style still gets tried early on.
    """

    name = "thompson"

    def __init__(
        self,
        arms: Sequence[str],
        default_arm: str,
        discount: float = 1.0,
        prior_strength: float = 2.0,
        default_bonus: float = 0.5,
    ) -> None:
        super().__init__(arms, default_arm)
        if not 0.0 < discount <= 1.0:
            raise ValueError("discount must be in (0, 1]")
        self.discount = discount
        half = prior_strength / 2.0
        self.prior = {a: [half + (default_bonus if a == default_arm else 0.0), half] for a in self.arms}
        self.alpha = {a: self.prior[a][0] for a in self.arms}
        self.beta = {a: self.prior[a][1] for a in self.arms}
        self.pulls = {a: 0 for a in self.arms}

    def select(self, available: Sequence[str], rng: random.Random) -> str:
        avail = self._check(available)
        samples = {a: rng.betavariate(self.alpha[a], self.beta[a]) for a in avail}
        return max(avail, key=lambda a: samples[a])

    def update(self, arm: str, reward: float) -> None:
        reward = min(1.0, max(0.0, reward))
        g = self.discount
        for a in self.arms:
            a0, b0 = self.prior[a]
            self.alpha[a] = a0 + g * (self.alpha[a] - a0)
            self.beta[a] = b0 + g * (self.beta[a] - b0)
        self.alpha[arm] += reward
        self.beta[arm] += 1.0 - reward
        self.pulls[arm] += 1

    def estimates(self) -> dict[str, float]:
        return {a: self.alpha[a] / (self.alpha[a] + self.beta[a]) for a in self.arms}

    def to_dict(self) -> dict[str, Any]:
        return {"alpha": self.alpha, "beta": self.beta, "pulls": self.pulls}

    def load_dict(self, data: dict[str, Any]) -> None:
        for a in self.arms:
            if a in data.get("alpha", {}):
                self.alpha[a] = float(data["alpha"][a])
                self.beta[a] = float(data["beta"][a])
                self.pulls[a] = int(data.get("pulls", {}).get(a, 0))


class UCB1(Policy):
    """Classic UCB1 (Auer et al., 2002). Tries each available arm once, default first."""

    name = "ucb1"

    def __init__(self, arms: Sequence[str], default_arm: str, c: float = math.sqrt(2)) -> None:
        super().__init__(arms, default_arm)
        self.c = c
        self.counts = {a: 0 for a in self.arms}
        self.sums = {a: 0.0 for a in self.arms}

    def select(self, available: Sequence[str], rng: random.Random) -> str:
        avail = self._check(available)
        untried = [a for a in avail if self.counts[a] == 0]
        if untried:
            return self.default_arm if self.default_arm in untried else untried[0]
        total = sum(self.counts[a] for a in avail)

        def score(a: str) -> float:
            n = self.counts[a]
            return self.sums[a] / n + self.c * math.sqrt(math.log(total) / n)

        return max(avail, key=score)

    def update(self, arm: str, reward: float) -> None:
        self.counts[arm] += 1
        self.sums[arm] += min(1.0, max(0.0, reward))

    def estimates(self) -> dict[str, float]:
        return {a: (self.sums[a] / self.counts[a] if self.counts[a] else 0.5) for a in self.arms}

    def to_dict(self) -> dict[str, Any]:
        return {"counts": self.counts, "sums": self.sums}

    def load_dict(self, data: dict[str, Any]) -> None:
        for a in self.arms:
            if a in data.get("counts", {}):
                self.counts[a] = int(data["counts"][a])
                self.sums[a] = float(data["sums"][a])


class Fixed(Policy):
    """Always the default style. Useful as a baseline, or to switch learning off."""

    name = "fixed"

    def select(self, available: Sequence[str], rng: random.Random) -> str:
        avail = self._check(available)
        return self.default_arm if self.default_arm in avail else avail[0]

    def update(self, arm: str, reward: float) -> None:
        return None

    def estimates(self) -> dict[str, float]:
        return {a: float("nan") for a in self.arms}

    def to_dict(self) -> dict[str, Any]:
        return {}

    def load_dict(self, data: dict[str, Any]) -> None:
        return None


class UniformRandom(Policy):
    """Picks uniformly at random. Only used as a simulator baseline."""

    name = "random"

    def select(self, available: Sequence[str], rng: random.Random) -> str:
        return rng.choice(self._check(available))

    def update(self, arm: str, reward: float) -> None:
        return None

    def estimates(self) -> dict[str, float]:
        return {a: float("nan") for a in self.arms}

    def to_dict(self) -> dict[str, Any]:
        return {}

    def load_dict(self, data: dict[str, Any]) -> None:
        return None


def make_policy(name: str, arms: Sequence[str], default_arm: str, discount: float = 1.0) -> Policy:
    if name == "thompson":
        return ThompsonSampling(arms, default_arm, discount=discount)
    if name == "ucb1":
        return UCB1(arms, default_arm)
    if name == "fixed":
        return Fixed(arms, default_arm)
    if name == "random":
        return UniformRandom(arms, default_arm)
    raise ValueError(f"unknown policy {name!r}")
