"""
conan_automation_github.py — Detective Conan automated downloader + multi-service uploader

Enhanced version with:
  • Multi-service upload support (DoodStream, Streamtape, Mixdrop, Vidoza, LuluStream, Streamp2p)
  • Sequential torrent processing: download → process → upload ALL services → cleanup → next
  • Auto file splitting for files > 50GB
  • Bulk search with proper sequential workflow
  • GitHub Actions compatible with auto-updates
  • Error isolation per episode/movie
"""

import os
import re
import sys
import glob
import time
import shutil
import subprocess
from datetime import datetime
from typing import Optional, Dict, List, Tuple

import requests
from bs4 import BeautifulSoup

from conan_utils import xor_encrypt
from conan_multi_uploader import (
    MultiUploader, upload_video, get_primary_url, 
    split_large_file, cleanup_split_parts, UploadResult, MultiUploadResult
)

# ─────────────────────────────────────────────────────────────────────────────
# API KEYS (hardcoded as requested)
# ─────────────────────────────────────────────────────────────────────────────

DOODSTREAM_API_KEY   = "554366xrjxeza9m7e4m02v"
STREAMTAPE_API_KEY   = "b0f875e9715174a887f8"
MIXDROP_API_KEY      = "nIRmtTWxzysgofZ"
VIDOZA_API_KEY       = "pc4yub0yrycivh4lastd4xnjvlu5vdbtrbpuj00rhjlh32kpxlktirowmb3z"
LULUSTREAM_API_KEY   = "256038ei4wbis01mi3tunh"
STREAMP2P_API_KEY    = "2a82d855a5801d4f32c498f8"

# ─────────────────────────────────────────────────────────────────────────────
# CONFIGURATION
# ─────────────────────────────────────────────────────────────────────────────

HARD_SUB_FOLDER_ID   = os.environ.get("HARD_SUB_FOLDER_ID", "")
SOFT_SUB_FOLDER_ID   = os.environ.get("SOFT_SUB_FOLDER_ID", "")

BASE_EPISODE         = int(os.environ.get("BASE_EPISODE", "1193"))
BASE_DATE            = os.environ.get("BASE_DATE", "2026-03-14")

EPISODE_OVERRIDE     = os.environ.get("EPISODE_OVERRIDE", "").strip()
MAGNET_LINKS         = os.environ.get("MAGNET_LINKS", "").strip()
CUSTOM_SEARCH        = os.environ.get("CUSTOM_SEARCH", "").strip()
NYAA_UPLOADER_URL    = os.environ.get("NYAA_UPLOADER_URL", "").strip()

MOVIE_MODE           = os.environ.get("MOVIE_MODE", "0").strip() == "1"

# Title templates
HS_TITLE_TPL         = os.environ.get("HS_TITLE_TPL", "Detective Conan - {ep} HS")
SS_TITLE_TPL         = os.environ.get("SS_TITLE_TPL", "Detective Conan - {ep} SS")
MOVIE_HS_TITLE_TPL   = os.environ.get("MOVIE_HS_TITLE_TPL", "Detective Conan Movie - {num} HS")
MOVIE_SS_TITLE_TPL   = os.environ.get("MOVIE_SS_TITLE_TPL", "Detective Conan Movie - {num} SS")

HTML_FILE            = os.environ.get("HTML_FILE", "index.html")

# Upload services to use (can be configured via env)
UPLOAD_SERVICES      = os.environ.get("UPLOAD_SERVICES", 
    "doodstream,streamtape,mixdrop,vidoza,lulustream,streamp2p").split(",")

# Preferred service for primary URL
PREFERRED_SERVICE_ORDER = ["doodstream", "streamtape", "mixdrop", "vidoza", "lulustream", "streamp2p"]

# Folder IDs per service
SERVICE_FOLDERS = {
    "doodstream": {"hs": HARD_SUB_FOLDER_ID, "ss": SOFT_SUB_FOLDER_ID},
    "streamtape": {"hs": "", "ss": ""},
    "mixdrop": {"hs": "", "ss": ""},
    "vidoza": {"hs": "", "ss": ""},
    "lulustream": {"hs": "", "ss": ""},
    "streamp2p": {"hs": "", "ss": ""},
}

