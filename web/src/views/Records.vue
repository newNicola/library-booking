<template>
  <div class="records-page">
    <header class="page-header">
      <h1>我的预约</h1>
      <p>只显示当天的预约，可取消</p>
    </header>

    <section v-if="violation" class="card violation-card">
      <div class="violation-item">
        <span>累计违章</span><b>{{ violation.violatedCount }} 次</b>
      </div>
      <div class="violation-item">
        <span>剩余可违章</span><b>{{ violation.remainCount }} 次</b>
      </div>
    </section>

    <section class="card">
      <div class="card-title row-between">
        <span>{{ dateLabel }} 的预约</span>
        <el-button link type="primary" :loading="loading" @click="loadRecords">刷新</el-button>
      </div>
      <div class="chip-row">
        <button
          v-for="d in dates" :key="d.value"
          class="chip" :class="{ active: d.value === date }"
          @click="selectDate(d.value)"
        >
          <span class="chip-main">{{ d.label }}</span>
          <span class="chip-sub">{{ d.weekday }}</span>
        </button>
      </div>
    </section>

    <div v-if="loading" class="empty">正在加载…</div>
    <div v-else-if="!records.length" class="empty card">这天没有预约记录</div>
    <section v-else class="card record-list">
      <div v-for="r in records" :key="r.WID" class="record">
        <div class="record-main">
          <div class="record-seat">{{ r.SEAT_DISPLAY || r.FLOOR_DISPLAY }}</div>
          <div class="record-time">{{ formatTime(r.BEGINNING_DATE) }} – {{ formatTime(r.ENDING_DATE) }}</div>
          <div class="record-meta">
            <el-tag v-if="r.IS_CANCELLED === '是'" type="info" size="small">已取消</el-tag>
            <el-tag v-else-if="r.IS_VIOLATED === '是'" type="danger" size="small">违章</el-tag>
            <el-tag v-else type="success" size="small">已预约</el-tag>
          </div>
        </div>
        <el-button
          v-if="r.IS_CANCELLED !== '是'"
          type="danger" plain size="small" :loading="cancelling === r.WID"
          @click="cancel(r)"
        >
          取消
        </el-button>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getRecords, cancelBooking, getViolations } from '../api'

const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']

const dates = computed(() => {
  const out = []
  const now = new Date()
  for (let i = 0; i < 4; i++) {
    const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() + i)
    const value = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
    out.push({
      value,
      label: i === 0 ? '今天' : `${d.getMonth() + 1}/${d.getDate()}`,
      weekday: WEEKDAYS[d.getDay()],
    })
  }
  return out
})

const date = ref('')
const dateLabel = computed(() => dates.value.find((d) => d.value === date.value)?.label || date.value)
const records = ref([])
const violation = ref(null)
const loading = ref(false)
const cancelling = ref('')

function formatTime(value) {
  if (!value) return ''
  const parts = String(value).split(' ')
  return parts[1] ? parts[1].slice(0, 5) : value
}

function selectDate(value) {
  date.value = value
  loadRecords()
}

async function loadRecords() {
  if (!date.value) return
  loading.value = true
  try {
    const data = await getRecords(date.value)
    records.value = data.rows || []
  } finally {
    loading.value = false
  }
}

async function loadViolations() {
  try {
    violation.value = await getViolations()
  } catch {
    violation.value = null
  }
}

async function cancel(record) {
  try {
    await ElMessageBox.confirm(
      `${formatTime(record.BEGINNING_DATE)} – ${formatTime(record.ENDING_DATE)} ${record.SEAT_DISPLAY || ''}`,
      '确认取消这条预约？',
      { confirmButtonText: '确认取消', cancelButtonText: '不取消', type: 'warning' },
    )
  } catch {
    return
  }
  cancelling.value = record.WID
  try {
    const seatNum = (record.SEAT_DISPLAY || '').split(' ').pop() || ''
    await cancelBooking({
      wid: record.WID,
      ending_date: record.ENDING_DATE,
      date: date.value,
      seat_num: seatNum,
    })
    ElMessage.success('已取消')
    loadRecords()
  } finally {
    cancelling.value = ''
  }
}

onMounted(() => {
  date.value = dates.value[0]?.value || ''
  loadRecords()
  loadViolations()
})
</script>

<style scoped>
.records-page { max-width: 560px; margin: 0 auto; padding: 20px 16px 110px; }
.page-header h1 { font-size: 22px; margin: 0 0 4px; }
.page-header p { font-size: 13px; color: #8a8f99; margin: 0 0 16px; }
.card {
  background: #fff; border-radius: 16px; padding: 16px;
  margin-bottom: 12px; box-shadow: 0 1px 4px rgba(0, 0, 0, 0.04);
}
.card-title { font-size: 14px; font-weight: 600; margin-bottom: 12px; color: #303133; }
.row-between { display: flex; justify-content: space-between; align-items: center; }
.violation-card { display: flex; gap: 24px; }
.violation-item { font-size: 13px; color: #909399; }
.violation-item b { color: #303133; margin-left: 6px; }
.chip-row { display: flex; gap: 8px; flex-wrap: wrap; }
.chip {
  border: 1px solid #dcdfe6; background: #fff; border-radius: 12px;
  padding: 8px 12px; font-size: 14px; color: #303133; cursor: pointer;
  display: flex; flex-direction: column; align-items: center; min-width: 64px;
}
.chip-main { font-weight: 600; }
.chip-sub { font-size: 11px; color: #909399; margin-top: 2px; }
.chip.active { border-color: #2f6fed; background: #eaf1fe; color: #2f6fed; }
.chip.active .chip-sub { color: #2f6fed; }
.empty { text-align: center; color: #909399; font-size: 13px; padding: 20px 0; }
.record-list { padding: 8px 16px; }
.record {
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding: 12px 0; border-bottom: 1px solid #f0f2f5;
}
.record:last-child { border-bottom: none; }
.record-seat { font-size: 15px; font-weight: 600; }
.record-time { font-size: 13px; color: #606266; margin-top: 4px; }
.record-meta { margin-top: 6px; }
</style>
