import numpy as np
import pytest

from kingswalk import evalset, g1


def probes(f: int) -> list[str]:
    """The gold written as a model might phrase it (EVAL-PLAN §7)."""
    d = g1.FAULTS[f]
    return [f"Answer: IDV({f})", f"**Answer:** IDV({f})", f"Answer: {f}", f"Answer: Fault {f}",
            f"Answer: IDV {f} ({d})", f"Answer: **IDV({f})**.",
            f"The reactor signals point to IDV(11) at first, but the step in stream 4 says otherwise.\nAnswer: IDV({f})",
            f"Answer: IDV(3)\nOn reflection that fault is not in the list.\nAnswer: IDV({f})"]


@pytest.mark.parametrize("f", evalset.OBSERVABLE)
def test_reader_probes_score_one(f):
    assert all(g1.read_answer(t) == f for t in probes(f))


def test_reader_no_answer():
    assert g1.read_answer("I think it is IDV(4).") is None
    assert g1.read_answer(None) is None
    assert g1.read_answer("Answer: none of these") is None


def test_sign_test():
    assert g1.sign_test(0, 0) == 1.0
    assert g1.sign_test(5, 5) == 1.0
    assert g1.sign_test(10, 0) == pytest.approx(2 / 1024)
    assert g1.sign_test(2, 9) == g1.sign_test(9, 2) == pytest.approx(2 * 67 / 2048)


def test_decide_needs_gain_and_significance():
    y = np.arange(100) % 17 + 1
    s = y.copy()
    s[:10] = 0
    ls = y.copy()
    assert g1.decide(y, s, ls)["claim"] == "accuracy"  # +10 points, 10 wins 0 losses
    ls[:8] = 0
    assert g1.decide(y, s, ls)["claim"] == "explanation"  # +2 points


def test_prompt_lists_faults_and_loudest_signals():
    X = np.zeros((10, 52))
    X[:, 8] = 5.0  # reactor temperature
    X[:, 50] = np.linspace(-3, 3, 10)  # reactor cooling water valve, ramping
    t = g1.prompt(X, 170)
    assert "XMEAS(9) Reactor temperature: mean z +5.0" in t
    assert "XMV(10) Reactor cooling water flow valve" in t and "change over window +6.0" in t
    assert "IDV(3)" not in t and "IDV(20): Unknown" in t and "classifier" not in t
    assert "says: IDV(4) (confidence 0.83)" in g1.prompt(X, 170, 4, 0.834)
    assert len(g1.SIGNAL_NAMES) == len(g1.SIGNAL_TAGS) == 52
