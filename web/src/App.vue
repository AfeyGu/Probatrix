<script setup>
import { computed, nextTick, onMounted, ref, shallowRef } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { store, refreshTemplates, selectTemplate, setView, addItem, itemResultStatus,
         saveProjectAs, openProjectFile, exportProjectHtml, exportProjectMd,
         newBlankProject, touch, setOfflineExport, setTheme, fsPickSupported, projectReadOnly,
         approveAgentEdit, revokeAgentEdit, PROJECT_FILE_SUFFIX, PROJECT_FILE_TYPE } from './store'
import { hasDesktopController } from './api'
import SingleView from './components/SingleView.vue'
import BatchView from './components/BatchView.vue'
import WindowControls from './components/WindowControls.vue'

const fileInput = ref(null)
const desktopWindow = shallowRef(null)
const windowControls = ref(null)
const compactView = ref('parameters')
const messageOptions = { placement: 'bottom-right' }
const readOnly = computed(projectReadOnly)
const hasTableDraft = computed(() => store.tableDrafts.size > 0)
const activeAgent = computed(() => store.agent?.active)
const pendingAgent = computed(() => store.agent?.pending)
const projectNotice = computed(() => {
  if (activeAgent.value?.completed) return `${activeAgent.value.name} 已完成，可以收回编辑权`
  if (activeAgent.value) return `${activeAgent.value.name} 持有编辑权，当前只读`
  if (pendingAgent.value && hasDesktopController) {
    return `${pendingAgent.value.name} 请求编辑「${store.project.name}」`
  }
  if (store.agent && !hasDesktopController) return '桌面工程仅供查看'
  return ''
})

async function onAgentDecision(action, requestId) {
  try {
    await action(requestId)
  } catch (error) {
    ElMessage.error(error.message)
  }
}

onMounted(async () => {
  try {
    const windowApi = window.__TAURI__?.window?.getCurrentWindow()
    if (!windowApi) return
    await windowApi.isMaximized()
    desktopWindow.value = windowApi
    await nextTick()
    // 保证按钮已挂载，启动和授权失败时仍可用系统按钮关窗。
    if (!windowControls.value) {
      desktopWindow.value = null
      return
    }
    await windowApi.setDecorations(false)
  } catch (error) {
    desktopWindow.value = null
    console.warn('使用系统标题栏', error)
  }
})

const groupedItems = computed(() => {
  const groups = []
  for (const t of store.templates) {
    const items = store.project.items.filter(i => i.template_id === t.template_id)
    if (items.length) groups.push({ id: t.template_id, name: t.name, items })
  }
  // 工程里可能有模板已卸载的计算项
  const known = new Set(store.templates.map(t => t.template_id))
  const orphans = store.project.items.filter(i => !known.has(i.template_id))
  if (orphans.length) groups.push({ id: '?', name: '（模板未加载）', items: orphans })
  return groups
})

const loaderDetails = computed(() => store.loaderErrors.map(e => `${e.file}\n${e.error}`).join('\n\n'))

function templateLabel(template) {
  const deps = template.missing_deps?.join('、')
  return deps ? `${template.name}（缺依赖：${deps}）` : template.name
}

async function onOpenFile(ev) {
  const file = ev.target.files?.[0]
  ev.target.value = ''
  if (!file) return
  try {
    await openProjectFile(file)
    ElMessage.success(`已打开：${store.project.name}`)
  } catch (e) {
    ElMessage.error(`打开失败：${e.message}`)
  }
}

/** 打开工程：支持 FS Access 的浏览器用原生打开对话框（拿到可写句柄，保存可原地覆写） */
async function onOpenProject() {
  if (fsPickSupported) {
    try {
      const [handle] = await window.showOpenFilePicker({
        types: [PROJECT_FILE_TYPE],
      })
      await openProjectFile(handle)
      ElMessage.success(`已打开：${store.project.name}`)
    } catch (e) {
      if (e.name !== 'AbortError') ElMessage.error(`打开失败：${e.message}`)
    }
  } else {
    fileInput.value?.click()
  }
}

