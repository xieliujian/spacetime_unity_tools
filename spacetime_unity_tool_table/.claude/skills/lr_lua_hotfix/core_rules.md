# Lua 热修复核心规则（精简版）

## ⚠️⚠️⚠️ 核心原则（必须理解）

**⚠️⚠️⚠️ 热修复是给旧版本客户端用的！**
- SVN diff 显示的是服务器端的代码变更
- 客户端没有更新前，运行的是**旧版本 C# 代码**
- 必须热修复旧版本的调用，让它执行新逻辑

**⚠️⚠️⚠️ 方法验证必须对比本地项目！**
- **旧版本 = 本地项目的 C# 代码**（不是 SVN 的 N-1 版本）
- **新版本 = SVN 目标版本的 C# 代码**
- 判断方法是否存在：检查**本地项目**的 C# 文件，不是 SVN 历史版本
- 本地项目有 → `hotfix_ex`，本地项目没有 → `local function`

**⚠️⚠️⚠️ 只能热修复已存在的方法！**
- `hotfix_ex` 只能修复**本地项目 C# 中已存在的方法**
- 新增的方法在 Lua 中定义为**本地函数**（`local function`）
- 不要用 `hotfix_ex` 注册不存在的方法

**⚠️⚠️⚠️ 禁止猜测！必须查看完整代码！**
- **绝对禁止猜测函数名**：看到改动在某一行，必须向前查找完整的函数定义
- **必须验证函数存在**：在 C# 源文件中确认函数签名，绝不能凭推测编造函数名
- **错误后果**：热修复注册不存在的方法会导致 `hotfix_ex` 失败，热修复完全不生效

**⚠️⚠️⚠️ 文件拆分规则（禁止合并）！**
- **一个 C# 类 = 一个 Lua 文件**（禁止将多个类合并到一个文件）
- 同一个 C# 类被多个版本改到 → 合并到同一个 Lua 文件
- 不同 C# 类 → 不同 Lua 文件（即使有依赖关系，使用导出/导入方式）

**⚠️⚠️⚠️ 已有 Lua 文件禁止多改！**
- 已存在 Lua 热修复文件时，**必须先读取完整内容**
- **只修改与 SVN diff 直接对应的部分**，其他代码一字不动
- ❌ **禁止"顺手优化"已有代码**（如简化变量、合并条件、重构逻辑）
- 判断标准：每一处改动都必须能在 SVN diff 中找到对应的 C# 变更
- 正确做法：对照 diff 逐行确认"这行改动对应 C# 的哪个变化"，无对应则不改

**⚠️⚠️⚠️ 追加模式优先！**
- C# 新增方法 A，但已有 Lua hotfix 修复了调用 A 的方法 B
- **优先在已有的 B hotfix 中追加 A 的逻辑**，而不是新建 local function A
- 例：C# 新增 `UpdateTipsText()`，已有 `RefreshViewInfo` hotfix 调用它
  - ❌ 错误：新建 `local function UpdateTipsText`，在 `RefreshViewInfo` hotfix 中调用
  - ✅ 正确：直接在已有的 `RefreshViewInfo` hotfix 末尾追加 `UpdateTipsText` 的逻辑
- 判断标准：如果新方法只被一个已有 hotfix 调用，直接追加到那个 hotfix

---

## ⚠️⚠️⚠️ 特殊规则优先级表（最高优先级）

**在执行任何步骤前，必须先检查以下特殊规则：**

