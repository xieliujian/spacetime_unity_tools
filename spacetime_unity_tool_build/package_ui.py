"""Jenkins UI 打包入口。

用法：
    python package_ui.py --project client/project --repo https://.../spacetime_game_template_res_standalone.git --repo-dir ../BuildRes --commit --push

工程要用游戏工程：UI prefab 上挂着 Game.* 脚本，只有游戏工程能解析这些脚本引用。
UI 资源目录 Assets/UI 通过外链指向 client/art/ui，缺失时打包脚本会自动补建目录联接。
"""

from __future__ import annotations

import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from resource.ui_package import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
