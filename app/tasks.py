from __future__ import annotations

import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone


class Task:
    def __init__(self, kind: str, title: str):
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind
        self.title = title
        self.status = "running"
        self.created_at = time.time()
        self.updated_at = self.created_at
        self.logs: deque[str] = deque(maxlen=1200)
        self.current = 0
        self.total = 0
        self.message = "进行中"
        self.error = ""
        self._lock = threading.RLock()

    def _stamp(self) -> str:
        return datetime.now().strftime("%H:%M:%S")

    def log(self, line: str) -> None:
        with self._lock:
            for part in str(line).splitlines():
                if part.strip():
                    self.logs.append(f"[{self._stamp()}] {part.rstrip()}")
            self.updated_at = time.time()

    def progress(self, current: int, total: int) -> None:
        with self._lock:
            self.current = int(current)
            self.total = int(total)
            self.updated_at = time.time()

    def done(self, message: str = "完成") -> None:
        with self._lock:
            self.status = "done"
            self.message = message
            self.updated_at = time.time()
            self.logs.append(f"[{self._stamp()}] ✅ {message}")

    def fail(self, message: str) -> None:
        with self._lock:
            self.status = "failed"
            self.message = message
            self.error = message
            self.updated_at = time.time()
            self.logs.append(f"[{self._stamp()}] ❌ {message}")

    def as_dict(self) -> dict:
        with self._lock:
            return {
                "id": self.id,
                "kind": self.kind,
                "title": self.title,
                "status": self.status,
                "created_at": self.created_at,
                "updated_at": self.updated_at,
                "current": self.current,
                "total": self.total,
                "message": self.message,
                "error": self.error,
                "logs": list(self.logs),
            }


class TaskManager:
    def __init__(self, max_tasks: int = 50):
        self.max_tasks = max_tasks
        self._tasks: dict[str, Task] = {}
        self._lock = threading.RLock()

    def create(self, kind: str, title: str) -> Task:
        task = Task(kind, title)
        with self._lock:
            self._tasks[task.id] = task
            self._prune()
        return task

    def _prune(self) -> None:
        if len(self._tasks) <= self.max_tasks:
            return
        ordered = sorted(self._tasks.values(), key=lambda item: item.created_at)
        for old in ordered[: len(self._tasks) - self.max_tasks]:
            self._tasks.pop(old.id, None)

    def get(self, task_id: str) -> Task | None:
        return self._tasks.get(task_id)

    def list(self, limit: int = 20) -> list[dict]:
        with self._lock:
            values = sorted(self._tasks.values(), key=lambda item: item.created_at, reverse=True)
            return [task.as_dict() for task in values[:limit]]

    def run(self, kind: str, title: str, fn, *args, **kwargs) -> Task:
        task = self.create(kind, title)

        def runner() -> None:
            try:
                fn(task, *args, **kwargs)
            except Exception as exc:  # noqa: BLE001
                task.fail(str(exc))

        thread = threading.Thread(target=runner, name=f"task-{task.id}", daemon=True)
        thread.start()
        return task
