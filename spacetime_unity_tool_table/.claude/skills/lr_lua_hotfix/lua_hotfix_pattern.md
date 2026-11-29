# Lua 热修复格式规范

## ⚠️⚠️⚠️ 强制执行协议

### 核心原则（必须理解）

**⚠️⚠️⚠️ 热修复是给旧版本客户端用的！**
- SVN diff 显示的是服务器端的代码变更
- 客户端没有更新前，运行的是**旧版本 C# 代码**
- 必须热修复旧版本的调用，让它执行新逻辑

**⚠️⚠️⚠️ 只能热修复已存在的方法！**
- `hotfix_ex` 只能修复旧版本 C# 中**已存在的方法**
- 新增的方法在 Lua 中定义为**本地函数**（`local function`）
- 不要用 `hotfix_ex` 注册不存在的方法

**⚠️⚠️⚠️ 禁止猜测！必须查看完整代码！**
- **绝对禁止猜测函数名**：看到改动在某一行，必须向前查找完整的函数定义
- **必须验证函数存在**：在 C# 源文件中确认函数签名，绝不能凭推测编造函数名
- **错误案例**：2026-03-11 热修复中，凭猜测编造了 `OnLoginUploadInfo` 函数（实际不存在）
- **正确做法**：查看源码第 568 行，确认实际函数名是 `OnMainPlayerReady`

**⚠️⚠️⚠️ 为什么猜测会导致严重错误：**
- 热修复注册不存在的方法会导致 `hotfix_ex` 失败
- 热修复完全不生效，甚至可能报错
- 用户必须重新生成，浪费时间

---

## ⚠️⚠️⚠️ 特殊规则优先级表（最高优先级）

**在执行任何步骤前，必须先检查以下特殊规则：**

| 类别识别 | 匹配规则 | 强制规则 | 文档位置 |
|---------|---------|---------|---------|
| **Module 类** | 类名以 `Module` 结尾 | ❌ **禁止修复 `OnInit`**<br>✅ **必须修复 `OnLuaInit` + `OnLuaClose`**<br>✅ OnLuaInit 只做注册，OnLuaClose 负责清理 | OnInit 修复注意事项章节 |
| **Panel/Page 类** | 类名以 `Panel`/`Page` 结尾 | ⚠️ 构造函数不能调用 `self:ctor()`，必须手动复制原逻辑<br>⚠️ 通常是单例，用本地变量而非 Map<br>⚠️ AddDynamicCommand 是实例方法 | 错误5章节<br>错误3章节<br>常见注意事项第3条 |
| **配置表类** | 文件在 `Table/` 目录 | ✅ 新增字段不能用 `td.xxx`，必须用 `td.extend:GetXxx("字段名")` | 常见注意事项第6条 |
| **新增字段** | C# 新增了字段 `m_XXX` | ❌ **禁止用 `self.m_XXX`**（旧版本没有）<br>✅ **必须用本地变量存储**（单例）或 Map（多实例） | 错误2章节 |
| **VarList 操作** | 代码中有 `varList < value` | ❌ **禁止用 `varList:op_LessThan()`**<br>✅ **必须用 `varList:AddInt()` 等方法** | VarList 操作符重载章节 |
| **扩展方法** | 调用 KernelExtend 方法 | ✅ **必须静态调用**：`CS.KernelExtend.方法名(kernel, ...)`<br>❌ 不能用 `kernel:方法名()` | 常见注意事项第3条 |
| **List.Sort** | 需要对 List 排序 | ❌ 不要用 `list:Sort(compareFunc)`<br>✅ 用选择排序直接操作 List | 常见注意事项第4条 |
| **DoTween 扩展** | 调用 `DOLocalMoveY` 等 | ⚠️ 可能无法直接调用，先保持原样<br>⚠️ 运行时报错再根据错误信息解决 | 错误8章节 |
| **Debug 日志** | C# `Debugger.Log` 等调用 | ✅ 一律省略，不转 Lua 代码 | 常见注意事项第7条 |
| **Lua 调试日志** | 生成的 Lua 代码 | ✅ **必须添加调试日志**，方便测试和调试 | 常见注意事项第8条 |
| **nil 判断** | 补充默认参数的 nil 检查 | ✅ **必须换行写**，不能写成单行 | 常见注意事项第9条 |
| **默认参数** | C# 方法有默认参数 | ✅ **必须显式传入默认值**（Lua 不支持默认参数） | 常见注意事项第10条 |

**检查流程（强制执行）：**
```
1. 识别文件类型（看类名后缀、文件路径）
2. 查上表确认是否有特殊规则
3. 在"检查清单1"中增加对应项
4. 再执行后续步骤
```

**强制输出：**
```
===== 特殊规则检查 =====
文件类型：Module / Panel / Page / 配置表 / 其他
适用规则：[列出适用的特殊规则]
是否遵循：✅ / ❌
===== 检查完成 =====
```

---

### 执行步骤（严格顺序，禁止跳过任何步骤）

**步骤0：分析方法的新旧状态（强制）** → 对应 skill.md 的**检查清单1**

获取 SVN diff 后，必须对每个文件分析方法状态，输出以下检查清单：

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

**关键判断表格**：

| 方法状态 | 定义 | 热修复策略 | 示例 |
|---------|------|-----------|------|
| **旧版本存在，新版本修改** | 方法签名相同，实现改变 | `hotfix_ex` 完全替换或追加 | `NativeModule.SubmitData(string)` |
| **旧版本存在，新版本删除调用** | 方法还存在，但不再被调用 | 不需要热修复（或追加到其他地方） | - |
| **旧版本不存在，新版本新增** | 新方法 | **定义为本地函数**，直接调用 | `GetCrashNeedData()` |
| **旧版本调用，新版本删除调用** | 调用点被删除 | **热修复被调用的方法**，让它执行新逻辑 | `NativeModule.SubmitData(GetSubmitData())` |

**错误案例警示**：

❌ **错误**：看到删除调用，就认为不需要热修复
```csharp
// SVN diff 显示删除了调用
- NativeModule.SubmitData(GetSubmitData());
```
**后果**：旧版本客户端仍会执行 `SubmitData`，如果不热修复，会运行错误逻辑

❌ **错误**：试图热修复不存在的方法
```lua
util.hotfix_ex(CS.LR.NativeModule, "SubmitCrashData", function() ... end)
```
**后果**：`SubmitCrashData` 在旧版本 C# 中不存在，`hotfix_ex` 无法注册

✅ **正确**：新增方法定义为本地函数
```lua
local GetCrashNeedData = function(...) ... end  -- 本地函数
util.hotfix_ex(CS.LR.NativeModule, "SubmitData", function(roleID)
    local msg = GetCrashNeedData()  -- 调用本地函数
    CS.LR.NativeModule.OnEvent(...)
end)
```

---

## 常见错误案例

### 错误1：猜测方法名
```csharp
// diff 显示 @@ -86,6 +86,7 @@
// ❌ 错误：猜测方法名为 OnRefreshHitAimEffPosY
// ✅ 正确：执行 svn cat | sed -n '60,100p' → 找到实际方法 EnterWaterGunState
```

### 错误2：新增字段用 self.xxx 访问 ⚠️ 严重

**⚠️ 这是最容易犯的错误！必须深刻理解！**

**问题根源**：
- 热修复是给旧版本客户端用的
- SVN diff 显示的是**新版本代码**，新增了字段 `m_XXX`
- 旧版本客户端的 C# 类**根本没有这个字段**
- `self.m_XXX` 在旧版本中会是 `nil`，导致代码失效

**错误案例**（equip_strengthen_refine_page 热修复）：
```lua
-- ❌ 错误：m_Equip3DEffRoot 是 C# 新增的序列化字段，旧版本没有
util.hotfix_ex(CS.LR.EquipStrengthenRefinePage, "OnCreate", function(self)
    self:OnCreate()
    -- 旧版本 self.m_Equip3DEffRoot == nil！
    if self.m_Equip3DEffRoot ~= nil then
        self.m_Equip3DEffRoot:DOLocalMoveY(...)
    end
end)
```

**后果**：
- 旧版本客户端运行到 `self.m_Equip3DEffRoot` 时，得到 `nil`
- 整个新逻辑失效，功能不生效
- 用户必须重新生成热修复代码

**正确做法**：在 Lua 中用本地变量存储新增字段
```lua
-- ✅ 正确：用本地变量存储（单例情况）
local m_Equip3DEffRoot = nil
local m_CurrentEffId = 0

util.hotfix_ex(CS.LR.EquipStrengthenRefinePage, "OnCreate", function(self)
    self:OnCreate()
    -- 创建并存储到本地变量
    local go = CS.UnityEngine.GameObject("Equip3DEffRoot")
    go.transform:SetParent(self.transform, false)
    m_Equip3DEffRoot = go.transform

    if m_Equip3DEffRoot ~= nil then
        m_Equip3DEffRoot:DOLocalMoveY(...)
    end
end)
```

