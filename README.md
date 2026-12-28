# OZTA SMART 0.3.0

Моніторинг фізичних дисків у Home Assistant: SATA / HDD / SSD, NVMe, SCSI / SAS, якщо контролер і драйвер віддають SMART. Єдиний огляд, кольорові показники, історія, графіки, CSV та сутності для автоматизацій. Без хмарного сервісу.

## Перше встановлення (Home Assistant OS)

1. Додайте репозиторій застосунків: `https://github.com/nemashkalo-source/OZTA-SMART`. Встановіть **OZTA SMART**.
2. Установіть інтеграцію **OZTA SMART** із репозиторію [OZTA-SMART-Integration](https://github.com/nemashkalo-source/OZTA-SMART-Integration) через ваш менеджер користувацьких інтеграцій (HACS / Marketplace). Якщо HA запропонує перезапуск, виконайте його.
3. У картці застосунку вимкніть режим захисту **лише для цього застосунку** (потрібен доступ до фізичних дисків), увімкніть «Показати на бічній панелі» і запустіть. Не вводьте токен. 
4. У Налаштування → Пристрої та служби підтвердьте знайдену інтеграцію OZTA SMART. Якщо сповіщення ще немає, натисніть «Додати інтеграцію → OZTA SMART → Цей Home Assistant (автоматично)». Зачекайте першого читання; за потреби перезапустіть застосунок після встановлення інтеграції.
5. Відкрийте OZTA SMART у бічній панелі. Історія збирається автоматично, навіть якщо ви не відкривали сторінку.

## Додати Linux / OMV / Ubuntu / Debian

У Налаштування → Пристрої та служби → OZTA SMART → Додати хаб → Інший комп’ютер за IP введіть його приватну IPv4-адресу. Відкрийте термінал саме на тій машині (локально або через SSH), виконайте одну команду з діалогу, потім підтвердьте діалог у HA. Потрібні Python 3, curl, sha256sum, systemd, права root або sudo, доступ машини до GitHub. За необхідності команда встановлює відсутні smartmontools, openssl, iproute2 на Debian-сумісній системі.

Команда перевіряє SHA-256 файлів, створює або оновлює тільки службу ozta-smart-agent, а постійні облікові дані HA отримує після криптографічної перевірки. Тимчасовий секрет дійсний на агенті не більш як 15 хвилин; не публікуйте його. Інші служби, диски та firewall не змінюються. Якщо firewall блокує, адміністратор дозволяє HA доступ до TCP 9108. Порт не відкривати в Інтернет. Підключення лише за IP до довільної машини без її дозволу неможливе.

Підтримка: HAOS на amd64/aarch64; віддалені машини — Linux із systemd, рекомендовано Debian/Ubuntu/OMV. Windows/macOS у цьому випуску не підтримуються. USB-адаптери, RAID і віртуальні диски можуть не передавати SMART.

## Автоматизації

Налаштування → Пристрої та служби → OZTA SMART → виберіть накопичувач. Основні показники та три бінарні стани («Попередження SMART» — будь-яка проблема; «Попередження (некритичне)»; «Критичний стан SMART») доступні як звичайні сутності HA. Створюйте автоматизації за числовим порогом, станом або недоступністю. Додаткові показники NVMe/SCSI та числові ATA-атрибути можна увімкнути окремо у списку вимкнених сутностей. Усі доступні виміри в панелі мають незалежну історію, незалежно від того, чи їх увімкнено для HA Recorder.

## Оновлення
Оновіть застосунок до 0.3.0 та інтеграцію до 0.2.5 поверх наявних. Не видаляйте нічого. Наявні токени, TLS, ID, сутності та історія зберігаються; старі Linux-агенти 0.2.4/0.2.9 продовжують працювати. Старому агенту не потрібно повторне підключення. Для нового спрощеного підключення потрібна інтеграція 0.2.5 та Linux-агент 0.3.0, який команда встановлює сама. Ручний режим збережено як додатковий.

## Quick start (English)

Install this Home Assistant OS app and [the matching custom integration](https://github.com/nemashkalo-source/OZTA-SMART-Integration). Enable hardware access by disabling protection mode for this app only, start it, and confirm the discovered OZTA SMART integration. Leave the token empty on a new install. Enable the sidebar entry to view disks, SMART history and CSV.

To add a Debian/Ubuntu/OMV computer, choose **Add hub → Another computer by IP**, enter its private IPv4 address, run the generated command in a terminal on that computer with root/sudo access, then submit the HA dialog. Credentials and TLS pins are exchanged automatically. The command verifies the release hashes and does not edit firewall rules. TCP 9108 must be reachable from HA. Do not expose the port to the Internet. Windows and macOS agents are not included in this release.
