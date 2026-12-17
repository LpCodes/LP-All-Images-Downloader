import argparse
import logging
import mimetypes
import os
import re
import sys
from typing import List, Optional
from urllib.parse import urlparse

import requests
import validators
from selenium import webdriver
from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".ico", ".tiff"}


def setup_driver(headless: bool = True, timeout: int = 30) -> webdriver.Chrome:
    """
    Set up and return a modern Selenium Chrome webdriver instance.
    Uses Selenium 4.6+ built-in Selenium Manager (no external driver manager required).
    """
    options = Options()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--log-level=3")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)

    try:
        driver = webdriver.Chrome(options=options)
        driver.set_page_load_timeout(timeout)
        return driver
    except WebDriverException as e:
        logger.error(f"Failed to initialize Chrome WebDriver: {e}")
        raise


def _guess_extension_from_url_or_header(url: str, response: Optional[requests.Response] = None) -> str:
    """
    Determine the appropriate image extension (.png, .webp, .jpg, etc.)
    from the URL or Content-Type header. Defaults to .jpg.
    """
    parsed_path = urlparse(url).path
    _, ext = os.path.splitext(parsed_path)
    ext = ext.lower()

    if ext in IMAGE_EXTENSIONS:
        return ext

    if response is not None:
        content_type = response.headers.get("content-type", "").split(";")[0].strip()
        guessed = mimetypes.guess_extension(content_type)
        if guessed:
            if guessed == ".jpe":
                return ".jpg"
            if guessed in IMAGE_EXTENSIONS:
                return guessed

    return ".jpg"


def download_image(url: str, save_path_without_ext: str, headers: Optional[dict] = None) -> Optional[str]:
    """
    Download an image from a URL to a specified path, auto-detecting the proper extension.

    :param url: Image URL.
    :param save_path_without_ext: Destination file path without extension.
    :param headers: Optional HTTP headers (e.g. User-Agent, Referer).
    :return: Full path of saved file if successful, None otherwise.
    """
    req_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        )
    }
    if headers:
        req_headers.update(headers)

    try:
        response = requests.get(url, headers=req_headers, timeout=15, stream=True)
        if response.status_code == 200:
            ext = _guess_extension_from_url_or_header(url, response)
            final_path = f"{save_path_without_ext}{ext}"

            with open(final_path, "wb") as file:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        file.write(chunk)
            return final_path
        else:
            logger.warning(f"Failed to download {url}: HTTP {response.status_code}")
    except requests.RequestException as e:
        logger.warning(f"Error downloading {url}: {e}")
    return None


def download_images(
    pageurl: str,
    nooftimesyouwanttoscroll: int = 3,
    output_dir: Optional[str] = None,
    headless: bool = True
) -> List[str]:
    """
    Downloads all detected images from the given webpage URL.

    Args:
        pageurl (str): The URL of the page to download images from.
        nooftimesyouwanttoscroll (int): Number of times to scroll the page for dynamic content.
        output_dir (Optional[str]): Custom directory path to save images. Defaults to 'Saved Images/<Page Title>'.
        headless (bool): Run browser in headless mode (default True).

    Returns:
        List[str]: List of paths to the successfully downloaded images.
    """
    if not isinstance(pageurl, str):
        raise TypeError("URL should be a string.")
    if not isinstance(nooftimesyouwanttoscroll, int):
        raise TypeError("nooftimesyouwanttoscroll should be an integer.")

    clean_url = pageurl.strip()
    if not clean_url.startswith(("http://", "https://")):
        clean_url = f"https://{clean_url}"

    if not validators.url(clean_url):
        raise ValueError(f"Invalid URL: {clean_url}")

    logger.info("Initializing browser...")
    driver = setup_driver(headless=headless)
    downloaded_files: List[str] = []

    try:
        logger.info(f"Loading webpage: {clean_url}")
        driver.get(clean_url)

        for i in range(max(0, nooftimesyouwanttoscroll)):
            logger.info(f"Scrolling page ({i + 1}/{nooftimesyouwanttoscroll})...")
            driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
            driver.implicitly_wait(2)

        # Collect images from <img> src and data-src (lazy loaded)
        img_elements = driver.find_elements(By.TAG_NAME, "img")
        logger.info(f"Found {len(img_elements)} <img> elements on the page.")

        # Determine target directory
        if output_dir:
            target_dir = output_dir
        else:
            page_title = driver.title or "downloaded_images"
            sanitized_title = re.sub(r"[^\w\s-]", "", page_title).strip()
            folder_name = " ".join(sanitized_title.split()) or "images"
            target_dir = os.path.join("Saved Images", folder_name)

        os.makedirs(target_dir, exist_ok=True)

        candidate_urls = []
        for elem in img_elements:
            src = elem.get_attribute("src") or elem.get_attribute("data-src")
            if src and validators.url(src):
                # Ignore inline tiny SVGs or tracking pixels if needed
                if not src.endswith(".svg"):
                    candidate_urls.append(src)

        # De-duplicate while preserving order
        unique_urls = list(dict.fromkeys(candidate_urls))
        logger.info(f"Downloading {len(unique_urls)} unique image URLs...")

        req_headers = {"Referer": clean_url}
        count = 0

        for idx, url in enumerate(unique_urls, start=1):
            file_base = os.path.join(target_dir, f"image_{idx}")
            saved_path = download_image(url, file_base, headers=req_headers)
            if saved_path:
                downloaded_files.append(saved_path)
                count += 1

        logger.info(f"Completed! Downloaded {count}/{len(unique_urls)} images.")
        logger.info(f"Saved at: {os.path.abspath(target_dir)}")
        return downloaded_files

    except TimeoutException:
        logger.error("Page load timed out.")
        raise
    except Exception as e:
        logger.error(f"Error during image download: {e}")
        raise
    finally:
        try:
            driver.quit()
        except Exception:
            pass


def main_cli():
    """CLI entrypoint for lpimagesdownloader command."""
    parser = argparse.ArgumentParser(
        description="LpImagesDownloader: Download all images from any webpage effortlessly."
    )
    parser.add_argument("url", help="URL of the webpage to scrape images from")
    parser.add_argument(
        "-s", "--scrolls", type=int, default=3, help="Number of times to scroll down the page (default: 3)"
    )
    parser.add_argument(
        "-o", "--output", type=str, default=None, help="Output directory to save images"
    )
    parser.add_argument(
        "--no-headless", action="store_true", help="Show browser window during execution"
    )

    args = parser.parse_args()
    try:
        download_images(
            pageurl=args.url,
            nooftimesyouwanttoscroll=args.scrolls,
            output_dir=args.output,
            headless=not args.no_headless
        )
    except KeyboardInterrupt:
        print("\nAborted by user.")
        sys.exit(1)
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main_cli()
