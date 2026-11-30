<template>
  <div class="login-wrap">
    <div class="brand">
      <div class="brand-logo">图</div>
      <h1>数图预约</h1>
      <p>东校区数字化图书馆 · 手机预约</p>
    </div>

    <el-card class="login-card" shadow="never">
      <div class="mode-switch">
        <el-button link :type="loginMode === 'qr' ? 'primary' : 'default'" @click="switchMode('qr')">扫码登录</el-button>
        <span class="mode-sep">|</span>
        <el-button link :type="loginMode === 'password' ? 'primary' : 'default'" @click="switchMode('password')">账号密码登录</el-button>
      </div>

      <!-- 扫码登录 -->
      <div v-if="loginMode === 'qr'">
        <div v-if="qrStep === 'need_mfa'">
          <p class="step-title">学校要求多因子认证</p>
          <p class="hint">本次登录被学校识别为非可信客户端，需要短信验证。短信将发到你绑定的手机，平时能直接进的登录不会出现这一步。</p>
          <el-form @submit.prevent="submitQrMfaSms">
            <el-form-item>
              <div class="sms-row">
                <el-input v-model="smsCode" placeholder="短信验证码" size="large" inputmode="numeric" clearable @keyup.enter="submitQrMfaSms" />
                <el-button :disabled="smsSent" :loading="smsLoading" @click="sendQrMfaSms">
                  {{ smsSent ? `${smsCountdown}s 后重发` : '获取短信码' }}
                </el-button>
              </div>
            </el-form-item>
            <el-button type="primary" size="large" class="full-btn" :loading="loading" @click="submitQrMfaSms">
              完成登录
            </el-button>
            <el-button size="large" class="full-btn" style="margin-top: 12px" @click="refreshQr">
              重新扫码
            </el-button>
          </el-form>
        </div>
        <div v-else-if="qrStep === 'need_user_id'">
          <p class="step-title">扫码成功，还差一步</p>
          <p class="hint">没能从学校页面读到你的学号，请手动填一次（只用于本次登录）。</p>
          <el-form @submit.prevent="submitQrUserId">
            <el-form-item>
              <el-input v-model="qrUserId" placeholder="学号" size="large" inputmode="numeric" autocomplete="username" clearable @keyup.enter="submitQrUserId" />
            </el-form-item>
            <el-button type="primary" size="large" class="full-btn" :loading="loading" @click="submitQrUserId">
              完成登录
            </el-button>
          </el-form>
        </div>
        <div v-else>
          <div class="qr-box">
            <img v-if="qrImage" :src="qrImage" alt="扫码登录二维码" class="qr-img" />
            <div v-else class="qr-placeholder">二维码加载中…</div>
          </div>
          <p class="qr-status">{{ qrStatusText }}</p>
          <p class="hint">打开微信或今日校园扫一扫；不用输密码和验证码。</p>
          <el-button v-if="qrStep === 'expired'" type="primary" size="large" class="full-btn" :loading="qrLoading" @click="refreshQr">
            刷新二维码
          </el-button>
          <el-button v-else link type="primary" :loading="qrLoading" @click="refreshQr">换一张二维码</el-button>
        </div>
      </div>

      <!-- 账号密码登录 -->
      <div v-if="loginMode === 'password'">
      <!-- 步骤 1：学号 + 密码 -->
      <div v-if="step === 1">
        <el-form :model="form" @submit.prevent="submitCredentials">
          <el-form-item>
            <el-input v-model="form.userId" placeholder="学号" size="large" inputmode="numeric" autocomplete="username" clearable />
          </el-form-item>
          <el-form-item>
            <el-input v-model="form.password" type="password" placeholder="统一身份认证密码" size="large" show-password autocomplete="current-password" @keyup.enter="submitCredentials" />
          </el-form-item>
          <el-button type="primary" size="large" class="full-btn" :loading="loading" @click="submitCredentials">
            登录
          </el-button>
        </el-form>
        <p class="hint">使用学校统一身份认证账号登录；密码只用于本次登录，不会被保存。</p>
      </div>

      <!-- 步骤 2：图形验证码 -->
      <div v-if="step === 2">
        <p class="step-title">请输入图形验证码</p>
        <div class="captcha-row">
          <img :src="captchaImage" alt="验证码" class="captcha-img" @click="refreshCaptcha" />
          <el-button link type="primary" @click="refreshCaptcha">换一张</el-button>
        </div>
        <p class="hint">验证码很快过期，输完尽快点继续；字母按图上大小写输入；看不清点图片换一张。</p>
        <el-form @submit.prevent="submitCaptcha">
          <el-form-item>
            <el-input v-model="captcha" placeholder="验证码" size="large" inputmode="text" autocapitalize="off" autocorrect="off" autocomplete="off" clearable @keyup.enter="submitCaptcha" />
          </el-form-item>
          <el-button type="primary" size="large" class="full-btn" :loading="loading" @click="submitCaptcha">
            继续
          </el-button>
          <el-button size="large" class="full-btn" style="margin-top: 12px" @click="backToStep1">
            返回
          </el-button>
        </el-form>
      </div>

      <!-- 步骤 3：短信验证码 -->
      <div v-if="step === 3">
        <p class="step-title">学校要求短信验证</p>
        <p class="hint">新设备首次登录需要短信验证码。请先输入图形验证码获取短信，再输入收到的短信码。</p>
        <div class="captcha-row">
          <img :src="captchaImage" alt="验证码" class="captcha-img" @click="refreshCaptcha" />
          <el-button link type="primary" @click="refreshCaptcha">换一张</el-button>
        </div>
        <el-form @submit.prevent="submitSms">
          <el-form-item>
            <el-input v-model="captcha" placeholder="图形验证码" size="large" inputmode="text" autocapitalize="off" autocorrect="off" autocomplete="off" clearable />
          </el-form-item>
          <el-form-item>
            <div class="sms-row">
              <el-input v-model="smsCode" placeholder="短信验证码" size="large" inputmode="numeric" clearable @keyup.enter="submitSms" />
              <el-button :disabled="smsSent || !captcha" :loading="smsLoading" @click="sendSms">
                {{ smsSent ? `${smsCountdown}s 后重发` : '获取短信码' }}
              </el-button>
            </div>
          </el-form-item>
          <el-button type="primary" size="large" class="full-btn" :loading="loading" @click="submitSms">
            完成登录
          </el-button>
          <el-button size="large" class="full-btn" style="margin-top: 12px" @click="backToStep1">
            返回
          </el-button>
        </el-form>
      </div>
      </div>
    </el-card>
  </div>
