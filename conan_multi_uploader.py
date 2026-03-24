"""
conan_multi_uploader.py — Multi-service video uploader for Detective Conan automation

Supports uploading to 6 streaming services:
  1. DoodStream   - https://doodapi.co/api/
  2. Streamtape   - https://api.streamtape.com/
  3. Mixdrop      - https://ul.mixdrop.ag/api
  4. Vidoza       - https://api.vidoza.net/
  5. LuluStream   - https://api.lulustream.com/
  6. Streamp2p    - https://api.streamp2p.com/

Features:
  - Parallel uploads to all services
  - Automatic retry with exponential backoff
  - File splitting for files > 50GB
  - Progress tracking
  - Error isolation per service
"""

import os
import time
import requests
from typing import Optional, Dict, List, Tuple
from dataclasses import dataclass
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading

# ─────────────────────────────────────────────────────────────────────────────
# API KEYS - CONFIGURED DIRECTLY IN CODE
# ─────────────────────────────────────────────────────────────────────────────

DOODSTREAM_API_KEY   = "554366xrjxeza9m7e4m02v"
STREAMTAPE_API_KEY   = "b0f875e9715174a887f8"
STREAMTAPE_API_LOGIN = "b0f875e9715174a887f8"
MIXDROP_API_KEY      = "nIRmtTWxzysgofZ"
MIXDROP_API_EMAIL    = ""
VIDOZA_API_KEY       = "pc4yub0yrycivh4lastd4xnjvlu5vdbtrbpuj00rhjlh32kpxlktirowmb3z"
LULUSTREAM_API_KEY   = "256038ei4wbis01mi3tunh"
STREAMP2P_API_KEY    = "2a82d855a5801d4f32c498f8"

# ─────────────────────────────────────────────────────────────────────────────
# CONFIGURATION
# ─────────────────────────────────────────────────────────────────────────────

UPLOAD_RETRIES      = 3
RETRY_DELAY         = 10
MAX_FILE_SIZE_GB    = 50
UPLOAD_TIMEOUT      = 7200

# ─────────────────────────────────────────────────────────────────────────────
# DATA CLASSES
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class UploadResult:
    service: str
    success: bool
    url: Optional[str] = None
    embed_url: Optional[str] = None
    file_code: Optional[str] = None
    error: Optional[str] = None

@dataclass
class MultiUploadResult:
    filename: str
    title: str
    results: Dict[str, UploadResult]
    
    def get_successful_urls(self) -> Dict[str, str]:
        return {
            service: result.embed_url or result.url
            for service, result in self.results.items()
            if result.success and (result.embed_url or result.url)
        }
    
    def has_any_success(self) -> bool:
        return any(r.success for r in self.results.values())


# ─────────────────────────────────────────────────────────────────────────────
# BASE UPLOADER
# ─────────────────────────────────────────────────────────────────────────────

class BaseUploader:
    def __init__(self, name: str):
        self.name = name
    
    def get_upload_server(self) -> Optional[str]:
        raise NotImplementedError
    
    def upload(self, file_path: str, title: str, folder_id: str = "") -> UploadResult:
        raise NotImplementedError
    
    def _upload_with_retry(self, upload_func, file_path: str, title: str, 
                          folder_id: str = "") -> UploadResult:
        size_mb = os.path.getsize(file_path) // (1024 * 1024)
        print(f"  [{self.name}] Uploading '{title}' ({size_mb} MB)...")
        
        for attempt in range(1, UPLOAD_RETRIES + 1):
            try:
                result = upload_func(file_path, title, folder_id)
                if result.success:
                    return result
                print(f"  [{self.name}] Attempt {attempt} failed: {result.error}")
            except Exception as e:
                print(f"  [{self.name}] Attempt {attempt} exception: {e}")
            
            if attempt < UPLOAD_RETRIES:
                delay = RETRY_DELAY * attempt
                print(f"  [{self.name}] Retrying in {delay}s...")
                time.sleep(delay)
        
        return UploadResult(self.name, False, error=f"All {UPLOAD_RETRIES} attempts failed")


# ─────────────────────────────────────────────────────────────────────────────
# DOODSTREAM
# ─────────────────────────────────────────────────────────────────────────────

