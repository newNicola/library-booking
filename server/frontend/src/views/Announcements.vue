<template>
  <el-card>
    <template #header>
      <div class="filter-bar">
        <span>公告管理</span>
        <el-button type="primary" @click="openAdd">发布公告</el-button>
      </div>
    </template>

    <el-table :data="rows" stripe v-loading="loading">
      <el-table-column prop="title" label="标题" min-width="220" />
      <el-table-column label="状态" width="90">
        <template #default="{ row }">
          <el-tag :type="row.is_published ? 'success' : 'info'">{{ row.is_published ? '已发布' : '未发布' }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="created_at" label="发布时间" width="170" />
      <el-table-column prop="created_by" label="发布人" width="100" />
      <el-table-column label="操作" width="200" fixed="right">
        <template #default="{ row }">
          <el-button v-if="row.is_published" link type="warning" @click="togglePublish(row, false)">下线</el-button>
          <el-button v-else link type="success" @click="togglePublish(row, true)">发布</el-button>
          <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
          <el-button link type="danger" @click="remove(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>

    <div class="pager">
      <el-pagination background layout="prev, pager, next, total" :total="total"
        :page-size="pageSize" :current-page="page" @current-change="onPage" />
    </div>

    <el-dialog v-model="dialogVisible" :title="editing ? '编辑公告' : '发布公告'" width="560px">
      <el-form label-width="80px">
        <el-form-item label="标题">
          <el-input v-model="form.title" placeholder="公告标题" />
        </el-form-item>
        <el-form-item label="内容">
          <el-input v-model="form.content" type="textarea" :rows="8" placeholder="公告内容" />
        </el-form-item>
        <el-form-item label="发布">
          <el-switch v-model="form.is_published" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">确定</el-button>
      </template>
    </el-dialog>
  </el-card>
</template>

<script setup>
import { reactive, ref, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getAnnouncements, addAnnouncement, updateAnnouncement, deleteAnnouncement } from '../api'

const rows = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = 20
const loading = ref(false)

const dialogVisible = ref(false)
const saving = ref(false)
const editing = ref(null)
const form = reactive({ title: '', content: '', is_published: true })

onMounted(load)

async function load() {
  loading.value = true
  try {
    const data = await getAnnouncements({ page: page.value, page_size: pageSize })
    rows.value = data.rows
    total.value = data.total
  } finally {
    loading.value = false
  }
}

function onPage(p) {
  page.value = p
  load()
}

function openAdd() {
  editing.value = null
  form.title = ''
  form.content = ''
  form.is_published = true
  dialogVisible.value = true
}

function openEdit(row) {
  editing.value = row
  form.title = row.title
  form.content = row.content
  form.is_published = !!row.is_published
  dialogVisible.value = true
}

async function save() {
  if (!form.title.trim()) {
    ElMessage.warning('请输入标题')
    return
  }
  if (!form.content.trim()) {
    ElMessage.warning('请输入内容')
    return
  }
  saving.value = true
  try {
    if (editing.value) {
      await updateAnnouncement(editing.value.id, {
        title: form.title,
        content: form.content,
        is_published: form.is_published,
      })
    } else {
      await addAnnouncement({
        title: form.title,
        content: form.content,
        is_published: form.is_published,
      })
    }
    ElMessage.success('已保存')
    dialogVisible.value = false
    load()
  } finally {
    saving.value = false
  }
}

async function togglePublish(row, published) {
  await updateAnnouncement(row.id, { is_published: published })
  ElMessage.success(published ? '已发布' : '已下线')
  load()
}

async function remove(row) {
  try {
    await ElMessageBox.confirm(`确定删除公告「${row.title}」吗？`, '确认', { type: 'warning' })
  } catch (_) {
    return
  }
  await deleteAnnouncement(row.id)
  ElMessage.success('已删除')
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
.pager {
  margin-top: 12px;
  display: flex;
  justify-content: flex-end;
}
</style>
