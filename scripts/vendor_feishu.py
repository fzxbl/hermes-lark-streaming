"""把官方 feishu 插件在固定提交上的源码整目录同步到 hermes_lark_streaming/_vendor/feishu/.

用法: python scripts/vendor_feishu.py --sha <40 位提交号>

同一个 sha 重复运行结果完全相同；目标目录被整体替换，绝不手改其中文件，
本地改动只写在插件自己的模块里。
"""

from __future__ import annotations

import argparse
import io
import re
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

REPO = "https://github.com/NousResearch/hermes-official-plugins"
SUBDIR = "feishu"
DEST = Path(__file__).resolve().parents[1] / "hermes_lark_streaming" / "_vendor" / "feishu"
# 上游的测试与测试配置不随包发布
EXCLUDED = frozenset({"tests", "pytest.ini", ".gitignore"})
SKIPPED_PARTS = frozenset({"__pycache__"})
_SHA = re.compile(r"[0-9a-f]{40}")


def download(sha: str) -> bytes:
    """浅取这一个提交并导出 feishu/ 的 tar；用 git 取，代理和凭据沿用本机 git 配置."""
    with tempfile.TemporaryDirectory() as tmp:

        def git(*args: str) -> bytes:
            return subprocess.run(["git", "-C", tmp, *args], check=True, stdout=subprocess.PIPE).stdout

        git("init", "-q")
        git("fetch", "-q", "--depth", "1", REPO, sha)
        fetched = git("rev-parse", "FETCH_HEAD").decode().strip()
        if fetched != sha:
            raise ValueError(f"fetched {fetched}, expected {sha}")
        return git("archive", "--format=tar", "--prefix=src/", sha, SUBDIR)


def _relative(name: str) -> PurePosixPath | None:
    """归档成员在 feishu/ 下的相对路径；不属于同步范围时返回 None."""
    parts = PurePosixPath(name).parts
    # 归档顶层是一级前缀目录（git archive 的 src/ 或 GitHub tarball 的 <owner>-<repo>-<短 sha>/）
    if len(parts) < 3 or parts[1] != SUBDIR:
        return None
    relative = PurePosixPath(*parts[2:])
    if relative.parts[0] in EXCLUDED or SKIPPED_PARTS.intersection(relative.parts):
        return None
    return relative


def vendor(archive: bytes, sha: str, dest: Path = DEST) -> list[str]:
    """从 tar 归档（顶层一级目录下含 feishu/）替换 *dest*，返回写入的相对路径（已排序）."""
    if not _SHA.fullmatch(sha):
        raise ValueError(f"--sha must be a full 40-character lowercase commit id, got {sha!r}")
    written: list[str] = []
    with tempfile.TemporaryDirectory(dir=dest.parent if dest.parent.is_dir() else None) as tmp:
        staging = Path(tmp) / SUBDIR
        staging.mkdir()
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:*") as tar:
            for member in tar.getmembers():
                relative = _relative(member.name)
                if relative is None or member.isdir():
                    continue
                if not member.isfile() or ".." in relative.parts or relative.is_absolute():
                    raise ValueError(f"refusing archive member {member.name!r}")
                source = tar.extractfile(member)
                assert source is not None
                target = staging.joinpath(*relative.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(source.read())
                written.append(relative.as_posix())
        if not written:
            raise ValueError(f"{SUBDIR}/ not found in the archive for {sha}")
        (staging / "VENDORED").write_text(f"repo={REPO}\nsha={sha}\n", encoding="utf-8")
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            shutil.rmtree(dest)
        shutil.move(str(staging), dest)
    return sorted(written)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Vendor the official feishu plugin at a pinned commit")
    parser.add_argument("--sha", required=True, help="commit of NousResearch/hermes-official-plugins to vendor")
    args = parser.parse_args(argv)
    files = vendor(download(args.sha), args.sha)
    print(f"vendored {len(files)} files from {REPO}@{args.sha} into {DEST}")


if __name__ == "__main__":
    main()
