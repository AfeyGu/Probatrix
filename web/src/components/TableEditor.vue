<script setup>
import { computed, nextTick, onBeforeUnmount, ref, useId, watch } from 'vue'
import { api } from '../api'
import { store } from '../store'
import { cloneTable, columnLabel, emptyRow, looksLikeHeader, planPaste, prepareRows, readClipboardTable } from '../tableInput'

const props = defineProps({
  field: { type: Object, required: true },
  value: { default: undefined },
  templateId: { type: String, required: true },
  templateHash: { type: String, required: true },
  readonly: Boolean,
  issues: { type: Array, default: () => [] },
})
const emit = defineEmits(['apply', 'cancel'])
const instructionsId = useId()
const scroll = ref(null)
const rows = ref([])
const original = ref()
const invalidSource = ref(false)
const changed = ref(false)
const validating = ref(false)
const canApply = computed(() => changed.value || (props.value === undefined && props.field.min_rows === 0))
const issues = ref([])
const active = ref([0, 0])
const editing = ref(false)
const cellBeforeEdit = ref()
const changedBeforeEdit = ref(false)
const paste = ref(null)
const draftKey = Symbol()
const hasDraft = computed(() => changed.value || paste.value !== null || validating.value)
const columns = computed(() => props.field.columns)
const emptyState = computed(() => props.value === undefined && props.field.required ? '待录入' : '暂无数据')
const blocked = computed(() => props.readonly || validating.value)
const canAdd = computed(() => props.field.max_rows == null || rows.value.length < props.field.max_rows)
const canDelete = computed(() => rows.value.length > props.field.min_rows)
const oldColumns = computed(() => {
  const known = new Set(columns.value.map(c => c.name))
  return [...new Set(rows.value.flatMap(row => Object.keys(row).filter(name => !known.has(name))))]
})
const displayedIssues = computed(() => changed.value || issues.value.length ? issues.value : props.issues)

function load(value) {
  original.value = cloneTable(value)
  invalidSource.value = value !== undefined && (!Array.isArray(value)
    || value.some(row => row == null || typeof row !== 'object' || Array.isArray(row)))
  const defaults = emptyRow(columns.value)
  rows.value = invalidSource.value ? [] : cloneTable(value ?? []).map(row => ({ ...defaults, ...row }))
  changed.value = false
  issues.value = []
  active.value = [0, 0]
  editing.value = false
  paste.value = null
}
watch(() => props.value, load, { immediate: true })
watch(hasDraft, dirty => {
  if (dirty) store.tableDrafts.add(draftKey)
  else store.tableDrafts.delete(draftKey)
}, { flush: 'sync' })
onBeforeUnmount(() => store.tableDrafts.delete(draftKey))

function markChanged() {
  changed.value = true
  issues.value = []
}

function replaceSource() {
  invalidSource.value = false
  markChanged()
}

function discardOldColumns() {
  for (const row of rows.value) for (const key of oldColumns.value) delete row[key]
  markChanged()
}

function isActive(row, col) { return active.value[0] === row && active.value[1] === col }
function cellIssue(row, name) { return displayedIssues.value.find(e => e.path[0] === row && e.path[1] === name) }

function issueText(issue) {
  const [index, key] = issue.path
  if (typeof index !== 'number') return issue.message
  const column = columns.value.find(c => c.name === key)
  return `第 ${index + 1} 行${key ? ` · ${column ? columnLabel(column) : key}` : ''}：${issue.message}`
}

async function focusCell(row, col, input = false) {
  active.value = [row, col]
  await nextTick()
  const cell = scroll.value?.querySelector(`[data-coordinate="${row},${col}"]`)
  const target = input ? cell?.querySelector('input, select') : cell
  if (target) {
    target.focus({ preventScroll: true })
    target.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  } else scroll.value?.focus()
}

function insertRow(before = false) {
  if (blocked.value || !canAdd.value) return
  const index = before ? active.value[0] : rows.value.length
  editing.value = false
  rows.value.splice(index, 0, emptyRow(columns.value))
  markChanged()
  focusCell(index, 0)
}

function removeRow() {
  if (blocked.value || !canDelete.value) return
  const [row, col] = active.value
  editing.value = false
  rows.value.splice(row, 1)
  markChanged()
  focusCell(Math.max(0, Math.min(row, rows.value.length - 1)), col)
}

