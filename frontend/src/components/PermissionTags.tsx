import { Select, Space, Tag, Typography } from 'antd'

export function PermissionTagInput({ id, value, onChange, suggestions = [] }: {
  id?: string
  value?: string[]
  onChange?: (tags: string[]) => void
  suggestions?: string[]
}) {
  return (
    <Select
      id={id}
      mode="tags"
      placement="topLeft"
      value={value ?? []}
      onChange={(tags: string[]) => onChange?.([...new Set(tags.map((tag) => tag.trim()).filter(Boolean))])}
      options={suggestions.map((value) => ({ value }))}
      placeholder="输入标签后按回车"
      style={{ width: '100%' }}
    />
  )
}

export function PermissionTags({ tags = [], empty = '所有登录用户可见' }: {
  tags?: string[]
  empty?: string
}) {
  return tags.length ? (
    <Space size={[4, 4]} wrap>
      {tags.map((tag) => <Tag key={tag} color={tag === '*' ? 'gold' : 'green'} style={{ marginInlineEnd: 0 }}>{tag}</Tag>)}
    </Space>
  ) : <Typography.Text type="secondary">{empty}</Typography.Text>
}
