type StorageAccess = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>

const conversationKey = (userId: string) => `kb.last-conversation.${userId}`

export function getLastConversation(storage: StorageAccess, userId: string) {
  return storage.getItem(conversationKey(userId))
}

export function rememberConversation(storage: StorageAccess, userId: string, conversationId: string) {
  storage.setItem(conversationKey(userId), conversationId)
}

export function forgetConversation(storage: StorageAccess, userId: string, conversationId: string) {
  if (getLastConversation(storage, userId) === conversationId) storage.removeItem(conversationKey(userId))
}

export function safeReturnTo(path: string | null) {
  // eslint-disable-next-line no-control-regex -- 拒绝浏览器解析 URL 时可能忽略的控制字符。
  if (!path?.startsWith('/') || /^\/[\\/]|[\u0000-\u001f]/.test(path)) return '/chat'
  const url = new URL(path, 'https://internal.invalid')
  if (url.origin !== 'https://internal.invalid' || /^\/login\/?$/i.test(url.pathname)) return '/chat'
  return url.pathname + url.search + url.hash
}
