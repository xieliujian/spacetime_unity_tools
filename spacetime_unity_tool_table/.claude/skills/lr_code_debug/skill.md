# 排查问题技能 (Bug Troubleshooting)

## 技能描述

系统化的bug排查流程，分三个阶段执行：扫描代码结构 → 诊断问题原因 → 修复并自测。

## 触发关键词

- "排查问题"
- "debug"
- "查找bug"
- "问题诊断"
- "troubleshoot"

## 使用方式

### 基本用法

```
排查问题 [模块名/文件名] [问题描述]
```

### 示例

```
排查问题 ShopPanel 打开后点击关闭按钮没反应
```

```
debug WorldEventMessagePanel 协程没有停止导致内存泄漏
```

```
查找bug DynamicBoneModule Update方法卡顿
```

## 三阶段执行流程

### 阶段1：代码扫描 (Code Scanning)

**目标**: 理解代码结构和上下文

**执行步骤**:

1. **确定扫描范围**
   - 根据问题描述确定相关模块/文件
   - 使用 Glob 查找相关文件
   - 识别主文件和依赖文件

2. **读取核心文件**
   - 主类文件
   - 相关的 partial class 文件
   - 依赖的模块文件（如需要）

3. **分析代码结构**
   - 类继承关系（继承自哪个基类）
   - 主要字段和属性
   - 关键方法（生命周期、公共方法、事件处理）
   - 依赖的其他模块（通过 `m_Kernel.GetModule<T>()`）
   - 事件订阅和回调
   - 协程使用情况
   - UI组件引用（序列化字段）

4. **输出代码结构摘要**
4. **将代码结构摘要压缩优化，以当前相关文件命名分文件写入skills/project-module/目录下，下次排查问题遇到相关的文件直接阅读，不需要再去分析**

```markdown
## 代码结构摘要

### 文件信息
- 主文件: Assets/Script/UISript/ShopPanel/ShopPanel.cs
- 相关文件: ShopPanel_Logic.cs, ShopPanel_Net.cs

### 类结构
- 类名: ShopPanel
- 继承: AbstractPanel
- 命名空间: LR

### 关键字段
- m_CloseBtn: Button - 关闭按钮
- m_ShopModule: ShopModule - 商店模块引用
- m_ItemList: List<ShopItem> - 商品列表

### 关键方法
- OnCreate() - 初始化，绑定事件
- OnOpen(object[] args) - 打开面板
- OnClose() - 关闭面板
- OnClickCloseBtn() - 关闭按钮点击事件

### 事件订阅
- m_CloseBtn.onClick += OnClickCloseBtn
- EventManager.OnShopRefresh += OnShopRefresh

### 依赖模块
- ShopModule - 商店逻辑
- BagModule - 背包系统

### 协程
- RefreshCoroutine() - 刷新协程
```

**⚠️ 重要**: 扫描完成后，**立即进入阶段2**，不要等待用户确认。

---

### 阶段2：问题诊断 (Problem Diagnosis)

**目标**: 定位可能的问题所在

**执行步骤**:

1. **分析问题描述**
   - 提取关键信息（症状、触发条件、影响范围）
   - 确定问题类型（功能失效、性能问题、崩溃等）

2. **检查常见bug类型**

根据问题描述和代码结构，检查以下常见bug模式：

#### 2.1 空引用 (NullReferenceException)

**检查点**:
- 序列化字段是否未赋值（Inspector中）
- 组件引用是否在使用前获取
- 模块引用是否在 OnInit/OnOpen 中初始化
- 访问对象前是否进行空值检查

**示例**:
```csharp
// ❌ 可能导致空引用
m_CloseBtn.onClick.AddListener(OnClickCloseBtn);

// ✅ 正确做法
if (m_CloseBtn != null)
{
    m_CloseBtn.onClick.AddListener(OnClickCloseBtn);
}
```

#### 2.2 生命周期问题

**检查点**:
- Awake/Start/OnCreate/OnOpen 的调用顺序
- OnDestroy/OnClose 中访问可能已销毁的对象
- 初始化顺序依赖问题

**示例**:
```csharp
// ❌ 在 Awake 中访问其他对象可能未初始化
void Awake()
{
    m_ShopModule.Initialize(); // ShopModule 可能还未创建
}

// ✅ 在 Start 或 OnOpen 中访问
void Start()
{
    m_ShopModule = m_Kernel.GetModule<ShopModule>();
}
```

