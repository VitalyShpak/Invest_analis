<template>
  <div class="admin-page">
    <AppHeader active-nav="admin" />
    <main class="admin-main">
      <div class="page-heading">
        <div><p class="eyebrow">Управление платформой</p><h1>Администрирование</h1><p class="muted">Пользователи, сервисы и обслуживание ИнвестАнализа</p></div>
        <button class="button" :disabled="loading || busy" @click="refreshAll">{{ loading ? 'Обновление…' : 'Обновить данные' }}</button>
      </div>
      <p v-if="error" class="notice error" role="alert">{{ error }}</p>
      <p v-if="message" class="notice success" role="status">{{ message }}</p>

      <div v-if="overview" class="stats">
        <article v-for="card in cards" :key="card.label" class="stat"><span>{{ card.label }}</span><strong>{{ number(card.value) }}</strong><small>{{ card.detail }}</small></article>
      </div>
      <p v-else-if="loading" class="muted" role="status">Загрузка сводки…</p>

      <nav class="tabs" aria-label="Разделы администрирования">
        <button v-for="item in tabs" :key="item.id" :class="{ selected: tab === item.id }" :aria-current="tab === item.id ? 'page' : undefined" @click="tab = item.id">{{ item.label }}</button>
      </nav>

      <section v-show="tab === 'users'" class="panel">
        <div class="section-heading"><div><h2>Пользователи</h2><p class="muted">Управляйте доступом без удаления аккаунтов и портфелей.</p></div><button class="button primary" @click="openCreate">Создать аккаунт</button></div>
        <form class="filters" @submit.prevent="searchUsers">
          <label class="search">Поиск<input v-model="filters.q" maxlength="100" placeholder="Имя пользователя или email" type="search" /></label>
          <label>Роль<select v-model="filters.role"><option value="">Все роли</option><option value="user">Пользователь</option><option value="admin">Администратор</option></select></label>
          <label>Доступ<select v-model="filters.active"><option value="">Все аккаунты</option><option value="true">Активные</option><option value="false">Заблокированные</option></select></label>
          <label>Почта<select v-model="filters.verified"><option value="">Любой статус</option><option value="true">Подтверждена</option><option value="false">Не подтверждена</option></select></label>
          <button class="button" :disabled="usersLoading">Найти</button>
        </form>
        <div class="table-scroll" :aria-busy="usersLoading">
          <table><thead><tr><th>Пользователь</th><th>Роль</th><th>Доступ</th><th>Почта</th><th>Регистрация</th><th>Действия</th></tr></thead>
            <tbody><tr v-for="user in users.items" :key="user.id">
              <td><strong>{{ user.username }}</strong><span v-if="user.id === auth.user?.id" class="self">Вы</span><small>{{ user.email }}</small><small v-if="user.full_name">{{ user.full_name }}</small></td>
              <td><span class="badge" :class="user.role === 'admin' ? 'purple' : 'neutral'">{{ user.role === 'admin' ? 'Администратор' : 'Пользователь' }}</span></td>
              <td><span class="badge" :class="user.is_active ? 'green' : 'red'">{{ user.is_active ? 'Активен' : 'Заблокирован' }}</span></td>
              <td>{{ user.is_verified ? 'Подтверждена' : 'Не подтверждена' }}</td><td>{{ date(user.created_at) }}</td>
              <td><div class="row-actions">
                <button v-if="!user.is_verified" class="text-button" :disabled="busy" @click="ask(user, { is_verified: true }, 'Подтвердить почту', `Подтвердить адрес ${user.email} вручную?`)">Подтвердить почту</button>
                <template v-if="user.id !== auth.user?.id">
                  <button class="text-button" :disabled="busy" @click="ask(user, { role: user.role === 'admin' ? 'user' : 'admin' }, 'Изменить роль', user.role === 'admin' ? 'Отозвать доступ к администрированию?' : 'Предоставить полный доступ к управлению пользователями и обслуживанию сайта?')">{{ user.role === 'admin' ? 'Снять роль администратора' : 'Назначить администратором' }}</button>
                  <button class="text-button" :class="{ danger: user.is_active }" :disabled="busy" @click="ask(user, { is_active: !user.is_active }, user.is_active ? 'Заблокировать аккаунт' : 'Разблокировать аккаунт', user.is_active ? 'Пользователь потеряет доступ к сайту. Его данные и портфели сохранятся.' : 'Восстановить доступ пользователя к сайту?')">{{ user.is_active ? 'Заблокировать' : 'Разблокировать' }}</button>
                </template>
                <span v-else class="muted">Текущий аккаунт</span>
              </div></td>
            </tr><tr v-if="!users.items.length"><td colspan="6" class="empty">{{ usersLoading ? 'Загрузка…' : 'Пользователи не найдены. Измените условия поиска.' }}</td></tr></tbody>
          </table>
        </div>
        <div class="pagination"><span>Найдено: {{ number(users.total) }} · Страница {{ users.page }}</span><div><button class="button" :disabled="users.page <= 1 || usersLoading" @click="loadUsers(users.page - 1)">Назад</button><button class="button" :disabled="users.page * users.page_size >= users.total || usersLoading" @click="loadUsers(users.page + 1)">Далее</button></div></div>
      </section>

      <section v-show="tab === 'system'" class="system-grid">
        <article class="panel" v-if="overview"><h2>Состояние сервисов</h2><dl class="service-list">
          <div><dt>PostgreSQL</dt><dd class="badge green">Доступна</dd></div>
          <div><dt>Redis</dt><dd class="badge" :class="overview.services.redis ? 'green' : 'red'">{{ overview.services.redis ? 'Доступен' : 'Недоступен' }}</dd></div>
          <div><dt>Почтовый сервис</dt><dd class="badge" :class="overview.services.smtp_configured ? 'purple' : 'amber'">{{ overview.services.smtp_configured ? 'Настроен' : 'Не настроен' }}</dd></div>
        </dl><p v-if="!overview.services.smtp_configured" class="muted">Письма не отправляются. Для включения отправки настройте SMTP на сервере.</p></article>
        <article class="panel" v-if="overview"><h2>Рыночные данные</h2><dl class="service-list">
          <div><dt>Инструменты</dt><dd>{{ number(overview.counts.instruments) }}</dd></div>
          <div><dt>Выплаты</dt><dd>{{ number(overview.counts.payments) }}</dd></div>
          <div><dt>Обновление котировок</dt><dd>{{ date(overview.last_market_update) }}</dd></div>
          <div>
            <dt id="nightly-sync-label">Ночная синхронизация</dt>
            <dd class="nightly-sync-control">
              <span id="nightly-sync-status">{{ overview.sync_enabled ? `${overview.sync_at} МСК` : 'Отключена' }}</span>
              <button
                type="button"
                class="nightly-sync-switch"
                role="switch"
                :aria-checked="overview.sync_enabled"
                aria-labelledby="nightly-sync-label"
                aria-describedby="nightly-sync-status"
                :disabled="loading || busy"
                @click="toggleNightlySync"
              ></button>
            </dd>
          </div>
        </dl></article>
        <article class="panel sync-panel"><div class="section-heading"><h2>Синхронизация MOEX</h2><span v-if="syncState.job.state !== 'never_started'" class="badge" :class="syncState.job.running ? 'purple' : 'neutral'">{{ syncLabel }}</span></div>
          <div v-if="syncState.progress.updated_at" class="sync-detail"><strong>{{ syncState.progress.stage || 'Подготовка' }}</strong><p>{{ syncState.progress.detail }}</p><progress v-if="syncState.progress.total" :value="syncState.progress.done" :max="syncState.progress.total"></progress><p v-if="syncState.progress.total">Обработано {{ number(syncState.progress.done) }} из {{ number(syncState.progress.total) }}</p><small>Обновлено: {{ date(syncState.progress.updated_at) }}</small></div>
          <p v-if="syncState.job.error" class="notice error">{{ syncState.job.error }}</p>
          <p v-if="pollError" class="notice error" role="alert">{{ pollError }}</p>
          <button class="button primary" :disabled="busy || syncState.job.running" @click="askSync">{{ syncState.job.running ? 'Синхронизация выполняется…' : 'Запустить синхронизацию' }}</button>
        </article>
      </section>

      <section v-show="tab === 'audit'" class="panel"><div class="section-heading"><div><h2>Журнал действий</h2><p class="muted">Создание аккаунтов, изменения доступа и управление синхронизацией.</p></div></div>
        <div class="table-scroll"><table><thead><tr><th>Время</th><th>Администратор</th><th>Действие</th><th>Объект</th><th>Изменения</th></tr></thead><tbody>
          <tr v-for="entry in audit.items" :key="entry.id"><td>{{ date(entry.created_at) }}</td><td>{{ entry.actor_username }}</td><td>{{ actionLabels[entry.action] || entry.action }}</td><td>{{ entry.target_user_id ? `Пользователь #${entry.target_user_id}` : 'Система' }}</td><td>{{ describeChanges(entry.changes) }}</td></tr>
          <tr v-if="!audit.items.length"><td colspan="5" class="empty">Записей пока нет.</td></tr>
        </tbody></table></div>
        <div class="pagination"><span>Записей: {{ number(audit.total) }} · Страница {{ audit.page }}</span><div><button class="button" :disabled="audit.page <= 1 || loading" @click="loadAudit(audit.page - 1)">Назад</button><button class="button" :disabled="audit.page * audit.page_size >= audit.total || loading" @click="loadAudit(audit.page + 1)">Далее</button></div></div>
      </section>

      <dialog ref="confirmDialog" class="modal" @cancel="cancelConfirm"><form @submit.prevent="performAction"><h2>{{ pending?.title }}</h2><p v-if="pending?.user"><strong>{{ pending.user.username }}</strong> · {{ pending.user.email }}</p><p>{{ pending?.description }}</p><p v-if="dialogError" class="notice error" role="alert">{{ dialogError }}</p><div class="modal-actions"><button type="button" class="button" :disabled="busy" @click="closeConfirm">Отмена</button><button class="button primary" :disabled="busy">{{ busy ? 'Выполнение…' : 'Подтвердить' }}</button></div></form></dialog>

      <dialog ref="createDialog" class="modal" @cancel="cancelCreate"><form @submit.prevent="createUser"><h2>Создать аккаунт</h2><p class="muted">Технический администратор получает доступ к управлению сайтом. Почта нового аккаунта будет подтверждена вручную.</p>
        <label>Тип аккаунта<select v-model="newUser.role"><option value="admin">Администратор</option><option value="user">Пользователь</option></select></label>
        <label>Имя пользователя<input v-model="newUser.username" required minlength="3" maxlength="100" autocomplete="off" /></label>
        <label>Email<input v-model="newUser.email" required type="email" autocomplete="off" /></label>
        <label>Пароль<input v-model="newUser.password" required type="password" minlength="8" maxlength="72" autocomplete="new-password" /></label>
        <p v-if="dialogError" class="notice error" role="alert">{{ dialogError }}</p><div class="modal-actions"><button type="button" class="button" :disabled="busy" @click="closeCreate">Отмена</button><button class="button primary" :disabled="busy">{{ busy ? 'Создание…' : 'Создать аккаунт' }}</button></div>
      </form></dialog>
    </main>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import AppHeader from '../components/AppHeader.vue'