**关键判断**：
- ✅ **序列化字段**（`[SerializeField]`）：旧版本没有 → 用本地变量
- ✅ **运行时字段**：旧版本没有 → 用本地变量
- ✅ **新增局部变量**：只是临时值 → 用局部变量（连本地变量都不需要）

**判断表格**：

| 字段类型 | C# 定义 | 旧版本是否有 | Lua 存储方式 | 示例 |
|---------|---------|-------------|-------------|------|
| 序列化字段 | `[SerializeField] Transform m_XXX` | ❌ 没有 | 本地变量（单例）或 Map（多实例） | `local m_XXX = nil` |
| 运行时字段 | `private int m_YYY` | ❌ 没有 | 本地变量（单例）或 Map（多实例） | `local m_YYY = 0` |
| 局部变量 | `int currentId = 0` | ✅ 不适用 | 局部变量（方法内） | `local currentId = 0` |

### 错误3：过度使用 Map ⚠️ 中等

**问题**：误以为会有多个实例，使用 Map 存储，代码复杂化

**错误案例**：
```lua
-- ❌ 过度设计：EquipStrengthenRefinePage 是单例，不需要 Map
local m_Equip3DEffRootMap = {}
local m_CurrentEffIdMap = {}

util.hotfix_ex(CS.LR.EquipStrengthenRefinePage, "OnCreate", function(self)
    self:OnCreate()
    local go = CS.UnityEngine.GameObject("Equip3DEffRoot")
    m_Equip3DEffRootMap[self] = go.transform  -- 多此一举
    m_CurrentEffIdMap[self] = 0                -- 多此一举
end)
```

**正确做法**：判断是否为单例，直接用本地变量
```lua
-- ✅ 正确：UI Page 通常是单例，直接用本地变量
local m_Equip3DEffRoot = nil
local m_CurrentEffId = 0

util.hotfix_ex(CS.LR.EquipStrengthenRefinePage, "OnCreate", function(self)
    self:OnCreate()
    local go = CS.UnityEngine.GameObject("Equip3DEffRoot")
    m_Equip3DEffRoot = go.transform
    m_CurrentEffId = 0
end)
```

**何时需要 Map**：
- ❌ **UI Page/Panel**：通常是单例，不需要 Map
- ❌ **由 Page 创建的辅助类**：通常也是单例，不需要 Map
- ✅ **可能会多实例的类**：如 ItemCell、ListItem 等，需要 Map

**判断方法**：
- 查看 C# 代码，看这个类是否会被多次实例化
- 如果是 UI 相关的 Page/Panel，通常都是单例
- 如果不确定，可以先假设是单例，用本地变量；后续发现问题再改为 Map

### 错误4：随意移除原有的判断逻辑 ⚠️ 中等

**问题**：为了"简化代码"，移除了 SVN 中已有的判断逻辑

**错误案例**：
```lua
-- ❌ 错误：移除了 m_CurrentEffId 的判断
local configID = m_Kernel:GetString(self.m_SelectEquip, CS.LR.Prop.ConfigID)
local effid = self.m_EquipRareEffStart + CS.LR.ItemHelper.GetItemRare(configID)

-- 每次都移除旧效果，添加新效果（丢失了优化逻辑）
if self.m_EffectPid > 0 then
    m_EffectResourceModule:RemoveEffect(self.m_EffectPid)
end
self.m_EffectPid = m_EffectResourceModule:AddEffect(effid, m_Equip3DEffRoot)
```

**后果**：
- 每次 UpdateEquip 都重新创建效果，性能浪费
- 违背了 SVN 中原有的优化意图
- 可能导致视觉闪烁或其他问题

**正确做法**：保持原有逻辑
```lua
-- ✅ 正确：保留 SVN 中的判断逻辑
local configID = m_Kernel:GetString(self.m_SelectEquip, CS.LR.Prop.ConfigID)
local effid = self.m_EquipRareEffStart + CS.LR.ItemHelper.GetItemRare(configID)

-- 只在 effid 变化时才重新创建效果
if effid ~= m_CurrentEffId then
    if self.m_EffectPid > 0 then
        m_EffectResourceModule:RemoveEffect(self.m_EffectPid)
        self.m_EffectPid = 0
    end

    if m_Equip3DEffRoot ~= nil then
        self.m_EffectPid = m_EffectResourceModule:AddEffect(effid, m_Equip3DEffRoot)
        m_CurrentEffId = effid
    end
end
```

**核心原则**：
- ✅ **完全按照 SVN diff 理解逻辑**，不要擅自简化
- ✅ **保持原有的优化逻辑**，如判断、缓存等
- ✅ **如果不确定某个逻辑是否必要**，先保留，不要删除
- ❌ **不要为了"简化代码"而移除判断逻辑**

### 错误5：构造函数热修复中调用 self:ctor() ⚠️ 严重

**问题**：在构造函数（`.ctor`）的热修复中尝试调用原构造函数 `self:ctor()`

**错误案例**：
```lua
-- ❌ 错误：构造函数不能像普通方法那样调用
util.hotfix_ex(CS.LR.EquipStrengthenUIFlow, ".ctor", function(self, parent, avatarShow)
    self:ctor(parent, avatarShow)  -- 运行时报错：attempt to call a nil value (method 'ctor')

    -- 新增逻辑
    local go = CS.UnityEngine.GameObject("WeaponShowRoot")
    m_WeaponShowRoot = go.transform
end)
```

**错误信息**：
```
XLua.LuaException: attempt to call a nil value (method 'ctor')
```

**问题根源**：
- XLua 不支持在构造函数的热修复中调用原构造函数
- `self:ctor()` 方式只适用于普通方法，不适用于构造函数
- 构造函数是特殊的，不能像普通方法那样调用

**正确做法**：手动执行原构造函数的所有初始化逻辑
```lua
-- ✅ 正确：手动执行原构造函数的所有逻辑
util.hotfix_ex(CS.LR.EquipStrengthenUIFlow, ".ctor", function(self, parent, avatarShow)
    -- 手动执行原构造函数的所有初始化逻辑
    self.m_Kernel = CS.SoulEngine.GameWorld.gameKernel
    self.m_ParentPage = parent
    self.m_AvatarShow = avatarShow
    self.m_ParamReader = CS.LR.ParamReader()
    self.m_ShowExIDs = CS.System.Collections.Generic.List(CS.System.Int32)()
    self.m_TempEffectList = CS.System.Collections.Generic.List(CS.System.Int32)()
    self.m_RefineItemAvatarMap = CS.System.Collections.Generic.Dictionary(CS.System.String, CS.System.Int64)()
    self.m_StrengthenShowObj = CS.System.Collections.Generic.List(CS.SoulEngine.ObjectID)()
    self.m_EffectResourceModule = self.m_Kernel:GetModule(typeof(CS.LR.EffectResourceModule))

    -- 读取配置填充 m_RefineItemAvatarMap
    self.m_ParamReader:SetStr(CS.LR.TDConstTable.QueryString(CS.LR.ConstType.EquipRefinesStroneModel))
    while self.m_ParamReader:HasData() do
        local itemId = self.m_ParamReader:ReadString()
        local avatarId = self.m_ParamReader:ReadInt()
        local scale = self.m_ParamReader:ReadFloat()
        local scaleVal = CS.LR.LuaUtils.Enum2Int(scale * 100)
        local value = CS.LR.LuaUtils.Int64LeftShift(scaleVal, 32) + avatarId
        self.m_RefineItemAvatarMap:Add(itemId, value)
    end

    -- 新增逻辑
    local go = CS.UnityEngine.GameObject("WeaponShowRoot")
    go.transform:SetParent(self.m_AvatarShow.contextRoot, false)
    go.transform:DOLocalMoveY(0.3, 2):SetEase(CS.DG.Tweening.Ease.InOutSine):SetLoops(-1, CS.DG.Tweening.LoopType.Yoyo)
    m_WeaponShowRoot = go.transform
end)
```

**关键步骤**：
1. ✅ **查看原构造函数的完整实现**（`svn cat -r N 文件 | sed -n '起始行,结束行p'`）
2. ✅ **手动复制所有初始化逻辑**到热修复的构造函数中
3. ✅ **在末尾添加新增逻辑**
4. ❌ **绝对不能调用 `self:ctor()`**

**为什么这样做**：
- 构造函数是创建对象时自动调用的特殊方法
- XLua 的热修复机制不支持在构造函数中调用原构造函数
- 必须完全重写构造函数的逻辑，包括原有的和新增的

