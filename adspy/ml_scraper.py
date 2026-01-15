# adspy/ml_scraper.py

import os
from typing import List

from multiprocessing import Process

from dotenv import load_dotenv
from playwright.sync_api import (
    sync_playwright,
    TimeoutError as PlaywrightTimeoutError,
)

from mlapi.client import MultiloginClient
from adspy.scraper import process_page, scroll_page, try_accept_cookies

# грузим .env из корня проекта
load_dotenv()


# ---------- ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ЧТЕНИЯ НАСТРОЕК ----------

def get_target_urls() -> List[str]:
    """
    1) Если задан ADSPY_TARGET_URL — работаем только с ним (один сайт).
    2) Иначе берём список из ADSPY_SITES=url1,url2,...
    """
    single = (os.getenv("ADSPY_TARGET_URL") or "").strip()
    if single:
        return [single]

    raw = os.getenv("ADSPY_SITES", "")
    urls = [u.strip() for u in raw.split(",") if u.strip()]
    if not urls:
        return ["https://www.msn.com"]
    return urls


def get_geo_profiles(env_var: str) -> List[str]:
    """
    Читает список профилей из переменной окружения, например:
    ML_PROFILE_IDS_DE=id1,id2
    ML_PROFILE_IDS_IT=id3,id4
    """
    raw = os.getenv(env_var, "")
    ids = [p.strip() for p in raw.split(",") if p.strip()]
    return ids


# ---------- РАБОТНИК ДЛЯ ОДНОГО ПРОФИЛЯ (ЗАПУСКАЕТСЯ В ОТДЕЛЬНОМ ПРОЦЕССЕ) ----------

def run_worker_for_profile(profile_id: str, folder_id: str, target_urls: List[str]) -> None:
    """
    Один процесс = один профиль.
    - стартуем профиль через Launcher
    - подключаемся Playwright по CDP
    - по очереди обходим ВСЕ target_urls
    - в конце останавливаем профиль
    """
    client = MultiloginClient()
    launcher_resp = None

    print(f"\n================ Профиль {profile_id} ================\n")

    try:
        print(f"[*] Стартую профиль {profile_id} через Multilogin Launcher...")

        launcher_resp = client.start_profile(
            profile_id=profile_id,
            folder_id=folder_id,
            automation_type="playwright",
            headless=False,  # обычный режим, ближе к реальному пользователю
        )

        print("[+] Ответ Launcher:")
        print(launcher_resp)

        port = launcher_resp["data"]["port"]
        print(f"[+] Порт автоматизации профиля: {port}")

        with sync_playwright() as p:
            cdp_url = f"http://127.0.0.1:{port}"
            print(f"[*] Подключаюсь к браузеру через CDP: {cdp_url}")

            browser = p.chromium.connect_over_cdp(cdp_url)

            # Берём существующий контекст / страницу или создаём новую
            if browser.contexts:
                context = browser.contexts[0]
            else:
                context = browser.new_context()

            if context.pages:
                page = context.pages[0]
            else:
                page = context.new_page()  # viewport не указываем

                        # Обходим все сайты подряд в этом профиле
            for target_url in target_urls:
                print(f"\n=== ОБРАБАТЫВАЮ САЙТ: {target_url} (профиль {profile_id}) ===\n")

                # Загружаем страницу
                try:
                    page.goto(target_url, wait_until="load", timeout=90_000)
                except PlaywrightTimeoutError as e:
                    print(f"[!] Timeout при загрузке {target_url}: {e}")
                    print("[!] Продолжаю с тем, что успело загрузиться...")

                # 1) сразу после загрузки — часто баннер появляется сразу
                try:
                    try_accept_cookies(page)
                except Exception as e:
                    print(f"[!] Ошибка в try_accept_cookies (первый заход): {e}")

                # 2) скроллим, чтобы подгрузилась реклама и возможные попапы
                scroll_page(page)

                # 3) второй заход — на некоторых сайтах баннер вылезает позже
                try:
                    try_accept_cookies(page)
                except Exception as e:
                    print(f"[!] Ошибка в try_accept_cookies (после скролла): {e}")

                # 4) режем рекламу и сохраняем скрины/метаданные
                process_page(page, target_url)
            print("[*] Закрываю подключение к браузеру")
            browser.close()

    except Exception as e:
        print(f"[!] Ошибка в процессе профиля {profile_id}: {e}")

    finally:
        # Пытаемся остановить профиль, если он вообще стартовал
        if launcher_resp is not None:
            try:
                stop_resp = client.stop_profile(folder_id=folder_id, profile_id=profile_id)
                print(
                    f"[*] Остановил профиль {profile_id} через Launcher:",
                    stop_resp.get("status", {}).get("message", "OK"),
                )
            except Exception as e:
                print(f"[!] Не удалось остановить профиль {profile_id} через Launcher: {e}")

    print(f"[+] Профиль {profile_id}: работа завершена.")


# ---------- MAIN ----------

def main() -> None:
    folder_id = os.getenv("ML_DEFAULT_FOLDER_ID")
    if not folder_id:
        raise RuntimeError("В .env не задан ML_DEFAULT_FOLDER_ID (ID папки/группы в Multilogin).")

    target_urls = get_target_urls()

    # ---------- ВЫБОР ПРОФИЛЯ ----------
    single_profile = os.getenv("ML_PROFILE_SINGLE")
    if single_profile:
        all_profiles = [single_profile]
    else:
        de_profiles = get_geo_profiles("ML_PROFILE_IDS_DE")
        it_profiles = get_geo_profiles("ML_PROFILE_IDS_IT")
        all_profiles = de_profiles + it_profiles

    if not all_profiles:
        raise RuntimeError("Не заданы профили для работы.")

    if not target_urls:
        raise RuntimeError("Список сайтов пуст. Заполни ADSPY_SITES в .env или sites.txt.")

    # ---------- РАСПРЕДЕЛЯЕМ САЙТЫ ПО ПРОФИЛЯМ (round-robin) ----------
    # profile_sites[i] = список урлов, которые будет обходить i-й профиль
    profile_sites: List[List[str]] = [[] for _ in all_profiles]

    for i, url in enumerate(target_urls):
        profile_index = i % len(all_profiles)
        profile_sites[profile_index].append(url)

    print("[+] Планы для профилей:")
    for idx, profile_id in enumerate(all_profiles):
        urls_for_profile = profile_sites[idx]
        if urls_for_profile:
            print(f"   - {profile_id}: {', '.join(urls_for_profile)}")
        else:
            print(f"   - {profile_id}: (нет сайтов, профиль будет пропущен)")

    # Стартуем каждый профиль в отдельном процессе → параллельно
    processes: List[Process] = []

    for idx, profile_id in enumerate(all_profiles):
        urls_for_profile = profile_sites[idx]
        if not urls_for_profile:
            continue

        p = Process(
            target=run_worker_for_profile,
            args=(profile_id, folder_id, urls_for_profile),
        )
        p.start()
        processes.append(p)

    # Ждём завершения всех профилей
    for p in processes:
        p.join()

    print("\n[+] Готово: все профили отработали свои сайты.\n")


if __name__ == "__main__":
    main()