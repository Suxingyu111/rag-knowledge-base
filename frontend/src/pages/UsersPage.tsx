import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Card, Form, Input, Modal, Popconfirm, Select, Space, Table, Tag, Tooltip } from 'antd'
import { useState } from 'react'

import { roleListQuery, userListKey, userPath } from '@/api/accessManagement'
import { refreshAccount } from '@/api/auth'
import { api } from '@/api/client'
import type { RoleRead, UserCreate, UserPage, UserRead, UserUpdate } from '@/client/types.gen'
import StageHead from '@/components/StageHead'
import { useAuthStore } from '@/stores/authStore'

const PAGE_SIZE = 20
const statusOptions = [{ value: 'active', label: '启用' }, { value: 'disabled', label: '禁用' }]

export default function UsersPage() {
  const currentId = useAuthStore((state) => state.account?.user.id)
  const [page, setPage] = useState(1)
  const [editor, setEditor] = useState<UserRead | 'new' | null>(null)
  const { message } = App.useApp()
  const client = useQueryClient()
  const users = useQuery({
    queryKey: [...userListKey, page],
    queryFn: ({ signal }) => api.get<UserPage>('/users', { signal, query: { page, page_size: PAGE_SIZE }, silent: true }),
  })
  const roles = useQuery({ ...roleListQuery, enabled: editor !== null })
  const remove = useMutation({
    mutationFn: (id: string) => api.remove(userPath(id)),
    onSuccess: async () => {
      message.success('用户已删除')
      if (users.data?.items.length === 1 && page > 1) setPage(page - 1)
      await client.invalidateQueries({ queryKey: userListKey })
    },
  })

  return (
    <section className="kb-stage">
      <StageHead eyebrow="USERS" headline="用户管理" description="管理账号状态、密码和分配的角色。" />
      <Card title="用户列表" extra={<Button type="primary" onClick={() => setEditor('new')}>新建用户</Button>}>
        {users.error && <Alert showIcon type="error" title="用户列表加载失败" description={users.error.message}
          action={<Button onClick={() => void users.refetch()}>重试</Button>} />}
        <Table<UserRead> rowKey="id" loading={users.isFetching} dataSource={users.data?.items ?? []}
          scroll={{ x: 730 }} pagination={{ current: page, pageSize: PAGE_SIZE, total: users.data?.total,
            onChange: setPage, showSizeChanger: false }}
          columns={[
            { title: '账号', dataIndex: 'username' },
            { title: '显示名称', dataIndex: 'display_name' },
            { title: '账号状态', render: (_, user) => <Tag color={user.status === 'active' ? 'green' : 'default'}>
              {user.status === 'active' ? '启用' : '禁用'}</Tag> },
            { title: '角色', render: (_, user) => <Space wrap size={4}>
              {(user.roles ?? []).map((role) => <Tag key={role.id}>{role.name}</Tag>)}
            </Space> },
            { title: '操作', render: (_, user) => {
              const self = user.id === currentId
              return <Space>
                <Button size="small" onClick={() => setEditor(user)}>编辑</Button>
                <Popconfirm title={`删除用户 ${user.username}？`} disabled={self || remove.isPending}
                  onConfirm={() => remove.mutate(user.id)}>
                  <Tooltip title={self ? '不能删除当前登录用户' : undefined}>
                    <span><Button danger size="small" disabled={self || remove.isPending}>删除</Button></span>
                  </Tooltip>
                </Popconfirm>
              </Space>
            } },
          ]} />
      </Card>
      {editor && <UserEditor key={editor === 'new' ? 'new' : editor.id} user={editor === 'new' ? null : editor}
        roles={roles.data} rolesError={roles.error} retryRoles={() => void roles.refetch()} onClose={() => setEditor(null)} />}
    </section>
  )
}