| 类别识别 | 匹配规则 | 强制规则 |
|---------|---------|---------|
| **Module 类** | 类名以 `Module` 结尾 | ❌ **禁止修复 `OnInit`**<br>✅ **必须修复 `OnLuaInit` + `OnLuaClose`**<br>✅ OnLuaInit 只做注册，OnLuaClose 负责清理 |
| **Panel/Page 类** | 类名以 `Panel`/`Page` 结尾 | ⚠️ 构造函数不能调用 `self:ctor()`，必须手动复制原逻辑<br>⚠️ 通常是单例，用本地变量而非 Map<br>⚠️ AddDynamicCommand 是实例方法 |
| **配置表类** | 文件在 `Table/` 目录 | ✅ 新增字段不能用 `td.xxx`，必须用 `td.extend:GetXxx("字段名")` |
| **新增字段** | C# 新增了字段 `m_XXX` | ❌ **禁止用 `self.m_XXX`**（旧版本没有）<br>✅ **必须用本地变量存储**（单例）或 Map（多实例） |
| **VarList 操作** | 代码中有 `varList < value` | ❌ **禁止用 `varList:op_LessThan()`**<br>✅ **必须用 `varList:AddInt()` 等方法** |
| **扩展方法** | 调用 KernelExtend 方法 | ✅ **必须静态调用**：`CS.KernelExtend.方法名(kernel, ...)`<br>❌ 不能用 `kernel:方法名()` |
| **List.Sort** | 需要对 List 排序 | ❌ 不要用 `list:Sort(compareFunc)`<br>✅ 用选择排序直接操作 List |
| **DoTween 扩展** | 调用 `DOLocalMoveY` 等 | ⚠️ 可能无法直接调用，先保持原样<br>⚠️ 运行时报错再根据错误信息解决 |
| **Debug 日志** | C# `Debugger.Log` 等调用 | ✅ 一律省略，不转 Lua 代码 |
| **Lua 调试日志** | 生成的 Lua 代码 | ✅ **必须添加调试日志（默认注释掉）**<br>⚠️ **强制读取** `lua_hotfix_pattern.md` 第1144-1190行（详细规则和示例） |
| **nil 判断** | 补充默认参数的 nil 检查 | ✅ **必须换行写**，不能写成单行 |
| **默认参数** | C# 方法有默认参数 | ✅ **必须显式传入默认值**（Lua 不支持默认参数） |

---

## 检查清单模板

### 特殊规则检查
```
===== 特殊规则检查 =====
文件类型：Module / Panel / Page / 配置表 / 其他
适用规则：[列出适用的特殊规则]
是否遵循：✅ / ❌
===== 检查完成 =====
```

### 热修复新旧状态分析
```
===== 热修复新旧状态分析 =====

【文件分析】
文件：{FileName}.cs
- 改动类型：修改方法 / 新增方法 / 删除调用
- 旧版本状态：{方法名} 存在/不存在
- 热修复策略：
  - {方法名}：旧版本存在 → hotfix_ex 完全替换/追加 ✅
  - {新方法名}：旧版本不存在 → 定义为本地函数 ✅
  - {被删除的调用}：旧版本会执行 → 热修复被调用的方法 ✅

【强制检查】
- [ ] 是否理解"热修复是给旧版本客户端用的"？
- [ ] 是否区分了"已存在方法"和"新增方法"？
- [ ] 是否只对已存在的方法使用 hotfix_ex？
- [ ] 新增方法是否定义为本地函数？
- [ ] **是否在 C# 源文件中验证了函数名（禁止猜测）？**
- [ ] **是否检查了特殊规则优先级表？**
- [ ] **是否遵循了该类别的特殊规则？**

===== 检查完成 =====
```

### Lua 热修复规范检查
```
===== Lua 热修复规范检查 =====

【文件命名】
- 文件名：{lua_file_name}.lua
- 命名规范：✅ 小写+下划线 / ❌ 不符合

【文件路径】
- UI 类（Page/Panel）→ Assets/Script/Lua/hotfixs/uiscript/
- 逻辑模块类（Module/Strategy）→ Assets/Script/Lua/hotfixs/modules/

【代码格式】
- ✅ 使用 util.hotfix_ex 注册热修复
- ✅ 新增字段使用本地变量（Map 方式）
- ✅ 新增方法定义为 local function
- ✅ 使用 pcall 包裹执行

===== 检查完成 =====
```

---

