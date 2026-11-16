import '@/index.css'

import { App as AntApp, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { RouterProvider } from 'react-router-dom'

import SessionQueryProvider from '@/components/SessionQueryProvider'
import { TOKEN_KEY, useAuthStore } from '@/stores/authStore'
import { resetChatSession } from '@/stores/chatStore'
import { router } from '@/routes'
import { APP_THEME } from '@/theme/antd'

useAuthStore.subscribe((state, previous) => {
  if (state.revision !== previous.revision) resetChatSession()
})

window.addEventListener('storage', (event) => {
  if ((event.key === TOKEN_KEY || event.key === null) && event.storageArea === localStorage) {
    const token = localStorage.getItem(TOKEN_KEY)
    if (token !== useAuthStore.getState().token) useAuthStore.getState().restoreToken(token)
  }
})

const rootElement = document.getElementById('root')

if (!rootElement) {
  throw new Error('未找到 #root 挂载节点，请检查 index.html')
}

/**
 * 全局 Provider 的嵌套顺序：
 *
 * 1. `StrictMode`：开发环境检查副作用与过时 API；
 * 2. `ConfigProvider`：Ant Design 中文 locale + 全站主题令牌，位于最外层，
 *    保证后续所有弹层（Modal、message、Drawer）共享同一份配置；
 * 3. `AntApp`：提供 `App.useApp()` 上下文。布局里的全局错误提示与页面
 *    里的 `message` 都依赖它，必须包在 RouterProvider 外侧；
 * 4. `QueryClientProvider`：注入 TanStack Query 缓存，页面可直接用
 *    `useQuery` / `useMutation`；
 * 5. `RouterProvider`：最后挂载路由，决定当前 URL 渲染哪个页面。
 */
createRoot(rootElement).render(
  <StrictMode>
    <ConfigProvider locale={zhCN} theme={APP_THEME}>
      <AntApp className="kb-app">
        <SessionQueryProvider>
          <RouterProvider router={router} />
        </SessionQueryProvider>
      </AntApp>
    </ConfigProvider>
  </StrictMode>,
)
