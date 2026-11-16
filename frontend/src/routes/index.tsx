/* oxlint-disable react/only-export-components -- 路由表是模块级配置，不参与 Fast Refresh。 */
import { Navigate, createBrowserRouter } from 'react-router-dom'

import BasicLayout from '@/layouts/BasicLayout'
import ChatPage from '@/pages/ChatPage'
import DocumentDetailPage from '@/pages/DocumentDetailPage'
import DocumentPreviewPage from '@/pages/DocumentPreviewPage'
import DocumentsPage from '@/pages/DocumentsPage'
import EvaluationDetailPage from '@/pages/EvaluationDetailPage'
import EvaluationsPage from '@/pages/EvaluationsPage'
import HomePage from '@/pages/HomePages'
import KnowledgeBasePage from '@/pages/KnowledgeBasePage'
import LoginPage from '@/pages/LoginPage'
import NotFoundPage from '@/pages/NotFoundPage'
import RolesPage from '@/pages/RolesPage'
import RouteErrorPage from '@/pages/RouteErrorPage'
import UsersPage from '@/pages/UsersPage'
import { RequireAdmin, RequireUser, SessionLoader } from '@/routes/AuthGuard'
import { ROUTE_PATHS } from '@/routes/paths'

export const router = createBrowserRouter([
  {
    element: <SessionLoader />,
    errorElement: <RouteErrorPage />,
    children: [
      { path: ROUTE_PATHS.login, element: <LoginPage /> },
      {
        element: <RequireUser />,
        children: [
          { path: ROUTE_PATHS.documentPreview, element: <DocumentPreviewPage /> },
          {
            path: ROUTE_PATHS.root,
            element: <BasicLayout />,
            children: [
              { index: true, element: <Navigate replace to={ROUTE_PATHS.chat} /> },
              { path: ROUTE_PATHS.chat, element: <ChatPage /> },
              { path: ROUTE_PATHS.documents, element: <DocumentsPage /> },
              { path: ROUTE_PATHS.documentDetail, element: <DocumentDetailPage /> },
              { path: ROUTE_PATHS.knowledgeBase, element: <KnowledgeBasePage /> },
              {
                element: <RequireAdmin />,
                children: [
                  { path: ROUTE_PATHS.health, element: <HomePage /> },
                  { path: ROUTE_PATHS.evaluations, element: <EvaluationsPage /> },
                  { path: ROUTE_PATHS.evaluationDetail, element: <EvaluationDetailPage /> },
                  { path: ROUTE_PATHS.users, element: <UsersPage /> },
                  { path: ROUTE_PATHS.roles, element: <RolesPage /> },
                ],
              },
              { path: '*', element: <NotFoundPage /> },
            ],
          },
        ],
      },
    ],
  },
])

export { ROUTE_PATHS } from '@/routes/paths'
export type { RoutePath } from '@/routes/paths'
