基于第一性原理，以下是为您推导并设计的「日用品使用日期平台」产品需求文档（PRD）及技术栈方案。

---

# 第一性原理推导
1. **用户的根本问题是什么？** 
   用户在管理个人物品（尤其是囤货的护肤品、药品、食品）时，由于缺乏有效的时间感知，经常导致物品过期作废（造成经济损失）或误用过期物品（造成健康风险）。
2. **现有方案为什么解决不了？** 
   - 脑力记忆：物品太多，人类工作记忆容量有限，必然遗忘。
   - 电子表格：录入摩擦力太大，且缺乏自动计算临期状态和视觉提醒的能力。
   - 系统日历：日历是基于“事件”的，而物品管理是基于“实体状态”的，日历无法直观展示物品分类和库存全貌。
3. **最小可用闭环是什么？** 
   录入物品（名称+分类+到期日） -> 列表按到期时间排序并高亮临期/过期状态 -> 消耗/丢弃后删除物品。
4. **什么是 YAGNI？** 
   扫码自动识别（需要庞大商品库，原型阶段不做）、多用户家庭共享、复杂的库存数量增减（MVP 阶段把每个物品视为独立实体）、原生推送通知（Web 端先用视觉高亮解决核心诉求）。

---

# 1. 产品愿景 & 目标
**愿景**：打造一个零摩擦的个人物品效期管理中枢，消除“过期焦虑”，让每一件物品都能在最佳状态下被物尽其用。
**目标**：提供一个极简的 Web 原型，允许用户记录物品的生产/过期日期，按分类管理，并通过颜色直观地识别临期和过期物品。

# 2. 目标用户 & 人物画像
- **主要画像**：囤货爱好者（如双十一大量购买护肤品/纸巾的年轻白领），需要管理几十件不同效期的物品。
- **次要画像**：独居人士，经常忘记冰箱里食物的保质期或药箱里药品的有效期。
- **反面画像**：大型超市或仓库的库存管理员（本产品不涉及复杂的进销存和批次管理）。

# 3. 用户故事
- **US1: 添加物品** - Given 我在首页，When 我点击“添加”并输入物品名称、分类、生产日期和过期日期，Then 系统应保存该物品并在列表中展示。
- **US2: 临期高亮** - Given 列表中有物品，When 物品距离过期日期 ≤ 30天，Then 该物品卡片应显示醒目的“临期”标签和警告色。
- **US3: 分类查看** - Given 我添加了不同分类的物品，When 我点击顶部导航的“护肤品”分类，Then 列表应只显示护肤品类的物品。
- **US4: 标记处理** - Given 一个物品已经过期或用完，When 我点击该物品的“删除/已处理”按钮，Then 该物品应从我的列表中永久移除。

# 4. 验收标准
- **AC1**：添加表单必须校验必填项（名称、过期日期），若为空则禁用提交按钮。
- **AC2**：过期日期不能早于生产日期（如果填写了生产日期），否则显示行内错误提示。
- **AC3**：状态计算逻辑必须准确：剩余天数 < 0 为「已过期」（红色），0 ≤ 剩余天数 ≤ 30 为「临期」（橙色），剩余天数 > 30 为「正常」（绿色）。
- **AC4**：列表默认必须按“距离过期天数”从少到多升序排列。

# 5. 边界情况 & 错误状态
- **空数据状态**：当某分类下无物品时，显示插画或友好的提示语（如“当前分类下没有物品，快去添加吧”）。
- **极端日期**：用户输入了 10 年后的过期日期，系统应正常计算并显示剩余天数（如“剩余 3650 天”）。
- **本地存储限制**：原型使用 LocalStorage，若达到存储上限（极少发生），需 catch 异常并 toast 提示“存储空间已满”。

# 6. 屏幕 / 交互清单

### Screen 1: DashboardScreen (首页列表页)
**Purpose**: 展示所有物品的效期状态，提供分类过滤和添加入口。
**Path/Route**: `/`
**Trigger**: 打开应用默认进入。
**Exit To**: `AddItemModal` (点击添加), `ItemDetailModal` (点击卡片)

**Interactive Elements**:
- `[category-tabs]` 分类切换器
    - Type: tabs (全部 | 食品 | 护肤美妆 | 药品 | 日用杂货)
    - Default state: 选中“全部”
    - On trigger: 过滤下方 `[item-list]`，仅显示选中分类的物品。
    - Side effects: 更新本地过滤状态。
- `[item-card]` 物品卡片 (列表项)
    - Type: button/card
    - Default state: 显示物品名称、到期日期、剩余天数及状态标签（绿/橙/红）。
    - On trigger: 打开 `ItemDetailModal` 并传入该物品的 ID。
    - Side effects: 无。
