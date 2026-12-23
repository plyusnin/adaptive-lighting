# Описание изменений форка (plyusnin/adaptive-lighting)

Этот документ описывает изменения форка относительно оригинального репозитория
[basnijholt/adaptive-lighting](https://github.com/basnijholt/adaptive-lighting).
Он нужен, чтобы при подтягивании обновлений из upstream было понятно, какие наши
правки сохранять и где возможны конфликты.

## Текущее состояние

- **Ветка форка:** `warm-on-low`. Предыдущая опубликованная версия: `b2e3d1e`.
- **Remotes:**
  - `origin` → https://github.com/plyusnin/adaptive-lighting
  - `upstream` → https://github.com/basnijholt/adaptive-lighting
- **Базовый upstream-коммит:** `5d71b09926f9dbb441a023b3db235648f7455b3d`
  (`upstream/main`, v1.35.1 + 18 коммитов). Слияние без переписывания истории.
- **Home Assistant:** HACS требует 2026.1.0 или новее.

Форк отличается от upstream **тремя функциональными фичами** (`warm-on-low` с
немедленной реакцией на физическое диммирование и команды HA, разгорание из нуля в
`adaptive_lighting.apply` и опциональный `color_temp_mode: sunset` в
[`color_and_brightness.py`](custom_components/adaptive_lighting/color_and_brightness.py)),
одним багфиксом (`adaptive_lighting.apply` и
transition) плюс несколькими вспомогательными файлами. Код —
[`switch.py`](custom_components/adaptive_lighting/switch.py) и обработчик после успешного вызова в
[`hass_utils.py`](custom_components/adaptive_lighting/hass_utils.py), две константы в
[`const.py`](custom_components/adaptive_lighting/const.py). Команда для
актуального списка отличий:

```powershell
git diff upstream/main HEAD -- custom_components/adaptive_lighting/switch.py
```

## Фича: warm-on-low

Цветовая температура делается **теплее при низкой яркости** (имитация диммирования
ламп накаливания). В upstream этого нет. Для ламп с native Kelvin расчёт выполняет `_color_adaptation_target`.
Обычная RGB-цель и новый режим Planckian XY остаются как в upstream.

Что добавлено:

1. **Параметр `brightness_override: int | None`** в `prepare_adaptation_data` —
   абсолютная яркость (0-255), к которой реально придёт лампа.
2. **Интерполяция цветовой температуры** в блоке расчёта `color_temp`:
   `ct = 2000 + (target - 2000) * (brightness_pct / 100)`.
   То есть 0% яркости → 2000K, 100% → штатная адаптивная цель.
   Порог 2000K **намеренно захардкожен** (не `min_color_temp`) — это важно для
   корректной работы плагина.
3. **Приоритет источника яркости** для расчёта цвета:
   `brightness_override` → адаптивная цель (`brightness_pct` из настроек) → текущая
   яркость лампы (`state.state == STATE_ON`).
4. **Уважение `brightness_override`:** при заданном override адаптивная яркость не
   выставляется (`brightness_override is None` в условии), чтобы не перезаписать
   запрошенную пользователем яркость; цвет подбирается под неё.
5. **Извлечение `brightness_override` в перехватчике `turn_on`**
   (`_service_interceptor_turn_on_single_light_handler` →
   `AdaptiveLightingManager._turn_on_brightness_override`): из
   `ATTR_BRIGHTNESS` / `ATTR_BRIGHTNESS_PCT` / `ATTR_BRIGHTNESS_STEP` /
   `ATTR_BRIGHTNESS_STEP_PCT` (последние два — относительно текущего состояния
   конкретной лампы). Override вычисляется **для каждой лампы** вызова и
   передаётся и в первую (общую) команду, и в per-member follow-up команды,
   которые upstream с v1.32 готовит отдельно для каждой лампы
   `multi_light_intercept` (`already_applied`). Иначе follow-up второй и
   последующих ламп снова отправлял бы адаптивную яркость поверх запрошенной.
6. **Импорты:** `ATTR_BRIGHTNESS_PCT/STEP/STEP_PCT` из `homeassistant.components.light`
   и `BRIGHTNESS_ATTRS` из `.adaptation_utils`.
7. **Немедленная реакция на ручное диммирование** — новый метод
   `_respond_to_on_to_on_event` + ветка `elif old_on and new_on:` в
   `state_changed_event_listener`. Это **единственный** сигнал, который HA получает,
   когда лампой управляют напрямую на уровне устройства (например, **диммер,
   привязанный к лампе через Zigbee Binding**): такие изменения не проходят через
   `light.turn_on` и не перехватываются. При внешнем изменении яркости она помечается
   manual (`LightControlAttributes.BRIGHTNESS`), и, если цвет ещё адаптируется, цвет
   немедленно переадаптируется под новую яркость (`force=True, transition=0`).
   Одновременное изменение цвета при изменении яркости трактуется как побочный
   эффект диммирования (не ручной контроль цвета), иначе цвет «замораживался» бы.
   Изменение цвета без изменения яркости — ручной контроль цвета (яркость при
   этом остаётся ручной и не перезаписывается). Защиты: `is_our_context`, идущий
   transition-таймер нашей адаптации (промежуточные репорты лампы), grace-period
   5с после включения. **Требует** `take_over_control` (событийный обработчик;
   `detect_non_ha_changes` НЕ требуется — он про опрос-детекцию).

   **Baseline — по каждой оси отдельно** (`_on_to_on_changed_attributes`), по тем
   же правилам, что и upstream-опрос `significant_change`, и тем же сравнением
   `_attributes_have_changed` (пороги `BRIGHTNESS_CHANGE`/`COLOR_TEMP_CHANGE`/RGB):
   - ось под ручным контролем → репортнутое состояние, которое этот ручной
     контроль установило/обновило (`last_manual_control_state[light][axis]`);
   - адаптируемая ось → то, что AL последним скомандовал (`last_service_data`);
   - если нет ни того, ни другого → предыдущий репорт (`old_state`).

   Отмеченное ручное изменение записывается через
   `mark_physical_manual_control` (`update_manual_control_state` +
   `add_manual_control_attributes` + событие `manual_control`), поэтому:
   мелкие шаги диммера накапливаются относительно baseline и пересекают порог;
   репорт, не изменивший ничего значимо (джиттер вокруг ручного уровня), **не**
   продлевает ручной контроль, **не** перезапускает auto-reset таймер и ничего не
   адаптирует; возврат диммером с ручных 80 обратно к 200 распознаётся (раньше
   сравнивался с командой AL ≈200 и терялся); и опрос `detect_non_ha_changes` не
   «переоткрывает» то же ручное состояние на каждом цикле (upstream #1561).
   Обработчик ищет владельцев лампы `_switches_with_lights(...,
   expand_light_groups=False)`, как и остальные обработчики событий upstream;
   ручной контроль, baseline и таймер — общие для профилей, делящих лампу,
   событие `manual_control` получает каждый включённый профиль-владелец.

8. **Диммирование через `light.turn_on` уже горящей лампы** идёт отдельным путём.
   `_track_dim_intents` запоминает запрошенную яркость до вызова драйвера. После
   успешной команды `_adapt_color_to_dim_intents` отправляет только цвет с тем же
   переходом, не дожидаясь отчёта устройства. Поэтому даже мелкие шаги ползунка
   работают сразу. При `pause_all` ручная яркость останавливает и адаптацию цвета.
   Явный цвет, профиль, белый режим и эффекты не считаются простым диммированием.
   Новая команда отменяет устаревшую коррекцию, даже при повторном использовании
   одного контекста. Для общей лампы нужен единственный активный владелец.
   Проверка прав и выбор целей `all` для пользователей остаются за HA: безусловно
   перечислять все лампы разрешено только для системного вызова без user_id.
   Тесты: `tests/test_instant_warm.py` и тестовые лампы `tests/fakes.py`.

Тесты (`tests/test_switch.py`): `test_physical_dimming_compares_with_the_manual_baseline`
(джиттер вокруг ручного уровня ничего не продлевает и не адаптирует; изменение
только цвета на ручном уровне → ручной цвет, яркость и цвет не перезаписываются;
возврат 80 → 200 распознаётся), `test_physical_dimming_back_up_readapts_color`
(сопутствующий дрейф цвета не замораживает цвет, цвет следует за 80 и 200),
`test_physical_dimming_of_a_light_shared_by_profiles` (общий baseline и таймер,
событие каждому профилю), `test_tracked_dimming_of_an_on_light_readapts_color`,
`test_multi_light_intercept_keeps_requested_brightness` (override для каждой
лампы, в т.ч. в split follow-up), а также upstream-тесты с пересчитанными под
warm-on-low ожиданиями.

Как работает с ручным контролем upstream: когда яркость под ручным контролем, а цвет
адаптируется (`LightControlAttributes.COLOR`), на следующем цикле адаптации
`prepare_adaptation_data` берёт текущую яркость лампы и подбирает под неё тёплый цвет.
Метод из п.7 делает это **мгновенно**, не дожидаясь цикла.

## Багфикс: `adaptive_lighting.apply` и transition

> С upstream v1.32 сервис — модульная функция `handle_apply_service(hass, call)`,
> регистрируемая в `__init__.async_setup` (а не замыкание `handle_apply` в
> `async_setup_entry`), и `transition` у сервиса больше не имеет значения по
> умолчанию: без него каждый switch использует свой `initial_transition`. Ниже
> `handle_apply` = `handle_apply_service`.

`handle_apply` при `turn_on_lights: true` включает погашенную лампу напрямую через
`_adapt_light`, но (в upstream) не регистрирует эту адаптацию как **проактивную**.
Из-за этого возникающее событие `off` → `on` считается внешним `light.turn_on`:
выполняется `reset()` (отменяющий текущую адаптацию) и вторая адаптация с
`initial_transition`, которая перетирает transition из вызова сервиса.

Исправление в `handle_apply` (симметрично перехватчику `light.turn_on`):

1. Сначала собираются все пары «switch → лампа» и запоминаются лампы, которые
   **на момент вызова были выключены** (`is_on` проверяется один раз, до адаптаций).
2. Для каждой такой лампы **один раз** вызываются `clear_proactively_adapting_for_light` и
   `reset(reset_manual_control=False)` — **до** любых новых регистраций, иначе
   второй switch, владеющий той же лампой, стёр бы контекст, только что
   зарегистрированный первым.
3. Затем для каждой пары создаётся контекст `"service"`, и если лампа была
   выключена — он регистрируется через `set_proactively_adapting` перед вызовом
   `_adapt_light`.

Набор выполняемой работы не меняется: условие `turn_on_lights or is_on` просто
вычисляется один раз заранее (в фазе 1 нет `await`, поэтому снимок консистентен).
Поведение для `turn_on_lights: false`, уже включённых ламп и групп прежнее.

**Что меняется намеренно.** `_proactively_adapting_contexts` живёт в общем
(одном на `hass`) менеджере, а проверка проактивности стоит в *глобальном*
обработчике `state_changed_event_listener` до цикла по switch'ам. Поэтому
зарегистрированный контекст подавляет обработку события `off` → `on` **для всех**
switch'ей, владеющих лампой, — в том числе для тех, которые в вызов сервиса не
передавались. Раньше такой «непричастный» switch тоже адаптировал лампу с
`initial_transition`. Теперь лампу адаптируют только switch'и из вызова.

Это ровно та же семантика, что и у перехваченного `light.turn_on`
(`_service_interceptor_turn_on_single_light_handler`): там контекст регистрируется
так же и событие `off` → `on` так же подавляется для всех владельцев. То есть
изменение восстанавливает симметрию двух путей включения, а не вводит новое
правило. Побочный эффект: для ламп, включённых через `apply`, пропускается и
защита `just_turned_off` от быстрой последовательности `off` → `on` → `off` —
в пути перехвата она пропускается точно так же.

Тесты: `test_apply_turn_on_keeps_requested_transition` (включая пропуск лампы при
`turn_on_lights: false`), `test_apply_two_switches_sharing_an_off_light` (третий
switch-владелец, не переданный в вызов, лампу не адаптирует).

**Известное ограничение (осознанное).** Если `_adapt_light` выйдет, не включив
лампу (занят `turn_off_lock` или `prepare_adaptation_data` вернул `None`),
зарегистрированный контекст останется в `_proactively_adapting_contexts`. Это
безвредно: id контекстов уникальны, поэтому «повиснувшая» запись никогда не
совпадёт с чужим событием, а число таких записей на лампу ограничено числом
switch'ей — каждый следующий вызов (и перехваченный `light.turn_on`) начинается
с `clear_proactively_adapting_for_light`. Чистить запись по факту «лампа всё ещё выключена»
нельзя: адаптация асинхронная, и это вернуло бы исходную гонку. В пути перехвата
ровно то же поведение.

## Фича: `adaptive_lighting.apply` разгорается из нуля

**Проблема.** `adaptive_lighting.apply(turn_on_lights: true, transition: 8)` для
погашенной лампы отправляет один `light.turn_on` с целевой яркостью и transition.
На уровне интеграции у выключенной лампы яркость 0, но реальная лампа включается
**со своей запомненной яркости** (`CurrentLevel` в Zigbee). Например, IKEA
KAJPLATS вспыхивает на прежнем уровне и уже оттуда «доезжает» до цели — плавного
разгорания из нуля нет. Живая проверка на KAJPLATS: плавный разгор получается,
только если сначала включить лампу на минимальной яркости с `transition: 0`, а
следом отправить адаптивную цель с нужным transition.

**Решение** (без новых параметров сервиса — это просто корректная реализация
«разгорания», а не опция): в `handle_apply`, перед основным циклом адаптаций,
каждая лампа из `off_lights` включается на `FADE_IN_BRIGHTNESS = 1` — это
**один процент**, и отправляется он именно как `brightness_pct` — с
`transition: 0` — функция `_async_fade_in_from_zero` в
[`switch.py`](custom_components/adaptive_lighting/switch.py).

**Почему процент, а не `brightness`.** `brightness: 1` — это 1 из 255, то есть
0.4 %. Интеграции с процентной шкалой на стороне устройства (Shelly и другие
драйверы, конвертирующие 0–255 в 0–100) округляют такое значение **до 0 %**, а
`brightness: 0` для лампы означает «выключено»: вместо разгорания лампа не
включается вовсе (или сразу гаснет), и адаптация после этого стартует не из нуля,
а с прежнего запомненного уровня — ровно та проблема, которую разгорание должно
решать. `brightness_pct: 1` — минимальное значение, которое переживает такое
округление на любой шкале: 1 % от 255 — это 3, а не 0. У ламп с 0–255 разница
между 1 и 3 на глаз неразличима, так что для них процент ничего не ломает.

Разгорание выполняется **только** когда оно имеет смысл:

- `turn_on_lights: true` — иначе `off_lights` пуст и лампа вообще не трогается;
- `transition > 0` — без transition разгорать нечего, включение на 1 % дало бы
  только лишнюю вспышку. Transition берётся per switch (явный из вызова или
  `initial_transition` switch'а), поэтому общая для нескольких switch'ей лампа
  разгорается, только если у **всех** её адаптаций transition > 0;
- `adapt_brightness: true` — иначе адаптация не выставит яркость и лампа так и
  осталась бы на 1 %;
- лампа поддерживает и `brightness`, и `transition` (проверка по
  `_supported_features`, то же условие, по которому `prepare_adaptation_data`
  кладёт `ATTR_BRIGHTNESS` и `ATTR_TRANSITION` в service data);
- лампа была выключена на момент вызова — уже включённые лампы не трогаются и
  **не замедляются**: для них не выполняется ни лишнего вызова, ни ожидания.

**Разгорание — свойство лампы, а не switch'а**, поэтому выполняется один раз на
лампу, даже если её делят несколько switch'ей (цикл идёт по `off_lights`, а не по
`work_items`).

**Детерминированная последовательность.** После `light.turn_on` функция ждёт не
фиксированное время, а **фактическое состояние лампы**: подписка через
`async_track_state_change_event` ставится до вызова, и ожидание завершается, как
только лампа отчиталась `on`. У ламп, которые пишут состояние синхронно внутри
вызова сервиса, ожидания не происходит вовсе (`is_on` проверяется первым).
`FADE_IN_STATE_TIMEOUT = 5` — не задержка, а верхняя граница: она нужна только
чтобы лампа, которая никогда не отчитается, не подвесила вызов сервиса навсегда.

Это же ожидание гарантирует, что к моменту адаптации менеджер уже обработал
событие `off` → `on` разгорания, то есть адаптация — это заведомо последующее
изменение `on` → `on`, а не гонка с включением.

**Почему разгорание не считается «ручным управлением».** Контекст разгорания
создаётся менеджером (`create_context("fade_in")`) и регистрируется через
`set_proactively_adapting` **до** вызова сервиса. Дальше срабатывают ровно те же
защиты, что и у перехваченного `light.turn_on`:

- `state_changed_event_listener`, ветка `off` → `on`: `is_proactively_adapting`
  → выход, второй адаптации с `initial_transition` не будет;
- `turn_on_off_event_listener` → `update_manually_controlled_from_event`: выход
  и по `is_proactively_adapting`, и по `is_our_context` (двойная защита — вторая
  работает даже если контекст был снят из-за ошибки);
- `_respond_to_on_to_on_event`: выход по `is_our_context`, а самоотчёты лампы под
  чужим контекстом отсекаются окном в 5 с после `off_to_on_event`, которое
  проставляется как раз событием разгорания.

`last_service_data` для разгорания намеренно **не** пишется: непосредственно
перед этим `reset(reset_manual_control=False)` его очищает, а следом адаптация
записывает реальную цель. Промежуток закрыт окном `off_to_on_event`.

**Актуальность ламп между шагами.** Разгорание и адаптации выполняются по
очереди, с `await` между лампами, а снимок «выключенных/включённых» ламп сделан
в начале вызова. Если лампу A выключили (сервисом, физически, `toggle`), она стала
`unavailable`/пропала или перестала отслеживаться (`manager.lights`), пока
разгоралась лампа B, — её отложенная адаптация с `force=True` включила бы её
снова. Поэтому перед разгоранием и перед адаптацией каждой лампы проверяется
`turned_off_since_snapshot`: не изменились ли с начала вызова
`manager.turn_off_event`/`manager.on_to_off_event` лампы, доступна ли она, и
горит ли лампа, которая на момент снимка горела или отчиталась `on` после
разгорания. Такая лампа пропускается (контекст разгорания снимается). Без
фиксированных задержек; лампа, которая просто не отчиталась `on` за
`FADE_IN_STATE_TIMEOUT`, по-прежнему адаптируется (адаптация и есть включение).

**Ошибки локализованы по лампам.** Если `light.turn_on` разгорания упал или лампа
не отчиталась за `FADE_IN_STATE_TIMEOUT`, контекст снимается
(`clear_proactively_adapting_for_light`), пишется предупреждение, и лампа адаптируется
обычным образом (просто без разгорания). Остальные лампы вызова не затрагиваются.

Тесты: `test_apply_fades_in_off_light_from_zero` (две команды —
`(brightness_pct: 1, transition 0)`,
затем адаптивная цель с transition вызова; отсутствие третьей команды с
`initial_transition`; уже включённая лампа не разгорается),
`test_apply_fade_in_is_sequenced_and_stays_adaptive` (лампа, отчитывающаяся о
состоянии только после возврата из вызова сервиса: адаптация уходит уже после
`on`; при этом ни события `manual_control`, ни пометок ручного управления —
проверяется с включёнными `intercept` и `take_over_control`),
`test_apply_does_not_fade_in_when_there_is_nothing_to_fade` (`transition: 0` и
`adapt_brightness: false`), `test_apply_respects_a_turn_off_during_the_fade_in`
(A выключили, пока B ещё не отчиталась `on`: A больше не включается, B
разгорается штатно), `test_apply_adapts_a_light_whose_fade_in_does_not_report`
(таймаут разгорания → лампа всё равно включается адаптацией). Существующие `test_apply_turn_on_keeps_requested_transition`
и `test_apply_two_switches_sharing_an_off_light` обновлены на новую
последовательность команд.

## Фича: `color_temp_mode: sunset`

Новое значение опции `color_temp_mode`. Это opt-in: по умолчанию остаётся
`default`, а `default`/`linear`/`tanh` не менялись. Вечером режим влияет **только
на цветовую температуру**; утром он задаёт и цветовую температуру, и яркость.

- **Вечер.** До **астрономического** заката + 30 минут держится
  `max_color_temp`. Затем температура снижается до `min_color_temp` по квадратичной
  кривой `min + (max − min) · r²`, где `r` — доля оставшегося времени спуска:
  сразу после старта быстро, к концу всё медленнее (на первой четверти пройдено
  уже 7/16 диапазона). Конец спуска — более позднее из двух: 23:00 по местному
  времени в дату заката или старт + 2 часа реального времени. Виртуальный закат
  (`sunset_time`, `sunset_offset`, `min/max_sunset_time`, например «не раньше
  17:00») **игнорируется**. Расчёт идёт по timestamp, а 23:00 считается по местным часам,
  поэтому переход на летнее/зимнее время ничего не сдвигает.
- **После полуночи.** Спуск, начатый вчера, продолжается: при закате в 22:30
  температура доходит до минимума в 01:00. Закат до местного полудня (после
  полуночи у полярного круга или синтетический закат полярного дня) относится к
  предыдущему вечеру. Такой закат получает 2 часа, а не спуск почти на сутки до
  23:00.
- **Ночь и утро: цвет.** До утра держится `min_color_temp`. Утром температура
  линейно поднимается до `max_color_temp` **за 15 минут до и 15 минут после**
  восхода по обычным настройкам (`sunrise_time`, `sunrise_offset`,
  `min/max_sunrise_time`; например, при `min_sunrise_time: 06:30` летом подъём
  идёт 06:15–06:45, а зимой — вокруг более позднего астрономического восхода).
  `color_temp_mode_time_dark/light` в этом режиме не используются.
- **Ночь и утро: яркость.** От солнечного полудня до (вычисленной) полуночи, то
  есть пока ближайшее событие — закат (`closest_event`), яркость считается как
  раньше по `brightness_mode` с виртуальным закатом. После полуночи upstream
  зеркально поднимает яркость к восходу (при `brightness_mode_time_dark` в 6 часов
  подъём начинался бы около полуночи). Вместо этого вечерний спуск продолжается:
  в `linear`/`tanh` та же вечерняя кривая от предыдущего заката
  (`SunEvents.previous_event`), в `default` — `min_brightness`, которого кривая
  достигает в полночь. Утренняя яркость — линейный подъём от `min_brightness` до
  `max_brightness` за те же ±15 минут вокруг восхода; берётся более яркое из
  двух значений (`_brightness_pct_sunrise`), поэтому при короткой ночи, когда
  вечерний спуск ещё не закончился, скачков нет. `brightness_mode_time_dark/light`
  влияют только на вечер.
- **Полярные дни.** Используется существующий fallback `_astral_sunrise_or_sunset`
  (синтетический закат без offset). Если утренний подъём ещё не закончился, вечер
  снижает уже достигнутое значение, а не прыгает к максимуму. Если следующий подъём
  начинается до конца спуска, берётся более холодная из двух кривых. Скачков нет.
- **Не меняется:** вечерняя яркость (включая виртуальные ограничения заката),
  `sun_position`, sleep mode, intensity (масштабирует результат как обычно),
  warm-on-low и ручной контроль в `switch.py`. `adapt_until_sleep` в этом режиме
  не уводит цвет ночью ниже `min_color_temp`.

Код: `SunEvents.sunset_color_ramp`, `SunEvents.previous_event`,
`SunLightSettings._color_temp_sunset`, `_sunrise_ramp` (общий утренний подъём,
константа `_SUNSET_MODE_SUNRISE_RAMP`) и `_brightness_pct_sunrise`, ветка
`sunset` в `brightness_and_color` и в `brightness_pct`. Опция добавлена в
`const.py` (selector и `DOCS`), `services.yaml`, `strings.json` и
`translations/en.json`. Тесты `test_color_temp_mode_sunset_*` в
`tests/test_color_and_brightness.py` покрывают спуск до 23:00 и виртуальный
закат 17:00, неизменные вечерние яркость/sleep/intensity, 22:30 → 01:00, закат
после полуночи (Рейкьявик), полярную ночь и полярный день (Тромсё, в том числе
без скачков яркости), дни перехода DST, утренний подъём цвета и яркости ±15
минут вокруг восхода с `min_sunrise_time` для `default`/`linear`/`tanh`,
вечернюю яркость без скачков через полночь и доступность опции.

## Вспомогательные файлы (не код компонента)

- **`.github/copilot-instructions.md`** — инструкции для AI-ассистентов.
- **`adaptive-lighting.code-workspace`** — VS Code workspace.
- **`FORK_CHANGES.md`** — этот файл.

## История мержей

### 2026-12-16: upstream `5d71b09` (v1.35.1 + 18 коммитов) → `warm-on-low`

Сохранена история `b2e3d1e`, добавлены 87 коммитов upstream. Поправка яркости
перенесена в расчёт цели для конкретной лампы до ограничения диапазоном Kelvin.
При переключении нескольких профилей сохраняется запрошенная яркость, а шаг
из выключенного состояния считается от нуля. Из ранее локальной версии перенесена
немедленная коррекция цвета после команды HA и её тесты. Для физического диммера
сначала сравниваются состояния всех профилей и только потом обновляется общий
baseline. В отличие от явной команды HA физическое диммирование с `pause_all`
сохраняет разовую коррекцию перед паузой. Отчёт яркости в процессе выключения
не считается физическим диммированием.

Полный pytest с покрытием (строки / ветви):

- HA 2026.12.2: 1333 passed, 1 skipped; 93.01% / 88.26%.
- HA 2026.1.3: 1317 passed, 17 skipped; 93.16% / 88.26%.

На обеих версиях отдельно пройден пропущенный тест документации с Zensical
0.0.15. Оставшиеся 16 сценариев `target.exclude` требуют HA 2026.11+ и проверены
на 2026.12.2. Ruff, Black и `git diff --check` пройдены. Физические лампы не
задействованы; публикация ветки не устанавливает интеграцию в домашний HA.

### 2026-10-10: upstream `283fec08` (v1.32.0 + пост-релиз) → `sync/upstream-2026-10-10`

Merge-base был `4a87b5e`; влиты 108 upstream-коммитов. Заметное из upstream:
сервисы `apply`/`set_manual_control`/`change_switch_settings` регистрируются в
`async_setup` (`ServiceValidationError` вместо `ValueError`), `apply` без
`transition` берёт `initial_transition` каждого профиля; опции
`expand_light_groups`, `manual_control_on_external_turn_on`,
`reset_manual_control_on_sleep_mode_change`; per-member follow-up команды
`multi_light_intercept` (`already_applied`, общий `sleep_time`); per-axis
baseline ручного контроля (`last/pending_manual_control_state`) и таймеры
auto-reset, которые не продлеваются нашими адаптациями; отслеживание ручных
изменений в общих профилях; отмена таймеров/задач при выгрузке профиля или
удалении лампы; `has_entity_name`; diagnostics; blueprints; разнесение
периодических обновлений; учёт квантования в `skip_redundant_commands`;
полярная ночь. После v1.32.0: отслеживание смешанных целей `light.turn_off`
(#1584), отмена ожидающих адаптаций при удалении лампы/профиля (#1587),
`TypeError` при строковом `transition` в `light.turn_off` (#1589), пропавшее
событие `solar_midnight` (#1599/#1609), плейсхолдеры переводов (#1600),
идемпотентный `scripts/setup-symlinks`, `.dockerignore`, CI/доки.

Конфликты и решения:

- `switch.py`, импорты — объединены (`HomeAssistantError` + `ServiceValidationError`,
  `service`); `voluptuous` возвращён для `vol.Invalid` в разгорании.
- `switch.py`, `handle_apply` — upstream вынес сервис в модульную
  `handle_apply_service` и удалил замыкания из `async_setup_entry`; логика форка
  (снимок, reset, разгорание, проактивные контексты) перенесена в неё поверх
  `_resolve_lights` и per-switch `transition`.
- `switch.py`, `prepare_adaptation_data` — оба параметра (`already_applied`,
  затем `brightness_override`).
- `switch.py`, перехватчик — `brightness_override` + upstream-контекст; override
  вычисляется для каждой лампы **до** того, как первая команда дописывается в
  params вызова (иначе в split-режиме адаптивная яркость принималась за
  запрошенную).
- `tests/test_switch.py` — импорты объединены; тесты форка и upstream
  `test_apply_service_uses_each_switch_transition` сохранены оба.

Сведено по смыслу без текстового конфликта: `_respond_to_on_to_on_event`
переведён на upstream-baseline ручного контроля, общие профили и
`expand_light_groups=False`; HA-диммирование горящей лампы (см. выше);
`apply` проверяет актуальность ламп между шагами.

Ожидания upstream-тестов, изменённые под поведение форка (не ослаблены —
пересчитаны точно; `_reported_kelvin` учитывает, что template-лампы HA 2025.9
хранят целые mired):

- warm-on-low цвет вместо «чистой» цели: `test_multi_light_intercept_adapts_every_member`,
  `test_multi_light_split_with_brightness_only_member`,
  `test_multi_light_split_cancels_only_member_turned_off`,
  `test_detect_non_ha_changes_with_separate_turn_on_commands`,
  `test_minimum_manual_control_lifecycle`,
  `test_hue_script_applies_current_values_to_fresh_profile_targets`,
  `test_rgb_bedtime_script_applies_stage_then_restores_configuration`;
- запрошенная в перехваченном `turn_on` яркость сохраняется (вместо адаптивной):
  `test_intercept_replaces_all_mixed_target_selectors`,
  `test_manual_control_on_external_turn_on_allows_tracked_service_call[True]`;
- `test_change_switch_settings_requires_entity_target` (`test_init.py`) —
  regex принимает и формулировку валидатора HA 2026.10 (`probatio`); падает и
  на чистом upstream с HA 2026.10.

Проверено полным CI-эквивалентным прогоном (`-X dev`, timeout 9 с,
line/branch coverage) в изолированных окружениях:

- HA 2026.10.0 / Python 3.14.7: **507 passed**, coverage **91.28% строк / 84.15% ветвей**.
- HA 2025.9.4 / Python 3.13.13 (минимум CI-матрицы): **507 passed**,
  coverage **91.56% строк / 84.03% ветвей**.
- Пороги upstream CI (89% строк / 80% ветвей) выполнены в обоих окружениях.
- `ruff`, `black --check`, `git diff --check` — пройдены.

Тест `test_auto_reset_manual_control` использовал реальный таймер 0.1 с:
под coverage/debug обслуживание вызова могло занять дольше самого таймера,
так что проверка «ещё не сбросился» выполнялась уже после корректного сброса.
В тесте бюджет увеличен до 1 с; три интервала по 0.4 с каждый короче таймера,
но вместе превышают исходный deadline, сохраняя проверку продления. Ожидания
истечения — 1.2 с. Все проверки флагов и немедленной переадаптации сохранены;
производственный код таймера и настройки интеграции не менялись.

Home Assistant дома не обновлялся и не перезапускался; физических тестов ламп
не выполнялось. Обновление GitHub-ветки отдельно от установки интеграции.

## История: что было до мержа (контекст)

Изначально форк содержал **собственную реализацию раздельного ручного контроля
яркости и цвета** (на `dict[str, dict[str, bool]]`). Позже выяснилось, что upstream
реализовал ту же фичу основательнее — через enum-битмаску **`LightControlAttributes`**,
с сервисом `adaptive_lighting.set_manual_control`, тестами и документацией (PR #1356).

При мерже принято решение: **взять реализацию upstream как канон** (`switch.py` целиком
из upstream), а нашу dict-версию отбросить. Поверх осталась только уникальная
`warm-on-low`. Это убирает постоянные конфликты по одной и той же фиче в будущих мержах.

## Памятка по подтягиванию изменений из upstream

```powershell
git fetch upstream
git merge upstream/main
```

Не делать `-X ours`/`-X theirs` по `switch.py`: upstream активно переписывает
ручной контроль, таймеры, shared-профили, sleep и split-команды, поэтому места
врезки нужно сводить по смыслу и проверять даже то, что смержилось без
конфликта. Места врезки форка в `switch.py`:

1. **`prepare_adaptation_data`** — сигнатура (доп. параметр `brightness_override`
   *после* upstream-параметров, сейчас после `already_applied`) и блок расчёта
   `color_temp_kelvin` в `_color_adaptation_target` (интерполяция перед ограничением).
2. **Условие установки яркости** — `... and brightness_override is None`.
3. **`_service_interceptor_turn_on_single_light_handler`** — override через
   `_turn_on_brightness_override(params, entity_id)` для первой лампы **и** для
   каждого per-member `prepare_adaptation_data(..., already_applied=...)`.
   Не забыть `_record_intercepted_adaptations` при разделении команд RGB/XY.
4. **Импорты** — `ATTR_BRIGHTNESS_PCT/STEP`, `BRIGHTNESS_ATTRS`,
   `HomeAssistantError`, `STATE_UNAVAILABLE`, `voluptuous as vol`,
   `FADE_IN_*` из `const.py`.
5. **`state_changed_event_listener`** — ветка `elif old_on and new_on:`, методы
   `_respond_to_on_to_on_event`, `_on_to_on_changed_attributes`,
   `mark_physical_manual_control`. Зависит от upstream-API:
   `last_manual_control_state`, `update_manual_control_state`,
   `add_manual_control_attributes`, `get_manual_control_attributes`,
   `fire_manual_control_event`, `_attributes_have_changed`,
   `_switches_with_lights(expand_light_groups=False)`, `transition_timers`,
   `off_to_on_event`, `_adapt_light(adapt_brightness=, adapt_color=)`.
   **Правило baseline:** если upstream меняет, с чем `significant_change`
   сравнивает ручное состояние, то же правило должно действовать в
   `_on_to_on_changed_attributes`; иначе джиттер будет продлевать ручной контроль
   или реальные изменения будут теряться.
6. **`handle_apply_service`** + `_async_fade_in_from_zero` + `_turn_off_markers` —
   сбор работы и снимок выключенных ламп, `clear_proactively_adapting_for_light`/`reset`,
   разгорание, проверка `turned_off_since_snapshot`, регистрация проактивных
   контекстов. Зависит от upstream-API: `_resolve_lights`,
   `set_proactively_adapting`, `clear_proactively_adapting_for_light`, `turn_off_event`,
   `on_to_off_event`, `manager.lights`, `initial_transition`.

7. **`hass_utils.setup_service_call_interceptor`** — после успешного завершения
   драйверов вызывать `after_func`; в `switch.py` сохранять `_track_dim_intents`,
   `_adapt_color_to_dim_intents` и проверку актуальности перед отправкой.

В тестах `tests/test_switch.py` форк добавляет свои тесты (apply/разгорание,
физическое диммирование, multi-light override) и в нескольких upstream-тестах
ожидания цветовой температуры пересчитаны под warm-on-low (см. «История мержей»).
При конфликтах в тестах — сохранять обе стороны.

> ⚠️ Каталог `core/` — отдельный checkout Home Assistant Core (в `.gitignore` upstream),
> к форку отношения не имеет.

Тесты запускаются как в upstream CI (`.github/workflows/pytest.yaml`): checkout
HA core нужной версии в `core/`, `scripts/setup-dependencies`,
`scripts/setup-symlinks`, затем из `core/`:
`python -X dev -m pytest --timeout=9 tests/components/adaptive_lighting`.
Проверять как минимум версию HA, которая реально запущена, и минимальную из
CI-матрицы. Линт: `ruff` и `black` версий из `.pre-commit-config.yaml`.

## Полезные команды

```powershell
# актуальный diff форка по switch.py
git diff upstream/main HEAD -- custom_components/adaptive_lighting/switch.py

# все файлы, отличающиеся от upstream
git diff --name-only upstream/main HEAD
```
