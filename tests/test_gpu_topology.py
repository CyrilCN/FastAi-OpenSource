from __future__ import annotations

import subprocess
import threading
import time

from app import gpu as gpu_module


SAMPLE = """
\tGPU0\tGPU1\tGPU2\tGPU3\tCPU Affinity\tNUMA Affinity\tGPU NUMA ID
GPU0\t X \tNV8\tNODE\tNODE\t0-95\t0\t\tN/A
GPU1\tNV8\t X \tNODE\tNODE\t0-95\t0\t\tN/A
GPU2\tNODE\tNODE\t X \tNV8\t0-95\t0\t\tN/A
GPU3\tNODE\tNODE\tNV8\t X \t0-95\t0\t\tN/A
"""


def fake_run(cmd, timeout=10, check=False, env=None):
    return subprocess.CompletedProcess(cmd, 0, SAMPLE, "")


def test_topology_parser(monkeypatch):
    monkeypatch.setattr(gpu_module, "run_cmd", fake_run)
    manager = gpu_module.GPUManager.__new__(gpu_module.GPUManager)
    manager._lock = threading.RLock()
    manager._topology_cache = None
    manager._topology_at = 0.0
    topo = manager.topology(force=True)
    assert topo["available"] is True
    assert topo["gpu_count"] == 4
    assert len(topo["matrix"]) == 4
    assert topo["matrix"][0][1] == "NV8"
    assert topo["matrix"][0][2] == "NODE"
    pairs = {(link["a"], link["b"]) for link in topo["nvlink_pairs"]}
    assert pairs == {(0, 1), (2, 3)}
    link = manager.link_between(2, 3)
    assert link and link["nvlink"] and link["nvlinks"] == 8
    link = manager.link_between(0, 2)
    assert link and not link["nvlink"]
    assert manager.best_pair([0, 2, 3]) == [2, 3]
    assert manager.recommended_pairs([0, 1, 2]) == [[0, 1]]
