import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import api from '../services/api'

export const useAuthStore = defineStore('auth', () => {
  const token = ref(localStorage.getItem('access_token') || null)
  const refreshToken = ref(localStorage.getItem('refresh_token') || null)
  const user = ref(null)
  
  const isAuthenticated = computed(() => !!token.value)
  const isAdmin = computed(() => user.value?.role === 'admin' && user.value?.is_verified === true)
  
  async function login(email, password) {
    const response = await api.post('/auth/login', { email, password })
    token.value = response.data.access_token
    refreshToken.value = response.data.refresh_token
    localStorage.setItem('access_token', response.data.access_token)
    localStorage.setItem('refresh_token', response.data.refresh_token)
    await fetchUser()
    return response.data
  }
  
  async function register(userData) {
    const response = await api.post('/auth/register', userData)
    return response.data
  }

  async function verifyEmail(token) {
    const response = await api.get('/auth/verify-email', { params: { token } })
    return response.data
  }

  async function resendVerification(email) {
    const response = await api.post('/auth/resend-verification', { email })
    return response.data
  }
  
  async function fetchUser() {
    try {
      const response = await api.get('/users/me')
      user.value = response.data
    } catch (error) {
      logout()
    }
  }
  
  function logout() {
    token.value = null
    refreshToken.value = null
    user.value = null
    localStorage.removeItem('access_token')
    localStorage.removeItem('refresh_token')
  }
  
  async function refreshAccessToken() {
    if (!refreshToken.value) return false
    try {
      const response = await api.post('/auth/refresh', {
        refresh_token: refreshToken.value
      })
      token.value = response.data.access_token
      refreshToken.value = response.data.refresh_token
      localStorage.setItem('access_token', response.data.access_token)
      localStorage.setItem('refresh_token', response.data.refresh_token)
      return true
    } catch (error) {
      logout()
      return false
    }
  }
  
  async function requestPasswordReset(email) {
    return await api.post('/auth/password-reset', { email })
  }
  
  async function resetPassword(token, newPassword) {
    return await api.post('/auth/password-reset/confirm', { token, new_password: newPassword })
  }
  
  async function changePassword(oldPassword, newPassword) {
    return await api.post('/auth/change-password', {
      old_password: oldPassword,
      new_password: newPassword,
    })
  }
  
  return {
    token,
    refreshToken,
    user,
    isAuthenticated,
    isAdmin,
    login,
    register,
    verifyEmail,
    resendVerification,
    fetchUser,
    logout,
    refreshAccessToken,
    requestPasswordReset,
    resetPassword,
    changePassword,
  }
})
