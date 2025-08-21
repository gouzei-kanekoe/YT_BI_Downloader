# -*- coding: utf-8 -*-
"""
EZGrab — 單檔可執行版用的主程式
- 第一次啟動：詢問下載資料夾，寫入使用者設定（不在程式旁邊，而在使用者設定路徑）
- 每次啟動：貼網址 → 選 1(高畫質影片) / 2(高品質 MP3)
- 自動確保 ffmpeg：若無則下載 Windows 64-bit 靜態版，解壓到快取資料夾並使用
- 使用 yt_dlp (Python 套件) API，不依賴外部 yt-dlp.exe
"""

import os
import sys
import json
import zipfile
import shutil
import tempfile
from pathlib import Path

import requests  # 會被打包進 exe
from yt_dlp import YoutubeDL  # 會被打包進 exe

# ---- 設定檔與快取位置（放在使用者資料夾，不和程式擺一起） ----
def get_app_dirs():
    # Windows：%APPDATA%\EZGrab（設定） / %LOCALAPPDATA%\EZGrab\cache（快取）
    base_config = Path(os.environ.get("APPDATA", Path.home())) / "EZGrab"
    base_cache = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "EZGrab" / "cache"
    base_config.mkdir(parents=True, exist_ok=True)
    base_cache.mkdir(parents=True, exist_ok=True)
    return base_config, base_cache

CONFIG_DIR, CACHE_DIR = get_app_dirs()
CONFIG_PATH = CONFIG_DIR / "config.json"
FFMPEG_BIN_DIR = CACHE_DIR / "ffmpeg" / "bin"  # 我們會把 ffmpeg.exe/ffprobe.exe 放這裡

# 永久有效的 Win64 靜態版 ffmpeg 下載鏈結（BtbN 維護的最新版）
FFMPEG_ZIP_URL = "https://github.com/BtbN/FFmpeg-Builds/releases/latest/download/ffmpeg-master-latest-win64-gpl.zip"

def load_config():
    if CONFIG_PATH.exists():
        try:
            return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}

def save_config(cfg: dict):
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

def ask_output_dir(cfg: dict) -> Path:
    out = cfg.get("output_dir", "").strip()
    if out and Path(out).exists():
        return Path(out)
    print("第一次使用：請輸入要儲存下載檔案的資料夾路徑（可輸入新路徑，會自動建立）：")
    while True:
        p = input("> ").strip().strip('"')
        if not p:
            print("未輸入路徑，已取消。")
            sys.exit(0)
        p = Path(os.path.abspath(os.path.expanduser(p)))
        try:
            p.mkdir(parents=True, exist_ok=True)
            cfg["output_dir"] = str(p)
            save_config(cfg)
            print(f"✅ 已記住下載資料夾：{p}\n")
            return p
        except Exception as e:
            print(f"無法建立資料夾：{e}，請再試一次。")

# ---- 下載/解壓工具 ----
def download_with_progress(url: str, dest: Path):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length", 0))
        done = 0
        chunk = 1024 * 256
        with open(dest, "wb") as f:
            for blk in r.iter_content(chunk_size=chunk):
                if blk:
                    f.write(blk)
                    done += len(blk)
                    if total:
                        pct = done * 100 // total
                        print(f"\r下載中… {pct}%", end="", flush=True)
    print("\r下載完成。         ")

