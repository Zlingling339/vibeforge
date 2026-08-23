### Framework & Language
- **框架**：React 18
- **语言**：TypeScript 5.x
- **状态管理**：Zustand
- **路由**：React Router 6 (使用 MemoryRouter 或 HashRouter 以便纯前端预览)
- **构建工具**：Vite 5
- **UI 库**：Tailwind CSS (用于快速响应式布局和样式)，Lucide React (用于极简图标)

### 运行
- **开发**：`npm run dev`
- **构建**：`npm run build`
- **端口**：5173（Vite 默认）

### 关键决策
- **选 React 而不是 Vue**：React 生态在处理复杂状态流转和组件化方面极其成熟，且配合 TypeScript 具有极佳的类型推导体验。
- **选 Zustand 而不是 Redux**：对于点单系统的购物车状态，Zustand 提供了极简的 API，无需编写大量 boilerplate 代码，足以完美解决跨层级状态共享（菜单卡片与购物车浮层）。
- **选 Vite 而不是 Next.js**：这是一个纯客户端交互原型，不需要 SEO，也不需要服务端渲染（SSR）。Vite 提供了最快的冷启动和 HMR 体验，避免了 Next.js 强加的 App Router 复杂性和服务端组件心智负担。
- **选 Tailwind CSS**：移动端点单系统高度依赖 Flex 布局和间距微调，Tailwind 的 Utility-first 特性可以最快速度还原移动端 UI，无需额外维护 CSS 文件。