"""同步脚本只用本地合成归档验证，测试期间不访问网络."""

from __future__ import annotations

import importlib.util
import io
import tarfile
from pathlib import Path

import pytest

SHA = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture
def script():
    path = Path(__file__).parents[1] / "scripts" / "vendor_feishu.py"
    spec = importlib.util.spec_from_file_location("vendor_feishu", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def archive(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f"NousResearch-hermes-official-plugins-0123456/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def test_vendor_replaces_directory_and_drops_upstream_tests(script, tmp_path):
    dest = tmp_path / "_vendor" / "feishu"
    dest.mkdir(parents=True)
    (dest / "stale.py").write_text("removed upstream")
    source = archive(
        {
            "feishu/__init__.py": "from .register import register\n",
            "feishu/LICENSE": "MIT License\n",
            "feishu/cards/authz.py": "x = 1\n",
            "feishu/tests/test_feishu.py": "",
            "feishu/pytest.ini": "",
            "feishu/.gitignore": "",
            "feishu/__pycache__/adapter.cpython-311.pyc": "",
            "discord/__init__.py": "",
        }
    )
    written = script.vendor(source, SHA, dest)
    assert written == ["LICENSE", "__init__.py", "cards/authz.py"]
    assert sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()) == [
        "LICENSE",
        "VENDORED",
        "__init__.py",
        "cards/authz.py",
    ]
    assert (dest / "VENDORED").read_text() == f"repo={script.REPO}\nsha={SHA}\n"
    # 同一 sha 重跑结果不变
    assert script.vendor(source, SHA, dest) == written


def test_vendor_rejects_abbreviated_sha_and_missing_subdir(script, tmp_path):
    with pytest.raises(ValueError, match="40-character"):
        script.vendor(archive({"feishu/a.py": ""}), "5704038b05eb", tmp_path / "feishu")
    with pytest.raises(ValueError, match="not found"):
        script.vendor(archive({"discord/a.py": ""}), SHA, tmp_path / "feishu")
