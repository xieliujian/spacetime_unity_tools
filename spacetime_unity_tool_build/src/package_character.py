"""Jenkins 角色打包入口。

用法（在模板仓库根目录执行）：
    python client/spacetime_unity_tools/spacetime_unity_tool_build/src/package_character.py --project client/art/character --repo https://.../spacetime_game_template_res_standalone.git --repo-dir ../BuildRes --commit --push

角色工程先运行 ``ST.Core.CharacterZoutExporter.Export`` 把美术 FBX 导出为 zout 程序资源，
再运行 ``ST.Core.Builder.Build -BUILD_CHARACTER`` 打包角色 AssetBundle。直接以脚本方式运行时
``sys.path[0]`` 就是 ``src``，因此无需手工改写模块搜索路径；真正的参数解析和打包逻辑位于
``resource.character_package``。
"""

from __future__ import annotations

from resource.character_package import main

if __name__ == "__main__":
    raise SystemExit(main())
