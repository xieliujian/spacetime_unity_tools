"""FMOD Studio 工程构建的薄入口。

用法（在模板仓库根目录执行）：
    python client/spacetime_unity_tools/spacetime_unity_tool_build/src/build_fmod.py --project client/art/fmod/default/spacetime_game_template.fspro

直接以脚本方式运行时 ``sys.path[0]`` 就是 ``src``，因此无需再手工改写模块搜索路径；
真正的参数解析和构建逻辑位于 ``resource.fmod_build``。
"""

from __future__ import annotations

from resource.fmod_build import main

if __name__ == "__main__":
    raise SystemExit(main())