### 错误6：猜测命名空间 ⚠️ 中等

**⚠️ 这是极其危险的错误！会导致运行时找不到类型！**

**问题**：在没有验证的情况下，猜测类型的命名空间

**错误案例**：
```lua
-- ❌ 错误：猜测 ParamReader 在 SoulEngine 命名空间
self.m_ParamReader = CS.SoulEngine.ParamReader()  -- 运行时报错：No such type
```

**错误信息**：
```
XLua.LuaException: No such type: SoulEngine.ParamReader
```

**错误根源**：
- 没有查看 C# 源文件中的命名空间
- 没有检查 `using` 语句
- 凭空猜测命名空间

**正确做法**：先检查命名空间，再使用
```lua
-- ✅ 正确：ParamReader 在 LR 命名空间
self.m_ParamReader = CS.LR.ParamReader()
```

**如何检查命名空间**：
1. **查看 C# 文件顶部**：
   ```csharp
   using xxx;
   using yyy;

   namespace LR  // ← 找到这里！
   {
       public class ParamReader { ... }
   }
   ```

2. **搜索项目中类型的定义**：
   ```bash
   grep -rn "class ParamReader" Assets/Script --include="*.cs"
   ```

3. **查看类文件的 using 语句**：
   - 如果类定义在 `Assets/Script/xxx` 下，通常命名空间是 `LR`
   - 如果类定义在 `Assets/LingRen/Script` 下，通常命名空间是 `SoulEngine`

**常见命名空间规则**：
| 文件位置 | 命名空间 | 示例类型 |
|---------|---------|---------|
| `Assets/Script/` | `LR` | `ParamReader`, `EquipHelper`, `ItemHelper` |
| `Assets/LingRen/Script/` | `SoulEngine` | `Kernel`, `VarList`, `ObjectID` |
| `Assets/Plugins/Engine/` | `SoulEngine` | 引擎核心类型 |

**核心原则**：
- ❌ **绝对禁止猜测命名空间**
- ✅ **必须先验证，再使用**
- ✅ **不确定时，先搜索或查看源文件**

### 错误7：使用不存在的 LuaUtils 方法 ⚠️ 中等

**问题**：假设 `CS.LR.LuaUtils` 中有某些方法（如 `Int64LeftShift`, `Int64RightShift`），但实际不存在

**错误案例**：
```lua
-- ❌ 错误：假设有 Int64LeftShift 方法
local value = CS.LR.LuaUtils.Int64LeftShift(scaleVal, 32) + avatarId

-- ❌ 错误：假设有 Int64RightShift 方法
local scaleVal = CS.LR.LuaUtils.Int64RightShift(config, 32)
```

**错误信息**：
```
XLua.LuaException: attempt to call a nil value (field 'Int64LeftShift')
```

**错误根源**：
- 没有验证方法是否存在
- 凭空猜测 API

**正确做法**：根据场景选择合适的方式

**方式1：使用数学运算替代位运算**（推荐用于大位移）
```lua
-- ✅ 适用于大位移（如 32 位）：使用数学运算
-- C#: ((long)scaleVal << 32) | avatarId
-- Lua: 左移32位 = 乘以 2^32
local value = scaleVal * 4294967296 + avatarId  -- 2^32 = 4294967296

-- C#: config >> 32
-- Lua: 右移32位 = 除以 2^32
local scaleVal = config / 4294967296
```

**方式2：使用 Lua 5.3+ 位运算操作符**（推荐用于小位移和状态位）
```lua
-- ✅ 适用于小位移和状态位检查：使用位运算操作符
-- C#: lightState >> curIndex
local lightPosRightData = lightState >> curIndex

-- C#: lightPosRightData & 1
local lightPosState = lightPosRightData & 1

-- 实际项目案例：soul_card_module.lua
local function CheckBitState(state, index)
    local shifted = state >> index
    local bitValue = shifted & 1
    return bitValue == 1
end
```

**C# 位运算到 Lua 对照表**：

| C# 操作 | Lua 数学运算（大位移） | Lua 位运算（小位移） | 说明 |
|---------|---------------------|------------------|------|
| `x << n` | `x * 2^n` | `x << n` | 左移 n 位 |
| `x >> n` | `x / 2^n` | `x >> n` | 右移 n 位 |
| `x \| y` | `x + y`（位数不重叠时）| `x \| y` | 按位或 |
| `x & y` | 不适用 | `x & y` | 按位与 |
| `x ^ y` | 不适用 | `x ~ y` | 按位异或 |
| `~x` | 不适用 | `~x` | 按位取反 |

**示例**：
```csharp
// C# 代码
long value = ((long)scaleVal << 32) | avatarId;
long scaleVal = value >> 32;
int lightState = 0b10110;  // 二进制状态位
bool isLit = (lightState & (1 << index)) != 0;
```

```lua
-- Lua 代码（方式1：数学运算，适用于大位移）
local value = scaleVal * 4294967296 + avatarId  -- 左移32位 + 或
local scaleVal = value / 4294967296              -- 右移32位

-- Lua 代码（方式2：位运算，适用于小位移和状态位）
local lightState = 0x16  -- 0b10110
local isLit = (lightState & (1 << index)) ~= 0
```

**关键原则**：
- ❌ **不要假设存在某个工具方法**
- ✅ **大位移（≥16位）用数学运算**（更简单、更可靠）
- ✅ **小位移和状态位用 Lua 5.3+ 位运算操作符**（更直观、性能更好）
- ✅ **项目实际使用**：`soul_card_module.lua` 使用位运算处理魂炎状态位

### 错误8：未经验证就猜测 API 不能用 ⚠️ 中等

**⚠️ 这是最危险的错误！会导致过度修改或错误修改！**

**问题**：遇到不确定的 API 调用时，凭猜测认为"不能用"，然后瞎改

**错误案例**：
```lua
-- 原代码：不确定 DoTween 扩展方法是否能用
go.transform:DOLocalMoveY(0.3, 2)

-- ❌ 错误：凭猜测认为"不能用"，擅自修改或删除
-- 方案1：用复杂的静态方法替代
CS.DG.Tweening.DOTween.To(...)  -- 过度复杂

-- 方案2：直接删除功能
local pos = go.transform.localPosition
pos.y = 0.3
go.transform.localPosition = pos  -- 丢失了动画功能
```

**正确做法**：先保持原样，让实际运行来验证
```lua
-- ✅ 正确：保持原样，让运行时报错
go.transform:DOLocalMoveY(0.3, 2)

-- 如果运行时报错，再根据具体错误信息解决
-- 可能的解决方案：
-- 1. 扩展方法需要特殊配置
-- 2. 使用其他替代方案
-- 3. 暂时跳过这个功能
```

**核心原则**：
- ❌ **绝对禁止凭猜测修改代码**
- ❌ **不要假设某个 API 不能用**
- ✅ **先保持原样，让实际运行来验证**
- ✅ **根据实际错误信息再解决**
- ✅ **如果不确定，先跳过，等报错再说**

**为什么这样做**：
1. **避免过度修改**：可能 API 实际上是可以用的
2. **避免错误修改**：猜测的解决方案可能是错的
3. **节省时间**：先运行，根据实际错误再决定
4. **保持功能完整**：不丢失原有功能

**处理流程**：
```
遇到不确定的 API
    ↓
先保持原样，生成代码
    ↓
实际运行测试
    ↓
如果报错 → 根据具体错误信息解决
如果正常 → 不需要修改
```

**记住**：
- **运行时的错误信息是最准确的**
- **猜测往往是错的**
- **不要为了"避免错误"而提前修改**

---

## ⚠️ DoTween 扩展方法问题（待验证）

**问题描述**：
DoTween 的扩展方法（如 `DOLocalMoveY`、`DOKill`）在 XLua 中可能无法直接调用。

**涉及代码位置**：
```lua
-- equip_strengthen_refine_page.lua
-- 第 26 行：m_Equip3DEffRoot:DOLocalMoveY(...)
-- 第 61 行：self.m_ItemIcon.transform.parent:DOKill()
-- 第 66 行：m_Equip3DEffRoot:DOKill()

-- equip_strengthen_ui_flow.lua
-- 第 39 行：go.transform:DOLocalMoveY(0.3, 2):SetEase(...)
-- 第 93 行：tf:DOKill()
-- 第 147 行：m_WeaponShowRoot:DOKill()
```

**当前处理方式**：
- ✅ 已跳过所有 DoTween 相关代码
- ✅ 用注释标记了需要验证的位置
- ⚠️ 需要在实际运行时测试 DoTween 是否可用

**可能的解决方案**（如果运行时报错）：
1. **使用 DoTween 静态 API**：
   ```lua
   CS.DG.Tweening.DOTween.To(...)
   CS.DG.Tweening.DOTween.Kill(transform)
   ```

