# Курс биткоина — @kurs_bitkoina_bot

Telegram-бот: курс биткоина в долларах (Binance) и рублях (по курсу ЦБ РФ),
изменение за 24 часа, диапазон 24ч, топ криптовалют (BTC, ETH, TON, SOL, BNB, XRP, DOGE).

## Запуск

```sh
docker compose up -d --build
```

Токен — в `.env` рядом с compose-файлом.

## Команды

/start — курс биткоина
/price — обновить курс
/top — топ криптовалют
/help — справка
/admin — статистика (только ADMIN_IDS)
