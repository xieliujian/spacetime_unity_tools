"""Jenkins 资源打包入口。

用法（在模板仓库根目录执行）：
    python client/spacetime_unity_tools/spacetime_unity_tool_build/src/package_res.py
    python client/spacetime_unity_tools/spacetime_unity_tool_build/src/package_res.py --config --shader --repo https://... --repo-dir ../BuildRes --commit --push

直接以脚本方式运行时 ``sys.path[0]`` 就是 ``src``，因此无需再手工改写模块搜索
路径；真正的参数解析和打包逻辑位于 ``resource.res_package``。
"""

from __future__ import annotations

from resource.res_package import main

if __name__ == "__main__":
    raise SystemExit(main())
