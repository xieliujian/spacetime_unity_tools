# Unity功能脚手架生成系统使用说明

## 生成完整功能脚手架

```
/feature-scaffold DragonBattle
```

自动生成 `DragonBattleDefine.cs`、`DragonBattleModule.cs`、`DragonBattleHelper.cs`、`DragonBattlePanel.cs`，并注册到 `GameLauncher.cs`、`UIDefine.cs`、`UIDataTable.cs`。

---

## 根据Prefab生成UI脚本

```
/ui-script-generator AdventureBlendMainPanel
```

自动分析 `Assets/Resources/PanelUI/` 下的 Prefab，提取 Button、ScrollView、Toggle 等组件，生成序列化字段、事件注册和空的处理函数。

脚本输出到 `Assets/Script/UISript/{PanelName}/`（注意 UISript 拼写）。

如果脚本已存在，会提示三个选项：**覆盖 / 智能合并 / 取消**。

---

## 技能架构

```
feature-scaffold（主控）
    ├─ scaffold-generator     生成基础代码框架
    └─ ui-script-generator    分析Prefab生成UI代码
```

主控技能负责与用户沟通确认，子技能负责执行。两个子技能也可以独立调用。
