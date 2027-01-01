# Патчи для upstream-исходников (ReCompiled Steel)

> ⚠️ **Этот репозиторий — бинарная сборка, исходников здесь нет.**
> Файлы ниже — готовые к адаптации патчи для upstream-проекта
> `tokeneffortports/ReCompiledSteel` (ссылочка из README игры).
> Имена файлов и строк взяты из самого бинарника (`src\realsteel_native_present.cpp`,
> `src\realsteel_gpu.cpp`, `src\realsteel_native_settings.cpp`, строки логов),
> поэтому места применения находятся поиском по этим строкам. К бинарному
> репозиторию `ERROR2048/steel` они напрямую неприменимы и требуют пересборки у upstream.

## Диагноз в одну строку (подтверждён логами RX 590)
Один worker-поток последовательно парсит и записывает Vulkan-команды
(медиана 30.2 мс/кадр в бою, GPU stalls 0.0 мс), пайплайны компилируются
синхронно в этом же потоке (стопоры до 2.1 с), upload-буферы только растут
(2.0→23.7 МБ), гость при uncapped FPS ускоряется. Ниже — фикс на каждый пункт.

---

## Патч 1. Фикс ускорения на высоком FPS: фиксированный шаг симуляции

Сейчас скорость гостя привязана к числу кадров (`guest_fps_cap=0` = uncapped =
«runs faster than normal speed», `realsteel_native_keep_speed=false` по умолчанию).
Правильно: симуляция шагает по **времени**, рендер — сколько успевает.

```cpp
// src/realsteel_native_present.cpp — петля pacing (искать "[pacing]" и
// realsteel_guest_fps_cap). Вместо "1 гостевой кадр за present":
struct FixedStep {
  static constexpr double kStep = 1.0 / 60.0;      // родной шаг гостя
  static constexpr double kMaxAccum = 0.25;        // защита от spiral of death
  double acc = 0;
  // Вызывается на каждый present; возвращает, сколько шагов симуляции выполнить.
  int Advance(double elapsed_seconds) {
    acc = std::min(acc + elapsed_seconds, kMaxAccum);
    int steps = int(acc / kStep); acc -= steps * kStep;
    return steps;                                  // 0 шагов = повтор кадра,
  }                                                // >1 = догнать после просадки
};
// keep_speed=true  -> шаги по аккумулятору времени (скорость всегда 1x при любом FPS)
// keep_speed=false -> старое поведение (шаг = кадр), для отладки/профилирования
```
Дополнительно: в `realsteel_native_settings.cpp` по умолчанию
`realsteel_native_keep_speed=true`, а подсказку у `guest_fps_cap=0` дополнить
«и при этом игра побежит быстрее нормы».

## Патч 2. Async-компиляция пайплайнов (стопоры до 2.1 с на AMD)

Сейчас `vkCreateGraphicsPipelines` вызывается синхронно в рендер-потоке:
`slow frame 7077: 2118.0 ms pipelines`. На драйвере AMD это секунды.

```cpp
// src/realsteel_gpu.cpp — кэш пайплайнов (искать "slow frame" / "pipelines (")
#include <thread> // + очередь задач
struct PipelineJob { PipelineKey key; /* state */ };
std::queue<PipelineJob> pending_;                  // ставится из потока записи
// Worker-поток: компилирует БЕЗ блокировки записи, пишет в тот же pipeline cache.
void CompileWorker() {
  while (auto job = PopOrWait()) {
    VkPipeline p = Create(job, /*flags=*/VK_PIPELINE_CREATE... );
    CacheInsert(job.key, p);                        // запись кадра берёт готовый
  }
}
// Поток записи: не нашёл пайплайн -> ставит заглушечный (уже скомпилированный
// fallback) на этот кадр и ставит job в очередь. Следующие кадры подхватят настоящий.
```
Минимум без фонового потока: хотя бы вынести компиляцию в момент загрузки
арены/роботов (не в кадр боя) и прогревать при смене разрешения в меню, пока
пользователь щёлкает. Проверка эффекта: исчезновение `pipelines (xxx ms)`
>50 мс в `slow frame`.

## Патч 3. Upload-буферы: кольцо вместо монотонного роста

Сейчас: «upload buffer full - it grows before the next frame» и пик растёт
2→6.7→12.6→23.7 МБ за сессию, обратно не возвращается.