2. **简化实现**（如果动画不是必需）：
   ```lua
   -- 直接设置位置，不用动画
   local pos = transform.localPosition
   pos.y = 0.3
   transform.localPosition = pos
   ```

3. **检查 XLua 配置**：可能需要配置才能支持扩展方法

**后续步骤**：
1. 先运行测试，看是否报错
2. 如果报错，根据具体错误信息选择解决方案
3. 如果不报错，则 DoTween 可正常使用

### 错误9：热修复不存在的方法
```lua
-- ❌ 错误：SubmitCrashData 是新方法
util.hotfix_ex(CS.LR.NativeModule, "SubmitCrashData", function() end)

-- ✅ 正确：定义为本地函数
local SubmitCrashData = function() end
util.hotfix_ex(CS.LR.NativeModule, "SubmitData", function(self)
    SubmitCrashData()
end)
```

### 错误10：MsgBox 回调处理
```lua
-- ❌ 错误：okCallback: () => {} 无法直接转换
CS.LR.MsgBox.S:Show(title, content, true, nil, function() end)  -- Lua 5.1 不支持

-- ✅ 正确：使用第5个参数
CS.LR.MsgBox.S:Show(title, content, true, nil, function()
    self.m_Module:SendSubmit()
end)
```

---

## 步骤2：输出检查清单（强制）→ 对应 skill.md 的检查清单2

生成任何代码前，必须输出以下内容：

```
===== Lua 热修复规范检查 =====

【文件命名规范】
- C# 类名：{ClassName}
- Lua 文件名：{class_name}.lua ✅ (PascalCase → snake_case)

【文件路径规范】
- 文件类型：Module/UI
- 存放路径：hotfixs/modules/ 或 hotfixs/uiscript/ ✅

【代码格式规范】
- 包装函数：function Hotfix_{ClassName}() ✅
- util 引入：local util = require "util" ✅
- 私有访问：xlua.private_accessible(CS.LR.{ClassName}) ✅
- m_Kernel 缓存：local m_Kernel = CS.SoulEngine.GameWorld.gameKernel ✅
- 结尾格式：-- Hotfix_{ClassName}() 后跟 pcall(Hotfix_{ClassName}) ✅

【热修复方法】
- 方法名：{MethodName}
- 修复类型：修改现有方法/完全替换/追加逻辑
- 使用API：util.hotfix_ex (统一使用) ✅

===== 检查完成 =====
```

**步骤3：对照模板生成代码**
- 使用下方"文件结构模板"章节的标准模板
- 禁止使用其他格式

**步骤4：语法检查**
- 用 Python luaparser 检查生成的代码

### 如果未输出检查清单

如果 AI 在生成代码前没有输出上述检查清单，说明 AI 跳过了规范，生成的代码可能有误，需要重新生成。

---
## 文件结构模板

```lua
function Hotfix_{ClassName}()
	local util = require "util"
	xlua.private_accessible(CS.LR.{ClassName})
	local m_Kernel = CS.SoulEngine.GameWorld.gameKernel  -- 统一用此缓存，不用 self.m_Kernel
	-- 按需引入模块
	-- local m_XxxModule = m_Kernel:GetModule(typeof(CS.LR.XxxModule))
	-- 按需声明枚举
	-- local SomeEnum = CS.LR.SomeEnumType.__CastFrom(数字)

	util.hotfix_ex(CS.LR.{ClassName}, "方法名", function(self, 参数...)
		-- 新增逻辑 or 替换逻辑
		self:方法名(参数...)  -- 调用原方法（如需要）
	end)
end

-- Hotfix_{ClassName}()   -- 注释掉的调用行（保留，供调试用）
pcall(Hotfix_{ClassName})
```

## 核心 API 对照

| C# 写法 | Lua 写法 |
|--------|--------|
| `m_Kernel.GetModule<XxxModule>()` | `m_Kernel:GetModule(typeof(CS.LR.XxxModule))` |
| `m_Kernel.AddDynamicCommand(CommandID.Xxx, cb)` | `CS.KernelExtend.AddDynamicCommand(m_Kernel, CS.LR.CommandID.Xxx, cb, 0)`（扩展方法，全局命名空间；`prior=0` 为默认值必须显式传） |
| `"UI_XXX".ToLanguage()` | `CS.LR.TDLanguageTable.Get("UI_XXX")` |
| `"fmt".ToLanguageF(a, b)` | `CS.LR.TDLanguageTable.GetFormat("fmt", a, b)` |
| `VarList.AllocAutoVarList()` | `CS.SoulEngine.VarList.AllocAutoVarList()` |
| `FloatMessage.S.ShowError(str)` | `CS.LR.FloatMessage.S:ShowError(str)` |
| `(EnumType)数字` | `CS.LR.EnumType.__CastFrom(数字)`，**唯一正确写法** |
| `(int)enumValue` | `CS.LR.LuaUtils.Enum2Int(CS.LR.EnumType.Value)`，**唯一正确写法，不用 `tonumber()`，不用 `CS.System.Convert.ToInt32()`** |
| `list.SafeGetData(index)` | `CS.LR.HelperExtend.SafeGetData(list, index)`（扩展方法） |
| `typeof(T)` | `typeof(CS.LR.T)` |
| `root.GetComponent<T>()` | `root:GetComponent(typeof(CS.LR.T))` |
| `root.gameObject.AddComponent<T>()` | `root.gameObject:AddComponent(typeof(CS.LR.T))` |
| `varList.count` | `varList.count`（属性，不加括号） |
| `varList.GetInt64(i)` | `varList:GetInt64(i)` |
| `UIModule.S.OpenPanel(UIID.xxx, ...)` | `CS.LR.UIModule.S:OpenPanel(CS.LR.UIID.xxx, ...)` |
| `null` | `nil` |
| `for (int i=0; i<n; i++)` | `for i=0, n-1 do ... end` |

### VarList 操作符重载（重要）

**⚠️ 重要说明：不要在 Lua 中使用 VarList 操作符重载！**

**问题根源**：
- `AllocAutoVarList()` 返回的是 `IVarList` 接口
- `operator <` 和 `operator >` 定义在 `VarList` 类上，不在 `IVarList` 接口上
- XLua 无法在接口实例上调用类的方法
- 尝试调用 `varList:op_LessThan(value)` 会报错：`attempt to call a nil value (method 'op_LessThan')`

**❌ 错误做法**：
```lua
-- ❌ 错误：IVarList 接口没有 op_LessThan 方法
local varList = CS.SoulEngine.VarList.AllocAutoVarList()
varList = varList:op_LessThan(10):op_LessThan(20)  -- 运行时报错！

-- ❌ 错误：bool 值也没有对应的 operator <
varList = varList:op_LessThan(notShowRefineEff)  -- 运行时报错！
```

**✅ 正确做法**：使用 `AddBool()`, `AddInt()`, `AddString()` 等方法
```lua
-- ✅ 正确：使用 AddBool/AddInt/AddString 等方法
local varList = CS.SoulEngine.VarList.AllocAutoVarList()
varList:AddBool(notShowRefineEff)  -- 添加 bool 值
varList:AddInt(10)                  -- 添加 int 值
varList:AddString("text")           -- 添加 string 值
```

**完整方法列表**（来自 VarList.cs）：
```csharp
public void AddBool(bool value)
public void AddInt(int value)
public void AddInt64(long value)
public void AddFloat(float value)
public void AddDouble(double value)
public void AddString(string value)
public void AddObject(ObjectID value)
public void AddBinary(byte[] value)
public void AddVarList(IVarList value)
public void AddVar(Var value)
```

**Lua 示例**：
```lua
-- C# 代码
VarList list = VarList.AllocAutoVarList() < 10 < 20 < 30;

-- ❌ 错误的 Lua 转换
local list = CS.SoulEngine.VarList.AllocAutoVarList()
list = list:op_LessThan(10):op_LessThan(20):op_LessThan(30)  -- 会报错！

-- ✅ 正确的 Lua 转换
local list = CS.SoulEngine.VarList.AllocAutoVarList()
list:AddInt(10)
list:AddInt(20)
list:AddInt(30)
```

**为什么 C# 能用而 Lua 不能用**：
- **C#**：编译器能识别操作符重载，知道 `VarList < int` 应该调用 `operator <`
- **Lua**：通过 XLua 反射调用方法，接口 `IVarList` 上没有 `op_LessThan` 方法，所以找不到
- **类型系统差异**：C# 的静态类型系统在编译时就确定了类型，而 Lua 的动态类型系统在运行时查找方法

## hotfix 用法

