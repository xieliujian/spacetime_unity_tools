# UI脚本生成器 (UI Script Generator)

## 技能描述

智能分析Unity Prefab文件，自动生成对应的Panel/Page脚本，包括：
- 序列化字段声明
- UI组件事件注册
- 事件处理函数框架

## 使用场景

1. **被脚手架调用**：feature-scaffold 生成Panel后，自动调用此技能生成完整代码
2. **独立使用**：直接输入Prefab名称，自动查找并生成脚本

## 使用方法

### 独立使用

```
/ui-script-generator DragonBattlePanel
```

或

```
根据DragonBattlePanel.prefab生成脚本
```

### 被调用使用

```json
{
  "prefabName": "DragonBattlePanel",
  "scriptPath": "Assets/Script/UISript/DragonBattlePanel/DragonBattlePanel.cs",
  "baseClass": "AbstractPanel"
}
```

## 工作流程

### 1. 查找Prefab文件

搜索路径：
- `Assets/Resources/PanelUI/**/{PrefabName}.prefab`

如果找不到，报告错误并停止。

### 2. 检查脚本文件是否存在

检查目标脚本文件：
- `Assets/Script/UISript/{PrefabName}/{PrefabName}.cs`

**如果文件已存在**：

```
⚠️ 脚本文件已存在

文件：Assets/Script/UISript/DragonBattlePanel/DragonBattlePanel.cs

该文件可能包含业务逻辑代码。请选择操作：

1. 覆盖现有文件（⚠️ 将丢失所有现有代码）
2. 智能合并（保留现有代码，只添加缺失的组件）
3. 取消生成

请输入选项 (1/2/3):
```

**用户选择处理**：
- **选项1 - 覆盖**：完全重新生成脚本，覆盖现有文件
- **选项2 - 智能合并**：
  - 保留现有的业务逻辑代码
  - 只添加Prefab中新增的组件字段
  - 只添加新增组件的事件注册
  - 只添加新增组件的事件处理函数
- **选项3 - 取消**：停止生成，不做任何修改

**如果文件不存在**：
- 直接进入步骤3，生成新文件

### 3. 分析Prefab结构

解析Prefab的YAML文件，提取：
- 所有UI组件（Button、Toggle、ScrollView等）
- 组件的GameObject名称
- 组件的层级关系

### 4. 生成序列化字段

根据组件类型生成字段声明：

```csharp
// Button 组件
[SerializeField]
Button m_CloseButton;

// ScrollView 组件
[SerializeField]
ScrollView m_ScrollView;

// Toggle 组件
[SerializeField]
Toggle m_AutoToggle;

// Text 组件
[SerializeField]
TextMeshProUGUI m_TitleText;

// InputField 组件
[SerializeField]
TMP_InputField m_NameInput;

// Image 组件
[SerializeField]
Image m_IconImage;

// Transform 组件
[SerializeField]
Transform m_ContentRoot;
```

### 5. 生成事件注册代码

根据组件类型生成OnCreate中的事件注册：

```csharp
public override void OnCreate()
{
    // Button 点击事件
    m_CloseButton.onClick.SetListener(OnClickCloseButton);
    m_ConfirmButton.onClick.SetListener(OnClickConfirmButton);

    // ScrollView 回调
    m_ScrollView.onCellUpdate = OnCellUpdate;

    // Toggle 值变化
    m_AutoToggle.onValueChanged.AddListener(OnAutoToggleChanged);

    // InputField 输入
    m_NameInput.onEndEdit.AddListener(OnNameInputEndEdit);
}
```

### 6. 生成事件处理函数

为每个事件生成空的处理函数：

```csharp
void OnClickCloseButton()
{
}

void OnClickConfirmButton()
{
}

void OnCellUpdate(Transform root, int index)
{
}

void OnAutoToggleChanged(bool isOn)
{
}

void OnNameInputEndEdit(string text)
{
}
```

### 7. 注册Panel（如果尚未注册）

脚本生成完成后，检查并注册Panel到以下两个文件：

#### 7.1 检查 UIDefine.cs

在 `Assets/Script/Table/Data/Define/UIDefine.cs` 的 `UIID` 枚举中搜索 `{PanelName}`：

- **已存在**：跳过，不重复添加
- **不存在**：在 `BagPanel,` 之后添加：
  ```csharp
  {PanelName},              // {功能描述}
  ```

#### 7.2 检查 UIDataTable.cs

在 `Assets/Script/LogicModule/UIModule/Data/UIDataTable.cs` 的 `InitUIDataTable()` 中搜索 `UIID.{PanelName}`：

- **已存在**：跳过，不重复添加
- **不存在**：在 `// DragonBattle` 注释块附近（或 `OptionMenuPanel` 注册行之后）添加：
  ```csharp
  AddPanelData(UIID.{PanelName}, typeof({PanelName}), "{PanelFolder}/{PanelName}", true, 0);
  ```

#### 7.3 注册结果报告

```
📝 注册检查结果：
  ✓ UIDefine.cs   - 已添加 DragonBattlePanel
  ✓ UIDataTable.cs - 已添加 DragonBattlePanel
  （或）
  ℹ️ UIDefine.cs   - 已存在，跳过
  ℹ️ UIDataTable.cs - 已存在，跳过
```

## 组件处理规则

### Button 组件

**字段命名**：`m_{Name}Button` 或 `m_{Name}Btn`

**事件注册**：
```csharp
m_CloseButton.onClick.SetListener(OnClickCloseButton);
```