async function onSaveProject() {
  try {
    const name = await saveProjectAs()
    if (name) ElMessage.success(`已保存到 ${name}`)
    else ElMessage.success('工程文件已下载')
  } catch (e) {
    if (e.name !== 'AbortError') ElMessage.error(`保存失败：${e.message}`)
  }
}

async function onNewProject() {
  try {
    await ElMessageBox.confirm('新建工程将清空当前内容，继续？', '新建工程', { type: 'warning' })
    await newBlankProject()
  } catch (error) {
    if (error instanceof Error) ElMessage.error(`新建失败：${error.message}`)
  }
}

async function onExportProject() {
  try {
    const { skipped } = await exportProjectHtml()
    if (skipped.length) ElMessage.warning(`已导出其余项；未包含：${skipped.join('；')}`)
    else ElMessage.success('已导出 HTML')
  } catch (e) {
    ElMessage.error(e.message)
  }
}

function onExportMenu(command) {
  if (command === 'offline') {
    setOfflineExport(!store.pref.offlineExport)
  } else if (command === 'md') {
    exportProjectMd().then(({ skipped }) => {
      if (skipped.length) ElMessage.warning(`已导出其余项；未包含：${skipped.join('、')}（计算失败）`)
      else ElMessage.success('已导出 Markdown')
    }).catch(error => ElMessage.error(error.message))
  }
}

const THEME_NAMES = { notion: '雾蓝', paper: '素白', linen: '暖灰' }

async function onProjectMenu(command) {
  if (Object.hasOwn(THEME_NAMES, command)) {
    setTheme(command)
  } else if (command === 'new') {
    await onNewProject()
  } else if (command === 'open') {
    await onOpenProject()
  } else if (command === 'refresh') {
    try {
      await refreshTemplates()
      ElMessage.success('模板已刷新')
    } catch (error) {
      ElMessage.error(`刷新模板失败：${error.message}`)
    }
  }
}

async function onSelectTemplate(templateId, createDefault = true) {
  try {
    return await selectTemplate(templateId, createDefault)
  } catch (error) {
    ElMessage.error(`读取模板失败：${error.message}`)
    return false
  }
}

async function onAddItem(templateId) {
  if (!templateId || readOnly.value || hasTableDraft.value) return
  try {
    if (store.currentTemplateId !== templateId && !(await onSelectTemplate(templateId, false))) return
    if (hasTableDraft.value) return
    const item = await addItem(templateId)
    if (item?.id === store.activeItemId) compactView.value = 'parameters'
  } catch (error) {
    ElMessage.error(`添加计算项失败：${error.message}`)
  }
}

async function onPickItem(itemId) {
  if (hasTableDraft.value) {
    ElMessage.info('请先应用或取消表格中的修改')
    return
  }
  const item = store.project.items.find(item => item.id === itemId)
  if (!item) return
  if (store.schema?.template_id !== item.template_id && !(await onSelectTemplate(item.template_id, false))) return
  if (!store.project.items.includes(item) || hasTableDraft.value) return
  store.activeItemId = item.id
  compactView.value = 'parameters'
  setView('single')
}

function itemBadge(itemId) {
  if (store.staleIds.has(itemId) && !store.tableReviews.has(itemId)) {
    return { label: '模板已改', type: 'warning' }
  }
  return itemResultStatus(itemId)
}
</script>

