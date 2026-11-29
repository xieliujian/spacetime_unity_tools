# 代码检查完整指南

> 本文档整理自 CLAUDE.md，包含所有与代码检查相关的内容。
> 文档版本：v1.17（2026-01-29）

---

## 目录

1. [触发方式与使用方法](#1-触发方式与使用方法)
2. [检查内容概述](#2-检查内容概述)
3. [半自动化工作流程](#3-半自动化工作流程)
4. [code_review_issues.json 格式规范](#4-code_review_issuesjson-格式规范)
5. [Jenkins 集成配置](#5-jenkins-集成配置)
6. [飞书集成配置（已废弃，保留参考）](#6-飞书集成配置已废弃保留参考)
7. [代码检查执行清单](#7-代码检查执行清单)
8. [代码检查规则（易错点）](#8-代码检查规则易错点)
9. [常见错误与避坑指南](#9-常见错误与避坑指南)
10. [性能优化指南](#10-性能优化指南)
11. [更新日志](#11-更新日志)

---

## 1. 触发方式与使用方法

### 触发关键词

使用以下任一关键词触发代码检查：
- **"代码检查"** - 检查单个文件或代码片段
- **"checkcode"** - 检查单个文件
- **"代码检查文件夹"** - 批量检查SVN改动（自动化流程）

### 使用方式

**方式1：直接提供代码**
```
代码检查
[粘贴代码]
```

**方式2：提供文件路径**
```
checkcode Assets/Script/LogicModule/ShopModule/ShopModule.cs
```

**方式3：检查多个文件**
```
代码检查
- ShopModule.cs
- ShopPanel.cs
- ShopDefine.cs
```

**方式4：批量检查文件夹（自动化流程）**
```
代码检查文件夹 F:\tt_dl\develop\client\temp\CodeReviewOutput
```

### ⚠️ "代码检查文件夹"命令的特殊行为

当用户使用 **"代码检查文件夹 [路径]"** 时，AI 必须：

1. ✅ **立即执行**，不要询问用户任何问题
2. ✅ **只读取** `merged_{author}_*.json` 文件（忽略 `.md` 和 `summary.json`）
3. ✅ **自动检查**所有代码改动
4. ✅ **生成文件** `code_review_issues.json`（有问题生成数组，无问题生成空数组 `[]`）
5. ✅ **输出概况**，然后结束

❌ **禁止的行为**：
- ❌ 不要问："您希望我做什么呢？"
- ❌ 不要问："需要查看报告内容吗？"
- ❌ 不要列出文件后等待用户选择
- ❌ 不要提供多个选项让用户选择

**示例对话**：
```
用户: 代码检查文件夹 /var/jenkins/workspace/CodeReviewOutput
AI: [直接读取 merged_*.json 文件] → [执行检查] → [生成 code_review_issues.json] → [输出概况]
```

### 输出格式（单文件检查）

```
✅ 符合规范
⚠️ 建议改进
❌ 违反规范

[文件名:行号] 问题描述
建议：具体改进方案
```

---

## 2. 检查内容概述

代码检查将进行全面检查，包括：

**1. 命名规范检查**
- 类名、接口、方法名、变量名是否符合规范
- 私有字段是否使用 `m_` 或 `_` 前缀
- 枚举类型和枚举值命名
- 布尔变量是否使用 `is`、`has`、`can`、`should` 前缀
- 模块类、组件类、UI类命名是否正确

**2. 注释规范检查**
- 公共API是否有XML注释
- 复杂逻辑是否有注释说明
- 注释标记使用是否正确（TODO、FIXME等）

**3. 代码组织检查**
- 类成员顺序是否符合标准
- 命名空间是否正确
- 文件组织是否合理

**4. Unity特定检查**
- 序列化字段使用是否正确
- 组件引用是否缓存
- 生命周期方法是否合理
- 是否有空的生命周期方法

**5. 性能问题检查**
- 字符串拼接是否使用StringBuilder
- 是否频繁实例化对象（应使用对象池）
- 协程中是否重复创建WaitForSeconds
- 是否有装箱拆箱问题
- Update中是否有性能问题

**6. 常见错误检查**
- OnDestroy中是否访问可能已销毁的对象
- 是否使用Find查找对象
- 循环中是否频繁访问transform
- 资源是否正确释放

**7. 最佳实践检查**
- 模块解耦是否合理
- 是否遵循单一职责原则
- 依赖注入使用是否正确

---

## 3. 半自动化工作流程

### 流程概述

代码检查分为三个步骤，由用户和AI协作完成：

**步骤1：用户执行脚本生成JSON**
```bash
cd F:\tt_dl\develop\client\tools\build\ai
python svn_merged_review.py --folder "Assets/Script" --hours 2
```
输出文件：
- `merged_zhangheng_20260127_142324.json` - 用于AI检查
- `merged_wangxiaolong_20260127_142324.json` - 用于AI检查
- `merged_zhouhengyang_20260127_142324.json` - 用于AI检查
- `merged_summary_20260127_142324.json` - 统计摘要（可选）
- `merged_report_20260127_142324.md` - Markdown报告（可选）

**步骤2：AI检查代码并生成问题汇总**

用户提示AI：
```
代码检查文件夹 F:\tt_dl\develop\client\temp\CodeReviewOutput
```

**步骤3：用户执行脚本上传到飞书**
```bash
python upload_to_feishu.py F:\tt_dl\develop\client\temp\CodeReviewOutput\code_review_issues.json
```

---

### AI执行流程（详细）

**🛑 强制检查点制度（每个步骤完成后必须停下来验证）**

#### 步骤0：列出所有文件并确认检查范围 ⭐ 必须先执行

```bash
ls "F:\tt_dl\develop\client\temp\CodeReviewOutput"
# 确认输出后，明确：将检查 X 个文件（author1, author2, ...）
```

- ✅ 识别所有 `merged_{author}_*.json` 文件
- ✅ 忽略 `.md` 和 `summary.json` 文件
- ✅ 输出确认信息

#### 步骤1：串行读取所有 JSON 文件

**⚠️ 关键：必须串行读取，避免API速率限制**

执行流程：
```
步骤0: ls 列出所有文件
步骤1: Read merged_zhangheng_*.json → 分析 → 记录问题
步骤2: Read merged_wangxiaolong_*.json → 分析 → 记录问题
步骤3: Read merged_zhouhengyang_*.json → 分析 → 记录问题
步骤4: 汇总，生成 code_review_issues.json
```

> 并行读取多个大文件会在1-2秒内消耗50,000+ tokens，触发503错误。串行读取将消耗分散到15-30秒。

---

### ⚠️⚠️⚠️ 行号提取强制规则（极其重要）

**问题根源**：AI 极易混淆 JSON 文件的行号和源代码的实际行号。

**核心原则**：JSON 文件中已有 `start_line` 和 `end_line` 字段，**直接读取并使用**。

#### 步骤B：提取行号信息（强制执行）

对每个文件的每个 change，记录：
```
文件: XXX.cs
改动1: start_line=143, end_line=152, 问题: ...
改动2: start_line=200, end_line=215, 问题: ...
```

**🔴 具体示例**：

假设 Read 工具返回：
```
984→  {
985→    "file": "...WorldEventMessagePanel.cs",
993→    "changes": [
994→      {
995→        "start_line": 1,     ← 使用这个
996→        "end_line": 2,       ← 使用这个
...
1024→      "start_line": 41,    ← 使用这个（WaitForSeconds 问题）
1025→      "end_line": 90,      ← 使用这个
```

必须记录：改动3 = **第41-90行**（不是984、985、1024、1025！）

**JSON 数据结构**：
```json
{
  "changes": [
    {
      "start_line": 143,    // ✅ 用这个
      "end_line": 152,      // ✅ 用这个
      "code": "...",
      "added_lines": [...], // ❌ 这不是行号，是代码内容
    }
  ]
}
```

**❌ 绝对禁止**：
- 使用 JSON 文件自身的行号（984、985等）
- 使用 added_lines/deleted_lines 数组的索引
- 猜测或推断行号

**✅ 唯一允许**：
- `change['start_line']` 和 `change['end_line']` 字段的值

#### 步骤C：记录问题时使用记录的行号

```
问题记录：
{
  'file': 'Assets/Script/xxx.cs',
  'start_line': 143,   // 直接来自 JSON
  'end_line': 152,     // 直接来自 JSON
  'problem': '...',
}
```

#### 步骤D：生成 JSON 时格式要求

✅ 正确格式：
```
"代码截图": "Assets/Script/xxx.cs 从第143行到第152行"
```

❌ 错误格式：
```
"代码截图": "Assets/Script/xxx.cs 第192行"      // 来源不明
"代码截图": "Assets/Script/xxx.cs 第192-195行"  // 格式错误
```

#### 步骤E：生成前强制自查

**🛑 检查点5：生成前必须输出以下验证信息**：

```
===== 生成前验证 =====

问题1: [文件名] 从第X行到第Y行
  验证: X 来自步骤B记录的 start_line? [是/否]
  验证: Y 来自步骤B记录的 end_line? [是/否]
  验证: X 不是 JSON 文件行号? [是/否]
  验证: Y 不是编造的数字? [是/否]
  结果: [通过/失败]

总验证结果: [全部通过/有失败]
===== 验证完成 =====
```

**如果任何验证失败**：🛑 立即停止，不调用 Write 工具，回到步骤B重新查看。

---

### 过滤自动生成代码

在检查前先过滤，完全跳过以下文件：
- ❌ `Assets/Script/Table/Generate/**` - 配置表自动生成代码
- ❌ 文件头包含 `//Auto Generate Don't Edit it` 的文件
- ❌ 文件头包含 `// <auto-generated>` 的文件

**重要**：这些文件不检查、不记录到 `code_review_issues.json` 中。

### JSON 生成规范（防止格式错误）

1. **使用 Write 工具的 content 参数**（自动处理 JSON 转义）
2. **避免在"问题描述"中使用双引号**：
   - ✅ 使用单引号：`'矿都'应为'宽度'`
   - ❌ 不要用：`"矿都"应为"宽度"`（会导致JSON解析错误）
3. **特殊字符**：反斜杠、换行符用文字描述，路径用正斜杠 `/`
4. **验证**：字符串用双引号，键值对用逗号，数组末项不加逗号

### 文件分类说明

| 文件类型 | 用途 | 是否必需 |
|---------|------|---------|
| `merged_{author}_*.json` | AI用来检查代码 | ✅ 必需 |
| `code_review_issues.json` | 上传到飞书 | ✅ 必需 |
| `merged_summary_*.json` | 统计摘要 | ❌ 可选 |
| `merged_report_*.md` | Markdown报告 | ❌ 可选 |

---

## 4. code_review_issues.json 格式规范

**文件位置**：
- 固定路径：`F:\tt_dl\develop\client\temp\CodeReviewOutput\code_review_issues.json`
- 固定文件名，每次检查都会覆盖

**JSON格式示例**：
```json
[
  {
    "人员分组": "zhangheng",
    "审核人员": "机器人",
    "代码截图": "Assets/Script/UISript/Common/VideoShow/VideoShow.cs 从第143行到第152行",
    "问题描述": "硬编码字符串 login.mp4 不易维护，文件名变更时需要修改代码。改进方式：定义为常量 private const string LOGIN_VIDEO_NAME = login.mp4; 或从配置表读取。",
    "问题类型": ["建议优化"],
    "审核日期": 1737960204000
  }
]
```

**字段说明**：

| 字段 | 说明 | 示例 |
|-----|------|------|
| **人员分组** | SVN作者英文名（非中文名） | `"zhangheng"` |
| **审核人员** | 固定为"机器人" | `"机器人"` |
| **代码截图** | `"Assets/路径/文件.cs 从第X行到第Y行"` | `"Assets/Script/.../xxx.cs 从第22行到第25行"` |
| **问题描述** | 问题描述+改进方式直接拼接 | `"方法名不规范...改进方式：..."` |
| **问题类型** | 多选数组 | `["Bug"]`、`["建议优化"]` |
| **审核日期** | Unix时间戳（毫秒） | `1737960204000` |

**问题类型可选值**：
- `["Bug"]` - 代码错误
- `["违反list要求"]` - 违反规范
- `["性能问题"]` - 性能问题
- `["建议优化"]` - 建议改进
- `["判空"]` - 空值检查

**关键要点**：
- 路径必须从 `Assets/` 开始，使用正斜杠 `/`
- 格式：`从第X行到第Y行`（不是 `第X-Y行`）
- 无问题时生成空数组 `[]`

---

## 5. Jenkins 集成配置

### 命令格式

```bash
/usr/local/bin/claude --dangerously-skip-permissions "代码检查文件夹 ${tmp_dir}"
```

**关键要点**：
1. **使用双引号**（不是单引号）
   - ✅ `"代码检查文件夹 ${tmp_dir}"`
   - ❌ `'代码检查文件夹 {tmp_dir}'`（单引号不支持变量替换）
2. **变量格式**：`${tmp_dir}` 或 `$tmp_dir`（不是 `{tmp_dir}`）
3. **路径格式**：
   - Jenkins (Linux)：`/var/jenkins/workspace/CodeReviewOutput`
   - Windows：`F:\tt_dl\develop\client\temp\CodeReviewOutput`

### 常见错误和修正

| 错误命令 | 问题 | 正确命令 |
|---------|------|---------|
| `'代码检查文件夹 {tmp_dir}'` | 单引号 + 错误变量格式 | `"代码检查文件夹 ${tmp_dir}"` |
| `"代码检查文件夹 {tmp_dir}"` | 缺少 `$` 符号 | `"代码检查文件夹 ${tmp_dir}"` |
| `'代码检查文件夹 ${tmp_dir}'` | 单引号不支持变量替换 | `"代码检查文件夹 ${tmp_dir}"` |

### 安全性说明

- `--dangerously-skip-permissions` 会跳过所有权限确认
- 仅在受信任的 Jenkins 环境中使用
- 建议限制 Jenkins 任务的执行权限

---

## 6. 飞书集成配置（已废弃，保留参考）

> 以下内容已被半自动化流程替代，保留仅供参考。

### 应用凭证

- APP ID: `cli_a8ff872ff6b9d00b`
- App Secret: `<FEISHU_APP_SECRET>`

### DL前端代码审核表

- 表格URL: https://lingrengame.feishu.cn/base/GCBebHJLxaqgaPsuyQkcPZbRn3c
- app_token: `GCBebHJLxaqgaPsuyQkcPZbRn3c`
- table_id: `tblXVZHMzmwoZZc4`（注意是**两个Z**）

### API调用示例

```bash
# 1. 获取访问令牌
TOKEN=$(curl -s -X POST "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal" \
  -H "Content-Type: application/json; charset=utf-8" \
  -d '{"app_id":"cli_a8ff872ff6b9d00b","app_secret":"<FEISHU_APP_SECRET>"}' \
  | grep -o '"tenant_access_token":"[^"]*"' | cut -d'"' -f4)

# 2. 准备数据（写入文件以支持中文）
cat > /tmp/review_data.json << 'EOF'
{
  "fields": {
    "人员分组": "zhangheng",
    "审核人员": "机器人",
    "代码截图": "GodSkillModule.cs 从第22行到第25行",
    "问题描述": "方法名 funcText() 不符合规范。改进方式：重命名为 TestFunction()。",
    "问题类型": ["建议优化"],
    "审核日期": 1737619200000
  }
}
EOF

# 3. 提交记录
curl -s -X POST "https://open.feishu.cn/open-apis/bitable/v1/apps/GCBebHJLxaqgaPsuyQkcPZbRn3c/tables/tblXVZHMzmwoZZc4/records" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json; charset=utf-8" \
  -d @/tmp/review_data.json
```

**重要提示**：
- ⚠️ table_id 是 `tblXVZHMzmwoZZc4`（**两个Z**），不是 `tblXVZHMzmwoZc4`（一个Z）
- ⚠️ 必须使用文件方式传递JSON（`-d @file.json`），直接传中文有编码问题
- ⚠️ 必须添加 `charset=utf-8` 到 Content-Type 头

---

## 7. 代码检查执行清单

### 执行前准备

- [ ] 已串行读取所有 `merged_*.json` 文件
- [ ] 已准备好执行清单

---

### ⚠️ 强制分步执行规则（防止遗漏检查项）

对每个文件的每个改动，必须强制输出14个步骤的结果：

```
==== 文件：{文件名} ====
改动范围：第{start_line}-{end_line}行

【步骤0】过滤自动生成代码
结果：✅ 不是自动生成代码 / ❌ 跳过（自动生成）

【步骤1】硬编码和魔法数字
结果：✅ 无问题 / ❌ 发现问题：...

【步骤2】空方法和未实现代码
结果：✅ 无问题 / ❌ 发现问题：...

【步骤3】注释质量
结果：✅ 无问题 / ❌ 发现问题：...

【步骤4】代码组织
结果：✅ 无问题 / ❌ 发现问题：...

【步骤5】命名规范
结果：✅ 无问题 / ❌ 发现问题：...

【步骤6】性能问题
结果：✅ 无问题 / ❌ 发现问题：...

【步骤7】Unity特定检查
结果：✅ 无问题 / ❌ 发现问题：...

【步骤8】注释代码和冗余代码 ⚠️ 高频遗漏项
结果：✅ 无问题 / ❌ 发现问题：...

【步骤9】空值检查
结果：✅ 无问题 / ❌ 发现问题：...

【步骤10】异常处理
结果：✅ 无问题 / ❌ 发现问题：...

【步骤11】内存泄漏风险
结果：✅ 无问题 / ❌ 发现问题：...

【步骤12】最佳实践
结果：✅ 无问题 / ❌ 发现问题：...

【步骤13】线程安全（如适用）
结果：✅ 无问题 / ⚪ 不适用 / ❌ 发现问题：...
```

**强制要求**：
- 即使某步骤"无问题"，也必须输出"✅ 无问题"
- 不允许省略任何步骤
- 必须具体说明发现的问题

---

### 核心检查清单（逐文件逐改动执行）

#### 0. 过滤自动生成代码（第一步）⭐⭐⭐

跳过以下文件（完全不检查不记录）：
- [ ] 路径匹配 `Assets/Script/Table/Generate/**`
- [ ] 文件头包含 `//Auto Generate Don't Edit it`
- [ ] 文件头包含 `// <auto-generated>`

#### 1. 硬编码和魔法数字 ⭐⭐⭐ 高频遗漏项

**必查项**：
- [ ] 硬编码文件名/资源名（如 `"login.mp4"`, `"hd_bg_21"`）
- [ ] 硬编码路径（如 `"Assets/UI/..."`）
- [ ] 硬编码URL
- [ ] 魔法数字（除常见的 0, 1, -1, 0.5f）

**⚠️ 例外：以下不算硬编码**：
- `"UI_XXX_YYY".ToLanguage()` - 本地化键
- `"UI_XXX_YYY".ToLanguageF(...)` - 带参数的本地化键
- `TDLanguageTable.Get("UI_XXX_YYY")` - 从语言表读取
- `m_Kernel.SetBool(self, "ClientIsXxx", true)` - Kernel 属性系统（项目标准做法）

**示例**：
```csharp
// ❌ 应该报告
string bg = "hd_bg_21";
int maxLevel = 100;

// ✅ 不报告（本地化键）
land.text = "UI_SLGMapPanel_LandNum".ToLanguageF(data.territory);

// ✅ 不报告（Kernel属性系统）
m_Kernel.SetBool(self, "ClientIsNoSetAvatarColor", true);
```

#### 2. 空方法和未实现代码

- [ ] 空方法体是否有注释说明用途
- [ ] 是否缺少 `TODO:` 或 `FIXME:` 标记

```csharp
// ❌ 应该报告
public void ReqEnterWaitScene() { }

// ✅ 正确
public void ReqEnterWaitScene()
{
    // TODO: 实现进入准备场景的网络协议
}
```

#### 3. 注释质量

- [ ] 公共API是否有XML注释
- [ ] 注释中是否有**拼写错误**
- [ ] 注释是否清晰准确
- [ ] 复杂逻辑是否有注释
- [ ] 注释标记使用是否正确（TODO、FIXME、HACK、NOTE、WARNING）

#### 3.5. 代码组织

- [ ] 类成员顺序：常量→静态字段→序列化字段→私有字段→属性→生命周期方法→公共方法→私有方法→事件处理
- [ ] 命名空间是否正确（`LR` / `SoulEngine`）
- [ ] 文件组织是否合理

#### 4. 命名规范

- [ ] 类名、方法名、变量名符合规范
- [ ] 私有字段使用 `m_` 或 `_` 前缀
- [ ] 布尔变量使用 `is`/`has`/`can`/`should` 前缀
- [ ] 枚举命名正确
- [ ] 模块/组件/UI类命名正确（Module/GOC/Panel/Page后缀）
- [ ] ⚠️ **注意**：本项目公共属性使用 **camelCase**（如 `isPlayBgSound`），不是 PascalCase

#### 5. 性能问题

- [ ] 字符串拼接使用 `StringBuilder`（循环中）
- [ ] 频繁创建对象应使用对象池
- [ ] 协程中重复创建 `WaitForSeconds`（应缓存）
- [ ] 是否有装箱拆箱问题
- [ ] Update中是否有昂贵操作
- [ ] **Update或高频循环中使用 LINQ**（会产生GC垃圾）
- [ ] 循环中使用 `new` 创建对象

```csharp
// ❌ 应该报告：Update 中使用 LINQ
void Update()
{
    var enemies = allObjects.Where(o => o.type == "enemy").ToList(); // 每帧GC
}

// ✅ 正确
void Update()
{
    m_EnemyList.Clear();
    for (int i = 0; i < allObjects.Count; i++)
        if (allObjects[i].type == "enemy") m_EnemyList.Add(allObjects[i]);
}
```

#### 6. Unity特定检查

- [ ] 序列化字段使用 `[SerializeField]`，避免公共字段
- [ ] 组件引用已缓存（避免在Update中GetComponent）
- [ ] 生命周期方法合理（Awake初始化自身，Start初始化依赖）
- [ ] 没有空的生命周期方法
- [ ] 资源正确释放
- [ ] 没有使用 `GameObject.Find`
- [ ] 循环中不频繁访问 transform（应缓存）
- [ ] 正确处理销毁后的空值检查

#### 7. 注释代码和冗余代码 ⭐⭐ 易遗漏项

- [ ] 注释掉的代码是否需要删除
- [ ] 是否保留了大段"僵尸代码"
- [ ] 调试用临时代码是否需要删除
- [ ] TODO 标记是否长期未处理

```csharp
// ❌ 应该报告：旧代码注释未删除
// m_ScrollView.Refresh(m_DameageList.Count);
m_RewardRoot.RefreshCell(m_RewardTemp, m_DameageList.Count, OnRewardUpdate);
```

#### 8. 空值检查和判空 ⭐⭐

- [ ] 访问对象前是否进行空值检查
- [ ] 链式调用是否有空值保护
- [ ] 数组/列表访问前是否检查边界

```csharp
// ❌ 应该报告
m_TabPage.SetSelectIndex(index);

// ✅ 正确
if (m_TabPage != null)
    m_TabPage.SetSelectIndex(index);
// 或
m_TabPage?.SetSelectIndex(index);
```

#### 9. 异常处理

- [ ] 是否捕获了过于宽泛的异常（`catch Exception`）
- [ ] 异常是否被正确处理或记录
- [ ] 是否有空的 catch 块（吞没异常）

#### 10. 内存泄漏风险

- [ ] 事件订阅是否在销毁时取消
- [ ] 协程是否在销毁时停止
- [ ] 是否有循环引用
- [ ] Texture/Sprite等资源是否正确释放

```csharp
// ❌ 应该报告：订阅后未取消
void Start() { EventManager.OnPlayerDeath += HandlePlayerDeath; }
// 缺少 OnDestroy 中的取消订阅

// ✅ 正确
void OnDestroy() { EventManager.OnPlayerDeath -= HandlePlayerDeath; }
```

#### 11. 最佳实践检查

- [ ] 模块解耦合理（通过接口和依赖注入通信）
- [ ] 遵循单一职责原则
- [ ] 依赖注入使用正确（通过 `m_Kernel.GetModule<T>()`）
- [ ] 事件系统使用合理

#### 12. 线程安全检查（多线程环境适用）

- [ ] Lock 范围是否尽可能小
- [ ] 多线程环境下是否误用非线程安全容器
- [ ] `lock` 关键字使用正确（锁对象应是私有 readonly）
- [ ] 是否有死锁风险

```csharp
// ❌ 应该报告：Lock 范围过大
lock (m_LockObject) { ProcessData(); UpdateUI(); SaveToDatabase(); }

// ✅ 正确：Lock 范围最小化
object dataCopy;
lock (m_LockObject) { dataCopy = m_Data.Clone(); }
ProcessData(dataCopy); // 耗时操作在锁外
```

---

### code_review_issues.json 记录原则 ⭐⭐⭐

**只记录需要改进的问题，不记录好的改动**：

✅ **应该记录**：Bug、违反规范、性能问题、硬编码字符串、空方法体、注释错误等

❌ **不应该记录**：
- 正向优化（switch 改为配置表读取）
- 性能提升（优化算法）
- 代码重构（提取方法、消除重复）
- 添加有意义的注释
- 任何"此改动无问题"、"保持当前实现即可"的内容

> code_review_issues.json 是**问题清单**，不是**改动日志**。

---

### 生成前最后检查

格式和路径检查：
- [ ] ❌ 禁止使用 JSON 文件自身的行号
- [ ] ✅ 使用 JSON 中的 `start_line` 和 `end_line` 字段
- [ ] ✅ 路径使用 `Assets/` 开头的相对路径
- [ ] ✅ 使用正斜杠 `/` 不是反斜杠 `\`
- [ ] ✅ 格式：`从第X行到第Y行`（不是"第X-Y行"）
- [ ] ✅ 不记录正向优化和无问题的改动

---

### 执行流程示例

```
步骤1: 串行读取 merged_wangxiaolong_*.json
步骤2: 过滤自动生成代码
步骤3: 对每个文件逐个检查：

  文件: MonsterSiegePage.cs（第253-275行）
    [1] 检查硬编码: ✅ 无
    [2] 检查空方法: ✅ 无
    [3] 检查注释: ❌ 发现"矿都"拼写错误 → 记录问题1
    [4-13] 继续检查其他项...

  文件: MonsterSiegePanel.cs（第31-53行）
    [1] 检查硬编码: ❌ 发现"hd_bg_21" → 记录问题2
    [2-13] 继续检查其他项...

步骤4: 汇总问题，生成前验证所有行号
步骤5: 调用 Write 工具生成 code_review_issues.json
步骤6: 输出检查概况
```

---

## 8. 代码检查规则（易错点）

### 规则1：遵循项目规范，不是通用规范

**优先级**：项目规范 > C# 官方规范 > 通用最佳实践

**错误案例**：
```csharp
public bool isPlayBgSound { get; set; }

// ❌ 错误判断：属性命名应用 IsPlayBgSound
// ✅ 正确判断：符合项目规范（项目大量使用 camelCase 命名属性）
```

**验证方法**：先搜索项目中的实际命名习惯，保持一致性。

---

### 规则2：区分性能优化和代码冗余

判断代码是否冗余时，必须考虑**性能影响**。

**错误案例**：
```csharp
// if-else 是性能最优方案，只调用1次 GetFormat
if (nextSubLv >= m_GodLevel)
    serverNextLvTips = TDLanguageTable.GetFormat("fenghao100", ...);
else
    serverNextLvTips = TDLanguageTable.GetFormat("fenghao", ...);

// ❌ 错误判断：else 分支冗余，建议改为先赋默认值再 if 判断
// ✅ 正确判断：if-else 是性能最优（满足条件时只调用1次，而非2次）
```

---

### 规则3：理解代码意图，不要表面判断

看到重复代码时，先判断是否是**替换**操作。

**错误案例**：
```csharp
// diff 显示
- int audioPID = audioModule.PlayEffSound(audioId, trans, AudioLayer.Voice);
+ int audioPID = audioModule.PlayEffSound(audioId, trans);

// ❌ 错误判断：重复声明变量 audioPID（Bug）
// ✅ 正确判断：删除旧调用，添加新调用（正常重构）
```

**关键**：`-` 和 `+` 标记表示**删除和新增**，不是重复。

---

### 规则4：硬编码和魔法数字的判断标准

**应该报告**：
- 硬编码文件名/资源名：`if (m_ABPath.Contains("login.mp4"))`
- 魔法数字：`int m_GodLevel = 100;`

**可以接受**：
- 常见默认值：`for (int i = 0; i < count; i++)`、`float timeout = 1.0f;`

**项目特定例外 - Kernel 属性系统**：
```csharp
// ✅ 不报告为硬编码（这是项目标准的ECS属性系统）
m_Kernel.SetBool(self, "ClientIsNoSetAvatarColor", true);
m_Kernel.SetString(m_Self, "ClientAvatarDecorate", avatarDecorate);
```

---

### 规则5：代码检查的优先级

1. **🔴 Bug**（必须修复）：编译错误、运行时错误、逻辑错误
2. **🟡 违反规范**（应该修复）：违反项目规范、安全问题、性能严重问题
3. **🟢 建议优化**（可选）：硬编码字符串、魔法数字、代码可读性

**报告原则**：
- 🔴 Bug：立即报告
- 🟡 违反规范：报告前验证项目规范
- 🟢 建议优化：评估影响后再报告，避免过多噪音

---

### 规则6：代码检查自查清单

**命名规范**：
- [ ] 是否搜索了项目中的实际命名习惯？
- [ ] 是否使用项目规范而不是通用规范？

**逻辑判断**：
- [ ] 是否考虑了性能影响？
- [ ] 是否理解了代码的真实意图？
- [ ] diff 中的 `-`/`+` 是删除和新增，不是重复

**问题严重度**：
- [ ] 是否正确区分了 Bug、违反规范、建议优化？

**避免误报**：
- [ ] 是否有可能是正常重构操作？
- [ ] 是否符合项目特殊约定？

---

### 规则7：检查结果模板

**报告格式**：
```markdown
## ❌ 问题：[问题标题]

**文件**: [文件名]
**行号**: 第 X-Y 行（来自 start_line/end_line）
**类型**: [Bug/违反规范/建议优化]

**代码**: [相关代码，带 +/- 标记]

**问题描述**: [简洁描述]。改进方式：[具体建议]。

**代码截图**: [文件名] 从第X行到第Y行
```

**飞书提交格式**：
- **人员分组**: SVN 作者英文名
- **审核人员**: "机器人"
- **代码截图**: "文件名 从第X行到第Y行"
- **问题描述**: "问题描述+改进方式"（直接拼接，不用【】）
- **问题类型**: `["Bug"]` / `["违反list要求"]` / `["建议优化"]`
- **审核日期**: Unix时间戳（毫秒）

---

## 9. 常见错误与避坑指南

### 错误1：代码检查文件夹必须生成输出文件

**错误案例**：完成了代码检查并输出结果，但忘记生成 `code_review_issues.json` 文件。

**正确流程**：
```
步骤1: 串行读取 merged_*.json
步骤2: 分析代码，记录问题
步骤3: ✅ 必须使用 Write 工具生成 code_review_issues.json
步骤4: 输出检查概况
```

**自查清单**：
- [ ] 已读取所有 `merged_*.json` 文件
- [ ] 已过滤自动生成代码
- [ ] 已分析所有代码改动
- [ ] **已使用 Write 工具生成 `code_review_issues.json`** ⚠️
- [ ] 已输出检查概况

> 每次执行命令都必须**重新生成**该文件（覆盖旧文件），不能假设文件已存在。

---

### 错误2：行号错误（最严重、最高频）⚠️⚠️⚠️

**典型错误**：
```
JSON 文件第192行：
"float viewWidth = ... // 矿都"

❌ 错误：
"代码截图": "MonsterSiegePage.cs 从第192行到第192行"

✅ 正确：
"代码截图": "MonsterSiegePage.cs 从第253行到第275行"
（253和275来自 JSON 中的 start_line 和 end_line 字段）
```

**根本原因**：AI 看到代码在 JSON 的第192行，误认为这是源代码行号。

**解决**：直接使用 JSON 中的 `start_line` 和 `end_line` 字段，这就是源代码的实际行号。

---

### 错误3：不要误判不同函数中的同名局部变量为重复声明

**错误案例**：
```csharp
// ❌ 错误判断：重复声明变量 containerPos（Bug）

// 第一个函数
public void SendAdventureSoulCardStone(ObjectID stoneObj)
{
    int containerPos = m_Kernel.GetContainerPos(stoneObj); // 第一次声明
    ...
}

// 第二个函数
public void SendReturnSoulCardStone(ObjectID stoneObj)
{
    int containerPos = m_Kernel.GetContainerPos(stoneObj); // 第二次声明（不同函数！）
    ...
}

// ✅ 正确判断：两个不同函数中的同名局部变量，符合 C# 作用域规则，不应报告
```

**判断规则**：

| 情况 | 是否重复声明 |
|------|-------------|
| 同一函数中声明两次 | ❌ 是重复声明（Bug） |
| 不同函数中各声明一次 | ✅ 合法，不报告 |
| 同一函数不同作用域 | ✅ 合法，不报告 |
| 类字段和局部变量同名 | ✅ 合法，不报告 |

---

## 10. 性能优化指南

### 代码审核流程的Token消耗分析

**实际案例统计**：

| 步骤 | Token消耗 | 占比 | 耗时 |
|------|-----------|------|------|
| SVN查询 | 3,500 | 6% | 10秒 |
| 读取文件 | 1,500 | 2% | 5秒 |
| 代码分析 | 2,000 | 3% | 20秒 |
| **修改CLAUDE.md** | **48,000** | **79%** ⚠️ | **3分钟** |
| 重新提交3次 | 4,500 | 8% | 1分钟 |
| **总计** | **61,000** | **100%** | **~5分钟** |

**核心问题**：
1. **CLAUDE.md重复读取**（最严重）：Edit工具每次调用都会读取整个文件（3600+行），4次Edit = ~40,000 tokens
2. **串行提交多个问题**：每个问题单独获取token和提交
3. **基于假设修改文档**：未验证就修改，失败后又改回来，消耗10倍token

### 优化方案

**1. 避免不必要的文档修改（最重要）**

```
❌ 错误流程：
用户质疑 → 立即修改文档 → 测试失败 → 再改回来
Token消耗：48,000

✅ 正确流程：
用户质疑 → 先测试验证 → 确认后再决定是否修改
Token消耗：1,500

节省：46,500 tokens（77%）
```

**2. 串行读取（避免API速率限制）**

并行读取多个大文件会在1-2秒内消耗50,000+ tokens，触发503错误。应逐个读取文件并立即分析。

**3. 精确读取文件**

使用 offset 和 limit 参数，只读取需要的部分，避免读取整个大文件。

---

## 11. 更新日志

- v1.17 (2026-01-29): 添加强制检查点制度，要求生成 JSON 前必须输出验证信息
- v1.16 (2026-01-29): 强化行号提取规则，添加具体操作步骤和示例
- v1.15 (2026-01-29): 修正 v1.14 错误，简化行号提取规则（直接使用 start_line/end_line 字段）
- v1.13 (2026-01-29): 添加"强制分步执行规则"，要求输出14个检查步骤的结果
- v1.12 (2026-01-27): 调整为半自动化流程，规范 code_review_issues.json 输出格式
- v1.11 (2026-01-24): 添加性能优化指南
- v1.10 (2026-01-23): 添加飞书集成，完整的自动审核流程
- v1.9 (2026-01-23): 添加代码检查协议，定义触发关键词
- v1.8 (2026-01-23): 大幅扩展代码规范章节
- v1.7 (2026-01-23): 添加常见问题和注意事项

---

*本文档由 CLAUDE.md 整理而来，最后更新：2026-03-13*
