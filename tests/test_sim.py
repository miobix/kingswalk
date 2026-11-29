import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from kingswalk import sim

SRC = Path(__file__).resolve().parent.parent / "sim"


@pytest.fixture(scope="session")
def tep(tmp_path_factory):
    found = os.environ.get("KINGSWALK_TEP_BIN") or shutil.which("tep")
    if found:
        return found
    if not shutil.which("gfortran"):
        if os.environ.get("CI"):
            pytest.fail("gfortran missing in CI")
        pytest.skip("no simulator binary and no gfortran")
    out = tmp_path_factory.mktemp("tep") / "tep"
    subprocess.run(["gfortran", "-std=legacy", "-O2", "-o", str(out),
                    str(SRC / "temain_mod.f"), str(SRC / "teprob.f")], check=True)
    return str(out)


def raw(tep, seed, samples, faults):
    return list(sim.raw_lines(seed, samples, faults, binary=tep))


def test_same_inputs_same_bytes(tep):
    a, b = raw(tep, 42, 50, [(4, 20)]), raw(tep, 42, 50, [(4, 20)])
    assert len(a) == 50 and a == b
    assert raw(tep, 43, 50, [(4, 20)]) != a


@pytest.mark.parametrize("fault", [1, 4, 6])
def test_fault_starts_after_onset_sample(tep, fault):
    onset = 20
    clean, faulty = raw(tep, 7, 30, []), raw(tep, 7, 30, [(fault, onset)])
    first_diff = next(i for i, (c, f) in enumerate(zip(clean, faulty), start=1) if c != f)
    assert first_diff == onset + 1


def test_records_shape_and_ground_truth(tep):
    rs = list(sim.records(3, 5, [(1, 2), (11, 4)], binary=tep))
    assert [r["sample"] for r in rs] == [1, 2, 3, 4, 5]
    assert all(len(r["xmeas"]) == 41 and len(r["xmv"]) == 11 for r in rs)
    assert [r["active_faults"] for r in rs] == [[], [], [1], [1], [1, 11]]
    assert rs[0]["time_ms"] == 180_000


def test_speed_paces_output(tep):
    start = time.monotonic()
    list(sim.records(1, 4, [], speed=180 / 0.05, binary=tep))
    assert time.monotonic() - start >= 0.2


@pytest.mark.parametrize("text", ["0", "21:5", "3:-1"])
def test_bad_fault_rejected(text):
    with pytest.raises(ValueError):
        sim.parse_fault(text)