#### 2.3 事件未取消订阅 (内存泄漏)

**检查点**:
- 事件订阅是否在 OnDestroy/OnClose 中取消
- 协程是否在销毁时停止
- 定时器是否清理

**示例**:
```csharp
// ❌ 订阅后未取消
void OnOpen()
{
    EventManager.OnShopRefresh += OnShopRefresh;
}

// ✅ 在关闭时取消订阅
void OnClose()
{
    EventManager.OnShopRefresh -= OnShopRefresh;
}
```

#### 2.4 协程问题

**检查点**:
- 协程是否重复启动
- 协程是否在对象销毁前停止
- 协程中是否访问已销毁的对象
- WaitForSeconds 是否重复创建

**示例**:
```csharp
// ❌ 重复启动协程
void Update()
{
    StartCoroutine(RefreshCoroutine()); // 每帧都启动新协程
}

// ✅ 检查是否已启动
Coroutine m_RefreshCoroutine;
void StartRefresh()
{
    if (m_RefreshCoroutine == null)
    {
        m_RefreshCoroutine = StartCoroutine(RefreshCoroutine());
    }
}
```

#### 2.5 UI事件绑定问题

**检查点**:
- 事件绑定是否在 OnCreate 中执行
- 按钮是否被其他UI遮挡（Raycast Target）
- 事件是否被重复绑定
- 事件处理方法是否有异常

**示例**:
```csharp
// ❌ 重复绑定
void OnOpen()
{
    m_CloseBtn.onClick.AddListener(OnClickCloseBtn); // 每次打开都绑定
}

// ✅ 只在 OnCreate 中绑定一次
void OnCreate()
{
    m_CloseBtn.onClick.AddListener(OnClickCloseBtn);
}
```

#### 2.6 性能问题

**检查点**:
- Update 中是否有昂贵操作
- 是否使用 LINQ（产生GC）
- 字符串拼接是否使用 StringBuilder
- 是否频繁创建对象（应使用对象池）
- 循环中是否有性能敏感操作

**示例**:
```csharp
// ❌ Update 中使用 LINQ
void Update()
{
    var enemies = allObjects.Where(o => o.type == "enemy").ToList();
}

// ✅ 使用传统循环
void Update()
{
    m_EnemyList.Clear();
    for (int i = 0; i < allObjects.Count; i++)
    {
        if (allObjects[i].type == "enemy")
            m_EnemyList.Add(allObjects[i]);
    }
}
```

#### 2.7 逻辑错误

**检查点**:
- 条件判断是否正确
- 状态管理是否有遗漏
- 边界条件是否处理
- 数据同步是否正确

#### 2.8 多线程问题

**检查点**:
- 是否在非主线程访问 Unity API
- 是否有线程安全问题
- Lock 范围是否合理
- 是否使用非线程安全容器

#### 2.9 资源加载问题

**检查点**:
- AssetBundle 是否正确加载
- Resources.Load 路径是否正确
- 资源是否已释放
- 异步加载是否完成

#### 2.10 网络协议问题

**检查点**:
- 消息是否正确发送
- 消息处理是否注册
- 超时是否处理
- 错误码是否检查

#### 2.11 控制流导致关键代码未执行 ⭐ 真实案例

**检查点**:
- 提前返回（early return）是否跳过了关键初始化代码
- 条件判断是否导致必要的代码分支未执行
- 标志位（flag）的设置时序是否正确
- 关键代码是否依赖于不稳定的条件

**真实案例: ItemTipsPanel 首次打开高度错误**

**问题现象**:
- 第一次打开 ItemTipsPanel：高度计算错误，超出屏幕
- 后续打开：高度正常

**根本原因**:
```csharp
// PostionAdjust() 方法
public void PostionAdjust()
{
    if (m_JustUseAlignAdjuster)
    {
        return;  // ← 提前返回，跳过了关键代码
    }

    if (m_NotUseAlignAdjuster)
    {
        return;
    }

    Canvas.ForceUpdateCanvases();  // ← 这行代码永远不会执行（当 m_JustUseAlignAdjuster=true 时）
    SetAlignAndOffset(m_AlignType, m_OffsetX, m_OffsetY, m_AlignPosInViewport);
}
```