# ─────────────────────────────────────────────────────────────────────────────
# EPISODE / MOVIE NUMBER PARSING
# ─────────────────────────────────────────────────────────────────────────────

def parse_file_info(filename: str) -> Tuple[Optional[int], bool]:
    """
    Auto-detect whether a file is a movie or episode, and extract the number.
    Returns (number, is_movie).
    """
    base = os.path.basename(filename)
    
    if MOVIE_MODE:
        m = re.search(r"\bMovie\s*[-\u2013]?\s*(\d{1,3})\b", base, re.IGNORECASE)
        if not m:
            m = re.search(r"\b(\d{1,3})\b", base)
        num = int(m.group(1)) if m else None
        return num, True
    
    # Check for Movie / OVA / Film keywords
    movie_kw = re.search(r"\b(Movie|Film|OVA)\b", base, re.IGNORECASE)
    if movie_kw:
        m = re.search(r"\b(?:Movie|Film|OVA)\s*[-\u2013]?\s*(\d{1,3})\b", base, re.IGNORECASE)
        if not m:
            m = re.search(r"\b(\d{1,3})\b", base)
        num = int(m.group(1)) if m else None
        return num, True
    
    # Standard episode pattern
    m = re.search(r"Detective Conan\s*[-\u2013]\s*(\d{3,4})\b", base, re.IGNORECASE)
    if m:
        return int(m.group(1)), False
    
    # Fallback: any 3-4 digit number
    m = re.search(r"\b(\d{3,4})\b", base)
    if m:
        return int(m.group(1)), False
    
    return None, False