### util.hotfix_ex（统一用这个）
```lua
-- 追加逻辑 / 拦截原方法 / 完全替换，全部用 util.hotfix_ex
util.hotfix_ex(CS.LR.MyClass, "MyMethod", function(self, arg1, arg2)
    -- 前置逻辑
    if not someCheck() then
        return  -- 拦截，不调用原方法
    end
    self:MyMethod(arg1, arg2)  -- 调用原方法（完全替换时省略此行）
    -- 后置逻辑
end)
```

**⚠️ 重要原则：C# 只新增了末尾几行时，优先用追加模式，先调用原方法再执行新增逻辑，不要重写整个方法**：
```lua
-- C# 在方法末尾新增了两行：bg = ...; m_Bg.localTextureName = bg;
util.hotfix_ex(CS.LR.MyClass, "MyMethod", function(self, index)
    self:MyMethod(index)  -- 先执行原方法
    -- 再执行新增逻辑
    self.m_Bg.localTextureName = m_BgList[index + 1]
end)
```

**完全替换**（不调用 `self:MyMethod`）：
```lua
util.hotfix_ex(CS.LR.MyClass, "MyMethod", function(self, arg1, arg2)
    -- 全新逻辑，不调用原方法
    doSomethingNew()
end)
```

**⚠️ 重要原则：新增的变量、方法都放在 `Hotfix_xxx()` 函数内部，不要放在文件顶层。**
**例外**：需要跨文件导出的公共函数才放在顶层（见附录D第5条）。

闭包 map、辅助函数等全部在 `Hotfix_xxx()` 内声明，利用 Lua 闭包让 `util.hotfix_ex` 的回调函数能访问它们：
```lua
function Hotfix_MyClass()
    local util = require "util"
    xlua.private_accessible(CS.LR.MyClass)
    local s_dataMap = {}          -- ✅ 放在 Hotfix_ 内部
    local function helper(self)   -- ✅ 放在 Hotfix_ 内部
        -- ...
    end
    util.hotfix_ex(CS.LR.MyClass, "OnOpen", function(self, args)
        helper(self)
    end)
end
```

## 多方法 / 多类的写法

### 同一个类有多个方法需要热修复
```lua
function Hotfix_MyClass()
	local util = require "util"
	xlua.private_accessible(CS.LR.MyClass)
	local m_Kernel = CS.SoulEngine.GameWorld.gameKernel

	util.hotfix_ex(CS.LR.MyClass, "MethodA", function(self, ...)
		-- ...
	end)

	util.hotfix_ex(CS.LR.MyClass, "MethodB", function(self, ...)
		-- ...
	end)
end

pcall(Hotfix_MyClass)
```

### 同一个 SVN 提交涉及多个类，每个 C# 文件对应一个 Lua 文件

**⚠️ 重要：不同 C# 文件必须拆成不同 Lua 文件，不能合并到一个文件里。**

- `ClassA.cs` → `class_a.lua`
- `ClassB.cs` → `class_b.lua`

每个文件内只写对应类的 `Hotfix_` 函数：
```lua
-- class_a.lua
function Hotfix_ClassA()
	-- ...
end

-- Hotfix_ClassA()
pcall(Hotfix_ClassA)
```

```lua
-- class_b.lua
function Hotfix_ClassB()
	-- ...
end

-- Hotfix_ClassB()
pcall(Hotfix_ClassB)
```

## 文件命名规则

| 类名 | 文件名 |
|------|--------|
| `TransactionShopGroupMenuPage` | `transaction_shop_group_menu_page.lua` |
| `EliteSoulArenaMainPage` | `elite_soul_arena_main_page.lua` |
| `EliteSoulArenaModuleStrategy` | `elite_soul_arena_module_strategy.lua` |

规则：类名 PascalCase → snake_case，后缀 `.lua`

## 文件存放路径

- UI 类（Page/Panel）：`hotfixs/uiscript/`
- 逻辑模块类（Module/Strategy）：`hotfixs/modules/`


## 更多常用 API（来自官方文档）

```lua
-- 带参数的本地化字符串（对应 C# ToLanguageF）
CS.LR.HelperExtend.ToLanguageF("languageID", otherInfo)

-- 判断 Unity 对象是否为空（GameObject 被 Destroy 后）
CS.LR.LuaUtils.IsUnityObjectNull(unityObject)

-- 类型转换
CS.XLua.Cast.Int32(value)   -- 转 int32
CS.XLua.Cast.Int64(value)   -- 转 int64
math.modf(value)             -- 取整

-- 大量字符串拼接用 table.concat（避免性能问题）
local t = {}
table.insert(t, "a")
table.insert(t, ",")
table.insert(t, "b")
local str = table.concat(t)

-- 创建泛型 List
local List_String = CS.System.Collections.Generic.List(CS.System.String)
local lst = List_String()
lst:Add("value")

-- 将 table 传递给 C# 可变参数
CS.Debugger.LogErrorF("{0} {1}", table.unpack({1, 2}))

-- new 一个 C# 对象
local obj = CS.UnityEngine.GameObject()

-- 打开/关闭面板
CS.LR.UIModule.S:OpenPanel(CS.LR.UIID.RewardDisplayPanel)
CS.LR.UIModule.S:ClosePanel(CS.LR.UIID.RewardDisplayPanel)
```

## 特殊方法名

| 场景 | method_name |
|------|------------|
| 构造函数 | `.ctor` |
| 析构函数 | `Finalize` |
| 属性 getter（AProp） | `get_AProp` |
| 属性 setter（AProp） | `set_AProp` |
| [] 取值 | `get_Item` |
| [] 赋值 | `set_Item` |

## 调用父类方法（base）

```lua
-- 子类 override 函数通过 base 调用父类实现
xlua.hotfix(CS.LR.MyClass, "MyMethod", function(self, p)
    base(self):MyMethod(p)  -- 调用父类
end)
```

## struct 字段赋值（重要）

C# struct 类型字段，Lua 中修改后必须重新赋值回去：

```lua
-- ❌ 错误：直接修改不生效
self.m_Info.startDateTime = CS.System.DateTime()

-- ✅ 正确：先取出，修改，再赋值回去
local info = self.m_Info
info.startDateTime = CS.System.DateTime()
self.m_Info = info
```

## OnInit 修复注意事项

**Module 类不能直接修复 OnInit**，改为修复 `OnLuaInit` + `OnLuaClose`：
- `OnLuaInit` 每次 lua 发生更新都会调用，专门给 Lua 热修复追加初始化逻辑使用
- 不需要调用 `self:OnLuaInit()`，直接写追加逻辑即可
- C# 中需要加 `protected override void OnLuaInit()`
- **必须配套 `OnLuaClose`**：`OnLuaInit` 会在游戏运行中多次调用，注册的 Command/RedPoint 必须在 `OnLuaClose` 中清理

**`OnLuaInit` 只做注册，不做清理**（清理由 `OnLuaClose` 负责）：
```lua
util.hotfix_ex(CS.LR.XxxModule, "OnLuaInit", function(self)
    -- ✅ 只注册，不需要先 Remove/UnBind/UnRegister
    kernel:AddLuaDynamicCommand(cmdId, callback)
    redPointModule:Bind(RedPointType.Parent, RedPointType.Child)
    redPointModule:Register(RedPointType.Child, checkFunc)
end)

util.hotfix_ex(CS.LR.XxxModule, "OnLuaClose", function(self)
    -- ✅ 清理所有在 OnLuaInit 中注册的内容
    kernel:RemoveDynamicCommand(cmdId, callback)
    redPointModule:UnBind(RedPointType.Parent, RedPointType.Child)
    redPointModule:UnRegister(RedPointType.Child)
end)
```

**动态命令注册（Module 内）**：
- `kernel:AddLuaDynamicCommand(intId, cb)` — 实例方法，参数为 int（用 `Enum2Int` 转换）
- `kernel:RemoveDynamicCommand(intId, cb)` — 在 OnLuaClose 中对应清理
- ❌ 不要用 `CS.KernelExtend.AddDynamicCommand`（那是 C# 扩展方法，Module 内用 AddLuaDynamicCommand）

## out / ref 参数处理

- C# `out` 参数：不算输入参数，但算一个返回值
- C# `ref` 参数：既算输入参数，也算返回值
- Lua 中按顺序返回多个值（返回值 + out + ref）

```lua
-- C#: bool TryGetValue(key, out value)
-- Lua:
local success, value = dict:TryGetValue(key)
```

## 显式接口实现函数修复

方法名带命名空间，直接传给 `util.hotfix_ex`：

```lua
util.hotfix_ex(CS.LR.ChatModule, "YIMEngine.LoginListen.OnLogin",
    function(self, errorCode, strYouMeID)
        -- 实现
    end)
```

## 常见注意事项

