# -*- coding: utf-8 -*-
"""
EZGrab - YouTube / bilibili downloader.

This is intentionally a simple Windows console app. The only GUI element is the
folder picker used to choose where downloaded files are stored.
"""

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from urllib.error import HTTPError, URLError

import requests
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

DOWNLOAD_FOLDER_NAME = "下載內容(DOWNLOADER)"
SETTINGS_VERSION = 2
SETTINGS_VERSION_KEY = "settings_version"
FFMPEG_ZIP_URL = (
    "https://github.com/BtbN/FFmpeg-Builds/releases/latest/download/"
    "ffmpeg-master-latest-win64-gpl.zip"
)


def get_app_dirs():
    config_dir = Path(os.environ.get("APPDATA", Path.home())) / "EZGrab"
    cache_dir = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "EZGrab" / "cache"
    config_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    return config_dir, cache_dir


CONFIG_DIR, CACHE_DIR = get_app_dirs()
CONFIG_PATH = CONFIG_DIR / "config.json"
FFMPEG_BIN_DIR = CACHE_DIR / "ffmpeg" / "bin"


def clear_screen():
    if not sys.stdin.isatty():
        return
    os.system("cls" if os.name == "nt" else "clear")


def pause(message="按 Enter 返回主畫面..."):
    try:
        input(f"\n{message}")
    except (EOFError, KeyboardInterrupt):
        print()


def load_config():
    if not CONFIG_PATH.exists():
        return {}

    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}

    return data if isinstance(data, dict) else {}


def save_config(config):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    config[SETTINGS_VERSION_KEY] = SETTINGS_VERSION
    CONFIG_PATH.write_text(
        json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def normalize_download_folder(selected_folder):
    folder = Path(selected_folder).expanduser().resolve()
    if folder.name == DOWNLOAD_FOLDER_NAME:
        return folder
    return folder / DOWNLOAD_FOLDER_NAME


def pick_base_folder(title):
    script = f"""
Add-Type -AssemblyName System.Windows.Forms
$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description = @'
{title}
'@
$dialog.ShowNewFolderButton = $true
$result = $dialog.ShowDialog()
if ($result -eq [System.Windows.Forms.DialogResult]::OK) {{
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($dialog.SelectedPath)
    [Convert]::ToBase64String($bytes)
}}
"""
    encoded_script = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    try:
        completed = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-STA",
                "-ExecutionPolicy",
                "Bypass",
                "-EncodedCommand",
                encoded_script,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=300,
            creationflags=creation_flags,
        )
    except Exception as exc:
        print(f"無法開啟資料夾選擇視窗：{exc}")
        return None

    if completed.returncode != 0:
        print("無法開啟資料夾選擇視窗，請稍後再試。")
        return None

    selected = completed.stdout.decode("ascii", errors="ignore").strip()
    if not selected:
        return None

    try:
        return base64.b64decode(selected.splitlines()[-1]).decode("utf-8")
    except Exception as exc:
        print(f"無法讀取選擇的資料夾：{exc}")
        return None


def choose_download_folder(reason, existing_folder=None, reset_config=False):
    print(reason)
    selected = pick_base_folder("請選擇下載檔案要存放在哪個資料夾")

    if not selected:
        if existing_folder:
            print("沒有更改儲存位置，會繼續使用原本的資料夾。")
            return existing_folder
        print("沒有選擇資料夾，程式已結束。")
        return None

    download_folder = normalize_download_folder(selected)
    try:
        download_folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"無法建立下載資料夾：{exc}")
        return existing_folder

    config = {} if reset_config else load_config()
    config["output_dir"] = str(download_folder)
    save_config(config)
    print(f"下載資料夾已設定為：{download_folder}")
    return download_folder


def get_download_folder():
    config = load_config()

    if config.get(SETTINGS_VERSION_KEY) != SETTINGS_VERSION:
        return choose_download_folder(
            "第一次開啟新版需要重新設定存檔位置。程式會重設舊設定，並在你選的地方建立「下載內容(DOWNLOADER)」。",
            reset_config=True,
        )

    saved = config.get("output_dir", "")

    if saved:
        download_folder = Path(saved).expanduser()
        try:
            download_folder.mkdir(parents=True, exist_ok=True)
            return download_folder.resolve()
        except OSError:
            pass

    return choose_download_folder(
        "第一次使用需要先選擇存檔位置。程式會在你選的地方建立「下載內容(DOWNLOADER)」。"
    )


