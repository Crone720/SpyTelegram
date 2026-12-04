<p align="center">
  <a href="https://t.me/nodehost_bot?start=638">
    <img src="https://raw.githubusercontent.com/Crone720/Discord-AutoVoice/refs/heads/main/readme-components/NodeHost%20-%20%20Github%20banner.png" width="100%" alt="NodeHost">
  </a>
</p>

<p align="center">
  <a href="https://t.me/FoxyProxyShopBot?start=r_40801536">
    <img src="assets/foxyproxy.png" width="100%" alt="FoxyProxy">
  </a>
</p>

<h1 align="center">SpyTelegram</h1>

<p align="center">
  <b>One-Page CLI-трекер активности и событий профиля пользователей Telegram</b>
</p>

---

## Возможности

- **One-Page CLI интерфейс** — экраны обновляются на месте без захламления истории консоли.
- **Отслеживание по `@username`, `t.me/...` или `ID`** с настраиваемым интервалом проверки (по умолчанию `30` сек, минимум `5` сек).
- **Двухколоночный выбор цели** — слева **Постоянное отслеживание**, справа **Недавние** (по 5 на странице), листание стрелками `↑`/`↓`, переключение колонок `←`/`→` или `Tab`, живое **автодополнение** при вводе.
- **Фоновое (background) отслеживание** — при первом добавлении пользователя можно выбрать постоянное отслеживание в фоне или разовый просмотр.
- **Настраиваемые события (Ивенты)**:
  - **Онлайн** (`В сети`, `Был недавно`, `Был 1 минуту назад` и т.д.)
  - **Новые подарки** (новый или открытый подарок в профиле)
  - **Скрытые подарки** (подарок скрыт из профиля)
  - **Новая история** (Telegram Stories)
  - **Смена аватарки**
  - **Изменение описания (Bio)**
- **Логи с точным временем `HH:MM:SS`** в SQLite (`aiosqlite`) и экспорт последних `N` записей (по умолчанию `15`, настраивается) в **`.json`**, **`.txt`** и минималистичный **`.html`** с возможностью открыть файл в один клик сразу после экспорта.
- **Уведомления Windows** — с защитой от дублирования (приходят только при входе в сеть, если ранее пользователь был не в сети или это первый лог) и настройкой включения/отключения **звука уведомлений**.
- **Системный трей Windows** — двойной клик ЛКМ открывает `cmd`, ПКМ показывает меню **Открыть / Выход**; закрытие `cmd` (`X` / `Alt+F4`) сворачивает программу в трей, не останавливая фоновое отслеживание.
- **Менеджер прокси (MTProto / SOCKS5 / HTTP)** — сохранение прокси в БД, поддержка `normal`, `dd`, `ee` (fake-TLS) и ссылок `tg://proxy?...`, автоматическая проверка при добавлении и **параллельный пинг всех сохранённых прокси** с цветовой индикацией (`< 250ms` зелёный, `250–1500ms` тёмно-жёлтый, `> 1500ms` / `Unavailable` красный).
- **Автозагрузка Windows и Linux** — ОС определяется автоматически: реестр `HKCU\...\Run` (`pythonw.exe`) на Windows или `systemctl --user` (`spytelegram.service`) на Linux.

---

## Установка

```bash
git clone https://github.com/Crone720/SpyTelegram.git
cd SpyTelegram
python -m venv .venv
```

**Windows (PowerShell):**
```powershell
.\.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

**Linux:**
```bash
source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

---

## Быстрый старт

1. Получите `api_id` и `api_hash` на [my.telegram.org](https://my.telegram.org).
2. Запустите `python main.py` и перейдите в **`[3] Настройки` → `[1] API ID и API Hash`**.
3. При необходимости настройте прокси в **`[3] Настройки` → `[8] Прокси`** (`A` — добавить, `P` — пинг всех сохранённых, `Enter` — выбрать).
4. Откройте **`[1] Отслеживать`**, введите `@username` или `ID` и выберите режим отслеживания.
5. Просматривайте и экспортируйте историю в **`[2] Проверить`**.

---

## Автор и ссылки

- **GitHub автора:** [github.com/Crone720](https://github.com/Crone720)
- **GitHub проекта:** [github.com/Crone720/SpyTelegram](https://github.com/Crone720/SpyTelegram)
- **Telegram-канал:** [t.me/laguna_vkripa](https://t.me/laguna_vkripa)
- **Сервисы:** [VPS (NodeHost)](https://t.me/nodehost_bot?start=638) · [Proxy (FoxyProxy)](https://t.me/FoxyProxyShopBot?start=r_40801536)

---

### Поддержать автора

<p align="center">
  <a href="https://t.me/xrocket?start=inv_8lGYV0lps4rBVjq">
    <img src="assets/xrocket.jpg" height="90" alt="Xrocket">
  </a>
  &nbsp;&nbsp;
  <a href="https://t.me/send?start=IV6HHjjxRRj1">
    <img src="assets/cryptobot.jpg" height="90" alt="Crypto Bot">
  </a>
</p>

<p align="center">
  <a href="https://t.me/xrocket?start=inv_8lGYV0lps4rBVjq">Xrocket</a> ·
  <a href="https://t.me/send?start=IV6HHjjxRRj1">Crypto Bot</a>
</p>