1. **m_Kernel 统一用缓存**：用 `local m_Kernel = CS.SoulEngine.GameWorld.gameKernel`，不用 `self.m_Kernel`

2. **C# 中已有的方法直接调用**：如果 C# 源文件中已有该方法，直接在 Lua 中用 `self:方法名()` 调用，**不需要重新定义本地函数**
   ```lua
   -- ❌ 错误：重新定义本地函数
   local function ReqRankData(self)
       m_RankModule:GetRankInfo(...)
   end
   util.hotfix_ex(CS.LR.MyClass, "OnEvent", function(self)
       ReqRankData(self)  -- 多此一举
   end)

   -- ✅ 正确：直接调用 C# 实例方法
   util.hotfix_ex(CS.LR.MyClass, "OnEvent", function(self)
       self:ReqRankData()  -- C# 中已有此方法
   end)
   ```

3. **扩展方法（KernelExtend）一律用静态调用**：`AddCustomHook`、`CommandDynamic`、`CommandDynamicToObject`、`AddDynamicCommand` 都在 `KernelExtend` 类中，调用形式：
   ```lua
   -- AddCustomHook（prior=0 为默认值，必须显式传）
   CS.KernelExtend.AddCustomHook(m_Kernel, "world", CS.LR.ServerCustomID.SERVER_CUSTOMMSG_XXX, cb, 0)
   -- CommandDynamic（args 默认 null，必须显式传）
   CS.KernelExtend.CommandDynamic(m_Kernel, CS.LR.CommandID.OnXxx, args)
   -- AddDynamicCommand（prior=0 为默认值，必须显式传）
   CS.KernelExtend.AddDynamicCommand(m_Kernel, CS.LR.CommandID.OnXxx, cb, 0)
   ```

   **Panel/Page 的 AddDynamicCommand 是实例方法**：Panel 基类（AbstractPanel/SoulMonoBehaviour）有自己的 `AddDynamicCommand`，不是扩展方法，用 `self:AddDynamicCommand(...)` 调用：
   ```lua
   self:AddDynamicCommand(CS.LR.CommandID.OnXxx, cb)
   ```

   **Panel 回调中访问 Panel 实例**：回调参数 `(selfObj, sender, args)` 中的 `selfObj` 是 ObjectID 不是 Panel，需通过闭包捕获 Panel 的 `self`：
   ```lua
   util.hotfix_ex(CS.LR.XxxPanel, "OnOpen", function(self, args)
       self:OnOpen(args)
       local function OnSomeEvent(selfObj, sender, cbArgs)
           self:InitData()   -- self 是 Panel 实例，通过闭包捕获
           self:RefreshAll()
       end
       self:AddDynamicCommand(CS.LR.CommandID.OnXxx, OnSomeEvent)
   end)
   ```

   **GetModule 放在 Hotfix 函数开头**：在 `Hotfix_` 函数顶部统一缓存所有需要的模块，不要放在 `hotfix_ex` 回调内部：
   ```lua
   -- ❌ 不好：放在回调里，每次调用都会执行
   util.hotfix_ex(CS.LR.XxxClass, "Method", function(self)
       local xxxModule = m_Kernel:GetModule(typeof(CS.LR.XxxModule))
       ...
   end)
   -- ✅ 正确：放在 Hotfix_ 函数顶部，只执行一次
   function Hotfix_XxxClass()
       local m_Kernel = CS.SoulEngine.GameWorld.gameKernel
       local xxxModule = m_Kernel:GetModule(typeof(CS.LR.XxxModule))
       util.hotfix_ex(CS.LR.XxxClass, "Method", function(self)
           local id = xxxModule:GetSomeId()
           ...
       end)
   end
   ```

4. **List.Sort 用选择排序替代**：Lua 中不用 `list:Sort(compareFunc)`，改用选择排序直接操作 List，内层循环发现需要交换时立即交换：
   ```lua
   local count = list.Count
   for i = 0, count - 2 do
       for j = i + 1, count - 1 do
           local a = list[i]
           local b = list[j]
           local shouldSwap = false
           if conditionA then
               shouldSwap = ...
           elseif conditionB then
               shouldSwap = ...
           end
           if shouldSwap then
               list[i] = b
               list[j] = a
           end
       end
   end
   ```

5. **生成前必须检查扩展方法**：C# 中 `obj.Method()` 写法在 Lua 中可能需要静态调用。对不确定的方法，先 grep 确认：
   ```bash
   grep -rn "static.*方法名" Assets/Script --include="*.cs" | head -5
   ```
   - 找到 `public static T 方法名(this XxxType ...)` → 扩展方法，用 `CS.LR.静态类.方法名(receiver, ...)`
   - 未找到 → 实例方法，用 `receiver:方法名(...)`

6. **配置表新增字段用 `extend` 读取**：`Assets/Script/Table` 下的代码是自动生成的，无法热修复。C# 配置表若新增字段（如 `tdSeason.shopId`），在 Lua 中无法直接访问，必须通过 `extend` 字段读取：
   ```lua
   -- C# 新加了 public string shopId { get; }
   -- ❌ 错误：直接访问新增属性（编译代码中不存在）
   local id = tdSeason.shopId
   -- ✅ 正确：通过 extend 读取（字段名与配置列名一致，注意大小写）
   local id = tdSeason.extend:GetString("ShopId")  -- string 类型
   local num = tdSeason.extend:GetInt("Count")     -- int 类型
   local val = tdSeason.extend:GetInt64("Value")   -- long 类型
   ```
   字段名（如 `"ShopId"`）与配置表列名对应，可在生成的 CS 文件 `ret.Add("ShopId", ...)` 中确认。

7. **C# Debug 日志不转 Lua**：`Debugger.Log`、`Debugger.LogWarning`、`Debugger.LogError` 等日志调用一律省略，不需要转成 Lua 代码

8. **⚠️ Lua 调试日志必须添加**：生成的 Lua 代码中，必须在关键位置添加调试日志（**默认注释掉**），方便测试和排查问题。

**日志添加规则：**

| 位置 | 日志内容 | 示例 |
|-----|---------|------|
| **Hotfix_主函数开始** | 函数第一行（注释） | `-- CS.Debugger.LogError("[Hotfix_类名:init]")` |
| **本地函数** | 函数开始或 return 前（注释） | `-- CS.Debugger.LogError("[Hotfix_类名:函数名]")` |
| **本地函数结束前** | 函数最后一行（注释） | `-- CS.Debugger.LogError("[Hotfix_类名:函数名] end")` |
| **hotfix_ex 回调** | 函数结束前（注释） | `-- CS.Debugger.LogError("[Hotfix_类名:函数名] 方法名")` |

**完整示例：**
```lua
function Hotfix_SevenDayTaskModule()
    local util = require "util"
    xlua.private_accessible(CS.LR.SevenDayTaskModule)
    local m_Kernel = CS.SoulEngine.GameWorld.gameKernel

    -- 主函数开始日志
    -- CS.Debugger.LogError("[Hotfix_SevenDayTaskModule:init]")

    -- 本地函数
    local function OnSevenDayTaskPointRewardRecChanged(selfObj, record, optype, row, col, old)
        if optype == CS.SoulEngine.RecOPType.RowValueChange then
            local rec = m_Kernel:FindRecord(selfObj, record)
            if rec == nil then
                -- return 前的日志
                -- CS.Debugger.LogError("[Hotfix_SevenDayTaskModule:OnSevenDayTaskPointRewardRecChanged] rec is nil")
                return
            end

            -- 业务逻辑
            local activityID = rec:GetInt(row, CS.LR.LuaUtils.Enum2Int(CS.LR.BA_7DayTaskPointRewardRecCol.ActiveID))
            -- ...

            -- 函数结束前的日志
            -- CS.Debugger.LogError("[Hotfix_SevenDayTaskModule:OnSevenDayTaskPointRewardRecChanged] end")
        end
    end

    -- hotfix_ex 回调函数
    util.hotfix_ex(CS.LR.SevenDayTaskModule, "OnLuaInit", function(self)
        m_Kernel:RegisterRecHook("SevenDayTaskModule:OnSevenDayTaskPointRewardRecChanged", OnSevenDayTaskPointRewardRecChanged)

        -- 函数结束前的日志（标注方法名）
        -- CS.Debugger.LogError("[Hotfix_SevenDayTaskModule:OnSevenDayTaskPointRewardRecChanged] OnLuaInit")
    end)

    util.hotfix_ex(CS.LR.SevenDayTaskModule, "OnMainPlayerReady", function(self, selfObj, sender, varList)
        self:OnMainPlayerReady(selfObj, sender, varList)
        m_Kernel:AddRecHook(selfObj, CS.LR.BusinessActivityDefine.BA_7DAY_TASK_POINT_REWARD_REC, "SevenDayTaskModule:OnSevenDayTaskPointRewardRecChanged")

        -- CS.Debugger.LogError("[Hotfix_SevenDayTaskModule:OnSevenDayTaskPointRewardRecChanged] OnMainPlayerReady")
    end)

    util.hotfix_ex(CS.LR.SevenDayTaskModule, "OnLuaClose", function(self)
        -- CS.Debugger.LogError("[Hotfix_SevenDayTaskModule:OnSevenDayTaskPointRewardRecChanged] OnLuaClose")
    end)
end

pcall(Hotfix_SevenDayTaskModule)
```

