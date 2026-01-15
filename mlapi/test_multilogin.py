import os
import json
import time

from dotenv import load_dotenv

from mlapi.client import MultiloginClient


def main() -> None:
    # Загружаем .env
    load_dotenv()

    client = MultiloginClient()

    folder_id = os.getenv("ML_DEFAULT_FOLDER_ID")
    ids_raw = os.getenv("ML_PROFILE_IDS", "")

    if not folder_id:
        print("[!] Не задан ML_DEFAULT_FOLDER_ID в .env")
        return

    profile_ids = [p.strip() for p in ids_raw.split(",") if p.strip()]

    if not profile_ids:
        print("[!] ML_PROFILE_IDS пустой или не задан.")
        print("    Пример: ML_PROFILE_IDS=uuid1,uuid2,uuid3")
        return

    print("Using JWT starts with:", client.config.token[:30])
    print(f"[*] Нашёл профилей в списке: {len(profile_ids)}")

    for i, profile_id in enumerate(profile_ids, start=1):
        print(f"\n=== [{i}/{len(profile_ids)}] Стартую профиль {profile_id} ===")
        try:
            launcher_resp = client.start_profile(
                profile_id=profile_id,
                folder_id=folder_id,
                automation_type="playwright",
                headless=True,
            )
            print("[+] Ответ Launcher:")
            print(json.dumps(launcher_resp, ensure_ascii=False, indent=2))
        except Exception as e:
            print(f"[!] Ошибка при старте профиля {profile_id}: {repr(e)}")

        # Небольшая пауза, чтобы не долбить API
        time.sleep(1)


if __name__ == "__main__":
    main()