import { ArrowRightOutlined } from '@ant-design/icons'
import { useMutation } from '@tanstack/react-query'
import { Alert, Button, Form, Input } from 'antd'
import { Navigate, useSearchParams } from 'react-router-dom'

import { login } from '@/api/auth'
import type { LoginRequest } from '@/client/types.gen'
import { useAuthStore } from '@/stores/authStore'
import { safeReturnTo } from '@/utils/sessionNavigation'
import './LoginPage.css'

export default function LoginPage() {
  const account = useAuthStore((state) => state.account)
  const sessionNotice = useAuthStore((state) => state.sessionNotice)
  const [params] = useSearchParams()
  const mutation = useMutation({
    mutationFn: login,
    onSuccess: ({ access_token, ...account }) => useAuthStore.getState().setSession(access_token, account),
  })

  if (account) return <Navigate replace to={safeReturnTo(params.get('next'))} />

  return (
    <main className="kb-sign-in" aria-labelledby="kb-login-title">
      <div className="kb-sign-in-brand">
        <img alt="" src="/favicon.svg" width={48} height={48} />
        <strong>Docrefy</strong>
        <p>在文档里找到答案</p>
      </div>
      <section className="kb-sign-in-panel">
        <h1 id="kb-login-title">登录工作台</h1>
        <Form<LoginRequest> layout="vertical" disabled={mutation.isPending}
          onFinish={(values) => mutation.mutate({ ...values, username: values.username.trim() })}>
          {!mutation.error && sessionNotice && <Alert className="kb-sign-in-error" showIcon type="warning" title={sessionNotice} />}
          {mutation.error && <Alert className="kb-sign-in-error" showIcon type="error" title={mutation.error.message} />}
          <Form.Item name="username" label="账号" rules={[{ required: true, whitespace: true, message: '请输入账号' }]}>
            <Input autoFocus autoComplete="username" size="large" />
          </Form.Item>
          <Form.Item name="password" label="密码" rules={[{ required: true, message: '请输入密码' }]}>
            <Input.Password autoComplete="current-password" size="large" />
          </Form.Item>
          <Button aria-label="登录" type="primary" size="large" block htmlType="submit" loading={mutation.isPending}
            icon={<ArrowRightOutlined />} iconPlacement="end">登录</Button>
        </Form>
      </section>
    </main>
  )
}
