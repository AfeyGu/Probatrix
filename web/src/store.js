/** 全局状态：模板、工程（计算项集合）、视图、运行结果。
 *
 * 设计对齐 docs/架构全景.md：
 * - 工程数据模型：items = 多个计算项（完整 params，无隐藏状态）；
 * - 列显隐配置存 views[template_id].hidden_cols；
 * - 自动实时计算：参数变更防抖 300ms，仅手动模板除外；
 * - 统一设置只是「批量赋值操作」，每行参数始终存完整值。
 */
import { reactive } from 'vue'
import { api, hasDesktopController } from './api'
import { cloneTable } from './tableInput'

// 工程文件版本与 src/probatrix/project.py 的 FORMAT_VERSION 同步。
const PROJECT_FORMAT_VERSION = 1
export const PROJECT_FILE_SUFFIX = '.pbproj'
export const PROJECT_FILE_TYPE = {
  description: 'Probatrix 工程',
  accept: { 'application/x-probatrix-project+json': [PROJECT_FILE_SUFFIX] },
}

export const store = reactive({
  templates: [],
  loaderErrors: [],
  staleIds: new Set(),           // 模板 hash 已变的计算项 id
  tableReviews: new Map(),       // 计算项 id → 待复核的旧表格参数名
  tableDrafts: new Set(),        // 尚未应用的表格编辑器

  currentTemplateId: '',
  schema: null,                  // {params: [...], name, manual, hash, ...}

  project: { name: '未命名工程', items: [], views: {} },
  projectReady: false,
  agent: null,
  handingOff: false,
  saveError: '',
  activeItemId: null,
  viewMode: 'single',            // 'single' | 'batch'

  results: Object.create(null),  // itemId -> RunResult（单项/批量共用）
  runningIds: new Set(),

  /** 导出偏好：离线版内嵌 KaTeX（~0.7 MB/文件，断网可看）；界面主题（浅色多套） */
  pref: {
    offlineExport: localStorage.getItem('probatrix.offline') === '1',
    theme: localStorage.getItem('probatrix.theme') || 'notion',
  },
})

export function setOfflineExport(v) {
  store.pref.offlineExport = v
  localStorage.setItem('probatrix.offline', v ? '1' : '0')
}

/** 主题切换 = 换一组 --cb-* 变量值（见 App.vue 的 data-theme 块） */
export function setTheme(t) {
  store.pref.theme = t
  localStorage.setItem('probatrix.theme', t)
  applyTheme(t)
}

function applyTheme(t) {
  document.documentElement.dataset.theme = t
}
applyTheme(store.pref.theme)

let templateSelection = null
const runTimers = new Map()
const runningRequests = new Map()
// 参数已改、结果未重算的项。界面据此标记旧结果，导出前也用它确认计算结果。
const dirtyIds = reactive(new Set())
let serverId = ''                     // 本次服务进程的标识（后端 GET /api/project 带出）
let syncTimer
let projectRevision
let projectQueue = Promise.resolve()

export function projectReadOnly() {
  return !store.projectReady || store.handingOff ||
    !!(store.agent && (!hasDesktopController || store.agent.active))
}

// 防抖保存、切换工程、授权和跟随使用同一条请求队列，旧响应不会抢在新状态后应用。
function queueProjectAction(action) {
  const pending = projectQueue.then(action)
  projectQueue = pending.catch(() => {})
  return pending
}

function receiveAgentState(doc) {
  store.agent = doc.agent ?? null
  projectRevision = doc.agent?.revision
}

function syncDebounced() {
  if (projectReadOnly()) return
  clearTimeout(syncTimer)
  syncTimer = setTimeout(() => {
    queueProjectAction(async () => {
      if (projectReadOnly()) return
      receiveAgentState(await api.putProject(currentDoc(), projectRevision))
      store.saveError = ''
    }).catch(error => { store.saveError = `工程修改未同步。${error.message}` })
  }, 800)
}

// ---------------------------------------------------------------- 基础
export async function init() {
  await loadTemplates()
  // 先取工程（含 server_id）再恢复保存句柄：句柄与会话绑定，比对要在拿到 id 之后
  await adoptProject(await api.getProject())
  await restoreFileHandle()
  store.projectReady = true
  if (store.agent) setTimeout(pollAgent, 1000)
}

