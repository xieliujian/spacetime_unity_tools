"""音效打包编排：收集 FMOD 银行并提交到资源仓库。

银行来源是工程内的 StreamingAssets/fmod 目录，由 FMOD Studio 构建后放入；
本脚本负责同步到资源仓库的 audio 目录、写出 bank_list.txt 并按需提交。
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

from resource.git_repo import commit_paths, ensure_repo, push

BANK_SUFFIX = ".bank"
DEFAULT_SOURCE = "client/art/fmod"
REPO_AUDIO_DIR = "audio"
BANK_LIST_NAME = "bank_list.txt"
DEFAULT_COMMIT_MESSAGE = "[Audio] 更新音效打包产物"

try:
    sys.stdout.reconfigure(encoding="utf-8")
except AttributeError:
    pass


@dataclass(frozen=True, slots=True)
class AudioPackageResult:
    """一次音效打包的结果摘要。"""

    output_dir: Path
    bank_count: int
    committed: bool
    pushed: bool


def collect_banks(source_dir: Path) -> list[Path]:
    """收集 FMOD 银行文件，同名银行只保留按路径排序后的第一个。"""
    is_source_exists = source_dir.is_dir()
    if not is_source_exists:
        return []

    collected: dict[str, Path] = {}
    for bank in sorted(source_dir.rglob("*" + BANK_SUFFIX)):
        is_file = bank.is_file()
        if not is_file:
            continue
        if bank.name not in collected:
            collected[bank.name] = bank

    return [collected[name] for name in sorted(collected)]


def write_bank_list(target_dir: Path, banks: list[Path]) -> Path:
    """写出银行清单，运行时按清单决定加载顺序。"""
    list_path = target_dir / BANK_LIST_NAME
    names = [bank.name for bank in banks]
    list_path.write_text("\n".join(names) + "\n", encoding="utf-8", newline="\n")
    return list_path


def package_audio(
    source_dir: Path,
    *,
    repo: str = "",
    repo_dir: Path | None = None,
    branch: str = "main",
    commit: bool = False,
    push_remote: bool = False,
    commit_message: str = "",
) -> AudioPackageResult:
    """把银行同步到资源仓库，并按需提交与推送。"""
    active_source = source_dir.resolve()
    banks = collect_banks(active_source)
    if not banks:
        print("[package_audio] 没有找到 bank 文件：{}".format(active_source))

    target_repo_dir: Path | None = None
    if repo:
        target_repo_dir = (repo_dir or Path("BuildRes")).resolve()
        ensure_repo(repo, target_repo_dir, branch)
        output_dir = target_repo_dir / REPO_AUDIO_DIR
    else:
        output_dir = (repo_dir or Path("BuildRes")).resolve() / REPO_AUDIO_DIR

    output_dir.mkdir(parents=True, exist_ok=True)
    for bank in banks:
        target = output_dir / bank.name
        target.write_bytes(bank.read_bytes())
        print("[package_audio] 同步 {}".format(bank.name))

    write_bank_list(output_dir, banks)

    committed = False
    pushed = False
    if commit:
        if target_repo_dir is None:
            raise ValueError("提交资源仓库需要同时提供 repo")
        message = commit_message or DEFAULT_COMMIT_MESSAGE
        committed = commit_paths(target_repo_dir, [REPO_AUDIO_DIR], message)
        print("[package_audio] 资源提交={}".format("已提交" if committed else "无改动"))
        if committed and push_remote:
            push(target_repo_dir, branch)
            pushed = True
            print("[package_audio] 资源仓库已推送")

    return AudioPackageResult(output_dir, len(banks), committed, pushed)


def main(argv: list[str] | None = None) -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="音效打包：同步 FMOD 银行到资源仓库")
    parser.add_argument("--source", default=DEFAULT_SOURCE, help="FMOD 银行源目录")
    parser.add_argument("--repo", default="", help="资源仓库地址")
    parser.add_argument("--repo-dir", default="BuildRes", help="资源仓库工作目录")
    parser.add_argument("--branch", default="main", help="资源仓库分支")
    parser.add_argument("--commit", action="store_true", help="提交资源仓库")
    parser.add_argument("--push", action="store_true", help="推送资源仓库")
    args = parser.parse_args(argv)

    source_dir = Path(args.source)
    repo_dir = Path(args.repo_dir) if args.repo_dir else None
    result = package_audio(
        source_dir,
        repo=args.repo,
        repo_dir=repo_dir,
        branch=args.branch,
        commit=args.commit,
        push_remote=args.push,
    )
    print("[package_audio] 完成：{} 个银行，输出 {}".format(result.bank_count, result.output_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