function moveRow(offset) {
  const [row, col] = active.value
  const destination = row + offset
  if (blocked.value || destination < 0 || destination >= rows.value.length) return
  editing.value = false
  const [moved] = rows.value.splice(row, 1)
  rows.value.splice(destination, 0, moved)
  markChanged()
  focusCell(destination, col)
}

function formatCell(value, column) {
  if (value == null || value === '') return '—'
  return column.type === 'bool' && typeof value === 'boolean' ? (value ? '是' : '否') : String(value)
}

function beginEdit(row, col, typed) {
  if (blocked.value) return
  cellBeforeEdit.value = rows.value[row][columns.value[col].name]
  changedBeforeEdit.value = changed.value
  editing.value = true
  if (typed !== undefined) {
    rows.value[row][columns.value[col].name] = typed
    markChanged()
  }
  focusCell(row, col, true)
}

function endEdit(row, col, cancel = false) {
  if (!editing.value || !isActive(row, col)) return
  if (cancel) {
    const key = columns.value[col].name
    if (cellBeforeEdit.value === undefined) delete rows.value[row][key]
    else rows.value[row][key] = cellBeforeEdit.value
    changed.value = changedBeforeEdit.value
  }
  editing.value = false
  focusCell(row, col)
}

const steps = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }
function onCellKey(event, row, col) {
  if (event.target !== event.currentTarget || event.defaultPrevented || event.isComposing
      || event.altKey || event.metaKey) return
  if (event.key === 'Home' || event.key === 'End') {
    const first = event.key === 'Home'
    const targetRow = event.ctrlKey ? (first ? 0 : rows.value.length - 1) : row
    event.preventDefault()
    focusCell(targetRow, first ? 0 : columns.value.length - 1)
    return
  }
  if (event.ctrlKey) return
  if (Object.hasOwn(steps, event.key)) {
    const [vertical, horizontal] = steps[event.key]
    const nextRow = row + vertical
    const nextCol = col + horizontal
    if (rows.value[nextRow] && columns.value[nextCol]) {
      event.preventDefault()
      focusCell(nextRow, nextCol)
    }
  } else if (!blocked.value && ['Enter', 'F2'].includes(event.key)) {
    event.preventDefault()
    beginEdit(row, col)
  } else if (!blocked.value && ['Backspace', 'Delete'].includes(event.key)) {
    event.preventDefault()
    rows.value[row][columns.value[col].name] = ''
    markChanged()
  } else if (!blocked.value && event.key.length === 1 && !columns.value[col].choices && columns.value[col].type !== 'bool') {
    event.preventDefault()
    beginEdit(row, col, event.key)
  }
}

function onInputKey(event, row, col) {
  if (event.isComposing) return
  if (event.key === 'Enter' && event.target.tagName === 'INPUT') {
    event.preventDefault()
    endEdit(row, col)
  } else if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    endEdit(row, col, true)
  }
}

function onPaste(event) {
  if (blocked.value || invalidSource.value) return
  const text = event.clipboardData?.getData('text/plain')
  if (!text || (editing.value && !/[\t\r\n]/.test(text))) return
  event.preventDefault()
  try {
    const cells = readClipboardTable(text)
    const [row, col] = rows.value.length ? active.value : [0, 0]
    paste.value = { cells, row, col, withHeader: looksLikeHeader(cells[0], columns.value) }
    issues.value = []
  } catch (error) {
    issues.value = [{ path: [], message: error.message }]
  }
}

const pastePreview = computed(() => {
  if (!paste.value) return null
  const { cells, row, col, withHeader } = paste.value
  try { return planPaste(cells, props.field, rows.value.length, row, col, withHeader) }
  catch (error) { return { error: error.message } }
})

function finishPaste() {
  const plan = pastePreview.value
  if (!plan || plan.error || blocked.value) return
  const { row, col } = paste.value
  const next = cloneTable(rows.value)
  for (let i = 0; i < plan.append; i++) next.push(emptyRow(columns.value))
  plan.records.forEach((cells, index) => {
    cells.forEach((value, column) => { next[row + index][plan.targets[column].name] = value })
  })
  rows.value = next
  paste.value = null
  editing.value = false
  markChanged()
  focusCell(row, col)
}

