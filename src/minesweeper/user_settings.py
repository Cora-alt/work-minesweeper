"""桌面软件与开源版用户配置管理：支持源码运行与 PyInstaller 打包后的跨目录路径管理。"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel


def is_frozen_app() -> bool:
    """判断当前是否以 PyInstaller 打包的独立桌面软件运行。"""
    return bool(getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"))


def get_bundle_root() -> Path:
    """只读内置资源目录（代码仓库根目录或 PyInstaller _MEIPASS 解压目录）。"""
    if is_frozen_app():
        return Path(sys._MEIPASS).resolve()  # type: ignore[attr-defined]
    env_root = os.getenv("MINESWEEPER_ROOT")
    if env_root:
        return Path(env_root).resolve()
    here = Path(__file__).resolve()
    for parent in [here.parent, *here.parents]:
        if (parent / "config" / "rules.yaml").exists():
            return parent
    return Path.cwd().resolve()


def get_user_data_root() -> Path:
    """可写的用户数据目录：开发模式直接用项目根目录；.exe 打包模式使用 %APPDATA%/WorkMinesweeper。"""
    if is_frozen_app():
        base = Path(os.getenv("APPDATA") or Path.home()) / "WorkMinesweeper"
        base.mkdir(parents=True, exist_ok=True)
        return base.resolve()
    return get_bundle_root()


class UserAppConfig(BaseModel):
    """用户在软件内配置的持久化设置（绝不提交 Git，存在本地 user_settings.json）。"""

    llm_provider: Literal["deepseek", "openai_compatible", "gemini"] = "deepseek"
    api_key: str = ""
    base_url: str = "https://api.deepseek.com"
    model_text: str = "deepseek-chat"
    model_web: str = "deepseek-chat"
    model_judge: str = "deepseek-chat"
    web_search_backend: Literal["ddgs", "tavily", "bocha", "gemini"] = "ddgs"
    tavily_api_key: str = ""
    bocha_api_key: str = ""
    active_preset: str = "strict_harem"


def get_user_settings_path() -> Path:
    root = get_user_data_root()
    cfg_dir = root / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    return cfg_dir / "user_settings.json"


def load_user_app_config() -> UserAppConfig | None:
    p = get_user_settings_path()
    if not p.exists():
        return None
    try:
        data: dict[str, Any] = json.loads(p.read_text(encoding="utf-8"))
        return UserAppConfig.model_validate(data)
    except Exception:
        return None


def save_user_app_config(cfg: UserAppConfig) -> Path:
    p = get_user_settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(cfg.model_dump_json(indent=2), encoding="utf-8")
    return p


def ensure_user_workspace_initialized() -> None:
    """首次以 .exe 独立软件运行时，将内置默认 rules.yaml 与贴吧种子复制到用户数据目录。"""
    bundle = get_bundle_root()
    user_root = get_user_data_root()
    if bundle == user_root:
        return

    for rel in ("config/rules.yaml", "data/imports/tieba_p10554325013_seed.json"):
        src = bundle / rel
        dst = user_root / rel
        if src.exists() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

    presets_src = bundle / "config" / "presets"
    presets_dst = user_root / "config" / "presets"
    if presets_src.exists():
        presets_dst.mkdir(parents=True, exist_ok=True)
        for pfile in presets_src.glob("*.yaml"):
            target = presets_dst / pfile.name
            if not target.exists():
                shutil.copy2(pfile, target)

    for sub in ("data/samples", "data/imports", "data/reports"):
        (user_root / sub).mkdir(parents=True, exist_ok=True)


def list_rule_presets() -> dict[str, Path]:
    """返回可用预设规则模板映射 {preset_stem: Path}。"""
    presets: dict[str, Path] = {}
    for root in (get_bundle_root(), get_user_data_root()):
        pdir = root / "config" / "presets"
        if pdir.exists():
            for f in sorted(pdir.glob("*.yaml")):
                presets[f.stem] = f
    return presets
