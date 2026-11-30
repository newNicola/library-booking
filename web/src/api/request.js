import axios from 'axios'
import { ElMessage } from 'element-plus'
import router from '../router'

const request = axios.create({
  baseURL: '/api',
  timeout: 15000,
})

request.interceptors.request.use((config) => {
  const token = localStorage.getItem('user_token')
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

request.interceptors.response.use(
  (resp) => resp.data,
  (err) => {
    const status = err.response?.status
    const msg = err.response?.data?.msg || err.message || '请求失败'
    if (status === 401) {
      localStorage.removeItem('user_token')
      localStorage.removeItem('user_id')
      ElMessage.error(msg || '登录已过期，请重新登录')
      router.push('/login')
    } else if (!(status === 400 && err.response?.data?.status === 'need_profile')) {
      // need_profile 由页面弹框处理，不再额外弹报错
      ElMessage.error(msg)
    }
    return Promise.reject(err)
  },
)

export default request
