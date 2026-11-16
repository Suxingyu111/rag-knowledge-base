import { DeleteOutlined, ReloadOutlined, UploadOutlined } from '@ant-design/icons'
import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Card, Empty, Flex, Form, Modal, Popconfirm, Space, Table, Tag, Tooltip, Typography, Upload } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useState } from 'react'
import { generatePath, Link } from 'react-router-dom'

import { useRolePermissionTags } from '@/api/accessManagement'
import { api } from '@/api/client'
import type { DocumentListResponse, DocumentResponse, DocumentStatus, DocumentStatusResponse } from '@/client/types.gen'
import DocumentPermissionSelect from '@/components/DocumentPermissionSelect'
import { PermissionTags } from '@/components/PermissionTags'
import { selectIsAdmin, useAuthStore } from '@/stores/authStore'
import StageHead from '@/components/StageHead'
import { ROUTE_PATHS } from '@/routes/paths'
import { getDocumentStatusInfo, isTerminalStatus } from '@/utils/documentStatus'

// 与 DocumentService._DELETEABLE_STATUSES 保持一致；后端仍负责最终校验。
const DELETEABLE_STATUSES: ReadonlySet<DocumentStatus> = new Set(['ready', 'failed', 'uploading'])
const PAGE_SIZE = 20
const POLL_INTERVAL = 2_000
const DOCUMENTS_KEY = ['documents'] as const


const FILE_TYPE_LABELS: Record<string, string> = {
  'application/pdf': 'PDF',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': 'Word',
  'text/markdown': 'Markdown',
  'text/x-markdown': 'Markdown',
  'text/plain': 'TXT',
  'text/html': 'HTML',
  'application/xhtml+xml': 'HTML',
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MB`
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`
}

