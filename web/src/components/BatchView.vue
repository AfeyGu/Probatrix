<script setup>
/** 批量视图：一行一个构件；列显隐、统一设置、Excel 粘贴、行内比值/结论。
 *
 * 布局按 v4 工作台：表格占满工作区，模板选择（由 App 经 #template 插槽注入）与批量操作
 * 收在同一条顶栏，统计条紧随其后；名称与结论靠左固定、最大比值靠前、行操作收进右侧
 * 64px 的 ⋯ 菜单。容器窄于 640px 时结论列不再固定，让参数列仍能横滚到视野中间。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { ElMessage } from 'element-plus'
import TableEditor from './TableEditor.vue'
import { tableSummary } from '../tableInput'
import { store, itemsOf, visibleParams, hiddenCols, toggleCol, changeItem,
         runAll, addItem, copyItem, deleteItem, moveItem, applyToAll,
         exportItemHtml, exportItemMd, projectReadOnly, paramText, applyTable,
         itemResultStatus } from '../store'

const emit = defineEmits({
  /** 打开单项视图：App 负责切视图、必要时切模板 */
  'open-item': id => typeof id === 'string',
})

const uid = useId()
const titleId = `${uid}-batch-title`
const root = ref(null)

const templateId = computed(() => store.currentTemplateId)
const items = computed(() => itemsOf(templateId.value))
const cols = computed(() => visibleParams(templateId.value))
const readOnly = computed(projectReadOnly)
/** 当前模板的参数声明是否已就绪（切换模板期间 schema 还是上一份） */
const schemaReady = computed(() => !!store.schema && store.schema.template_id === templateId.value)
/** 写入口要可写、有模板、且参数声明已就绪：批量视图在模板未就绪（甚至没有模板）时也会挂载 */
const writable = computed(() => !readOnly.value && !!templateId.value && schemaReady.value)

const runningAny = computed(() => items.value.some(i => store.runningIds.has(i.id)))
const runningCount = computed(() => items.value.filter(i => store.runningIds.has(i.id)).length)

// ---- 容器宽度：窄容器下结论列不再固定（固定列会挤掉参数列的视野）----
const containerWidth = ref(0)
let observer = null
onMounted(() => {
  if (!root.value || typeof ResizeObserver === 'undefined') return
  observer = new ResizeObserver(([entry]) => { containerWidth.value = entry.contentRect.width })
  observer.observe(root.value)
})
onBeforeUnmount(() => { observer?.disconnect(); observer = null })
const compact = computed(() => containerWidth.value > 0 && containerWidth.value < 640)
const nameWidth = computed(() => (compact.value ? 148 : 176))
const verdictFixed = computed(() => (compact.value ? false : 'left'))

/** 真正滚动的元素是 el-table 内部的 el-scrollbar 包裹层（见 scrollbar-tabindex）。
 *  它是 div，EP 不给它名字，这里补一个，让读屏听到「批量参数表格」。 */
const scrollName = '批量参数表格，可用方向键滚动'
function nameScrollWrap() {
  const wrap = root.value?.querySelector?.('.el-table__body-wrapper .el-scrollbar__wrap')
  if (!wrap || wrap.getAttribute('aria-label') === scrollName) return
  wrap.setAttribute('role', 'group')
  wrap.setAttribute('aria-label', scrollName)
}
/** 表格只在「模板参数就绪且有行」时挂载：它挂载/换模板后补一次可访问名 */
const tableShown = computed(() => schemaReady.value && items.value.length > 0)
watch(tableShown, shown => { if (!shown) return; nextTick().then(nameScrollWrap); },
      { immediate: true, flush: 'post' })

// ---- 行状态：与侧栏、单项视图同源（满足/不满足/无验算/出错/待重算/计算中/待复核）----
function statusOf(id) { return itemResultStatus(id) }
function runningOf(id) { return store.runningIds.has(id) }
/** 与当前参数对应的失败结果：结论列显示「出错」并挂原因提示 */
function failedOf(id) {
  const result = store.results[id]
  return !!result && !result.ok && itemResultStatus(id).fresh
}
function errorText(id) {
  const result = store.results[id]
  if (!result) return ''
  return result.error_title ? `${result.error_title}\n${result.error}` : String(result.error)
}
/** 只有与当前参数对应的成功结果才出比值：旧结果与计算中一律留空 */
function ratioOf(id) {
  const result = store.results[id]
  if (!itemResultStatus(id).fresh || !result?.ok || result.max_ratio == null) return null
  return result.max_ratio.toFixed(2)
}
function passedOf(id) {
  const result = store.results[id]
  return !!(itemResultStatus(id).fresh && result?.ok && result.all_ok !== false)
}