</template>

<script setup>
import { computed, onUnmounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { userLogin, userLoginCaptchaRefresh, userLoginPassword, userLoginSmsSend, userLoginSms, userLoginQrStart, userLoginQrStatus, userLoginQrRefresh, userLoginQrUserId, userLoginQrMfaSmsSend, userLoginQrMfaSmsVerify } from '../api'
import { useAuthStore } from '../stores/auth'

const router = useRouter()
const auth = useAuthStore()

const loginMode = ref('qr') // qr（默认）| password
const step = ref(1)
const loading = ref(false)
const smsLoading = ref(false)
const smsSent = ref(false)
const smsCountdown = ref(0)
const attemptId = ref('')
const captchaImage = ref('')
const captcha = ref('')
const smsCode = ref('')
const form = reactive({ userId: '', password: '' })
let countdownTimer = null

// 扫码登录状态
const qrImage = ref('')
const qrStep = ref('loading') // loading | waiting | scanned | expired | need_user_id | need_mfa
const qrAttemptId = ref('')
const qrUserId = ref('')
const qrLoading = ref(false)
let qrPollTimer = null

const qrStatusText = computed(() => {
  if (qrStep.value === 'loading') return '正在获取二维码…'
  if (qrStep.value === 'waiting') return '待扫码'
  if (qrStep.value === 'scanned') return '已扫码，请在手机上确认登录'
  if (qrStep.value === 'expired') return '二维码已失效，点刷新重新获取'
  if (qrStep.value === 'need_mfa') return '需短信验证'
  return ''
})

function stopQrPolling() {
  if (qrPollTimer) {
    clearInterval(qrPollTimer)
    qrPollTimer = null
  }
}

function startQrPolling() {
  stopQrPolling()
  qrPollTimer = setInterval(pollQrStatus, 2000)
}

async function startQr() {
  qrStep.value = 'loading'
  qrImage.value = ''
  try {
    const data = await userLoginQrStart()
    qrAttemptId.value = data.attempt_id
    qrImage.value = data.qr_image || ''
    qrStep.value = 'waiting'
    startQrPolling()
  } catch {
    // 失败时 request 拦截器已提示；停在失效态，用户可点刷新重试
    qrStep.value = 'expired'
  }
}

async function pollQrStatus() {
  if (!qrAttemptId.value) return
  try {
    const data = await userLoginQrStatus(qrAttemptId.value)
    if (data.status === 'ok' && data.token) {
      stopQrPolling()
      finishLogin(data)
      return
    }
    if (data.status === 'need_user_id') {
      stopQrPolling()
      qrAttemptId.value = data.attempt_id
      qrStep.value = 'need_user_id'
      return
    }
    if (data.status === 'need_mfa') {
      // 扫码提交后学校明确要求多因子认证：停轮询，进短信二步验证；
      // 直接到 ehall 的登录不会返回这个状态（条件触发）。
      stopQrPolling()
      qrAttemptId.value = data.attempt_id
      smsCode.value = ''
      smsSent.value = false
      if (countdownTimer) clearInterval(countdownTimer)
      qrStep.value = 'need_mfa'
      if (data.message) ElMessage.warning(data.message)
      return
    }
    if (data.status === 'need_sms') {
      // 扫码后学校仍要求短信：切到账号登录的短信步骤复用
      stopQrPolling()
      loginMode.value = 'password'
      handleResult(data)
      return
    }
    if (data.status === 'qr_scanned') {
      qrStep.value = 'scanned'
      return
    }
    if (data.status === 'qr_expired') {
      stopQrPolling()
      qrStep.value = 'expired'
      if (data.message) ElMessage.warning(data.message)
      return
    }
    // qr_pending：继续等
  } catch {
    // 网络/上游错误：拦截器已提示，停止轮询，用户可点刷新重试
    stopQrPolling()
  }
}

async function refreshQr() {
  if (!qrAttemptId.value) {
    startQr()
    return
  }
  qrLoading.value = true
  try {
    const data = await userLoginQrRefresh(qrAttemptId.value)
    qrAttemptId.value = data.attempt_id
    qrImage.value = data.qr_image || ''
    qrStep.value = 'waiting'
    startQrPolling()
  } catch {
    qrStep.value = 'expired'
  } finally {
    qrLoading.value = false
  }
}

async function submitQrUserId() {
  if (!qrUserId.value) {
    ElMessage.warning('请输入学号')
    return
  }
  loading.value = true
  try {
    const data = await userLoginQrUserId(qrAttemptId.value, qrUserId.value)
    finishLogin(data)
  } finally {
    loading.value = false
  }
}

function startMfaSmsCountdown(seconds) {
  smsSent.value = true
  smsCountdown.value = seconds || 60
  if (countdownTimer) clearInterval(countdownTimer)
  countdownTimer = setInterval(() => {
    smsCountdown.value -= 1
    if (smsCountdown.value <= 0) {
      clearInterval(countdownTimer)
      smsSent.value = false
    }
  }, 1000)
}

async function sendQrMfaSms() {
  smsLoading.value = true
  try {
    const data = await userLoginQrMfaSmsSend(qrAttemptId.value)
    ElMessage.success(data.message || '短信验证码已发送')
    startMfaSmsCountdown(data.code_time)
  } finally {
    smsLoading.value = false
  }
}

async function submitQrMfaSms() {
  if (!smsCode.value) {
    ElMessage.warning('请输入短信验证码')
    return
  }
  loading.value = true
  try {
    const data = await userLoginQrMfaSmsVerify(qrAttemptId.value, smsCode.value)
    if (data.status === 'ok' && data.token) {
      finishLogin(data)
      return
    }
    if (data.status === 'need_user_id') {
      qrAttemptId.value = data.attempt_id
      qrStep.value = 'need_user_id'
      return
    }
    ElMessage.error(data.msg || '验证失败')
  } finally {
    loading.value = false
  }
}

function switchMode(mode) {
  if (loginMode.value === mode) return
  stopQrPolling()
  loginMode.value = mode
  if (mode === 'qr') startQr()
}

onUnmounted(() => {
  stopQrPolling()
  if (countdownTimer) clearInterval(countdownTimer)
})
startQr()

function finishLogin(data) {
  auth.setLogin(data.token, data.user_id)
  ElMessage.success('登录成功')
  router.push('/')
}

function handleResult(data) {
  if (data.status === 'ok' && data.token) {
    finishLogin(data)
    return
  }
  if (data.status === 'need_captcha') {
    attemptId.value = data.attempt_id
    captchaImage.value = data.captcha_image || ''
    captcha.value = ''
    step.value = 2
    // 首次进入（start_login）不带 message，不提示；提交失败带 message，要说清楚
    if (data.message) {
      ElMessage.warning(data.message)
    }
    return
  }
  if (data.status === 'need_sms') {
    attemptId.value = data.attempt_id
    captchaImage.value = data.captcha_image || ''
    captcha.value = ''
    smsCode.value = ''
    step.value = 3
    return
  }
  ElMessage.error(data.msg || '登录失败')
}

async function submitCredentials() {
  if (!form.userId || !form.password) {
    ElMessage.warning('请输入学号和密码')
    return
  }
  loading.value = true
  try {
    const data = await userLogin(form.userId, form.password)
    handleResult(data)
  } finally {
    loading.value = false
  }
}

async function submitCaptcha() {
  if (!captcha.value) {
    ElMessage.warning('请输入图形验证码')
    return
  }
  loading.value = true
  try {
    const data = await userLoginPassword(attemptId.value, captcha.value)
    handleResult(data)
  } finally {
    loading.value = false
  }
}

async function refreshCaptcha() {
  try {
    const data = await userLoginCaptchaRefresh(attemptId.value)
    captchaImage.value = data.captcha_image || ''
    captcha.value = ''
  } catch {
    // 失败时 request 拦截器已提示
  }
}

async function sendSms() {
  if (!captcha.value) {
    ElMessage.warning('请先输入图形验证码')
    return
  }
  smsLoading.value = true
  try {
    await userLoginSmsSend(attemptId.value, captcha.value)
    ElMessage.success('短信验证码已发送')
    smsSent.value = true
    smsCountdown.value = 60
    countdownTimer = setInterval(() => {
      smsCountdown.value -= 1
      if (smsCountdown.value <= 0) {
        clearInterval(countdownTimer)
        smsSent.value = false
      }
    }, 1000)
  } finally {
    smsLoading.value = false
  }
}

async function submitSms() {
  if (!smsCode.value) {
    ElMessage.warning('请输入短信验证码')
    return
  }
  loading.value = true
  try {
    const data = await userLoginSms(attemptId.value, smsCode.value)
    handleResult(data)
  } finally {
    loading.value = false
  }
}

function backToStep1() {
  step.value = 1
  captcha.value = ''
  smsCode.value = ''
  smsSent.value = false
  if (countdownTimer) clearInterval(countdownTimer)
}
</script>

<style scoped>
.login-wrap {
  min-height: 100dvh;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 24px 20px 40px;
  background: linear-gradient(180deg, #eaf1fe 0%, #f5f7fa 55%);
}
.brand { text-align: center; margin-bottom: 28px; }
.brand-logo {
  width: 64px; height: 64px; margin: 0 auto 12px;
  border-radius: 18px; background: #2f6fed; color: #fff;
  display: flex; align-items: center; justify-content: center;
  font-size: 30px; font-weight: 700;
  box-shadow: 0 8px 20px rgba(47, 111, 237, 0.35);
}
.brand h1 { font-size: 22px; margin: 0 0 6px; color: #1a1a1a; }
.brand p { font-size: 13px; color: #8a8f99; margin: 0; }
.login-card { width: 100%; max-width: 380px; border-radius: 16px; border: none; }
.full-btn { width: 100%; border-radius: 10px; }
.hint { font-size: 12px; color: #9aa0ab; line-height: 1.6; margin: 14px 0 0; }
.step-title { font-size: 16px; font-weight: 600; margin: 0 0 16px; }
.captcha-row { display: flex; align-items: center; gap: 12px; margin-bottom: 16px; }
.captcha-img { height: 40px; border-radius: 8px; border: 1px solid #e4e7ed; cursor: pointer; }
.sms-row { display: flex; gap: 8px; width: 100%; }
.sms-row .el-input { flex: 1; }
.mode-switch { display: flex; align-items: center; justify-content: center; gap: 4px; margin-bottom: 20px; }
.mode-sep { color: #dcdfe6; }
.qr-box { display: flex; align-items: center; justify-content: center; min-height: 220px; margin-bottom: 12px; }
.qr-img { width: 220px; height: 220px; border-radius: 12px; border: 1px solid #e4e7ed; }
.qr-placeholder { color: #9aa0ab; font-size: 14px; }
.qr-status { text-align: center; font-size: 15px; font-weight: 600; margin: 0 0 4px; }
</style>
