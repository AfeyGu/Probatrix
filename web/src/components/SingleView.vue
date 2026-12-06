<script setup>
/** 单项视图：左侧参数表单（声明即界面），右侧计算书实时预览（KaTeX）。
 *
 * 布局按 v4 工作台：两栏各自滚动、栏头常驻；容器变窄时按 `compactView` 只显示一栏，
 * 另一栏仅由 CSS 隐藏（仍然挂载，表格草稿与纸面滚动位置都不丢）。
 */
import { computed, useId, ref, watch, nextTick } from 'vue'
import renderMathInElement from 'katex/contrib/auto-render'
import { store, activeItem, changeItem, runItem, exportItemHtml, exportItemMd, deleteItem,
         copyItem, projectReadOnly, paramText, applyTable, confirmTableReview,
         itemResultStatus } from '../store'
import { ElMessage, ElMessageBox } from 'element-plus'
import TableEditor from './TableEditor.vue'

const props = defineProps({
  /** 'parameters' | 'preview'：窄容器（<1072px）下显示哪一栏，宽容器忽略 */
  compactView: { type: String, default: 'parameters' },
})

const item = computed(() => activeItem())
const readOnly = computed(projectReadOnly)
const hasDraft = computed(() => store.tableDrafts.size > 0)
const compactMode = computed(() => (props.compactView === 'preview' ? 'preview' : 'parameters'))
const uid = useId()

/** 模板名；模板元数据缺失时退回模板 id，别让栏头空着 */
const templateLabel = computed(() => {
  const current = item.value
  if (!current) return ''
  return store.templates.find(t => t.template_id === current.template_id)?.name
    || current.template_id || '模板未知'
})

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

// 分组折叠：换模板（schema 换版）后恢复为全部展开
const collapsed = ref(new Set())
watch(() => store.schema?.hash, () => { collapsed.value = new Set() })
function toggleGroup(name) {
  const next = new Set(collapsed.value)
  if (next.has(name)) next.delete(name)
  else next.add(name)
  collapsed.value = next
}

const result = computed(() => store.results[item.value?.id] ?? null)
const running = computed(() => item.value && store.runningIds.has(item.value.id))
/** 待复核 = 工程里登记了该计算项；登记项里的旧表名可以为空（只是列变了、没删整表） */
const hasTableReview = computed(() => !!item.value && store.tableReviews.has(item.value.id))
const retiredTables = computed(() => store.tableReviews.get(item.value?.id) ?? [])

/** 与侧栏、批量表同源的运行状态（满足/不满足/待重算/计算中/待复核/出错） */
const status = computed(() => (item.value ? itemResultStatus(item.value.id) : null))
/** 结果是否对应当前参数。旧纸面可以继续看，但要标成「上次结果」而不是本次结论 */
const fresh = computed(() => status.value?.fresh === true)
const stale = computed(() => !!result.value && !fresh.value)
const showRatio = computed(() => fresh.value && result.value?.ok === true
  && result.value?.max_ratio != null)
const ratioText = computed(() => (showRatio.value ? result.value.max_ratio.toFixed(2) : ''))
/** 「查看结论」只对真存在验算项的结果开放 */
const conclusionAvailable = computed(() => result.value?.ok === true
  && (result.value?.checks?.length ?? 0) > 0)
/** 旧结果的错误框也要标明「上次」，别当成当前参数的报错 */
const errorTitle = computed(() => {
  const title = result.value?.error_title || '计算失败'
  return stale.value ? `${title}（上次）` : title
})

const emptyText = computed(() => {
  if (result.value) return ''                       // 成功有纸面，失败有错误框
  if (!store.schema) return ''                      // 模板参数不可用，上方已有提示
  if (hasTableReview.value) return '表格参数待复核'
  if (running.value) return '计算中…'
  if (readOnly.value) return '尚无计算结果'
  if (store.schema?.params?.some(field => field.type === 'table')) return '待重算'
  return '尚无结果，修改参数即自动计算'
})

function tableIssues(field) {
  return (result.value?.parameter_errors ?? [])
    .filter(error => error.path[0] === field.name)
    .map(error => ({ path: error.path.slice(1), message: error.message }))
}

function saveTable(field, rows) {
  if (!store.schema) return
  if (!applyTable(item.value, field.name, rows, store.schema.hash)) ElMessage.error('工程或模板已变更，请重新编辑表格')
}

