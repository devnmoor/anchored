import math
import random

import pytest

from anchored.bandit import UCB1, Fixed, ThompsonSampling, latency_reward, make_policy
from anchored.learning import StyleLearner
from anchored.styles import STYLE_NAMES, available_styles

ARMS = ["urgency", "specificity", "momentum"]


def test_latency_reward_shape():
    assert latency_reward(0, 60) == 1.0
    assert latency_reward(60, 60) == pytest.approx(math.exp(-1))
    assert latency_reward(None, 60) == 0.0
    assert latency_reward(10, 60) > latency_reward(30, 60)


@pytest.mark.parametrize("name", ["thompson", "ucb1"])
def test_policies_find_the_best_arm(name):
    rng = random.Random(0)
    policy = make_policy(name, ARMS, "urgency")
    means = {"urgency": 0.3, "specificity": 0.8, "momentum": 0.4}
    picks = []
    for _ in range(400):
        arm = policy.select(ARMS, rng)
        picks.append(arm)
        policy.update(arm, 1.0 if rng.random() < means[arm] else 0.0)
    late = picks[-100:]
    assert late.count("specificity") > 70


def test_thompson_respects_availability():
    rng = random.Random(1)
    p = ThompsonSampling(STYLE_NAMES, "urgency")
    for _ in range(50):
        assert p.select(["urgency", "momentum"], rng) in {"urgency", "momentum"}
    with pytest.raises(ValueError):
        p.select([], rng)


def test_thompson_prior_leans_to_default():
    p = ThompsonSampling(ARMS, "urgency")
    est = p.estimates()
    assert est["urgency"] > est["specificity"] == est["momentum"]


def test_discount_pulls_toward_prior():
    p = ThompsonSampling(ARMS, "urgency", discount=0.5)
    for _ in range(20):
        p.update("momentum", 1.0)
    # with heavy discounting the pseudo-counts stay bounded
    assert p.alpha["momentum"] < 4


def test_ucb1_tries_default_first_then_everything():
    p = UCB1(ARMS, "momentum")
    rng = random.Random(0)
    first = p.select(ARMS, rng)
    assert first == "momentum"
    p.update(first, 0.5)
    seen = {first}
    for _ in range(2):
        a = p.select(ARMS, rng)
        seen.add(a)
        p.update(a, 0.5)
    assert seen == set(ARMS)


def test_fixed_policy():
    p = Fixed(ARMS, "momentum")
    assert p.select(ARMS, random.Random()) == "momentum"
    assert p.select(["urgency"], random.Random()) == "urgency"


def test_social_style_needs_peers():
    assert "social" not in available_styles(0)
    assert "social" in available_styles(2)


def test_learner_persists_and_reloads(tmp_path):
    path = tmp_path / "learning.json"
    a = StyleLearner(path, rng=random.Random(0))
    a.record("momentum", 5.0)
    a.record("momentum", None)
    b = StyleLearner(path)
    st = b.stats["momentum"]
    assert (st.alerts, st.returns, st.timeouts) == (2, 1, 1)
    assert b.policy.pulls["momentum"] == 2
    rows = b.summary()
    assert {r["style"] for r in rows} == set(STYLE_NAMES)
    b.reset()
    assert StyleLearner(path).stats["momentum"].alerts == 0


def test_learner_keeps_other_policy_state(tmp_path):
    path = tmp_path / "learning.json"
    t = StyleLearner(path, policy_name="thompson")
    t.record("urgency", 1.0)
    u = StyleLearner(path, policy_name="ucb1")
    u.record("specificity", 2.0)
    again = StyleLearner(path, policy_name="thompson")
    assert again.policy.pulls["urgency"] == 1


def test_learner_survives_corrupt_state(tmp_path):
    path = tmp_path / "learning.json"
    path.write_text("{not json")
    learner = StyleLearner(path)
    assert learner.favourite() is None
