<template>
  <el-card>
    <template #header>
      <div class="filter-bar">
        <span>用户活动</span>
        <div class="filters">
          <el-input v-model="query.user_id" placeholder="按学号筛选" clearable style="width: 160px" />
          <el-select v-model="query.action" placeholder="动作" clearable style="width: 140px">
            <el-option label="登录" value="login" />
            <el-option label="退出" value="logout" />
            <el-option label="预约" value="book" />
            <el-option label="取消" value="cancel" />
          </el-select>
          <el-button type="primary" @click="search">查询</el-button>
        </div>
      </div>
    </template>

    <el-table :data="rows" stripe v-loading="loading" height="520">
      <el-table-column prop="created_at" label="时间" width="170" />
      <el-table-column prop="user_id" label="学号" min-width="130" />
      <el-table-column label="动作" width="100">
        <template #default="{ row }">
          <el-tag :type="actionTag(row.action)">{{ actionLabel(row.action) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="detail" label="详情" min-width="220" />
      <el-table-column prop="source" label="来源" width="80" />
    </el-table>

    <div class="pager">
      <el-pagination background layout="prev, pager, next, total" :total="total"
        :page-size="query.page_size" :current-page="query.page" @current-change="onPage" />
    </div>
  </el-card>
</template>

<script setup>
import { reactive, ref, onMounted } from 'vue'
import { getActivities } from '../api'

const ACTION_LABELS = { login: '登录', logout: '退出', book: '预约', cancel: '取消' }
const ACTION_TAGS = { login: 'success', logout: 'info', book: 'primary', cancel: 'warning' }

const rows = ref([])
const total = ref(0)
const loading = ref(false)
const query = reactive({ page: 1, page_size: 20, user_id: '', action: '' })

onMounted(load)

function actionLabel(action) {
  return ACTION_LABELS[action] || action
}

function actionTag(action) {
  return ACTION_TAGS[action] || 'info'
}

async function load() {
  loading.value = true
  try {
    const params = { page: query.page, page_size: query.page_size }
    if (query.user_id) params.user_id = query.user_id
    if (query.action) params.action = query.action
    const data = await getActivities(params)
    rows.value = data.rows
    total.value = data.total
  } finally {
    loading.value = false
  }
}

function search() {
  query.page = 1
  load()
}

function onPage(p) {
  query.page = p
  load()
}
</script>

<style scoped>
.filter-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}
.filters {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.pager {
  margin-top: 12px;
  display: flex;
  justify-content: flex-end;
}
</style>
