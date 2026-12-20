"""LinearCN Tool — 核心模块（Windows）。

职责：
  * 自动检测本机 Linear 桌面客户端安装位置与版本
  * 读取 / 重建 Electron app.asar（保留原有文件与目录顺序，重新计算完整性哈希）
  * 在 Linear.exe 的 ELECTRONASAR 完整性资源中重封新的 asar 头部哈希（不关闭任何 Fuse / 安全机制）
  * 备份原始文件、一键汉化、一键恢复英文、更新后失效检测
  * 管理 Linear 进程（关闭 / 启动）

本模块不读写 Linear 的用户数据目录（登录信息、缓存、数据库等），不拦截网络请求。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import winreg
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

APP_NAME = "LinearCN-Tool"
TOOL_VERSION = "1.0.0"
MARKER_BEGIN = "/*LinearCN-Tool:begin*/"
MARKER_END = "/*LinearCN-Tool:end*/"
BLOCK_SIZE = 4 * 1024 * 1024
ASAR_PRELOAD = "out/preload/index.js"
ASAR_PACKAGE = "package.json"

# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------

def _local_appdata() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))


def data_dir() -> Path:
    """工具自身的数据目录（备份、状态）。不位于 Linear 的用户数据目录内。"""
    custom = os.environ.get("LINEARCN_DATA_DIR")
    d = Path(custom) if custom else (_local_appdata() / APP_NAME)
    d.mkdir(parents=True, exist_ok=True)
    return d


def state_path() -> Path:
    return data_dir() / "state.json"


def backups_dir() -> Path:
    d = data_dir() / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def resource_path(rel: str) -> Path:
    """PyInstaller 打包后从 sys._MEIPASS 读取资源，开发时从项目目录读取。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / rel
    here = Path(__file__).resolve().parent
    cand = here / rel
    if cand.exists():
        return cand
    return here.parent / rel


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

def u32(v: int) -> bytes:
    return struct.pack("<I", v)


def align4(n: int) -> int:
    return (n + 3) & ~3


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def compute_integrity(data: bytes) -> Dict[str, Any]:
    """与 @electron/asar integrity.js 完全一致的算法。"""
    file_hash = hashlib.sha256(data).hexdigest()
    blocks: List[str] = []
    for off in range(0, len(data), BLOCK_SIZE):
        blocks.append(sha256_bytes(data[off:off + BLOCK_SIZE]))
    if not data:
        blocks.append(sha256_bytes(b""))
    return {"algorithm": "SHA256", "hash": file_hash, "blockSize": BLOCK_SIZE, "blocks": blocks}


def _replace_with_retry(src: Path, dst: Path, attempts: int = 24, delay: float = 0.25) -> None:
    """Windows 上进程刚退出时文件句柄可能短暂未释放，带重试地原子替换。"""
    last: Optional[BaseException] = None
    for _ in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError as e:  # WinError 5 / 32
            last = e
            time.sleep(delay)
    if last is not None:
        raise last


def atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".linear-cn.tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    _replace_with_retry(tmp, path)


def copy_with_hash(src: Path, dst: Path) -> str:
    h = hashlib.sha256()
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        for chunk in iter(lambda: fin.read(4 * 1024 * 1024), b""):
            h.update(chunk)
            fout.write(chunk)
    return h.hexdigest()


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# 检测 Linear 安装
# ---------------------------------------------------------------------------

def _is_linear_dir(p: Path) -> bool:
    return (p / "Linear.exe").is_file() and (p / "resources" / "app.asar").is_file()


