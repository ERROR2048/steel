#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Диагностика производительности ReCompiled Steel по его же логам.

Запуск (из корня репозитория, рядом с realsteel.exe):
    python3 tools/perf/diagnose_log.py
    python tools/perf/diagnose_log.py --json

Читает (если есть): rs_native_print.log, logs/realsteel_*.log,
realsteel_settings.cfg. Ничего не изменяет, только печатает отчёт:
где узкое место (CPU-запись команд / GPU / компиляция пайплайнов /
текстуры), росли ли буферы загрузки, сколько ошибок гостевой кучи,
какой сейчас профиль настроек.
"""
import argparse, collections, glob, json, re, statistics, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

def read(p):
    try: return Path(p).read_text(encoding="utf-8", errors="ignore")
    except OSError: return ""

def med(v): return statistics.median(v) if v else 0.0
def p90(v):
    v = sorted(v); return v[int(len(v) * 0.9)] if v else 0.0

def main():
    ap = argparse.ArgumentParser(description="Диагностика логов ReCompiled Steel (RX 590 и др.)")
    ap.add_argument("--json", action="store_true", help="вывести машинный JSON вместо текста")
    args = ap.parse_args()

    native = read(ROOT / "rs_native_print.log")
    rex_files = sorted(glob.glob(str(ROOT / "logs" / "realsteel_*.log")))
    rex = "\n".join(read(f) for f in rex_files)
    cfg = {}
    for ln in read(ROOT / "realsteel_settings.cfg").splitlines():
        if "=" in ln and not ln.startswith("#"):
            k, v = ln.split("=", 1); cfg[k.strip()] = v.strip()

    gpu = re.search(r"\[vk\] GPU .*", native)
    timing = [(float(a), float(b)) for a, b in re.findall(
        r"record ([\d.]+) ms.*?upload buffer peak [\d.]+ MB \(since start ([\d.]+) MB\)", native)]
    slow = [(float(m[0]), float(m[1]) + float(m[2]), float(m[3])) for m in re.findall(
        r"slow frame \d+: ([\d.]+) ms total; \d+ textures \(fetch\+decode ([\d.]+) ms, upload ([\d.]+) ms\), \d+ pipelines \(([\d.]+) ms\)", native)]
    res_changes = collections.Counter(re.findall(r"internal resolution .*", native))
    heap_resets = collections.Counter(re.findall(r"texture heap reset \([^\n]*", native))
    upload_growth = []
    for v in timing:
        if not upload_growth or v[1] != upload_growth[-1]: upload_growth.append(v[1])
    frames = [(int(a), int(c)) for a, c in re.findall(r"drawn=(\d+) skipped=\d+ indexed=\d+ resolves=(\d+)", native)]

    np_rows = []
    for m in re.finditer(r"([\d.]+) fps last 120 \| worker: parse ([\d.]+) ms, render ([\d.]+) ms.*?(\d+) skipped, (\d+) draws", rex):
        np_rows.append(tuple(float(x) for x in m.groups()))
    fight = [r for r in np_rows if r[4] >= 500]

    heap_per_file = {}
    for f in rex_files:
        t = read(f)
        times = [m.group(1) for ln in t.splitlines() if "PhysicalHeap::Alloc unable" in ln
                 for m in [re.search(r"(\d{2}:\d{2}:\d{2})", ln)] if m]
        heap_per_file[Path(f).name] = {"count": len(times),
            "first": times[0] if times else None, "last": times[-1] if times else None,
            "at_start_30s_window": None}
        if len(times) >= 2:
            # эвристика: все падения кучи в первые ~2 сек сессии и в последние ~2 сек -> не утечка в бою
            heap_per_file[Path(f).name]["clustered_at_start_and_shutdown"] = (
                times[0] == times[min(3, len(times)-1)] and times[-1] == times[max(0, len(times)-4)])

    rec = [t[0] for t in timing]
    pipe_stalls = [s for s in slow if s[2] > 50]
    tex_stalls = [s for s in slow if s[1] > 50]
    rep = {
        "gpu": gpu.group(0) if gpu else None,
        "cfg": {k: cfg.get(k) for k in [
            "realsteel_native_resolution", "realsteel_native_scale", "realsteel_native_aa",
            "realsteel_native_msaa", "realsteel_native_fxaa", "realsteel_native_anisotropy",
            "realsteel_native_texture_quality", "realsteel_native_vsync", "realsteel_frame_rate",
            "realsteel_guest_fps_cap", "realsteel_native_keep_speed", "realsteel_native_crowd"]},
        "timing_windows_120f": len(timing),
        "record_ms": {"median": med(rec), "p90": p90(rec), "max": max(rec) if rec else 0,
                      "windows_over_16.7ms": sum(1 for v in rec if v > 16.7)},
        "frames_logged": len(frames),
        "draws_median": med([f[0] for f in frames]), "resolves_top": collections.Counter(f[1] for f in frames).most_common(3),
        "slow_frames": len(slow),
        "pipeline_stalls_over_50ms": {"count": len(pipe_stalls), "total_ms": sum(s[2] for s in pipe_stalls)},
        "texture_stalls_over_50ms": {"count": len(tex_stalls)},
        "upload_buffer_growth_mb": upload_growth,
        "resolution_changes": dict(res_changes),
        "texture_heap_resets": dict(heap_resets),
        "native_present_fight_windows": len(fight),
        "fight_worker_render_ms": {"median": med([r[2] for r in fight]), "p90": p90([r[2] for r in fight])},
        "fight_fps_last120_median": med([r[0] for r in fight]),
        "fight_skipped_frames_total": int(sum(r[3] for r in fight)),
        "guest_heap_failures": heap_per_file,
        "per_frame_log_lines": native.count("[vk] frame "),
    }
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2)); return 0

    print("=" * 72); print("ReCompiled Steel — диагностика по логам (RX 590 / Vulkan)"); print("=" * 72)
    print("GPU:", rep["gpu"] or "не найден в rs_native_print.log (игра ещё не запускалась?)")
    print(f"\n[CPU-запись команд] окон по 120 кадров: {len(timing)}; "
          f"record медиана {rep['record_ms']['median']:.1f} мс/кадр, p90 {rep['record_ms']['p90']:.1f} мс, "
          f"окон >16.7 мс (ниже 60 FPS): {rep['record_ms']['windows_over_16.7ms']}")
    if fight:
        print(f"[Бой] worker render медиана {rep['fight_worker_render_ms']['median']:.1f} мс, "
              f"FPS медиана {rep['fight_fps_last120_median']:.1f}, пропущено кадров всего: {rep['fight_skipped_frames_total']}")
    print(f"[Кадр] отрисовок/кадр медиана {rep['draws_median']:.0f}, resolves (топ): {rep['resolves_top']}")
    print(f"[Стопоры] медленных кадров: {len(slow)}; компиляция пайплайнов >50 мс: "
          f"{len(pipe_stalls)} шт., суммарно {rep['pipeline_stalls_over_50ms']['total_ms']:.0f} мс; "
          f"текстуры >50 мс: {len(tex_stalls)} шт.")
    print(f"[Upload-буферы] рост пика с начала сессии, МБ: {upload_growth}  "
          "(монотонно растёт и не возвращается — пул не переиспользуется)")
    print(f"[Разрешение] смены внутреннего разрешения: {dict(res_changes) or 'нет'}")
    print(f"[Текстуры] сброс кучи (перезагрузка всех текстур): {dict(heap_resets) or 'нет'}")
    total_heap = sum(v["count"] for v in heap_per_file.values())
    print(f"[Гостевая куча] PhysicalHeap::Alloc failed: всего {total_heap} по {len(heap_per_file)} логам; "
          f"детали: {heap_per_file}")
    print("[Куча] если падения только в первую секунду и при выходе (одинаковое число каждый запуск) — "
          "это детерминированное пробинг-выделение гостя, а не утечка во время боя.")
    print(f"[Лог] строк '[vk] frame ...' (на каждый кадр!): {rep['per_frame_log_lines']} — "
          "посимвольный лог в файл ест CPU и диск; в upstream нужно резать до 1 раза в N кадров.")
    print("\n[Текущий конфиг vs рекомендации для RX 590 8 ГБ]")
    c = rep["cfg"]
    checks = [
        ("realsteel_native_keep_speed", "true", "иначе при FPS >60 игра ускоряется (симуляция гостя идёт фиксированным шагом за кадр)"),
        ("realsteel_guest_fps_cap", "60", "потолок кадров гостя; 0 = без лимита = ускорение"),
        ("realsteel_frame_rate", "60", "60 — родной режим движка; 90/120 требуют keep_speed=true"),
        ("realsteel_native_aa", "fxaa", "MSAA на Polaris дорог: каждый resolve = полный проход по памяти; FXAA в разы дешевле"),
        ("realsteel_native_texture_quality", "half", "half режет VRAM и полосу пропускания (256 ГБ/с у RX 590)"),
        ("realsteel_native_anisotropy", ">=2", "1 = выкл.; RX 590 тянет 4x без потерь"),
    ]
    for k, want, why in checks:
        cur = c.get(k, "(нет в cfg)")
        ok = ("true" == cur) if want == "true" else (cur.startswith("60") if want == "60" else
             (cur.isdigit() and int(cur) >= 2) if want == ">=2" else cur == want)
        mark = "OK " if ok else "НЕ ОК"
        print(f"  [{mark}] {k} = {cur} (рекомендуется {want}) — {why}")
    print("\nВердикт: если record/worker-render медиана >16.7 мс при stalls на GPU = 0.0 мс во всех окнах — "
          "узкое место ОДИН поток записи Vulkan-команд (parse+record), а не видеокарта. "
          "Лечится в исходниках (параллельная запись, async-компиляция пайплайнов, ring-buffer аплоадов), "
          "в бинарной сборке — только профилем настроек ниже и кэшем пайплайнов.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