const summary = computed(() => {
  let done = 0, bad = 0, failed = 0, waiting = 0
  for (const item of items.value) {
    if (store.runningIds.has(item.id)) continue
    const result = store.results[item.id]
    // 旧结果不参与统计：它对应的不是当前参数
    if (!itemResultStatus(item.id).fresh) { waiting++; continue }
    if (!result) { waiting++; continue }
    if (!result.ok) { failed++; continue }
    done++
    if (result.all_ok === false) bad++
  }
  return { total: items.value.length, done, bad, failed, waiting }
})

const tableDialog = ref(null)
const tableTarget = ref(null)

async function openTable(row, field) {
  tableTarget.value = { row, field, hash: store.schema.hash }
  await nextTick()
  tableDialog.value.showModal()
}

function closeTable() {
  tableDialog.value.close()
}

function closeTableOnEscape(event) {
  if (store.tableDrafts.size) event.preventDefault()
}

function applyRowTable(value) {
  const { row, field, hash } = tableTarget.value
  if (applyTable(row, field.name, value, hash)) closeTable()
  else ElMessage.error('工程或模板已变更，请重新编辑表格')
}

function tableIssues(row, field) {
  return (store.results[row.id]?.parameter_errors ?? [])
    .filter(error => error.path[0] === field.name)
    .map(error => ({ path: error.path.slice(1), message: error.message }))
}

// ---- 统一设置（scratch 表单 → 应用到全部）----
const uniVisible = ref(false)
const uni = ref({})
const mixedNames = ref([])        // 各行取值不一致的参数名
const uniTables = ref({})
const uniField = ref(null)
const tableParams = computed(() => (store.schema?.params ?? []).filter(p => p.type === 'table'))
const hasTableReplacement = computed(() => !!Object.keys(uniTables.value).length)

function openUni() {
  if (!writable.value) return
  const items = itemsOf(templateId.value)
  if (!items.length) { ElMessage.info('先加一行再统一设置'); return }
  const val = {}
  const mixed = []
  for (const p of usableParams.value) {
    const first = items[0].params[p.name]
    const same = items.every(i => i.params[p.name] === first)
    // 取值不一致时预置空：number 用 null，其余用 ''，应用时跳过
    val[p.name] = same ? first : (cellType(p) === 'number' ? null : '')
    if (!same) mixed.push(p.name)
  }
  uni.value = val
  mixedNames.value = mixed
  uniTables.value = {}
  uniField.value = null
  uniVisible.value = true
}

function stageTable(value) {
  uniTables.value[uniField.value.name] = value
  uniField.value = null
}

function isMixed(p) { return mixedNames.value.includes(p.name) }
function applyUni() {
  if (readOnly.value) return
  if (hasTableReplacement.value && items.value.some(item => store.tableReviews.has(item.id))) {
    ElMessage.warning('请先在单项视图复核模板改动，再替换这些计算项的表格')
    return
  }
  // 只统一「本来就一致」的字段和「用户填/选了值」的字段；
  // 混合且留空的字段保持各行原值（避免用第一行的值悄悄覆盖其他行）
  const patch = { ...uniTables.value }
  for (const p of usableParams.value) {
    const v = uni.value[p.name]
    if (isMixed(p) && (v === '' || v == null)) continue
    patch[p.name] = v
  }
  applyToAll(templateId.value, patch)
  uniVisible.value = false
  ElMessage.success(`已统一 ${Object.keys(patch).length} 项参数`)
}

// ---- 列显隐 ----
const colVisible = ref(false)

// 统一设置只列能填/能选的参数（派生只读值由模板决定，不在此列）
const usableParams = computed(
  () => (store.schema?.params ?? []).filter(p => !p.derived && p.type !== 'table'))

function cellType(p) {
  if (p.type === 'table') return 'table'
  if (p.derived) return 'derived'          // 派生只读列：只显示，不可编辑
  if (p.choices) return 'select'
  if (p.type === 'float' || p.type === 'int') return 'number'
  if (p.type === 'bool') return 'switch'
  return 'text'
}

/** 派生求值失败的字段：该行用的是参数默认值，不是查表结果 */
function derivedFailed(row, p) {
  return !!store.results[row.id]?.derived_errors?.[p.name]
}

/** 派生只读值的显示文本（来自该行结果，未算出时显示 —） */
function derivedText(row, p) {
  const v = store.results[row.id]?.derived?.[p.name]
  if (v == null) return '—'
  return typeof v === 'number'
    ? (Number.isInteger(v) ? String(v) : String(Number(v.toFixed(2))))
    : String(v)
}