import { useAuthStore } from '../stores/auth'
import api from '../services/api'

const auth = useAuthStore()
const router = useRouter()
const overview = ref(null)
const users = ref({ items: [], total: 0, page: 1, page_size: 20 })
const audit = ref({ items: [], total: 0, page: 1, page_size: 20 })
const filters = ref({ q: '', role: '', active: '', verified: '' })
let appliedFilters = {}
const tab = ref('users')
const tabs = [{ id: 'users', label: 'Пользователи' }, { id: 'system', label: 'Система и данные' }, { id: 'audit', label: 'Журнал действий' }]
const error = ref(''), message = ref(''), pollError = ref(''), dialogError = ref('')
const loading = ref(false), usersLoading = ref(false), busy = ref(false)
const pending = ref(null), confirmDialog = ref(null), createDialog = ref(null)
const newUser = ref({ role: 'admin', username: '', email: '', password: '' })
const syncState = ref({ job: {}, progress: {} })
const cards = computed(() => overview.value ? [
  { label: 'Пользователи', value: overview.value.counts.users, detail: `Активных: ${overview.value.counts.active_users}` },
  { label: 'Ожидают подтверждения', value: overview.value.counts.unverified_users, detail: 'Адрес электронной почты' },
  { label: 'Администраторы', value: overview.value.counts.admins, detail: 'Технические аккаунты' },
  { label: 'Портфели', value: overview.value.counts.portfolios, detail: 'Созданы пользователями' },
] : [])
const syncLabel = computed(() => ({
  in_progress: 'Выполняется',
  completed: 'Завершена',
  completed_with_errors: 'Завершена с ошибками',
  failed: 'Ошибка',
  cancelled: 'Отменена',
})[syncState.value.job.state] || 'Нет данных')
const actionLabels = { 'user.created': 'Создание аккаунта', 'user.updated': 'Изменение аккаунта', 'admin.bootstrap': 'Создание первого администратора', 'sync.requested': 'Запрос синхронизации', 'sync.schedule_updated': 'Изменение ночного расписания' }
const number = value => new Intl.NumberFormat('ru-RU').format(value || 0)
const date = value => value ? new Date(value).toLocaleString('ru-RU') : 'Нет данных'
const fieldLabels = { role: 'Роль', is_active: 'Доступ', is_verified: 'Почта', username: 'Имя', enabled: 'Ночная синхронизация включена' }
function display(value) { return ({ true: 'Да', false: 'Нет', user: 'Пользователь', admin: 'Администратор' })[String(value)] ?? String(value) }
function describeChanges(changes) {
  return Object.entries(changes).map(([key, value]) => `${fieldLabels[key] || key}: ${value && typeof value === 'object' ? `${display(value.before)} → ${display(value.after)}` : display(value)}`).join('; ') || '—'
}
function errorText(err) {
  if (err.response?.status === 403) {
    auth.fetchUser().then(() => router.replace('/portfolio'))
    return 'Доступ к администрированию отозван.'
  }
  const detail = err.response?.data?.detail
  return typeof detail === 'string' ? detail : 'Не удалось выполнить запрос. Проверьте соединение и повторите.'
}
async function loadUsers(page = 1) {
  usersLoading.value = true
  try { users.value = (await api.get('/admin/users', { params: { ...appliedFilters, page } })).data }
  catch (err) { error.value = errorText(err) }
  finally { usersLoading.value = false }
}
async function searchUsers() {
  appliedFilters = Object.fromEntries(Object.entries(filters.value).filter(([, value]) => value !== ''))
  error.value = ''
  await loadUsers(1)
}
async function loadAudit(page = 1) {
  try { audit.value = (await api.get('/admin/audit', { params: { page } })).data }
  catch (err) { error.value = errorText(err) }
}
async function loadOverview() {
  overview.value = (await api.get('/admin/overview')).data
  syncState.value = { job: overview.value.sync, progress: overview.value.progress }
}
async function refreshAll() {
  loading.value = true
  error.value = ''
  try { await Promise.all([loadOverview(), loadUsers(users.value.page), loadAudit(audit.value.page)]) }
  catch (err) { error.value = errorText(err) }
  finally { loading.value = false }
}
async function toggleNightlySync() {
  if (busy.value || loading.value || !overview.value) return
  busy.value = true
  error.value = ''
  message.value = ''
  try {
    const { data } = await api.put('/admin/sync/schedule', { enabled: !overview.value.sync_enabled })
    overview.value.sync_enabled = data.enabled
    message.value = data.enabled
      ? `Ночная синхронизация включена. Запуск ежедневно в ${overview.value.sync_at} МСК.`
      : 'Ночная синхронизация отключена.'
    await refreshAll()
  } catch (err) {
    error.value = errorText(err)
  } finally {
    busy.value = false
  }
}
function ask(user, updates, title, description) {
  pending.value = { user, updates, title, description, kind: 'user' }
  dialogError.value = ''
  confirmDialog.value.showModal()
}
function askSync() {
  pending.value = { title: 'Запустить синхронизацию MOEX', description: 'Будут загружены и обновлены инструменты и выплаты. Операция создаёт нагрузку на сервер.', kind: 'sync' }
  dialogError.value = ''
  confirmDialog.value.showModal()
}
function closeConfirm() { confirmDialog.value.close(); pending.value = null }
function cancelConfirm(event) { if (busy.value) event.preventDefault() }
function closeCreate() { createDialog.value.close(); newUser.value.password = '' }
function cancelCreate(event) { if (busy.value) event.preventDefault(); else newUser.value.password = '' }
function openCreate() { newUser.value = { role: 'admin', username: '', email: '', password: '' }; dialogError.value = ''; createDialog.value.showModal() }
async function performAction() {
  busy.value = true
  dialogError.value = ''
  try {
    if (pending.value.kind === 'sync') await api.post('/admin/sync')
    else await api.patch(`/admin/users/${pending.value.user.id}`, pending.value.updates)
    message.value = pending.value.kind === 'sync' ? 'Синхронизация запущена в фоне.' : 'Изменения сохранены.'
    closeConfirm()
    await refreshAll()
  } catch (err) { dialogError.value = errorText(err) }
  finally { busy.value = false }
}
async function createUser() {
  if (new TextEncoder().encode(newUser.value.password).length > 72) { dialogError.value = 'Пароль должен занимать не более 72 байт UTF-8.'; return }
  busy.value = true
  dialogError.value = ''
  try {
    await api.post('/admin/users', newUser.value)
    closeCreate()
    message.value = 'Аккаунт создан. Почта подтверждена.'
    await searchUsers()
    await refreshAll()
  } catch (err) { dialogError.value = errorText(err) }
  finally { busy.value = false }
}
let timer, polling = false, disposed = false
async function poll() {
  if (polling || busy.value || loading.value || disposed) return
  polling = true
  try {
    const wasRunning = syncState.value.job.running
    syncState.value = (await api.get('/admin/sync')).data
    pollError.value = ''
    if (wasRunning && !syncState.value.job.running && !busy.value) await refreshAll()
  } catch (err) { pollError.value = errorText(err) }
  finally { polling = false }
}
onMounted(async () => { await refreshAll(); if (!disposed) timer = setInterval(poll, 5000) })
onUnmounted(() => { disposed = true; clearInterval(timer); newUser.value.password = '' })
</script>

