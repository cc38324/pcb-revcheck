"""Small shared helpers for the standalone skill scripts."""

import hashlib
import json
import os
import shutil
from pathlib import Path


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON 重复字段 {key}")
        result[key] = value
    return result


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_object)


def write_json(path: Path, data, *, replace=False):
    with path.open("w" if replace else "x", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require_text(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip() or any(ord(c) < 32 for c in value):
        raise ValueError(f"{field} 需要非空、单行文字，且不能有前后空白")
    return value


def easyedatool(explicit: str | None = None) -> Path:
    setting = explicit or os.environ.get("EASYEDATOOL")
    if setting:
        found = shutil.which(setting)
    else:
        found = shutil.which("easyedatool")
        if found is None and os.name == "nt":
            local = Path("E:/project/EasyEdaTool/target/release/easyedatool.exe")
            if local.is_file():
                return local
    if not found:
        raise ValueError("找不到 EasyEdaTool，请用 --tool 指定或加入 PATH")
    return Path(found).resolve()