// ---- Excel 粘贴：TSV → 可见参数列，从焦点格起向右铺开，行数不够自动补行 ----
/** 参数列的单元格类名（el-table-column 的 class-name）。粘贴只认这些格子：
 *  结论、最大比值、结果指标与操作列都在参数列旁边，绝不能当参数写进去。 */
const PARAM_CELL = 'batch-param-cell'

function parameterCells(tr) {
  return Array.prototype.filter.call(
    tr.children, cell => cell.classList?.contains(PARAM_CELL))
}

/** 焦点所在的表格位置：行下标（items）与可见参数列下标。
 *  参数列前面还有名称、结论、最大比值三列，且固定列在 DOM 里排在最前，
 *  所以列下标不能拿 td.cellIndex 直接算——只能从参数格自身在行内的先后顺序数出来。
 *  焦点不在参数格（名称框、结果列、操作列、表头、表格外）时返回 null，放行原生粘贴。 */
function pasteOrigin(e) {
  const node = e.target instanceof Element ? e.target : document.activeElement
  const td = node?.closest?.('.el-table__body td')
  const tr = node?.closest?.('.el-table__body tr')
  if (!td || !tr || !td.classList.contains(PARAM_CELL)) return null
  const rowIndex = tr.parentElement
    ? Array.prototype.indexOf.call(tr.parentElement.children, tr) : -1
  if (rowIndex < 0 || rowIndex >= items.value.length) return null
  const col = parameterCells(tr).indexOf(td)
  if (col < 0 || col >= cols.value.length) return null
  return { row: rowIndex, col }
}

/** 布尔列：TRUE/FALSE/1/0/是/否（不分大小写）→ 布尔；认不出的保持原样 */
function coerceBool(v) {
  const t = v.trim()
  const lower = t.toLowerCase()
  if (lower === 'true' || lower === '1' || t === '是') return true
  if (lower === 'false' || lower === '0' || t === '否') return false
  return t
}

function onPaste(e) {
  if (!writable.value) return
  const text = e.clipboardData?.getData('text/plain')
  if (!text) return
  const start = pasteOrigin(e)
  if (!start) return          // 焦点不在参数格（名称框/结果列/操作列/表格外）：放行原生粘贴
  // 只剪行尾换行：Excel 复制时行首空单元格要留住（那格占位，不把整行左移一格）
  const rows = text.replace(/\r?\n$/, '').split(/\r?\n/).filter(Boolean).map(line => line.split('\t'))
  if (!rows.length) return
  e.preventDefault()
  if (rows.some(cells => cells.some((value, offset) => value.trim()
      && cols.value[start.col + offset]?.type === 'table'))) {
    ElMessage.warning('请打开对应的表格参数，再粘贴表格数据')
    return
  }
  const fields = cols.value.map(p => {
    const type = cellType(p)
    return {
      name: p.name,
      readOnly: p.derived || type === 'table',
      coerce: type === 'number'
        ? v => { const n = Number(v); return Number.isNaN(n) ? v : n }
        : type === 'switch' ? coerceBool : v => v.trim(),
    }
  })
  const write = (item, cells) => {
    cells.forEach((cell, j) => {
      const f = fields[start.col + j]
      if (!f || f.readOnly || cell === '') return    // 空单元格只占位，保留原值
      item.params[f.name] = f.coerce(cell)
    })
  }
  let appended = 0
  rows.forEach((cells, i) => {
    const item = items.value[start.row + i]
    if (!item) {
      addItem(templateId.value).then(created => {
        if (!created || readOnly.value) return
        write(created, cells)
        changeItem(created.id)
      })
      appended++
      return
    }
    write(item, cells)
    changeItem(item.id)
  })
  ElMessage.success(`粘贴 ${rows.length} 行${appended ? `（新增 ${appended} 行）` : ''}，开始重算`)
}

// ---- 结果指标列（模板经 b.metric() 输出，如 A端支座配筋）----
// 取当前模板所有行结果中出现过指标名的并集，按首次出现顺序排列
const metricKeys = computed(() => {
  const keys = []
  for (const it of items.value) {
    const m = store.results[it.id]?.metrics
    if (!m) continue
    for (const k of Object.keys(m)) if (!keys.includes(k)) keys.push(k)
  }
  return keys
})
function metricMinW(k) {
  let w = 0
  for (const ch of k) w += ch.charCodeAt(0) > 255 ? 14 : 7
  return Math.max(88, Math.ceil(w) + 24)
}