<template>
  <el-config-provider :message="messageOptions">
    <div class="root">
      <header class="header" :class="{ 'desktop-header': desktopWindow }"
              :data-tauri-drag-region="desktopWindow ? '' : undefined">
        <div class="header-project" :data-tauri-drag-region="desktopWindow ? '' : undefined">
          <span class="brand" :data-tauri-drag-region="desktopWindow ? '' : undefined">Probatrix</span>
          <el-input v-model="store.project.name" class="proj-name" placeholder="工程名"
                    aria-label="工程名" :readonly="readOnly" @change="touch" />
          <el-dropdown trigger="click" @command="onProjectMenu">
            <el-button text>工程 <span class="menu-caret" aria-hidden="true" /></el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="new" :disabled="readOnly || hasTableDraft">新建工程</el-dropdown-item>
                <el-dropdown-item command="open" :disabled="readOnly || hasTableDraft">打开工程</el-dropdown-item>
                <el-dropdown-item command="refresh" :disabled="readOnly || hasTableDraft" divided>刷新模板</el-dropdown-item>
                <el-dropdown-item v-for="(name, key) in THEME_NAMES" :key="key" :command="key" :divided="key === 'notion'">
                  {{ store.pref.theme === key ? '✓ ' : '' }}{{ name }}配色
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
          <input ref="fileInput" type="file" :accept="PROJECT_FILE_SUFFIX" hidden @change="onOpenFile" />
        </div>
        <el-radio-group :model-value="store.viewMode" class="view-switch" aria-label="计算视图"
                        :data-mode="store.viewMode" :disabled="hasTableDraft" @change="setView">
          <el-radio-button value="single">单项</el-radio-button>
          <el-radio-button value="batch">批量</el-radio-button>
        </el-radio-group>
        <div class="header-actions" :data-tauri-drag-region="desktopWindow ? '' : undefined">
          <el-button text :disabled="readOnly || hasTableDraft" @click="onSaveProject">保存工程</el-button>
          <el-dropdown split-button trigger="click" class="export-btn"
                       @click="onExportProject" @command="onExportMenu">
            导出全部计算书
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="md">导出全部 Markdown</el-dropdown-item>
                <el-dropdown-item command="offline">
                  {{ store.pref.offlineExport ? '✓ ' : '' }}导出离线版（内嵌公式字体）
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
        <WindowControls v-if="desktopWindow" ref="windowControls" :window-api="desktopWindow" />
      </header>

      <div class="project-notice" :class="{ 'is-visible': projectNotice || store.saveError }">
        <span class="project-notice-text" role="status" :title="projectNotice">{{ projectNotice }}</span>
        <span v-if="store.saveError" class="project-notice-error" role="alert">{{ store.saveError }}</span>
        <template v-if="hasDesktopController">
          <el-button v-if="activeAgent" :loading="store.handingOff"
                     @click="onAgentDecision(revokeAgentEdit, activeAgent.id)">收回编辑权</el-button>
          <template v-else-if="pendingAgent">
            <el-button :loading="store.handingOff" :disabled="hasTableDraft"
                       @click="onAgentDecision(approveAgentEdit, pendingAgent.id)">允许编辑</el-button>
            <el-button :disabled="store.handingOff"
                       @click="onAgentDecision(revokeAgentEdit, pendingAgent.id)">拒绝</el-button>
          </template>
        </template>
      </div>

      <details v-if="store.loaderErrors.length" class="loader-notice">
        <summary>{{ store.loaderErrors.length }} 个模板文件加载失败</summary>
        <pre class="err-pre">{{ loaderDetails }}</pre>
      </details>

      <div class="body" :class="{ 'single-workspace': store.viewMode === 'single' }">
        <aside v-if="store.viewMode === 'single'" class="aside" aria-label="计算项">
          <div class="aside-head">
            <h2 class="aside-title">计算项</h2>
            <div class="compact-items">
              <span>计算项</span>
              <el-select :model-value="store.activeItemId" aria-label="选择计算项" placeholder="暂无计算项"
                         :disabled="hasTableDraft || !store.project.items.length" @change="onPickItem">
                <el-option-group v-for="g in groupedItems" :key="g.id" :label="g.name">
                  <el-option v-for="item in g.items" :key="item.id" :label="item.name" :value="item.id"
                             :disabled="g.id === '?'" />
                </el-option-group>
              </el-select>
            </div>
            <el-dropdown trigger="click" class="add-item" @command="onAddItem">
              <el-button :disabled="readOnly || hasTableDraft || !store.templates.length">
                ＋ 加一项 <span class="menu-caret" aria-hidden="true" />
              </el-button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item v-for="t in store.templates" :key="t.template_id" :command="t.template_id">
                    {{ templateLabel(t) }}
                  </el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
            <el-radio-group v-if="store.activeItemId" v-model="compactView" class="view-switch compact-switch"
                            aria-label="单项显示内容" :data-mode="compactView" :disabled="hasTableDraft">
              <el-radio-button value="parameters">参数</el-radio-button>
              <el-radio-button value="preview">预览</el-radio-button>
            </el-radio-group>
          </div>
          <div class="aside-scroll">
            <div v-for="g in groupedItems" :key="g.id" class="group">
              <div class="group-title">{{ g.name }}</div>
              <button v-for="item in g.items" :key="item.id" type="button" class="item-row"
                      :aria-current="item.id === store.activeItemId ? 'true' : undefined"
                      :disabled="hasTableDraft || g.id === '?'" @click="onPickItem(item.id)">
                <span class="item-name" :title="item.name">{{ item.name }}</span>
                <el-tag v-if="g.id !== '?'" size="small" :type="itemBadge(item.id).type">{{ itemBadge(item.id).label }}</el-tag>
              </button>
            </div>
          </div>
        </aside>

        <main class="main" aria-label="计算工作区">
          <SingleView v-if="store.viewMode === 'single' && store.activeItemId" :compact-view="compactView" />
          <BatchView v-else-if="store.viewMode === 'batch'" @open-item="onPickItem">
            <template #template>
              <label class="batch-template">
                模板
                <el-select :model-value="store.currentTemplateId" placeholder="选择模板" aria-label="批量模板"
                           :disabled="hasTableDraft" @change="onSelectTemplate">
                  <el-option v-for="t in store.templates" :key="t.template_id" :value="t.template_id" :label="templateLabel(t)" />
                </el-select>
              </label>
            </template>
          </BatchView>
          <el-empty v-else :description="readOnly ? '暂无计算项' : '从「加一项」选择计算模板'" />
        </main>
      </div>
    </div>
  </el-config-provider>