**调用链分析**:
1. `BagHelper.OpenItemTips()` 默认设置 `justUseAlignAdjuster = true`
2. `ItemTipsPanel.JustUseAlignAdjuster(true)` 设置 `m_JustUseAlignAdjuster = true`
3. `PostionAdjust()` 因标志位提前返回
4. `Canvas.ForceUpdateCanvases()` 未执行 → Layout 未更新
5. 首次打开：Layout 数据错误 → 高度计算错误
6. 后续打开：Layout 数据已从上次更新 → 高度正常

**解决方案**:
```csharp
// 在所有对齐方法之前统一执行 ForceUpdateCanvases()
UIHelper.SetActiveViaScale(m_TipsRoot.gameObject, true);

// 修复：强制更新Canvas，确保Layout完全计算完成（无论使用哪种对齐方式都需要正确的高度）
// 原因：当m_JustUseAlignAdjuster=true时，PostionAdjust()会提前返回，导致其内部的ForceUpdateCanvases()不执行
// 但AlignAdjuster.RefreshAlign()也需要正确的高度，所以必须在对齐计算前强制更新
Canvas.ForceUpdateCanvases();

PostionAdjust();  // 可能提前返回

if (!m_NotUseAlignAdjuster)
{
    m_AlignAdjuster.RefreshAlign();  // 也需要正确的高度
}
```

**关键教训**:
- ✅ 关键的初始化代码不应该放在条件分支后面
- ✅ 如果多个代码路径都需要某个初始化，应该提前到分支之前执行
- ✅ 标志位控制的是"使用哪种方法"，不应该控制"是否初始化"
- ✅ 尊重原有设计意图：PostionAdjust() 的条件判断是为了避免两种对齐方法冲突

**通用模式**:
```csharp
// ❌ 错误模式：关键代码在条件分支后
void Initialize()
{
    if (m_UseMethodA) return;

    CriticalSetup();  // ← 当使用方法A时永远不会执行
    UseMethodB();
}

// ✅ 正确模式：关键代码在分支前
void Initialize()
{
    CriticalSetup();  // ← 无论使用哪种方法都会执行

    if (m_UseMethodA)
    {
        UseMethodA();
    }
    else
    {
        UseMethodB();
    }
}
```

3. **输出可能的问题位置**

根据分析结果，输出 3-5 个最可能的问题位置：

```markdown
## 🔍 可能的问题位置

根据问题描述"[用户的问题描述]"和代码分析，以下是可能的问题原因：

### 1. [文件名:行号] 可能原因标题

**问题类型**: 空引用 / 生命周期 / 事件泄漏 / 协程 / 性能 / 逻辑错误

**具体位置**:
```csharp
// 显示相关代码片段（5-10行）
```

**可能原因**:
- 详细说明为什么这里可能是问题所在
- 列出具体的症状和这个位置的关联

**如何验证**:
- 添加日志：`Debug.Log("检查点1: xxx");`
- 检查条件：在 Inspector 中查看 xxx 字段
- 断点调试：在第 X 行设置断点

**修复建议**:
- 简要说明如何修复（详细修复在阶段3）

---

### 2. [文件名:行号] 可能原因标题

...（重复上述格式）

---

### 3. [文件名:行号] 可能原因标题

...

---

## 📌 下一步操作

请告诉我要检查哪个位置？

- 输入 **1/2/3** 选择单个位置
- 输入 **all** 检查所有位置
- 输入 **more** 查看更多可能位置
- 输入 **rescan** 重新扫描代码
```

**⚠️ 重要**: 诊断完成后，**必须等待用户选择**，不能自动进入阶段3。

---

### 阶段3：修复与自测 (Fix & Self-Test)

**目标**: 解决问题并验证

**执行步骤**:

1. **详细分析选中的位置**
   - 读取相关代码的完整上下文
   - 分析问题的根本原因
   - 评估修复的影响范围

2. **提出修复方案**

```markdown
## 🔧 修复方案

### 问题分析

**根本原因**:
- 详细说明问题的根本原因
- 为什么会导致用户描述的症状

**影响范围**:
- 这个问题会影响哪些功能
- 是否有其他地方也存在类似问题

### 修复方案

**方案1: [方案名称]** (推荐)

**修改内容**:
```csharp
// ===== 修改前 =====
[显示原代码，带行号]

// ===== 修改后 =====
[显示修改后的代码，带行号]
```

**修复原理**:
- 说明为什么这样修改可以解决问题
- 修改的关键点是什么

**优点**:
- 列出这个方案的优点

**缺点**:
- 列出这个方案的缺点（如果有）

---

**方案2: [备选方案]** (备选)

...（如果有多个方案）

---

### 推荐方案

推荐使用 **方案1**，因为：
- 原因1
- 原因2
```

