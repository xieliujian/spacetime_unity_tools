"""Jenkins UI 打包入口。

用法（在模板仓库根目录执行）：
    python client/spacetime_unity_tools/spacetime_unity_tool_build/src/package_ui.py --project client/art/ui --repo https://.../spacetime_game_template_res_standalone.git --repo-dir ../BuildRes --commit --push

预制体上的面板组件由 UI 工程 Assets/EmptyScript 里的占位脚本绑定，运行时绑定项目工程
的真实脚本。直接以脚本方式运行时 ``sys.path[0]`` 就是 ``src``，因此无需手工改写模块
搜索路径；真正的参数解析和打包逻辑位于 ``resource.ui_package``。
"""

from __future__ import annotations

from resource.ui_package import main

if __name__ == "__main__":
    raise SystemExit(main())
