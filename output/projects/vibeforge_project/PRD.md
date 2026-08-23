### 第一性原理推导（First Principles Deduction）

1. **用户的根本问题是什么？**
   食客在餐厅就餐时，需要快速了解“有什么吃的”、“多少钱”，并把“我想要的”准确传达给后厨。核心诉求是**信息获取与意图传达的效率**，消除等待服务员的时间成本。
2. **现有方案为什么解决不了？**
   传统的纸质菜单无法实时更新售罄状态且需要人工介入；部分现有的扫码点餐小程序层级过深、强制要求微信授权登录、充斥着广告和会员引导，干扰了“点餐”这一核心任务。
3. **最小可用闭环是什么？**
   浏览商品列表 -> 将商品加入购物车 -> 在购物车确认明细并提交 -> 看到下单成功凭证。只需 3 个核心视图（菜单页、购物车浮层、成功页）即可完成端到端闭环。
4. **什么是 YAGNI（You Aren't Gonna Need It）？**
   在这个原型中，不需要：在线支付（假设餐后线下结算）、用户登录/注册、复杂的口味定制（去冰/半糖）、多店铺切换、外卖地址填写。这些都会破坏最小闭环的验证。

---

# 手机端饭店点单系统 PRD

## 1. 产品愿景 & 目标
**愿景**：打造一个“即开即用、零干扰”的极简手机端点单体验，让食客把注意力集中在食物本身。
**目标**：提供一个交互逻辑严密、状态流转完整的点单前端原型，验证“浏览-加购-下单”核心链路的流畅度与健壮性。

## 2. 目标用户 & 人物画像
- **主要用户**：堂食食客（李雷，28岁，白领，午休时间紧张，希望坐下就能点菜，不想等服务员）。
- **次要用户**：餐厅服务员（通过系统减少了记录点单的工作量，只需关注上菜）。
- **反面画像**：需要复杂定制化餐饮服务的人（如要求极度特殊的过敏原隔离处理，这类需求应直接与人工沟通，不在本系统处理）。

## 3. 用户故事
1. **浏览菜单**：Given 我扫描了桌面二维码打开应用，When 页面加载完成，Then 我能看到左侧的菜品分类和右侧的菜品列表。
2. **添加商品**：Given 我在菜品列表中看到心仪的菜品，When 我点击“+”按钮，Then 该菜品数量增加，且底部购物车栏实时更新总价和总件数。
3. **减少商品**：Given 我已添加了某菜品，When 我点击“-”按钮，Then 该菜品数量减少，若数量减至 0，则该菜品从购物车移除。
4. **查看购物车**：Given 我的购物车中有商品，When 我点击底部购物车栏，Then 弹出一个模态框显示我已选的商品明细。
5. **提交订单**：Given 我在购物车模态框中确认无误，When 我点击“确认下单”，Then 系统发起提交请求，并在成功后跳转到“下单成功”页面。

## 4. 验收标准
- **AC1**：左侧分类点击后，右侧菜品列表必须滚动到对应分类位置。
- **AC2**：购物车为空时，底部购物车栏必须隐藏或处于不可点击的置灰状态。
- **AC3**：任何菜品的数量不能小于 0。
- **AC4**：点击“确认下单”时，必须有明确的 Loading 状态（如按钮转圈），期间不可再次点击。
- **AC5**：下单成功后，购物车状态必须被清空。

## 5. 边界情况 & 错误状态
- **空数据**：如果后端返回菜单为空，显示“暂无菜品，请联系服务员”的空状态提示。
- **网络异常/提交失败**：点击“确认下单”时若模拟请求失败，需在按钮上方或页面顶部弹出 Toast 提示“下单失败，请重试”，并恢复按钮的可点击状态。
- **极端金额**：总价超过 9999 时，UI 布局不能崩坏，需保证金额正常截断或缩小字体显示。

## 6. 屏幕 / 交互清单

### Screen 1: MenuScreen (菜单主页)
**Purpose**: 供用户浏览菜品、分类，并进行加购操作。
**Path/Route**: `/`
**Trigger**: 应用初始化加载。
**Exit To**: `CartModal` (点击底部栏), `SuccessScreen` (通过购物车提交后)。

**Interactive Elements**:
- `[category-tab]` 左侧分类导航项
    - Type: button
    - Default state: 默认选中第一个分类。
    - On trigger: 页面右侧列表平滑滚动到对应分类的锚点。
    - Side effects: 更新当前高亮的分类状态。
- `[item-add-btn]` 菜品卡片上的“+”按钮
    - Type: button
    - Default state: enabled
    - On trigger: 对应菜品在购物车中的数量 +1。
    - Side effects: 更新全局购物车状态（Zustand），触发底部购物车栏的动画/数值更新。
- `[item-minus-btn]` 菜品卡片上的“-”按钮
    - Type: button
    - Default state: hidden (当该菜品在购物车数量为 0 时隐藏)
    - On trigger: 对应菜品在购物车中的数量 -1。
    - Side effects: 更新全局购物车状态。
