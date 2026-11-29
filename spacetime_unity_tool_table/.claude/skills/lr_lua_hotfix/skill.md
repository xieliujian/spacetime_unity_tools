---
name: lr_lua_hotfix
description: LingRen 项目专用的 XLua 热修复生成工具。当用户使用 /lr_lua_hotfix 命令并提供 SVN 版本号时触发，根据 SVN 代码改动自动生成对应的 Lua 热修复文件。支持单个或多个版本号（用分号分隔），自动处理 Module/UI 类的特殊规则，强制执行方法名验证和语法检查。
---

# LingRen XLua 热修复生成器

根据用户提供的 SVN 版本号，生成对应的 XLua 热修复 Lua 代码。

**用法：**
- `/lr_lua_hotfix 733275` — 单个版本
- `/lr_lua_hotfix 733275;733332` — 多个版本（版本号之间用分号分隔）

**版本号来源：**
- 版本号基于 `svn://svnse.lingrendev.com/proj_se/trunk/develop/client/project` 这个 SVN 地址

---

## 执行步骤（10步，禁止跳过）

### 0. 创建任务列表（方案D，强制第一步）

**⚠️ 在做任何事情之前，必须先用 TaskCreate 创建以下任务，并设置依赖关系：**

```
任务1：获取 SVN diff（步骤1）
任务2：运行验证脚本（步骤2-3）→ blockedBy 任务1
任务3：输出检查清单（步骤4-5）→ blockedBy 任务2
任务4：生成 Lua 代码（步骤6）→ blockedBy 任务3
任务5：语法和规则检查（步骤7）→ blockedBy 任务4
任务6：写入文件（步骤8）→ blockedBy 任务5
```

每个任务开始前标记为 `in_progress`，完成后标记为 `completed`，再进入下一个任务。

### 1. 获取改动（两步策略）

```bash
# SVN 根地址（固定）
SVN_ROOT="svn://svnse.lingrendev.com/proj_se/trunk/develop/client/project"

# 步骤1：获取改动的文件列表
svn diff -r {N-1}:{N} "$SVN_ROOT" --summarize

# 步骤2：对每个 .cs 文件单独获取完整 diff
svn diff -r {N-1}:{N} "$SVN_ROOT/path/to/file.cs"
```

**执行策略**：
1. **先获取文件列表**：使用 `--summarize` 快速获取所有改动的文件路径
2. **过滤 .cs 文件**：只处理 .cs 文件（跳过 .meta 等文件）
3. **逐个获取完整 diff**：对每个 .cs 文件单独执行 `svn diff`，获取**完整的改动内容**（不使用 head 限制）
4. **按文件合并**：同一文件被多个版本改动 → 合并到一个 Lua 文件

**⚠️ 关键改进：**
- ❌ **禁止使用 `head -100` 或任何行数限制**（会导致 diff 截断，遗漏改动）
- ✅ **必须获取每个文件的完整 diff**（确保不遗漏任何方法改动）
- ✅ 按文件单独获取 diff（避免单次输出过大）

**性能优化**：
- ✅ 使用 `--summarize` 快速获取文件列表
- ✅ 只处理 .cs 文件（跳过 .meta 等文件）
- ✅ 可以并行获取多个文件的 diff

### 2. 智能分析（自动优化）

- 如果只有 1-2 个文件改动：直接串行处理
- 如果有 3+ 个文件改动：并行获取 diff，提升效率
- 自动识别文件类型（Module/Page/Panel），应用对应规则

### 3. 确认方法名和字段变更（方案B：强制运行验证脚本）

**⚠️ 禁止猜测方法名！必须运行验证脚本确认每个方法是否存在：**

```bash
# 对每个改动的 .cs 文件，运行验证脚本（新版：需要新旧两个版本号）
python .claude/skills/lr_lua_hotfix/verify_methods.py {旧版本号} {新版本号} "{文件路径}" "{方法1},{方法2},..."

# 示例
python .claude/skills/lr_lua_hotfix/verify_methods.py 157967 157968 \
  "Assets/Script/UISript/EquipStrengthenPanel/EquipStrengthenUIFlow.cs" \
  ".ctor,ShowStrengthenObj,OnDestroy"
```

**脚本输出说明：**

方法验证：
- `[OK] 方法名: Exists (Line X)` → 旧版本存在 → 使用 `hotfix_ex`
- `[FAIL] 方法名: Not Found` → 旧版本不存在（新增方法）→ 使用 `local function`

字段变更（自动从 diff 中提取）：
- `🆕 新增字段` → 旧版本不存在 → 用本地变量（单例）或 Map（多实例）存储
- `🗑️ 删除的字段` → 热修复中移除相关引用