def _registry_candidates() -> List[Path]:
    out: List[Path] = []
    roots = [
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hive, sub in roots:
        try:
            with winreg.OpenKey(hive, sub) as key:
                count = winreg.QueryInfoKey(key)[0]
                for i in range(count):
                    try:
                        name = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, name) as sk:
                            try:
                                disp = winreg.QueryValueEx(sk, "DisplayName")[0]
                            except OSError:
                                continue
                            if not isinstance(disp, str) or "linear" not in disp.lower():
                                continue
                            for val in ("InstallLocation", "InstallDir", "DisplayIcon", "UninstallString"):
                                try:
                                    raw = winreg.QueryValueEx(sk, val)[0]
                                except OSError:
                                    continue
                                if not isinstance(raw, str) or not raw.strip():
                                    continue
                                raw = raw.strip().strip('"').split(",")[0].strip('"')
                                p = Path(raw)
                                if p.suffix.lower() == ".exe":
                                    p = p.parent
                                if _is_linear_dir(p):
                                    out.append(p)
                    except OSError:
                        continue
        except OSError:
            continue
    return out


def _exe_version(path: Path) -> str:
    """读取 exe 的 ProductVersion（ctypes），失败返回空串。"""
    try:
        import ctypes
        from ctypes import wintypes

        ver = ctypes.WinDLL("version")
        size = ver.GetFileVersionInfoSizeW(str(path), None)
        if not size:
            return ""
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(str(path), 0, size, buf):
            return ""
        rv = ctypes.c_void_p()
        ln = wintypes.UINT()
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(rv), ctypes.byref(ln)):
            return ""

        class VS_FIXEDFILEINFO(ctypes.Structure):
            _fields_ = [
                ("dwSignature", wintypes.DWORD), ("dwStrucVersion", wintypes.DWORD),
                ("dwFileVersionMS", wintypes.DWORD), ("dwFileVersionLS", wintypes.DWORD),
                ("dwProductVersionMS", wintypes.DWORD), ("dwProductVersionLS", wintypes.DWORD),
                ("dwFileFlagsMask", wintypes.DWORD), ("dwFileFlags", wintypes.DWORD),
                ("dwFileOS", wintypes.DWORD), ("dwFileType", wintypes.DWORD),
                ("dwFileSubtype", wintypes.DWORD), ("dwFileDateMS", wintypes.DWORD),
                ("dwFileDateLS", wintypes.DWORD),
            ]

        info = ctypes.cast(rv, ctypes.POINTER(VS_FIXEDFILEINFO)).contents
        if info.dwSignature != 0xFEEF04BD:
            return ""
        ms, ls = info.dwProductVersionMS, info.dwProductVersionLS
        return f"{(ms >> 16) & 0xFFFF}.{ms & 0xFFFF}.{(ls >> 16) & 0xFFFF}"
    except Exception:
        return ""


def find_linear_dir(extra: Optional[str] = None) -> Optional[Path]:
    cands: List[Path] = []
    if extra:
        cands.append(Path(extra))
    env_local = _local_appdata()
    cands += [
        env_local / "Programs" / "Linear",
        env_local / "Linear",
        env_local / "Programs" / "linear",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Linear",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Linear",
    ]
    saved = load_state().get("install_dir")
    if saved:
        cands.insert(0, Path(saved))
    cands += _registry_candidates()
    seen = set()
    for p in cands:
        try:
            rp = p.resolve()
        except OSError:
            rp = p
        key = str(rp).lower()
        if key in seen:
            continue
        seen.add(key)
        if _is_linear_dir(rp):
            return rp
    return None


# ---------------------------------------------------------------------------
# ASAR 解析 / 重建
# ---------------------------------------------------------------------------