- `[bottom-cart-bar]` 底部购物车汇总栏
    - Type: button/bar
    - Default state: hidden (当购物车总数量为 0 时隐藏)
    - On trigger: 呼出 `CartModal`。
    - Side effects: 锁定背景滚动。

**State shown on screen**:
- `menuData`: 来源 - 模拟服务端获取的静态 JSON 数据（包含分类和菜品）。
- `cartItems`: 来源 - 本地全局状态（Zustand），用于计算每个菜品的当前数量。
- `activeCategory`: 来源 - 本地组件状态，根据右侧滚动位置或左侧点击计算得出。

**Loading & Error States**:
- Loading: 初始加载时显示全屏骨架屏（左侧占位条，右侧卡片占位）。
- Empty: 显示“暂无菜品”插画及文案。
- Error: 顶部 Toast 提示“获取菜单失败”。

**Acceptance Criterion**: 购物车数量为 0 时，底部栏完全不可见；点击任意菜品的“+”号，底部栏立即弹出并显示总价。

---

### Screen 2: CartModal (购物车浮层)
**Purpose**: 让用户在下单前核对已选商品明细并确认提交。
**Path/Route**: 模态框，无独立 URL，覆盖在 `MenuScreen` 之上。
**Trigger**: 点击 `MenuScreen` 的 `[bottom-cart-bar]`。
**Exit To**: 返回 `MenuScreen` (点击蒙层或关闭按钮), 跳转 `SuccessScreen` (点击下单并成功后)。

**Interactive Elements**:
- `[cart-overlay]` 背景蒙层
    - Type: gesture (click)
    - Default state: enabled
    - On trigger: 关闭模态框，返回 `MenuScreen`。
- `[clear-cart-btn]` 清空购物车按钮
    - Type: button
    - Default state: enabled
    - On trigger: 弹出原生 `window.confirm`，确认后清空购物车并关闭模态框。
    - Side effects: 全局购物车状态重置。
- `[cart-item-add]` / `[cart-item-minus]` 购物车内的加减按钮
    - Type: button
    - Default state: enabled
    - On trigger: 增减对应商品数量。若减至 0，该商品从列表移除。若购物车总数为 0，自动关闭模态框。
- `[submit-order-btn]` 确认下单按钮
    - Type: button
    - Default state: enabled (显示“去结算 ￥XX.XX”)
    - On trigger: 模拟 `POST /api/order` 请求。延迟 1.5s。成功则清空购物车并跳转 `SuccessScreen`；失败则触发 Error 状态。
    - Side effects: 触发 Loading 状态，禁用自身及蒙层关闭功能。
    - Disabled when: 正在提交中 (Loading = true)。

**State shown on screen**:
- `cartItems`: 来源 - 全局状态（Zustand）。
- `totalPrice`: 来源 - 根据 `cartItems` 实时计算。
- `isSubmitting`: 来源 - 本地组件状态，控制提交按钮的 Loading 表现。

**Loading & Error States**:
- Loading: 提交按钮文字变为“提交中...”，并显示 Spinner 图标。
- Empty: 理论上不可达（为空时自动关闭），若发生则显示“购物车为空”。
- Error: 提交失败时，按钮恢复原状，模态框内顶部显示红色错误提示条“网络繁忙，请重试”。

**Acceptance Criterion**: 在浮层中将最后一个商品的数量减为 0 时，浮层必须自动向下收起关闭，且底部购物车栏消失。

---

### Screen 3: SuccessScreen (下单成功页)
**Purpose**: 给予用户明确的成功反馈，并提供重新点单的入口。
**Path/Route**: `/success`
**Trigger**: `CartModal` 中 `[submit-order-btn]` 请求成功。
**Exit To**: `MenuScreen` (点击返回按钮)。

**Interactive Elements**:
- `[back-to-menu-btn]` 返回菜单按钮
    - Type: button
    - Default state: enabled
    - On trigger: 路由跳转回 `/`。
    - Side effects: 无（购物车已在提交成功时清空）。

**State shown on screen**:
- `orderNumber`: 来源 - 模拟服务端返回的随机订单号（如：A018）。

**Loading & Error States**:
- 无。纯静态展示页。

**Acceptance Criterion**: 页面必须展示一个清晰的绿色成功图标、随机生成的订单号，且点击返回菜单后，看到的菜单页购物车必须是空的。

## 7. 明确不做的事（Out-of-Scope）
- **不包含任何支付逻辑**（如微信支付、支付宝唤起）。
- **不包含用户登录/注册/手机号验证**。
- **不包含菜品规格选择**（如大/小份、加辣/不辣），所有菜品视为单一 SKU。
- **不包含订单历史记录**。
- **不包含商家端/后厨接单界面**。

## 8. 成功指标
- **核心链路走通率**：前端自动化测试能 100% 跑通“加购 -> 购物车 -> 提交 -> 成功”的链路。
- **无死胡同**：每一个弹窗和页面都有明确的退出/返回路径。
- **状态一致性**：菜单列表的商品数量、底部栏总数、购物车浮层内的数量必须在任何操作下保持绝对同步。

---