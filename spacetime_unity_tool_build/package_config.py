"""Jenkins 配置打包入口。

用法：
    python package_config.py --input design/table --output client/project/BuildRes/config
"""

from __future__ import annotations

import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from resource.config_package import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())