**⚠️ 验证脚本输出的信息直接用于生成步骤5.5的检查清单，必须完整记录。**

备选（验证脚本不可用时）：
```bash
svn cat -r N "$SVN_ROOT/Assets/Script/.../文件名.cs" | sed -n '起始行,结束行p'
```

### 4. 确认扩展方法

代码中调用的方法，只需检查 `HelperExtend` 和 `KernelExtend` 两个类：

常见扩展方法（需静态调用）：
- `KernelExtend.GetString(kernel, objID, prop)`
- `KernelExtend.GetInt(kernel, objID, prop)`
- `KernelExtend.AddDynamicCommand(kernel, cmdID, cb, 0)`
- `HelperExtend.SafeGetData(list, index)`

不确定某个方法是否为扩展方法时，先查两个已知文件，未找到再扩大范围：
```bash
# 第一步：查已知扩展方法类（快速）
grep -rn "static.*方法名" Assets/Script/Utils/Helper/HelperExtend.cs Assets/Script/Main/LocalSystem/KernelExtend.cs

# 第二步：未找到时，搜索整个 Script 目录（兼容新增的扩展方法类）
grep -rn "public static.*方法名.*this" Assets/Script --include="*.cs"
```
- 找到 `public static T 方法名(this ...)` → 扩展方法，用静态调用 `CS.LR.静态类.方法名(receiver, ...)`
- 两步都未找到 → 实例方法，用实例调用 `obj:方法名(...)`

### 5. 检查已有 Lua 文件（强制）

根据 C# 文件类型确认路径：
- UI 类（Page/Panel）→ `Assets/Script/Lua/hotfixs/uiscript/`
- 逻辑模块类（Module/Strategy）→ `Assets/Script/Lua/hotfixs/modules/`

检查该路径下是否已存在对应 Lua 文件：
- **不存在** → 新建文件，正常生成
- **已存在** → 先读取已有内容，在兼顾已有代码逻辑的基础上再追加/修改

### 5.5 生成检查清单文件（方案C，强制）

**⚠️ 在生成任何 Lua 代码之前，必须先用 Write 工具生成检查清单文件：**

```
文件路径：.claude/skills/lr_lua_hotfix/checklists/CHECKLIST_{版本号}.md
```

**⚠️ 无论文件是否已存在，始终用 Write 工具覆盖重新生成（不要用 Edit 追加）。**

**检查清单必须包含以下内容（全部填写完整才能进入步骤6）：**

```markdown
## 方法验证表（来自验证脚本输出）
| 方法名 | 旧版本是否存在 | 行号 | 热修复策略 |
|--------|--------------|------|-----------|
| OnCreate | [OK] Exists | 206 | hotfix_ex |
| OnDestroy | [FAIL] Not Found | - | local function |

## 特殊规则检查
- 文件类型：Page / Module / 其他
- 匹配的复杂情况：构造函数修改 / DoTween / VarList / ...

## 新增字段处理
| 字段名 | 是否单例 | 存储方式 |
|--------|---------|---------|
| m_CurrentEffId | 单例 | 本地变量 |

## 跨文件依赖
| 源文件 | 目标文件 | 函数 | 处理方式 |
|--------|---------|------|---------|
| ui_flow.lua | refine_page.lua | OnDestroy_UIFlow | 导出/导入 |

## 最终确认
- [ ] 所有方法名已通过验证脚本确认
- [ ] 已区分 hotfix_ex 和 local function
- [ ] 新增字段存储方式正确（单例用本地变量）
- [ ] 跨文件依赖已处理
```

**⚠️ 检查清单中任何一项未完成，禁止进入步骤6。**

### 6. 生成代码

**⚠️ 前置动作（必须）**：

**⚠️⚠️⚠️ 防止上下文爆炸的读取规则：**

1. **读取核心规则**（最重要）：
   - 新会话第一次执行时，**必须先读取** `core_rules.md`
   - 这个文件包含最常犯的8个错误和核心规则
   - **同一会话内已读过，绝对不要重复读取**
   - 文件路径：`.claude/skills/lr_lua_hotfix/core_rules.md`

2. **按需读取复杂情况规则**：
   - 如果不确定是否为复杂情况，读取 `complex_situations.md`
   - **同一会话内已读过，绝对不要重复读取**
   - 文件路径：`.claude/skills/lr_lua_hotfix/complex_situations.md`

3. **只在复杂情况时读取完整规则的特定章节**：
   - **只有**匹配12种复杂情况之一时，才读取 `lua_hotfix_pattern.md` 的**特定章节**
   - **禁止**读取整个文件（61KB 太大）
   - **使用 offset + limit 参数**只读取需要的章节
   - 文件路径：`.claude/skills/lr_lua_hotfix/lua_hotfix_pattern.md`