def open_folder(folder):
    try:
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(str(folder))
        return True
    except OSError as exc:
        print(f"無法打開下載資料夾：{exc}")
        return False


def download_with_progress(url, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(url, stream=True, timeout=60) as response:
        response.raise_for_status()
        total = int(response.headers.get("content-length", 0))
        done = 0

        with open(destination, "wb") as file:
            for block in response.iter_content(chunk_size=1024 * 256):
                if not block:
                    continue

                file.write(block)
                done += len(block)
                if total:
                    percent = done * 100 // total
                    print(f"\r正在準備 ffmpeg：{percent}%", end="", flush=True)

    print("\rffmpeg 準備完成。          ")


def ensure_ffmpeg():
    ffmpeg = FFMPEG_BIN_DIR / "ffmpeg.exe"
    ffprobe = FFMPEG_BIN_DIR / "ffprobe.exe"
    if ffmpeg.exists() and ffprobe.exists():
        return FFMPEG_BIN_DIR

    print("第一次轉檔需要準備 ffmpeg，請稍候...")
    zip_path = CACHE_DIR / "ffmpeg.zip"

    try:
        download_with_progress(FFMPEG_ZIP_URL, zip_path)
        with zipfile.ZipFile(zip_path, "r") as archive:
            with tempfile.TemporaryDirectory() as temp_dir:
                archive.extractall(temp_dir)
                candidates = list(Path(temp_dir).rglob("bin/ffmpeg.exe"))
                if not candidates:
                    raise RuntimeError("壓縮檔裡找不到 ffmpeg.exe。")

                source_bin = candidates[0].parent
                FFMPEG_BIN_DIR.mkdir(parents=True, exist_ok=True)
                for name in ("ffmpeg.exe", "ffprobe.exe"):
                    source = source_bin / name
                    if source.exists():
                        shutil.copy2(source, FFMPEG_BIN_DIR / name)

        if not ffmpeg.exists() or not ffprobe.exists():
            raise RuntimeError("ffmpeg 檔案沒有正確準備完成。")

        return FFMPEG_BIN_DIR
    except Exception as exc:
        raise RuntimeError(
            "無法準備 ffmpeg。請確認網路正常，或稍後再試。"
        ) from exc
    finally:
        try:
            if zip_path.exists():
                zip_path.unlink()
        except OSError:
            pass


class QuietLogger:
    def __init__(self):
        self.messages = []

    def debug(self, message):
        pass

    def warning(self, message):
        self.messages.append(str(message))

    def error(self, message):
        self.messages.append(str(message))


class ProgressPrinter:
    def __init__(self):
        self.last_update = 0.0

    def hook(self, status):
        now = time.time()
        if status.get("status") == "finished":
            print("\r下載完成，正在整理檔案...          ")
            return

        if status.get("status") != "downloading" or now - self.last_update < 0.4:
            return

        self.last_update = now
        total = status.get("total_bytes") or status.get("total_bytes_estimate") or 0
        downloaded = status.get("downloaded_bytes") or 0
        if total:
            percent = downloaded * 100 / total
            print(f"\r下載中：{percent:5.1f}%", end="", flush=True)
        else:
            mb = downloaded / 1024 / 1024
            print(f"\r下載中：{mb:.1f} MB", end="", flush=True)


def ask_download_type():
    print("\n請選擇下載格式：")
    print("1. 影片")
    print("2. 音樂 MP3")
    print("0. 返回主畫面")
    choice = input("> ").strip()

    if choice == "0":
        return None
    if choice in ("1", "2"):
        return choice

    print("選項不正確。")
    return None


def build_ydl_options(download_folder, choice, logger, progress):
    options = {
        "outtmpl": str(download_folder / "%(title)s.%(ext)s"),
        "noplaylist": False,
        "nocheckcertificate": True,
        "windowsfilenames": True,
        "consoletitle": True,
        "quiet": True,
        "no_warnings": True,
        "nopart": False,
        "nooverwrites": False,
        "writethumbnail": False,
        "merge_output_format": "mp4",
        "logger": logger,
        "progress_hooks": [progress.hook],
        "http_headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        },
    }

    ffmpeg_bin = ensure_ffmpeg()
    options["ffmpeg_location"] = str(ffmpeg_bin)

    if choice == "1":
        options["format"] = "bestvideo*+bestaudio/best"
    else:
        options.update(
            {
                "format": "bestaudio/best",
                "postprocessors": [
                    {
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": "mp3",
                        "preferredquality": "0",
                    }
                ],
            }
        )

    return options


def simplify_error(exc, logger=None):
    text_parts = [str(exc)]
    if logger:
        text_parts.extend(logger.messages)
    text = "\n".join(text_parts).lower()

    if isinstance(exc, (requests.ConnectionError, requests.Timeout, URLError)):
        return "網路連線失敗，請確認網路正常後再試。"
    if isinstance(exc, HTTPError):
        return "網站回應失敗，可能是暫時無法連線或影片無法存取。"
    if "unsupported url" in text or "not a valid url" in text:
        return "網址格式不正確，請確認你貼的是完整影片網址。"
    if "private" in text or "login" in text or "sign in" in text:
        return "這個影片可能需要登入、是私人影片，或目前無法公開存取。"
    if "copyright" in text or "blocked" in text or "not available" in text:
        return "影片可能受版權、地區或平台限制保護，無法下載。"
    if "ffmpeg" in text:
        return "轉檔工具 ffmpeg 發生問題，請重新開啟程式再試一次。"
    if "timed out" in text or "timeout" in text:
        return "連線逾時，可能是網路不穩或網站暫時太忙。"
    if "403" in text or "forbidden" in text:
        return "網站拒絕下載，可能是影片權限、版權或防下載限制。"
    if "404" in text:
        return "找不到這個影片，請確認網址是否正確。"
    if isinstance(exc, DownloadError):
        return "下載失敗。影片可能無法存取、受限制，或網址不正確。"

    return f"發生未預期的錯誤：{exc}"


def run_download(download_folder):
    url = input("\n請貼上 YouTube / bilibili 網址，或直接按 Enter 返回：\n> ").strip()
    if not url:
        return

    choice = ask_download_type()
    if not choice:
        pause()
        return

    logger = QuietLogger()
    progress = ProgressPrinter()

    try:
        options = build_ydl_options(download_folder, choice, logger, progress)
        print(f"\n下載位置：{download_folder}")
        print("開始下載，請稍候...")
        with YoutubeDL(options) as ydl:
            ydl.download([url])
        print("\n下載完成。")
        open_folder(download_folder)
        if ask_yes_no("要結束程式嗎？"):
            sys.exit(0)
        return
    except KeyboardInterrupt:
        print("\n已取消下載。")
    except Exception as exc:
        print(f"\n下載出錯：{simplify_error(exc, logger)}")

    pause()


def ask_yes_no(question):
    while True:
        answer = input(f"{question} (Y/N)：").strip().lower()
        if answer in ("y", "yes", "是", "好"):
            return True
        if answer in ("n", "no", "否", "不用"):
            return False
        print("請輸入 Y 或 N。")


def change_download_folder(current_folder):
    new_folder = choose_download_folder(
        "請重新選擇存檔位置。程式會在你選的地方建立「下載內容(DOWNLOADER)」。",
        existing_folder=current_folder,
    )
    pause()
    return new_folder or current_folder


def show_menu(download_folder):
    print("EZGrab 威力加強版")
    print("=" * 24)
    print(f"目前下載資料夾：{download_folder}")
    print()
    print("1. 下載影片/音樂")
    print("2. 打開下載資料夾")
    print("3. 更改資料夾儲存位置")
    print("4. 離開")


def run():
    if os.name != "nt":
        print("這個程式目前只支援 Windows。")
        sys.exit(1)

    download_folder = get_download_folder()
    if not download_folder:
        sys.exit(0)

    while True:
        clear_screen()
        show_menu(download_folder)
        choice = input("\n請選擇功能：").strip()

        if choice == "1":
            run_download(download_folder)
        elif choice == "2":
            open_folder(download_folder)
            time.sleep(0.5)
        elif choice == "3":
            download_folder = change_download_folder(download_folder)
        elif choice == "4":
            print("再見。")
            break
        else:
            print("選項不正確，請重新選擇。")
            time.sleep(1)


if __name__ == "__main__":
    run()
