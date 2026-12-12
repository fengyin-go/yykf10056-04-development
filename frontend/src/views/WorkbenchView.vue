<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button v-if="!meta.readOnly" class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="meta.readOnly" class="notice" data-testid="read-only-note">
      该台账由现场动作自动记账，不能手工登记；请到“施肥记录”或“农技交接”办理。
    </div>

    <dialog v-if="pendingAction" class="modal-backdrop" data-testid="action-modal">
      <form class="modal" @submit.prevent="submitAction">
        <h3>{{ pendingAction.action }} · {{ pendingAction.row.id }}</h3>
        <p class="page-desc">{{ actionHint(pendingAction.action) }}</p>
        <label v-for="field in actionFields(pendingAction.action)" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="actionValues[field]" :data-testid="`action-input-${field}`" />
        </label>
        <p v-if="actionMessage" class="error-text" data-testid="action-message">{{ actionMessage }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="pendingAction = null">取消</button>
          <button class="btn primary" data-testid="submit-action" type="submit" :disabled="acting">
            {{ acting ? '提交中…' : '确认提交' }}
          </button>
        </div>
      </form>
    </dialog>

    <div v-if="showWorkPanel" class="work-panel" data-testid="handover-work">
      <h3>作业入口核对</h3>
      <p class="page-desc">
        按经办人查交接单覆盖、但还没落到实际办理的作业；这里只核对在等哪笔交回或实用回执，不发执行资格。
      </p>
      <form class="filter-bar" @submit.prevent="fetchWork">
        <label class="filter-item">
          <span>经办人</span>
          <input v-model="workOperator" data-testid="work-operator" placeholder="经办人姓名" />
        </label>
        <label class="filter-item">
          <span>核对时刻</span>
          <input v-model="workAt" data-testid="work-at" placeholder="2026-12-12 14:00:00" />
        </label>
        <button class="btn" data-testid="work-query" type="submit">核对待办</button>
      </form>
      <pre v-if="workResult" class="cross-result" data-testid="work-result">{{ formatJson(workResult) }}</pre>
    </div>

    <div v-if="showHandoverPending" class="work-panel" data-testid="handover-pending">
      <h3>交接清单待办</h3>
      <p class="page-desc">同一田块里已被别人领走的作业不能再办，没被办理的待办可以实际接手。</p>
      <form class="filter-bar" @submit.prevent="fetchPending">
        <label class="filter-item">
          <span>交接单编号</span>
          <input v-model="pendingHandoverId" data-testid="pending-handover" placeholder="交接单 id" />
        </label>
        <button class="btn" data-testid="pending-query" type="submit">读取待办</button>
      </form>
      <pre v-if="pendingResult" class="cross-result" data-testid="pending-result">{{ formatJson(pendingResult) }}</pre>
    </div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>

    <div v-if="crossLinks.length" class="cross-module">
      <h3>跨模块联动</h3>
      <div class="cross-grid">
        <article v-for="link in crossLinks" :key="link.label" class="cross-card">
          <h4>{{ link.label }}</h4>
          <button class="btn small" data-testid="cross-fetch" type="button" @click="fetchCrossData(link.endpoint)">
            加载数据
          </button>
        </article>
      </div>
      <pre v-if="crossResult" class="cross-result" data-testid="cross-result">{{ formattedResult }}</pre>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  loadHandoverPending,
  loadHandoverWork,
  moduleMeta,
  runAction as applyAction,
  CROSS_MODULE_MAP,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const pendingAction = ref<{ action: string; row: EntryRow } | null>(null)
const actionValues = ref<Record<string, string>>({})
const actionMessage = ref('')
const acting = ref(false)
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  const fields = meta.actionInputs?.[action] || []
  if (!fields.length) {
    await sendAction(action, row, {})
    return
  }
  actionValues.value = Object.fromEntries(fields.map((field) => [field, '']))
  actionMessage.value = ''
  pendingAction.value = { action, row }
}

async function sendAction(action: string, row: EntryRow, values: Record<string, string>) {
  acting.value = true
  errorMessage.value = ''
  actionMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action, values)
    if (!result.ok) {
      actionMessage.value = result.message
      throw new Error(result.message)
    }
    actionMessage.value = result.message
    pendingAction.value = null
    await reload()
  } catch (error) {
    actionMessage.value = error instanceof Error ? error.message : '操作失败'
    errorMessage.value = actionMessage.value
  } finally {
    acting.value = false
  }
}

async function submitAction() {
  if (!pendingAction.value) return
  const values = Object.fromEntries(
    Object.entries(actionValues.value).filter(([, value]) => String(value).trim() !== ''),
  )
  await sendAction(pendingAction.value.action, pendingAction.value.row, values)
}

function actionFields(action: string): string[] {
  return meta.actionInputs?.[action] || []
}

function actionHint(action: string): string {
  if (action === '现场办理') return '写明实际经办人；如果是凭交接单接手，填上班办理凭证号，再提交领取现场办理。'
  if (action === '交回待用料') return '只有握有该办理资格的人能交回；说明料袋去向，并确认没有实际使用。'
  if (action === '实用回执') return '实际用量按公斤填写；已经确认过的结果会按原时间、原用量返回，不会被重提改写。'
  if (action === '接班办理') return '交班人写明交接覆盖的田块编号和接班时刻，生成接班办理凭证。'
  if (action === '作废接班人凭证') return '凭证作废后不能再用来办理，但台账保留失效原因供追溯。'
  return '提交后由后端核对现场资格。'
}

// ---- 作业入口核对 / 交接清单 ----
const showWorkPanel = computed(() => meta.key === 'handover' || meta.key === 'fertilize')
const showHandoverPending = computed(() => meta.key === 'handover')
const workOperator = ref('')
const workAt = ref('')
const workResult = ref<Record<string, unknown> | null>(null)
const pendingHandoverId = ref('')
const pendingResult = ref<Record<string, unknown> | null>(null)

function formatJson(value: Record<string, unknown>): string {
  return JSON.stringify(value, null, 2)
}

async function fetchWork() {
  errorMessage.value = ''
  try {
    workResult.value = await loadHandoverWork(workOperator.value.trim(), workAt.value.trim() || undefined)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '交接待办读取失败'
  }
}

async function fetchPending() {
  errorMessage.value = ''
  try {
    pendingResult.value = await loadHandoverPending(Number(pendingHandoverId.value))
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '交接清单读取失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)

// ---- 跨模块联动 ----
import { request } from '@/api/client'

const crossLinks = CROSS_MODULE_MAP[props.moduleKey] || []
const crossResult = ref<Record<string, unknown> | null>(null)

const formattedResult = computed(() => {
  if (!crossResult.value) return ''
  return JSON.stringify(crossResult.value, null, 2)
})

async function fetchCrossData(endpoint: string) {
  errorMessage.value = ''
  try {
    const id = rows.value.length > 0 ? String(rows.value[0].id) : '1'
    let url = `/api/business/${endpoint}`
    if (!endpoint.includes('dashboard') && !endpoint.includes('freeze') && !endpoint.includes('hold-plan')) {
      url = `${url}/${id}`
    }
    const response = await request(url)
    if (!response.ok) throw new Error('跨模块数据加载失败')
    crossResult.value = await response.json()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '跨模块查询失败'
  }
}
</script>
