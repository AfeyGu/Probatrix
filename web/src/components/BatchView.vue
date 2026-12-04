<script setup>
/** 批量视图：一行一个构件；列显隐、统一设置、Excel 粘贴、行内比值/结论。 */
import { computed, nextTick, ref } from 'vue'
import { ElMessage } from 'element-plus'
import TableEditor from './TableEditor.vue'
import { tableSummary } from '../tableInput'
import { store, itemsOf, visibleParams, hiddenCols, toggleCol, changeItem,
         runAll, addItem, copyItem, deleteItem, moveItem, applyToAll,
         exportItemHtml, exportItemMd, projectReadOnly, paramText, applyTable } from '../store'

const templateId = computed(() => store.currentTemplateId)
const items = computed(() => itemsOf(templateId.value))
const cols = computed(() => visibleParams(templateId.value))
const readOnly = computed(projectReadOnly)

const runningAny = computed(() => items.value.some(i => store.runningIds.has(i.id)))
const summary = computed(() => {
  const rs = items.value.map(i => store.results[i.id]).filter(r => r?.ok)
  const bad = rs.filter(r => r.all_ok === false).length
  return { total: items.value.length, done: rs.length, bad }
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
/** 焦点所在的表格位置：行下标（items）与可见参数列下标。
 *  表格首列是固定的「名称」列、参数列之后是「操作」列——只有焦点落在参数列
 *  上才返回位置；名称框、操作列、表头、表格外一律返回 null（放行原生粘贴，
 *  否则按第 0 行第 0 列回退会把粘贴文本误写进第一行的参数）。 */
function pasteOrigin(e) {
  const node = e.target instanceof Element ? e.target : document.activeElement
  const td = node?.closest?.('.el-table__body td')
  const tr = node?.closest?.('.el-table__body tr')
  if (!td || !tr) return null
  const rowIndex = tr.parentElement
    ? Array.prototype.indexOf.call(tr.parentElement.children, tr) : -1
  if (rowIndex < 0 || rowIndex >= items.value.length) return null
  if (td.cellIndex <= 0 || td.cellIndex > cols.value.length) return null
  return { row: rowIndex, col: td.cellIndex - 1 }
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
  if (readOnly.value) return
  const text = e.clipboardData?.getData('text/plain')
  if (!text) return
  const start = pasteOrigin(e)
  if (!start) return          // 焦点不在参数格（名称框/操作列/表格外）：放行原生粘贴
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

function ratioText(r) {
  if (!r?.ok) return null
  return r.max_ratio == null ? null : r.max_ratio.toFixed(2)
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
</script>

<template>
  <div class="batch glass-panel" @paste="onPaste">
    <div class="toolbar">
      <el-button type="primary" plain :disabled="readOnly" @click="addItem(templateId)">＋ 加一行</el-button>
      <el-button :loading="runningAny" @click="runAll(templateId)">全部重算</el-button>
      <el-button :disabled="readOnly" @click="openUni">统一设置</el-button>
      <el-popover v-model:visible="colVisible" width="260" trigger="click">
        <template #reference>
          <el-button :disabled="readOnly">列显隐</el-button>
        </template>
        <div v-for="p in store.schema?.params || []" :key="p.name" class="col-row">
          <el-checkbox
            :model-value="!hiddenCols(templateId).includes(p.name)" :disabled="readOnly"
            @change="v => toggleCol(templateId, p.name, v)">
            {{ p.label || p.name }}<span v-if="p.unit" class="unit">（{{ p.unit }}）</span>
          </el-checkbox>
        </div>
      </el-popover>
      <span class="summary">
        共 {{ summary.total }} 行
        <template v-if="summary.done">，已算 {{ summary.done }}</template>
        <template v-if="summary.bad">，<b class="bad">{{ summary.bad }} 行不满足</b></template>
      </span>
      <span v-if="!readOnly" class="hint">支持从 Excel 直接 Ctrl+V 粘贴（从光标所在格起按可见列向右对齐，行数不够自动补行）</span>
    </div>

    <el-table :data="items" row-key="id" size="small" border
              class="grid">
      <el-table-column label="名称" width="150" fixed="left">
        <template #default="{ row }">
          <el-input v-model="row.name" size="small" aria-label="计算项名称"
                    :readonly="readOnly" @change="changeItem(row.id)" />
        </template>
      </el-table-column>

      <el-table-column v-for="p in cols" :key="p.name" :min-width="colMinW(p)">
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

      <el-table-column label="比值" width="90">
        <template #default="{ row }">
          <span v-if="store.runningIds.has(row.id)">…</span>
          <b v-else-if="ratioText(store.results[row.id]) != null"
             :class="store.results[row.id].all_ok ? 'ok' : 'over'">
            {{ ratioText(store.results[row.id]) }}
          </b>
        </template>
      </el-table-column>

      <el-table-column label="结论" width="90">
        <template #default="{ row }">
          <el-tag v-if="store.tableReviews.has(row.id)" size="small" type="warning">待复核</el-tag>
          <el-tag v-else-if="tableParams.length && !store.results[row.id]" size="small" type="info">
            {{ store.runningIds.has(row.id) ? '计算中' : '待重算' }}
          </el-tag>
          <el-tag v-else-if="store.results[row.id]?.ok" size="small"
                  :type="store.results[row.id].all_ok === false ? 'danger'
                    : store.results[row.id].all_ok === true ? 'success' : 'info'">
            {{ store.results[row.id].all_ok === false ? '不满足'
              : store.results[row.id].all_ok === true ? '满足' : '无验算' }}
          </el-tag>
          <el-tooltip v-else-if="store.results[row.id]" placement="top">
            <template #content>
              <pre class="tip-pre">{{ store.results[row.id].error_title }}&#10;{{ store.results[row.id].error }}</pre>
            </template>
            <el-tag size="small" type="warning">出错</el-tag>
          </el-tooltip>
        </template>
      </el-table-column>

      <el-table-column v-for="k in metricKeys" :key="k" :min-width="metricMinW(k)">
        <template #header>{{ k }}</template>
        <template #default="{ row }">
          <span class="metric-cell">{{ store.results[row.id]?.metrics?.[k] ?? '' }}</span>
        </template>
      </el-table-column>

      <el-table-column label="操作" width="208" fixed="right">
        <template #default="{ row }">
          <el-button size="small" text type="primary" title="上移"
                     :disabled="readOnly || !canMove(row, -1)"
                     @click="moveItem(templateId, row.id, -1)">↑</el-button>
          <el-button size="small" text type="primary" title="下移"
                     :disabled="readOnly || !canMove(row, 1)"
                     @click="moveItem(templateId, row.id, 1)">↓</el-button>
          <el-button size="small" text type="primary" :disabled="readOnly" @click="copyItem(row.id)">复制</el-button>
          <el-button size="small" text type="primary" title="导出 HTML" @click="onExportRow(row)">导出</el-button>
          <el-button size="small" text type="primary" title="导出 Markdown" @click="onExportRowMd(row)">MD</el-button>
          <el-button size="small" text type="danger" :disabled="readOnly" @click="deleteItem(row.id)">删</el-button>
        </template>
      </el-table-column>
    </el-table>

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
               :width="uniField ? 'min(880px, calc(100% - 32px))' : '480px'" :close-on-click-modal="false"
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
.table-dialog {
  --table-dialog-top: 15vh;
  width: min(880px, calc(100% - 32px)); max-height: calc(100% - var(--table-dialog-top) - 16px);
  margin-block: var(--table-dialog-top) auto;
  box-sizing: border-box; padding: 24px; overflow: auto; scrollbar-gutter: stable; overscroll-behavior: contain;
  color: var(--cb-text); background: var(--cb-l2-bg);
  backdrop-filter: blur(var(--cb-l2-blur)) saturate(var(--cb-l2-sat));
  border: 1px solid var(--cb-glass-hi); border-radius: var(--cb-r-card); corner-shape: squircle;
  box-shadow: inset 0 1px var(--cb-glass-hi), inset 0 -1px var(--cb-glass-lo), var(--cb-sh-near), var(--cb-sh-far);
}
.table-dialog::backdrop { overflow: hidden; overscroll-behavior: contain; background: var(--cb-border-strong); }
.table-dialog h1 { margin: 0 0 12px; font: 600 16px var(--cb-font-display); }
.table-dialog-footer { display: flex; justify-content: flex-end; margin-top: 12px; }
.batch {
  height: 100%; display: flex; flex-direction: column;
  padding: 12px 14px;
}
.toolbar { display: flex; gap: 8px; align-items: center; margin-bottom: 10px; flex-wrap: wrap; }
.summary { color: var(--cb-text-2); font-size: 13px; }
.bad { color: var(--cb-bad); }
.hint { color: var(--cb-text-3); font-size: 12px; }
.unit { color: var(--cb-text-3); font-size: 11px; margin-left: 4px; font-weight: 400; }
.grid { flex: 1; }
/* 表格嵌在卡内：入口圆角小一档（8px），不贴卡边 */
.grid { border-radius: var(--cb-r-ctl); corner-shape: squircle; }
.grid :deep(.el-table__inner-wrapper::before) { border-radius: var(--cb-r-ctl); }
/* 单元格/表头单行显示，不换行（配合 min-width 拖动下限） */
.grid :deep(.el-table__cell .cell) { white-space: nowrap; }
/* 操作列按钮收紧，保证完整显示 */
.grid :deep(td:last-child .el-button) { padding: 5px 6px; }
.grid :deep(td:last-child .el-button + .el-button) { margin-left: 4px; }
/* 列多时横向滚动条常显（el-scrollbar 默认 hover 才出现，容易被认为不能滚） */
.grid :deep(.el-scrollbar__bar.is-horizontal) { display: block !important; opacity: 1; height: 10px; }
.grid :deep(.el-input__inner), .grid :deep(.el-input-number__decreasing),
.grid :deep(.el-input-number__increasing) { text-align: left; }
/* 结果指标列：纯文本，随全局单行规则即可，稍微收紧字号 */
.metric-cell { font-size: 13px; }
.num { width: 100%; }
.ok { color: var(--cb-ok); }
.over { color: var(--cb-bad); }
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
  background: rgba(15, 34, 64, .06);
}
.derived-tag.warn { color: var(--cb-warn); background: rgba(154, 103, 0, .10); }
.tip-pre { max-height: 220px; overflow: auto; font-size: 11px; }
.uni-hint { font-size: 12px; color: var(--cb-text-3); line-height: 1.6;
            margin-bottom: 12px; padding: 8px 10px;
            background: rgba(255, 255, 255, .55); border: 1px solid var(--cb-border);
            border-radius: var(--cb-r-ctl); corner-shape: squircle; }
.mixed-mark { color: var(--cb-warn); font-weight: 600; }
</style>