class AsarArchive:
    def __init__(self, path: Path):
        self.path = path
        self.raw = path.read_bytes()
        if len(self.raw) < 16:
            raise ValueError("app.asar 文件过小，格式无效")
        header_buf_len = struct.unpack_from("<I", self.raw, 4)[0]
        if header_buf_len < 8 or 8 + header_buf_len > len(self.raw):
            raise ValueError("app.asar 头部长度无效")
        header_buf = self.raw[8:8 + header_buf_len]
        str_len = struct.unpack_from("<I", header_buf, 4)[0]
        if 8 + str_len > len(header_buf) or str_len == 0:
            raise ValueError("app.asar 头部字符串长度无效")
        self.header_string = header_buf[8:8 + str_len].decode("utf-8")
        self.header = json.loads(self.header_string)
        self.data_base = 8 + header_buf_len
        self.header_buf_len = header_buf_len
        self._entries: Dict[str, Dict[str, Any]] = {}
        self._walk(self.header, "")
        self._data_cache: Dict[str, bytes] = {}

    def _walk(self, node: Dict[str, Any], prefix: str) -> None:
        files = node.get("files")
        if not isinstance(files, dict):
            return
        for name, child in files.items():
            path = f"{prefix}/{name}" if prefix else name
            if isinstance(child, dict) and "files" in child:
                self._walk(child, path)
            elif isinstance(child, dict):
                if "offset" in child and "size" in child:
                    self._entries[path] = child

    def entries(self) -> Dict[str, Dict[str, Any]]:
        return self._entries

    def read(self, entry_path: str) -> bytes:
        if entry_path in self._data_cache:
            return self._data_cache[entry_path]
        e = self._entries[entry_path]
        off = self.data_base + int(e["offset"])
        size = int(e["size"])
        data = self.raw[off:off + size]
        if len(data) != size:
            raise ValueError(f"app.asar 条目越界: {entry_path}")
        self._data_cache[entry_path] = data
        return data

    @property
    def header_hash(self) -> str:
        return sha256_bytes(self.header_string.encode("utf-8"))


def _build_asar(archive: AsarArchive, replacements: Dict[str, bytes]) -> Tuple[bytes, str]:
    """基于原 asar 的头部结构重建归档；返回 (asar 字节, 新头部哈希)。"""
    header = json.loads(json.dumps(archive.header))
    data_chunks: List[bytes] = []
    offset = 0

    def walk(node: Dict[str, Any], prefix: str) -> None:
        nonlocal offset
        files = node.get("files")
        if not isinstance(files, dict):
            return
        for name, child in files.items():
            path = f"{prefix}/{name}" if prefix else name
            if isinstance(child, dict) and "files" in child:
                walk(child, path)
            elif isinstance(child, dict) and "offset" in child and "size" in child:
                data = replacements.get(path)
                if data is None:
                    data = archive.read(path)
                child["size"] = len(data)
                child["offset"] = str(offset)
                if "integrity" in child or "unpacked" not in child:
                    child["integrity"] = compute_integrity(data)
                offset += len(data)
                data_chunks.append(data)

    walk(header, "")
    header_str = json.dumps(header, separators=(",", ":"), ensure_ascii=False)
    header_bytes = header_str.encode("utf-8")
    str_len = len(header_bytes)
    padded_len = align4(str_len)
    payload_size = 4 + padded_len
    header_buf = u32(payload_size) + u32(str_len) + header_bytes + b"\x00" * (padded_len - str_len)
    size_buf = u32(4) + u32(len(header_buf))
    out = size_buf + header_buf + b"".join(data_chunks)
    return out, sha256_bytes(header_bytes)


# ---------------------------------------------------------------------------
# 状态 / 备份
# ---------------------------------------------------------------------------

def load_state() -> Dict[str, Any]:
    try:
        with open(state_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: Dict[str, Any]) -> None:
    atomic_write(state_path(), json.dumps(state, ensure_ascii=False, indent=2).encode("utf-8"))


def clear_state() -> None:
    try:
        state_path().unlink()
    except OSError:
        pass


def _parse_version_from_asar(asar: AsarArchive) -> str:
    try:
        pkg = json.loads(asar.read(ASAR_PACKAGE).decode("utf-8"))
        v = pkg.get("version")
        if isinstance(v, str):
            return v
    except Exception:
        pass
    return ""


def _preload_has_marker(asar: AsarArchive) -> bool:
    try:
        txt = asar.read(ASAR_PRELOAD).decode("utf-8", errors="replace")
    except Exception:
        return False
    return MARKER_BEGIN in txt