**事件函数**：
```csharp
void OnClickCloseButton()
{
}
```

### ScrollView 组件

**字段命名**：`m_{Name}ScrollView` 或 `m_{Name}Scroll`

**事件注册**：
```csharp
m_ScrollView.onCellUpdate = OnCellUpdate;
```

**事件函数**：
```csharp
void OnCellUpdate(Transform root, int index)
{
}
```

### Toggle 组件

**字段命名**：`m_{Name}Toggle`

**事件注册**：
```csharp
m_AutoToggle.onValueChanged.AddListener(OnAutoToggleChanged);
```

**事件函数**：
```csharp
void OnAutoToggleChanged(bool isOn)
{
}
```

### InputField 组件

**字段命名**：`m_{Name}Input` 或 `m_{Name}InputField`

**事件注册**：
```csharp
m_NameInput.onEndEdit.AddListener(OnNameInputEndEdit);
```

**事件函数**：
```csharp
void OnNameInputEndEdit(string text)
{
}
```

### Slider 组件

**字段命名**：`m_{Name}Slider`

**事件注册**：
```csharp
m_VolumeSlider.onValueChanged.AddListener(OnVolumeSliderChanged);
```

**事件函数**：
```csharp
void OnVolumeSliderChanged(float value)
{
}
```

### 其他组件

**Text/TextMeshProUGUI**：
```csharp
[SerializeField]
TextMeshProUGUI m_TitleText;
```

**Image/RawImage**：
```csharp
[SerializeField]
Image m_IconImage;
```

**Transform/GameObject**：
```csharp
[SerializeField]
Transform m_ContentRoot;
```

## 命名规范

### 字段命名

格式：`m_{ComponentName}{ComponentType}`

示例：
- `m_CloseButton` (Close + Button)
- `m_TitleText` (Title + Text)
- `m_ScrollView` (ScrollView)
- `m_ContentRoot` (Content + Root)

### 事件函数命名

格式：`OnClick{ComponentName}` 或 `On{ComponentName}{Event}`

示例：
- `OnClickCloseButton()` - Button点击
- `OnAutoToggleChanged()` - Toggle值变化
- `OnNameInputEndEdit()` - InputField输入结束
- `OnCellUpdate()` - ScrollView单元格更新

## 生成的代码模板

```csharp
using SoulEngine;
using UnityEngine;
using UnityEngine.UI;

namespace LR
{
    public class {ClassName} : {BaseClass}
    {
        #region UI组件

        [SerializeField]
        Button m_CloseButton;
        [SerializeField]
        Button m_ConfirmButton;
        [SerializeField]
        ScrollView m_ScrollView;
        [SerializeField]
        Toggle m_AutoToggle;
        [SerializeField]
        TextMeshProUGUI m_TitleText;

        #endregion

        #region 生命周期

        public override void OnCreate()
        {
            m_CloseButton.onClick.SetListener(OnClickCloseButton);
            m_ConfirmButton.onClick.SetListener(OnClickConfirmButton);
            m_ScrollView.onCellUpdate = OnCellUpdate;
            m_AutoToggle.onValueChanged.AddListener(OnAutoToggleChanged);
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

        #endregion

        #region UI事件

        void OnClickCloseButton()
        {
        }

        void OnClickConfirmButton()
        {
        }

        void OnCellUpdate(Transform root, int index)
        {
        }

        void OnAutoToggleChanged(bool isOn)
        {
        }

        #endregion
    }
}
```

## 智能识别规则

### 组件类型识别

通过Prefab YAML中的组件类型识别：
- `MonoBehaviour: {fileID: 114...}` + `m_Script: Button` → Button
- `MonoBehaviour: {fileID: 114...}` + `m_Script: Toggle` → Toggle
- `MonoBehaviour: {fileID: 114...}` + `m_Script: ScrollView` → ScrollView

### 组件名称提取

从GameObject名称提取：
- `CloseBtn` → `m_CloseButton`
- `Title` → `m_TitleText`
- `ScrollView` → `m_ScrollView`
- `Content` → `m_ContentRoot`

### 自动过滤

忽略以下组件：
- `Canvas`、`CanvasRenderer`
- `RectTransform`
- `LayoutGroup`、`ContentSizeFitter`
- 不需要代码控制的纯显示组件

## 返回结果

成功时返回：
```json
{
  "success": true,
  "scriptPath": "Assets/Script/UISript/DragonBattlePanel/DragonBattlePanel.cs",
  "componentsFound": 5,
  "components": [
    {"type": "Button", "name": "CloseButton"},
    {"type": "Button", "name": "ConfirmButton"},
    {"type": "ScrollView", "name": "ScrollView"},
    {"type": "Toggle", "name": "AutoToggle"},
    {"type": "TextMeshProUGUI", "name": "TitleText"}
  ]
}
```

失败时返回：
```json
{
  "success": false,
  "error": "Prefab not found: DragonBattlePanel.prefab"
}
```

## 注意事项

1. **文件存在时必须询问**：脚本已存在时，必须等待用户选择覆盖/合并/取消，不得擅自操作
2. **覆盖前再次确认**：选择覆盖时，额外提示"此操作不可撤销"，再次确认后执行
3. **智能合并不删除代码**：合并模式下只增不减，绝不删除现有代码
4. **注册前先检查**：UIDefine.cs 和 UIDataTable.cs 中已存在的注册直接跳过，不重复添加
5. **保持代码整洁**：生成的代码使用 `#region` 组织结构
6. **遵循命名规范**：严格遵循项目的命名规范
