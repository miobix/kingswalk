import numpy as np

from kingswalk import evalset


def test_cut_drops_missing_and_late_alarms():
    x = np.arange(2 * 10 * 3, dtype=float).reshape(2, 10, 3)
    w = evalset.cut(np.concatenate([x, x]), np.array([3, 9, 0, 8]), 3)
    assert np.array_equal(w[0], x[0, 2:5])
    assert np.isnan(w[1]).all() and np.isnan(w[2]).all()
    assert np.array_equal(w[3], x[1, 7:10])


def test_cases_counts_misses_per_fault():
    win = np.zeros((4, 5, 2), np.float32)
    win[1, 3:] = np.nan  # alarm too late for w = 5, fine for w = 3
    b = {"fault": np.array([1, 1, 2, 3]), "run": np.array([1, 2, 1, 1]), "alarm": np.array([5, 9, 6, 7]),
         "alarm_win": win}
    c = evalset.cases({"tune": b}, "tune", 5, faults=[1, 2])
    assert c["y"].tolist() == [1, 2] and c["misses"] == {1: 1, 2: 0} and c["runs"] == {1: 2, 2: 1}
    assert len(evalset.cases({"tune": b}, "tune", 3, faults=[1, 2])["y"]) == 3


def test_loudest_floor_maps_signal_to_its_most_frequent_fault():
    def windows(sig, n):
        X = np.zeros((n, 4, 3))
        X[:, :, sig] = 2.0
        return X
    train = {"X": np.concatenate([windows(0, 3), windows(1, 2), windows(0, 1)]), "y": np.array([1] * 3 + [2] * 2 + [4])}
    test = {"X": np.concatenate([windows(0, 1), windows(1, 1), windows(2, 1)]), "y": np.array([1, 2, 4])}
    g = evalset.guess_floors(train, test, classes=[1, 2, 4])
    assert g["loudest"][:, 0].tolist() == [1, 2, 1]  # signal 2 never seen: ties broken by the prior
    assert g["loudest"][0].tolist() == [1, 4, 2]
    assert g["most_common"][:, 0].tolist() == [1, 1, 1]


def test_score_top1_top3_and_macro_f1():
    y = np.array([1, 1, 2, 2])
    ranked = np.array([[1, 2, 4], [2, 1, 4], [2, 1, 4], [4, 1, 2]])
    s = evalset.score(y, ranked, classes=[1, 2, 4])
    assert s["top1"] == 0.5 and s["top3"] == 1.0
    assert s["faults"][1] == {"n": 2, "top1": 0.5, "top3": 1.0, "distinct": 2}
    assert np.isclose(s["macro_f1"], (2 / 3 + 1 / 2 + 0) / 3)
