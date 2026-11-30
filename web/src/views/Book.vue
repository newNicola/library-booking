<template>
  <div class="book-page">
    <header class="page-header">
      <h1>预约座位</h1>
      <p>东校区数字化图书馆 · 提前 3 天放号</p>
    </header>

    <!-- 日期 -->
    <section class="card">
      <div class="card-title">日期</div>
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

    <!-- 时段 -->
    <section class="card">
      <div class="card-title">时段</div>
      <div class="chip-row slot-row">
        <button
          v-for="s in slots" :key="s.label"
          class="chip slot-chip" :class="{ active: s.label === slotLabel, disabled: s.past }"
          :disabled="s.past"
          @click="selectSlot(s)"
        >
          {{ s.label }}
        </button>
      </div>
    </section>

    <!-- 楼层 / 分区 -->
    <section class="card">
      <div class="card-title">位置</div>
      <div class="select-row">
        <el-select v-model="floorNum" placeholder="楼层" size="large" @change="onFloorChange" :loading="floorsLoading">
          <el-option v-for="f in floors" :key="f.WID + f.FLOOR_NUM" :label="f.FLOOR_NUM" :value="f.FLOOR_NUM" />
        </el-select>
        <el-select v-model="partitionWid" placeholder="分区" size="large" @change="onPartitionChange" :loading="subFloorsLoading">
          <el-option v-for="p in subFloors" :key="p.WID" :label="p.FLOOR_NUM" :value="p.WID" />
        </el-select>
      </div>
    </section>

    <!-- 座位 -->
    <section class="card">
      <div class="card-title row-between">
        <span>座位 <em v-if="seats.length">（{{ availableCount }} 个空闲）</em></span>
        <el-button link type="primary" :loading="seatsLoading" @click="loadSeats">刷新</el-button>
      </div>
      <div v-if="seatsLoading" class="empty">正在加载座位…</div>
      <div v-else-if="!seats.length" class="empty">该时段暂无座位数据，换个时段或分区试试</div>
      <div v-else class="seat-grid">
        <button
          v-for="s in seats" :key="s.WID"
          class="seat" :class="{ selected: s.WID === selectedSeat?.WID, busy: !s.available }"
          :disabled="!s.available"
          @click="selectedSeat = s"
        >
          {{ s.SEAT_NUM }}
        </button>
      </div>
    </section>

    <!-- 底部确认栏 -->
    <div class="book-bar">
      <div class="book-summary">
        <div v-if="selectedSeat">{{ dateLabel }} {{ slotLabel }}</div>
        <div v-if="selectedSeat" class="book-seat">{{ partitionName }} · {{ selectedSeat.SEAT_NUM }}</div>
        <div v-else>请先选择一个空闲座位</div>
      </div>
      <el-button type="primary" size="large" :disabled="!selectedSeat" :loading="booking" @click="confirmBook">
        预约
      </el-button>
    </div>

    <!-- 首次预约补资料 -->
    <el-dialog v-model="profileDialog" title="完善预约资料" width="88%" :close-on-click-modal="false">
      <p class="dialog-hint">首次预约需要姓名与院系，用于向图书馆提交预约，只需填一次。</p>
      <el-form>
        <el-form-item label="姓名">
          <el-input v-model="profileForm.userName" placeholder="如：张三" size="large" />
        </el-form-item>
        <el-form-item label="院系">
          <el-input v-model="profileForm.deptName" placeholder="如：信息科学技术学院" size="large" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="profileDialog = false">取消</el-button>
        <el-button type="primary" :loading="booking" @click="bookWithProfile">确认预约</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getFloors, getSubFloors, getSeats, bookSeat } from '../api'

const router = useRouter()