async function pollAgent() {
  try {
    if (store.handingOff) return
    await queueProjectAction(async () => {
      if (store.handingOff) return
      const latest = await api.agentStatus()
      if ((store.agent?.active || latest.active || !hasDesktopController) &&
          latest.revision !== projectRevision) {
        await adoptProject(await api.getProject())
      } else {
        store.agent = latest
      }
      if (!store.projectReady) {
        store.projectReady = true
        if (!projectReadOnly()) syncDebounced()
      }
    })
  } catch { /* 暂时无法读取时保留当前工程和编辑状态，下次轮询重试 */ }
  finally { setTimeout(pollAgent, 1000) }
}

export async function loadTemplates() {
  const data = await api.listTemplates()
  store.templates = data.templates
  store.loaderErrors = data.errors
  await refreshStale()
}

export async function refreshTemplates() {
  if (projectReadOnly()) return
  checkTableDrafts()
  let fallback
  let refreshed = false
  store.handingOff = true
  clearTimeout(syncTimer)
  try {
    await queueProjectAction(async () => {
      // 提交已应用的参数，让版本检查也覆盖尚在防抖队列里的计算项。
      receiveAgentState(await api.putProject(currentDoc(), projectRevision))
      const data = await api.refreshTemplates(projectRevision)
      store.templates = data.templates
      store.loaderErrors = data.errors
      await refreshStale()
      store.saveError = ''
    })
    const current = store.currentTemplateId
    if (current && store.templates.some(t => t.template_id === current)) {
      const schema = await api.schema(current)
      if (store.currentTemplateId === current) store.schema = schema
      prepareVisibleItems()
    } else if (current && store.templates.length) {
      fallback = store.templates[0].template_id
    }
    refreshed = true
  } finally {
    store.handingOff = false
    if (!refreshed) syncDebounced()
  }
  if (fallback) await selectTemplate(fallback)
}

export async function selectTemplate(templateId, createDefault = true) {
  const project = store.project
  store.currentTemplateId = templateId
  if (store.schema?.template_id !== templateId) store.schema = null
  const selection = { templateId, schema: api.schema(templateId) }
  templateSelection = selection
  try {
    const schema = await selection.schema
    if (templateSelection !== selection) return false
    store.schema = schema
    if (store.project !== project) return false

    const items = itemsOf(templateId)
    if (!items.length && createDefault && !projectReadOnly()) {
      await addItem(templateId)
    } else {
      prepareVisibleItems()
    }
    return templateSelection === selection && store.project === project
  } catch (error) {
    if (templateSelection !== selection || store.project !== project) return false
    throw error
  } finally {
    if (templateSelection === selection) templateSelection = null
  }
}

function prepareVisibleItems() {
  const items = itemsOf(store.currentTemplateId)
  // 补算供预览和导出使用，查看工程本身不产生工程写入。
  for (const item of items) {
    if (!store.results[item.id] && !store.runningIds.has(item.id)) scheduleRun(item.id)
  }
  if (store.viewMode === 'single' && !items.some(i => i.id === store.activeItemId)) {
    store.activeItemId = items[0]?.id ?? null
  }
}

export function setView(mode) {
  store.viewMode = mode
  if (mode === 'single') {
    const items = itemsOf(store.currentTemplateId)
    if (!store.activeItemId || !items.some(i => i.id === store.activeItemId)) {
      store.activeItemId = items[0]?.id ?? null
    }
  }
}

// ---------------------------------------------------------------- 工程项
export function itemsOf(templateId) {
  return store.project.items.filter(i => i.template_id === templateId)
}

export function activeItem() {
  return store.project.items.find(i => i.id === store.activeItemId) ?? null
}

/** 侧栏、预览和批量表共用计算状态，参数已改时标出待重算。 */
export function itemResultStatus(itemId) {
  if (store.tableReviews.has(itemId)) return { label: '待复核', type: 'warning', fresh: false }
  if (store.runningIds.has(itemId)) return { label: '计算中', type: 'info', fresh: false }
  if (dirtyIds.has(itemId)) return { label: '待重算', type: 'warning', fresh: false }
  const result = store.results[itemId]
  if (!result) return { label: '待计算', type: 'info', fresh: false }
  if (!result.ok) return { label: '出错', type: 'danger', fresh: true }
  if (result.all_ok === true) return { label: '满足', type: 'success', fresh: true }
  if (result.all_ok === false) return { label: '不满足', type: 'danger', fresh: true }
  return { label: '无验算', type: 'info', fresh: true }
}

