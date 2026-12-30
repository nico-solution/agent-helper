from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@contextmanager
def file_lock(path):
    """Hold an exclusive lock on <path>.lock (no-op if fcntl is unavailable)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if fcntl is None:
        yield
        return
    lock_path = p.with_name(p.name + ".lock")
    with lock_path.open("a+") as lf:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


def append_jsonl(path, record: dict) -> None:
    p = Path(path)
    line = json.dumps(record) + "\n"
    with file_lock(p):
        with p.open("a", encoding="utf-8") as f:
            f.write(line)
            f.flush()


def _load_json_unlocked(p: Path, default):
    if not p.exists():
        return default() if callable(default) else json.loads(json.dumps(default))
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return default() if callable(default) else json.loads(json.dumps(default))


def _atomic_write_json(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(p.parent), prefix=f".{p.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.flush()
        os.replace(tmp_name, p)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def read_json(path, default):
    p = Path(path)
    with file_lock(p):
        return _load_json_unlocked(p, default)


def update_json(path, default, fn):
    """Read, mutate via fn(data), and atomically write JSON under file_lock."""
    p = Path(path)
    with file_lock(p):
        data = _load_json_unlocked(p, default)
        result = fn(data)
        _atomic_write_json(p, data)
        return result