</template>

<style>
/* 工作台色组与界面令牌。纸面正文样式由 docstyle.py 提供。 */
:root {
  color-scheme: light;
  --cb-canvas: #e7edf4;
  --cb-topbar: #f7f9fc;
  --cb-side: #eef3f8;
  --cb-surface: #fbfcfe;
  --cb-surface-solid: #fff;
  --cb-preview: #e8edf3;
  --cb-text: #182637;
  --cb-text-2: #4b5d70;
  --cb-text-3: var(--cb-text-2);
  --cb-border: #d1dbe6;
  --cb-border-strong: #a6b6c7;
  --cb-input-border: #7e8fa3;
  --cb-accent: #2f5f8c;
  --cb-accent-soft: #dce8f4;
  --cb-hover: #eaf0f7;
  --cb-active: var(--cb-accent-soft);
  --cb-ok: #195a43;
  --cb-bad: #992923;
  --cb-warn: #755013;

  --cb-l2-bg: rgb(255 255 255 / 96%);
  --cb-l2-blur: 20px;
  --cb-l2-sat: 1.2;
  --cb-overlay: rgb(24 38 55 / 24%);
  --cb-glass-hi: rgb(255 255 255 / 75%);
  --cb-sh-near: 0 2px 8px rgb(30 58 92 / 8%);
  --cb-sh-far: 0 16px 40px rgb(30 58 92 / 11%);

  --cb-r-card: 24px;
  --cb-r-ctl: 12px;
  --cb-r-pill: 999px;
  --cb-panel-gap: 12px;
  --cb-panel-header: 68px;
  --cb-toolbar-control-height: 32px;
  --cb-font-display: "Segoe UI Variable Display", "Segoe UI", "Microsoft YaHei UI", system-ui, sans-serif;
  --cb-font-text: "Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", "PingFang SC", system-ui, sans-serif;
  --cb-font-num: "Cascadia Mono", Consolas, ui-monospace, monospace;

  --el-color-primary: var(--cb-accent);
  --el-color-primary-light-3: color-mix(in srgb, var(--cb-accent) 70%, white);
  --el-color-primary-light-5: color-mix(in srgb, var(--cb-accent) 50%, white);
  --el-color-primary-light-7: color-mix(in srgb, var(--cb-accent) 30%, white);
  --el-color-primary-light-8: color-mix(in srgb, var(--cb-accent) 20%, white);
  --el-color-primary-light-9: var(--cb-accent-soft);
  --el-color-primary-dark-2: color-mix(in srgb, var(--cb-accent) 88%, black);
  --el-color-success: var(--cb-ok);
  --el-color-success-light-9: #e3f1e9;
  --el-color-danger: var(--cb-bad);
  --el-color-danger-light-9: #f8e7e5;
  --el-color-warning: var(--cb-warn);
  --el-color-warning-light-9: #f6edd6;
  --el-color-error: var(--cb-bad);
  --el-color-error-light-9: var(--el-color-danger-light-9);
  --el-color-info: var(--cb-text-2);
  --el-color-info-light-9: var(--cb-side);
  --el-text-color-primary: var(--cb-text);
  --el-text-color-regular: var(--cb-text-2);
  --el-text-color-secondary: var(--cb-text-3);
  --el-text-color-placeholder: var(--cb-text-2);
  --el-border-color: var(--cb-border-strong);
  --el-border-color-light: var(--cb-border);
  --el-border-color-lighter: var(--cb-border);
  --el-fill-color: var(--cb-active);
  --el-fill-color-light: var(--cb-hover);
  --el-fill-color-lighter: var(--cb-side);
  --el-fill-color-blank: var(--cb-surface-solid);
  --el-bg-color: var(--cb-surface-solid);
  --el-bg-color-overlay: var(--cb-l2-bg);
  --el-bg-color-page: var(--cb-canvas);
  --el-border-radius-base: var(--cb-r-ctl);
  --el-font-size-base: 14px;
  --el-box-shadow: var(--cb-sh-near), var(--cb-sh-far);
  --el-box-shadow-light: var(--cb-sh-near);
}