export async function addItem(templateId) {
  if (projectReadOnly()) return null
  const project = store.project
  const selection = templateSelection
  let schema = store.schema
  if (schema?.template_id !== templateId) {
    // 切换期间的加项和模板切换共用同一次参数请求。
    schema = await (selection?.templateId === templateId ? selection.schema : api.schema(templateId))
  }
  if (store.project !== project || projectReadOnly()) return null

  const count = itemsOf(templateId).length + 1
  const params = {}
  // 派生只读值不进工程文件：它由模板按当前选择算出来。
  // 存了旧值，模板换表后那份数会留在工程里误导人。
  for (const p of schema.params) {
    if (p.derived || (p.type === 'table' && !Object.hasOwn(p, 'default'))) continue
    params[p.name] = p.type === 'table' ? cloneTable(p.default) : p.default
  }
  const item = {
    id: crypto.randomUUID().replace(/-/g, '').slice(0, 12),
    name: defaultItemName(templateId, count),
    template_id: templateId,
    template_hash: schema.hash,
    params,
  }
  project.items.push(item)
  if (store.currentTemplateId === templateId) {
    if (!store.schema && !templateSelection) store.schema = schema
    store.activeItemId = item.id
  }
  scheduleRun(item.id)
  syncDebounced()
  // 必须返回数组里的 reactive 代理：给原始对象赋值会绕过代理、不触发重渲染
  return project.items[project.items.length - 1]
}

function defaultItemName(templateId, count) {
  const stem = templateId.split('.')[0].toUpperCase()
  return `${stem}-${count}`
}

export function copyItem(id) {
  if (projectReadOnly()) return
  const idx = store.project.items.findIndex(i => i.id === id)
  if (idx < 0) return
  const src = store.project.items[idx]
  const copy = {
    ...structuredClone(toRawItem(src)),
    id: crypto.randomUUID().replace(/-/g, '').slice(0, 12),
    name: src.name + '-副本',
  }
  store.project.items.splice(idx + 1, 0, copy)
  if (store.staleIds.has(id)) store.staleIds.add(copy.id)
  if (store.tableReviews.has(id)) store.tableReviews.set(copy.id, store.tableReviews.get(id).slice())
  store.activeItemId = copy.id
  scheduleRun(copy.id)
  syncDebounced()
  return store.project.items[idx + 1]          // 同上：返回代理
}

// 去掉 vue 响应式代理，保证 JSON 干净。
// deps（依赖模块 hash，旧工程可能已带）是工程文件契约里要保留的数据，投影不许剥。
function toRawItem(item) {
  return JSON.parse(JSON.stringify({
    id: item.id, name: item.name, template_id: item.template_id,
    template_hash: item.template_hash, params: item.params,
    deps: item.deps ?? {},
  }))
}

export function deleteItem(id) {
  if (projectReadOnly()) return
  const idx = store.project.items.findIndex(i => i.id === id)
  if (idx < 0) return
  store.project.items.splice(idx, 1)
  store.staleIds.delete(id)
  store.tableReviews.delete(id)
  clearItemResult(id)
  dirtyIds.delete(id)
  syncDebounced()
  if (store.activeItemId === id) {
    store.activeItemId = itemsOf(store.currentTemplateId)[0]?.id ?? null
  }
}

/** 改了名字等非参数内容：标记变更并延迟回写 */
export function touch() {
  syncDebounced()
}

/** 上移/下移：与同模板相邻的计算项交换位置（dir: -1 上移 / 1 下移） */
export function moveItem(templateId, id, dir) {
  if (projectReadOnly()) return
  const items = store.project.items
  const idx = items.findIndex(i => i.id === id)
  if (idx < 0) return
  let j = idx
  if (dir < 0) {
    for (let k = idx - 1; k >= 0; k--)
      if (items[k].template_id === templateId) { j = k; break }
  } else {
    for (let k = idx + 1; k < items.length; k++)
      if (items[k].template_id === templateId) { j = k; break }
  }
  if (j === idx) return                       // 已在顶部/底部
  const [it] = items.splice(idx, 1)
  items.splice(j, 0, it)
  syncDebounced()
}