def _strip_marker(txt: str) -> str:
    i = txt.find(MARKER_BEGIN)
    if i < 0:
        return txt
    j = txt.find(MARKER_END, i)
    if j < 0:
        return txt[:i]
    j += len(MARKER_END)
    # 去掉注入时包裹的换行与函数调用外壳
    prefix = txt[:i]
    suffix = txt[j:]
    if prefix.endswith("\n;"):
        prefix = prefix[:-2]
    elif prefix.endswith(";"):
        prefix = prefix[:-1]
    if prefix.endswith("\n") and not prefix.endswith("\n\n"):
        prefix = prefix[:-1]
    return prefix + suffix


def list_backups() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for d in sorted(backups_dir().glob("*")):
        meta_p = d / "meta.json"
        if not meta_p.is_file():
            continue
        try:
            meta = json.loads(meta_p.read_text(encoding="utf-8"))
            meta["dir"] = str(d)
            if (d / "Linear.exe").is_file() and (d / "app.asar").is_file():
                out.append(meta)
        except Exception:
            continue
    out.sort(key=lambda m: m.get("created_at", ""), reverse=True)
    return out


def _find_matching_backup(asar_sha: str, exe_sha: str) -> Optional[Dict[str, Any]]:
    for m in list_backups():
        if m.get("asar_sha") == asar_sha and m.get("exe_sha") == exe_sha:
            return m
    return None


def _verify_backup(meta: Dict[str, Any]) -> bool:
    d = Path(meta["dir"])
    try:
        return (sha256_file(d / "app.asar") == meta.get("asar_sha") and
                sha256_file(d / "Linear.exe") == meta.get("exe_sha"))
    except OSError:
        return False


def create_backup(install_dir: Path, version: str) -> Dict[str, Any]:
    """备份当前 app.asar / Linear.exe（按内容去重）。调用前应确认当前文件是原始（未汉化）状态。"""
    asar_p = install_dir / "resources" / "app.asar"
    exe_p = install_dir / "Linear.exe"
    asar_sha = sha256_file(asar_p)
    exe_sha = sha256_file(exe_p)
    existing = _find_matching_backup(asar_sha, exe_sha)
    if existing and _verify_backup(existing):
        return existing
    name = f"{version or 'unknown'}_{exe_sha[:8]}"
    d = backups_dir() / name
    n = 1
    while d.exists():
        n += 1
        d = backups_dir() / f"{name}_{n}"
    d.mkdir(parents=True, exist_ok=True)
    a_sha = copy_with_hash(asar_p, d / "app.asar")
    e_sha = copy_with_hash(exe_p, d / "Linear.exe")
    meta = {
        "version": version,
        "created_at": now_iso(),
        "asar_sha": a_sha,
        "exe_sha": e_sha,
        "dir": str(d),
        "tool_version": TOOL_VERSION,
    }
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def _reconstruct_pristine(install_dir: Path, version: str) -> Dict[str, Any]:
    """当前文件已被汉化但备份丢失时，从已汉化文件中剥离补丁重建“等价原始”备份。"""
    asar_p = install_dir / "resources" / "app.asar"
    exe_p = install_dir / "Linear.exe"
    arch = AsarArchive(asar_p)
    pre = arch.read(ASAR_PRELOAD).decode("utf-8", errors="replace")
    clean_pre = _strip_marker(pre).encode("utf-8")
    clean_asar, clean_hash = _build_asar(arch, {ASAR_PRELOAD: clean_pre})
    exe_bytes = bytearray(exe_p.read_bytes())
    old_hash = arch.header_hash
    idx = bytes(exe_bytes).find(old_hash.encode("ascii"))
    if idx < 0:
        raise RuntimeError("无法在 Linear.exe 中定位完整性哈希，无法重建备份")
    exe_bytes[idx:idx + 64] = clean_hash.encode("ascii")
    name = f"{version or 'unknown'}_rebuilt_{datetime.now().strftime('%Y%m%d%H%M%S')}"
    d = backups_dir() / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "app.asar").write_bytes(clean_asar)
    (d / "Linear.exe").write_bytes(bytes(exe_bytes))
    meta = {
        "version": version,
        "created_at": now_iso(),
        "asar_sha": sha256_bytes(clean_asar),
        "exe_sha": sha256_bytes(bytes(exe_bytes)),
        "dir": str(d),
        "rebuilt": True,
        "tool_version": TOOL_VERSION,
    }
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


