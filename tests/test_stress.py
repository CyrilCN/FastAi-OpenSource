from types import SimpleNamespace

from app.stress import StressManager


class FakeContainer:
    def __init__(self, kwargs):
        self.id = "cid-" + kwargs["name"]
        self.labels = kwargs["labels"]
        self.status = "running"
        self.kwargs = kwargs

    def reload(self):
        pass

    def stop(self, timeout=10):
        self.status = "exited"

    def remove(self, force=False, v=False):
        self.status = "removed"


class FakeContainers:
    def __init__(self):
        self.items = {}
        self.runs = []

    def get(self, name):
        from docker.errors import NotFound

        if name not in self.items:
            raise NotFound("not found")
        return self.items[name]

    def run(self, **kwargs):
        container = FakeContainer(kwargs)
        self.items[kwargs["name"]] = container
        self.runs.append(kwargs)
        return container

    def list(self, all=False, filters=None):
        return [
            item
            for item in self.items.values()
            if item.labels.get("fastai.stress") == "1"
        ]


class FakeDocker:
    def __init__(self):
        self.client = SimpleNamespace(containers=FakeContainers())

    def image_exists(self, image):
        return image == "fastai/base:latest"

    def gpu_processes(self):
        return {}

    def invalidate_stress_cache(self):
        pass


class FakeGPU:
    def snapshot(self):
        return [
            {
                "index": index,
                "name": "Test GPU",
                "pci_bus": f"0000:0{index}:00.0",
                "temp": 30 + index,
                "util": 0,
                "power_w": 40,
                "power_limit_w": 250,
                "memory_used_mb": 0,
                "memory_total_mb": 24576,
            }
            for index in range(3)
        ]


class FakeIdle:
    def __init__(self):
        self.reserved = {}

    def is_reserved(self, index):
        return self.reserved.get(index, [])

    def assigned_to(self, index):
        return []

    def get_container(self, index):
        return None


def make_manager():
    settings = SimpleNamespace(
        stress_image="fastai/base:latest",
        stress_matrix_size=4096,
    )
    docker = FakeDocker()
    idle = FakeIdle()
    manager = StressManager(settings, None, docker, FakeGPU(), idle)
    return manager, docker, idle


def test_stress_uses_generic_pytorch_workload():
    manager, docker, _idle = make_manager()
    result = manager.start_one(1)
    assert result["started"] == [1]
    assert result["summary"]["running"] == 1
    run = docker.client.containers.runs[0]
    assert run["image"] == "fastai/base:latest"
    assert run["entrypoint"] == ["python3"]
    assert run["command"][:2] == ["-u", "-c"]
    assert "torch.mm" in run["command"][2]
    assert run["environment"]["STRESS_MATRIX_SIZE"] == "4096"
    assert run["labels"]["fastai.stress"] == "1"


def test_stress_start_all_skips_reserved_gpus_and_stop_cleans_up():
    manager, docker, idle = make_manager()
    idle.reserved = {2: [{"name": "tenant-a"}]}
    result = manager.start_all()
    assert result["started"] == [0, 1]
    assert any("GPU2" in item for item in result["errors"])
    assert result["summary"]["running"] == 2

    result = manager.stop_one(0)
    assert result["summary"]["running"] == 1
    assert docker.client.containers.items["fastai-stress-gpu0"].status == "removed"

    result = manager.stop_all()
    assert result["summary"]["running"] == 0
    assert all(
        item.status == "removed" for item in docker.client.containers.items.values()
    )