class DoodStreamUploader(BaseUploader):
    API_BASE = "https://doodapi.co/api"
    
    def __init__(self):
        super().__init__("DoodStream")
        self.api_key = DOODSTREAM_API_KEY
    
    def get_upload_server(self) -> Optional[str]:
        try:
            resp = requests.get(
                f"{self.API_BASE}/upload/server",
                params={"key": self.api_key},
                timeout=30
            ).json()
            if resp.get("status") == 200:
                return resp["result"]
        except Exception as e:
            print(f"  [{self.name}] Error getting upload server: {e}")
        return None
    
    def rename_file(self, file_code: str, title: str) -> bool:
        try:
            resp = requests.get(
                f"{self.API_BASE}/file/rename",
                params={"key": self.api_key, "file_code": file_code, "title": title},
                timeout=15
            ).json()
            return resp.get("status") == 200
        except Exception:
            return False
    
    def upload(self, file_path: str, title: str, folder_id: str = "") -> UploadResult:
        def do_upload(fp, t, fid):
            server = self.get_upload_server()
            if not server:
                return UploadResult(self.name, False, error="No upload server")
            
            try:
                with open(fp, "rb") as f:
                    data = {"api_key": self.api_key}
                    if fid:
                        data["fld_id"] = fid
                    resp = requests.post(
                        server,
                        files={"file": (os.path.basename(fp), f, "video/mp4")},
                        data=data,
                        timeout=UPLOAD_TIMEOUT
                    ).json()
                
                if resp.get("status") == 200:
                    result = resp["result"][0]
                    file_code = result.get("file_code") or result.get("filecode")
                    url = result.get("download_url") or result.get("embed_url")
                    
                    if file_code:
                        self.rename_file(file_code, t)
                    
                    return UploadResult(
                        self.name, True,
                        url=url,
                        embed_url=f"https://doodstream.com/e/{file_code}" if file_code else url,
                        file_code=file_code
                    )
                else:
                    return UploadResult(self.name, False, error=str(resp))
            except Exception as e:
                return UploadResult(self.name, False, error=str(e))
        
        return self._upload_with_retry(do_upload, file_path, title, folder_id)


# ─────────────────────────────────────────────────────────────────────────────
# STREAMTAPE
# ─────────────────────────────────────────────────────────────────────────────

class StreamtapeUploader(BaseUploader):
    API_BASE = "https://api.streamtape.com"
    
    def __init__(self):
        super().__init__("Streamtape")
        self.login = STREAMTAPE_API_LOGIN
        self.key = STREAMTAPE_API_KEY
    
    def get_upload_server(self) -> Optional[str]:
        try:
            resp = requests.get(
                f"{self.API_BASE}/file/ul",
                params={"login": self.login, "key": self.key},
                timeout=30
            ).json()
            if resp.get("status") == 200:
                return resp["result"]["url"]
        except Exception as e:
            print(f"  [{self.name}] Error getting upload server: {e}")
        return None
    
    def upload(self, file_path: str, title: str, folder_id: str = "") -> UploadResult:
        def do_upload(fp, t, fid):
            server = self.get_upload_server()
            if not server:
                return UploadResult(self.name, False, error="No upload server")
            
            try:
                with open(fp, "rb") as f:
                    files = {"file": (os.path.basename(fp), f, "video/mp4")}
                    resp = requests.post(server, files=files, timeout=UPLOAD_TIMEOUT).json()
                
                if resp.get("status") == 200:
                    result = resp.get("result", {})
                    url = result.get("url") or result.get("link")
                    file_id = result.get("linkid") or result.get("id")
                    
                    if file_id:
                        try:
                            requests.get(
                                f"{self.API_BASE}/file/rename",
                                params={"login": self.login, "key": self.key, "file": file_id, "name": t},
                                timeout=15
                            )
                        except Exception:
                            pass
                    
                    return UploadResult(
                        self.name, True,
                        url=url,
                        embed_url=f"https://streamtape.com/v/{file_id}" if file_id else url,
                        file_code=file_id
                    )
                else:
                    return UploadResult(self.name, False, error=str(resp))
            except Exception as e:
                return UploadResult(self.name, False, error=str(e))
        
        return self._upload_with_retry(do_upload, file_path, title, folder_id)


# ─────────────────────────────────────────────────────────────────────────────
# MIXDROP
# ─────────────────────────────────────────────────────────────────────────────