**关键要点：**
- ✅ **所有 hotfix_ex 回调函数**：必须在函数结束前添加日志（注释状态）
- ✅ **所有本地函数**：在函数开始、return 前、函数结束前添加日志（注释状态）
- ✅ **Hotfix_ 主函数**：在函数开始时添加 init 日志（注释状态）
- ✅ **日志格式统一**：`[Hotfix_类名:函数名]` 或 `[Hotfix_类名:函数名] 方法名`
- ✅ **方便调试**：需要时取消注释即可追踪代码执行流程
- ✅ **默认注释**：生成时所有日志都是注释状态，避免影响性能

9. **nil 判断必须换行写**：补充 C# 默认参数的 nil 检查时，不能写成单行：
   ```lua
   -- ❌ 错误
   if showNotice == nil then showNotice = false end
   -- ✅ 正确
   if showNotice == nil then
       showNotice = false
   end
   ```

10. **调用有默认值参数的 C# 方法时，必须显式传入默认值**：Lua 不支持默认参数，调用 C# 方法时所有参数都必须传，包括有默认值的：
   ```lua
   -- C#: AddDynamicCommand(IKernel kernel, CommandID id, LogicEventCallBack cb, int prior = 0)
   -- ❌ 错误：省略默认参数
   CS.KernelExtend.AddDynamicCommand(m_Kernel, CS.LR.CommandID.Xxx, cb)
   -- ✅ 正确：显式传入默认值
   CS.KernelExtend.AddDynamicCommand(m_Kernel, CS.LR.CommandID.Xxx, cb, 0)
   ```

11. **bool 运算**：Lua 中 `!x` → `not x`，`&&` → `and`，`||` → `or`

12. **无法直接调用基类方法**：如果热修复目的是"恢复基类行为"，需手动实现基类逻辑。

13. **私有成员访问**：必须先调用 `xlua.private_accessible(CS.LR.ClassName)` 才能用 `self.m_PrivateField`

14. **新增私有方法**：C# 新增的私有方法在 Lua 中用局部 function 替代，不需要 hotfix 注册。

15. **`OnPrepareResource` 不需要修复**：该方法由引擎通过反射调用，Lua 无法直接修复，直接跳过。

16. **结尾格式固定**：
   ```lua
   -- Hotfix_ClassName()   ← 注释行必须保留
   pcall(Hotfix_ClassName)  ← 用 pcall 包裹，防止报错影响其他热修复
   ```

---

## 纯 Lua 模块 / UI 逻辑文件（非 hotfix 类型）

### ⭐ 标准参考文件

参考 `Assets/Script/Lua/hotfixs/test.lua`

### 两种文件类型对比

| 特征 | hotfix（修复C#方法）| 纯Lua（新增逻辑）|
|------|---------------------|------------------|
| 包装函数 | `function Hotfix_XXX()` | ❌ 无 |
| 结尾 | `pcall(Hotfix_XXX)` | ❌ 无 |
| `require "util"` | ✅ 必须 | ❌ 不需要 |
| 生命周期 | hotfix C# 方法 | `OnCreate/OnOpen/OnClose` 等 |
| 存放路径 | `hotfixs/uiscript/` 或 `hotfixs/modules/` | `module/` 或 `ui/` |

---



**注意**：
- `m_Kernel` 是引擎注入的全局变量，等同于文件顶部的 `local kernel = CS.SoulEngine.GameWorld.gameKernel`
- 文件顶部 `local kernel = ...` 是冗余写法，两者均可用
- 只有 `OnLuaInit` 和 `OnReset` 是引擎回调，其他都是普通函数

### 动态命令两种注册方式

| 方式 | 注册 | 移除 | 使用场景 |
|------|------|------|----------|
| `self:AddDynamicCommand(id, fn)` | OnOpen | 自动（关闭时） | Panel/Page 内部 |
| `m_Kernel:AddLuaDynamicCommand(id, fn)` | OnInitCommand | 手动（OnClose） | 跨页面通信 |

```lua
-- 方式1：self:AddDynamicCommand（自动清理）
function OnOpen(args)
    self:AddDynamicCommand(CS.LR.CommandID.OnBagDataChange, function(selfObj, sender, args)
        OnBagDataChange(selfObj, sender, args)
    end)
end
-- 不需要在 OnClose 中移除

-- 方式2：m_Kernel:AddLuaDynamicCommand（手动清理）
local myCallback = nil
function OnInitCommand()
    myCallback = function(selfObj, sender, args) ... end
    m_Kernel:AddLuaDynamicCommand(lua_commond_id.SomeID, myCallback)
end
function OnClose()
    if myCallback ~= nil then
        m_Kernel:RemoveDynamicCommand(lua_commond_id.SomeID, myCallback)
        myCallback = nil
    end
end
```

---

## 附录A：位运算使用场景 ⭐

### 使用频率和策略

- **项目使用情况**：仅在 1 个文件（`soul_card_module.lua`）中使用位运算
- **用途**：魂炎状态位的检查和提取（小位移场景）
- **策略选择**：
  - **大位移（≥16位）**：使用数学运算（如 `x * 2^32`）
  - **小位移和状态位（<16位）**：使用 Lua 5.3+ 位运算操作符（如 `x >> n`）

### Lua 5.3+ 位运算操作符

| 操作符 | 含义 | C# 等价 | 示例 |
|--------|------|---------|------|
| `&` | 按位与 | `&` | `flags & 0x01` |
| `\|` | 按位或 | `\|` | `flags \| 0x02` |
| `~` | 按位异或 | `^` | `flags ~ 0x04` |
| `<<` | 左移 | `<<` | `value << 2` |
| `>>` | 右移 | `>>` | `value >> 2` |
| `~` (一元) | 按位取反 | `~` | `~flags` |

**注意**：Lua 的按位异或是 `~`，不是 `^`（`^` 是幂运算）

### 实际案例：魂炎状态位提取（soul_card_module.lua）

```lua
-- 从压缩的状态值中提取魂炎状态位
local function GetSoulCardFlameState(lightState, curIndex)
    -- lightState 是一个整数，包含多个状态位
    -- 魂炎状态位在第 curIndex 位
    local lightPosRightData = lightState >> curIndex  -- 右移到最低位
    local lightPosState = lightPosRightData & 1       -- 提取最低位
    return lightPosState
end

-- 检查特定状态位是否设置
local function HasFlag(stateValue, flagBit)
    return (stateValue & flagBit) ~= 0
end

-- 设置特定状态位
local function SetFlag(stateValue, flagBit, enable)
    if enable then
        return stateValue | flagBit  -- 设置位
    else
        return stateValue & (~flagBit)  -- 清除位
    end
end
```

### 数学运算 vs 位运算对比

| 场景 | 推荐方式 | 原因 |
|------|---------|------|
| **大位移（≥16位）** | 数学运算 | 更简单、更直观、避免精度问题 |
| **小位移（<16位）** | 位运算操作符 | 更高效、更符合语义 |
| **状态位检查** | 位运算操作符 | 代码更清晰、性能更好 |
| **多位组合** | 位运算操作符 | 避免复杂的数学计算 |

### 使用建议

1. **优先使用布尔值**：除非有明确的内存优化需求，否则使用布尔变量更清晰
2. **参考现有实现**：如需位运算，参考 `soul_card_module.lua` 的实现
3. **添加注释**：位运算代码必须添加详细注释说明每个位的含义
4. **避免过度优化**：位运算会降低代码可读性，仅在必要时使用
5. **大位移用数学运算**：32位以上的位移建议用数学运算（如 `x * 4294967296`）

---

## 附录B：常见热修复模式速查表 ⭐

### 高频模式（前5名）

| 模式 | 使用场景 | 参考章节 |
|------|---------|-------------|
| **方法替换增强** | 修改现有方法逻辑 | hotfix 用法章节 |
| **事件监听注册** | 添加新的事件监听 | OnInit 修复注意事项章节 |
| **数据缓存** | 优化数据访问性能 | 错误2章节 |
| **活动分支导航** | 多活动版本管理 | 附录D第6条 |
| **控件动态管理** | UI 控件的创建和销毁 | 附录D第1条 |