// 列最小宽度 = 表头文字单行宽度（拖动不可低于此值，保证单行显示）
function colMinW(p) {
  const text = (p.label || p.name) + (p.unit || '')
  let w = 0
  for (const ch of text) w += ch.charCodeAt(0) > 255 ? 14 : 7
  return Math.max(88, Math.ceil(w) + (p.choices ? 44 : 30))   // 选择框留箭头位
}

function canMove(row, dir) {
  const list = items.value
  const idx = list.findIndex(i => i.id === row.id)
  if (idx < 0) return false
  return dir < 0 ? idx > 0 : idx < list.length - 1
}

async function onExportRow(row) {
  try {
    await exportItemHtml(row.id)
    ElMessage.success(`已导出 ${row.name}`)
  } catch (e) { ElMessage.error(e.message) }
}

async function onExportRowMd(row) {
  try {
    await exportItemMd(row.id)
    ElMessage.success(`已导出 ${row.name}.md`)
  } catch (e) { ElMessage.error(e.message) }
}

/** 打开单项：表格里有未应用的草稿时先让人处理（切换视图会卸载编辑器，草稿就丢了） */
function openSingle(id) {
  if (store.tableDrafts.size) {
    ElMessage.info('请先应用或取消表格中的修改')
    return
  }
  emit('open-item', id)
}

/** 行操作菜单：一律按 id 找回当前行（上移/删除后旧行对象可能已不在表里） */
async function onRowCommand(row, command) {
  const current = items.value.find(item => item.id === row?.id)
  if (!current) return
  if (command === 'open') openSingle(current.id)
  else if (command === 'copy') copyItem(current.id)
  else if (command === 'up') moveItem(templateId.value, current.id, -1)
  else if (command === 'down') moveItem(templateId.value, current.id, 1)
  else if (command === 'html') await onExportRow(current)
  else if (command === 'md') await onExportRowMd(current)
  else if (command === 'delete') deleteItem(current.id)
}
</script>