class MixdropUploader(BaseUploader):
    UPLOAD_URL = "https://ul.mixdrop.ag/api"
    API_BASE = "https://api.mixdrop.ag"
    
    def __init__(self):
        super().__init__("Mixdrop")
        self.email = MIXDROP_API_EMAIL or os.environ.get("MIXDROP_API_EMAIL", "")
        self.key = MIXDROP_API_KEY
    
    def upload(self, file_path: str, title: str, folder_id: str = "") -> UploadResult:
        def do_upload(fp, t, fid):
            try:
                with open(fp, "rb") as f:
                    data = {"email": self.email, "key": self.key}
                    if fid:
                        data["folder"] = fid
                    files = {"file": (os.path.basename(fp), f, "video/mp4")}
                    resp = requests.post(self.UPLOAD_URL, data=data, files=files, timeout=UPLOAD_TIMEOUT).json()
                
                if resp.get("success"):
                    result = resp.get("result", {})
                    file_ref = result.get("fileref")
                    url = result.get("url")
                    embed_url = result.get("embedurl")
                    
                    if file_ref:
                        try:
                            requests.get(
                                f"{self.API_BASE}/filerename",
                                params={"email": self.email, "key": self.key, "ref": file_ref, "title": t},
                                timeout=15
                            )
                        except Exception:
                            pass
                    
                    return UploadResult(self.name, True, url=url, embed_url=embed_url, file_code=file_ref)
                else:
                    return UploadResult(self.name, False, error=str(resp))
            except Exception as e:
                return UploadResult(self.name, False, error=str(e))
        
        return self._upload_with_retry(do_upload, file_path, title, folder_id)


# ─────────────────────────────────────────────────────────────────────────────
# VIDOZA
# ─────────────────────────────────────────────────────────────────────────────

class VidozaUploader(BaseUploader):
    API_BASE = "https://api.vidoza.net"
    
    def __init__(self):
        super().__init__("Vidoza")
        self.api_key = VIDOZA_API_KEY
    
    def get_upload_server(self) -> Optional[str]:
        try:
            resp = requests.get(
                f"{self.API_BASE}/upload/server",
                params={"token": self.api_key},
                timeout=30
            ).json()
            if resp.get("status") == 200 or "url" in resp:
                return resp.get("url") or resp.get("result", {}).get("url")
        except Exception as e:
            print(f"  [{self.name}] Error getting upload server: {e}")
        return None
    
    def upload(self, file_path: str, title: str, folder_id: str = "") -> UploadResult:
        def do_upload(fp, t, fid):
            server = self.get_upload_server() or f"{self.API_BASE}/upload"
            
            try:
                with open(fp, "rb") as f:
                    files = {"file": (os.path.basename(fp), f, "video/mp4")}
                    data = {"api_token": self.api_key}
                    if fid:
                        data["folder_id"] = fid
                    resp = requests.post(server, files=files, data=data, timeout=UPLOAD_TIMEOUT).json()
                
                if resp.get("status") == 200 or resp.get("success"):
                    result = resp.get("result", resp)
                    file_code = result.get("file_code") or result.get("code")
                    url = result.get("url") or result.get("download_url")
                    embed_url = result.get("embed_url") or f"https://vidoza.net/{file_code}"
                    
                    return UploadResult(self.name, True, url=url, embed_url=embed_url, file_code=file_code)
                else:
                    return UploadResult(self.name, False, error=str(resp))
            except Exception as e:
                return UploadResult(self.name, False, error=str(e))
        
        return self._upload_with_retry(do_upload, file_path, title, folder_id)


# ─────────────────────────────────────────────────────────────────────────────
# LULUSTREAM
# ─────────────────────────────────────────────────────────────────────────────