# ---------------------------------------------------------------------------
# 进程管理
# ---------------------------------------------------------------------------

def is_linear_running() -> bool:
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Linear.exe", "/NH"],
            capture_output=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
        return b"linear.exe" in out.lower()
    except Exception:
        return False


def close_linear(timeout: float = 8.0) -> bool:
    if not is_linear_running():
        return True
    try:
        subprocess.run(["taskkill", "/IM", "Linear.exe"], capture_output=True, timeout=10,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        pass
    t0 = time.time()
    while time.time() - t0 < 4.0:
        if not is_linear_running():
            return True
        time.sleep(0.3)
    try:
        subprocess.run(["taskkill", "/F", "/IM", "Linear.exe"], capture_output=True, timeout=10,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        pass
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not is_linear_running():
            return True
        time.sleep(0.3)
    return not is_linear_running()


def launch_linear(install_dir: Path) -> None:
    exe = install_dir / "Linear.exe"
    subprocess.Popen([str(exe)], cwd=str(install_dir), close_fds=True)


# ---------------------------------------------------------------------------
# 汉化脚本组装
# ---------------------------------------------------------------------------

_DICT_CACHE: Optional[Tuple[Dict[str, str], List[Dict[str, str]]]] = None


def load_dictionaries() -> Tuple[Dict[str, str], List[Dict[str, str]]]:
    global _DICT_CACHE
    if _DICT_CACHE is not None:
        return _DICT_CACHE
    merged: Dict[str, str] = {}
    for name in ("dict_base.json", "dict_extra.json"):
        p = resource_path(f"app/{name}")
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
        for k, v in d.items():
            if isinstance(k, str) and isinstance(v, str) and k and v != k:
                merged[k] = v
    rules: List[Dict[str, str]] = []
    rp = resource_path("app/rules.json")
    if rp.is_file():
        with open(rp, "r", encoding="utf-8") as f:
            obj = json.load(f)
        for r in obj.get("rules", []):
            if isinstance(r, dict) and isinstance(r.get("re"), str) and isinstance(r.get("to"), str):
                rules.append({"re": r["re"], "to": r["to"]})
    _DICT_CACHE = (merged, rules)
    return merged, rules


def assemble_translator() -> Tuple[str, int]:
    """生成完整汉化 JS（运行时 + 词库 + 规则），返回 (js 文本, 词条数)。"""
    merged, rules = load_dictionaries()
    tpl = resource_path("app/translator.js").read_text(encoding="utf-8")
    dict_js = json.dumps(merged, ensure_ascii=False, separators=(",", ":"))
    rules_js = json.dumps(rules, ensure_ascii=False, separators=(",", ":"))
    js = tpl.replace("__LINEARCN_DICT__", dict_js).replace("__LINEARCN_RULES__", rules_js)
    return js, len(merged)


def build_injection_block(js: str) -> str:
    return (
        "\n;" + MARKER_BEGIN + "\n"
        "(function(){\n" + js + "\n})();\n"
        + MARKER_END + "\n"
    )


# ---------------------------------------------------------------------------
# 状态检测
# ---------------------------------------------------------------------------

def get_status(install_dir: Optional[str] = None) -> Dict[str, Any]:
    d = find_linear_dir(install_dir)
    state = load_state()
    merged, _ = load_dictionaries()
    info: Dict[str, Any] = {
        "installed": False,
        "install_dir": "",
        "version": "",
        "exe_version": "",
        "patched": False,
        "needs_reapply": False,
        "verified": False,
        "message": "",
        "state": state,
        "backup": None,
        "entries": len(merged),
        "tool_version": TOOL_VERSION,
        "exe_path": "",
        "asar_path": "",
    }
    if not d:
        info["message"] = "未检测到 Linear 桌面客户端"
        return info
    exe_p = d / "Linear.exe"
    asar_p = d / "resources" / "app.asar"
    info.update({"installed": True, "install_dir": str(d), "exe_path": str(exe_p), "asar_path": str(asar_p)})
    info["exe_version"] = _exe_version(exe_p)
    try:
        arch = AsarArchive(asar_p)
    except Exception as e:
        info["message"] = f"app.asar 解析失败：{e}"
        return info
    version = _parse_version_from_asar(arch) or info["exe_version"]
    info["version"] = version
    patched = _preload_has_marker(arch)
    info["patched"] = patched
    if patched:
        info["verified"] = True
        info["message"] = "已汉化"
        if state.get("version") and version and state["version"] != version:
            info["message"] = "已汉化（版本信息与上次记录不同）"
    else:
        if state:
            info["needs_reapply"] = True
            if state.get("version") and version and state["version"] != version:
                info["message"] = f"检测到 Linear 已更新（{state['version']} → {version}），汉化已失效，请重新应用"
            else:
                info["message"] = "汉化已失效（补丁被覆盖或已恢复），请重新应用"
        else:
            info["message"] = "未汉化"
    backups = list_backups()
    if backups:
        info["backup"] = backups[0]
    return info


# ---------------------------------------------------------------------------
# 应用 / 恢复
# ---------------------------------------------------------------------------

def _locate_hash_in_exe(exe_bytes: bytes, old_hash: str) -> int:
    needle = old_hash.encode("ascii")
    idx = exe_bytes.find(needle)
    if idx < 0:
        raise RuntimeError("在 Linear.exe 中未找到 ELECTRONASAR 完整性哈希，客户端结构可能已变化")
    if exe_bytes.find(needle, idx + 1) >= 0:
        raise RuntimeError("在 Linear.exe 中匹配到多个完整性哈希，已中止以确保安全")
    ctx = exe_bytes[max(0, idx - 96):idx]
    if b"resources\\\\app.asar" not in ctx and b"resources\\app.asar" not in ctx and b"app.asar" not in ctx:
        raise RuntimeError("完整性哈希上下文不匹配，已中止")
    return idx


def apply_patch(install_dir: Optional[str] = None, log=print) -> Dict[str, Any]:
    """一键汉化。返回 {'ok': bool, 'message': str, ...}。"""
    d = find_linear_dir(install_dir)
    if not d:
        return {"ok": False, "message": "未检测到 Linear 桌面客户端，请确认已安装"}
    asar_p = d / "resources" / "app.asar"
    exe_p = d / "Linear.exe"

    log(f"检测到 Linear：{d}")
    was_running = is_linear_running()
    if was_running:
        log("正在关闭 Linear…")
    if not close_linear():
        return {"ok": False, "message": "无法关闭正在运行的 Linear，请手动退出后重试"}
    time.sleep(0.5)

    try:
        arch = AsarArchive(asar_p)
        version = _parse_version_from_asar(arch) or _exe_version(exe_p)
        already = _preload_has_marker(arch)
        log(f"Linear 版本：{version}，当前状态：{'已汉化' if already else '原始/未汉化'}")

        # 1) 备份（确保始终存在可恢复的原始文件）
        state = load_state()
        backup_meta: Optional[Dict[str, Any]] = None
        if state.get("backup_dir") and Path(state["backup_dir"]).is_dir():
            meta_p = Path(state["backup_dir"]) / "meta.json"
            if meta_p.is_file():
                try:
                    m = json.loads(meta_p.read_text(encoding="utf-8"))
                    m["dir"] = state["backup_dir"]
                    if _verify_backup(m):
                        backup_meta = m
                except Exception:
                    backup_meta = None
        if backup_meta is None:
            if already:
                log("正在重建原始文件备份…")
                backup_meta = _reconstruct_pristine(d, version)
            else:
                log("正在备份原始文件（Linear.exe / app.asar）…")
                backup_meta = create_backup(d, version)
        log(f'备份目录：{backup_meta["dir"]}')

        # 2) 生成新的 app.asar
        pre = arch.read(ASAR_PRELOAD).decode("utf-8", errors="replace")
        clean_pre = _strip_marker(pre) if already else pre
        translator_js, entries = assemble_translator()
        injected = clean_pre + build_injection_block(translator_js)
        new_asar, new_hash = _build_asar(arch, {ASAR_PRELOAD: injected.encode("utf-8")})
        log(f"已生成汉化脚本（词条 {entries} 条），新 asar：{len(new_asar)} 字节")

        # 3) 重封 Linear.exe 中的完整性哈希
        old_hash = arch.header_hash
        exe_bytes = bytearray(exe_p.read_bytes())
        idx = _locate_hash_in_exe(bytes(exe_bytes), old_hash)
        exe_bytes[idx:idx + 64] = new_hash.encode("ascii")
        log("已更新 Linear.exe 的 asar 完整性哈希（保持全部安全 Fuse 开启）")

        # 4) 原子写入（失败时回滚）
        try:
            atomic_write(asar_p, new_asar)
            atomic_write(exe_p, bytes(exe_bytes))
        except Exception as e:
            log(f"写入失败，正在回滚：{e}")
            try:
                atomic_write(asar_p, (Path(backup_meta["dir"]) / "app.asar").read_bytes())
                atomic_write(exe_p, (Path(backup_meta["dir"]) / "Linear.exe").read_bytes())
            except Exception:
                pass
            return {"ok": False, "message": f"写入 Linear 文件失败（请确认 Linear 已完全退出）：{e}"}

        # 5) 校验
        check = AsarArchive(asar_p)
        if not _preload_has_marker(check) or check.header_hash != new_hash:
            try:
                atomic_write(asar_p, (Path(backup_meta["dir"]) / "app.asar").read_bytes())
                atomic_write(exe_p, (Path(backup_meta["dir"]) / "Linear.exe").read_bytes())
            except Exception:
                pass
            return {"ok": False, "message": "写入后校验失败，已自动回滚"}

        new_state = {
            "tool_version": TOOL_VERSION,
            "version": version,
            "install_dir": str(d),
            "backup_dir": backup_meta["dir"],
            "patched_at": now_iso(),
            "entries": entries,
            "pristine_exe_sha": backup_meta.get("exe_sha"),
            "pristine_asar_sha": backup_meta.get("asar_sha"),
            "patched_exe_sha": sha256_bytes(bytes(exe_bytes)),
            "patched_asar_sha": sha256_bytes(new_asar),
        }
        save_state(new_state)
        log("汉化完成 ✓")
        result = {"ok": True, "message": "汉化完成", "version": version, "entries": entries,
                  "backup_dir": backup_meta["dir"], "was_running": was_running}
        return result
    except Exception as e:
        return {"ok": False, "message": f"汉化失败：{e}"}


def restore_english(install_dir: Optional[str] = None, log=print) -> Dict[str, Any]:
    """一键恢复英文：从备份恢复 app.asar 与 Linear.exe。"""
    d = find_linear_dir(install_dir)
    if not d:
        return {"ok": False, "message": "未检测到 Linear 桌面客户端"}
    asar_p = d / "resources" / "app.asar"
    exe_p = d / "Linear.exe"
    try:
        cur_version = _parse_version_from_asar(AsarArchive(asar_p)) or _exe_version(exe_p)
    except Exception as e:
        return {"ok": False, "message": f"读取 app.asar 失败：{e}"}
    state = load_state()
    backup_meta: Optional[Dict[str, Any]] = None
    if state.get("backup_dir"):
        mp = Path(state["backup_dir"]) / "meta.json"
        if mp.is_file():
            try:
                m = json.loads(mp.read_text(encoding="utf-8"))
                m["dir"] = state["backup_dir"]
                if _verify_backup(m):
                    backup_meta = m
            except Exception:
                backup_meta = None
    if backup_meta is None:
        for m in list_backups():
            if _verify_backup(m) and (not state.get("version") or m.get("version") == state.get("version")):
                backup_meta = m
                break
    if backup_meta is None:
        backups = list_backups()
        for m in backups:
            if _verify_backup(m):
                backup_meta = m
                break
    if backup_meta is None:
        return {"ok": False, "message": "未找到可用的原始备份，无法恢复"}
    if backup_meta.get("version") and cur_version and backup_meta["version"] != cur_version:
        # 备份属于旧版本，不能覆盖已更新的新版客户端
        clear_state()
        return {"ok": False, "message": f"备份版本（{backup_meta['version']}）与当前版本（{cur_version}）不一致，未执行恢复；当前文件保持原样"}

    log(f'使用备份：{backup_meta["dir"]}')
    was_running = is_linear_running()
    if was_running:
        log("正在关闭 Linear…")
    if not close_linear():
        return {"ok": False, "message": "无法关闭正在运行的 Linear，请手动退出后重试"}

    bdir = Path(backup_meta["dir"])
    try:
        # 先恢复 exe 再 asar（顺序无影响，均原子替换）
        tmp_exe = exe_p.with_name("Linear.exe.linear-cn.tmp")
        shutil.copyfile(bdir / "Linear.exe", tmp_exe)
        _replace_with_retry(tmp_exe, exe_p)
        tmp_asar = asar_p.with_name("app.asar.linear-cn.tmp")
        shutil.copyfile(bdir / "app.asar", tmp_asar)
        _replace_with_retry(tmp_asar, asar_p)
        clear_state()
        log("已恢复英文原版 ✓")
        return {"ok": True, "message": "已恢复英文原版", "version": backup_meta.get("version"), "was_running": was_running}
    except Exception as e:
        return {"ok": False, "message": f"恢复失败：{e}"}


# ---------------------------------------------------------------------------
# 独立校验（供测试使用）
# ---------------------------------------------------------------------------

def verify_installation(install_dir: Optional[str] = None) -> Dict[str, Any]:
    """校验 asar 与 exe 完整性哈希是否自洽、以及补丁标记是否存在。"""
    d = find_linear_dir(install_dir)
    if not d:
        return {"ok": False, "message": "未找到 Linear"}
    arch = AsarArchive(d / "resources" / "app.asar")
    exe = (d / "Linear.exe").read_bytes()
    h = arch.header_hash
    idx = exe.find(h.encode("ascii"))
    json_ok = False
    if idx >= 0:
        ctx = exe[idx - 80:idx + 64]
        json_ok = b"resources\\\\app.asar" in ctx or b"resources\\app.asar" in ctx
    # 逐文件校验头部中的 integrity
    files_ok = True
    bad: List[str] = []
    for path, e in arch.entries().items():
        data = arch.read(path)
        integ = e.get("integrity")
        if isinstance(integ, dict):
            if integ.get("hash") != sha256_bytes(data):
                files_ok = False
                bad.append(path)
    return {
        "ok": bool(idx >= 0 and json_ok and files_ok),
        "hash_in_exe": idx >= 0 and json_ok,
        "files_integrity": files_ok,
        "bad_files": bad,
        "patched": _preload_has_marker(arch),
        "version": _parse_version_from_asar(arch),
        "header_hash": h,
    }
