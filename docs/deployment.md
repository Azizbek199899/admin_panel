# Бесплатное размещение 24/7

## Выбор площадки

Основной вариант — VM Oracle Cloud Always Free, если подходящий ресурс доступен вашему аккаунту и региону. Это обычный Linux-сервер, на котором бот работает постоянно через `systemd`; постоянный диск VM хранит SQLite. Условия бесплатности, квоты и доступность ресурсов провайдера могут меняться, а непрерывная доступность не является гарантией SLA. Не вводите платёжные данные на сторонних страницах, которые обещают бесплатный сервер.

## Развёртывание

1. Создайте VM с Ubuntu 24.04 LTS: проект требует Python 3.11 или новее. Оставьте закрытыми все входящие порты, кроме SSH, ограничив SSH своим IP, если это возможно. Боту не нужен входящий HTTP-порт: он использует Telegram long polling.
2. Подключитесь по SSH, обновите Ubuntu и установите Python, `venv`, `pip` и SQLite CLI. Создайте отдельного системного пользователя:

   ```bash
   sudo apt update
   sudo apt install -y python3 python3-venv python3-pip sqlite3 cron
   python3 --version
   sudo adduser --system --group --home /opt/usupov-rp-bot usupovbot
   ```

3. Скопируйте проект через SFTP/SCP во временный каталог, доступный вашему SSH-пользователю, например `~/usupov-rp-bot`. Не копируйте `.env`, `.venv` и локальную папку `data/`. Затем установите файлы в `/opt` и настройте владельца:

   ```bash
   sudo install -d -o usupovbot -g usupovbot -m 750 /opt/usupov-rp-bot
   sudo cp -a "$HOME/usupov-rp-bot/." /opt/usupov-rp-bot/
   sudo chown -R usupovbot:usupovbot /opt/usupov-rp-bot
   cd /opt/usupov-rp-bot
   sudo -u usupovbot python3 -m venv /opt/usupov-rp-bot/.venv
   sudo -u usupovbot /opt/usupov-rp-bot/.venv/bin/python -m pip install -r requirements.txt
   sudo -u usupovbot mkdir -p /opt/usupov-rp-bot/data
   ```

   Важно запускать `pip install -r requirements.txt` из `/opt/usupov-rp-bot`: файл устанавливает пакет как `-e .`, путь к которому разрешается относительно текущего каталога.

4. Создайте `/opt/usupov-rp-bot/.env`:

   ```bash
   sudo nano /opt/usupov-rp-bot/.env
   ```

   Заполните `BOT_TOKEN`, `OWNER_TELEGRAM_IDS`, `INVITE_PEPPER` и `DATABASE_PATH=data/usupov.sqlite3`. В `OWNER_TELEGRAM_IDS` перечислите ID через запятую; каждому будет выдан полный доступ Главного администратора. Укажите только новый, не публиковавшийся токен. Для `INVITE_PEPPER` используйте случайную строку длиной минимум 32 символа. Затем ограничьте доступ и проверьте настройки, не запуская polling:

   ```bash
   sudo chown usupovbot:usupovbot /opt/usupov-rp-bot/.env
   sudo chmod 600 /opt/usupov-rp-bot/.env
   sudo -u usupovbot /opt/usupov-rp-bot/.venv/bin/python -c "from usupov_rp_bot.config import load_settings; load_settings(); print('Конфигурация OK')"
   ```

5. Создайте `/etc/systemd/system/usupov-rp-bot.service`:

   ```ini
   [Unit]
   Description=USUPOV RP Telegram administration bot
   Wants=network-online.target
   After=network-online.target

   [Service]
   Type=simple
   User=usupovbot
   WorkingDirectory=/opt/usupov-rp-bot
   EnvironmentFile=/opt/usupov-rp-bot/.env
   ExecStart=/opt/usupov-rp-bot/.venv/bin/python -m usupov_rp_bot
   Restart=on-failure
   RestartSec=5
   NoNewPrivileges=true
   PrivateTmp=true
   UMask=0077

   [Install]
   WantedBy=multi-user.target
   ```

6. Включите автозапуск и проверьте состояние:

   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now usupov-rp-bot
   sudo systemctl status usupov-rp-bot
   sudo journalctl -u usupov-rp-bot -f
   ```

7. Откройте бота в Telegram и проверьте `/start`, выдачу тестового приглашения, регистрацию, отправку отчёта и одобрение руководством.

## Резервные копии и восстановление

Храните резервные копии вне каталога приложения и ограничьте доступ к ним: база содержит Telegram ID и служебные данные. Перед первой копией создайте защищённый каталог:

```bash
sudo install -d -o root -g root -m 700 /var/backups/usupov-rp-bot
```

Для корректной копии работающей SQLite-базы используйте SQLite `.backup`, а не копирование файла во время записи. Создайте root-скрипт датированных копий с хранением последних 14 дней:

```bash
sudo tee /usr/local/sbin/backup-usupov-rp-bot >/dev/null <<'EOF'
#!/bin/sh
set -eu
backup_dir=/var/backups/usupov-rp-bot
stamp=$(/usr/bin/date +%F-%H%M%S)
/usr/bin/sqlite3 /opt/usupov-rp-bot/data/usupov.sqlite3 ".backup '$backup_dir/usupov-$stamp.sqlite3'"
/usr/bin/find "$backup_dir" -type f -name 'usupov-*.sqlite3' -mtime +14 -delete
EOF
sudo chmod 700 /usr/local/sbin/backup-usupov-rp-bot
```

Запланируйте ежедневный запуск от root через cron:

```bash
sudo crontab -e
```

Добавьте строку:

```cron
15 3 * * * /usr/local/sbin/backup-usupov-rp-bot >> /var/log/usupov-rp-bot-backup.log 2>&1
```

Выполните скрипт вручную один раз и проверьте, что файл появился в `/var/backups/usupov-rp-bot`. Периодически выполняйте пробное восстановление в отдельный временный файл. После обновления кода используйте `systemctl restart usupov-rp-bot`, затем проверяйте `systemctl status` и журнал. Для проверки доступности достаточно контролировать `systemctl is-active usupov-rp-bot`; при необходимости добавьте внешний мониторинг. Не используйте бесплатные веб-сервисы, которые «будят» бота HTTP-запросом: у polling-бота нет веб-эндпоинта.