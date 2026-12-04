/** API 封装：全部走 /api（vite 代理或 FastAPI 同源） */

const controllerKey = 'probatrix.controller'

function readDesktopController() {
  const token = new URLSearchParams(window.location.hash.slice(1)).get('probatrix-controller')
  if (token && /^[A-Za-z0-9_-]{43}$/.test(token)) {
    window.history.replaceState(null, '', window.location.pathname + window.location.search)
    try { sessionStorage.setItem(controllerKey, token) } catch { /* 当前页面仍可使用授权 */ }
    return token
  }
  try { return sessionStorage.getItem(controllerKey) } catch { return null }
}

const controller = readDesktopController()
export const hasDesktopController = Boolean(controller)

function editorHeaders(revision) {
  const headers = {}
  if (controller) headers['X-Probatrix-Controller'] = controller
  if (revision !== undefined) headers['X-Probatrix-Revision'] = String(revision)
  return headers
}

async function req(method, url, body, headers = {}) {
  const opt = { method, headers, cache: 'no-store' }
  if (body !== undefined) {
    opt.headers['Content-Type'] = 'application/json'
    opt.body = JSON.stringify(body)
  }
  const res = await fetch(url, opt)
  if (!res.ok) {
    let detail = `${res.status}`
    try { detail = (await res.json()).detail || detail } catch { /* ignore */ }
    const error = new Error(`接口错误 ${url}: ${detail}`)
    error.status = res.status
    throw error
  }
  return res.json()
}

export const api = {
  listTemplates: () => req('GET', '/api/templates', undefined, editorHeaders()),
  refreshTemplates: revision => req('POST', '/api/templates/refresh', undefined, editorHeaders(revision)),
  schema: (tid) => req('GET', `/api/templates/${encodeURIComponent(tid)}/schema`),
  validateTable: (tid, template_hash, field, value) => req('POST',
    `/api/templates/${encodeURIComponent(tid)}/validate-table`, { template_hash, field, value }),
  run: (template_id, params, name = '', template_hash) =>
    req('POST', '/api/run', { template_id, params, name, template_hash }, editorHeaders()),
  runBatch: (template_id, items) => req('POST', '/api/run-batch', { template_id, items }, editorHeaders()),
  getProject: () => req('GET', '/api/project?include_results=true', undefined, editorHeaders()),
  putProject: (doc, revision, replaceProject = false) => req('PUT',
    replaceProject ? '/api/project?replace_project=true' : '/api/project', doc, editorHeaders(revision)),
  agentStatus: () => req('GET', '/api/agent'),
  approveAgent: (request_id, project, revision) => req('POST', '/api/agent/approve',
    { request_id, project }, editorHeaders(revision)),
  revokeAgent: request_id => req('POST', '/api/agent/revoke', { request_id }, editorHeaders()),
  hashCheck: () => req('GET', '/api/hash-check'),
  exportHtml: (html, title, meta, inline_assets = false) =>
    req('POST', '/api/export/html', { html, title, meta, inline_assets }),
  exportMd: (template_id, params, name = '', template_hash) =>
    req('POST', '/api/export/md', { template_id, params, name, template_hash }, editorHeaders()),
}