3. **提供自测方案**

```markdown
## 🧪 自测方案

### 测试前准备

1. **备份代码**
   - 提交当前代码到版本控制
   - 或创建代码备份

2. **检查依赖**
   - 确认相关模块是否正常
   - 检查配置表数据

### 测试步骤

#### 步骤1: 复现问题

1. 操作步骤：
   - 第1步：xxx
   - 第2步：xxx
   - 第3步：xxx

2. 预期结果：
   - 出现问题症状：xxx

#### 步骤2: 应用修复

1. 修改代码（见上方修复方案）
2. 保存文件
3. 等待 Unity 重新编译

#### 步骤3: 验证修复

1. 操作步骤：
   - 第1步：xxx
   - 第2步：xxx
   - 第3步：xxx

2. 预期结果：
   - ✅ 问题已解决：xxx
   - ✅ 功能正常工作

#### 步骤4: 回归测试

测试可能受影响的其他功能：

1. **功能A**: [测试步骤]
2. **功能B**: [测试步骤]
3. **功能C**: [测试步骤]

### 测试场景

需要测试的场景：

- [ ] 正常流程
- [ ] 边界条件（如：空列表、最大值）
- [ ] 异常情况（如：网络断开、资源缺失）
- [ ] 性能测试（如：大量数据）

### 可能的副作用

⚠️ 注意以下可能的副作用：

1. **副作用1**: [描述]
   - 如何检查：xxx
   - 如何避免：xxx

2. **副作用2**: [描述]
   - 如何检查：xxx
   - 如何避免：xxx

### 日志验证

在关键位置添加日志，验证修复是否生效：

```csharp
Debug.Log($"[ShopPanel] OnClickCloseBtn called, m_CloseBtn={m_CloseBtn}");
```

预期日志输出：
```
[ShopPanel] OnClickCloseBtn called, m_CloseBtn=Button (UnityEngine.UI.Button)
```
```

4. **询问是否执行修复**

```markdown
## ❓ 是否执行修复？

请选择：

- 输入 **yes** 或 **y** - 执行修复（方案1）
- 输入 **2** - 执行备选方案2
- 输入 **no** 或 **n** - 不执行，我自己修改
- 输入 **modify** - 我想修改方案
```

5. **执行修复**（如果用户确认）

使用 Edit 工具修改代码，然后输出：

```markdown
## ✅ 修复已完成

### 修改的文件

- [文件路径] - [修改说明]

### 下一步

1. 等待 Unity 重新编译
2. 按照上方"自测方案"进行测试
3. 如果问题仍然存在，请告诉我测试结果

### 测试报告模板

测试完成后，请告诉我：

- 问题是否解决？ (是/否)
- 是否有新的问题？ (是/否)
- 其他功能是否正常？ (是/否)
- 日志输出是否符合预期？ (是/否)
```

## 常见Bug类型知识库

### Unity/C# 常见Bug模式

#### 1. 空引用模式

**模式A: 序列化字段未赋值**
```csharp
[SerializeField] private Button m_Button;
void Start() { m_Button.onClick.AddListener(...); } // NullReferenceException
```

**模式B: 组件未获取**
```csharp
private Rigidbody m_Rigidbody;
void Update() { m_Rigidbody.velocity = ...; } // NullReferenceException
```

**模式C: 对象已销毁**
```csharp
void OnDestroy() { otherObject.DoSomething(); } // 可能已销毁
```

#### 2. 生命周期陷阱

**陷阱A: Awake/Start 顺序依赖**
```csharp
// ObjectA.cs
void Awake() { ObjectB.instance.Register(this); } // ObjectB 可能未初始化
```

**陷阱B: OnDestroy 访问顺序**
```csharp
void OnDestroy() { m_Manager.Unregister(this); } // m_Manager 可能已销毁
```

#### 3. 事件泄漏模式

**模式A: 事件未取消订阅**
```csharp
void OnEnable() { EventManager.OnUpdate += OnUpdate; }
// 缺少 OnDisable() { EventManager.OnUpdate -= OnUpdate; }
```

**模式B: 匿名方法无法取消订阅**
```csharp
EventManager.OnUpdate += () => { DoSomething(); }; // 无法取消订阅
```