export function DocumentsPage() {
  const { message } = App.useApp()
  const queryClient = useQueryClient()
  const [page, setPage] = useState(1)
  const [uploadOpen, setUploadOpen] = useState(false)
  const [file, setFile] = useState<File | null>(null)
  const [tags, setTags] = useState<string[]>([])
  const admin = useAuthStore(selectIsAdmin)
  const roleTags = useRolePermissionTags(admin && uploadOpen)

  function closeUpload() {
    setUploadOpen(false)
    setFile(null)
    setTags([])
  }
  const listQuery = useQuery({
    queryKey: [...DOCUMENTS_KEY, page],
    queryFn: ({ signal }) => api.get<DocumentListResponse>('/documents', {
      query: { offset: (page - 1) * PAGE_SIZE, limit: PAGE_SIZE },
      signal,
      silent: true,
    }),
    staleTime: 0,
  })
  const documents = listQuery.data?.items ?? []
  const statusQueries = useQueries({
    queries: documents.map((document) => ({
      queryKey: ['document-status', document.id, document.updated_at],
      queryFn: ({ signal }: { signal: AbortSignal }) => api.get<DocumentStatusResponse>(
        `/documents/${encodeURIComponent(document.id)}/status`, { signal, silent: true },
      ),
      enabled: !isTerminalStatus(document.status),
      refetchInterval: (query: { state: { data?: DocumentStatusResponse; status: string } }) =>
        query.state.status === 'error' || isTerminalStatus(query.state.data?.status)
          ? false : POLL_INTERVAL,
      retry: 1,
    })),
  })
  const rows = documents.map((document, index) => {
    const status = statusQueries[index]?.data
    return status && Date.parse(status.updated_at) >= Date.parse(document.updated_at)
      ? { ...document, ...status } : document
  })

  async function refreshDocuments() {
    // 前缀匹配所有分页缓存，包括当前未挂载的列表查询。
    await queryClient.invalidateQueries({ queryKey: DOCUMENTS_KEY, refetchType: 'all' })
  }

  const uploadMutation = useMutation({
    mutationFn: ({ file, tags }: { file: File; tags: string[] }) => api.documents.upload(file, tags),
    onSuccess: async (document, { file, tags }) => {
      closeUpload()
      if ([...tags].sort().join('\0') !== [...(document.permission_tags ?? [])].sort().join('\0')) {
        message.warning('检测到相同文件，保留已有文档的标签。可在文档详情中修改。')
      } else if (document.name !== file.name || documents.some((item) => item.id === document.id)) {
        message.info(`相同内容已存在，复用文档「${document.name}」，不会新增记录`)
      } else {
        message.success(`文档已接收：${document.name}（相同内容自动去重）`)
      }
      setPage(1)
      await refreshDocuments()
    },
  })
  const deleteMutation = useMutation({
    mutationFn: (documentId: string) => {
      const document = rows.find((record) => record.id === documentId)
      if (!document || !DELETEABLE_STATUSES.has(document.status)) {
        throw new Error('文档正在处理中，暂不能删除')
      }
      return api.documents.remove(documentId)
    },
    onSuccess: async (_, documentId) => {
      await queryClient.cancelQueries({ queryKey: ['document-status', documentId] })
      queryClient.removeQueries({ queryKey: ['document-status', documentId] })
      message.success('文档已删除')
      if (rows.length === 1 && page > 1) setPage(page - 1)
      await refreshDocuments()
    },
    onError: () => { void refreshDocuments() },
  })
  const retryMutation = useMutation({
    mutationFn: (documentId: string) => api.documents.retry(documentId),
    onSuccess: async (_, documentId) => {
      await queryClient.cancelQueries({ queryKey: ['document-status', documentId] })
      queryClient.removeQueries({ queryKey: ['document-status', documentId] })
      message.success('已重新开始处理')
      await refreshDocuments()
    },
    onError: () => { void refreshDocuments() },
  })
  const busy = deleteMutation.isPending || retryMutation.isPending
  const columns: ColumnsType<DocumentResponse> = [
    {
      title: '文档名称 / ID',
      dataIndex: 'name',
      width: 330,
      render: (name: string, record) => (
        <Flex vertical gap={4}>
          <Link
            to={generatePath(ROUTE_PATHS.documentDetail, { documentId: record.id })}
            style={{ overflowWrap: 'anywhere' }}
          >
            {name}
          </Link>
          <Typography.Text
            type="secondary"
            copyable={{ text: record.id }}
            style={{ fontSize: 12, overflowWrap: 'anywhere' }}
          >
            ID：{record.id}
          </Typography.Text>
        </Flex>
      ),
    },
    {
      title: '文件类型',
      dataIndex: 'mime_type',
      width: 120,
      render: (mimeType: string) => (
        <Tooltip title={mimeType}>
          <Tag>{FILE_TYPE_LABELS[mimeType] ?? '其他'}</Tag>
        </Tooltip>
      ),
    },
    {
      title: '文件大小',
      dataIndex: 'size',
      width: 120,
      render: (size: number) => (
        <Tooltip title={`${size.toLocaleString('zh-CN')} 字节`}>
          <span>{formatFileSize(size)}</span>
        </Tooltip>
      ),
    },
    {
      title: '处理状态 / 失败原因',
      key: 'status',
      width: 260,
      render: (_, record) => {
        const info = getDocumentStatusInfo(record.status)
        return (
          <Flex vertical align="start" gap={4}>
            <Tag color={info.color}>{info.text}</Tag>
            {record.error_message && (
              <Typography.Text
                type="danger"
                ellipsis={{ tooltip: record.error_message }}
                style={{ maxWidth: 230, fontSize: 12 }}
              >
                {record.error_message}
              </Typography.Text>
            )}
          </Flex>
        )
      },
    },
    {
      title: '权限标签',
      key: 'permission-tags',
      width: 200,
      render: (_, record) => <PermissionTags tags={record.permission_tags} />,
    },
    {
      title: '上传时间',
      dataIndex: 'created_at',
      width: 190,
      render: (value: string) => new Date(value).toLocaleString('zh-CN'),
    },
    {
      title: '最近更新',
      dataIndex: 'updated_at',
      width: 190,
      render: (value: string) => new Date(value).toLocaleString('zh-CN'),
    },
    {
      title: '操作',
      key: 'actions',
      width: 190,
      fixed: 'right',
      render: (_, record) => {
        const deletable = DELETEABLE_STATUSES.has(record.status)
        const deleteDisabled = !deletable || busy
        const deleteDisabledReason = !deletable
          ? '文档正在处理中，暂不能删除，请等待处理完成。'
          : busy ? '正在提交文档操作，请稍候。' : undefined

        return (
          <Space>
            <Button
              size="small"
              icon={<ReloadOutlined />}
              disabled={record.status !== 'failed' || busy}
              loading={retryMutation.isPending && retryMutation.variables === record.id}
              onClick={() => retryMutation.mutate(record.id)}
            >
              重试
            </Button>
            <Popconfirm
              title="确认删除此文档？"
              description="将永久删除文档及关联分块，同时尝试删除 COS 中的原文件，此操作无法撤销。"
              okText="确认删除"
              cancelText="取消"
              okButtonProps={{ danger: true }}
              disabled={deleteDisabled}
              onConfirm={() => deleteMutation.mutate(record.id)}
            >
              <Tooltip title={deleteDisabledReason}>
                {/* span 接收禁用按钮无法接收的鼠标事件，保证 Tooltip 可触发。 */}
                <span style={{ display: 'inline-block' }}>
                  <Button
                    danger
                    size="small"
                    icon={<DeleteOutlined />}
                    disabled={deleteDisabled}
                    loading={deleteMutation.isPending && deleteMutation.variables === record.id}
                  >
                    删除
                  </Button>
                </span>
              </Tooltip>
            </Popconfirm>
          </Space>
        )
      },
    },
  ]

  return (
    <section className="kb-stage" aria-labelledby="kb-page-title">
      <StageHead
        eyebrow="DOCUMENTS"
        headline="文档管理"
        description={admin ? '上传资料、设置权限标签和查看处理进度。' : '浏览有权访问的文档和分块。'}
      />

      <Flex vertical gap="large">
        {admin && <div><Button type="primary" icon={<UploadOutlined />} onClick={() => setUploadOpen(true)}>上传文档</Button></div>}
        {admin && <Modal
          title="上传文档" open={uploadOpen} onCancel={closeUpload} okText="上传"
          confirmLoading={uploadMutation.isPending} okButtonProps={{ disabled: !file || !roleTags.isSuccess }}
          cancelButtonProps={{ disabled: uploadMutation.isPending }} closable={!uploadMutation.isPending}
          mask={{ closable: !uploadMutation.isPending }} keyboard={!uploadMutation.isPending}
          onOk={() => { if (file && roleTags.isSuccess && !uploadMutation.isPending) uploadMutation.mutate({ file, tags }) }}
        >
          <Form layout="vertical" disabled={uploadMutation.isPending}>
            <Form.Item label="文档文件" required extra="支持 PDF、DOCX、Markdown、TXT、HTML">
              <Upload accept=".pdf,.docx,.md,.markdown,.txt,.html,.htm" maxCount={1}
                beforeUpload={(selected) => { setFile(selected); return false }}
                onRemove={() => { setFile(null) }} showUploadList={Boolean(file)}
                fileList={file ? [{ uid: 'selected', name: file.name }] : []}>
                <Button icon={<UploadOutlined />}>选择文件</Button>
              </Upload>
            </Form.Item>
            <DocumentPermissionSelect id="upload-permission-tags" roles={roleTags}
              value={tags} onChange={setTags} disabled={uploadMutation.isPending} />
          </Form>
        </Modal>}

        {listQuery.isError && (
          <Alert
            type="error"
            showIcon
            title="文档列表加载失败"
            description="请点击刷新重试；已有列表数据将保留展示。"
          />
        )}
        {statusQueries.some((query) => query.isError) && (
          <Alert
            type="warning"
            showIcon
            title="部分文档状态更新失败"
            description="当前显示上次结果，请点击刷新重新查询状态。"
          />
        )}

        <Card
          title="文档列表"
          extra={
            <Button
              icon={<ReloadOutlined />}
              loading={listQuery.isFetching}
              onClick={() => {
                void refreshDocuments()
                void queryClient.invalidateQueries({ queryKey: ['document-status'] })
              }}
            >
              刷新
            </Button>
          }
        >
          <Table<DocumentResponse>
            rowKey="id"
            columns={admin ? columns : columns.filter((column) => column.key !== 'actions')}
            dataSource={rows}
            loading={listQuery.isFetching}
            scroll={{ x: admin ? 1600 : 1400 }}
            locale={{
              emptyText: (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description={listQuery.isError ? '暂时无法获取文档，请刷新重试' : admin ? '暂无文档，点击上方按钮上传资料' : '暂无可访问的文档'}
                />
              ),
            }}
            pagination={{
              current: page,
              pageSize: PAGE_SIZE,
              total: listQuery.data?.total ?? 0,
              showSizeChanger: false,
              onChange: setPage,
              showTotal: (total) => `共 ${total} 份文档`,
            }}
          />
        </Card>

        <p className="kb-stage-note">
          处理中的文档会自动更新状态，点击文档名称可进入详情页。
        </p>
      </Flex>
    </section>
  )
}

export default DocumentsPage
