import { useEffect, useRef } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Alert, Button, Empty, Spin } from 'antd'
import MarkdownComponents from '@/components/MarkdownComponents'

import { api } from '@/api/client'
import type { DocumentResponse } from '@/client/types.gen'
import { isMarkdownDocument } from '@/utils/documentFile'
import DocumentDownloadButton from '@/components/DocumentDownloadButton'

/** 文本、PDF 与 HTML 均通过后端读取，HTML 使用不具备同源权限的沙箱。 */
export default function DocumentPreview({ document }: { document: DocumentResponse }) {
  const mime = document.mime_type.split(';', 1)[0].trim().toLowerCase()
  const markdown = isMarkdownDocument(document)
  const text = useQuery({
    queryKey: ['document-preview', document.id, document.version, document.latest_task?.id],
    queryFn: ({ signal }) => api.documents.readText(document.id, { signal, silent: true }),
    enabled: markdown || mime === 'text/plain',
    retry: false,
  })

  if (markdown || mime === 'text/plain') {
    return (
      <Spin spinning={text.isLoading}>
        {text.isError ? (
          <Alert type="error" showIcon title="原文读取失败"
            description={text.error.message}
            action={<Button onClick={() => { void text.refetch() }}>重试</Button>} />
        ) : text.isSuccess ? (
          <div style={{ maxHeight: 600, overflow: 'auto', overflowWrap: 'anywhere' }}>
            {markdown ? <MarkdownComponents>{text.data}</MarkdownComponents>
              : <pre style={{ whiteSpace: 'pre-wrap' }}>{text.data}</pre>}
          </div>
        ) : <p>正在读取原文…</p>}
      </Spin>
    )
  }
  if (['application/pdf', 'text/html', 'application/xhtml+xml'].includes(mime)) {
    return <BinaryPreview key={document.id} document={document} pdf={mime === 'application/pdf'} />
  }
  return (
    <Empty description={mime === 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
      ? 'DOCX 暂不支持在线预览，请下载后查看' : '此文件类型暂不支持在线预览'}>
      <DocumentDownloadButton document={document} />
    </Empty>
  )
}

function BinaryPreview({ document, pdf }: { document: DocumentResponse; pdf: boolean }) {
  const frame = useRef<HTMLIFrameElement>(null)
  const query = useQuery({
    queryKey: ['document-preview', document.id, document.version, document.latest_task?.id, 'binary'],
    queryFn: async ({ signal }) => {
      const blob = await api.documents.readPreview(document.id, { signal, silent: true })
      if (pdf) return blob
      // Blob URL 不继承 HTTP 响应头，显式保留资源限制，iframe 再禁用脚本和同源访问。
      const policy = `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; form-action 'none'; base-uri 'none'">`
      return new Blob([policy, blob], { type: 'text/html;charset=utf-8' })
    },
    retry: false,
  })
  const blob = query.data
  useEffect(() => {
    if (!blob || !frame.current) return
    const url = URL.createObjectURL(blob)
    frame.current.src = url
    return () => URL.revokeObjectURL(url)
  }, [blob, query.error])

  if (query.error) return <Alert showIcon type="error" title="原文预览失败" description={query.error.message}
    action={<Button onClick={() => void query.refetch()}>重试</Button>} />
  if (!blob) return <Spin />
  return <iframe ref={frame} title={`${document.name} 原文预览`}
    sandbox={pdf ? undefined : ''} referrerPolicy="no-referrer"
    style={{ width: '100%', height: 600, border: 0 }} />
}
