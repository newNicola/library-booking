<template>
  <div>
    <el-card>
      <template #header>版本管理</template>
      <div class="version-line">
        <span class="label">当前允许的最低客户端版本</span>
        <span class="version-value">{{ minVersion || '（未配置）' }}</span>
      </div>
      <el-divider />
      <el-form label-width="120px" @submit.prevent>
        <el-form-item label="最低版本号">
          <el-input v-model="newVersion" placeholder="例如 6.5" style="max-width: 200px" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="loading" @click="submit">保存</el-button>
        </el-form-item>
      </el-form>
      <el-alert type="info" :closable="false"
        title="低于该版本号的客户端在验证密钥时会被拒绝，并提示升级到该版本。" />
    </el-card>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getVersion, updateVersion } from '../api'

const minVersion = ref('')
const newVersion = ref('')
const loading = ref(false)

onMounted(load)

async function load() {
  try {
    const data = await getVersion()
    minVersion.value = data.min_client_version
    newVersion.value = data.min_client_version
  } catch (_) { /* 拦截器已提示 */ }
}

async function submit() {
  const v = newVersion.value.trim()
  if (!v) {
    ElMessage.warning('请输入版本号')
    return
  }
  if (!/^\d+(\.\d+)*$/.test(v)) {
    ElMessage.warning('版本号格式应为数字加点，例如 6.5')
    return
  }
  try {
    await ElMessageBox.confirm(`确定将最低版本设为 V${v} 吗？低于该版本的客户端将被拒绝。`, '确认', { type: 'warning' })
  } catch (_) {
    return
  }
  loading.value = true
  try {
    await updateVersion(v)
    ElMessage.success('已保存')
    minVersion.value = v
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.version-line {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.label {
  color: #606266;
}
.version-value {
  font-family: monospace;
  font-size: 20px;
  font-weight: 700;
  color: #409eff;
}
</style>
