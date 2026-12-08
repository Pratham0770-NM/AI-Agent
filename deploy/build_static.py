import os
import re
import shutil
from html import escape
from pathlib import Path
from urllib.parse import urlsplit


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PUBLISH_DIR = Path(
    os.environ.get("NETLIFY_PUBLISH_DIR", str(PROJECT_ROOT / "dist"))
).expanduser().resolve()

if PUBLISH_DIR == PROJECT_ROOT:
    raise ValueError("The frontend publish directory must not be the project root.")

api_base_url = os.environ.get("BEARX_API_BASE_URL", "").strip().rstrip("/")
parsed_api_base_url = urlsplit(api_base_url)
if (
    parsed_api_base_url.scheme != "https"
    or not parsed_api_base_url.netloc
    or parsed_api_base_url.path not in ("", "/")
    or parsed_api_base_url.query
    or parsed_api_base_url.fragment
    or parsed_api_base_url.username
    or parsed_api_base_url.password
):
    raise ValueError("Set BEARX_API_BASE_URL to the credential-free HTTPS origin of the deployed API.")

html_path = PROJECT_ROOT / "index.html"
html_content = html_path.read_text(encoding="utf-8")
html_content, replacements = re.subn(
    r'(<meta name="bearx-api-base-url" content=")[^"]*(" />)',
    lambda match: f"{match.group(1)}{escape(api_base_url, quote=True)}{match.group(2)}",
    html_content,
    count=1,
)
if replacements != 1:
    raise RuntimeError("Could not find the BearX API base URL meta tag.")

PUBLISH_DIR.mkdir(parents=True, exist_ok=True)
root_files = {"index.html", "manifest.webmanifest", "offline.html", "sw.js"}
allowed_files = set(root_files)
allowed_files.update(
    path.relative_to(PROJECT_ROOT).as_posix()
    for path in (PROJECT_ROOT / "assets").rglob("*")
    if path.is_file()
)
unexpected_files = {
    path.relative_to(PUBLISH_DIR).as_posix()
    for path in PUBLISH_DIR.rglob("*")
    if path.is_file()
} - allowed_files
if unexpected_files:
    raise RuntimeError(
        "The frontend publish directory contains unexpected files: "
        + ", ".join(sorted(unexpected_files))
    )

(PUBLISH_DIR / "index.html").write_text(html_content, encoding="utf-8")
for name in root_files - {"index.html"}:
    shutil.copy2(PROJECT_ROOT / name, PUBLISH_DIR / name)
shutil.copytree(
    PROJECT_ROOT / "assets",
    PUBLISH_DIR / "assets",
    dirs_exist_ok=True,
)
