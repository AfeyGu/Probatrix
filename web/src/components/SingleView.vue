<script setup>
/** 单项视图：左侧参数表单（声明即界面），右侧计算书实时预览（KaTeX）。 */
import { computed, ref, watch, nextTick } from 'vue'
import renderMathInElement from 'katex/contrib/auto-render'
import { store, activeItem, changeItem, runItem, exportItemHtml, exportItemMd, deleteItem,
         projectReadOnly, paramText, applyTable, confirmTableReview } from '../store'
import { ElMessage, ElMessageBox } from 'element-plus'
import TableEditor from './TableEditor.vue'

const item = computed(() => activeItem())
const readOnly = computed(projectReadOnly)

const groups = computed(() => {
  if (!store.schema) return []
  const order = []
  const map = {}
  for (const p of store.schema.params) {
    const g = p.group || '参数'
    if (!map[g]) { map[g] = []; order.push(g) }
    map[g].push(p)
  }
  return order.map(g => ({ name: g, params: map[g] }))
})

const openGroups = ref([])
watch(groups, g => { openGroups.value = g.map(x => x.name) }, { immediate: true })

const result = computed(() => store.results[item.value?.id] ?? null)
const running = computed(() => item.value && store.runningIds.has(item.value.id))
const retiredTables = computed(() => store.tableReviews.get(item.value?.id))
const emptyPreview = computed(() => {
  if (retiredTables.value) return '表格参数待复核'
  if (readOnly.value) return '尚无计算结果'
  if (store.schema?.params.some(field => field.type === 'table')) return '待重算'
  return '尚无结果，修改参数即自动计算'
})

function tableIssues(field) {
  return (result.value?.parameter_errors ?? [])
    .filter(error => error.path[0] === field.name)
    .map(error => ({ path: error.path.slice(1), message: error.message }))
}

function saveTable(field, rows) {
  if (!applyTable(item.value, field.name, rows, store.schema.hash)) ElMessage.error('工程或模板已变更，请重新编辑表格')
}

async function acceptTemplate() {
  const current = item.value
  const hash = store.schema.hash
  if (retiredTables.value.length) {
    try {
      await ElMessageBox.confirm('确认后，将从该计算项移除模板已删除的表格。', '确认模板变更', {
        type: 'warning', confirmButtonText: '确认', cancelButtonText: '取消', closeOnClickModal: false,
      })
    } catch { return }
  }
  confirmTableReview(current, hash)
}

/** 派生只读参数：值由模板计算（结果里带回），界面不给输入框 */
function isDerived(p) { return p.derived === true }
function derivedText(p) {
  const v = result.value?.derived?.[p.name]
  if (v == null) return '—'
  if (typeof v === 'number') {
    // 强度、厚度这类工程数值：整数位全显示，小数最多两位，去掉无意义的尾零
    return Number.isInteger(v) ? String(v) : String(Number(v.toFixed(2)))
  }
  return String(v)
}
function derivedTip(p) {
  const err = result.value?.derived_errors?.[p.name]
  if (err) return `自动取值失败，本次计算用了默认值：${err}`
  return p.description || '由前面的选择自动带出，不用填写'
}

/** 派生求值失败的字段：读数标「默认值」，别让人以为这就是查表结果 */
function derivedFailed(p) {
  return !!result.value?.derived_errors?.[p.name]
}

// ---- 预览渲染：run 返回的 html(直通管线) → KaTeX ----
const previewHtml = ref('')
const previewEl = ref(null)

watch(() => result.value?.html, async (html) => {
  previewHtml.value = html || ''
  await nextTick()
  if (previewEl.value) {
    renderMathInElement(previewEl.value, {
      delimiters: [
        { left: '$$', right: '$$', display: true },
        { left: '$', right: '$', display: false },
      ],
    })
  }
}, { immediate: true })

function onChanged() {
  if (item.value) changeItem(item.value.id)
}

async function onExport() {
  try {
    await exportItemHtml(item.value.id)
    ElMessage.success('已导出 HTML')
  } catch (e) { ElMessage.error(e.message) }
}

async function onExportMd() {
  try {
    await exportItemMd(item.value.id)
    ElMessage.success('已导出 Markdown')
  } catch (e) { ElMessage.error(e.message) }
}