<template>
  <div ref="root" class="batch" @paste="onPaste">
    <header class="batch-header">
      <div class="batch-context">
        <h1 :id="titleId" class="batch-title">批量计算</h1>
        <!-- App 注入模板标签与选择器（模板列表只有 App 知道） -->
        <slot name="template" />
      </div>
      <div class="batch-tools">
        <el-button type="primary" plain :disabled="!writable" @click="addItem(templateId)">＋ 加一行</el-button>
        <el-button :loading="runningAny" @click="runAll(templateId)">全部重算</el-button>
        <el-button :disabled="!writable" @click="openUni">统一设置</el-button>
        <el-popover v-model:visible="colVisible" trigger="click"
                    width="min(260px, calc(100vw - 32px))">
          <template #reference>
            <el-button :disabled="!writable">列显隐</el-button>
          </template>
          <div v-for="p in store.schema?.params || []" :key="p.name" class="col-row">
            <el-checkbox
              :model-value="!hiddenCols(templateId).includes(p.name)" :disabled="readOnly"
              @change="v => toggleCol(templateId, p.name, v)">
              {{ p.label || p.name }}<span v-if="p.unit" class="unit">（{{ p.unit }}）</span>
            </el-checkbox>
          </div>
        </el-popover>
      </div>
    </header>

    <!-- 没有计算项时让空状态说话，不摆一行「共 0 行」 -->
    <div v-if="items.length" class="batch-strip">
      <span class="stat">共 <b>{{ summary.total }}</b> 行</span>
      <span v-if="summary.done" class="stat">已算 <b>{{ summary.done }}</b></span>
      <span v-if="summary.bad" class="stat bad-count">{{ summary.bad }} 行不满足</span>
      <span v-if="summary.failed" class="stat bad-count">{{ summary.failed }} 行出错</span>
      <span v-if="runningCount" class="stat">计算中 <b>{{ runningCount }}</b></span>
      <span v-if="summary.waiting" class="stat">待算 <b>{{ summary.waiting }}</b></span>
      <span v-if="writable" class="hint">
        支持从 Excel 直接 Ctrl+V 粘贴（从光标所在参数格起按可见列向右对齐，行数不够自动补行）
      </span>
    </div>

    <!-- 真正的空状态：没有模板 / 模板参数未就绪 / 这个模板还没有计算项 -->
    <div v-if="!templateId" class="batch-empty" role="status">
      <strong>还没有选择模板</strong>
      <span>在上方选择模板后，即可按行录入参数、批量计算。</span>
    </div>

    <div v-else-if="!schemaReady" class="batch-empty" role="status">
      <strong>正在加载模板参数</strong>
      <span>模板声明可用后，批量表格会自动出现。</span>
    </div>

    <div v-else-if="!items.length" class="batch-empty" role="status">
      <strong>这个模板还没有计算项</strong>
      <span>一行是一个构件，加一行填参数即自动计算。</span>
      <el-button :disabled="!writable" @click="addItem(templateId)">＋ 加一行</el-button>
    </div>

    <!-- 焦点落在表内的滚动包裹层（:scrollbar-tabindex），这里只做命名区域 -->
    <div v-else class="table-scroll" role="region" :aria-labelledby="titleId"
         :aria-busy="runningAny ? 'true' : undefined">
      <el-table :data="items" row-key="id" size="small" border height="100%"
                class="grid" :scrollbar-tabindex="0">
        <!-- 名称：可改名；右侧图标打开单项（键盘可达，菜单里也有同名动作） -->
        <el-table-column label="名称" :width="nameWidth" fixed="left" class-name="name-cell">
          <template #default="{ row }">
            <div class="name-box">
              <el-input v-model="row.name" size="small" class="name-input"
                        :readonly="readOnly" :title="row.name"
                        aria-label="计算项名称" @change="changeItem(row.id)" />
              <el-button size="small" text class="name-open"
                         :aria-label="`打开单项：${row.name}`" :title="`打开单项：${row.name}`"
                         @click="openSingle(row.id)">↗</el-button>
            </div>
          </template>
        </el-table-column>

        <!-- 结论：与当前参数对应的计算状态；出错时可聚焦读原因 -->
        <el-table-column label="结论" width="96" :fixed="verdictFixed" class-name="verdict-cell">
          <template #default="{ row }">
            <el-tooltip v-if="failedOf(row.id)" placement="top" :show-after="120"
                        :trigger="['hover', 'focus']">
              <template #content>
                <pre class="tip-pre">{{ errorText(row.id) }}</pre>
              </template>
              <el-tag size="small" :type="statusOf(row.id).type" class="verdict-tag" tabindex="0">
                {{ statusOf(row.id).label }}
              </el-tag>
            </el-tooltip>
            <el-tag v-else size="small" :type="statusOf(row.id).type">
              {{ statusOf(row.id).label }}
            </el-tag>
          </template>
        </el-table-column>

        <!-- 最大比值：贴近开头；旧结果与计算中不出数字 -->
        <el-table-column label="最大比值" width="104" align="right" class-name="ratio-cell">
          <template #default="{ row }">
            <span v-if="runningOf(row.id)" class="ratio-pending" aria-label="计算中">…</span>
            <b v-else-if="ratioOf(row.id) != null" class="ratio-val" :class="passedOf(row.id) ? 'ok' : 'over'">
              {{ ratioOf(row.id) }}
            </b>
            <span v-else class="ratio-empty">—</span>
          </template>
        </el-table-column>

        <!-- 参数列挂 batch-param-cell：Excel 粘贴靠它认出「哪些格子是参数」
             （结论/最大比值列在它之前，不能按下标推列号；常量与脚本共用一处） -->
        <el-table-column v-for="p in cols" :key="p.name" :min-width="colMinW(p)"
                         :class-name="PARAM_CELL">
          <template #header>
            {{ p.label || p.name }}<span v-if="p.unit" class="unit">{{ p.unit }}</span>
          </template>
          <template #default="{ row }">
            <el-button v-if="p.type === 'table'" size="small" text
                       :aria-label="`${row.name} · ${p.label || p.name} · ${tableSummary(p, row.params[p.name])}`"
                       @click="openTable(row, p)">
              {{ tableSummary(p, row.params[p.name]) }}
            </el-button>
            <span v-else-if="cellType(p) === 'derived'" class="derived-cell">
              <span class="derived-val">{{ derivedText(row, p) }}</span>
              <span class="derived-tag"
                    :class="{ warn: derivedFailed(row, p) }"
                    :title="derivedFailed(row, p) ? '自动取值失败，本次计算用了默认值' : '由前面的选择自动带出'">
                {{ derivedFailed(row, p) ? '默认值' : '自动' }}
              </span>
            </span>
            <span v-else-if="readOnly" class="metric-cell">{{ paramText(row.params[p.name]) }}</span>
            <el-select v-else-if="cellType(p) === 'select'" v-model="row.params[p.name]"
                       size="small" @change="changeItem(row.id)">
              <el-option v-for="c in p.choices" :key="c" :value="c" :label="c" />
            </el-select>
            <el-input-number v-else-if="cellType(p) === 'number'" v-model="row.params[p.name]"
                             size="small" :controls="false" class="num"
                             @change="changeItem(row.id)" />
            <el-switch v-else-if="cellType(p) === 'switch'" v-model="row.params[p.name]"
                       size="small" @change="changeItem(row.id)" />
            <el-input v-else v-model="row.params[p.name]" size="small"
                      @change="changeItem(row.id)" />
          </template>
        </el-table-column>

        <el-table-column v-for="k in metricKeys" :key="k" :min-width="metricMinW(k)"
                         class-name="metric-column">
          <template #header>{{ k }}</template>
          <template #default="{ row }">
            <span class="metric-cell">{{ store.results[row.id]?.metrics?.[k] ?? '' }}</span>
          </template>
        </el-table-column>

        <!-- 操作：只剩一个 ⋯，点开后是全部行操作（含打开单项） -->
        <el-table-column label="操作" width="64" fixed="right" align="center" class-name="ops-cell">
          <template #default="{ row }">
            <el-dropdown trigger="click" placement="bottom-end"
                         @command="command => onRowCommand(row, command)">
              <!-- EP 用 role=button 的容器包住触发元素并转发属性；用真 button 才能
                   Enter/Space 打开，可读名称由 aria-label 给出（⋯ 只是图形） -->
              <el-button size="small" class="menu-button" :aria-label="`${row.name} 的行操作`"
                         :title="`${row.name} 的行操作`">⋯</el-button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="open">打开单项</el-dropdown-item>
                  <el-dropdown-item command="copy" :disabled="readOnly">复制</el-dropdown-item>
                  <el-dropdown-item command="up" :disabled="readOnly || !canMove(row, -1)">上移</el-dropdown-item>
                  <el-dropdown-item command="down" :disabled="readOnly || !canMove(row, 1)">下移</el-dropdown-item>
                  <el-dropdown-item command="html" divided>导出 HTML</el-dropdown-item>
                  <el-dropdown-item command="md">导出 Markdown</el-dropdown-item>
                  <el-dropdown-item command="delete" divided :disabled="readOnly">删除</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <Teleport to="body">
      <dialog ref="tableDialog" class="table-dialog" aria-labelledby="batch-table-heading"
              @close="tableTarget = null" @cancel="closeTableOnEscape">
        <template v-if="tableTarget">
          <h1 id="batch-table-heading">{{ tableTarget.row.name }} · {{ tableTarget.field.label || tableTarget.field.name }}</h1>
          <TableEditor :field="tableTarget.field" :value="tableTarget.row.params[tableTarget.field.name]"
                       :template-id="tableTarget.row.template_id" :template-hash="tableTarget.hash"
                       :readonly="readOnly" :issues="tableIssues(tableTarget.row, tableTarget.field)"
                       @apply="applyRowTable" @cancel="closeTable" />
          <div class="table-dialog-footer">
            <el-button autofocus :disabled="!!store.tableDrafts.size" @click="closeTable">关闭</el-button>
          </div>
        </template>
      </dialog>
    </Teleport>

    <el-dialog v-model="uniVisible" :title="uniField ? `统一设置 · ${uniField.label || uniField.name}` : '统一设置（应用到全部行）'"
               :width="uniField ? 'min(880px, calc(100% - 32px))' : 'min(480px, calc(100% - 32px))'" :close-on-click-modal="false"
               :close-on-press-escape="!store.tableDrafts.size" :show-close="!store.tableDrafts.size">
      <template v-if="uniField">
        <TableEditor :key="uniField.name" :field="uniField" :value="uniTables[uniField.name]"
                     :template-id="templateId" :template-hash="store.schema.hash" :readonly="readOnly"
                     @apply="stageTable" @cancel="uniField = null" />
        <div class="table-dialog-footer">
          <el-button :disabled="!!store.tableDrafts.size" @click="uniField = null">返回统一设置</el-button>
        </div>
      </template>
      <template v-else>
        <div v-if="mixedNames.length" class="uni-hint">
          标 <span class="mixed-mark">＊</span> 的参数各行取值不同：留空则保持各行原值，填入/选择后应用即统一该列。
        </div>
        <div v-for="p in usableParams" :key="p.name" class="field">
          <div class="field-label">
            {{ p.label || p.name }}<span v-if="isMixed(p)" class="mixed-mark">＊</span><span v-if="p.unit" class="unit">（{{ p.unit }}）</span>
          </div>
          <el-select v-if="cellType(p) === 'select'" v-model="uni[p.name]">
            <el-option v-if="isMixed(p)" value="" label="（各行不同，保持不变）" />
            <el-option v-for="c in p.choices" :key="c" :value="c" :label="c" />
          </el-select>
          <el-input-number v-else-if="cellType(p) === 'number'" v-model="uni[p.name]"
                           :controls="false" class="num"
                           :placeholder="isMixed(p) ? '各行不同，留空保持原值' : ''" />
          <el-select v-else-if="cellType(p) === 'switch' && isMixed(p)" v-model="uni[p.name]">
            <el-option value="" label="（各行不同，保持不变）" />
            <el-option :value="true" label="开" />
            <el-option :value="false" label="关" />
          </el-select>
          <el-switch v-else-if="cellType(p) === 'switch'" v-model="uni[p.name]" />
          <el-input v-else v-model="uni[p.name]"
                    :placeholder="isMixed(p) ? '各行不同，留空保持原值' : ''" />
        </div>
        <div v-for="p in tableParams" :key="p.name" class="field">
          <div class="field-label">{{ p.label || p.name }}</div>
          <el-button size="small" :disabled="readOnly" @click="uniField = p">
            {{ Object.hasOwn(uniTables, p.name) ? `已设 ${tableSummary(p, uniTables[p.name])}` : '设置整表' }}
          </el-button>
          <el-button v-if="Object.hasOwn(uniTables, p.name)" size="small" text @click="delete uniTables[p.name]">取消替换</el-button>
        </div>
        <p v-if="hasTableReplacement" class="uni-hint" role="status">将替换 {{ items.length }} 个计算项的所选表格。</p>
      </template>
      <template v-if="!uniField" #footer>
        <el-button @click="uniVisible = false">取消</el-button>
        <el-button type="primary" :disabled="readOnly" @click="applyUni">应用到全部</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