// ---------------------------------------------------------------- 运行
function cancelItemRun(itemId) {
  clearTimeout(runTimers.get(itemId))
  runTimers.delete(itemId)
  runningRequests.delete(itemId)
  store.runningIds.delete(itemId)
}

function clearItemResult(itemId) {
  cancelItemRun(itemId)
  delete store.results[itemId]
}

function scheduleRun(itemId) {
  const item = store.project.items.find(i => i.id === itemId)
  if (!item) return
  const meta = store.templates.find(t => t.template_id === item.template_id)
  if (meta?.manual) return
  clearTimeout(runTimers.get(itemId))
  runTimers.set(itemId, setTimeout(() => runItem(itemId), 300))
}

export function changeItem(itemId) {
  if (projectReadOnly()) return
  cancelItemRun(itemId)
  dirtyIds.add(itemId)
  scheduleRun(itemId)
  syncDebounced()
}

export async function runItem(itemId) {
  const item = store.project.items.find(i => i.id === itemId)
  if (!item) return
  clearTimeout(runTimers.get(itemId))
  runTimers.delete(itemId)
  const request = api.run(item.template_id, item.params, item.name, item.template_hash)
  runningRequests.set(itemId, request)
  store.runningIds.add(itemId)
  let result
  try {
    result = await request
  } catch (error) {
    result = { ok: false, error_title: '请求失败', error: String(error) }
  }
  if (runningRequests.get(itemId) !== request) return
  runningRequests.delete(itemId)
  dirtyIds.delete(itemId)             // 这份结果（含失败）已对应当前参数
  store.results[itemId] = result
  store.runningIds.delete(itemId)
}

export async function runAll(templateId) {
  const items = itemsOf(templateId)
  await Promise.all(items.map(i => runItem(i.id)))
}

/** 统一设置：把若干字段值应用到模板的全部行（批量赋值，非存储结构）。 */
export function applyToAll(templateId, fields) {
  if (projectReadOnly()) return
  for (const item of itemsOf(templateId)) {
    for (const [name, value] of Object.entries(fields)) {
      if (Array.isArray(value)) {
        item.params[name] = cloneTable(value)
        delete store.results[item.id]
      } else {
        item.params[name] = value
      }
    }
    changeItem(item.id)
  }
}

export function applyTable(item, field, value, hash) {
  if (projectReadOnly() || store.schema?.hash !== hash || store.schema.template_id !== item.template_id
      || !store.project.items.includes(item) || item.template_id !== store.currentTemplateId) return false
  item.params[field] = cloneTable(value)
  delete store.results[item.id]
  changeItem(item.id)
  return true
}

export function confirmTableReview(item, hash) {
  if (projectReadOnly() || store.tableDrafts.size || store.schema?.hash !== hash
      || !store.project.items.includes(item) || item.template_id !== store.currentTemplateId) return
  const retired = store.tableReviews.get(item.id)
  if (!retired) return
  for (const name of retired) delete item.params[name]
  item.template_hash = hash
  store.tableReviews.delete(item.id)
  store.staleIds.delete(item.id)
  delete store.results[item.id]
  changeItem(item.id)
}

// ---------------------------------------------------------------- 列显隐
export function hiddenCols(templateId) {
  const saved = store.project.views[templateId]?.hidden_cols
  if (saved) return saved
  // 未保存过列配置：用声明里的默认隐藏标记
  // （batch_hidden、带 show_if 的条件参数、派生只读值——它们不用逐行填）
  return (store.schema?.params ?? [])
    .filter(p => p.batch_hidden || p.show_if || p.derived)
    .map(p => p.name)
}

export function toggleCol(templateId, name, visible) {
  if (projectReadOnly()) return
  const views = store.project.views
  // 首次勾选时以当前生效集合初始化（含 batch_hidden 默认隐藏项），此后为绝对集合
  const view = (views[templateId] ??= { hidden_cols: hiddenCols(templateId).slice() })
  const hidden = new Set(view.hidden_cols)
  visible ? hidden.delete(name) : hidden.add(name)
  view.hidden_cols = [...hidden]
  syncDebounced()
}

export function visibleParams(templateId) {
  if (!store.schema) return []
  const hidden = new Set(hiddenCols(templateId))
  return store.schema.params.filter(p => !hidden.has(p.name))
}

