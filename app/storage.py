from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from typing import Any

# Session strings, API hashes and OAuth tokens live in these files.
SECRET_FILE_MODE = 0o600


def _backup_corrupt(path: str) -> None:
    """Keep a corrupt JSON file instead of silently overwriting it on the next save."""
    if not os.path.exists(path):
        return
    backup = f"{path}.corrupt"
    if os.path.exists(backup):
        backup = f"{path}.corrupt-{int(time.time())}"
    try:
        os.replace(path, backup)
        logging.warning("Повреждённый файл сохранён как %s", backup)
    except OSError as exc:
        logging.warning("Не удалось сохранить повреждённый файл %s: %s", path, exc)


def load_json(path: str, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return default
    except json.JSONDecodeError as exc:
        logging.warning("Не удалось прочитать %s: %s", path, exc)
        _backup_corrupt(path)
        return default
    except OSError as exc:
        # A transient read error must not rename the file away.
        logging.warning("Не удалось открыть %s: %s", path, exc)
        return default


def save_json_atomic(path: str, data: Any, mode: int = SECRET_FILE_MODE) -> None:
    """Write JSON through a temporary file so a crash cannot truncate the original."""
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(tmp_path, mode)
        except OSError:
            pass
        os.replace(tmp_path, path)
        try:
            os.chmod(path, mode)
        except OSError:
            pass
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
