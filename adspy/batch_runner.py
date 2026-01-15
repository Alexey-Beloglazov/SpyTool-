# adspy/batch_runner.py
#
# Скрипт, который:
# 1) читает список сайтов из файла sites.txt в корне проекта
# 2) для каждого сайта запускает твой adspy.ml_scraper
#    так, как будто ты вручную делал:
#       ADSPY_TARGET_URL="..." python -m adspy.ml_scraper
# 3) в конце показывает, сколько сайтов отработали успешно, а сколько — с ошибками

import os
import sys
import subprocess
from pathlib import Path

from dotenv import load_dotenv  # грузим .env один раз здесь


def iter_sites(sites_file: Path):
    """
    Генератор, который построчно читает sites.txt и
    отдаёт только «нормальные» строки — без пустых и без комментариев.
    """
    if not sites_file.exists():
        # Если файла вообще нет — сразу падаем с понятной ошибкой
        raise FileNotFoundError(f"Файл со списком сайтов не найден: {sites_file}")

    with sites_file.open("r", encoding="utf-8") as f:
        for line in f:
            url = line.strip()

            # Пустые строки пропускаем
            if not url:
                continue

            # Строки, начинающиеся с # — считаем комментарием и тоже пропускаем
            if url.startswith("#"):
                continue

            # Всё остальное считаем URL и отдаём наружу
            yield url


def run_for_url(url: str) -> int:
    """
    Запускает adspy.ml_scraper для одного конкретного сайта.

    Делаем по сути то же самое, что в терминале:
        ADSPY_TARGET_URL="https://..." python -m adspy.ml_scraper

    Возвращаем код возврата процесса:
        0  — всё ок
        !=0 — была ошибка
    """
    print("\n" + "=" * 80)
    print(f"=== ОБРАБАТЫВАЮ САЙТ: {url}")
    print("=" * 80)

    # Берём текущее окружение (переменные среды)
    env = os.environ.copy()
    # Добавляем/переопределяем ADSPY_TARGET_URL для этого запуска
    env["ADSPY_TARGET_URL"] = url
    env["ADSPY_PROFILE_ID"] = "48cedb63-8db0-47d3-b3d9-b605965e3015"

    # sys.executable — это путь до текущего Python (из твоего venv)
    cmd = [sys.executable, "-m", "adspy.ml_scraper"]

    # subprocess.run реально запускает отдельный процесс
    # с нашим окружением (env)
    result = subprocess.run(cmd, env=env)

    if result.returncode == 0:
        print(f"[+] Успешно обработали: {url}")
    else:
        print(f"[!] ОШИБКА при обработке: {url} (код {result.returncode})")

    # Отдаём код возврата наверх — пусть main собирает статистику
    return result.returncode


def main():
    """
    Точка входа:
    - загружаем .env
    - находим файл sites.txt в корне проекта
    - гоняемся по всем сайтам
    - считаем, сколько раз упали
    """
    # Один раз подгружаем .env (JWT, folder_id и т.п.)
    load_dotenv()

    # Находим корень проекта: .../adspy_core
    # __file__ = .../adspy/batch_runner.py
    # parents[1] = .../adspy_core
    root_dir = Path(__file__).resolve().parents[1]
    sites_file = root_dir / "sites.txt"

    print(f"[+] Корень проекта: {root_dir}")
    print(f"[+] Файл со списком сайтов: {sites_file}")

    errors = 0   # сколько сайтов отвалилось с ошибкой
    total = 0    # всего сайтов, которые реально попытались обработать

    # Идём по всем URL из файла
    for url in iter_sites(sites_file):
        total += 1
        code = run_for_url(url)
        if code != 0:
            errors += 1

    print("\n" + "=" * 80)
    print(f"[+] Готово. Всего сайтов: {total}, с ошибками: {errors}")
    print("=" * 80)


if __name__ == "__main__":
    # Чтобы можно было запускать:
    #   python -m adspy.batch_runner
    main()