:root[data-theme='paper'] {
  --cb-canvas: #e9ebee;
  --cb-topbar: #f9fafb;
  --cb-side: #f0f2f4;
  --cb-surface: #fcfcfd;
  --cb-preview: #eceef1;
  --cb-text: #202a35;
  --cb-text-2: #4f5965;
  --cb-border: #d4d9df;
  --cb-border-strong: #aab3be;
  --cb-input-border: #808d9b;
  --cb-hover: #edf1f4;
  --cb-active: #e3ebf2;
}

:root[data-theme='linen'] {
  --cb-canvas: #ebe7df;
  --cb-topbar: #faf8f3;
  --cb-side: #f2eee5;
  --cb-surface: #fdfbf7;
  --cb-preview: #eee9df;
  --cb-text: #292624;
  --cb-text-2: #5c5347;
  --cb-border: #ddd4c6;
  --cb-border-strong: #b9ab9a;
  --cb-input-border: #8c7e71;
  --cb-accent: #6e5030;
  --cb-accent-soft: #ebe0ce;
  --cb-hover: #f1ebdf;
}


*, *::before, *::after { box-sizing: border-box; }
html, body, #app { block-size: 100%; margin: 0; }
body { color: var(--cb-text); background: var(--cb-canvas); font: 14px/1.5 var(--cb-font-text); }
button:focus-visible, summary:focus-visible, [tabindex="0"]:focus-visible {
  outline: 2px solid var(--cb-accent);
  outline-offset: 2px;
}
.root {
  container: workbench / inline-size;
  display: flex;
  flex-direction: column;
  block-size: 100%;
  background: var(--cb-surface);
}