async function onDelete() {
  await ElMessageBox.confirm(`删除计算项「${item.value.name}」？删除后不可恢复。`, '删除计算项',
                            { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' })
  deleteItem(item.value.id)
  ElMessage.success('已删除')
}

function controlType(p) {
  if (p.choices) return 'select'
  if (p.type === 'float' || p.type === 'int') return 'number'
  if (p.type === 'bool') return 'switch'
  return 'text'
}

// ---- 布局原语（契约：row 相邻同标记并排；show_if 条件显隐、值保留）----
function evalShowIf(p) {
  if (!p.show_if) return true
  const params = item.value?.params ?? {}
  const expr = String(p.show_if)
  // 形式1：参数名 == / != 字面量（字符串带引号，或裸数字）
  const m = expr.match(/^\s*([A-Za-z_]\w*)\s*(==|!=)\s*(.*?)\s*$/)
  if (m) {
    const v = params[m[1]]
    const rhs = m[3]
    const q = rhs.match(/^(['"])(.*)\1$/)
    let target
    if (q) target = q[2]
    else { target = Number(rhs); if (Number.isNaN(target)) target = rhs }
    return m[2] === '==' ? v == target : v != target   // 宽松相等：均为原始值
  }
  // 形式2：直接引用 bool 参数名
  const ref = expr.trim()
  if (ref in params) return !!params[ref]
  console.warn('show_if 无法解析：', expr)
  return true
}

// 组内参数 → 渲染行数组：滤掉不显示的，相邻同 row 标记合并成一行
function rowsOf(params) {
  const rows = []
  for (const p of params) {
    // 隐藏表格时保留编辑器里的草稿。
    if (p.type !== 'table' && !evalShowIf(p)) continue
    const last = rows[rows.length - 1]
    if (p.type !== 'table' && p.row && last?.length && last[0].type !== 'table' && last[0].row === p.row) last.push(p)
    else rows.push([p])
  }
  return rows
}
</script>

<template>
  <div v-if="item" class="single">
    <div class="pane glass-panel form-pane">
      <div class="pane-head">
        <el-input v-model="item.name" class="item-name" placeholder="计算项名称"
                  aria-label="计算项名称" :readonly="readOnly" @change="onChanged" />
        <el-tag v-if="running" size="small" type="info">计算中…</el-tag>
        <el-button size="small" :disabled="!!retiredTables" @click="runItem(item.id)">重算</el-button>
        <el-button size="small" @click="onExport">导出 HTML</el-button>
        <el-button size="small" @click="onExportMd">MD</el-button>
        <el-button size="small" text type="danger" :disabled="readOnly || !!store.tableDrafts.size" @click="onDelete">删除</el-button>
      </div>
      <div v-if="retiredTables" class="review-tables">
        <el-alert title="模板已改，请复核表格的列、单位和取值" type="warning" :closable="false" />
        <details v-for="name in retiredTables" :key="name">
          <summary>已移除的表格 {{ name }} · 查看原值</summary>
          <pre>{{ JSON.stringify(item.params[name], null, 2) }}</pre>
        </details>
        <el-button v-if="!readOnly" size="small" :disabled="!!store.tableDrafts.size"
                   @click="acceptTemplate">已复核，使用当前模板</el-button>
      </div>

      <el-collapse v-model="openGroups">
        <el-collapse-item v-for="g in groups" :key="g.name" :name="g.name">
          <template #title><span class="group-name">{{ g.name }}</span></template>
          <div v-for="r in rowsOf(g.params)" :key="r[0].name"
               v-show="r[0].type !== 'table' || evalShowIf(r[0])"
               class="field-row" :style="{ '--n': r.length }">
            <div v-for="p in r" :key="p.name" class="field">
              <div class="field-label">
                {{ p.label || p.name }}
                <span v-if="p.unit" class="unit">（{{ p.unit }}）</span>
              </div>
              <!-- 派生只读值：看起来就是读数，不是坏掉的输入框 -->
              <TableEditor v-if="p.type === 'table'" :key="`${item.id}:${store.schema.hash}:${p.name}`"
                           :field="p" :value="item.params[p.name]" :template-id="item.template_id"
                           :template-hash="store.schema.hash" :readonly="readOnly" :issues="tableIssues(p)"
                           @apply="rows => saveTable(p, rows)" />
              <el-tooltip v-else-if="isDerived(p)" :content="derivedTip(p)" placement="top">
                <div class="derived">
                  <span class="derived-val">{{ derivedText(p) }}</span>
                  <span class="derived-tag" :class="{ warn: derivedFailed(p) }">
                    {{ derivedFailed(p) ? '默认值' : '自动' }}
                  </span>
                </div>
              </el-tooltip>
              <div v-else-if="readOnly" class="derived">
                <span class="derived-val" :title="paramText(item.params[p.name])">
                  {{ paramText(item.params[p.name]) }}
                </span>
              </div>
              <el-select v-else-if="controlType(p) === 'select'"
                         v-model="item.params[p.name]" @change="onChanged">
                <el-option v-for="c in p.choices" :key="c" :value="c" :label="c" />
              </el-select>
              <el-input-number v-else-if="controlType(p) === 'number'"
                               v-model="item.params[p.name]" :controls="false"
                               class="num" @change="onChanged" />
              <el-switch v-else-if="controlType(p) === 'switch'"
                         v-model="item.params[p.name]" @change="onChanged" />
              <el-input v-else v-model="item.params[p.name]" @change="onChanged" />
            </div>
          </div>
        </el-collapse-item>
      </el-collapse>
    </div>

    <div class="pane glass-panel preview-pane">
      <el-alert v-if="result && !result.ok" type="error" :closable="false">
        <template #title>{{ result.error_title || '计算失败' }}</template>
        <pre class="err-pre">{{ result.error }}</pre>
      </el-alert>
      <!-- 版心 210mm ≈ 794px，与导出页一致（所见即所得） -->
      <div v-show="result?.ok" ref="previewEl" class="doc-paper">
        <div class="cb-doc" v-html="previewHtml" />
      </div>
      <el-empty v-if="!result" :description="emptyPreview" />
    </div>
  </div>
</template>

<style scoped>
.single { display: flex; gap: var(--cb-panel-gap); height: 100%; }
.pane { flex: 1; min-width: 0; overflow: auto; padding: 16px; }
.form-pane { scrollbar-gutter: stable; }
.preview-pane { flex: 1.618; } /* 预览 : 设置 = 0.618 : 0.382（黄金比） */
.pane-head { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 10px; }
.pane-head .item-name { flex: 1 1 96px; }
.pane-head .el-button + .el-button { margin-left: 0; }
.group-name { font-weight: 600; font-family: var(--cb-font-display); }
.field-row { display: grid;
             grid-template-columns: repeat(var(--n, 1), 1fr);
             gap: 0 12px; margin-bottom: 16px; align-items: start; }
.field { min-width: 0; }
.review-tables { margin-bottom: 12px; }
.review-tables .el-button { margin-top: 8px; }
.review-tables pre { max-height: 180px; overflow: auto; }
.field-label { font-size: 13px; color: var(--cb-text-2); margin-bottom: 4px; }
.unit { color: var(--cb-text-3); font-size: 12px; }
.num { width: 100%; }
/* 派生只读读数：与输入框同宽同高同半径，但去边框、浅底——一眼看出是读数不是输入框 */
.derived {
  display: flex; align-items: center; gap: 6px;
  height: 32px; padding: 0 10px; box-sizing: border-box;
  background: var(--cb-hover);
  border: 1px solid transparent;               /* 与输入框等宽等高，但不画边 */
  border-radius: var(--cb-r-ctl); corner-shape: squircle;
  cursor: default;
}
.derived-val {
  flex: 1; min-width: 0;
  font-family: var(--cb-font-num); font-variant-numeric: tabular-nums;
  font-size: 13px; color: var(--cb-text);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.derived-tag {
  flex: none; font-size: 11px; line-height: 16px; padding: 0 6px;
  border-radius: var(--cb-r-pill); color: var(--cb-text-3);
  background: rgba(15, 34, 64, .06);
}
.derived-tag.warn { color: var(--cb-warn); background: rgba(154, 103, 0, .10); }
/* 预览：纸是纸——白底黑白衬线、2px 直角，不进玻璃体系（排版样式来自 /api/doc.css） */
.doc-paper {
  max-width: 794px; margin: 0 auto;
  background: #fff;
  border-radius: 2px; corner-shape: round;
  box-shadow: 0 1px 2px rgba(16, 28, 48, .08), 0 16px 40px -18px rgba(16, 28, 48, .22);
  padding: 30px 36px;
}
.err-pre { max-height: 300px; overflow: auto; font-size: 12px; line-height: 1.5;
           margin: 6px 0 0; white-space: pre-wrap; }
</style>