```cpp
// src/realsteel_native_present.cpp — upload arena (искать "upload buffer")
static constexpr size_t kMaxUploadMB = 64;          // жёсткий потолок на все буферы
struct UploadRing {                                 // по буферу на кадр-на-лету (2-3)
  std::vector<Buffer> frames_in_flight;             // переиспользуются по кругу
  Buffer* Acquire(size_t bytes) {
    Buffer* b = &frames_in_flight[cursor_];
    if (b->size < bytes && TotalMB() < kMaxUploadMB) Grow(*b, bytes); // растём до потолка
    else if (b->size < bytes) FailFrameDeferUpload(bytes);            // дальше - отложить, не расти
    cursor_ = (cursor_ + 1) % frames_in_flight.size();
    return b;
  }
};
```
Лог «grown to X MB each» оставить только при фактическом росте, не каждый кадр.

## Патч 4. Не писать лог на каждый кадр

Сейчас `[vk] frame N: drawn=…` пишется **всегда** (133k строк / 8.5 МБ у пользователя).
Ключ `realsteel_native_render_log_interval` уже есть в бинарнике — задействовать:

```cpp
if (interval > 0 && frame_no % interval == 0) LogVkFrame(...); // 0 = только сводки timing
// по умолчанию interval=120 (та же периодичность, что у "[vk] timing (120 frames)")
```
Плюс `timing`-сводку не печатать, если окно не изменилось по сути.

## Патч 5. Гостевые кучи: тихий пробинг вместо 955 ошибок за запуск

Сейчас ровно 478 `PhysicalHeap::Alloc unable` при старте + 477 при выходе,
одинаково каждый запуск. Это пробинг непрерывной физической памяти гостя.

```cpp
// rexruntime (guest memory) — аллокатор гостевой кучи.
// 1) Пробовать уменьшающиеся размеры (size, size/2, ...) вместо повторных failures.
// 2) Rate-limit: [error] не чаще 1 раза в секунду на класс ошибки, далее счётчик
//    "…and N more omitted" раз в минуту. Боевой поток при этом не флудится.
if (!logged_this_second) { LogError(...); last_log = now; }
else suppressed_count++;
```

## Патч 6. Распараллелить запись команд (главный резерв: RX 590 ждёт CPU)

Сейчас один worker: `parse + render` последовательно, ~1458 draws + 44 resolves
за кадр, медиана 30 мс. Разбить запись по проходам в secondary command buffers:

```cpp
// src/realsteel_native_present.cpp — WorkerMain / render pass
// Pass'и (shadow, main, resolves, post) независимы до момента submit:
//  - primary: begin renderpass(ами), vkCmdExecuteCommands(secondary...)
//  - secondary по числу потоков железа (hardware_concurrency, но не больше 4):
//    каждый пишет свой набор draw'ов в свой VkCommandBuffer из пула,
//    затем primary сводит их одним submit с теми же fence/semaphore.
// Ожидаемый эффект на RX 590: запись 30 мс -> ~10-12 мс, GPU перестанет ждать.
```

## Патч 7. Автопрофиль RX 590 / Polaris (бонус, дёшево)

В уже запрашиваемом `VK_EXT_memory_budget` и имени устройства есть всё для автонастройки:

```cpp
// src/realsteel_native_settings.cpp — после выбора устройства (искать "[vk] GPU {}")
if (strstr(device_name, "Radeon RX 5") || strstr(device_name, "Polaris")) {
  // Polaris: узкая полоса GDDR5, resolve дорог, async-компиляция AMD медленная
  SetDefault("realsteel_native_aa", "fxaa");            // не MSAA
  SetDefault("realsteel_native_texture_quality", "half");
  SetDefault("realsteel_native_anisotropy", "4");
  SetDefault("realsteel_native_resolution", "1280x720"); // не scale 2/3
}
SetDefault("realsteel_native_keep_speed", "true");        // всем GPU: защита от ускорения
```

## Порядок внедрения
1 → 2 → 4 (быстрые победы, низкий риск) → 3 → 6 (ядро производительности) → 5, 7.
Проверка каждого: 5-минутный бой на RX 590, `tools/perf/diagnose_log.py`
из этого репозитория, сравнение медиан worker render / pipeline-стопоров / роста upload.
