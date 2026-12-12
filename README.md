```markdown
# Invest Analis

Invest Analis — веб-приложение для анализа инвестиционного портфеля и рыночных инструментов. Проект включает backend на FastAPI и frontend на Vue/Vite.

## Возможности

- регистрация и авторизация пользователей;
- работа с инвестиционным портфелем;
- просмотр рыночных инструментов;
- аналитика портфеля и финансовых показателей;
- загрузка и обновление данных MOEX;
- поддержка дивидендов, купонов и других выплат;
- REST API для взаимодействия frontend и backend.

## Стек технологий

### Backend

- Python
- FastAPI
- SQLAlchemy
- Pydantic
- JWT-авторизация
- PostgreSQL
- Docker

### Frontend

- Vue
- Vite
- Pinia
- Vue Router
- Axios
- Chart.js

## Структура проекта

```text
Invest_analis/
├── backend/
│   ├── app/
│   │   ├── certs/
│   │   │   └── moex-iss-root.pem
│   │   ├── models/
│   │   │   ├── __init__.py
│   │   │   ├── admin_audit.py
│   │   │   ├── currency_pair_rate.py
│   │   │   ├── data_sync_schedule.py
│   │   │   ├── market_data.py
│   │   │   ├── payments.py
│   │   │   ├── portfolio.py
│   │   │   ├── portfolio_free_funds_entry.py
│   │   │   ├── security_daily_price.py
│   │   │   └── user.py
│   │   ├── routers/
│   │   │   ├── __init__.py
│   │   │   ├── admin.py
│   │   │   ├── analytics.py
│   │   │   ├── auth.py
│   │   │   ├── maintenance.py
│   │   │   ├── market.py
│   │   │   ├── portfolio.py
│   │   │   └── users.py
│   │   ├── schemas/
│   │   │   ├── __init__.py
│   │   │   ├── admin.py
│   │   │   ├── market.py
│   │   │   ├── portfolio.py
│   │   │   └── user.py
│   │   ├── scripts/
│   │   │   ├── add_isin_to_market_data.py
│   │   │   ├── alter_market_data_name_512.py
│   │   │   ├── backfill_market_data_descriptions.py
│   │   │   ├── create_admin.py
│   │   │   ├── create_currency_pair_rates_table.py
│   │   │   ├── create_payments_tables.py
│   │   │   ├── create_portfolio_free_funds_entries_table.py
│   │   │   ├── create_security_daily_prices_table.py
│   │   │   ├── load_all_payments.py
│   │   │   ├── load_coupons.py
│   │   │   ├── load_daily_prices_all_stages.py
│   │   │   ├── load_daily_prices_bonds.py
│   │   │   ├── load_daily_prices_commodity.py
│   │   │   ├── load_daily_prices_crypto.py
│   │   │   ├── load_daily_prices_currency.py
│   │   │   ├── load_daily_prices_etf.py
│   │   │   ├── load_daily_prices_futures.py
│   │   │   ├── load_daily_prices_options.py
│   │   │   ├── load_daily_prices_stocks.py
│   │   │   ├── load_dividends.py
│   │   │   ├── load_fund_payments.py
│   │   │   ├── load_market_payments.py
│   │   │   ├── load_moex_bonds.py
│   │   │   ├── load_moex_catalog.py
│   │   │   ├── load_moex_currency.py
│   │   │   ├── load_moex_currency_rates.py
│   │   │   ├── load_moex_derivatives.py
│   │   │   ├── load_moex_etf.py
│   │   │   ├── load_moex_funds.py
│   │   │   ├── load_moex_futures.py
│   │   │   ├── load_moex_options.py
│   │   │   ├── load_moex_stocks.py
│   │   │   ├── migrate_payments_market_data_fk.py
│   │   │   ├── rebuild_all_company_descriptions.py
│   │   │   ├── run_payments_local.py
│   │   │   └── update_all_moex.sh
│   │   ├── services/
│   │   │   ├── __init__.py
│   │   │   ├── auth_service.py
│   │   │   ├── cache_service.py
│   │   │   ├── company_description_service.py
│   │   │   ├── email_service.py
│   │   │   ├── market_service.py
│   │   │   ├── mock_payments_service.py
│   │   │   ├── moex_service.py
│   │   │   ├── portfolio_optimization_service.py
│   │   │   ├── scheduled_data_sync_service.py
│   │   │   └── sync_progress_reporter.py
│   │   ├── utils/
│   │   │   └── security.py
│   │   ├── __init__.py
│   │   ├── config.py
│   │   ├── daily_price_history_loader.py
│   │   ├── database.py
│   │   ├── main.py
│   │   ├── moex_iss.py
│   │   ├── moex_iss_description.py
│   │   └── wikipedia_ru_company_summary.py
│   ├── scripts/
│   │   └── add_email_verification_columns.sql
│   ├── tests/
│   │   ├── unit/
│   │   │   ├── __init__.py
│   │   │   ├── test_admin_api.py
│   │   │   ├── test_analytics_api_metrics.py
│   │   │   ├── test_analytics_calculations.py
│   │   │   ├── test_market_and_optimization_helpers.py
│   │   │   ├── test_market_volume_bigint.py
│   │   │   ├── test_mock_payments_service.py
│   │   │   ├── test_moex_iss_payments.py
│   │   │   ├── test_moex_upsert_schema.py
│   │   │   └── test_portfolio_api_workflows.py
│   │   └── __init__.py
│   ├── .dockerignore
│   ├── .env.example
│   ├── Dockerfile
│   ├── requirements-dev.txt
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── components/
│   │   │   ├── analytics/
│   │   │   │   ├── AnalyticsTabs.vue
│   │   │   │   ├── ChartSection.vue
│   │   │   │   ├── CouponsSection.vue
│   │   │   │   ├── DiversificationSection.vue
│   │   │   │   ├── DividendsSection.vue
│   │   │   │   ├── IncomeSection.vue
│   │   │   │   ├── OverviewSection.vue
│   │   │   │   ├── PerformanceSection.vue
│   │   │   │   └── RiskSection.vue
│   │   │   ├── markets/
│   │   │   │   ├── AssetCard.vue
│   │   │   │   ├── AssetClassTabs.vue
│   │   │   │   └── AssetsGrid.vue
│   │   │   ├── portfolio/
│   │   │   │   ├── AddAssetButton.vue
│   │   │   │   ├── AddAssetModal.vue
│   │   │   │   ├── AssetsListWidget.vue
│   │   │   │   ├── CreatePortfolioModal.vue
│   │   │   │   ├── DeletePortfolioModal.vue
│   │   │   │   ├── EditFundsModal.vue
│   │   │   │   ├── FreeFundsWidget.vue
│   │   │   │   └── PortfolioValueWidget.vue
│   │   │   ├── AppHeader.vue
│   │   │   ├── AssetModal.vue
│   │   │   ├── DeleteAssetModal.vue
│   │   │   ├── HeaderPortfolioSelect.vue
│   │   │   ├── HeaderSearch.vue
│   │   │   └── HeaderSimpleSearch.vue
│   │   ├── router/
│   │   │   └── index.js
│   │   ├── services/
│   │   │   └── api.js
│   │   ├── stores/
│   │   │   ├── auth.js
│   │   │   ├── market.js
│   │   │   └── portfolio.js
│   │   ├── utils/
│   │   │   └── analyticsFormatters.js
│   │   ├── views/
│   │   │   ├── AdminView.vue
│   │   │   ├── AnalyticsView.vue
│   │   │   ├── ForgotPasswordView.vue
│   │   │   ├── HomeView.vue
│   │   │   ├── LoginView.vue
│   │   │   ├── MarketsView.vue
│   │   │   ├── PortfolioView.vue
│   │   │   ├── RegisterView.vue
│   │   │   └── VerifyEmailView.vue
│   │   ├── App.vue
│   │   └── main.js
│   ├── tests/
│   │   └── unit/
│   │       ├── analyticsPaymentsSections.test.mjs
│   │       ├── portfolioComponentsCoverage.test.mjs
│   │       └── portfolioUiWorkflows.test.mjs
│   ├── .dockerignore
│   ├── Dockerfile
│   ├── index.html
│   ├── package-lock.json
│   ├── package.json
│   └── vite.config.js
├── .gitignore
├── 1.txt
├── compose.yaml
└── README.md
```

## Установка и запуск

### 1. Клонирование репозитория

```bash
git clone https://github.com/VitalyShpak9222/Invest_analis.git
cd Invest_analis
```

### 2. Настройка backend

```bash
cd backend
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

Создайте файл `.env` на основе `.env.example` и укажите необходимые переменные окружения.

Пример запуска backend:

```bash
uvicorn app.main:app --reload
```

Backend будет доступен по адресу:

```text
http://localhost:8000
```

Документация API:

```text
http://localhost:8000/docs
```

### 3. Настройка frontend

```bash
cd frontend
npm install
npm run dev
```

Frontend будет доступен по адресу:

```text
http://localhost:5173
```

## Переменные окружения

Для работы проекта требуется файл `.env` в папке `backend`.

Пример переменных можно посмотреть в файле:

```text
backend/.env.example
```

## Работа с данными MOEX

В backend присутствуют скрипты для загрузки и обновления рыночных данных:

```text
backend/app/scripts/
```

Они используются для загрузки информации об акциях, облигациях, фондах, валютах, фьючерсах, опционах и выплатах.

## Сборка frontend

```bash
cd frontend
npm run build
```

Готовая сборка создаётся в папке:

```text
frontend/dist
```
## Автор

Vitaly Shpak
```