function UserEditor({ user, roles, rolesError, retryRoles, onClose }: {
  user: UserRead | null
  roles?: RoleRead[]
  rolesError: Error | null
  retryRoles: () => void
  onClose: () => void
}) {
  const { message } = App.useApp()
  const client = useQueryClient()
  const [profile] = Form.useForm<UserUpdate>()
  const refreshUsers = () => client.invalidateQueries({ queryKey: userListKey })
  const refreshIfSelf = (id: string) => {
    const { account, token } = useAuthStore.getState()
    if (id === account?.user.id) {
      void refreshAccount().catch((error: Error) => {
        if (useAuthStore.getState().token === token) message.warning(`已保存用户设置，权限刷新失败。${error.message}`)
      })
    }
  }
  const create = useMutation({
    mutationFn: (values: UserCreate) => api.post<UserRead>('/users', values),
    onSuccess: () => { message.success('用户已创建'); onClose(); void refreshUsers() },
  })
  const update = useMutation({
    mutationFn: (values: UserUpdate) => api.patch<UserRead>(userPath(user!.id), values),
    onSuccess: (updated) => {
      profile.resetFields(['password'])
      message.success('用户资料已保存')
      void refreshUsers()
      refreshIfSelf(updated.id)
    },
  })
  const assign = useMutation({
    mutationFn: (values: { role_ids: string[] }) => api.put<UserRead>(`${userPath(user!.id)}/roles`, values),
    onSuccess: (updated) => { message.success('用户角色已保存'); void refreshUsers(); refreshIfSelf(updated.id) },
  })
  const busy = create.isPending || update.isPending || assign.isPending
  const options = (roles ?? []).map((role) => ({ value: role.id, label: role.name }))
  const roleSelect = <Select mode="multiple" options={options} loading={!roles && !rolesError}
    disabled={!roles || busy} placeholder="选择角色" optionFilterProp="label" />

  return (
    <Modal title={user ? `编辑用户 · ${user.username}` : '新建用户'} open footer={null}
      onCancel={onClose} closable={!busy} mask={{ closable: !busy }} keyboard={!busy}>
      {rolesError && <Alert type="warning" showIcon title="角色列表加载失败" description={rolesError.message}
        action={<Button onClick={retryRoles}>重试</Button>} />}
      {user ? (
        <Space orientation="vertical" size="large" style={{ width: '100%' }}>
          <Form<UserUpdate> form={profile} layout="vertical" disabled={busy}
            initialValues={{ display_name: user.display_name, status: user.status }}
            onFinish={(values) => update.mutate({ ...values, password: values.password || undefined })}>
            <Form.Item name="display_name" label="显示名称" rules={[{ required: true, whitespace: true, max: 128 }]}><Input /></Form.Item>
            <Form.Item name="status" label="账号状态"><Select options={statusOptions} /></Form.Item>
            <Form.Item name="password" label="新密码" extra="留空则保留原密码" rules={[{ min: 4, max: 72 }]}>
              <Input.Password autoComplete="new-password" />
            </Form.Item>
            <Button type="primary" htmlType="submit" loading={update.isPending}>保存资料和密码</Button>
          </Form>
          <Form<{ role_ids: string[] }> layout="vertical" disabled={busy}
            initialValues={{ role_ids: (user.roles ?? []).map((role) => role.id) }}
            onFinish={(values) => assign.mutate(values)}>
            <Form.Item name="role_ids" label="角色">{roleSelect}</Form.Item>
            <Button type="primary" htmlType="submit" disabled={!roles} loading={assign.isPending}>保存角色</Button>
          </Form>
        </Space>
      ) : (
        <Form<UserCreate> layout="vertical" disabled={busy} initialValues={{ role_ids: [] }}
          onFinish={(values) => create.mutate({ ...values, username: values.username.trim() })}>
          <Form.Item name="username" label="账号" rules={[{ required: true, whitespace: true, min: 2, max: 64 }]}><Input autoComplete="off" /></Form.Item>
          <Form.Item name="display_name" label="显示名称" rules={[{ required: true, whitespace: true, max: 128 }]}><Input /></Form.Item>
          <Form.Item name="password" label="密码" rules={[{ required: true, min: 4, max: 72 }]}><Input.Password autoComplete="new-password" /></Form.Item>
          <Form.Item name="role_ids" label="角色">{roleSelect}</Form.Item>
          <Button type="primary" htmlType="submit" loading={create.isPending}>创建用户</Button>
        </Form>
      )}
    </Modal>
  )
}