class LuluStreamUploader(BaseUploader):
    API_BASE = "https://api.lulustream.com"
    
    def __init__(self):
        super().__init__("LuluStream")
        self.api_key = LULUSTREAM_API_KEY
    
    def get_upload_server(self) -> Optional[str]:
        try:
            resp = requests.get(
                f"{self.API_BASE}/upload/server",
                params={"key": self.api_key},
                timeout=30
            ).json()
            if resp.get("status") == 200:
                return resp["result"]
        except Exception as e:
            print(f"  [{self.name}] Error getting upload server: {e}")
        return None
    
    def upload(self, file_path: str, title: str, folder_id: str = "") -> UploadResult:
        def do_upload(fp, t, fid):
            server = self.get_upload_server()
            if not server:
                return UploadResult(self.name, False, error="No upload server")
            
            try:
                with open(fp, "rb") as f:
                    data = {"api_key": self.api_key}
                    if fid:
                        data["fld_id"] = fid
                    files = {"file": (os.path.basename(fp), f, "video/mp4")}
                    resp = requests.post(server, files=files, data=data, timeout=UPLOAD_TIMEOUT).json()
                
                if resp.get("status") == 200:
                    result = resp["result"][0] if isinstance(resp["result"], list) else resp["result"]
                    file_code = result.get("file_code") or result.get("code")
                    url = result.get("download_url") or result.get("url")
                    
                    if file_code:
                        try:
                            requests.get(
                                f"{self.API_BASE}/file/rename",
                                params={"key": self.api_key, "file_code": file_code, "title": t},
                                timeout=15
                            )
                        except Exception:
                            pass
                    
                    return UploadResult(
                        self.name, True,
                        url=url,
                        embed_url=f"https://lulustream.com/e/{file_code}" if file_code else url,
                        file_code=file_code
                    )
                else:
                    return UploadResult(self.name, False, error=str(resp))
            except Exception as e:
                return UploadResult(self.name, False, error=str(e))
        
        return self._upload_with_retry(do_upload, file_path, title, folder_id)


# ─────────────────────────────────────────────────────────────────────────────
# STREAMP2P
# ─────────────────────────────────────────────────────────────────────────────

class Streamp2pUploader(BaseUploader):
    API_BASE = "https://api.streamp2p.com"
    
    def __init__(self):
        super().__init__("Streamp2p")
        self.api_key = STREAMP2P_API_KEY
    
    def get_upload_server(self) -> Optional[str]:
        try:
            resp = requests.get(
                f"{self.API_BASE}/upload/server",
                params={"api_key": self.api_key},
                timeout=30
            ).json()
            if resp.get("status") == 200:
                return resp["result"]
        except Exception as e:
            print(f"  [{self.name}] Error getting upload server: {e}")
        return None
    
    def upload(self, file_path: str, title: str, folder_id: str = "") -> UploadResult:
        def do_upload(fp, t, fid):
            server = self.get_upload_server() or f"{self.API_BASE}/upload"
            
            try:
                with open(fp, "rb") as f:
                    data = {"api_key": self.api_key, "title": t}
                    if fid:
                        data["folder_id"] = fid
                    files = {"file": (os.path.basename(fp), f, "video/mp4")}
                    resp = requests.post(server, files=files, data=data, timeout=UPLOAD_TIMEOUT).json()
                
                if resp.get("status") == 200 or resp.get("success"):
                    result = resp.get("result", {})
                    if isinstance(result, list) and result:
                        result = result[0]
                    file_code = result.get("file_code") or result.get("code") or result.get("id")
                    url = result.get("url") or result.get("download_url")
                    embed_url = result.get("embed_url") or result.get("embedUrl")
                    
                    return UploadResult(
                        self.name, True,
                        url=url,
                        embed_url=embed_url or (f"https://streamp2p.com/e/{file_code}" if file_code else url),
                        file_code=file_code
                    )
                else:
                    return UploadResult(self.name, False, error=str(resp))
            except Exception as e:
                return UploadResult(self.name, False, error=str(e))
        
        return self._upload_with_retry(do_upload, file_path, title, folder_id)


# ─────────────────────────────────────────────────────────────────────────────
# MULTI-UPLOADER
# ─────────────────────────────────────────────────────────────────────────────

class MultiUploader:
    def __init__(self, services: Optional[List[str]] = None):
        all_uploaders = {
            "doodstream": DoodStreamUploader(),
            "streamtape": StreamtapeUploader(),
            "mixdrop": MixdropUploader(),
            "vidoza": VidozaUploader(),
            "lulustream": LuluStreamUploader(),
            "streamp2p": Streamp2pUploader(),
        }
        
        if services:
            self.uploaders = {k: v for k, v in all_uploaders.items() if k in services}
        else:
            self.uploaders = all_uploaders
    
    def upload_to_all(self, file_path: str, title: str, 
                      folder_ids: Optional[Dict[str, str]] = None) -> MultiUploadResult:
        folder_ids = folder_ids or {}
        results = {}
        
        print(f"\n{'='*60}")
        print(f"Uploading: {title}")
        print(f"File: {file_path}")
        print(f"Services: {', '.join(self.uploaders.keys())}")
        print(f"{'='*60}")
        
        with ThreadPoolExecutor(max_workers=len(self.uploaders)) as executor:
            future_to_service = {
                executor.submit(uploader.upload, file_path, title, folder_ids.get(service, "")): service
                for service, uploader in self.uploaders.items()
            }
            
            for future in as_completed(future_to_service):
                service = future_to_service[future]
                try:
                    result = future.result()
                    results[service] = result
                    status = "OK" if result.success else "FAIL"
                    print(f"  [{status}] {service}: {result.url or result.error}")
                except Exception as e:
                    results[service] = UploadResult(service, False, error=str(e))
                    print(f"  [FAIL] {service}: Exception - {e}")
        
        return MultiUploadResult(filename=os.path.basename(file_path), title=title, results=results)