export function paramText(value) {
  if (value == null || value === '') return '—'
  if (typeof value === 'boolean') return value ? '开' : '关'
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}

// ---------------------------------------------------------------- hash 校验
export async function refreshStale() {
  try {
    const { items } = await api.hashCheck()
    store.staleIds = new Set(items.filter(i => i.stale).map(i => i.id))
    store.tableReviews = new Map(items.filter(i => i.table_review).map(i => [i.id, i.retired_tables]))
    for (const id of store.tableReviews.keys()) {
      const result = store.results[id]
      if (result?.ok || store.runningIds.has(id)) clearItemResult(id)
    }
  } catch { /* 工程为空等，忽略 */ }
}

// ---------------------------------------------------------------- 工程 IO
export function currentDoc() {
  return {
    name: store.project.name,
    items: store.project.items.map(toRawItem),
    views: store.project.views,
  }
}

function projectFileDoc() {
  return { format_version: PROJECT_FORMAT_VERSION, ...currentDoc() }
}

async function adoptProject(doc, replaced = false) {
  const incoming = new Map(doc.items.map(item => [item.id, item]))
  const unchanged = new Map()
  for (const item of store.project.items) {
    const next = incoming.get(item.id)
    if (!replaced && next && JSON.stringify(toRawItem(item)) === JSON.stringify(toRawItem(next))) {
      unchanged.set(item.id, item)
    } else {
      clearItemResult(item.id)
      dirtyIds.delete(item.id)
      store.staleIds.delete(item.id)
    }
  }
  serverId = doc.server_id ?? ''
  const items = doc.items.map(item => unchanged.get(item.id) ?? item)
  store.project = { name: doc.name, items, views: doc.views ?? {} }
  // 同一项沿用本地结果时，也保留其待重算状态。服务端结果对应本次工程快照。
  for (const [id, result] of Object.entries(doc.results ?? {})) {
    clearItemResult(id)
    dirtyIds.delete(id)
    store.results[id] = result
  }
  receiveAgentState(doc)

  const current = store.currentTemplateId
  const first = items.find(item => store.templates.some(t => t.template_id === item.template_id))
  const hasCurrent = items.some(item => item.template_id === current)
  if (replaced && first) store.activeItemId = first.id
  const templateId = (replaced || !current || (!hasCurrent && doc.agent?.active)) && first
    ? first.template_id : current
  if (templateId && store.schema?.template_id !== templateId) {
    await selectTemplate(templateId, false)
  } else {
    prepareVisibleItems()
  }
  if (replaced && !items.length) store.activeItemId = null
}

async function replaceProject(doc) {
  if (projectReadOnly()) throw new Error('当前工程处于只读状态')
  checkTableDrafts()
  store.handingOff = true
  clearTimeout(syncTimer)
  let replaced = false
  try {
    await queueProjectAction(async () => {
      const saved = await api.putProject(doc, projectRevision, true)
      await adoptProject(saved, true)
      replaced = true
      await refreshStale()
      store.saveError = ''
    })
  } finally {
    store.handingOff = false
    if (!replaced) syncDebounced()
  }
}

function checkTableDrafts() {
  if (store.tableDrafts.size) throw new Error('请先应用或取消表格中的修改')
}

export async function approveAgentEdit(requestId) {
  if (!hasDesktopController || projectReadOnly()) return
  checkTableDrafts()
  store.handingOff = true
  clearTimeout(syncTimer)
  try {
    await queueProjectAction(async () => {
      // 后端以当前版本为条件，将草稿保存与授权一起提交。
      const doc = await api.approveAgent(requestId, currentDoc(), projectRevision)
      await adoptProject(doc)
      store.saveError = ''
    })
  } catch (error) {
    // 响应丢失时，等下一次读取授权状态后再恢复编辑，避免新的草稿被跟随刷新覆盖。
    if (!error.status || error.status >= 500) store.projectReady = false
    throw error
  } finally {
    store.handingOff = false
    if (!projectReadOnly()) syncDebounced()
  }
}

export async function revokeAgentEdit(requestId) {
  if (!hasDesktopController || store.handingOff) return
  const wasActive = store.agent?.active?.id === requestId
  store.handingOff = true
  try {
    await queueProjectAction(async () => {
      const doc = await api.revokeAgent(requestId)
      if (wasActive) {
        await adoptProject(doc)
        store.saveError = ''
      } else {
        store.agent = doc.agent   // 拒绝申请时保留仍在编辑的本地草稿
      }
    })
  } finally {
    store.handingOff = false
    if (!wasActive && !projectReadOnly()) syncDebounced()
  }
}

