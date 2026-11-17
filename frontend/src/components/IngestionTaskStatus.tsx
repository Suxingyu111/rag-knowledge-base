import { Alert, Descriptions, Space, Tag, Typography } from 'antd'

import type { IngestionTaskRead } from '@/client/types.gen'

const TASK_TYPE_LABEL: Record<IngestionTaskRead['task_type'], string> = {
  ingest: '首次入库',
  reindex: '增量重建',
}

const TASK_STATUS: Record<IngestionTaskRead['status'], { label: string; color: string }> = {
  pending: { label: '排队中', color: 'default' },
  running: { label: '执行中', color: 'processing' },
  success: { label: '已完成', color: 'success' },
  failed: { label: '失败', color: 'error' },
}

export default function IngestionTaskStatus({ task, detailed = false }: {
  task: IngestionTaskRead
  detailed?: boolean
}) {
  const { label, color } = TASK_STATUS[task.status]
  const progress = task.progress_total > 0 ? `${task.progress_done} / ${task.progress_total} 个分块` : undefined
  const status = (
    <Space size={4} wrap>
      <Tag color={color}>{TASK_TYPE_LABEL[task.task_type]} · {label}</Tag>
      {progress && <Typography.Text type="secondary">{progress}</Typography.Text>}
    </Space>
  )

  if (!detailed) return status

  return (
    <Space direction="vertical" style={{ width: '100%' }}>
      <Descriptions size="small" bordered column={{ xs: 1, md: 2 }} items={[
        { key: 'status', label: '任务状态', children: status },
        { key: 'created', label: '提交时间', children: new Date(task.created_at).toLocaleString('zh-CN') },
        { key: 'started', label: '开始时间', children: task.started_at ? new Date(task.started_at).toLocaleString('zh-CN') : '—' },
        { key: 'finished', label: '结束时间', children: task.finished_at ? new Date(task.finished_at).toLocaleString('zh-CN') : '—' },
        { key: 'retry', label: '重试次数', children: task.retry_count },
        { key: 'id', label: '任务 ID', children: <Typography.Text copyable>{task.id}</Typography.Text> },
      ]} />
      {task.error_message && <Alert type="error" showIcon title="任务失败" description={task.error_message} />}
    </Space>
  )
}