# ─────────────────────────────────────────────────────────────────────────────
# FILE SPLITTING
# ─────────────────────────────────────────────────────────────────────────────

def split_large_file(file_path: str, max_size_gb: float = MAX_FILE_SIZE_GB) -> List[str]:
    file_size_gb = os.path.getsize(file_path) / (1024 ** 3)
    
    if file_size_gb <= max_size_gb:
        return [file_path]
    
    print(f"\n  File is {file_size_gb:.2f} GB, splitting into {max_size_gb} GB parts...")
    
    num_parts = int(file_size_gb / max_size_gb) + 1
    part_size = os.path.getsize(file_path) // num_parts
    
    parts = []
    base_name = os.path.splitext(file_path)[0]
    ext = os.path.splitext(file_path)[1]
    
    try:
        with open(file_path, 'rb') as f:
            for i in range(num_parts):
                part_path = f"{base_name}_part{i+1}{ext}"
                with open(part_path, 'wb') as pf:
                    remaining = part_size
                    while remaining > 0:
                        chunk = f.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            break
                        pf.write(chunk)
                        remaining -= len(chunk)
                parts.append(part_path)
                print(f"  Created part {i+1}: {part_path}")
    except Exception as e:
        print(f"  Error splitting file: {e}")
        return [file_path]
    
    return parts


def cleanup_split_parts(parts: List[str], original: str) -> None:
    for part in parts:
        if part != original and os.path.exists(part):
            try:
                os.remove(part)
                print(f"  Cleaned up: {part}")
            except OSError:
                pass


# ─────────────────────────────────────────────────────────────────────────────
# CONVENIENCE FUNCTIONS
# ─────────────────────────────────────────────────────────────────────────────

def upload_video(file_path: str, title: str, 
                 services: Optional[List[str]] = None,
                 folder_ids: Optional[Dict[str, str]] = None,
                 auto_split: bool = True) -> MultiUploadResult:
    uploader = MultiUploader(services)
    
    if auto_split:
        files = split_large_file(file_path)
        if len(files) > 1:
            all_results = []
            for i, part in enumerate(files):
                part_title = f"{title} - Part {i+1}"
                result = uploader.upload_to_all(part, part_title, folder_ids)
                all_results.append(result)
            
            cleanup_split_parts(files, file_path)
            return all_results[0] if all_results else MultiUploadResult(
                filename=os.path.basename(file_path), title=title, results={}
            )
    
    return uploader.upload_to_all(file_path, title, folder_ids)


def get_primary_url(result: MultiUploadResult, preferred_order: List[str] = None) -> Optional[str]:
    preferred_order = preferred_order or [
        "doodstream", "streamtape", "mixdrop", "vidoza", "lulustream", "streamp2p"
    ]
    
    for service in preferred_order:
        if service in result.results:
            r = result.results[service]
            if r.success:
                return r.embed_url or r.url
    
    urls = result.get_successful_urls()
    return next(iter(urls.values()), None)


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("Usage: python conan_multi_uploader.py <video_file> [title]")
        sys.exit(1)
    
    video_file = sys.argv[1]
    title = sys.argv[2] if len(sys.argv) > 2 else os.path.basename(video_file)
    
    result = upload_video(video_file, title)
    
    print(f"\n{'='*60}")
    print("UPLOAD RESULTS:")
    print(f"{'='*60}")
    
    for service, r in result.results.items():
        status = "OK" if r.success else "FAIL"
        print(f"{service.upper():12} {status}")
        if r.success:
            print(f"             URL: {r.embed_url or r.url}")
        else:
            print(f"             Error: {r.error}")
    
    print(f"\nPrimary URL: {get_primary_url(result)}")