## 方法状态判断表

| 方法状态 | 定义 | 热修复策略 | 示例 |
|---------|------|-----------|------|
| **旧版本存在，新版本修改** | 方法签名相同，实现改变 | `hotfix_ex` 完全替换或追加 | `NativeModule.SubmitData(string)` |
| **旧版本存在，新版本删除调用** | 方法还存在，但不再被调用 | 不需要热修复（或追加到其他地方） | - |
| **旧版本不存在，新版本新增** | 新方法 | **定义为本地函数**，直接调用 | `GetCrashNeedData()` |
| **旧版本调用，新版本删除调用** | 调用点被删除 | **热修复被调用的方法**，让它执行新逻辑 | `NativeModule.SubmitData(GetSubmitData())` |

---

## 常见 API 调用方式（快速参考）

### 扩展方法（必须静态调用）
```lua
-- ❌ 错误
kernel:GetString(objID, prop)

-- ✅ 正确
CS.KernelExtend.GetString(kernel, objID, prop)
CS.KernelExtend.GetInt(kernel, objID, prop)
CS.KernelExtend.AddDynamicCommand(kernel, cmdID, cb, 0)
CS.HelperExtend.SafeGetData(list, index)
```

### VarList 操作
```lua
-- ❌ 错误
varList:op_LessThan(value)

-- ✅ 正确
varList:AddInt(value)
varList:AddString(str)
varList:AddFloat(num)
```

### 新增字段存储
```lua
-- ❌ 错误（旧版本没有这个字段）
self.m_NewField = value

-- ✅ 正确（单例情况）
local s_NewFieldMap = {}
s_NewFieldMap[self] = value

-- ✅ 正确（多实例情况）
local s_NewFieldMap = {}
util.hotfix_ex(CS.LR.SomeClass, "SomeMethod", function(self)
    s_NewFieldMap[self] = value
end)
```

### 配置表新增字段
```lua
-- ❌ 错误
local value = td.newField

-- ✅ 正确
local value = td.extend:GetInt("newField")
local value = td.extend:GetString("newField")
```

---

## 代码模板

### 基础模板
```lua
function Hotfix_ClassName()
    -- CS.Debugger.LogError("[Hotfix_ClassName:init]")
    local util = require "util"
    xlua.private_accessible(CS.LR.ClassName)
    local m_Kernel = CS.SoulEngine.GameWorld.gameKernel

    -- 新增字段（旧版本不存在）
    local s_FieldMap = {}

    -- 新增方法（旧版本不存在，定义为本地函数）
    local function NewMethod(self, ...)
        -- CS.Debugger.LogError("[Hotfix_ClassName:NewMethod]")
        -- 实现
        -- CS.Debugger.LogError("[Hotfix_ClassName:NewMethod] end")
    end

    -- 热修复已存在的方法
    util.hotfix_ex(CS.LR.ClassName, "ExistingMethod", function(self, ...)
        -- CS.Debugger.LogError("[Hotfix_ClassName:ExistingMethod] ExistingMethod")
        -- 实现
    end)
end

pcall(Hotfix_ClassName)
```

### Module 类模板
```lua
-- Module 类必须修复 OnLuaInit 和 OnLuaClose
util.hotfix_ex(CS.LR.SomeModule, "OnLuaInit", function(self)
    -- CS.Debugger.LogError("[Hotfix_SomeModule:OnLuaInit] OnLuaInit")
    -- 只做注册，不做清理
    m_Kernel:RegisterRecHook("hookName", OnSomeCallback)
end)

util.hotfix_ex(CS.LR.SomeModule, "OnLuaClose", function(self)
    -- CS.Debugger.LogError("[Hotfix_SomeModule:OnLuaClose] OnLuaClose")
    -- 清理 OnLuaInit 中的注册
    m_Kernel:UnRegisterRecHook("hookName")
end)
```

---

**需要详细示例时，参考 `lua_hotfix_pattern.md`（完整版）**