def get_auto_episode() -> int:
    """Return the auto-calculated episode based on BASE_DATE."""
    base_dt = datetime.strptime(BASE_DATE, "%Y-%m-%d")
    weeks = max(0, (datetime.now() - base_dt).days // 7)
    return BASE_EPISODE + weeks


def parse_episode_override(raw: str) -> List[int]:
    """Parse EPISODE_OVERRIDE into list of episode numbers."""
    raw = raw.strip()
    if not raw:
        return [get_auto_episode()]
    
    episodes = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            halves = part.split("-", 1)
            try:
                start = int(halves[0].strip())
                end = int(halves[1].strip())
                if start > end:
                    start, end = end, start
                episodes.extend(range(start, end + 1))
            except ValueError:
                print(f"  WARNING: could not parse range '{part}'", file=sys.stderr)
        else:
            try:
                episodes.append(int(part))
            except ValueError:
                print(f"  WARNING: could not parse episode '{part}'", file=sys.stderr)
    
    if not episodes:
        return [get_auto_episode()]
    
    # Deduplicate
    seen = set()
    return [ep for ep in episodes if not (ep in seen or seen.add(ep))]


# ─────────────────────────────────────────────────────────────────────────────
# NYAA SEARCH
# ─────────────────────────────────────────────────────────────────────────────

def search_nyaa(episode: int) -> Optional[str]:
    """Search Nyaa for episode and return magnet link."""
    query = CUSTOM_SEARCH if CUSTOM_SEARCH else f"Detective Conan - {episode} 1080p"
    base = NYAA_UPLOADER_URL.rstrip("/") if NYAA_UPLOADER_URL else "https://nyaa.si"
    url = f"{base}?f=0&c=1_2&q={requests.utils.quote(query)}"
    print(f"  Searching Nyaa: {url}")
    
    try:
        soup = BeautifulSoup(requests.get(url, timeout=30).text, "html.parser")
    except Exception as e:
        print(f"  Nyaa error: {e}", file=sys.stderr)
        return None
    
    # Look for trusted uploads first
    for row in soup.select("tr.success, tr.default"):
        title_cell = row.find("td", {"colspan": "2"}) or row.find("a", title=True)
        if title_cell and "1080p" not in title_cell.get_text():
            continue
        for link in row.find_all("a", href=True):
            if link["href"].startswith("magnet:"):
                return link["href"]
    
    # Fallback to any result
    for row in soup.select("tr.success, tr.default"):
        for link in row.find_all("a", href=True):
            if link["href"].startswith("magnet:"):
                return link["href"]
    
    return None


# ─────────────────────────────────────────────────────────────────────────────
# DOWNLOAD
# ─────────────────────────────────────────────────────────────────────────────

def download_magnet(magnet: str) -> List[str]:
    """Download a magnet link and return list of new video files."""
    before = set(glob.glob("**/*.mkv", recursive=True))
    before |= set(glob.glob("**/*.mp4", recursive=True))
    
    print(f"  Downloading: {magnet[:90]}...")
    
    try:
        subprocess.run([
            "aria2c", "--seed-time=0",
            "--max-connection-per-server=4", "--split=4",
            "--file-allocation=none", "--bt-stop-timeout=300",
            magnet,
        ], check=True, timeout=7200)
    except subprocess.TimeoutExpired:
        print("  aria2c timeout — checking partial files", file=sys.stderr)
    except subprocess.CalledProcessError as e:
        print(f"  aria2c error: {e}", file=sys.stderr)
    
    after = set(glob.glob("**/*.mkv", recursive=True))
    after |= set(glob.glob("**/*.mp4", recursive=True))
    
    new = sorted(after - before, key=os.path.getmtime)
    print(f"  New video files: {new or 'none'}")
    return new


# ─────────────────────────────────────────────────────────────────────────────
# FFMPEG HELPERS
# ─────────────────────────────────────────────────────────────────────────────

def _esc(path: str) -> str:
    """Escape path for ffmpeg filter."""
    p = path.replace("\\", "\\\\").replace("'", "\\'")
    return p.replace(":", "\\:").replace("[", "\\[").replace("]", "\\]")


def _remux_ok(path: str) -> bool:
    """Check if file exists and is at least 10 MB."""
    return os.path.exists(path) and os.path.getsize(path) > 10 * 1024 * 1024


def remux_to_mp4(input_file: str, label: str) -> Optional[str]:
    """Remux .mkv -> .mp4 for SS upload."""
    output = f"conan_{label}_ss.mp4"
    
    if os.path.exists(output):
        os.remove(output)
    
    print(f"  Remuxing MKV -> MP4 for SS -> {output}")
    
    attempts = [
        ("video+audio stream copy", ["-c:v", "copy", "-c:a", "copy"]),
        ("video copy + audio re-encode AAC", ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k"]),
        ("full re-encode H.264 + AAC", ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-c:a", "aac", "-b:a", "192k"]),
    ]
    
    for desc, codec_flags in attempts:
        if os.path.exists(output):
            os.remove(output)
        
        cmd = [
            "ffmpeg", "-y", "-i", input_file,
            *codec_flags,
            "-sn",
            "-movflags", "+faststart",
            output,
        ]
        
        print(f"  Remux attempt ({desc})...")
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=7200)
        
        if result.returncode == 0 and _remux_ok(output):
            size_mb = os.path.getsize(output) // (1024 * 1024)
            print(f"  Remux OK ({size_mb} MB): {output}")
            return output
        
        print(f"  Remux failed [{desc}] rc={result.returncode}", file=sys.stderr)
    
    print(f"  All remux attempts failed for {input_file}", file=sys.stderr)
    return None


def hardsub(input_file: str, label: str) -> Optional[str]:
    """Burn subtitles into video."""
    output = f"conan_{label}_hs.mp4"
    print(f"  Hard-subbing -> {output}")
    
    for vf in [f"subtitles='{_esc(input_file)}'", f"subtitles={_esc(input_file)}"]:
        cmd = [
            "ffmpeg", "-y", "-i", input_file,
            "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-c:a", "aac", "-b:a", "192k",
            output,
        ]
        try:
            subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=7200)
            print(f"  Hard-sub complete: {output}")
            return output
        except subprocess.CalledProcessError as e:
            print(f"  ffmpeg attempt failed:\n{e.stderr[-600:]}", file=sys.stderr)
    
    print(f"  Hard-sub FAILED for {label}", file=sys.stderr)
    return None


# ─────────────────────────────────────────────────────────────────────────────
# UPDATE.PY INTEGRATION
# ─────────────────────────────────────────────────────────────────────────────

# Import patch functions from update.py
from update import patch_hs, patch_ss, patch_movie_hs, patch_movie_ss, read_html, write_html


# ─────────────────────────────────────────────────────────────────────────────
# BULK SYNC (Fixed)
# ─────────────────────────────────────────────────────────────────────────────

TITLE_RE = re.compile(
    r"Detective Conan\s*(Movie)?\s*[-\u2013]\s*(\d+)\s+(HS|SS|DUB)",
    re.IGNORECASE,
)


def fetch_all_dood_files() -> List[dict]:
    """Fetch all files from DoodStream API."""
    files = []
    page = 1
    
    while True:
        try:
            resp = requests.get(
                "https://doodapi.co/api/file/list",
                params={"key": DOODSTREAM_API_KEY, "page": page, "per_page": 200},
                timeout=30,
            ).json()
        except Exception as e:
            print(f"  DoodStream API error (page {page}): {e}", file=sys.stderr)
            break
        
        if resp.get("status") != 200:
            break
        
        results = resp.get("result", {}).get("results", [])
        if not results:
            break
        
        files.extend(results)
        if page >= resp.get("result", {}).get("pages", 1):
            break
        page += 1
    
    return files


def bulk_sync() -> None:
    """Sync all files from DoodStream to index.html."""
    print("Fetching all DoodStream files...")
    files = fetch_all_dood_files()
    print(f"  Found {len(files)} total files")
    
    html = read_html()
    patched = 0
    
    for f in files:
        title = f.get("title", "")
        m = TITLE_RE.search(title)
        if not m:
            continue
        
        is_movie = bool(m.group(1))
        num = int(m.group(2))
        kind = m.group(3).upper()
        url = f.get("download_url") or f.get("embed_url") or ""
        
        if not url:
            continue
        
        if is_movie:
            if kind == "HS":
                html = patch_movie_hs(html, num, url)
            elif kind in ("SS", "DUB"):
                html = patch_movie_ss(html, num, url)
        else:
            if kind == "HS":
                html = patch_hs(html, num, url)
            elif kind in ("SS", "DUB"):
                html = patch_ss(html, num, url)
        
        patched += 1
    
    if patched:
        write_html(html)
        print(f"  Bulk sync complete — {patched} entries updated")
    else:
        print("  No matching files found")


# ─────────────────────────────────────────────────────────────────────────────
# PER-FILE PROCESSING (with multi-service upload)
# ─────────────────────────────────────────────────────────────────────────────

def process_file(mkv_file: str) -> Tuple[Optional[int], bool, Dict[str, str], Dict[str, str]]:
    """
    Process one video file:
    1. Detect number/type from filename
    2. Remux for softsub (SS)
    3. Hardsub for hardsub (HS)
    4. Upload BOTH to ALL services
    5. Cleanup temp files
    
    Returns (number, is_movie, hs_urls, ss_urls) where urls are dicts of service->url
    """
    num, is_movie = parse_file_info(mkv_file)
    
    if num is None:
        num = get_auto_episode()
        is_movie = MOVIE_MODE
        print(f"  Could not parse from filename — using calculated: EP {num}")
    else:
        kind = "Movie" if is_movie else "Episode"
        print(f"  Auto-detected: {kind} {num} ({os.path.basename(mkv_file)})")
    
    label = f"m{num}" if is_movie else str(num)
    
    hs_urls: Dict[str, str] = {}
    ss_urls: Dict[str, str] = {}
    
    ss_file = None
    hs_file = None
    
    try:
        # ── SS: remux mkv→mp4 then upload to all services ─────────────────────
        print(f"\n  === Processing Soft-Sub ===")
        ss_file = remux_to_mp4(mkv_file, label)
        if ss_file:
            if is_movie:
                title = MOVIE_SS_TITLE_TPL.format(num=num)
            else:
                title = SS_TITLE_TPL.format(ep=num)
            
            result = upload_video(ss_file, title, services=UPLOAD_SERVICES)
            ss_urls = result.get_successful_urls()
            print(f"  SS uploaded to {len(ss_urls)} services")
        
        # ── HS: burn subs then upload to all services ─────────────────────────
        print(f"\n  === Processing Hard-Sub ===")
        hs_file = hardsub(mkv_file, label)
        if hs_file:
            if is_movie:
                title = MOVIE_HS_TITLE_TPL.format(num=num)
            else:
                title = HS_TITLE_TPL.format(ep=num)
            
            result = upload_video(hs_file, title, services=UPLOAD_SERVICES)
            hs_urls = result.get_successful_urls()
            print(f"  HS uploaded to {len(hs_urls)} services")
    
    finally:
        # Cleanup temp files
        for temp_file in [ss_file, hs_file]:
            if temp_file and os.path.exists(temp_file):
                try:
                    os.remove(temp_file)
                    print(f"  Cleaned up: {temp_file}")
                except OSError:
                    pass
        
        # Cleanup source file
        try:
            os.remove(mkv_file)
            print(f"  Removed source: {mkv_file}")
        except OSError:
            pass
    
    return num, is_movie, hs_urls, ss_urls


# ─────────────────────────────────────────────────────────────────────────────
# BATCH HTML PATCH + GIT PUSH
# ─────────────────────────────────────────────────────────────────────────────

def patch_html_batch(results: List[Tuple[int, bool, Dict[str, str], Dict[str, str]]]) -> bool:
    """Patch HTML with URLs from all uploads, using primary service URLs."""
    if not any(hs or ss for _, _, hs, ss in results):
        print("\nNo URLs obtained — index.html unchanged.")
        return False
    
    html = read_html()
    
    for num, is_movie, hs_urls, ss_urls in results:
        # Get primary URL (DoodStream preferred for backwards compatibility)
        primary_hs = hs_urls.get("doodstream") or next(iter(hs_urls.values()), None) if hs_urls else None
        primary_ss = ss_urls.get("doodstream") or next(iter(ss_urls.values()), None) if ss_urls else None
        
        if is_movie:
            if primary_hs:
                html = patch_movie_hs(html, num, primary_hs)
            if primary_ss:
                html = patch_movie_ss(html, num, primary_ss)
        else:
            if primary_hs:
                html = patch_hs(html, num, primary_hs)
            if primary_ss:
                html = patch_ss(html, num, primary_ss)
    
    write_html(html)
    return True


def git_commit_push(results: List[Tuple[int, bool, Dict[str, str], Dict[str, str]]]) -> None:
    """Commit and push changes to git."""
    ep_parts = [str(n) for n, m, hs, ss in results if not m and (hs or ss)]
    mov_parts = [f"M{n}" for n, m, hs, ss in results if m and (hs or ss)]
    label = ", ".join(sorted(ep_parts) + mov_parts) or "unknown"
    
    try:
        subprocess.run(["git", "config", "user.email", "github-actions@github.com"], check=True)
        subprocess.run(["git", "config", "user.name", "GitHub Actions"], check=True)
        subprocess.run(["git", "add", HTML_FILE], check=True)
        subprocess.run(["git", "commit", "-m", f"chore: add links for {label}"], check=True)
        subprocess.run(["git", "pull", "--rebase"], check=False)
        subprocess.run(["git", "push"], check=True)
        print(f"\n  Git pushed: {label}")
    except subprocess.CalledProcessError as e:
        print(f"  Git error: {e}", file=sys.stderr)


# ─────────────────────────────────────────────────────────────────────────────
# MAGNET LIST PARSER
# ─────────────────────────────────────────────────────────────────────────────

def parse_magnet_list(raw: str) -> List[str]:
    """Parse magnet links from string."""
    sep = "\n" if "\n" in raw else ","
    return [m.strip() for m in raw.split(sep) if m.strip().startswith("magnet:")]


# ─────────────────────────────────────────────────────────────────────────────
# SEQUENTIAL PROCESSING (Fixed bulk search)
# ─────────────────────────────────────────────────────────────────────────────

def process_torrents_sequentially(magnets: List[str]) -> List[Tuple[int, bool, Dict[str, str], Dict[str, str]]]:
    """
    Process torrents one at a time:
    For each torrent:
      1. Download
      2. Process file(s) - remux + hardsub
      3. Upload to ALL services
      4. Cleanup all temp files
      5. Move to next torrent
    """
    results = []
    
    for i, magnet in enumerate(magnets, 1):
        print(f"\n{'='*70}")
        print(f"  TORRENT [{i}/{len(magnets)}]")
        print(f"{'='*70}")
        
        # Download
        new_files = download_magnet(magnet)
        
        if not new_files:
            print("  No video files found — skipping", file=sys.stderr)
            continue
        
        # Process each file
        for video_file in new_files:
            print(f"\n  Processing: {os.path.basename(video_file)}")
            
            try:
                result = process_file(video_file)
                results.append(result)
            except Exception as e:
                print(f"  FATAL ERROR processing {video_file}: {e}", file=sys.stderr)
                # Cleanup on error
                if os.path.exists(video_file):
                    try:
                        os.remove(video_file)
                    except OSError:
                        pass
    
    return results


# ─────────────────────────────────────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────────────────────────────────────

def main() -> None:
    all_results = []
    
    # ── Bulk sync mode (just sync existing DoodStream files) ─────────────────
    if "--bulk-sync" in sys.argv:
        bulk_sync()
        return
    
    # ── Magnet links mode (sequential processing) ────────────────────────────
    if MAGNET_LINKS:
        magnets = parse_magnet_list(MAGNET_LINKS)
        print(f"\n{'='*70}")
        print(f"  BATCH MODE: {len(magnets)} magnet(s)")
        print(f"  Services: {', '.join(UPLOAD_SERVICES)}")
        print(f"  Movie mode: {MOVIE_MODE}")
        print(f"{'='*70}")
        
        all_results = process_torrents_sequentially(magnets)
    
    # ── Episode search mode ──────────────────────────────────────────────────
    else:
        episodes = parse_episode_override(EPISODE_OVERRIDE)
        
        if len(episodes) == 1 and not EPISODE_OVERRIDE.strip():
            print(f"\n  Auto mode — episode {episodes[0]} (calculated)")
        else:
            print(f"\n  Episode mode — {len(episodes)} episode(s): {episodes}")
        
        print(f"  Services: {', '.join(UPLOAD_SERVICES)}")
        print(f"  Movie mode: {MOVIE_MODE}")
        
        not_found = []
        magnets_to_process = []
        
        for ep in episodes:
            print(f"\n  Searching for episode {ep}...")
            magnet = search_nyaa(ep)
            
            if not magnet:
                print(f"  Episode {ep} not found on Nyaa — skipping", file=sys.stderr)
                not_found.append(ep)
                continue
            
            magnets_to_process.append(magnet)
        
        if not_found:
            print(f"\n  Episodes not found on Nyaa: {not_found}", file=sys.stderr)
        
        if magnets_to_process:
            all_results = process_torrents_sequentially(magnets_to_process)
        else:
            print("No files to process.")
            sys.exit(0)
    
    # ── Update HTML and push ────────────────────────────────────────────────
    if all_results:
        changed = patch_html_batch(all_results)
        if changed:
            git_commit_push(all_results)
    
    # ── Summary ─────────────────────────────────────────────────────────────
    print(f"\n{'='*70}")
    print("  RUN SUMMARY")
    print(f"{'='*70}")
    
    for num, is_movie, hs_urls, ss_urls in all_results:
        kind = "Movie" if is_movie else "EP"
        hs_status = f"✓ {len(hs_urls)} services" if hs_urls else "✗ FAILED"
        ss_status = f"✓ {len(ss_urls)} services" if ss_urls else "✗ FAILED"
        print(f"  {kind} {num:>4}  HS: {hs_status}  SS: {ss_status}")
        
        # Print URLs for each service
        if hs_urls:
            for svc, url in hs_urls.items():
                print(f"         HS [{svc}]: {url[:60]}...")
        if ss_urls:
            for svc, url in ss_urls.items():
                print(f"         SS [{svc}]: {url[:60]}...")
    
    # Check for complete failures
    failed = [n for n, _, hs, ss in all_results if not hs and not ss]
    if failed:
        print(f"\n  {len(failed)} fully failed: {failed}")
        sys.exit(1)
    else:
        print(f"\n  All {len(all_results)} processed successfully!")


if __name__ == "__main__":
    main()
