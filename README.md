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
├── backend/          # Серверная часть приложения
│   ├── app/          # Основной код backend
│   ├── tests/        # Тесты backend
│   └── requirements.txt
│
├── frontend/         # Клиентская часть приложения
│   ├── src/          # Исходный код frontend
│   ├── public/       # Публичные файлы
│   └── package.json
│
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
