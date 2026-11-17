import { Button, Form, Select } from 'antd'

import type { useRolePermissionTags } from '@/api/accessManagement'

export default function DocumentPermissionSelect({ id, roles, value, onChange, disabled }: {
  id: string
  roles: ReturnType<typeof useRolePermissionTags>
  value: string[]
  onChange: (tags: string[]) => void
  disabled: boolean
}) {
  const hasLegacyTags = roles.isSuccess && value.some((tag) => !roles.tags.includes(tag))

  return (
    <Form.Item
      label="权限标签"
      htmlFor={id}
      extra={hasLegacyTags
        ? '已选的旧标签可以保留或移除。留空时，所有已登录用户可查看。'
        : '留空时，所有已登录用户可查看。'}
      validateStatus={roles.isError ? 'error' : undefined}
      help={roles.isError && (
        <span>角色标签加载失败。{roles.error?.message}<Button type="link" size="small" onClick={() => void roles.refetch()}>重试</Button></span>
      )}
    >
      <Select
        id={id}
        mode="multiple"
        placement="topLeft"
        value={value}
        onChange={onChange}
        options={roles.tags.map((tag) => ({ value: tag, label: tag }))}
        loading={roles.isFetching}
        disabled={disabled || !roles.isSuccess}
        placeholder="选择角色已有的标签"
        notFoundContent="没有可选的角色标签"
        style={{ width: '100%' }}
      />
    </Form.Item>
  )
}