const SLOT_DEFS = [
  { label: '08:00-09:59', begin: '08:00', end: '09:59' },
  { label: '10:00-11:59', begin: '10:00', end: '11:59' },
  { label: '12:30-14:29', begin: '12:30', end: '14:29' },
  { label: '14:30-16:19', begin: '14:30', end: '16:19' },
  { label: '16:20-18:19', begin: '16:20', end: '18:19' },
  { label: '18:20-20:19', begin: '18:20', end: '20:19' },
  { label: '20:20-22:00', begin: '20:20', end: '22:00' },
]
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
const slotLabel = ref('08:00-09:59')
const slots = computed(() => {
  const now = new Date()
  const isToday = date.value === dates.value[0]?.value
  return SLOT_DEFS.map((s) => {
    let past = false
    if (isToday) {
      const [h, m] = s.end.split(':').map(Number)
      const endTime = new Date(now.getFullYear(), now.getMonth(), now.getDate(), h, m)
      past = endTime <= now
    }
    return { ...s, past }
  })
})
const selectedSlot = computed(() => slots.value.find((s) => s.label === slotLabel.value) || SLOT_DEFS[0])

const floors = ref([])
const floorsLoading = ref(false)
const floorNum = ref('')
const placeWid = ref('')
const subFloors = ref([])
const subFloorsLoading = ref(false)
const partitionWid = ref('')
const partitionName = computed(() => subFloors.value.find((p) => p.WID === partitionWid.value)?.FLOOR_NUM || '')
const seats = ref([])
const seatsLoading = ref(false)
const availableCount = computed(() => seats.value.filter((s) => s.available).length)
const selectedSeat = ref(null)
const booking = ref(false)
const profileDialog = ref(false)
const profileForm = reactive({ userName: '', deptName: '' })
const dateLabel = computed(() => dates.value.find((d) => d.value === date.value)?.label || date.value)

function selectDate(value) {
  date.value = value
  selectedSeat.value = null
  loadSeats()
}

function selectSlot(s) {
  slotLabel.value = s.label
  selectedSeat.value = null
  loadSeats()
}

async function loadFloors() {
  floorsLoading.value = true
  try {
    const data = await getFloors()
    floors.value = data.rows || []
    if (floors.value.length) {
      const preferred = floors.value.find((f) => f.FLOOR_NUM === '三层') || floors.value[0]
      floorNum.value = preferred.FLOOR_NUM
      placeWid.value = preferred.PLACE_WID
      await loadSubFloors()
    }
  } finally {
    floorsLoading.value = false
  }
}

async function onFloorChange() {
  const floor = floors.value.find((f) => f.FLOOR_NUM === floorNum.value)
  if (floor) placeWid.value = floor.PLACE_WID
  selectedSeat.value = null
  await loadSubFloors()
}

async function loadSubFloors() {
  if (!placeWid.value || !date.value) return
  subFloorsLoading.value = true
  try {
    const data = await getSubFloors(placeWid.value, date.value)
    subFloors.value = data.rows || []
    if (subFloors.value.length) {
      const preferred = subFloors.value.find((p) => p.FLOOR_NUM === '三层-东区-C区') || subFloors.value[0]
      partitionWid.value = preferred.WID
      await loadSeats()
    } else {
      seats.value = []
    }
  } finally {
    subFloorsLoading.value = false
  }
}

async function onPartitionChange() {
  selectedSeat.value = null
  await loadSeats()
}

async function loadSeats() {
  if (!placeWid.value || !partitionWid.value || !date.value) return
  seatsLoading.value = true
  try {
    const data = await getSeats({
      place_wid: placeWid.value,
      floor_num: partitionName.value,
      date: date.value,
      begin: selectedSlot.value.begin,
      end: selectedSlot.value.end,
    })
    seats.value = (data.rows || []).slice().sort((a, b) => a.SEAT_NUM.localeCompare(b.SEAT_NUM, 'zh-CN'))
    if (selectedSeat.value && !seats.value.some((s) => s.WID === selectedSeat.value.WID && s.available)) {
      selectedSeat.value = null
    }
  } finally {
    seatsLoading.value = false
  }
}

