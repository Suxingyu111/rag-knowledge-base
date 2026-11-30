import { FileTextOutlined } from '@ant-design/icons'
import { Button, Card } from 'antd'
import { useNavigate } from 'react-router-dom'

import StageHead from '@/components/StageHead'
import { ROUTE_PATHS } from '@/routes/paths'

export default function KnowledgeBasePage() {
  const navigate = useNavigate()

  return (
    <section className="kb-stage" aria-labelledby="kb-page-title">
      <StageHead headline="知识库" description="知识问答会在你有权访问的文档中查找资料。" />
      <Card className="kb-library-card">
        <h2>工作区文档</h2>
        <p>查看可访问的文档、索引状态和原文。</p>
        <Button icon={<FileTextOutlined />} onClick={() => navigate(ROUTE_PATHS.documents)} type="primary">
          打开文档管理
        </Button>
      </Card>
    </section>
  )
}
