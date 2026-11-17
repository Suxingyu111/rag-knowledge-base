import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Card, Form, Input, Modal, Popconfirm, Space, Table, Tag } from 'antd'
import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'

import { roleListKey, roleListQuery, rolePath, userListKey } from '@/api/accessManagement'
import { refreshAccount } from '@/api/auth'
import { api } from '@/api/client'
import type { RoleCreate, RoleRead } from '@/client/types.gen'
import { PermissionTagInput, PermissionTags } from '@/components/PermissionTags'
import StageHead from '@/components/StageHead'

export default function RolesPage() {
  const [params, setParams] = useSearchParams()
  const [creating, setCreating] = useState(false)
  const roles = useQuery(roleListQuery)
  const client = useQueryClient()
  const { message } = App.useApp()
  const editing = roles.data?.find((role) => role.id === params.get('role'))

  const refresh = () => Promise.all([
    client.invalidateQueries({ queryKey: roleListKey }),
    client.invalidateQueries({ queryKey: userListKey }),
  ])
  const refreshPermissions = () => {
    void refreshAccount().catch((error: Error) => message.warning(`已保存角色变更，权限刷新失败。${error.message}`))
  }
  const close = () => { setCreating(false); setParams({}, { replace: true }) }
  const save = useMutation({
    mutationFn: (values: RoleCreate) => editing
      ? api.patch<RoleRead>(rolePath(editing.id), {
        description: values.description, permission_tags: values.permission_tags,
      })
      : api.post<RoleRead>('/roles', values),
    onSuccess: () => {
      close()
      message.success(editing ? '角色已更新' : '角色已创建')
      void refresh()
      refreshPermissions()
    },
  })
  const remove = useMutation({
    mutationFn: (id: string) => api.remove(rolePath(id)),
    onSuccess: () => {
      message.success('角色已删除')
      void refresh()
      refreshPermissions()
    },
  })

  return (
    <section className="kb-stage">
      <StageHead eyebrow="ROLES" headline="角色管理" description="为角色分配标签，控制用户可读取和检索的文档。" />
      <Card title="角色列表" extra={<Button type="primary" onClick={() => setCreating(true)}>新建角色</Button>}>
        {roles.error && <Alert showIcon type="error" title="角色列表加载失败" description={roles.error.message}
          action={<Button onClick={() => void roles.refetch()}>重试</Button>} />}
        <Table<RoleRead> rowKey="id" loading={roles.isFetching} dataSource={roles.data}
          pagination={false} scroll={{ x: 700 }} columns={[
            { title: '角色', dataIndex: 'name', render: (name: string) => name === 'admin' || name === 'user' ? <Tag>{name}</Tag> : name },
            { title: '说明', dataIndex: 'description' },
            { title: '权限标签', render: (_, role) => <PermissionTags tags={role.permission_tags} empty="未分配标签" /> },
            { title: '操作', render: (_, role) => {
              const protectedRole = role.name === 'admin' || role.name === 'user'
              return <Space>
                <Button size="small" onClick={() => setParams({ role: role.id })}>编辑</Button>
                <Popconfirm title={`删除角色 ${role.name}？`} disabled={protectedRole || remove.isPending}
                  onConfirm={() => remove.mutate(role.id)}>
                  <Button size="small" danger disabled={protectedRole || remove.isPending}>删除</Button>
                </Popconfirm>
              </Space>
            } },
          ]} />
      </Card>
      {(creating || editing) && (
        <Modal title={editing ? `编辑角色 · ${editing.name}` : '新建角色'} open onCancel={close}
          footer={null} closable={!save.isPending} mask={{ closable: !save.isPending }} keyboard={!save.isPending}>
          <Form<RoleCreate> key={editing?.id ?? 'new'} layout="vertical" disabled={save.isPending}
            initialValues={{ name: editing?.name, description: editing?.description ?? '', permission_tags: editing?.permission_tags ?? [] }}
            onFinish={(values) => save.mutate(values)}>
            <Form.Item name="name" label="角色名称" rules={[{ required: true, whitespace: true, max: 64 }]}>
              <Input disabled={Boolean(editing)} />
            </Form.Item>
            <Form.Item name="description" label="说明" rules={[{ max: 256 }]}><Input.TextArea rows={2} /></Form.Item>
            <Form.Item name="permission_tags" label="权限标签" extra="「*」允许读取所有文档，请仅分配给需要全库访问的角色。">
              <PermissionTagInput suggestions={[...new Set((roles.data ?? []).flatMap((role) => role.permission_tags ?? []))]} />
            </Form.Item>
            <Button type="primary" htmlType="submit" loading={save.isPending}>保存角色</Button>
          </Form>
        </Modal>
      )}
    </section>
  )
}
