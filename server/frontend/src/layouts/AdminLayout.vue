<template>
  <el-container class="layout">
    <!-- 桌面端侧边栏 -->
    <el-aside v-if="!isMobile" width="200px" class="aside">
      <div class="logo">数图预约后台</div>
      <el-menu :default-active="$route.path" router background-color="#1f2d3d"
        text-color="#c0c4cc" active-text-color="#409eff">
        <el-menu-item v-for="item in menuItems" :key="item.path" :index="item.path">{{ item.label }}</el-menu-item>
      </el-menu>
    </el-aside>

    <!-- 移动端抽屉菜单 -->
    <el-drawer v-model="drawerVisible" direction="ltr" size="200px" :with-header="false" class="mobile-drawer">
      <div class="logo">数图预约后台</div>
      <el-menu :default-active="$route.path" router background-color="#1f2d3d"
        text-color="#c0c4cc" active-text-color="#409eff" @select="drawerVisible = false">
        <el-menu-item v-for="item in menuItems" :key="item.path" :index="item.path">{{ item.label }}</el-menu-item>
      </el-menu>
    </el-drawer>

    <el-container>
      <el-header class="header">
        <div class="header-left">
          <button v-if="isMobile" class="hamburger" @click="drawerVisible = true" aria-label="打开菜单">
            <span></span><span></span><span></span>
          </button>
          <span class="title">{{ $route.meta.title }}</span>
        </div>
        <span class="right">
          <span class="user">{{ auth.username }}</span>
          <el-button link type="danger" @click="logout">退出</el-button>
        </span>
      </el-header>
      <el-main>
        <router-view />
      </el-main>
    </el-container>
  </el-container>
</template>

<script setup>
import { ref, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'

const router = useRouter()
const auth = useAuthStore()

const isMobile = ref(false)
const drawerVisible = ref(false)

const menuItems = [
  { path: '/dashboard', label: '总览' },
  { path: '/key', label: '密钥管理' },
  { path: '/version', label: '版本管理' },
  { path: '/logs', label: '日志查看' },
  { path: '/activities', label: '用户活动' },
  { path: '/bans', label: '封禁管理' },
  { path: '/announcements', label: '公告管理' },
]

function onResize() {
  isMobile.value = window.innerWidth < 768
  if (!isMobile.value) drawerVisible.value = false
}

onMounted(() => {
  onResize()
  window.addEventListener('resize', onResize)
})

onUnmounted(() => {
  window.removeEventListener('resize', onResize)
})

function logout() {
  auth.logout()
  router.push('/login')
}
</script>

<style scoped>
.layout {
  height: 100vh;
}
.logo {
  height: 56px;
  line-height: 56px;
  text-align: center;
  color: #fff;
  font-weight: 600;
  background: #1f2d3d;
}
.aside {
  background: #1f2d3d;
}
.aside :deep(.el-menu) {
  border-right: none;
}
.header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid #e4e7ed;
  padding: 0 16px;
}
.header .title {
  font-size: 16px;
  font-weight: 600;
}
.header-left {
  display: flex;
  align-items: center;
  gap: 12px;
}
.header .right {
  display: flex;
  align-items: center;
  gap: 12px;
}
.header .user {
  color: #606266;
}
.hamburger {
  display: inline-flex;
  flex-direction: column;
  justify-content: center;
  gap: 4px;
  width: 36px;
  height: 36px;
  padding: 6px;
  border: none;
  background: transparent;
  cursor: pointer;
}
.hamburger span {
  display: block;
  height: 2px;
  width: 100%;
  background: #303133;
  border-radius: 1px;
}
@media (max-width: 767px) {
  .header {
    padding: 0 12px;
  }
  .header .user {
    display: none;
  }
}
</style>

<style>
.mobile-drawer .el-drawer__body {
  padding: 0;
}
</style>