async function acceptTemplate() {
  const current = item.value
  if (!current || !store.schema) return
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
const paperScroll = ref(null)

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

/** 结论汇总表是 to_html 末尾追加的唯一一张直属表格；只认它，不猜标题。
 *  只在预览栏自己的滚动容器里滚，不牵动窗口/页面滚动。 */
async function jumpToConclusion() {
  await nextTick()
  const scroller = paperScroll.value
  const tables = previewEl.value?.querySelectorAll(':scope > table')
  const target = tables?.[tables.length - 1]
  if (!scroller || !target) return
  const offset = target.getBoundingClientRect().top - scroller.getBoundingClientRect().top
  const top = Math.max(0, scroller.scrollTop + offset - 12)     // 与栏头留一点空隙
  const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  scroller.scrollTo({ top, behavior: reduced ? 'auto' : 'smooth' })
  target.setAttribute('tabindex', '-1')
  target.focus({ preventScroll: true })
}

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

async function onExportCommand(command) {
  if (command === 'html') await onExport()
  else if (command === 'md') await onExportMd()
}

/** 低频操作收进 ⋯：复制 / 删除。确认框是异步的，期间可能切项或换工程，
 *  所以确认后按「工程对象 + 计算项对象」复核，不盲信「当前项」 */
async function onFormCommand(command) {
  const current = item.value
  const project = store.project
  if (!current) return
  if (command === 'copy') {
    if (copyItem(current.id)) ElMessage.success('已复制本项')
    return
  }
  if (command !== 'delete') return
  try {
    await ElMessageBox.confirm(`删除计算项「${current.name}」？删除后不可恢复。`, '删除计算项',
                               { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' })
  } catch { return }
  // 期间换了工程 / 该项已被删除 / 又有表格草稿未应用，都不再执行删除
  if (store.project !== project || !project.items.includes(current)) return
  if (store.tableDrafts.size) return ElMessage.info('请先应用或取消表格中的修改')
  deleteItem(current.id)
  ElMessage.success('已删除')
}

function controlType(p) {
  if (p.choices) return 'select'
  if (p.type === 'float' || p.type === 'int') return 'number'
  if (p.type === 'bool') return 'switch'
  return 'text'
}

/** 数字输入框能把单位放进控件后缀；其余可编辑控件把单位写在标题上 */
function unitInControl(p) { return controlType(p) === 'number' }

/** 单位只出现一次：表格写在标题上（列内自带单位）；读数自带单位；数字控件用后缀 */
function unitInLabel(p) {
  if (p.type === 'table') return true
  if (isDerived(p) || readOnly.value) return false
  return !unitInControl(p)
}

/** 控件的可访问名称：标题带单位（读屏念的量与界面显示一致） */
function fieldAria(p) {
  const label = p.label || p.name
  return p.unit ? `${label}（${p.unit}）` : label
}
function labelId(p) { return `${uid}-f-${p.name}` }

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
  <div v-if="item" class="single" :data-compact="compactMode">
    <!-- ───── 参数栏 ───── -->
    <section class="pane form-pane" aria-label="计算参数">
      <header class="pane-header">
        <div class="pane-headings">
          <el-input v-model="item.name" class="item-name"
                    placeholder="计算项名称" aria-label="计算项名称"
                    :readonly="readOnly" @change="onChanged" />
          <p class="item-template" :title="templateLabel">{{ templateLabel }}</p>
        </div>
        <div class="pane-actions">
          <el-button :disabled="hasTableReview" :loading="running"
                     @click="runItem(item.id)">重算</el-button>
          <el-dropdown trigger="click" placement="bottom-end" @command="onFormCommand">
            <el-button :aria-label="`${item.name} 的更多操作`">⋯</el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="copy" :disabled="readOnly || hasDraft">复制本项</el-dropdown-item>
                <el-dropdown-item command="delete" divided :disabled="readOnly || hasDraft">删除本项</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </header>

      <div class="form-scroll">
        <el-alert v-if="!store.schema" class="pane-alert" type="warning" :closable="false"
                  title="模板参数不可用：模板可能已改名或删除，刷新模板后重试。" />

        <div v-if="hasTableReview" class="review-tables">
          <el-alert title="模板已改，请复核表格的列、单位和取值" type="warning" :closable="false" />
          <details v-for="name in retiredTables" :key="name" class="review-detail">
            <summary>已移除的表格 {{ name }} · 查看原值</summary>
            <pre>{{ JSON.stringify(item.params[name], null, 2) }}</pre>
          </details>
          <el-button v-if="!readOnly" :disabled="hasDraft" @click="acceptTemplate">已复核，使用当前模板</el-button>
        </div>

        <details v-for="g in groups" :key="g.name" class="field-group" :open="!collapsed.has(g.name)">
          <summary class="group-head" @click.prevent="toggleGroup(g.name)">
            <span class="group-name">{{ g.name }}</span>
          </summary>
          <div class="fields">
            <!-- 表格参数即使被 show_if 隐藏也留在 DOM 里，草稿不丢 -->
            <div v-for="r in rowsOf(g.params)" :key="r[0].name"
                 v-show="r[0].type !== 'table' || evalShowIf(r[0])"
                 class="field-row" :style="{ '--n': r.length }">
              <div v-for="p in r" :key="p.name" class="field">
                <div :id="labelId(p)" class="field-name">
                  {{ p.label || p.name }}
                  <span v-if="p.unit && unitInLabel(p)" class="unit">{{ p.unit }}</span>
                </div>

                <TableEditor v-if="p.type === 'table'" :key="`${item.id}:${store.schema.hash}:${p.name}`"
                             :field="p" :value="item.params[p.name]" :template-id="item.template_id"
                             :template-hash="store.schema.hash" :readonly="readOnly" :issues="tableIssues(p)"
                             @apply="rows => saveTable(p, rows)" />

                <!-- 派生只读值：读数 + 「自动」小标，不是坏掉的输入框 -->
                <!-- tabindex 让键盘也能触发 tooltip（读数本身不可编辑，不是多余的操作位） -->
                <el-tooltip v-else-if="isDerived(p)" :content="derivedTip(p)" placement="top">
                  <div class="reading" role="group" tabindex="0" :aria-labelledby="labelId(p)">
                    <span class="reading-val">{{ derivedText(p) }}</span>
                    <span v-if="p.unit" class="unit">{{ p.unit }}</span>
                    <span class="chip" :class="{ warn: derivedFailed(p) }">
                      {{ derivedFailed(p) ? '默认值' : '自动' }}
                    </span>
                  </div>
                </el-tooltip>

                <div v-else-if="readOnly" class="reading" role="group"
                     :aria-labelledby="labelId(p)" :title="paramText(item.params[p.name])">
                  <span class="reading-val">{{ paramText(item.params[p.name]) }}</span>
                  <span v-if="p.unit" class="unit">{{ p.unit }}</span>
                </div>

                <el-select v-else-if="controlType(p) === 'select'" class="control"
                           v-model="item.params[p.name]" :aria-label="fieldAria(p)" @change="onChanged">
                  <el-option v-for="c in p.choices" :key="c" :value="c" :label="c" />
                </el-select>

                <el-input-number v-else-if="controlType(p) === 'number'" class="control"
                                 v-model="item.params[p.name]" :controls="false"
                                 :aria-label="fieldAria(p)" @change="onChanged">
                  <template v-if="p.unit" #suffix><span class="unit-suffix">{{ p.unit }}</span></template>
                </el-input-number>

                <el-switch v-else-if="controlType(p) === 'switch'"
                           v-model="item.params[p.name]" :aria-label="fieldAria(p)" @change="onChanged" />

                <el-input v-else class="control" v-model="item.params[p.name]"
                          :aria-label="fieldAria(p)" @change="onChanged" />
              </div>
            </div>
          </div>
        </details>
      </div>
    </section>

    <!-- ───── 预览栏 ───── -->
    <section class="pane preview-pane" :aria-labelledby="`${uid}-preview-title`">
      <header class="pane-header">
        <div class="pane-headings">
          <h2 :id="`${uid}-preview-title`" class="pane-title">计算书预览</h2>
          <div class="result-line" aria-live="polite">
            <el-tag v-if="status" size="small" :type="status.type">{{ status.label }}</el-tag>
            <span v-if="showRatio" class="ratio">最大比值 <b>{{ ratioText }}</b></span>
            <span v-if="stale && result.ok" class="stale-note">纸面为上次结果</span>
            <span v-else-if="stale" class="stale-note">上次计算失败</span>
          </div>
        </div>
        <div class="pane-actions">
          <el-button :disabled="!conclusionAvailable" @click="jumpToConclusion">查看结论</el-button>
          <el-dropdown trigger="click" placement="bottom-end" @command="onExportCommand">
            <el-button>导出本项 ▾</el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="html">本项 HTML</el-dropdown-item>
                <el-dropdown-item command="md">本项 Markdown</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </header>

      <div ref="paperScroll" class="paper-scroll" tabindex="0" role="region" aria-label="计算书纸面"
           :aria-busy="running ? 'true' : undefined">
        <el-alert v-if="result && !result.ok" class="pane-alert" type="error" :closable="false">
          <template #title>{{ errorTitle }}</template>
          <pre class="err-pre">{{ result.error }}</pre>
        </el-alert>
        <!-- 版心 210mm ≈ 794px，与导出页一致（所见即所得） -->
        <div v-show="result?.ok" class="doc-paper">
          <div ref="previewEl" class="cb-doc" v-html="previewHtml" />
        </div>
        <p v-if="emptyText" class="preview-empty">{{ emptyText }}</p>
      </div>
    </section>
  </div>
</template>

<style scoped>
/* ══════════ 两栏骨架：栏头常驻，栏内各自滚动 ══════════ */
.single {
  display: grid;
  grid-template-columns: minmax(350px, 27cqi) minmax(0, 1fr);
  block-size: 100%;
  min-inline-size: 0;
  min-block-size: 0;
}
.pane {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
  min-inline-size: 0;
  min-block-size: 0;
}
/* 两个栏头等高（--cb-panel-header），栏体内各自滚动 */
.form-pane { background: var(--cb-surface); border-inline-end: 1px solid var(--cb-border); }
.preview-pane { background: var(--cb-preview, var(--cb-canvas)); }

.pane-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 12px;
  min-block-size: var(--cb-panel-header, 68px);
  padding: 4px 16px;                   /* 内容固定 32+24，min-block-size 兜住 68px 等高 */
  border-block-end: 1px solid var(--cb-border);
}
.preview-pane .pane-header { background: var(--cb-topbar, var(--cb-surface-solid)); }
/* 标题行 32px + 副行 24px：两栏栏头内部同高，文字基线才对得齐 */
.pane-headings {
  display: grid;
  grid-template-rows: 32px minmax(24px, auto);
  align-content: center;
  flex: 1 1 160px;
  min-inline-size: 0;
}
.pane-actions { display: flex; flex: none; align-items: center; gap: 8px; }
.pane-actions .el-button + .el-button { margin-left: 0; }
.pane-title {
  display: grid; align-content: center;
  margin: 0; color: var(--cb-text); font: 650 15px/1.35 var(--cb-font-display);
}
.item-name { inline-size: 100%; }
.item-name :deep(.el-input__inner) { font: 600 15px var(--cb-font-text); }
.item-template {
  margin: 0;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  color: var(--cb-text-2); font-size: 12px; line-height: 24px;
}

/* ══════════ 结果行：判定 + 最大比值 ══════════ */
.result-line {
  display: flex; align-items: center; flex-wrap: wrap; gap: 8px;
  min-block-size: 24px; font-size: 12px; color: var(--cb-text-2);
}
.result-line .ratio b {
  color: var(--cb-text); font-weight: 650;
  font-family: var(--cb-font-num); font-variant-numeric: tabular-nums;
}
.stale-note { color: var(--cb-warn); }

/* ══════════ 滚动区 ══════════ */
.form-scroll, .paper-scroll {
  min-inline-size: 0; min-block-size: 0;
  overflow: auto; scrollbar-gutter: stable; overscroll-behavior: contain;
}
.form-scroll { padding: 6px 16px 20px; }
.paper-scroll { padding: 16px clamp(12px, 2.3cqi, 32px) 24px; }
.paper-scroll:focus-visible { outline: 2px solid var(--cb-accent); outline-offset: -2px; }
.pane-alert { margin-block: 8px; }
.preview-empty {
  max-inline-size: 360px; margin: 32px auto;
  color: var(--cb-text-2); font-size: 13px; text-align: center;
}

/* ══════════ 参数分组：平面分隔，不套卡片 ══════════ */
.field-group { border-block-end: 1px solid var(--cb-border); }
.field-group:last-child { border-block-end: 0; }
.group-head {
  display: flex; align-items: center; justify-content: space-between;
  gap: 8px; min-block-size: 40px; padding: 4px 2px;
  color: var(--cb-text); font-size: 13px; font-weight: 650;
  list-style: none; cursor: pointer;
}
.group-head::-webkit-details-marker { display: none; }
.group-head:hover { color: var(--cb-accent); }
.group-head::after {
  content: ""; flex: none;
  inline-size: 7px; block-size: 7px; margin-block-end: 3px;
  border-inline-end: 1.5px solid currentColor;
  border-block-end: 1.5px solid currentColor;
  transform: rotate(45deg);
}
.field-group[open] > .group-head::after { margin-block: 3px 0; transform: rotate(225deg); }

.fields { padding: 0 2px 14px; }
.field-row {
  display: grid;
  grid-template-columns: repeat(var(--n, 1), minmax(0, 1fr));
  gap: 10px 12px;
  margin-block-end: 10px;
  align-items: start;
}
.field-row:last-child { margin-block-end: 0; }
.field { display: grid; align-content: start; gap: 4px; min-inline-size: 0; }
.field-name { color: var(--cb-text-2); font-size: 13px; line-height: 1.4; }
.unit { color: var(--cb-text-3); font-size: 12px; }
.field-name .unit { margin-inline-start: 2px; }
.control { inline-size: 100%; }
/* 数值从起始端开始写（Element Plus 默认居中），单位留在右端 */
.control:deep(.el-input__inner) { text-align: start; }
/* 单位后缀：间距由 Element Plus 的 suffix-inner 首个子元素外边距给，这里只控制字色字号 */
.unit-suffix {
  flex: none; padding-inline-start: 0;
  color: var(--cb-text-3); font-size: 12px; white-space: nowrap;
}

/* ══════════ 只读读数（派生 / 只读工程）：同宽同高，无边框 ══════════ */
.reading {
  display: flex; align-items: center; gap: 6px;
  min-block-size: 32px; padding-inline: 10px;
  background: var(--cb-hover);
  border: 1px solid transparent;
  border-radius: var(--cb-r-ctl); corner-shape: squircle;
  cursor: default;
}
.reading-val {
  flex: 1; min-inline-size: 0;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  color: var(--cb-text); font-size: 13px;
  font-family: var(--cb-font-num); font-variant-numeric: tabular-nums;
}
.reading:focus-visible { outline: 2px solid var(--cb-accent); outline-offset: 1px; }
.reading .unit { flex: none; }
.chip {
  flex: none; padding: 0 6px;
  border-radius: var(--cb-r-pill);
  color: var(--cb-text-3); font-size: 11px; line-height: 16px;
  background: var(--cb-border);
}
.chip.warn { color: var(--cb-warn); background: var(--cb-accent-soft); }

/* ══════════ 待复核表格 ══════════ */
.review-tables { display: grid; gap: 6px; margin-block: 10px; }
.review-detail > summary { color: var(--cb-text-2); font-size: 13px; cursor: pointer; }
.review-detail pre {
  max-block-size: 180px; overflow: auto; margin: 6px 0 0;
  font-size: 12px; line-height: 1.5;
}
.review-tables .el-button { justify-self: start; }

/* ══════════ 纸面：白底黑白衬线、2px 直角，不进玻璃体系（排版来自 /api/doc.css）══════════ */
.doc-paper {
  max-inline-size: 794px;
  margin-inline: auto;
  padding: 24px clamp(16px, 2.8cqi, 36px) 40px;
  background: var(--cb-surface-solid);
  border: 1px solid var(--cb-border);
  border-radius: 2px; corner-shape: round;
  box-shadow: 0 1px 2px rgba(16, 28, 48, .08), 0 16px 32px -20px rgba(16, 28, 48, .20);
}
/* 超宽公式在自己那一行里横向滚动（放得下时仍居中），别把纸撑出容器 */
:deep(.cb-doc p.formula) { overflow-x: auto; overflow-y: hidden; padding-block: 2px; }
:deep(.cb-doc p.formula > .katex-display) { width: max-content; min-width: 100%; margin-inline: auto; }
:deep(.cb-doc > table) { scroll-margin-block-start: 12px; }
:deep(.cb-doc > table:focus) { outline: 2px solid var(--cb-accent); outline-offset: 3px; }
.err-pre {
  max-block-size: 300px; overflow: auto; margin: 6px 0 0;
  font-size: 12px; line-height: 1.5; white-space: pre-wrap;
}

/* ══════════ 容器变窄：换栏比例 → 单栏（只隐藏不卸载）══════════ */
@container workbench (width < 1280px) {
  .single { grid-template-columns: minmax(325px, 36%) minmax(0, 1fr); }
}
@container workbench (width < 1072px) {
  .single { grid-template-columns: minmax(0, 1fr); }
  .single[data-compact='parameters'] .preview-pane,
  .single[data-compact='preview'] .form-pane { display: none; }
  .form-pane { border-inline-end: 0; }
  .form-scroll { inline-size: min(100%, 620px); justify-self: center; }
}

/* 窄窗（<480px）纸面已被挤到 794px 以下：收紧单元格内边距、允许长词折行，
   让验算汇总表的固有宽度落在正文宽度内。只动预览，导出仍用 docstyle 原表样式。 */
@container workbench (width < 480px) {
  :deep(.cb-doc :is(th, td)) { padding-inline: 4px; overflow-wrap: anywhere; }
  :deep(.cb-doc table) { margin-block: 10px; }
}
</style>
