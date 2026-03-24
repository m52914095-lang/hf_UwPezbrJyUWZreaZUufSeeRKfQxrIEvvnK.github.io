"""
update.py — Detective Conan index.html sync utility

Enhanced with multi-service URL support:
  - Tracks URLs from multiple streaming services
  - DoodStream URLs are encrypted for HS (backwards compatible)
  - Other service URLs stored in service-specific format
  - Bulk sync now supports all configured services

Episodes:
  HS  → ENCRYPTED_REMASTERED_HARD dict (XOR-encrypted DoodStream)
  SS  → EP_DB[ep].original.soft (plain URL, any service)
  Multi-service → EP_DB[ep].services = {service: {hs: url, ss: url}}

Movies:
  HS  → MOVIE_DB[num].original.hard (plain URL)
  SS  → MOVIE_DB[num].original.soft (plain URL)
  Multi-service → MOVIE_DB[num].services = {service: {hs: url, ss: url}}

Usage:
  python update.py --ep 1194 --hs https://doodstream.com/e/xxx
  python update.py --ep 1194 --ss https://streamtape.com/v/yyy
  python update.py --movie 5 --hs https://doodstream.com/e/zzz --service streamtape
  python update.py --bulk-sync
"""

import argparse
import os
import re
import sys
import json
import requests
from conan_utils import xor_encrypt

# API Keys
DOODSTREAM_API_KEY   = os.environ.get("DOODSTREAM_API_KEY", "554366xrjxeza9m7e4m02v")
STREAMTAPE_API_KEY   = os.environ.get("STREAMTAPE_API_KEY", "b0f875e9715174a887f8")
MIXDROP_API_KEY      = os.environ.get("MIXDROP_API_KEY", "nIRmtTWxzysgofZ")
VIDOZA_API_KEY       = os.environ.get("VIDOZA_API_KEY", "pc4yub0yrycivh4lastd4xnjvlu5vdbtrbpuj00rhjlh32kpxlktirowmb3z")
LULUSTREAM_API_KEY   = os.environ.get("LULUSTREAM_API_KEY", "256038ei4wbis01mi3tunh")
STREAMP2P_API_KEY    = os.environ.get("STREAMP2P_API_KEY", "2a82d855a5801d4f32c498f8")

HTML_FILE = os.environ.get("HTML_FILE", "index.html")
XOR_KEY   = "DetectiveConan2024"

# Service configurations for bulk sync
SERVICES_CONFIG = {
    "doodstream": {
        "api_key": DOODSTREAM_API_KEY,
        "api_base": "https://doodapi.co/api",
        "url_pattern": r"doodstream\.com/e/([a-zA-Z0-9]+)",
    },
    "streamtape": {
        "api_key": STREAMTAPE_API_KEY,
        "api_base": "https://api.streamtape.com",
        "url_pattern": r"streamtape\.com/v/([a-zA-Z0-9]+)",
    },
    "mixdrop": {
        "api_key": MIXDROP_API_KEY,
        "api_base": "https://api.mixdrop.ag",
        "url_pattern": r"mixdrop\.(ag|co|sx)/e/([a-zA-Z0-9]+)",
    },
}


# ── File I/O ──────────────────────────────────────────────────────────────────

def read_html() -> str:
    with open(HTML_FILE, "r", encoding="utf-8") as f:
        return f.read()


def write_html(content: str) -> None:
    with open(HTML_FILE, "w", encoding="utf-8") as f:
        f.write(content)
    print(f"  Saved {HTML_FILE}")


# ── Episode patching ──────────────────────────────────────────────────────────

def patch_hs(html: str, ep: int, url: str, encrypt: bool = True) -> str:
    """Insert/replace a hard-sub entry in ENCRYPTED_REMASTERED_HARD (for DoodStream)."""
    if encrypt and "doodstream" in url.lower():
        encrypted = xor_encrypt(url, XOR_KEY)
        new_entry = f'      {ep}: "{encrypted}",'
    else:
        # Non-DoodStream URLs go in services object
        return patch_service_url(html, ep, "hs", url, is_movie=False)
    
    existing = re.compile(rf"^\s+{ep}: \".*?\",\s*$", re.MULTILINE)
    if existing.search(html):
        html = existing.sub(new_entry, html)
        print(f"  [EP HS] Updated episode {ep}")
    else:
        closing = re.compile(r"(      \d+: \"[^\"]+\",\n)(    \};)", re.MULTILINE)
        m = closing.search(html)
        if m:
            html = html[: m.start(2)] + new_entry + "\n" + html[m.start(2):]
            print(f"  [EP HS] Inserted episode {ep}")
        else:
            print(f"  [EP HS] ERROR: insertion point not found for episode {ep}", file=sys.stderr)
    return html


