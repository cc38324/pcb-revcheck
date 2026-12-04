"""Small shared helpers for staged workbench outputs."""

from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import tomllib

from ..factory.evidence import demand


def read_data(path):
    text = Path(path).read_text(encoding="utf-8-sig")
    def nonfinite(token):
        raise ValueError(f"无效数值 {token}")
    if Path(path).suffix.lower() == ".toml":
        return tomllib.loads(text)
    def unique(pairs):
        out = {}
        for k, v in pairs:
            demand(k not in out, f"JSON 字段 {k} 重复")
            out[k] = v
        return out
    return json.loads(text, object_pairs_hook=unique, parse_constant=nonfinite)


def signature(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def write_data(path, obj, *, new=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x" if new else "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def address(base, path):
    demand(isinstance(path, str) and bool(path.strip()), "资料路径必须是非空字符串")
    p = Path(path)
    return (p if p.is_absolute() else base / p).resolve()


def relative_source(path, base):
    p,b=Path(path).resolve(),Path(base).resolve()
    return os.path.relpath(p,b) if p.drive.lower()==b.drive.lower() else str(p)


@contextmanager
def staged(output):
    output = Path(output)
    demand(not output.exists() and not output.is_symlink(), f"输出已存在 {output}")
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".eda-workbench-") as temp:
        t = Path(temp)
        yield t, output