#### 4. 协程常见错误

**错误A: 重复启动协程**
```csharp
void Update() { StartCoroutine(DoSomething()); } // 每帧启动新协程
```

**错误B: 协程未停止**
```csharp
void OnDisable() { /* 忘记 StopAllCoroutines() */ }
```

**错误C: 协程中访问已销毁对象**
```csharp
IEnumerator DoSomething()
{
    yield return new WaitForSeconds(5f);
    transform.position = ...; // 对象可能已销毁
}
```

#### 5. 多线程竞态条件

**模式A: 非线程安全容器**
```csharp
private Dictionary<int, string> m_Cache = new Dictionary<int, string>();
void ThreadMethod() { m_Cache[key] = value; } // 多线程访问不安全
```

**模式B: Unity API 在非主线程调用**
```csharp
void ThreadMethod() { transform.position = ...; } // 错误！
```

#### 6. 资源加载失败

**模式A: 路径错误**
```csharp
Resources.Load("UI/ShopPanel"); // 实际路径是 "UI/Shop/ShopPanel"
```

**模式B: 异步加载未完成**
```csharp
var request = Resources.LoadAsync("Prefab");
var obj = request.asset; // 可能还未加载完成
```

#### 7. UI事件绑定问题

**问题A: 重复绑定**
```csharp
void OnOpen() { m_Button.onClick.AddListener(OnClick); } // 每次打开都绑定
```

**问题B: 事件被遮挡**
```csharp
// 按钮上方有其他 UI 元素，Raycast Target 为 true
```

#### 8. 性能问题模式

**模式A: Update 中的昂贵操作**
```csharp
void Update()
{
    var enemies = FindObjectsOfType<Enemy>(); // 每帧查找
    string text = "Score: " + score; // 字符串拼接
}
```

**模式B: LINQ 产生 GC**
```csharp
void Update()
{
    var list = m_Items.Where(x => x.isActive).ToList(); // 每帧产生 GC
}
```

## 诊断工具集

### 1. 代码搜索工具

**快速定位相关代码**:
```
Glob: Assets/Script/**/*{关键词}*.cs
Grep: pattern="{关键词}" output_mode="files_with_matches"
```

### 2. 依赖分析

**分析模块间调用关系**:
- 搜索 `m_Kernel.GetModule<XXX>()`
- 搜索事件订阅 `+=` 和 `-=`
- 搜索方法调用

### 3. 日志分析

**如果用户提供日志**:
- 提取堆栈信息
- 定位异常抛出位置
- 分析调用链

### 4. 对比分析

**对比正常代码和问题代码**:
- 查找最近的修改（SVN/Git）
- 对比相似功能的实现
- 查找差异点

## 使用技巧

### 1. 提供详细的问题描述

**好的问题描述**:
```
排查问题 ShopPanel 打开商店后点击关闭按钮没反应，控制台没有报错，按钮有高亮效果
```

**不好的问题描述**:
```
排查问题 ShopPanel 有bug
```

### 2. 提供复现步骤

```
排查问题 ShopPanel
复现步骤：
1. 打开游戏
2. 点击商店按钮
3. 点击关闭按钮
4. 没有反应
```

### 3. 提供日志或错误信息

```
排查问题 ShopPanel
错误日志：
NullReferenceException: Object reference not set to an instance of an object
ShopPanel.OnClickCloseBtn() (at Assets/Script/UISript/ShopPanel/ShopPanel.cs:78)
```

### 4. 指定检查范围

```
排查问题 ShopPanel 重点检查事件绑定和生命周期
```

## 注意事项

### 1. 交互式诊断

- ✅ 阶段2 必须等待用户选择位置
- ✅ 阶段3 必须等待用户确认修复
- ❌ 不能自动修复代码

### 2. 安全修复

- ✅ 修改前展示代码对比
- ✅ 说明修复原理
- ✅ 提供自测方案
- ❌ 不能直接修改代码

### 3. 多方案支持

- ✅ 提供多个可能位置（3-5个）
- ✅ 提供多个修复方案（如果有）
- ✅ 说明推荐方案和原因

### 4. 完整的自测指导

- ✅ 提供复现步骤
- ✅ 提供验证步骤
- ✅ 提供回归测试场景
- ✅ 说明可能的副作用

## 示例对话

见 `.claude/skills/USAGE.md` 中的"排查问题技能使用示例"章节。
