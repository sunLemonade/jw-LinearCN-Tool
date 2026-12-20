"""使用 PyInstaller 将 LinearCN-Tool 打包为免安装单文件 EXE。"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
BUILD = ROOT / "build"

args = [
    sys.executable, "-m", "PyInstaller",
    "--noconfirm", "--clean",
    "--onefile", "--windowed",
    "--name", "LinearCN-Tool",
    "--icon", str(ROOT / "assets" / "icon.ico"),
    "--add-data", f"{ROOT / 'app' / 'translator.js'};app",
    "--add-data", f"{ROOT / 'app' / 'dict_base.json'};app",
    "--add-data", f"{ROOT / 'app' / 'dict_extra.json'};app",
    "--add-data", f"{ROOT / 'app' / 'rules.json'};app",
    "--add-data", f"{ROOT / 'assets' / 'icon.ico'};assets",
    "--distpath", str(DIST),
    "--workpath", str(BUILD),
    "--specpath", str(BUILD),
    str(ROOT / "app" / "main.py"),
]
print("Running:", " ".join(args))
rc = subprocess.call(args, cwd=str(ROOT))
if rc != 0:
    sys.exit(rc)
exe = DIST / "LinearCN-Tool.exe"
print("Built:", exe, exe.stat().st_size if exe.exists() else "MISSING")
