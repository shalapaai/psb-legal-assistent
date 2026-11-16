import { useEffect, useState } from 'react'
import { apiMode } from '../../shared/api/config'
import { loadDocumentList, type DocumentSummary } from '../../shared/api/library'

export function useDocumentList(): DocumentSummary[] {
  const [documents, setDocuments] = useState<DocumentSummary[]>([])
  useEffect(() => {
    if (apiMode !== 'live') return
    const controller = new AbortController()
    loadDocumentList(controller.signal).then(setDocuments).catch(() => undefined)
    return () => controller.abort()
  }, [])
  return documents
}
