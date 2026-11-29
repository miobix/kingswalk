import numpy as np

from kingswalk import detect


MIX = np.random.default_rng(99).normal(size=(52, 52)) / np.sqrt(52)


def normal_runs(rng, runs, n):
    noise = rng.normal(size=(runs, n, 52)) @ MIX
    return 10 + noise + 0.5 * np.roll(noise, 1, axis=1)


def test_p_values():
    p = detect.p_values(np.array([1.0, 2, 3, 4, np.nan]), np.array([0, 2.5, 4, 5, np.nan]))
    assert np.allclose(p, [5 / 5, 3 / 5, 2 / 5, 1 / 5, 1])


def test_first_alarm_needs_consecutive_alarms():
    a = np.zeros((3, 12), bool)
    a[0, [4, 5, 7, 8, 9]] = True  # samples 5-6 then 8-10
    a[1, 2:5] = True  # samples 3-5, before start
    a[2, 9:12] = True  # samples 10-12, at the end
    assert detect.first_alarm(a, 5).tolist() == [8, 0, 10]


def test_ledoit_wolf_matches_scikit_learn():
    t = np.arange(12.0)[:, None]
    x = np.sin(t * np.array([[0.7, 1.3, 2.9, 0.7]])) + np.array([[0, 0, 0, 0.3]]) * np.cos(t * 5.1)
    sklearn_1_8_0 = [[0.493933514098, 0.01666392321, 0.004401684924, 0.167099496479],  # shrinkage 0.6476
                     [0.01666392321, 0.500009151616, 0.002666123394, 0.047636441989],
                     [0.004401684924, 0.002666123394, 0.516517444802, 0.005572718143],
                     [0.167099496479, 0.047636441989, 0.005572718143, 0.511864825849]]
    assert np.allclose(detect.ledoit_wolf(x), sklearn_1_8_0, atol=1e-11)


def test_ledoit_wolf_shrinks_toward_scaled_identity():
    rng = np.random.default_rng(0)
    wide = rng.normal(size=(30, 50))
    s = detect.ledoit_wolf(wide)
    assert np.allclose(s, s.T) and np.linalg.eigvalsh(s).min() > 0
    assert np.linalg.matrix_rank(np.cov(wide, rowvar=False)) < 50
    tall = rng.normal(size=(20000, 5)) @ np.diag([1, 2, 3, 4, 5])
    assert np.allclose(detect.ledoit_wolf(tall), np.cov(tall, rowvar=False), atol=0.3)


def test_detectors_hold_alpha_and_catch_a_shift():
    rng = np.random.default_rng(1)
    det = detect.Detectors().fit(normal_runs(rng, 40, 150))
    cal = detect.Calibrated(det.scores(normal_runs(rng, 40, 150)))
    free = cal.alarms(det.scores(normal_runs(rng, 30, 150)))
    assert set(free) == {"PCA-SPE", "PCA-T2", "DPCA-SPE", "DPCA-T2", "MD", "MD-dyn", "Naive-D30", "MD+Naive-D30"}
    for name, a in free.items():
        assert 0.002 < a[:, detect.BURN_IN:].mean() < 0.03, name
    faulty = normal_runs(rng, 10, 150)
    faulty[:, 100:, 3] += 3
    alarms = cal.alarms(det.scores(faulty))
    assert alarms["MD"][:, 100:].mean() > 0.9 and alarms["MD+Naive-D30"][:, 100:].mean() > 0.9
    assert alarms["Naive-D30"][:, 100:130].mean() > 0.5