async function apply() {
  if (blocked.value || paste.value || invalidSource.value) return
  const prepared = prepareRows(rows.value, columns.value)
  issues.value = prepared.errors
  if (issues.value.length) {
    const [row, key] = issues.value[0].path
    editing.value = false
    focusCell(row, columns.value.findIndex(c => c.name === key))
    return
  }
  validating.value = true
  try {
    const result = await api.validateTable(props.templateId, props.templateHash, props.field.name, prepared.value)
    if (props.readonly) return
    issues.value = result.errors
    if (issues.value.length) {
      editing.value = false
      const [row, key] = issues.value[0].path
      const col = columns.value.findIndex(c => c.name === key)
      if (Number.isInteger(row) && col >= 0) focusCell(row, col)
      return
    }
    emit('apply', result.value)
    load(result.value)
  } catch (error) {
    issues.value = [{ path: [], message: error.message }]
  } finally {
    validating.value = false
  }
}

function cancel() {
  load(original.value)
  emit('cancel')
}
</script>

<template>
  <div class="table-editor">
    <div v-if="invalidSource || oldColumns.length" class="table-recovery">
      <details>
        <summary>{{ invalidSource ? '查看原始数据' : `查看原始数据（旧列 ${oldColumns.join('、')}）` }}</summary>
        <pre>{{ JSON.stringify(original, null, 2) }}</pre>
      </details>
      <el-button v-if="!blocked && invalidSource" size="small" @click="replaceSource">重新录入</el-button>
      <el-button v-else-if="!blocked" type="danger" plain size="small" @click="discardOldColumns">移除旧列</el-button>
    </div>
    <template v-if="!invalidSource">
      <div v-if="!readonly" class="table-tools" role="group" aria-label="行操作">
        <el-button size="small" :disabled="blocked || !canAdd" @click="insertRow()">加一行</el-button>
        <el-button size="small" :disabled="blocked || !canAdd || !rows.length" @click="insertRow(true)">在上方插入</el-button>
        <el-button size="small" :disabled="blocked || active[0] === 0" @click="moveRow(-1)">上移</el-button>
        <el-button size="small" :disabled="blocked || active[0] >= rows.length - 1" @click="moveRow(1)">下移</el-button>
        <el-button size="small" type="danger" plain :disabled="blocked || !canDelete" @click="removeRow">删除行</el-button>
      </div>
      <p v-if="!readonly && rows.length" :id="instructionsId" class="table-instructions">
        双击或按 Enter 编辑，Ctrl+V 粘贴。
      </p>
      <div ref="scroll" class="table-scroll" :tabindex="rows.length ? -1 : 0"
           @paste.stop="onPaste">
        <table role="grid" :aria-label="field.label || field.name" :aria-readonly="readonly ? 'true' : undefined"
               :aria-describedby="!readonly && rows.length ? instructionsId : undefined">
          <thead>
            <tr>
              <th scope="col" class="row-index">行</th>
              <th v-for="column in columns" :key="column.name" scope="col" :title="column.description">
                {{ columnLabel(column) }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, rowIndex) in rows" :key="rowIndex">
              <th scope="row" class="row-index" :class="{ selected: !readonly && active[0] === rowIndex }">{{ rowIndex + 1 }}</th>
              <td v-for="(column, colIndex) in columns" :key="column.name"
                  :data-coordinate="`${rowIndex},${colIndex}`"
                  :tabindex="isActive(rowIndex, colIndex) && !editing ? 0 : -1"
                  :class="{ numeric: column.type === 'int' || column.type === 'float' }"
                  :aria-invalid="!!cellIssue(rowIndex, column.name) || undefined"
                  :title="cellIssue(rowIndex, column.name)?.message || formatCell(row[column.name], column)"
                  @focus="active = [rowIndex, colIndex]"
                  @keydown="onCellKey($event, rowIndex, colIndex)"
                  @dblclick="beginEdit(rowIndex, colIndex)">
                <template v-if="editing && isActive(rowIndex, colIndex) && !readonly">
                  <!-- 保留编辑前的文字占位，列宽和行高不受输入控件或草稿影响。 -->
                  <span class="cell-placeholder">{{ formatCell(cellBeforeEdit, column) }}</span>
                  <select v-if="column.choices || column.type === 'bool'" v-model="row[column.name]"
                          :aria-label="`第 ${rowIndex + 1} 行 ${columnLabel(column)}`"
                          @change="markChanged(); endEdit(rowIndex, colIndex)" @blur="editing = false"
                          @keydown="onInputKey($event, rowIndex, colIndex)">
                    <option value="">请选择</option>
                    <option v-for="choice in (column.choices ?? [true, false])" :key="String(choice)" :value="choice">
                      {{ formatCell(choice, column) }}
                    </option>
                  </select>
                  <input v-else v-model="row[column.name]" type="text"
                         :inputmode="column.type === 'int' || column.type === 'float' ? 'decimal' : undefined"
                         :aria-label="`第 ${rowIndex + 1} 行 ${columnLabel(column)}`"
                         @input="markChanged" @blur="editing = false" @keydown="onInputKey($event, rowIndex, colIndex)">
                </template>
                <span v-else>{{ formatCell(row[column.name], column) }}</span>
              </td>
            </tr>
            <tr v-if="!rows.length">
              <td :colspan="columns.length + 1" class="table-empty">
                {{ readonly ? emptyState : `${emptyState}，加一行或粘贴 Excel 数据` }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
    <div v-if="paste" class="paste-preview">
      <el-checkbox v-model="paste.withHeader">首行是表头</el-checkbox>
      <p v-if="pastePreview.error" class="table-error" role="alert">{{ pastePreview.error }}</p>
      <p v-else>
        从第 {{ paste.row + 1 }} 行起粘贴 {{ pastePreview.records.length }} 行，列顺序为
        {{ pastePreview.targets.map(columnLabel).join('、') }}。空白单元格将清空对应值。
      </p>
      <el-button size="small" @click="paste = null">取消粘贴</el-button>
      <el-button size="small" :disabled="blocked || !!pastePreview.error" @click="finishPaste">确认粘贴</el-button>
    </div>
    <ul v-if="displayedIssues.length" class="table-error" role="alert">
      <li v-for="(issue, index) in displayedIssues" :key="index">{{ issueText(issue) }}</li>
    </ul>
    <div v-if="!readonly" class="table-footer">
      <span class="table-status" role="status">{{ changed ? '修改待应用' : '' }}</span>
      <div class="table-actions" :class="{ 'is-visible': canApply || validating }">
        <el-button size="small" :disabled="validating" @click="cancel">取消修改</el-button>
        <el-button size="small" plain :loading="validating" :disabled="!!paste || invalidSource" @click="apply">应用</el-button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.table-editor { min-width: 0; font-size: 13px; }
.table-tools, .table-footer, .table-actions { display: flex; gap: 4px; }
.table-tools, .table-footer { margin-block: 8px; }
.table-tools { flex-wrap: wrap; }
.table-footer { align-items: center; justify-content: space-between; }
.table-status { color: var(--cb-text-2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.table-actions { flex: none; visibility: hidden; }
.table-actions.is-visible { visibility: visible; }
.table-editor .el-button + .el-button { margin-left: 0; }
.table-instructions { margin-block: 6px; color: var(--cb-text-2); }
.table-scroll {
  overflow: auto;
  border: 1px solid var(--cb-border-strong);
  border-radius: var(--cb-r-ctl);
  corner-shape: squircle;
  background: var(--cb-surface);
}
.table-scroll:focus-visible { outline: 2px solid var(--cb-accent); outline-offset: -2px; }
table { border-spacing: 0; width: 100%; text-align: start; }
th, td { padding: 0 8px; height: 32px; border-bottom: 1px solid var(--cb-border); }
th { text-align: start; background: var(--cb-surface); white-space: nowrap; font-weight: 600; }
thead th + th, td { border-inline-start: 1px solid var(--cb-border); }
tr:last-child > td, tbody tr:last-child > th { border-bottom: 0; }
td { min-width: 72px; position: relative; }
td.numeric { text-align: end; font-family: var(--cb-font-num); font-variant-numeric: tabular-nums; }
td > span { display: block; max-width: 26ch; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cell-placeholder { visibility: hidden; }
td:focus-visible { outline: 2px solid var(--cb-accent); outline-offset: -2px; }
td[aria-invalid='true'] { box-shadow: inset 0 -2px var(--cb-bad); }
.row-index { text-align: center; }
.row-index.selected { background: var(--cb-active); }
.table-empty { text-align: center; font-family: inherit; color: var(--cb-text-2); }
td > input, td > select {
  position: absolute;
  inset: 0;
  inline-size: 100%; block-size: 100%; padding: 0 8px;
  border: 0; border-radius: var(--cb-r-ctl);
  corner-shape: squircle; background: var(--cb-surface-solid); color: var(--cb-text);
  font: inherit; text-align: inherit; font-variant-numeric: inherit;
}
td > input:focus-visible, td > select:focus-visible { outline: 2px solid var(--cb-accent); outline-offset: -2px; }
.table-recovery, .paste-preview { padding: 8px; }
.table-recovery pre { max-height: 180px; overflow: auto; }
.table-error { color: var(--cb-bad); margin-block: 8px; }
</style>