### 项目特有模式

| 模式 | 说明 | 示例文件 |
|------|------|---------|
| **Lua 表格映射** | 将 C# 配置表映射到 Lua | `item_table.lua` |
| **属性钩子监听** | 监听对象属性变化 | `avatar_module.lua` |
| **红点延迟刷新** | 避免红点频繁刷新 | `red_point_module.lua` |
| **赛季数据管理** | 多赛季配置切换 | `season_module.lua` |

### 性能优化模式

| 优化技巧 | 适用场景 | 性能提升 |
|---------|---------|---------|
| **本地变量缓存** | 频繁访问的全局对象 | 减少查表开销 30%+ |
| **延迟初始化** | 大对象或复杂计算 | 减少启动时间 |
| **列表过滤清理** | 显示前过滤无效数据 | 减少 UI 刷新开销 |
| **事件批量处理** | 多个相同事件合并处理 | 减少回调次数 50%+ |

---

## 附录C：常见问题诊断表 ⭐

### 问题诊断流程

```
1. 热修复不生效？
   ├─ 检查 pcall 是否成功
   ├─ 检查类名和方法名是否正确
   ├─ 检查是否修复了不存在的方法
   └─ 检查 xlua.private_accessible 是否调用

2. 运行时报错？
   ├─ nil 错误 → 检查对象是否存在
   ├─ 类型错误 → 检查参数类型转换
   ├─ 方法不存在 → 检查扩展方法调用方式
   └─ 访问私有成员失败 → 检查 private_accessible

3. 逻辑不符合预期？
   ├─ 检查是否理解"热修复是给旧版本用的"
   ├─ 检查新增方法是否定义为本地函数
   ├─ 检查是否正确处理了新增字段
   └─ 添加调试日志追踪执行流程
```

### 常见错误对照表

| 错误现象 | 可能原因 | 解决方案 | 参考章节 |
|---------|---------|---------|---------|
| 热修复完全不生效 | 修复了不存在的方法 | 检查方法是否在旧版本中存在 | 核心原则 |
| nil 错误 | 访问了新增字段 | 使用本地变量或 Map 存储 | 错误2章节 |
| 扩展方法报错 | 使用了实例调用方式 | 改为静态调用 | 常见注意事项第3条 |
| VarList 操作失败 | 使用了操作符重载 | 改用 AddInt/AddString 等方法 | VarList 操作符重载章节 |
| Module 初始化失败 | 修复了 OnInit | 改为修复 OnLuaInit + OnLuaClose | OnInit 修复注意事项章节 |
| UI 构造函数错误 | 调用了 self:ctor() | 手动复制构造函数逻辑 | 错误5章节 |
| 配置表字段访问失败 | 使用了 td.新字段 | 改用 td.extend:GetXxx("字段名") | 常见注意事项第6条 |

---

## 附录D：项目特有技巧 ⭐

### 1. Lua 配置表映射

**技巧**：项目使用 Lua 配置表（`table/season`, `table/soulcard_*` 等）动态管理多活动数据

**优势**：
- 避免硬编码活动ID
- 通过配置表映射支持多个赛季/活动
- 修改配置无需重新编译

**示例**：
```lua
local SeasonTable = require "table/season"

local function GetSeasonData(activityID)
    local data = SeasonTable[activityID]
    if data == nil then
        CS.Debugger.LogError("找不到赛季数据: " .. activityID)
        return nil
    end
    return data
end

-- 使用
local seasonData = GetSeasonData(12345)
if seasonData then
    local startTime = seasonData.startTime
    local endTime = seasonData.endTime
end
```

### 2. 属性钩子用于业务逻辑

**技巧**：使用 `kernel:RegisterPropHook` 监听属性变化，适用于需要实时响应的业务场景

**示例**：
```lua
util.hotfix_ex(CS.LR.ModuleName, "OnLuaInit", function(self)
    kernel:RegisterPropHook("ModuleName:OnPropertyChanged", function(selfObj, property, old)
        local oldValue = old.intValue
        local newValue = kernel:GetInt(selfObj, property)

        if newValue ~= oldValue then
            -- 实时响应变化
            CS.LR.FloatMessage.S:ShowMsg("值已变化: " .. newValue)
        end
    end)
end)

util.hotfix_ex(CS.LR.ModuleName, "OnLuaClose", function(self)
    kernel:UnRegisterPropHook("ModuleName:OnPropertyChanged")
end)
```

### 3. 公共工具函数抽取

**问题**：多个文件定义了相同的工具函数（如 `SplitString`），存在代码重复

**建议**：抽取为公共工具模块

**示例**：
```lua
-- hotfixs/common/string_utils.lua
local M = {}

function M.SplitString(str, delimiter)
    if str == nil or str == "" then
        return {}
    end

    local result = {}
    for match in string.gmatch(str, "[^" .. delimiter .. "]+") do
        table.insert(result, match)
    end
    return result
end

function M.Trim(str)
    return str:match("^%s*(.-)%s*$")
end

return M

-- 使用
local StringUtils = require("hotfixs/common/string_utils")
local parts = StringUtils.SplitString("1,2,3", ",")
```

### 4. 红点延迟刷新优化

**技巧**：使用心跳（HeartBeat）延迟刷新红点，避免频繁操作

**示例**：
```lua
-- 在 OnLuaInit 中注册心跳
util.hotfix_ex(CS.LR.ModuleName, "OnLuaInit", function(self)
    kernel:RegisterHeartBeat("ModuleName:OnDelayRedPoint", function(selfObj, time)
        -- 延迟刷新红点
        self.m_RedPointModule:SetDirty(redPointType)
    end)
end)

-- 在 OnMainPlayerReady 中触发一次延迟刷新（count=1 只触发一次）
util.hotfix_ex(CS.LR.ModuleName, "OnMainPlayerReady", function(self, selfObj, sender, args)
    self:OnMainPlayerReady(selfObj, sender, args)
    kernel:AddCountBeat(selfObj, "ModuleName:OnDelayRedPoint", 1, 1)
end)

-- 在 OnLuaClose 中清理
util.hotfix_ex(CS.LR.ModuleName, "OnLuaClose", function(self)
    kernel:UnRegisterHeartBeat("ModuleName:OnDelayRedPoint")
end)
```

### 5. 热修复模块导出公共函数

**技巧**：在热修复文件末尾 `return` 一个 table，导出函数供其他模块 `require` 使用

**示例**：
```lua
-- soul_card_module.lua
function Hotfix_SoulCardModule()
    -- ...
end

-- 导出公共函数（放在 pcall 之后）
local soul_card_module = {
    GetLightCostData = GetLightCostData,
    SplitString = SplitString,
    GetPageData = GetPageData,
}

pcall(Hotfix_SoulCardModule)

return soul_card_module

-- 其他文件使用
local soulCardModule = require("hotfixs/modules/soul_card_module")
local costData = soulCardModule.GetLightCostData(...)
```

**注意**：
- `return` 必须放在文件最末尾
- 只导出真正需要跨文件共享的函数，不要过度导出
- 被导出的函数必须定义在 `Hotfix_` 函数外部（文件顶层），否则其他模块无法访问

### 6. 活动分支导航模式

**技巧**：根据活动状态自动选择合适的场景或页面

**示例**：
```lua
local function NavigateToActivity(activityID)
    local activityModule = kernel:GetModule(typeof(CS.LR.ActivityModule))
    local state = activityModule:GetActivityState(activityID)

    if state == CS.LR.ActivityState.NotOpen then
        CS.LR.FloatMessage.S:ShowMsg("活动未开启")
        return
    elseif state == CS.LR.ActivityState.Ended then
        CS.LR.FloatMessage.S:ShowMsg("活动已结束")
        return
    end

    -- 根据活动类型导航到不同页面
    local activityType = activityModule:GetActivityType(activityID)
    if activityType == CS.LR.ActivityType.SevenDay then
        CS.LR.UIModule.S:OpenPanel(CS.LR.UIID.SevenDayPanel, activityID)
    elseif activityType == CS.LR.ActivityType.Season then
        CS.LR.UIModule.S:OpenPanel(CS.LR.UIID.SeasonPanel, activityID)
    end
end
```

### 7. 列表过滤清理模式

**技巧**：显示前过滤无效数据，减少 UI 刷新开销

**示例**：
```lua
util.hotfix_ex(CS.LR.PageName, "RefreshList", function(self)
    local dataList = self:GetDataList()
    local validList = {}

    -- 过滤无效数据
    for i = 0, dataList.Count - 1 do
        local data = dataList[i]
        if data ~= nil and data.isValid then
            table.insert(validList, data)
        end
    end

    -- 只显示有效数据
    self:ShowList(validList)
end)
```

---
