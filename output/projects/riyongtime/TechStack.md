### Framework & Language
- **框架**：React 18
- **语言**：TypeScript 5.x
- **状态管理**：Zustand (结合 `persist` 中间件实现 LocalStorage 持久化)
- **路由**：不使用外部路由库 (单页应用，通过状态控制 Modal 显隐即可满足原型需求，保持极简)
- **构建工具**：Vite 5
- **UI 库**：Tailwind CSS (样式) + Lucide React (图标)

### 运行
- 开发：`npm run dev`
- 构建：`npm run build`
- 端口：5173

### 关键决策
- **选 React + Vite 而不是 Next.js**：这是一个纯客户端的工具型原型，重度依赖 LocalStorage。Next.js 的 SSR 会导致 Hydration Mismatch（服务端无法读取 LocalStorage），增加不必要的复杂度。
- **选 Zustand 而不是 Redux**：Zustand 的 API 极简，且原生支持 `persist` 持久化到 LocalStorage，非常适合这种轻量级的本地数据管理闭环。
- **不引入 React Router**：当前 MVL 仅包含一个主列表和两个弹窗，引入路由库属于过度设计（Over-engineering），用条件渲染控制 Modal 足以提供完整的端到端体验。