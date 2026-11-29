# 脚手架代码生成器 (Scaffold Generator)

## 技能描述

这是一个执行型子技能，专门负责生成Unity MMORPG功能模块的代码文件和注册。

**重要：此技能由 feature-scaffold 主技能调用，不应直接使用。**

## 输入参数

接收JSON格式的参数：
```json
{
  "functionName": "DragonBattle",
  "generateDefine": true,
  "generateModule": true,
  "generateHelper": true,
  "generatePanel": true
}
```

## 执行流程

### 1. 检查文件冲突

检查以下文件是否已存在：
- `Assets/Script/Define/{FunctionName}Define.cs`
- `Assets/Script/LogicModule/{FunctionName}Module/{FunctionName}Module.cs`
- `Assets/Script/LogicModule/{FunctionName}Module/{FunctionName}Helper.cs`
- `Assets/Script/UISript/{FunctionName}Panel/{FunctionName}Panel.cs`

如果文件已存在，立即停止并报告冲突。

### 2. 创建目录

```bash
mkdir -p Assets/Script/LogicModule/{FunctionName}Module
mkdir -p Assets/Script/UISript/{FunctionName}Panel
```

### 3. 生成代码文件

#### 3.1 {FunctionName}Define.cs

```csharp
namespace LR
{
    public class {FunctionName}Define
    {
    }
}
```

#### 3.2 {FunctionName}Module.cs

```csharp
using SoulEngine;

namespace LR
{
    public class {FunctionName}Module : ILogicModule
    {
        protected override void OnInit()
        {
        }

        protected override void OnReset()
        {
        }
    }
}
```

#### 3.3 {FunctionName}Helper.cs

```csharp
using SoulEngine;

namespace LR
{
    public static class {FunctionName}Helper
    {
    }
}
```

#### 3.4 {FunctionName}Panel.cs

```csharp
using SoulEngine;

namespace LR
{
    public class {FunctionName}Panel : AbstractPanel
    {
        public override void OnCreate()
        {
        }

        public override void OnOpen(object[] args)
        {
        }

        public override void OnClose()
        {
        }

        public override void OnDispose()
        {
        }
    }
}
```

### 4. 注册Module

在 `Assets/Script/Main/GameLauncher.cs` 中：
- 找到 `new AchievementModule(),` 这一行
- 在其后添加 `new {FunctionName}Module(),`

### 5. 注册UI

#### 5.1 UIDefine.cs

在 `Assets/Script/Table/Data/Define/UIDefine.cs` 中：
- 找到 `BagPanel,` 这一行
- 在其后添加：
```csharp
{FunctionName}Panel,              // {功能描述}
```

#### 5.2 UIDataTable.cs

在 `Assets/Script/LogicModule/UIModule/Data/UIDataTable.cs` 中：
- 找到 `AddPanelData(UIID.OptionMenuPanel, ...` 这一行
- 在其后添加：
```csharp
// {FunctionName}
AddPanelData(UIID.{FunctionName}Panel, typeof({FunctionName}Panel), "{FunctionName}Panel/{FunctionName}Panel", true, 0);
```

### 6. 生成报告

返回JSON格式的执行结果：
```json
{
  "success": true,
  "filesCreated": [
    "Assets/Script/Define/DragonBattleDefine.cs",
    "Assets/Script/LogicModule/DragonBattleModule/DragonBattleModule.cs",
    "Assets/Script/LogicModule/DragonBattleModule/DragonBattleHelper.cs",
    "Assets/Script/UISript/DragonBattlePanel/DragonBattlePanel.cs"
  ],
  "registrations": {
    "module": "GameLauncher.cs:350",
    "uiDefine": "UIDefine.cs:95",
    "uiDataTable": "UIDataTable.cs:144"
  },
  "prefabFound": false
}
```

## 错误处理

如果遇到错误，返回：
```json
{
  "success": false,
  "error": "文件已存在: DragonBattleModule.cs",
  "conflictFiles": [
    "Assets/Script/LogicModule/DragonBattleModule/DragonBattleModule.cs"
  ]
}
```

## 代码规范

**核心原则：只生成最基础的框架结构**

- ❌ 不添加任何业务逻辑
- ❌ 不预设任何字段
- ❌ 不假设任何依赖
- ❌ 不添加任何注释（除了注册时的功能描述）
- ✅ 只生成空的生命周期方法
- ✅ 只使用必需的using语句
- ✅ 严格遵循命名规范
