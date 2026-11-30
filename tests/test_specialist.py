import numpy as np

from kingswalk import specialist


def test_features_mean_std_slope():
    X = np.zeros((1, 5, 2))
    X[0, :, 0] = np.arange(5) * 2.0  # slope 2
    X[0, :, 1] = 3.0
    f = specialist.features(X)[0]
    assert np.allclose(f, [4, 3, np.std(np.arange(5) * 2.0), 0, 2, 0])


def test_separates_shifted_classes_and_is_deterministic():
    rng = np.random.default_rng(0)

    def make(n):
        y = np.repeat([1, 2, 4], n)
        X = rng.normal(size=(len(y), 8, 3))
        for i, f in enumerate([1, 2, 4]):
            X[y == f, :, i] += 2.0  # each class lifts its own signal
        return X, y

    X, y = make(30)
    a = specialist.Specialist().fit(X, y, classes=[1, 2, 4])
    b = specialist.Specialist().fit(X, y, classes=[1, 2, 4])
    Xt, yt = make(10)
    assert np.array_equal(a.W, b.W)
    assert (a.rank(Xt)[:, 0] == yt).mean() >= 0.95
    assert np.allclose(a.proba(Xt).sum(axis=1), 1)