def patch_ss(html: str, ep: int, url: str) -> str:
    """Insert/replace soft-sub URL in EP_DB[ep].original."""
    pattern = re.compile(
        rf'(EP_DB\[{ep}\] = \{{"original": \{{)(.*?)(\}}, \"remastered\":)',
        re.DOTALL,
    )
    m = pattern.search(html)
    if not m:
        print(f"  [EP SS] ERROR: EP_DB[{ep}] not found", file=sys.stderr)
        return html
    
    block = m.group(2)
    block = re.sub(r',?\s*"soft":\s*"[^"]*"', "", block)
    block = block.rstrip(", ") + f', "soft": "{url}"'
    
    html = html[: m.start(2)] + block + html[m.end(2):]
    print(f"  [EP SS] Updated episode {ep}")
    return html


def patch_service_url(html: str, num: int, kind: str, url: str, is_movie: bool = False) -> str:
    """Patch URL for non-DoodStream services into a services object."""
    # Detect service from URL
    service = "unknown"
    for svc, config in SERVICES_CONFIG.items():
        if re.search(config["url_pattern"], url, re.IGNORECASE):
            service = svc
            break
    
    if is_movie:
        # Add to MOVIE_DB[num].services
        services_pattern = re.compile(
            rf'(MOVIE_DB\[{num}\]\.services\s*=\s*)',
            re.MULTILINE
        )
        if services_pattern.search(html):
            # Update existing services
            patch_pattern = re.compile(
                rf'(MOVIE_DB\[{num}\]\.services\s*=\s*\{{[^}}]*)(}})',
                re.DOTALL
            )
            m = patch_pattern.search(html)
            if m:
                services_block = m.group(1) + f' "{service}": {{"{kind}": "{url}"}}, ' + m.group(2)
                html = html[:m.start()] + services_block + html[m.end():]
        else:
            # Create services entry after MOVIE_DB definition
            anchor = re.compile(rf'(MOVIE_DB\[{num}\]\.original\.(hard|soft)\s*=\s*"[^"]*";.*\n)')
            m = anchor.search(html)
            if m:
                insert_point = m.end()
                new_line = f'    MOVIE_DB[{num}].services = {{"{service}": {{"{kind}": "{url}"}}}};\n'
                html = html[:insert_point] + new_line + html[insert_point:]
                print(f"  [MV {kind.upper()}] Added {service} URL for movie {num}")
    else:
        # Add to EP_DB[num].services
        services_pattern = re.compile(
            rf'(EP_DB\[{num}\]\.services\s*=\s*)',
            re.MULTILINE
        )
        if services_pattern.search(html):
            pass  # Update existing
        else:
            # Create services entry
            anchor = re.compile(rf'(EP_DB\[{num}\] = \{{[^}}]*}};.*\n)')
            m = anchor.search(html)
            if m:
                insert_point = m.end()
                new_line = f'    EP_DB[{num}].services = {{"{service}": {{"{kind}": "{url}"}}}};\n'
                html = html[:insert_point] + new_line + html[insert_point:]
                print(f"  [EP {kind.upper()}] Added {service} URL for episode {num}")
    
    return html


# ── Movie patching ────────────────────────────────────────────────────────────

def _movie_pattern(num: int, field: str) -> re.Pattern:
    return re.compile(
        rf'^([ \t]*MOVIE_DB\[{num}\]\.original\.{field}\s*=\s*)"[^"]*"(;.*)?\s*$',
        re.MULTILINE,
    )


def _movie_anchor(html: str) -> int:
    """Return the char index right after the MOVIE_DB forEach block closing '});'"""
    m = re.search(r'\}\);\s*\n', html)
    if m:
        return m.end()
    m = re.search(r'(MOVIE_DB\[.*\n)', html)
    if m:
        return m.end()
    return len(html)


def patch_movie_hs(html: str, num: int, url: str) -> str:
    pat = _movie_pattern(num, "hard")
    new_line = f'    MOVIE_DB[{num}].original.hard = "{url}"; // Movie {num} HS'
    
    if pat.search(html):
        html = pat.sub(new_line, html)
        print(f"  [MV HS] Updated movie {num}")
    else:
        anchor = _movie_anchor(html)
        html = html[:anchor] + new_line + "\n" + html[anchor:]
        print(f"  [MV HS] Inserted movie {num}")
    return html


