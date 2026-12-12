<template>
  <header class="header">
    <div class="header-left">
      <h1 class="logo">ИнвестАнализ</h1>
      <nav class="nav">
        <router-link v-if="authStore.isAdmin" to="/admin" class="nav-link" :class="{ active: activeNav === 'admin' }">Администрирование</router-link>
        <template v-else>
        <router-link to="/portfolio" class="nav-link" :class="{ active: activeNav === 'portfolio' }">Портфель</router-link>
        <router-link to="/analytics" class="nav-link" :class="{ active: activeNav === 'analytics' }">Аналитика</router-link>
        <router-link to="/markets" class="nav-link" :class="{ active: activeNav === 'markets' }">Рынки</router-link>
        </template>
      </nav>
    </div>
    <div class="header-right">
      <!-- Слот для дополнительного контента (поиск, селектор портфеля и т.д.) -->
      <slot name="extra"></slot>
      
      <!-- Profile -->
      <div class="profile-icon" @click="showProfileMenu = !showProfileMenu">
        <span>{{ userInitials }}</span>
        <div class="profile-dropdown" v-if="showProfileMenu">
          <div class="profile-info">
            <p class="profile-name">{{ user?.full_name || user?.username }}</p>
            <p class="profile-email">{{ user?.email }}</p>
            <p v-if="authStore.isAdmin" class="profile-email">Технический администратор</p>
          </div>
          <div class="dropdown-divider"></div>
          <button @click="handleLogout">Выйти</button>
        </div>
      </div>
    </div>
  </header>
</template>

<script setup>
import { ref, computed } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'

const props = defineProps({
  activeNav: {
    type: String,
    default: ''
  }
})

const router = useRouter()
const authStore = useAuthStore()

const showProfileMenu = ref(false)

const user = computed(() => authStore.user)
const userInitials = computed(() => {
  if (!user.value) return '?'
  if (user.value.full_name) {
    return user.value.full_name.split(' ').map(n => n[0]).join('').toUpperCase()
  }
  return user.value.username?.[0]?.toUpperCase() || '?'
})

async function handleLogout() {
  authStore.logout()
  router.push('/login')
}
</script>

<style scoped>
.header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 16px 32px;
  background: white;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.06);
  position: sticky;
  top: 0;
  z-index: 100;
}

.header-left {
  display: flex;
  align-items: center;
  gap: 40px;
}

.logo {
  font-size: 22px;
  font-weight: 700;
  color: #1a1a2e;
}

.nav {
  display: flex;
  gap: 24px;
}

.nav-link {
  text-decoration: none;
  color: #6b7280;
  font-weight: 500;
  font-size: 15px;
  transition: color 0.2s;
}

.nav-link:hover,
.nav-link.active {
  color: #4f46e5;
}

.header-right {
  display: flex;
  align-items: center;
  gap: 20px;
}

.profile-icon {
  width: 42px;
  height: 42px;
  background: #4f46e5;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  color: white;
  font-weight: 600;
  font-size: 14px;
  cursor: pointer;
  position: relative;
}

.profile-dropdown {
  position: absolute;
  top: 100%;
  right: 0;
  margin-top: 8px;
  background: white;
  border-radius: 12px;
  box-shadow: 0 10px 40px rgba(0, 0, 0, 0.15);
  min-width: 200px;
}

.profile-info {
  padding: 16px;
}

.profile-name {
  font-weight: 600;
  color: #1a1a2e;
}

.profile-email {
  font-size: 13px;
  color: #6b7280;
}

.dropdown-divider {
  height: 1px;
  background: #e8e8f0;
}

.profile-dropdown button {
  width: 100%;
  padding: 12px 16px;
  text-align: left;
  background: none;
  border: none;
  cursor: pointer;
  color: #dc2626;
  font-weight: 500;
}
</style>
