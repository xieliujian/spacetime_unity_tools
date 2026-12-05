"""Jenkins 资源打包入口。

用法：
    python package_res.py
    python package_res.py --config --shader --repo https://... --repo-dir ../BuildRes --commit --push
"""

from __future__ import annotations

import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from resource.res_package import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())

