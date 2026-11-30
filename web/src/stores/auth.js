import { defineStore } from 'pinia'

export const useAuthStore = defineStore('auth', {
  state: () => ({
    token: localStorage.getItem('user_token') || '',
    userId: localStorage.getItem('user_id') || '',
  }),
  actions: {
    setLogin(token, userId) {
      this.token = token
      this.userId = userId
      localStorage.setItem('user_token', token)
      localStorage.setItem('user_id', userId)
    },
    logout() {
      this.token = ''
      this.userId = ''
      localStorage.removeItem('user_token')
      localStorage.removeItem('user_id')
    },
  },
})