/* ══════════ 骨架：顶栏 → 统计条 → 表格（占满余下高度，表内滚动）══════════ */
.batch {
  /* flex 列：统计条或表格任一缺失时，剩下的那个仍然撑满余下高度 */
  display: flex;
  flex-direction: column;
  block-size: 100%;
  min-inline-size: 0;
  min-block-size: 0;
  background: var(--cb-surface);
}
.batch-header {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 20px;
  min-block-size: var(--cb-panel-header, 68px);
  padding: 12px 20px 8px;
}
.batch-context {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
  min-inline-size: 0;
}
.batch-title { margin: 0; white-space: nowrap; font: 650 18px/1.3 var(--cb-font-display); }
.batch-tools { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.batch-tools .el-button + .el-button { margin-inline-start: 0; }

.batch-strip {
  flex: none;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 16px;
  padding: 0 20px 12px;
  color: var(--cb-text-2);
  font-size: 13px;
}
.batch-strip .stat { white-space: nowrap; }
.batch-strip .stat b { color: var(--cb-text); font-family: var(--cb-font-num); font-variant-numeric: tabular-nums; }
.batch-strip .bad-count { color: var(--cb-bad); font-weight: 650; }
.batch-strip .hint { color: var(--cb-text-3); font-size: 12px; }

/* 空状态：没有模板 / 模板参数未就绪 / 还没有计算项 */
.batch-empty {
  flex: 1 1 auto;
  display: grid;
  place-content: center;
  justify-items: center;
  gap: 8px;
  margin: 0 16px 16px;
  padding: 40px 20px;
  border: 1px dashed var(--cb-border);
  border-radius: var(--cb-r-ctl);
  color: var(--cb-text-2);
  font-size: 13px;
  text-align: center;
}
.batch-empty strong { color: var(--cb-text); font: 650 15px/1.4 var(--cb-font-display); }

/* ══════════ 表格容器：可聚焦的具名区域 ══════════ */
.table-scroll {
  flex: 1 1 auto;
  min-inline-size: 0;
  min-block-size: 0;
  margin: 0 16px 16px;
  overflow: hidden;
  border: 1px solid var(--cb-border);
  border-radius: var(--cb-r-ctl);
  background: var(--cb-surface-solid);
}
.grid :deep(.el-table__body-wrapper .el-scrollbar__wrap:focus-visible) { outline: 2px solid var(--cb-accent); outline-offset: -2px; }
.grid { block-size: 100%; }

/* 单元格/表头单行显示，不换行（配合 min-width 拖动下限） */
.grid :deep(.el-table__cell .cell) { white-space: nowrap; }
/* 列多时横向、行多时纵向滚动条都常显（el-scrollbar 默认 hover 才出现，容易被认为不能滚） */
.grid :deep(.el-scrollbar__bar.is-horizontal) { display: block !important; opacity: 1; height: 10px; }
.grid :deep(.el-scrollbar__bar.is-vertical) { display: block !important; opacity: 1; width: 10px; }
.grid :deep(.el-input__inner), .grid :deep(.el-input-number__decreasing),
.grid :deep(.el-input-number__increasing) { text-align: left; }

/* ══════════ 名称格：输入框 + 打开单项 ══════════ */
.name-box { display: flex; align-items: center; gap: 2px; min-inline-size: 0; }
.name-input { flex: 1; min-inline-size: 0; }
.name-input :deep(.el-input__inner) { text-overflow: ellipsis; }
.name-open { flex: none; padding-inline: 4px; color: var(--cb-accent); font-size: 13px; }

/* ══════════ 结论 / 最大比值 ══════════ */
.verdict-tag { cursor: default; }
.verdict-tag:focus-visible { outline: 2px solid var(--cb-accent); outline-offset: 2px; }
.ratio-pending, .ratio-empty { color: var(--cb-text-3); }
.ratio-val { font-family: var(--cb-font-num); font-variant-numeric: tabular-nums; }
.ok { color: var(--cb-ok); }
.over { color: var(--cb-bad); }

/* ══════════ 行操作：一个瘦 ⋯ 按钮（点开是全部行操作）══════════ */
.ops-cell .cell { padding-inline: 0; }
.menu-button {
  min-inline-size: 30px;
  padding: 2px 6px;
  color: var(--cb-text-2);
  font-size: 15px;
  line-height: 1;
}

/* 结果指标列：纯文本，随全局单行规则即可，稍微收紧字号 */
.metric-cell { font-size: 13px; }
.num { width: 100%; }
.unit { color: var(--cb-text-3); font-size: 11px; margin-left: 4px; font-weight: 400; }
.col-row { margin-bottom: 4px; }
/* 派生只读列（自动带出的值）：纯读数，不给输入框 */
.derived-cell { display: inline-flex; align-items: center; gap: 6px; }
.derived-val {
  font-family: var(--cb-font-num); font-variant-numeric: tabular-nums;
  font-size: 13px; color: var(--cb-text);
}
.derived-tag {
  font-size: 11px; line-height: 16px; padding: 0 5px; flex: none;
  border-radius: var(--cb-r-pill); color: var(--cb-text-3);
  background: var(--cb-hover);
}
.derived-tag.warn { color: var(--cb-warn); background: var(--cb-accent-soft); }
.tip-pre {
  max-block-size: 220px; max-inline-size: 380px; overflow: auto; margin: 0;
  font-size: 11px; line-height: 1.5; white-space: pre-wrap;
}

/* ══════════ 表格参数对话框 ══════════ */
.table-dialog {
  --table-dialog-top: 15vh;
  width: min(880px, calc(100% - 32px)); max-height: calc(100% - var(--table-dialog-top) - 16px);
  margin-block: var(--table-dialog-top) auto;
  box-sizing: border-box; padding: 24px; overflow: auto; scrollbar-gutter: stable; overscroll-behavior: contain;
  color: var(--cb-text); background: var(--cb-l2-bg);
  backdrop-filter: blur(var(--cb-l2-blur)) saturate(var(--cb-l2-sat));
  border: 1px solid var(--cb-border); border-radius: var(--cb-r-card); corner-shape: squircle;
  box-shadow: var(--cb-sh-near), var(--cb-sh-far);
}
.table-dialog::backdrop { overflow: hidden; overscroll-behavior: contain; background: var(--cb-overlay, var(--cb-border-strong)); }
.table-dialog h1 { margin: 0 0 12px; font: 650 16px var(--cb-font-display); }
.table-dialog-footer { display: flex; justify-content: flex-end; margin-top: 12px; }

/* ══════════ 统一设置 ══════════ */
.uni-hint {
  font-size: 12px; color: var(--cb-text-2); line-height: 1.6;
  margin-bottom: 12px; padding: 8px 10px;
  background: var(--cb-hover); border: 1px solid var(--cb-border);
  border-radius: var(--cb-r-ctl); corner-shape: squircle;
}
.mixed-mark { color: var(--cb-warn); font-weight: 600; }

/* ══════════ 容器变窄：留白收紧（结论列的解固定由脚本按同一 640px 断点处理）══════════ */
@container workbench (width < 860px) {
  .batch-header { padding-inline: 12px; }
  .batch-strip { padding-inline: 12px; }
  .table-scroll { margin-inline: 8px; }
}
@container workbench (width < 640px) {
  .batch-header { gap: 8px 12px; padding-block: 10px 6px; }
  .batch-title { font-size: 16px; }
  .batch-strip { font-size: 12px; gap: 4px 12px; }
  .batch-strip .hint { display: none; }
}
@media (prefers-reduced-motion: reduce) {
  .batch * { transition: none; }
}
</style>
