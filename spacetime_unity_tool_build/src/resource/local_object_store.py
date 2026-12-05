"""本地磁盘对象存储，供没有远端存储时运行 config 任务和落盘产物。"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from ports.storage import PutObjectRequest, StoredObject


class LocalObjectStore:
    """把对象写入本地目录的内容寻址存储。

    参数：
        root: 存储根目录的绝对路径。

    返回：
        put 返回与请求一致的 StoredObject，read 返回对象字节。

    约束与副作用：
        只在 root 下创建 blobs/<sha256> 文件，不访问网络。
    """

    def __init__(self, root: Path) -> None:
        """保存存储根目录。"""
        if not isinstance(root, Path) or not root.is_absolute():
            raise ValueError("root 必须是绝对 Path")
        self._root = root

    @property
    def root(self) -> Path:
        """返回存储根目录。"""
        return self._root

    def put(self, request: PutObjectRequest) -> StoredObject:
        """写入不可变对象并返回持久引用。"""
        digest = hashlib.sha256(request.content).hexdigest()
        if digest != request.sha256:
            raise ValueError("对象内容摘要与请求不一致")

        target = self._root / request.key
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            existing_digest = hashlib.sha256(target.read_bytes()).hexdigest()
            if existing_digest != digest:
                raise ValueError(f"对象已存在且内容不同: {request.key}")
        else:
            temporary = target.with_name(target.name + ".tmp")
            temporary.write_bytes(request.content)
            os.replace(temporary, target)

        return StoredObject(request.key, digest, len(request.content))

    def read(self, key: str) -> bytes:
        """读取对象字节。"""
        path = self._root / key
        if not path.is_file():
            raise FileNotFoundError(path)
        return path.read_bytes()