<style scoped>
.admin-page{min-height:100vh;background:#f5f6fa;color:#1a1a2e;font-family:inherit}.admin-main{max-width:1440px;margin:0 auto;padding:32px}.page-heading,.section-heading,.pagination{display:flex;align-items:center;justify-content:space-between;gap:20px}.page-heading{margin-bottom:28px}.eyebrow{font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:#4f46e5;font-weight:700;margin:0 0 8px}h1{font-size:30px;margin:0 0 10px}h2{font-size:20px;margin:0 0 10px}.muted{color:#6b7280;font-size:14px;line-height:1.6;margin:6px 0}.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:18px;margin-bottom:28px}.stat,.panel{background:#fff;border:1px solid #e8e8f0;border-radius:14px;padding:24px}.stat{display:flex;flex-direction:column;gap:12px}.stat span{font-size:14px;color:#6b7280}.stat strong{font-size:32px;font-variant-numeric:tabular-nums}.stat small{color:#6b7280}.tabs{display:flex;gap:6px;border-bottom:1px solid #e2e4ec;margin-bottom:24px}.tabs button{padding:14px 18px;background:transparent;border:0;border-bottom:3px solid transparent;color:#6b7280;font-size:14px;font-weight:600;cursor:pointer}.tabs .selected{color:#4f46e5;border-bottom-color:#4f46e5}.button{background:#fff;border:1px solid #dfe1ea;border-radius:8px;padding:10px 16px;color:#33364b;font-weight:600;cursor:pointer;font-size:13px}.button:hover{background:#f1f2fa}.button.primary{background:#4f46e5;border-color:#4f46e5;color:#fff}.button.primary:hover{background:#4338ca}button:disabled{opacity:.5;cursor:not-allowed}button:focus-visible,input:focus-visible,select:focus-visible{outline:3px solid #a5b4fc;outline-offset:2px}.filters{display:flex;align-items:flex-end;gap:12px;margin:24px 0;flex-wrap:wrap}label{display:flex;flex-direction:column;gap:7px;font-size:13px;color:#4b5563;font-weight:500}.search{flex:1;min-width:200px}input,select{border:1px solid #dfe1ea;border-radius:8px;padding:10px 12px;font:inherit;background:#fff;color:#1a1a2e;box-sizing:border-box;min-height:40px}.table-scroll{overflow:auto}table{width:100%;border-collapse:collapse;font-size:13px;text-align:left}th{color:#6b7280;font-weight:600;font-size:12px;background:#f8f9fc;padding:14px 12px;white-space:nowrap}td{padding:16px 12px;border-bottom:1px solid #eff0f5;vertical-align:top}td small{display:block;color:#6b7280;margin-top:5px}td strong{font-weight:600}.badge{display:inline-block;font-size:12px;font-weight:600;border-radius:6px;padding:5px 8px;white-space:nowrap}.green{color:#13734c;background:#eaf8ef}.red{color:#b42336;background:#fef0f1}.purple{color:#5b42c3;background:#efedff}.neutral{color:#596174;background:#f0f2f6}.amber{color:#8f5906;background:#fff5da}.row-actions{display:flex;gap:9px;flex-direction:column;align-items:flex-start;max-width:210px}.text-button{background:none;border:0;color:#4f46e5;cursor:pointer;padding:0;text-align:left;font:inherit}.text-button:hover{text-decoration:underline}.text-button.danger{color:#c73546}.self{font-size:10px;background:#eeedff;color:#4f46e5;padding:3px 6px;border-radius:4px;margin-left:8px}.pagination{font-size:13px;color:#6b7280;padding-top:20px}.pagination>div{display:flex;gap:8px}.empty{text-align:center;padding:40px;color:#6b7280}.system-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px}.sync-panel{grid-column:1/-1}.service-list{margin:18px 0}.service-list>div{display:flex;justify-content:space-between;align-items:center;gap:16px;padding:12px 0;border-bottom:1px solid #eff0f5;font-size:14px}.service-list dt{color:#6b7280}.service-list dd{margin:0;text-align:right}.sync-detail{background:#f8f9fc;border-radius:8px;padding:18px;margin:20px 0;font-size:14px}.sync-detail p{margin:10px 0}.sync-detail small{color:#6b7280}progress{width:100%;accent-color:#4f46e5}.sync-panel>.button{margin-top:16px}.notice{padding:14px 18px;border-radius:8px;font-size:14px;line-height:1.6;overflow-wrap:anywhere}.error{background:#fef0f1;color:#b42336}.success{background:#eaf8ef;color:#13734c}.modal{border:1px solid #e8e8f0;border-radius:16px;box-shadow:0 24px 80px #1a1a2e33;max-width:480px;width:calc(100% - 64px);padding:28px;color:#1a1a2e;max-height:85vh;overflow-y:auto}.modal::backdrop{background:#15172c66}.modal p{line-height:1.6;font-size:14px}.modal label{margin:16px 0}.modal-actions{display:flex;justify-content:flex-end;gap:10px;margin-top:24px}@media(max-width:1000px){.stats{grid-template-columns:repeat(2,minmax(0,1fr))}.system-grid{grid-template-columns:1fr}.page-heading,.section-heading{align-items:flex-start;flex-wrap:wrap}}@media(max-width:600px){.admin-main{padding:20px 12px}.panel,.stat{padding:16px}.stats{gap:10px}.stat strong{font-size:26px}h1{font-size:25px}.tabs{overflow-x:auto}.tabs button{white-space:nowrap;padding:12px}.filters>label{flex:1;min-width:140px}.pagination{align-items:flex-start;flex-wrap:wrap}.modal{padding:20px}}
.nightly-sync-control {
  display: flex;
  align-items: center;
  gap: 10px;
}
.nightly-sync-switch {
  display: inline-flex;
  align-items: center;
  flex: 0 0 44px;
  width: 44px;
  height: 24px;
  padding: 3px;
  border: none;
  border-radius: 12px;
  background: #64748b;
  cursor: pointer;
}
.nightly-sync-switch::before {
  content: '';
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: #fff;
}
.nightly-sync-switch[aria-checked="true"] {
  justify-content: flex-end;
  background: #4f46e5;
}
</style>
