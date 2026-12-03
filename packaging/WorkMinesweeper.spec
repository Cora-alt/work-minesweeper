# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：生成 Windows 免安装独立桌面软件 WorkMinesweeper.exe。"""

from pathlib import Path
from PyInstaller.utils.hooks import collect_all, copy_metadata

ROOT = Path(SPECPATH).parent.resolve()

datas = [
    (str(ROOT / "config" / "rules.yaml"), "config"),
    (str(ROOT / "config" / "presets"), "config/presets"),
    (str(ROOT / "db" / "schema.sql"), "db"),
    (str(ROOT / ".streamlit" / "config.toml"), ".streamlit"),
    (str(ROOT / "src" / "minesweeper" / "web_app.py"), "src/minesweeper"),
]

seed_file = ROOT / "data" / "imports" / "tieba_p10554325013_seed.json"
if seed_file.exists():
    datas.append((str(seed_file), "data/imports"))

binaries = []
hiddenimports = [
    "minesweeper",
    "minesweeper.web_app",
    "minesweeper.cli",
    "minesweeper.desktop",
    "streamlit.runtime.scriptrunner.magic_funcs",
    "tiktoken_ext.openai_public",
    "tiktoken_ext",
]

for pkg in ("streamlit", "ddgs", "primp", "webview", "pypdf", "ebooklib", "charset_normalizer", "yaml"):
    try:
        p_datas, p_bins, p_hidden = collect_all(pkg)
        datas += p_datas
        binaries += p_bins
        hiddenimports += p_hidden
    except Exception:
        pass

for meta_pkg in ("streamlit", "work-minesweeper", "openai", "pydantic", "ddgs", "pypdf"):
    try:
        datas += copy_metadata(meta_pkg)
    except Exception:
        pass

a = Analysis(
    [str(ROOT / "src" / "minesweeper" / "desktop.py")],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "ruff", "matplotlib", "scipy"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="WorkMinesweeper",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="WorkMinesweeper",
)
