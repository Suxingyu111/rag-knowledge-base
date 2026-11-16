import { DownloadOutlined } from '@ant-design/icons'
import { useMutation } from '@tanstack/react-query'
import { App, Button } from 'antd'

import { api, isApiError } from '@/api/client'
import { useAuthStore } from '@/stores/authStore'

export default function DocumentDownloadButton({ document }: { document: { id: string; name: string } }) {
  const { message } = App.useApp()
  const download = useMutation({
    mutationFn: async () => {
      const token = useAuthStore.getState().token
      const blob = await api.documents.download(document.id)
      if (token !== useAuthStore.getState().token) return
      const url = URL.createObjectURL(blob)
      try {
        const link = window.document.createElement('a')
        link.href = url
        link.download = document.name
        link.click()
      } finally {
        window.setTimeout(() => URL.revokeObjectURL(url), 30_000)
      }
    },
    onError: (error) => {
      if (isApiError(error) && error.status === 401) return
      message.error(isApiError(error) && error.isNetworkError
        ? '无法从文件存储读取原件，请检查网络或 COS 跨域设置。'
        : error.message)
    },
  })

  return <Button icon={<DownloadOutlined />} loading={download.isPending} onClick={() => download.mutate()}>下载原文件</Button>
}