**⚠️ 禁止行为（防止上下文爆炸）：**
- ❌ 禁止在单次响应中读取多个大文件
- ❌ 禁止重复读取已读过的文件
- ❌ 禁止读取整个 `lua_hotfix_pattern.md`（必须使用 offset + limit）
- ❌ 禁止输出文件完整内容（已写入文件，不要重复输出）

**读取优先级：**
1. `core_rules.md` - 核心规则和常见错误（必读）
2. `complex_situations.md` - 复杂情况判断（按需）
3. `lua_hotfix_pattern.md` 特定章节 - 详细示例（按需）

**复杂情况判断标准**（12种）：

1. **构造函数修改**（Panel/Page/UIFlow 类）
2. **VarList 操作符重载**（`varList < value` 或 `varList > value`）
3. **DoTween 扩展方法**（`DOLocalMoveY`、`DOKill`、`SetEase` 等）
4. **List.Sort 排序**（`list.Sort(compareFunc)`）
5. **配置表新增字段**（文件在 `Table/` 目录，访问新增字段）
6. **位运算操作**（大位移 ≥16位，如 `<< 32`、`>> 32`）
7. **扩展方法调用**（不确定是否为扩展方法）
8. **Module 类的 OnInit 修改**
9. **命名空间不确定**（不常见的类型）
10. **out/ref 参数处理**
11. **显式接口实现**（方法名带命名空间）
12. **struct 字段赋值**（修改 struct 类型字段）

3. **读取完整版规则**：如果遇到上述任一复杂情况，读取 `lua_hotfix_pattern.md`（完整版规则）。**同一会话内已读过则无需重复读取。**

```
文件路径：.claude/skills/lr_lua_hotfix/lua_hotfix_pattern.md
```

### 6. 生成代码

**读取规则（防止上下文爆炸）**：
1. **必读**：`core_rules.md`（核心规则 + 8个常见错误）
2. **按需**：`complex_situations.md`（12种复杂情况判断）
3. **按需**：`lua_hotfix_pattern.md` 特定章节（用 offset+limit）

**⚠️ 禁止**：
- ❌ 读取整个 `lua_hotfix_pattern.md`（61KB 太大）
- ❌ 重复读取已读过的文件
- ❌ 输出文件完整内容

**生成原则**：
- 一个 C# 类 = 一个 Lua 文件
- 已存在方法 → `hotfix_ex`
- 新增方法 → `local function`
- 单例类 → 本地变量
- 多实例类 → Map

**执行顺序（不得跳过）**：

1. **读取核心规则**：读取 `core_rules.md`（新会话必须读取，同一会话已读可跳过）
2. **判断复杂情况**：
   - 如果不确定是否为复杂情况，读取 `complex_situations.md`（同一会话已读可跳过）
   - 如果匹配12种复杂情况之一，读取 `lua_hotfix_pattern.md`（同一会话已读可跳过）
3. **读取调试日志规则**：读取 `lua_hotfix_pattern.md` 第1144-1190行（调试日志详细规则，强制读取）
4. **输出检查清单**：
   - 输出**特殊规则检查**清单（依据 core_rules.md 特殊规则优先级表）
   - 输出**检查清单1：热修复新旧状态分析**（core_rules.md 检查清单模板）
   - 输出**检查清单2：Lua 热修复规范检查**（core_rules.md 检查清单模板）
5. **生成代码**：对照标准模板生成代码（**暂存在内存中，不写入文件**）
6. **添加调试日志**：按 lua_hotfix_pattern.md 第1144-1190行规则，在所有关键位置添加日志（默认注释掉）

### 7. 语法检查 + 规则检查（必须通过）⚠️ 写入文件前验证

**7.1 语法检查**（内存中的代码）：
```python
# ⚠️ 直接传字符串，禁止创建临时文件（避免 Windows 路径兼容性问题）
from luaparser import ast
ast.parse(lua_code_string)
```
- 通过 → 进入规则检查
- 失败 → 修复后重新检查

**7.2 规则检查**（对照检查清单）：
```python
# 在内存中验证规则（不需要写入文件）
check_lua_rules(lua_code_string, checklist_data)
```

**检查项目**：
- ✅ 新增方法是否错误使用了 `hotfix_ex`
- ✅ 单例类是否过度使用 Map
- ✅ 是否合并了多个类到一个文件
- ✅ VarList 是否使用了操作符重载
- ✅ 扩展方法调用方式是否正确
- ✅ 构造函数是否调用了 `self:ctor()`

**结果**：
- 两项检查都通过 → 进入步骤8写入文件
- 任一检查失败 → 修复后重新检查（从步骤7.1开始）

### 8. 实际写入文件