- `[add-fab]` 悬浮添加按钮
    - Type: button
    - Default state: enabled，位于右下角
    - On trigger: 打开 `AddItemModal`。
    - Side effects: 页面背景变暗，弹出模态框。

**State shown on screen**:
- `items`: 来源于 LocalStorage / 全局状态，包含所有物品数据。
- `activeCategory`: 来源于本地组件状态，当前选中的分类。

**Loading & Error States**:
- Empty: 当 `items` 过滤后长度为 0 时，显示“暂无物品，点击右下角添加”。

**Acceptance Criterion**: 列表必须严格按照 `expirationDate` 升序排列（最近过期的排在最上面）。

---

### Screen 2: AddItemModal (添加物品弹窗)
**Purpose**: 录入新物品的关键信息。
**Path/Route**: 覆盖在 `/` 之上的 Modal
**Trigger**: 点击 DashboardScreen 的 `[add-fab]`
**Exit To**: `DashboardScreen` (提交成功或取消后关闭)

**Interactive Elements**:
- `[input-name]` 物品名称输入框
    - Type: input (text)
    - Default state: empty
    - On trigger: 更新表单 `name` 状态。
    - Validation: 不能为空，最大长度 20 字符。
- `[select-category]` 分类选择器
    - Type: select
    - Default state: 默认选中“食品”
    - On trigger: 更新表单 `category` 状态。
- `[input-prod-date]` 生产日期输入框 (可选)
    - Type: date-picker
    - Default state: empty
    - On trigger: 更新表单 `productionDate` 状态。
- `[input-exp-date]` 过期日期输入框 (必填)
    - Type: date-picker
    - Default state: empty
    - On trigger: 更新表单 `expirationDate` 状态。
    - Validation: 如果 `productionDate` 有值，`expirationDate` 必须晚于 `productionDate`。
- `[btn-cancel]` 取消按钮
    - Type: button
    - Default state: enabled
    - On trigger: 清空表单状态，关闭 Modal。
- `[btn-submit]` 保存按钮
    - Type: button
    - Default state: disabled (直到必填项填完且校验通过)
    - On trigger: 生成唯一 ID，计算状态，将数据写入全局状态/LocalStorage。
    - Side effects: 关闭 Modal，触发 DashboardScreen 列表重新渲染，Toast 提示“添加成功”。
    - Disabled when: `name` 为空 或 `expirationDate` 为空 或 日期逻辑错误。

**State shown on screen**:
- `formData`: 本地表单状态。

**Loading & Error States**:
- Error: 日期逻辑错误时，在 `[input-exp-date]` 下方显示红色行内错误文本“过期日期不能早于生产日期”。

**Acceptance Criterion**: 成功保存后，新物品必须立即出现在 DashboardScreen 的列表中，无需刷新页面。

---

### Screen 3: ItemDetailModal (物品详情与操作弹窗)
**Purpose**: 查看物品完整信息（包括生产日期），并提供消耗/丢弃操作。
**Path/Route**: 覆盖在 `/` 之上的 Modal
**Trigger**: 点击 DashboardScreen 中的 `[item-card]`
**Exit To**: `DashboardScreen` (关闭或删除后)

**Interactive Elements**:
- `[btn-close]` 关闭按钮
    - Type: button (icon)
    - Default state: enabled
    - On trigger: 关闭 Modal。
- `[btn-delete]` 删除/已处理按钮
    - Type: button
    - Default state: enabled，显示为红色警告样式
    - On trigger: 从全局状态/LocalStorage 中移除该物品 ID 对应的数据。
    - Side effects: 关闭 Modal，DashboardScreen 列表更新，Toast 提示“物品已移除”。

**State shown on screen**:
- `selectedItem`: 根据传入的 ID 从全局状态中获取的物品详情（名称、分类、生产日期、过期日期、剩余天数、当前状态）。

**Loading & Error States**:
- Error: 如果 ID 找不到对应物品，显示“物品不存在”并提供返回按钮。

**Acceptance Criterion**: 点击删除按钮后，模态框关闭，且该物品不再存在于首页列表中。

# 7. 明确不做的事（Out-of-Scope）
- **账号与云同步**：纯前端原型，数据仅保存在浏览器 LocalStorage。
- **扫条形码录入**：不调用摄像头，不接入外部商品数据库。
- **复杂的库存数量**：不记录“买了 3 瓶”，如果买了 3 瓶且效期不同，需作为 3 个独立物品录入。
- **系统级推送通知**：不使用 Web Push API，仅依赖用户打开页面时的视觉提醒。

# 8. 成功指标
- **核心操作完成率**：用户从点击添加到成功保存的无错误率 > 95%。
- **状态准确性**：100% 准确计算并渲染“过期”、“临期”、“正常”三种状态标签。

---