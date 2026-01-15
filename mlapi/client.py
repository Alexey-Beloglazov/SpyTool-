import os
from dataclasses import dataclass
from typing import Any, Dict, Optional
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv

# Загружаем переменные из .env (лежит в корне проекта)
load_dotenv()


@dataclass
class MLConfig:
    api_base_url: str          # https://api.multilogin.com
    launcher_base_url: str     # https://launcher.mlx.yt:45001
    api_token: str             # JWT из /workspace/automation_token
    launcher_token: str        # JWT из /user/signin


def load_config() -> MLConfig:
    """
    Читает настройки из .env и проверяет, что всё заполнено.
    """
    api_base = os.getenv("ML_API_BASE_URL")
    launcher_base = os.getenv("ML_LAUNCHER_BASE_URL")

    api_token = os.getenv("ML_API_TOKEN")
    launcher_token = os.getenv("ML_LAUNCHER_TOKEN")

    if not api_base or not launcher_base or not api_token or not launcher_token:
        raise RuntimeError(
            "Нужно задать ML_API_BASE_URL, ML_LAUNCHER_BASE_URL, "
            "ML_API_TOKEN и ML_LAUNCHER_TOKEN в .env"
        )

    return MLConfig(
        api_base_url=api_base.rstrip("/"),
        launcher_base_url=launcher_base.rstrip("/"),
        api_token=api_token,
        launcher_token=launcher_token,
    )


class MultiloginClient:
    """
    Клиент для Multilogin X:
    - create_profile: создаёт профиль (через API).
    - start_profile: запускает профиль (через Launcher).
    - stop_profile: останавливает профиль (через Launcher).
    """

    def __init__(self, config: Optional[MLConfig] = None) -> None:
        if config is None:
            config = load_config()
        self.config = config

        # Отладочный вывод — ДОЛЖНЫ быть две разные строки
        print("API JWT starts with:      ", self.config.api_token[:30])
        print("Launcher JWT starts with: ", self.config.launcher_token[:30])

        self.session = requests.Session()

        self.api_headers = {
            "Authorization": f"Bearer {self.config.api_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        self.launcher_headers = {
            "Authorization": f"Bearer {self.config.launcher_token}",
            "Accept": "application/json",
        }

    def _api_url(self, path: str) -> str:
        return f"{self.config.api_base_url}{path}"

    def _launcher_url(self, path: str) -> str:
        return f"{self.config.launcher_base_url}{path}"

    # ------------- СОЗДАНИЕ ПРОФИЛЯ (API) -----------------

    def create_profile(self, name: str = "Profile from script") -> Dict[str, Any]:
        """
        POST https://api.multilogin.com/profile/create
        """
        path = "/profile/create"

        payload: Dict[str, Any] = {
            "name": name,
            "browser_type": "mimic",
            "os_type": "windows",
            "auto_update_core": True,
        }

        resp = self.session.post(
            self._api_url(path),
            json=payload,
            headers=self.api_headers,
        )

        if not resp.ok:
            print("=== Profile Create ERROR ===")
            print("Status code:", resp.status_code)
            print("Response text:", resp.text)
            print("================================")
            resp.raise_for_status()

        return resp.json()

    # ------------- СТАРТ ПРОФИЛЯ (LAUNCHER) ---------------

    def start_profile(
        self,
        profile_id: str,
        folder_id: str,
        automation_type: str = "playwright",
        headless: bool = False,
    ) -> Dict[str, Any]:
        """
        Старт профиля через Launcher:

        GET https://launcher.mlx.yt:45001
            /api/v2/profile/f/{folder_id}/p/{profile_id}/start
            ?automation_type=playwright&headless_mode=false
        """
        path = f"/api/v2/profile/f/{folder_id}/p/{profile_id}/start"

        params = {
            "automation_type": automation_type,
            "headless_mode": str(headless).lower(),
        }

        resp = self.session.get(
            self._launcher_url(path),
            params=params,
            headers=self.launcher_headers,
            verify=False,  # самоподписанный сертификат
        )

        if not resp.ok:
            print("=== Launcher START ERROR ===")
            print("Status code:", resp.status_code)
            print("Response text:", resp.text)
            print("URL:", resp.url)
            print("================================")
            resp.raise_for_status()

        return resp.json()

    # ------------- СТОП ПРОФИЛЯ (LAUNCHER) ----------------

        # ------------- СТОП ПРОФИЛЯ (LAUNCHER) ----------------

    def stop_profile(self, folder_id: str, profile_id: str) -> Dict[str, Any]:
        """
        Останавливает профиль в Multilogin Launcher.

        Актуальный запрос для Launcher:

        GET https://launcher.mlx.yt:45001/api/v1/profile/stop/p/:profile_id

        Параметр folder_id здесь не нужен, но оставлен в сигнатуре
        ради обратной совместимости с существующими вызовами.
        """
        # folder_id сейчас не используется, путь строится только по profile_id
        path = f"/api/v1/profile/stop/p/{profile_id}"

        resp = self.session.get(
            self._launcher_url(path),
            headers=self.launcher_headers,
            timeout=60,
            verify=False,  # самоподписанный сертификат
        )

        if not resp.ok:
            print("=== Launcher STOP ERROR ===")
            print("Status code:", resp.status_code)
            print("Response text:", resp.text)
            print("URL:", resp.url)
            print("================================")
            resp.raise_for_status()

        return resp.json()