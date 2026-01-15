from urllib.parse import urlparse
from pathlib import Path

# Корень проекта: .../adspy_core
BASE_DIR = Path(__file__).resolve().parent.parent

# data/ads
ADS_DIR = BASE_DIR / "data" / "ads"


def get_site_slug(url: str) -> str:
    """
    https://www.spiegel.de -> spiegel.de
    https://sub.domain.co.uk -> sub.domain.co.uk
    """
    host = urlparse(url).netloc
    if host.startswith("www."):
        host = host[4:]
    # на всякий случай, если будут порты и т.п.
    host = host.replace(":", "_")
    return host


def get_ad_path(target_url: str, network: str, ad_uuid: str) -> Path:
    """
    Вернёт путь вида:
    data/ads/nytimes.com/google/<ad_uuid>.png

    Любой новый сайт -> новая папка создаётся автоматически.
    """
    site_slug = get_site_slug(target_url)

    # data/ads/<site>/<network>/
    site_dir = ADS_DIR / site_slug / network
    site_dir.mkdir(parents=True, exist_ok=True)

    return site_dir / f"{ad_uuid}.png"

def detect_ad_network(redirects: list[str]) -> str:
    joined = " ".join(redirects).lower()

    if "doubleclick.net" in joined or "googleadservices" in joined:
        return "google"
    if "outbrain.com" in joined:
        return "outbrain"
    if "taboola.com" in joined:
        return "taboola"
    if "mgid.com" in joined:
        return "mgid"

    if redirects:
        return "direct"

    return "unknown"