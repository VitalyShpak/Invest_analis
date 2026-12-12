#!/usr/bin/env bash
# Скрипт для обновления всех рыночных данных с MOEX
# Запуск из корня: docker compose exec backend bash app/scripts/update_all_moex.sh

set -e

echo "============================================================"
echo "  ОБНОВЛЕНИЕ ВСЕХ РЫНОЧНЫХ ДАННЫХ С MOEX"
echo "  Время начала: $(date '+%Y-%m-%d %H:%M:%S')"
echo "============================================================"

cd "$(dirname "$0")/../.."

echo ""
echo "▶️  Загрузка акций..."
python -m app.scripts.load_moex_stocks

echo ""
echo "▶️  Загрузка облигаций..."
python -m app.scripts.load_moex_bonds

echo ""
echo "▶️  Загрузка ETF..."
python -m app.scripts.load_moex_funds

echo ""
echo "▶️  Загрузка фьючерсов..."
python -m app.scripts.load_moex_futures

echo ""
echo "▶️  Загрузка опционов..."
python -m app.scripts.load_moex_options

echo ""
echo "▶️  Загрузка валют..."
python -m app.scripts.load_moex_currency
python -m app.scripts.load_moex_currency_rates

echo ""
echo "============================================================"
echo "  ОБНОВЛЕНИЕ ЗАВЕРШЕНО"
echo "  Время окончания: $(date '+%Y-%m-%d %H:%M:%S')"
echo "============================================================"