def ensure_ffmpeg() -> Path:
    """確保 FFMPEG_BIN_DIR 下有 ffmpeg.exe/ffprobe.exe；若沒有就下載與解壓。回傳 bin 目錄路徑。"""
    ff = FFMPEG_BIN_DIR / "ffmpeg.exe"
    fp = FFMPEG_BIN_DIR / "ffprobe.exe"
    if ff.exists() and fp.exists():
        return FFMPEG_BIN_DIR

    print("未偵測到 ffmpeg，正在下載 Windows 64-bit 靜態版（僅首次）…")
    zip_path = CACHE_DIR / "ffmpeg.zip"
    try:
        download_with_progress(FFMPEG_ZIP_URL, zip_path)
        # 解壓到臨時資料夾，再把 bin/* 拷到 FFMPEG_BIN_DIR
        with zipfile.ZipFile(zip_path, "r") as z:
            with tempfile.TemporaryDirectory() as td:
                z.extractall(td)
                # 找出含有 bin\ffmpeg.exe 的資料夾
                td_path = Path(td)
                candidates = list(td_path.rglob("bin/ffmpeg.exe"))
                if not candidates:
                    candidates = list(td_path.rglob("bin\\ffmpeg.exe"))
                if not candidates:
                    raise RuntimeError("壓縮檔中找不到 ffmpeg.exe")
                src_bin = candidates[0].parent
                FFMPEG_BIN_DIR.mkdir(parents=True, exist_ok=True)
                # 複製 ffmpeg.exe/ffprobe.exe
                for name in ("ffmpeg.exe", "ffprobe.exe"):
                    src = src_bin / name
                    if src.exists():
                        shutil.copy2(src, FFMPEG_BIN_DIR / name)
        print("✅ ffmpeg 準備完成。\n")
    finally:
        try:
            if zip_path.exists():
                zip_path.unlink()
        except Exception:
            pass

    return FFMPEG_BIN_DIR

# ---- 主流程 ----
def choose_mode() -> tuple[str, str]:
    print("請貼上影片網址（支援 YouTube / bilibili）。直接 Enter 離開。")
    url = input("> ").strip()
    if not url:
        print("已取消。")
        sys.exit(0)

    print("\n選擇下載類型：")
    print("  1) 高畫質影片（自動合併最佳畫質 + 音訊）")
    print("  2) 高品質音源（轉 MP3）")
    choice = input("> ").strip()
    if choice not in ("1", "2"):
        print("無效選項。")
        sys.exit(0)
    return url, choice

def run():
    # 僅支援 Windows（ffmpeg 自動下載網址為 Win64）
    if os.name != "nt":
        print("這個單檔版目前僅針對 Windows 打包與自動安裝 ffmpeg。")
        sys.exit(1)

    cfg = load_config()
    out_dir = ask_output_dir(cfg)

    url, choice = choose_mode()

    # 下載設定
    ydl_opts = {
        "outtmpl": str(out_dir / "%(title)s.%(ext)s"),
        "noplaylist": False,       # 貼到播放清單就整份跑；若想只抓單支可改 True
        "nocheckcertificate": True,
        "windowsfilenames": True,
        "consoletitle": True,
        "noprogress": False,
        "nopart": False,
        "http_headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
        },
        "nooverwrites": False,
        "writethumbnail": False,
        "postprocessor_args": [],
        "merge_output_format": "mp4",  # 視訊合併時常見容器
    }

    if choice == "1":
        # 高畫質影片（最佳視訊 + 最佳音訊；必要時合併成 mp4/mkv）
        ydl_opts.update({
            "format": "bestvideo*+bestaudio/best",
        })
    else:
        # 高品質音源（轉 mp3，需要 ffmpeg）
        ffbin = ensure_ffmpeg()
        ydl_opts.update({
            "format": "bestaudio/best",
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "0",  # 0 = 最高
                }
            ],
            "ffmpeg_location": str(ffbin),
        })

    # 如果選 1 也盡量使用本機 ffmpeg（合併更穩）
    if choice == "1":
        try:
            ffbin = ensure_ffmpeg()
            ydl_opts["ffmpeg_location"] = str(ffbin)
        except Exception:
            pass  # 找不到就讓 yt-dlp 用內建邏輯/容器下載

    print(f"\n👉 下載到：{out_dir}\n")
    try:
        with YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
    except KeyboardInterrupt:
        print("\n已中止。")
    except Exception as e:
        print(f"\n❌ 發生錯誤：{e}")

if __name__ == "__main__":
    run()