.header {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: center;
  gap: 12px;
  min-block-size: 52px;
  padding: 8px 16px;
  border-block-end: 1px solid var(--cb-border);
  background: linear-gradient(110deg, var(--cb-side), var(--cb-topbar) 64%);
}
.desktop-header { grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr) auto; }
.header-project, .header-actions { display: flex; align-items: center; gap: 8px; min-inline-size: 0; }
.header-project .el-dropdown { flex: none; }
.header-actions { justify-content: flex-end; }
.header-actions > * { flex: none; }
.header .el-button { font-size: 13px; }
.brand {
  flex: none;
  user-select: none;
  white-space: nowrap;
  font: 700 16px var(--cb-font-display);
}
.proj-name {
  inline-size: clamp(96px, 12cqi, 176px);
  min-inline-size: 0;
  padding-inline-start: 10px;
  border-inline-start: 1px solid var(--cb-border);
}
.proj-name .el-input__wrapper { background: transparent; box-shadow: none; }
.proj-name .el-input__inner { text-overflow: ellipsis; }
.menu-caret {
  display: inline-block;
  margin-inline-start: 6px;
  inline-size: 5px;
  block-size: 5px;
  border-inline-end: 1.5px solid currentColor;
  border-block-end: 1.5px solid currentColor;
  transform: translateY(-2px) rotate(45deg);
}

.project-notice { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 8px; }
.project-notice.is-visible, .loader-notice {
  padding: 4px 16px;
  background: var(--cb-topbar);
  border-block-end: 1px solid var(--cb-border);
}
.project-notice-text, .project-notice-error { min-inline-size: 0; overflow-wrap: anywhere; font-size: 13px; }
.project-notice-error, .loader-notice > summary { color: var(--cb-bad); }
.project-notice .el-button { flex: none; }
.project-notice .el-button + .el-button { margin-inline-start: 0; }
.loader-notice { font-size: 13px; }
.loader-notice > summary { cursor: pointer; }
.err-pre { max-block-size: min(180px, 24vh); overflow: auto; font-size: 12px; margin-block: 4px 0; }