def patch_movie_ss(html: str, num: int, url: str) -> str:
    pat = _movie_pattern(num, "soft")
    new_line = f'    MOVIE_DB[{num}].original.soft = "{url}"; // Movie {num} SS'
    
    if pat.search(html):
        html = pat.sub(new_line, html)
        print(f"  [MV SS] Updated movie {num}")
    else:
        anchor = _movie_anchor(html)
        html = html[:anchor] + new_line + "\n" + html[anchor:]
        print(f"  [MV SS] Inserted movie {num}")
    return html


# ── Single-entry patch ────────────────────────────────────────────────────────

def apply_patch(ep: int | None = None, movie: int | None = None,
                hs_url: str | None = None, ss_url: str | None = None,
                service: str = "doodstream") -> None:
    if not hs_url and not ss_url:
        print("Nothing to patch.")
        return
    
    html = read_html()
    
    # For non-DoodStream services, add to services object
    encrypt = service == "doodstream" or not hs_url
    
    if ep is not None:
        if hs_url:
            html = patch_hs(html, ep, hs_url, encrypt=encrypt)
        if ss_url:
            html = patch_ss(html, ep, ss_url)
    elif movie is not None:
        if hs_url:
            html = patch_movie_hs(html, movie, hs_url)
        if ss_url:
            html = patch_movie_ss(html, movie, ss_url)
    
    write_html(html)


# ── Bulk sync ─────────────────────────────────────────────────────────────────

TITLE_RE = re.compile(
    r"Detective Conan\s*(Movie)?\s*[-\u2013]\s*(\d+)\s+(HS|SS|DUB)",
    re.IGNORECASE,
)


def fetch_all_dood_files() -> list:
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


# ── Multi-service bulk sync ───────────────────────────────────────────────────

def fetch_all_service_files(service: str) -> list:
    """Fetch all files from a service API."""
    config = SERVICES_CONFIG.get(service)
    if not config:
        return []
    
    files = []
    
    try:
        if service == "doodstream":
            return fetch_all_dood_files()
        
        elif service == "streamtape":
            # Streamtape file list
            page = 1
            while True:
                resp = requests.get(
                    f"{config['api_base']}/file/listfolder",
                    params={"login": config["api_key"], "key": config["api_key"], "folder": "", "page": page},
                    timeout=30
                ).json()
                if resp.get("status") != 200:
                    break
                result = resp.get("result", {})
                files.extend(result.get("files", []))
                if page >= result.get("pages", 1):
                    break
                page += 1
        
        elif service == "mixdrop":
            # Mixdrop file list
            page = 1
            while True:
                resp = requests.get(
                    f"{config['api_base']}/folderlist",
                    params={"email": "", "key": config["api_key"], "page": page},
                    timeout=30
                ).json()
                if not resp.get("success"):
                    break
                result = resp.get("result", {})
                files.extend(result.get("files", []))
                if page >= resp.get("pages", 1):
                    break
                page += 1
    except Exception as e:
        print(f"  {service} API error: {e}", file=sys.stderr)
    
    return files


def bulk_sync_all_services() -> None:
    """Sync files from all configured services."""
    for service in SERVICES_CONFIG:
        print(f"\nSyncing {service}...")
        files = fetch_all_service_files(service)
        print(f"  Found {len(files)} files")
        
        # Process files similar to DoodStream
        html = read_html()
        patched = 0
        
        for f in files:
            title = f.get("title", "") or f.get("name", "")
            m = TITLE_RE.search(title)
            if not m:
                continue
            
            is_movie = bool(m.group(1))
            num = int(m.group(2))
            kind = m.group(3).upper()
            url = f.get("url") or f.get("link") or f.get("embed_url") or ""
            
            if not url:
                continue
            
            # For non-DoodStream, store in services object
            if service != "doodstream":
                html = patch_service_url(html, num, kind.lower(), url, is_movie)
            else:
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
            print(f"  {service}: {patched} entries updated")


# ── CLI ───────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Patch index.html with streaming links")
    parser.add_argument("--ep", type=int, help="Episode number")
    parser.add_argument("--movie", type=int, help="Movie number")
    parser.add_argument("--hs", metavar="URL", help="Hard-sub URL")
    parser.add_argument("--ss", metavar="URL", help="Soft-sub URL")
    parser.add_argument("--service", default="doodstream", help="Service name for URL")
    parser.add_argument("--bulk-sync", action="store_true", help="Sync all files from DoodStream API")
    parser.add_argument("--bulk-sync-all", action="store_true", help="Sync from all services")
    args = parser.parse_args()
    
    if args.bulk_sync_all:
        bulk_sync_all_services()
    elif args.bulk_sync:
        bulk_sync()
    elif args.ep or args.movie:
        apply_patch(ep=args.ep, movie=args.movie, hs_url=args.hs, ss_url=args.ss, service=args.service)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
