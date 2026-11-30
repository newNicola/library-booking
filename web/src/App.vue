<template>
  <div class="app-shell">
    <router-view />
    <nav v-if="showTabs" class="tab-bar">
      <router-link to="/" class="tab-item" :class="{ active: $route.path === '/' }">
        <span class="tab-icon">📖</span>
        <span>预约</span>
      </router-link>
      <router-link to="/records" class="tab-item" :class="{ active: $route.path === '/records' }">
        <span class="tab-icon">🗓️</span>
        <span>我的预约</span>
      </router-link>
      <button class="tab-item" @click="logout">
        <span class="tab-icon">🚪</span>
        <span>退出</span>
      </button>
    </nav>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useAuthStore } from './stores/auth'
import { userLogout } from './api'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const showTabs = computed(() => route.path !== '/login')

async function logout() {
  try {
    await ElMessageBox.confirm('退出后需要重新登录才能预约', '确认退出？', {
      confirmButtonText: '退出', cancelButtonText: '取消',
    })
  } catch {
    return
  }
  try {
    await userLogout()
  } catch {
    // 服务端会话已失效也照常退出
  }
  auth.logout()
  ElMessage.success('已退出')
  router.push('/login')
}
</script>

<style>
* { box-sizing: border-box; }
body {
  margin: 0;
  background: #f5f7fa;
  color: #303133;
  font-family: -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Microsoft YaHei', sans-serif;
  -webkit-tap-highlight-color: transparent;
}
.app-shell { min-height: 100dvh; }
.tab-bar {
  position: fixed; left: 0; right: 0; bottom: 0;
  max-width: 560px; margin: 0 auto;
  display: flex; background: #fff; border-top: 1px solid #ebeef5;
  padding-bottom: env(safe-area-inset-bottom);
}
.tab-item {
  flex: 1; display: flex; flex-direction: column; align-items: center; gap: 2px;
  padding: 8px 0 6px; font-size: 11px; color: #909399;
  text-decoration: none; background: none; border: none; cursor: pointer;
}
.tab-item.active { color: #2f6fed; font-weight: 600; }
.tab-icon { font-size: 20px; line-height: 1; }
</style>
