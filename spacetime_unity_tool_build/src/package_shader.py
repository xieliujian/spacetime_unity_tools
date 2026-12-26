"""Jenkins Shader 打包入口。

用法（在模板仓库根目录执行）：
    python client/spacetime_unity_tools/spacetime_unity_tool_build/src/package_shader.py --project client/project --repo https://.../spacetime_game_template_res_standalone.git --repo-dir ../BuildRes --commit --push

直接以脚本方式运行时 ``sys.path[0]`` 就是 ``src``，因此无需再手工改写模块搜索
路径；真正的参数解析和打包逻辑位于 ``resource.shader_package``。
"""

from __future__ import annotations

from resource.shader_package import main

if __name__ == "__main__":
    raise SystemExit(main())