function buildBookPayload() {
  return {
    place_wid: placeWid.value,
    floor_wid: partitionWid.value,
    floor_num: partitionName.value,
    place_name: partitionName.value,
    seat_wid: selectedSeat.value.WID,
    seat_num: selectedSeat.value.SEAT_NUM,
    date: date.value,
    begin: selectedSlot.value.begin,
    end: selectedSlot.value.end,
    user_name: profileForm.userName,
    dept_name: profileForm.deptName,
  }
}

async function confirmBook() {
  if (!selectedSeat.value) return
  try {
    await ElMessageBox.confirm(
      `${dateLabel.value} ${slotLabel.value}\n${partitionName.value} · ${selectedSeat.value.SEAT_NUM}`,
      '确认预约',
      { confirmButtonText: '确认预约', cancelButtonText: '再想想' },
    )
  } catch {
    return
  }
  await doBook()
}

async function doBook() {
  booking.value = true
  try {
    const data = await bookSeat(buildBookPayload())
    ElMessage.success(data.msg || '预约成功')
    router.push('/records')
  } catch (err) {
    if (err.response?.data?.status === 'need_profile') {
      profileDialog.value = true
    }
  } finally {
    booking.value = false
  }
}

async function bookWithProfile() {
  if (!profileForm.userName) {
    ElMessage.warning('请填写姓名')
    return
  }
  profileDialog.value = false
  await doBook()
}

onMounted(() => {
  date.value = dates.value[0]?.value || ''
  loadFloors()
})
</script>

<style scoped>
.book-page { max-width: 560px; margin: 0 auto; padding: 20px 16px 110px; }
.page-header h1 { font-size: 22px; margin: 0 0 4px; }
.page-header p { font-size: 13px; color: #8a8f99; margin: 0 0 16px; }
.card {
  background: #fff; border-radius: 16px; padding: 16px;
  margin-bottom: 12px; box-shadow: 0 1px 4px rgba(0, 0, 0, 0.04);
}
.card-title { font-size: 14px; font-weight: 600; margin-bottom: 12px; color: #303133; }
.card-title em { font-style: normal; font-weight: 400; color: #67c23a; font-size: 12px; }
.row-between { display: flex; justify-content: space-between; align-items: center; }
.chip-row { display: flex; gap: 8px; flex-wrap: wrap; }
.slot-row { gap: 8px; }
.chip {
  border: 1px solid #dcdfe6; background: #fff; border-radius: 12px;
  padding: 8px 12px; font-size: 14px; color: #303133; cursor: pointer;
  display: flex; flex-direction: column; align-items: center; min-width: 64px;
}
.chip-main { font-weight: 600; }
.chip-sub { font-size: 11px; color: #909399; margin-top: 2px; }
.chip.active { border-color: #2f6fed; background: #eaf1fe; color: #2f6fed; }
.chip.active .chip-sub { color: #2f6fed; }
.chip.disabled { opacity: 0.4; cursor: not-allowed; }
.slot-chip { min-width: 0; flex: 1 1 30%; padding: 10px 4px; font-size: 13px; }
.select-row { display: flex; gap: 10px; }
.select-row .el-select { flex: 1; }
.seat-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }
.seat {
  border: 1px solid #dcdfe6; background: #fff; border-radius: 10px;
  padding: 12px 2px; font-size: 13px; color: #303133; cursor: pointer;
}
.seat.selected { border-color: #2f6fed; background: #2f6fed; color: #fff; font-weight: 600; }
.seat.busy { background: #f0f2f5; color: #c0c4cc; border-color: #ebeef5; cursor: not-allowed; }
.empty { text-align: center; color: #909399; font-size: 13px; padding: 20px 0; }
.book-bar {
  position: fixed; left: 0; right: 0; bottom: 56px;
  max-width: 560px; margin: 0 auto; padding: 12px 16px;
  background: rgba(255, 255, 255, 0.96); backdrop-filter: blur(8px);
  border-top: 1px solid #ebeef5;
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
}
.book-summary { font-size: 13px; color: #606266; line-height: 1.5; }
.book-seat { font-weight: 600; color: #303133; }
.dialog-hint { font-size: 13px; color: #909399; margin: 0 0 12px; line-height: 1.6; }
</style>
