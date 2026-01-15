# adspy/scraper.py
"""
1) Принимает открытую страницу Playwright (Page)
2) Скроллит её, чтобы подгрузилась реклама
3) Находит кандидатов на рекламные блоки по CSS-селекторам
4) Фильтрует мусор
5) Сохраняет скриншоты рекламных блоков в data/ads/<site>/<network>/<advertiser>/*.png
6) Сохраняет метаданные в data/ads_metadata.json
7) Открывает лендинг, сохраняет PDF/скрин и ВСЮ цепочку редиректов
   в data/landings/<advertiser>/
"""
from adspy.db import init_db, insert_ad
import json
import os
import time
import uuid
import base64
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from urllib.parse import urlparse, parse_qs, unquote

from PIL import Image
from playwright.sync_api import Page, ElementHandle

import re  # оставим


# ---------------------------------------------------------------------------
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ДЛЯ ДОМЕНА / COOKIES
# ---------------------------------------------------------------------------

def domain_from_url(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower()
    host = host.split("@")[-1]
    if ":" in host:
        host = host.split(":", 1)[0]
    if host.startswith("www."):
        host = host[4:]
    return host or "unknown"


COOKIE_TEXTS = [
    "accept all", "accept & close", "accept cookies", "accept and close",
    "i agree", "agree", "got it", "ok", "okay",
    "alle akzeptieren", "alles akzeptieren", "zustimmen",
    "akzeptieren", "auswählen & zustimmen",
    "accetta tutto", "accetta e chiudi", "accetta i cookie",
    "accetto", "consenti", "accetta",
]


def try_accept_cookies(page: Page) -> None:
    button_labels_priority = [
        "Ablehnen", "Ich lehne ab", "Nur notwendige Cookies verwenden",
        "Nur notwendige Cookies", "Nur erforderliche Cookies",
        "Akzeptieren", "Alle akzeptieren", "Zustimmen", "Einverstanden",
        "Accept all", "I agree",
    ]

    close_selectors = [
        "button[aria-label*='schließen']",
        "button[aria-label*='Schließen']",
        "button[aria-label*='close']",
        "button[aria-label*='Close']",
        "button:has-text('OK')",
        "button:has-text('Ok')",
        "button:has-text('Got it')",
    ]

    def click_any_button(target) -> bool:
        for label in button_labels_priority:
            try:
                loc = target.locator(f"button:has-text('{label}')").first
                if loc and loc.is_visible():
                    print(f"[+] Нашёл cookie-кнопку '{label}', нажимаю...")
                    loc.click()
                    target.wait_for_timeout(1200)
                    return True
            except Exception:
                pass

            try:
                loc = target.locator(f"text='{label}'").first
                if loc and loc.is_visible():
                    print(f"[+] Нашёл текстовый элемент '{label}', нажимаю...")
                    loc.click()
                    target.wait_for_timeout(1200)
                    return True
            except Exception:
                pass

        for css in close_selectors:
            try:
                loc = target.locator(css).first
                if loc and loc.is_visible():
                    print(f"[+] Нашёл кнопку закрытия по селектору {css!r}, нажимаю...")
                    loc.click()
                    target.wait_for_timeout(1000)
                    return True
            except Exception:
                pass

        return False

    try:
        if click_any_button(page):
            return
    except Exception:
        pass

    try:
        for frame in page.frames:
            try:
                if click_any_button(frame):
                    return
            except Exception:
                continue
    except Exception:
        pass


# ---------------------------------------------------------------------------
# НАСТРОЙКИ / КОНСТАНТЫ
# ---------------------------------------------------------------------------

TARGET_URL = os.getenv("ADSPY_TARGET_URL", "https://www.bild.de")

SCROLL_STEPS = 8
SCROLL_PAUSE = 1.0

MIN_AD_WIDTH = 120
MIN_AD_HEIGHT = 60

AD_CANDIDATE_SELECTORS = (
    "iframe[src*='googlesyndication.com'], "
    "iframe[src*='doubleclick.net'], "
    "iframe[src*='g.doubleclick.net'], "
    "iframe[src*='ad'], iframe[src*='ads'], iframe[src*='banner'], "
    "[data-ad], [data-advert], "
    "[id*='ad'], [id*='Ad'], [id*='banner'], [id*='Banner'], "
    "[class*='ad-'], [class*='-ad'], [class*='advert'], "
    "[class*='banner'], [class*='Banner'], "
    "[class*='adsbygoogle'], ins.adsbygoogle, "
    "a[aria-label*='Ad'], a[aria-label*='Реклама'], "
    "div[aria-label*='Ad'], div[aria-label*='Реклама']"
)

GOOGLE_HINTS = [
    "googlesyndication.com",
    "doubleclick.net",
    "googleads.g.doubleclick.net",
    "adsbygoogle",
    "google_ads_iframe",
]

TABOOLA_HINTS = ["taboola.com", "taboola-", "tbl-", "data-taboola"]
OUTBRAIN_HINTS = ["outbrain.com", "outbrain-", "ob-widget", "ob_container"]

AD_MARKER_WORDS = [
    "ad", "ads", "advert", "advertisement", "sponsored", "sponsor",
    "реклама", "спонсор", "anzeige", "werbung",
]

# Домены-трекеры/прокладки (их НЕ считаем рекламодателем)
TRACKER_DOMAINS = {
    "bing.com",
    "adnxs.com", "msft-ssp-emea.adnxs.com",
    "mediago.io", "trace-eu.mediago.io",
    "doubleclick.net", "g.doubleclick.net", "googleads.g.doubleclick.net",
    "googlesyndication.com",
    "taboola.com",
    "outbrain.com",
}

# ---------------------------------------------------------------------------
# ПУТИ ДЛЯ СОХРАНЕНИЯ ДАННЫХ
# ---------------------------------------------------------------------------

ROOT_DIR = Path(__file__).resolve().parents[1]

DATA_DIR = ROOT_DIR / "data"
PAGES_DIR = DATA_DIR / "pages"
ADS_DIR = DATA_DIR / "ads"
META_FILE = DATA_DIR / "ads_metadata.json"
LANDINGS_DIR = DATA_DIR / "landings"

for d in (DATA_DIR, PAGES_DIR, ADS_DIR, LANDINGS_DIR):
    d.mkdir(parents=True, exist_ok=True)
    
init_db(ROOT_DIR)


# ---------------------------------------------------------------------------
# МОДЕЛЬ МЕТАДАННЫХ
# ---------------------------------------------------------------------------

@dataclass
class AdMetadata:
    id: str
    site: str
    page_url: str
    screenshot_path: str
    text: str
    links: List[str]
    image_urls: List[str]
    bbox: Dict[str, float]
    network: str
    created_at: str
    advertiser_domain: Optional[str] = None
    redirect_source_domain: Optional[str] = None   # <-- ДОБАВИЛИ
    landing_url: Optional[str] = None
    landing_capture_path: Optional[str] = None
    landing_redirects: Optional[List[str]] = None


# ---------------------------------------------------------------------------
# ПРОЧИЕ ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# ---------------------------------------------------------------------------

def get_site_slug(page_url: str) -> str:
    return domain_from_url(page_url)


def scroll_page(page: Page, steps: int = SCROLL_STEPS, pause: float = SCROLL_PAUSE) -> None:
    for _ in range(steps):
        page.mouse.wheel(0, 1000)
        time.sleep(pause)


def load_existing_metadata() -> List[Dict[str, Any]]:
    if META_FILE.exists():
        try:
            with META_FILE.open("r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    return []


def save_metadata(all_ads: List[Dict[str, Any]]) -> None:
    with META_FILE.open("w", encoding="utf-8") as f:
        json.dump(all_ads, f, ensure_ascii=False, indent=2)
    print(f"[+] Метаданные сохранены в {META_FILE}")


def extract_links(element: ElementHandle) -> List[str]:
    try:
        links = element.eval_on_selector_all("a", "els => els.map(e => e.href).filter(Boolean)")
        return links or []
    except Exception:
        return []


def extract_image_urls(element: ElementHandle) -> List[str]:
    try:
        imgs = element.eval_on_selector_all("img", "els => els.map(e => e.src).filter(Boolean)")
        return imgs or []
    except Exception:
        return []


def clean_text(s: Optional[str]) -> str:
    if not s:
        return ""
    return " ".join(s.split())


def is_mostly_blank(image_path: Path, threshold: float = 0.98) -> bool:
    try:
        with Image.open(image_path) as img:
            img = img.convert("L")
            img = img.resize((64, 64))
            hist = img.histogram()
            total = sum(hist)
            max_bucket = max(hist)
            same_ratio = max_bucket / total if total else 1.0
            return same_ratio >= threshold
    except Exception:
        return False


def detect_network(element: ElementHandle, links: List[str], img_urls: List[str]) -> str:
    try:
        html = (element.inner_html() or "").lower()
    except Exception:
        html = ""

    # важно для iframe: по src можно понять сеть
    try:
        src = (element.get_attribute("src") or "").lower()
    except Exception:
        src = ""

    haystack = " ".join([
        html,
        src,
        " ".join(links).lower(),
        " ".join(img_urls).lower(),
    ])

    if any(h in haystack for h in OUTBRAIN_HINTS):
        return "outbrain"
    if any(h in haystack for h in TABOOLA_HINTS):
        return "taboola"
    if any(h in haystack for h in GOOGLE_HINTS):
        return "google"
    return "unknown"


def get_block_and_parents_text(el: ElementHandle, levels_up: int = 6) -> str:
    try:
        raw = el.evaluate(
            """(node, levels) => {
                let parts = [];
                let cur = node;
                for (let i = 0; i <= levels && cur; i++) {
                    if (cur.innerText) parts.push(cur.innerText);
                    cur = cur.parentElement;
                }
                return parts.join(" ");
            }""",
            levels_up,
        )
    except Exception:
        return ""
    return clean_text(raw or "")


def extract_embedded_urls(u: str) -> List[str]:
    """
    В трекерных URL часто спрятан конечный сайт в параметрах: u, rlink, url, redirect, dest...
    Иногда base64. Пытаемся вытащить.
    """
    out: List[str] = []
    try:
        q = parse_qs(urlparse(u).query)
    except Exception:
        return out

    keys = ("u", "url", "rlink", "redirect", "dest", "target", "clickenc")

    for k in keys:
        for v in q.get(k, []):
            vv = unquote(v)

            if vv.startswith("http://") or vv.startswith("https://"):
                out.append(vv)

            # base64 fallback
            try:
                decoded = base64.b64decode(vv + "==", validate=False).decode("utf-8", "ignore")
                decoded = unquote(decoded)
                if "http" in decoded:
                    i = decoded.find("http")
                    out.append(decoded[i:].strip())
            except Exception:
                pass

    return out


def pick_advertiser_domain(redirects: Optional[List[str]], landing_url: Optional[str]) -> str:
    # если дошли до нормального финала — берём его
    if landing_url:
        d = domain_from_url(landing_url)
        if d and d not in TRACKER_DOMAINS:
            return d

    # иначе ищем с конца цепочки “не-трекер”
    if redirects:
        for u in reversed(redirects):
            d = domain_from_url(u)
            if d and d not in TRACKER_DOMAINS:
                return d

            # если это трекер — попробуем вытащить конечный URL из параметров
            for embedded in extract_embedded_urls(u):
                d2 = domain_from_url(embedded)
                if d2 and d2 not in TRACKER_DOMAINS:
                    return d2

        # fallback: хотя бы последний домен
        return domain_from_url(redirects[-1]) or "unknown"

    return domain_from_url(landing_url or "") or "unknown"


def collect_redirects_playwright(landing_page: Page, start_url: str, timeout_ms: int = 60_000) -> List[str]:
    """
    Собираем цепочку переходов так, как её реально проходит браузер:
    - HTTP 3xx
    - JS redirect
    - meta refresh
    """
    chain: List[str] = []

    def push(u: str):
        if not u:
            return
        if not (u.startswith("http://") or u.startswith("https://")):
            return
        if not chain or chain[-1] != u:
            chain.append(u)

    def on_frame_navigated(frame):
        if frame == landing_page.main_frame:
            push(frame.url)

    landing_page.on("framenavigated", on_frame_navigated)

    try:
        push(start_url)
        landing_page.goto(start_url, wait_until="domcontentloaded", timeout=timeout_ms)

        # время на client-side редиректы
        try:
            landing_page.wait_for_load_state("load", timeout=20_000)
        except Exception:
            pass
        try:
            landing_page.wait_for_load_state("networkidle", timeout=15_000)
        except Exception:
            pass

        landing_page.wait_for_timeout(1200)
        push(landing_page.url)
    finally:
        try:
            landing_page.off("framenavigated", on_frame_navigated)
        except Exception:
            pass

    return chain


# ---------------------------------------------------------------------------
# ОСНОВНАЯ ЛОГИКА ОБРАБОТКИ СТРАНИЦЫ
# ---------------------------------------------------------------------------

def process_page(page: Page, url: str) -> None:
    site_slug = get_site_slug(url)

    site_pages_dir = PAGES_DIR / site_slug
    site_ads_dir = ADS_DIR / site_slug
    site_pages_dir.mkdir(parents=True, exist_ok=True)
    site_ads_dir.mkdir(parents=True, exist_ok=True)

    # HTML + полный скрин страницы
    html_path = site_pages_dir / "page.html"
    screenshot_path = site_pages_dir / "page.png"

    html = page.content()
    html_path.write_text(html, encoding="utf-8")
    page.screenshot(path=str(screenshot_path), full_page=True)
    print(f"[+] HTML страницы сохранён в {html_path}")
    print(f"[+] Скрин страницы сохранён в {screenshot_path}")

    candidates = page.query_selector_all(AD_CANDIDATE_SELECTORS)
    print(f"[+] Найдено кандидатов на рекламу: {len(candidates)}")

    existing = load_existing_metadata()
    ads_for_this_run: List[Dict[str, Any]] = []
    stats = {"google": 0, "taboola": 0, "outbrain": 0, "unknown": 0}

    page_domain = domain_from_url(url)

    for idx, el in enumerate(candidates, start=1):
        try:
            box = el.bounding_box()
            if not box:
                continue

            if box["width"] < MIN_AD_WIDTH or box["height"] < MIN_AD_HEIGHT:
                continue

            try:
                tag_name = el.evaluate("el.tagName.toLowerCase()")
            except Exception:
                tag_name = ""
            is_iframe = (tag_name == "iframe")

            text = ""
            links: List[str] = []
            img_urls: List[str] = []

            if not is_iframe:
                text = clean_text(el.inner_text())
                links = extract_links(el)
                img_urls = extract_image_urls(el)

                if not text and not links and not img_urls:
                    continue

                # фильтр: нужны картинки (иначе часто редакционный блок)
                if not img_urls:
                    continue

            parents_text = get_block_and_parents_text(el, levels_up=6)
            combined_text = " ".join(t for t in (text, parents_text) if t)

            network = detect_network(el, links, img_urls)

            lower_text = (combined_text or "").lower()
            has_marker_word = any(word in lower_text for word in AD_MARKER_WORDS)

            external_links = [l for l in links if domain_from_url(l) != page_domain]

            if not is_iframe:
                if not has_marker_word:
                    if external_links and not img_urls:
                        continue

            ad_element = el

            # скрин в временную точку
            ad_id = str(uuid.uuid4())
            temp_ad_path = site_ads_dir / f"{ad_id}.png"
            ad_element.screenshot(path=str(temp_ad_path))

            # пустые блоки режем
            if is_mostly_blank(temp_ad_path):
                print(f"    [-] Блок #{idx} почти пустой, удаляю {temp_ad_path.name}")
                try:
                    temp_ad_path.unlink()
                except Exception:
                    pass
                continue

            # --- лендинг + редиректы ---
            main_link: Optional[str] = None 
            if links:
                main_link = external_links[0] if external_links else links[0]

            landing_url: Optional[str] = None
            landing_capture_path: Optional[str] = None
            landing_redirects: Optional[List[str]] = None

            advertiser_domain_final = "unknown"
            redirect_source_domain: Optional[str] = None

            if main_link:
                landing_page = None
                try:
                    context = page.context
                    landing_page = context.new_page()

                    landing_redirects = collect_redirects_playwright(landing_page, main_link)
                    landing_url = landing_page.url

                    # 1) откуда стартовали редиректы (первый URL в цепочке)
                    if landing_redirects:
                        redirect_source_domain = domain_from_url(landing_redirects[0])

                    # 2) КТО рекламодатель (не трекер)
                    advertiser_domain_final = pick_advertiser_domain(landing_redirects, landing_url)

                    # сохраняем лендинг в data/landings/<advertiser>/
                    landing_dir = LANDINGS_DIR / advertiser_domain_final
                    landing_dir.mkdir(parents=True, exist_ok=True)

                    # PDF/PNG
                    pdf_path = landing_dir / f"{ad_id}.pdf"
                    try:
                        landing_page.pdf(path=str(pdf_path))
                        landing_capture_path = str(pdf_path.relative_to(ROOT_DIR))
                    except Exception:
                        png_path = landing_dir / f"{ad_id}.png"
                        landing_page.screenshot(path=str(png_path), full_page=True)
                        landing_capture_path = str(png_path.relative_to(ROOT_DIR))

                    # редиректы в файл
                    redirects_path = landing_dir / f"{ad_id}_redirects.txt"
                    redirects_path.write_text("\n".join(landing_redirects or []), encoding="utf-8")

                except Exception as e:
                    print(f"    [!] Не удалось обработать лендинг для блока #{idx}: {e}")

                finally:
                    try:
                        if landing_page:
                            landing_page.close()
                    except Exception:
                        pass

            # если лендинг не открылся — всё равно пытаемся определить рекламодателя из редиректов/landing_url
            if advertiser_domain_final == "unknown":
                advertiser_domain_final = pick_advertiser_domain(landing_redirects, landing_url)

            # --- раскидываем скрин по папкам: data/ads/<site>/<network>/<advertiser>/<ad_id>.png ---
            owner_dir = site_ads_dir / network / advertiser_domain_final
            owner_dir.mkdir(parents=True, exist_ok=True)
            final_ad_path = owner_dir / f"{ad_id}.png"

            try:
                temp_ad_path.replace(final_ad_path)
            except Exception:
                final_ad_path.write_bytes(temp_ad_path.read_bytes())
                try:
                    temp_ad_path.unlink()
                except Exception:
                    pass

            rel_screenshot_path = str(final_ad_path.relative_to(ROOT_DIR))

            meta = AdMetadata(
                id=ad_id,
                site=site_slug,
                page_url=url,
                screenshot_path=rel_screenshot_path,
                text=text,
                links=links,
                image_urls=img_urls,
                bbox={"x": box["x"], "y": box["y"], "width": box["width"], "height": box["height"]},
                network=network,
                created_at=datetime.utcnow().isoformat() + "Z",
                advertiser_domain=advertiser_domain_final,
                redirect_source_domain=redirect_source_domain,
                landing_url=landing_url,
                landing_capture_path=landing_capture_path,
                landing_redirects=landing_redirects,
            )

            ads_for_this_run.append(asdict(meta))
            meta_dict = asdict(meta)
            meta_dict["_domain_func"] = domain_from_url  # чтобы db.py мог домены посчитать

            insert_ad(
                ROOT_DIR,
                meta_dict,
                redirects=landing_redirects
            )
            stats[network] = stats.get(network, 0) + 1

            print(f"    [+] Сохранён рекламный блок #{idx} ({network}/{advertiser_domain_final}) -> {final_ad_path.name}")

        except Exception as e:
            print(f"    [!] Ошибка при обработке блока #{idx}: {e}")

    if not ads_for_this_run:
        print("[!] Не удалось выделить ни одного рекламного блока по заданным правилам")
        return

    existing.extend(ads_for_this_run)
    save_metadata(existing)

    print("[+] Статистика по сетям за этот запуск:")
    for net in ("google", "taboola", "outbrain", "unknown"):
        print(f"    - {net}: {stats.get(net, 0)}")