.body { flex: 1; display: grid; grid-template: minmax(0, 1fr) / minmax(0, 1fr); min-block-size: 0; }
.single-workspace { grid-template-columns: 220px minmax(0, 1fr); }
.main { min-inline-size: 0; min-block-size: 0; }
.aside {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
  min-inline-size: 0;
  min-block-size: 0;
  border-inline-end: 1px solid var(--cb-border);
  background: var(--cb-side);
}
.aside-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-block-size: var(--cb-panel-header);
  padding: 10px 12px;
  border-block-end: 1px solid var(--cb-border);
}
.aside-title { margin: 0; font: 650 16px var(--cb-font-display); }
.aside-scroll { overflow: auto; overscroll-behavior: contain; scrollbar-gutter: stable; padding: 12px 8px; }
.group + .group { margin-block-start: 12px; }
.group-title { margin: 0 4px 8px; color: var(--cb-text-2); font-size: 12px; }
.item-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  inline-size: 100%;
  min-block-size: 38px;
  margin-block-end: 4px;
  padding: 6px 10px 6px 8px;
  border: 1px solid transparent;
  border-inline-start-width: 3px;
  border-radius: var(--cb-r-ctl);
  background: transparent;
  color: var(--cb-text);
  text-align: start;
  font: 600 13px var(--cb-font-num);
  cursor: pointer;
}
.item-row:hover:not(:disabled) { background: var(--cb-hover); }
.item-row[aria-current='true'] {
  border-color: var(--cb-border);
  border-inline-start-color: var(--cb-accent);
  background: var(--cb-active);
}
.item-row:disabled { cursor: default; }
.item-row .el-tag { flex: none; font-family: var(--cb-font-text); }
.item-name { min-inline-size: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.compact-items, .aside-head .compact-switch { display: none; }
.add-item { flex: none; }
.add-item .el-button { padding-inline: 9px; }
.batch-template { display: inline-flex; align-items: center; gap: 8px; color: var(--cb-text-2); font-size: 13px; }
.batch-template .el-select { inline-size: min(210px, 56cqi); }

.view-switch {
  position: relative;
  isolation: isolate;
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  flex: none;
  block-size: var(--cb-toolbar-control-height);
  padding: 2px;
  border: 1px solid var(--cb-border);
  border-radius: var(--cb-r-pill);
  background: var(--cb-side);
}
.view-switch::before {
  content: "";
  position: absolute;
  z-index: -1;
  inset: 2px auto 2px 2px;
  inline-size: calc(50% - 2px);
  border-radius: var(--cb-r-pill);
  background: var(--cb-surface-solid);
  box-shadow: 0 1px 2px var(--cb-border-strong);
  pointer-events: none;
  transition: transform 200ms cubic-bezier(.22, 1, .36, 1);
}
.view-switch:is([data-mode='batch'], [data-mode='preview'])::before { transform: translateX(100%); }
.view-switch .el-radio-button {
  --el-radio-button-checked-bg-color: transparent;
  --el-radio-button-checked-border-color: transparent;
  --el-radio-button-checked-text-color: var(--cb-accent);
  block-size: 100%;
}
.view-switch .el-radio-button .el-radio-button__inner {
  display: grid;
  place-items: center;
  block-size: 100%;
  padding: 0 12px;
  border: 0;
  border-radius: var(--cb-r-pill);
  background: transparent;
  color: var(--cb-text-2);
  font-size: 13px;
  font-weight: 600;
}
.view-switch .el-radio-button.is-active .el-radio-button__inner {
  color: var(--cb-accent);
  text-decoration: underline;
  text-decoration-thickness: 2px;
  text-underline-offset: 3px;
}
.view-switch .el-radio-button__original-radio:focus-visible + .el-radio-button__inner {
  outline: 2px solid var(--cb-accent);
  outline-offset: -1px;
}

@container workbench (width < 1280px) {
  .single-workspace { grid-template: auto minmax(0, 1fr) / minmax(0, 1fr); }
  .aside { grid-template-rows: auto; border-inline-end: 0; }
  .aside-head { justify-content: flex-start; flex-wrap: wrap; min-block-size: 0; padding-block: 6px; }
  .aside-title, .aside-scroll { display: none; }
  .compact-items { display: flex; align-items: center; gap: 8px; color: var(--cb-text-2); font-size: 13px; }
  .compact-items .el-select { inline-size: min(200px, 35cqi); }
}
@container workbench (width < 1072px) {
  .aside-head .compact-switch { display: grid; margin-inline-start: auto; }
}
@container workbench (width < 860px) {
  .header { grid-template-columns: minmax(0, 1fr) auto; gap: 6px 8px; padding-inline: 12px; }
  .desktop-header { grid-template-columns: minmax(0, 1fr) auto auto; }
  .desktop-header .window-controls { grid-area: 1 / 3; }
  .header-actions { grid-column: 1 / -1; justify-content: flex-start; }
}
@container workbench (width < 480px) {
  .brand { display: none; }
  .proj-name { padding-inline-start: 0; border-inline-start: 0; }
  .compact-items > span { display: none; }
  .compact-items .el-select { inline-size: min(140px, 37cqi); }
  .aside-head .compact-switch { margin-inline-start: 0; }
}

/* Element Plus 控件共享工作台颜色，强调焦点与可编辑边界。 */
.el-input__wrapper, .el-select__wrapper, .el-textarea__inner {
  background: var(--cb-surface-solid);
  border-radius: var(--cb-r-ctl);
  box-shadow: 0 0 0 1px var(--cb-input-border) inset;
}
.el-input__wrapper.is-focus, .el-select__wrapper.is-focused, .el-textarea__inner:focus {
  box-shadow: 0 0 0 1px var(--cb-accent) inset, 0 0 0 2px var(--cb-accent-soft);
}
.proj-name .el-input__wrapper.is-focus { box-shadow: 0 0 0 1px var(--cb-accent) inset; }
.el-input__inner { font-variant-numeric: tabular-nums; }
.el-input-number .el-input__inner { font-family: var(--cb-font-num); text-align: start; }
.el-button {
  --el-button-bg-color: var(--cb-surface-solid);
  --el-button-border-color: var(--cb-border);
  --el-button-hover-bg-color: var(--cb-hover);
  --el-button-hover-border-color: var(--cb-border-strong);
  --el-button-active-bg-color: var(--cb-active);
  --el-button-active-border-color: var(--cb-border-strong);
  --el-button-text-color: var(--cb-text);
  --el-button-hover-text-color: var(--cb-text);
  --el-button-active-text-color: var(--cb-text);
  border-radius: var(--cb-r-pill);
  font-weight: 600;
}
.el-button.is-text, .el-button.is-link { background: transparent; }
.el-button.is-text:not(.is-disabled):hover, .el-button.is-link:not(.is-disabled):hover { background: var(--cb-hover); }
.el-button--primary:is(.is-text, .is-link):not(.is-disabled) { color: var(--cb-accent); }
.el-button--danger:not(.is-disabled) { color: var(--cb-bad); }
.el-button-group .el-button:first-child { border-radius: var(--cb-r-pill) 0 0 var(--cb-r-pill); }
.el-button-group .el-button:last-child { border-radius: 0 var(--cb-r-pill) var(--cb-r-pill) 0; }
.el-tag { border: 0; border-radius: var(--cb-r-pill); font-weight: 600; }
.el-switch__core { border-radius: var(--cb-r-pill); }
.el-checkbox__inner { border-radius: 4px; }

/* 固定列覆盖横向滚动内容，表头、单元格和悬停态均采用实色。 */
.el-table {
  --el-table-border-color: var(--cb-border);
  --el-table-header-bg-color: var(--cb-side);
  --el-table-header-text-color: var(--cb-text);
  --el-table-row-hover-bg-color: var(--cb-hover);
  --el-table-tr-bg-color: var(--cb-surface-solid);
  --el-table-bg-color: var(--cb-surface-solid);
  font-size: 13px;
}
.el-table :is(th, td).el-table__cell { font-variant-numeric: tabular-nums; }
.el-table td.el-table__cell:is(.el-table-fixed-column--left, .el-table-fixed-column--right) {
  background: var(--cb-surface-solid);
}
.el-table th.el-table__cell:is(.el-table-fixed-column--left, .el-table-fixed-column--right) {
  background: var(--cb-side);
}
.el-table__body tr:is(:hover, :focus-within, .hover-row) > td.el-table__cell:is(.el-table-fixed-column--left, .el-table-fixed-column--right) {
  background: var(--cb-hover);
}

.el-popper.is-light, .el-dropdown__popper, .el-select__popper, .el-dialog, .el-message-box, .el-message {
  background: var(--cb-l2-bg);
  backdrop-filter: blur(var(--cb-l2-blur)) saturate(var(--cb-l2-sat));
  border: 1px solid var(--cb-border);
  box-shadow: var(--cb-sh-near), var(--cb-sh-far);
}
.el-popper.is-light .el-popper__arrow::before { background: var(--cb-l2-bg); border-color: var(--cb-border); }
.el-popper.is-light, .el-dropdown__popper, .el-select__popper { border-radius: var(--cb-r-ctl); }
.el-dropdown-menu__item, .el-select-dropdown__item { border-radius: var(--cb-r-pill); margin-inline: 4px; }
.el-overlay { background: var(--cb-overlay); }
.el-dialog, .el-message-box { border-radius: var(--cb-r-card); }
.el-dialog__title, .el-message-box__title { font: 650 16px var(--cb-font-display); }
.el-message { border-radius: var(--cb-r-pill); }

@media (forced-colors: active) {
  :root, :root[data-theme='linen'] { --cb-accent: Highlight; --cb-input-border: ButtonText; }
  .el-input__wrapper, .el-select__wrapper, .el-textarea__inner { outline: 1px solid ButtonText; outline-offset: -1px; }
  .el-input__wrapper.is-focus, .el-select__wrapper.is-focused, .el-textarea__inner:focus { outline: 2px solid Highlight; }
}
@media (prefers-reduced-motion: reduce) {
  .view-switch::before { transition: none; }
}
</style>