**⚠️ 只有通过步骤7的双重验证后，才能写入文件**

- 不存在 → 用 Write 工具新建文件
- 已存在 → 用 Edit 工具修改文件
- ❌ 不要只输出代码让用户自己保存

---

## 输出规则

### 极简输出模式（防止截断）

**⚠️ 禁止输出以下内容：**
- ❌ SVN diff 的完整内容
- ❌ 验证脚本的详细输出（只输出摘要）
- ❌ 检查清单的完整内容（已写入文件，不重复输出）
- ❌ 生成的 Lua 代码（已写入文件，不重复输出）
- ❌ 详细的执行过程说明
- ❌ 工具调用的详细参数和返回值

**✅ 只输出以下内容：**
1. **进度条**：显示当前执行到第几步（用 emoji 表示状态）
2. **关键信息**：文件数量、方法数量、复杂情况类型
3. **错误信息**：如果某步失败，输出错误详情和建议
4. **最终结果**：生成的文件路径列表

**输出格式示例（正常情况）：**
```
🔄 [1/8] 获取 SVN 改动... ✅
🔄 [2/8] 运行验证脚本... ✅ (2个文件, 6个方法)
🔄 [3/8] 生成检查清单... ✅
🔄 [4/8] 读取核心规则... ✅
🔄 [5/8] 判断复杂情况... ✅ (匹配3种)
🔄 [6/8] 生成 Lua 代码... ✅ (2个文件)
🔄 [7/8] 语法检查... ✅
🔄 [8/8] 完成 ✅

📋 生成的文件：
- Assets/Script/Lua/hotfixs/uiscript/equip_strengthen_refine_page.lua
- Assets/Script/Lua/hotfixs/uiscript/equip_strengthen_ui_flow.lua
- .claude/skills/lr_lua_hotfix/CHECKLIST_157974_157968.md
```

**输出格式示例（出错情况）：**
```
🔄 [1/8] 获取 SVN 改动... ✅
🔄 [2/8] 运行验证脚本... ✅ (2个文件, 6个方法)
🔄 [3/8] 生成检查清单... ✅
🔄 [4/8] 读取核心规则... ✅
🔄 [5/8] 判断复杂情况... ✅ (匹配3种)
🔄 [6/8] 生成 Lua 代码... ✅ (2个文件)
🔄 [7/8] 语法检查... ❌

❌ 语法检查失败：
   文件：equip_strengthen_ui_flow.lua
   错误：unexpected symbol near 'end'
   行号：135

   [详细错误信息和上下文...]

   建议：检查第135行附近的语法
```

**核心原则：**
- 文件内容已写入磁盘，不要在输出中重复
- 用户可以自己打开文件查看，不需要 AI 输出
- 只输出"做了什么"，不输出"做的内容是什么"
- 成功时极简，失败时详细

### 文件拆分规则

**核心：一个 C# 类 = 一个 Lua 文件（禁止合并），详见 `core_rules.md`**

---

## 性能优化要点（已实施）

1. **文件拆分**：核心规则仅 ~5KB（vs 原 61KB），减少 75% token 消耗
2. **按需加载**：默认读取 `core_rules.md`，复杂情况才读取完整版
3. **并行执行**：SVN 命令和文件读取使用并行执行
4. **跳过 summarize**：直接获取完整 diff，减少 50% 的 SVN 请求次数
5. **智能缓存**：同一会话内已读取的规则文件不重复读取
6. **UTF-8 编码**：语法检查时必须使用 `encoding='utf-8'`

**预期性能提升**：
- Token 消耗：减少 60-70%（从 ~19K → ~6-8K）
- 执行时间：减少 40-50%（从 ~15s → ~8-10s）
- SVN 请求次数：减少 50%（从 4次 → 2次，针对双版本号场景）
4. **智能缓存**：同一会话内已读取的规则文件不重复读取
5. **UTF-8 编码**：语法检查时必须使用 `encoding='utf-8'`

**预期性能提升**：
- Token 消耗：减少 60-70%（从 ~19K → ~6-8K）
- 执行时间：减少 30-40%（从 ~15s → ~9-10s）

---

## LingRen 项目特定说明

本项目是一个大型 Unity 3D MMORPG 客户端：
- **Unity 版本**: 2022.3.62f2
- **开发语言**: C# + Lua (XLua热更新)
- **模块系统**: 26个基础逻辑模块 + 620个业务逻辑模块
- **组件系统**: 68个游戏对象组件
- **UI 系统**: 252个UI目录
- **程序集拆分**: 321个 Unity 程序集定义

热修复文件路径：
- 逻辑模块：`Assets/Script/Lua/hotfixs/modules/`
- UI 脚本：`Assets/Script/Lua/hotfixs/uiscript/`
