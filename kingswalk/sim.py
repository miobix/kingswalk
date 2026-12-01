"""TEP simulator wrapper: runs the Fortran binary, emits one JSON record per 180 s sample."""

import argparse
import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator

SAMPLE_S = 180
BINARY = os.environ.get("KINGSWALK_TEP_BIN", "tep")


def parse_fault(text: str) -> tuple[int, int]:
    idv, _, onset = text.partition(":")
    fault, onset = int(idv), int(onset or 0)
    if not 1 <= fault <= 20 or onset < 0:
        raise ValueError(f"fault must be IDV 1-20 with onset >= 0, got {text!r}")
    return fault, onset


def raw_lines(seed: int, samples: int, faults: list[tuple[int, int]], binary: str = BINARY) -> Iterator[str]:
    if not 1 <= seed < 2**32 or samples < 1 or len(faults) > 20:
        raise ValueError("seed must be in [1, 2^32), samples >= 1, at most 20 faults")
    stdin = f"{seed} {samples} {len(faults)}\n" + "".join(f"{f} {o}\n" for f, o in faults)
    with subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        proc.stdin.write(stdin)
        proc.stdin.close()
        yield from proc.stdout
    if proc.returncode:
        raise RuntimeError(f"simulator exited with {proc.returncode}")


def records(seed: int, samples: int, faults: list[tuple[int, int]], speed: float = 0,
            plant_id: str = "p1", run_id: str | None = None, binary: str = BINARY) -> Iterator[dict]:
    """speed = simulated seconds per real second; 0 emits as fast as possible."""
    run_id = run_id or f"sim-{seed}-" + "-".join(f"{f}at{o}" for f, o in faults)
    start = time.monotonic()
    for line in raw_lines(seed, samples, faults, binary):
        values = line.split()
        sample = int(values[0])
        if speed:
            time.sleep(max(0.0, start + sample * SAMPLE_S / speed - time.monotonic()))
        yield {
            "plant_id": plant_id,
            "run_id": run_id,
            "sample": sample,
            "time_ms": sample * SAMPLE_S * 1000,
            "xmeas": [float(v) for v in values[1:42]],
            "xmv": [float(v) for v in values[42:53]],
            "active_faults": sorted(f for f, o in faults if sample > o),
        }


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.sim", description=__doc__)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--samples", type=int, default=480, help="180 s samples (480 = 24 h)")
    p.add_argument("--fault", type=parse_fault, action="append", default=[],
                   metavar="IDV[:ONSET]", help="active after sample ONSET is recorded; repeatable")
    p.add_argument("--speed", type=float, default=0, help="times real time; 0 = unpaced")
    p.add_argument("--plant-id", default="p1")
    p.add_argument("--run-id")
    p.add_argument("--kafka", metavar="BOOTSTRAP", help="publish to sensor.samples instead of printing JSON lines")
    a = p.parse_args(argv)
    rs = records(a.seed, a.samples, a.fault, a.speed, a.plant_id, a.run_id)
    if a.kafka:
        from kingswalk import stream

        stream.ensure_topic(a.kafka)
        producer = stream.Producer(a.kafka)
        n = stream.publish(rs, producer.send)
        producer.flush()
        print(f"published {n} samples for {a.plant_id}", file=sys.stderr)
        return
    for r in rs:
        sys.stdout.write(json.dumps(r) + "\n")
        if a.speed:
            sys.stdout.flush()


if __name__ == "__main__":
    main()