export function downloadFile(filename, content, mime = 'application/json') {
  const blob = new Blob([content], { type: mime })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = filename
  a.click()
  URL.revokeObjectURL(a.href)
}

// ---------------- 工程文件：File System Access API 原地保存 ----------------
// 首次保存弹原生「另存为」，之后每次保存直接覆写同一文件，像本地软件；
// 句柄存 IndexedDB，刷新页面后仍记得上次存哪。不支持的浏览器回退下载。
export const fsPickSupported = typeof window !== 'undefined' && 'showSaveFilePicker' in window

let fileHandle = null

function idb() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open('probatrix', 1)
    req.onupgradeneeded = () => req.result.createObjectStore('kv')
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
}

async function idbSet(key, val) {
  const db = await idb()
  return new Promise((resolve, reject) => {
    const tx = db.transaction('kv', 'readwrite')
    tx.objectStore('kv').put(val, key)
    tx.oncomplete = () => resolve()
    tx.onerror = () => reject(tx.error)
  })
}

async function idbGet(key) {
  const db = await idb()
  return new Promise((resolve, reject) => {
    const req = db.transaction('kv', 'readonly').objectStore('kv').get(key)
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
}

async function ensurePermission(handle) {
  if ((await handle.queryPermission({ mode: 'readwrite' })) === 'granted') return true
  return (await handle.requestPermission({ mode: 'readwrite' })) === 'granted'
}

async function writeProjectTo(handle) {
  const writable = await handle.createWritable()
  await writable.write(JSON.stringify(projectFileDoc(), null, 2))
  await writable.close()
}

async function restoreFileHandle() {
  if (!fsPickSupported) return
  try {
    const record = await idbGet('pbproj-handle')
    // 句柄绑定服务会话：服务重启（server_id 变）后旧句柄属于上一次进程的工程，
    // 沿用会把现在的工程静默写进别人的文件——丢弃，保存时重新选位置。
    fileHandle = (record?.handle && record.server_id === serverId) ? record.handle : null
  } catch { fileHandle = null }
}

/** 保存工程：有句柄则原地覆写；无句柄弹原生另存为。返回文件名，回退下载返回 null。 */
export async function saveProjectAs() {
  if (projectReadOnly()) throw new Error('当前工程处于只读状态')
  checkTableDrafts()
  if (!fsPickSupported) {
    downloadFile(`${store.project.name || '工程'}${PROJECT_FILE_SUFFIX}`, JSON.stringify(projectFileDoc(), null, 2))
    return null
  }
  if (fileHandle) {
    if (!(await ensurePermission(fileHandle))) throw new Error('未获得文件写入权限')
    await writeProjectTo(fileHandle)
    return fileHandle.name
  }
  fileHandle = await window.showSaveFilePicker({
    suggestedName: `${store.project.name || '工程'}${PROJECT_FILE_SUFFIX}`,
    types: [PROJECT_FILE_TYPE],
  })
  await writeProjectTo(fileHandle)
  await idbSet('pbproj-handle', { handle: fileHandle, server_id: serverId })
  return fileHandle.name
}

/** 打开工程：file 为 File（input 回退）或 FileSystemFileHandle（picker，可原地保存） */
export async function openProjectFile(file) {
  const handle = file?.getFile ? file : null
  const blob = handle ? await handle.getFile() : file
  const doc = JSON.parse(await blob.text())       // 解析失败让上层提示
  if (doc?.format_version !== PROJECT_FORMAT_VERSION) {
    throw new Error(`工程文件版本不支持（需要版本 ${PROJECT_FORMAT_VERSION}）`)
  }
  await replaceProject(doc)
  if (handle) {
    fileHandle = handle
    await idbSet('pbproj-handle', { handle, server_id: serverId })
  }
}

/** 新建空白工程：脱离当前文件，下次保存会弹另存为 */
export async function newBlankProject() {
  await replaceProject({ name: '未命名工程', items: [], views: {} })
  fileHandle = null
  if (fsPickSupported) { try { await idbSet('pbproj-handle', null) } catch { /* 忽略 */ } }
}

// ---------------------------------------------------------------- 导出
function metaFields(projectName) {
  return {
    工程名称: projectName,
    导出日期: new Date().toISOString().slice(0, 10),
  }
}

const escHtml = (s) => s.replace(/[&<>"']/g,
  (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))

async function htmlOf(html, title, projectName) {
  const { html: page } = await api.exportHtml(html, title, metaFields(projectName), store.pref.offlineExport)
  return page
}

/** 使用导出时的参数快照。等待在途计算，或补算自动项。 */
async function freshResultOf(snapshot) {
  const { id } = snapshot
  const item = store.project.items.find(i => i.id === id)
  if (!item) return { reason: '计算项不存在' }
  const expected = JSON.stringify(snapshot)
  const matchesSnapshot = () => store.project.items.includes(item) && JSON.stringify(toRawItem(item)) === expected
  if (!matchesSnapshot()) return { reason: '导出准备期间参数已改变' }
  if (store.tableReviews.has(id)) return { reason: '表格参数待复核' }
  const pending = runningRequests.get(id)
  if (pending) {
    await pending.catch(() => {})
  } else if (dirtyIds.has(id) || !store.results[id]) {
    const meta = store.templates.find(t => t.template_id === snapshot.template_id)
    if (meta?.manual) return { reason: '手动重算模板，参数已改未重算' }
    await runItem(id)
  }
  if (dirtyIds.has(id) || !matchesSnapshot()) return { reason: '导出准备期间参数已改变' }
  if (store.tableReviews.has(id)) return { reason: '表格参数待复核' }
  return { result: store.results[id] }
}

export async function exportItemHtml(itemId) {
  const item = store.project.items.find(i => i.id === itemId)
  if (!item) return
  const snapshot = toRawItem(item)
  const projectName = store.project.name
  const { result, reason } = await freshResultOf(snapshot)
  if (reason) throw new Error(`${snapshot.name}：${reason}`)
  if (!result?.ok) throw new Error('该计算项还没有成功计算结果，先让它算完')
  const page = await htmlOf(result.html, snapshot.name, projectName)
  downloadFile(`${snapshot.name}.html`, page, 'text/html')
}

/** 导出整个工程：各计算项按顺序合并，计算项之间分页；未包含的项点名返回。 */
export async function exportProjectHtml() {
  const projectName = store.project.name
  const parts = []
  const skipped = []
  for (const item of store.project.items.map(toRawItem)) {
    const { result, reason } = await freshResultOf(item)
    if (reason) { skipped.push(`${item.name}（${reason}）`); continue }
    if (!result?.ok) { skipped.push(`${item.name}（计算失败）`); continue }
    parts.push(`<h1>${escHtml(item.name)}</h1>\n${result.html}`)
  }
  if (!parts.length) {
    throw new Error(skipped.length
      ? `没有可导出的计算结果：${skipped.join('；')}`
      : '没有可导出的计算结果，先完成计算')
  }
  const page = await htmlOf(parts.join('\n<div class="page-break"></div>\n'), projectName, projectName)
  downloadFile(`${projectName || '工程'}.html`, page, 'text/html')
  return { skipped }
}

/** 导出 Markdown：md 是按需导出物，服务端按当前参数现算（预览响应不带 md）。 */
export async function exportItemMd(itemId) {
  const item = store.project.items.find(i => i.id === itemId)
  if (!item) return
  const { template_id, params, name, template_hash } = toRawItem(item)
  const { md } = await api.exportMd(template_id, params, name, template_hash)
  downloadFile(`${name}.md`, md, 'text/markdown')
}

export async function exportProjectMd() {
  const projectName = store.project.name
  const parts = []
  const skipped = []
  for (const item of store.project.items.map(toRawItem)) {
    try {
      const { md } = await api.exportMd(item.template_id, item.params, item.name, item.template_hash)
      parts.push(md)                       // 每项首行已有 # 计算书标题
    } catch { skipped.push(item.name) }    // 算不出来的项点名，不静默丢
  }
  if (!parts.length) {
    throw new Error(skipped.length
      ? `没有可导出的计算结果：${skipped.join('、')} 计算失败`
      : '没有可导出的计算结果，先完成计算')
  }
  downloadFile(`${projectName || '工程'}.md`, parts.join('\n\n<!-- pagebreak -->\n\n'), 'text/markdown')
  return { skipped }
}
