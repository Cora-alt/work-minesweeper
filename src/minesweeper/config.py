"""配置管理与 config/rules.yaml 加载器。"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

from minesweeper.user_settings import (
    ensure_user_workspace_initialized,
    get_bundle_root,
    get_user_data_root,
    load_user_app_config,
)


def find_project_root() -> Path:
    """定位用户工作根目录（源码目录或打包后 %APPDATA%/WorkMinesweeper）。"""
    return get_user_data_root()


class ExemptionFlags(BaseModel):
    exempt_non_human_males: bool = False
    exempt_no_penetration: bool = False
    exempt_comedy_fanservice: bool = False
    exempt_author_afterword_spin: bool = False


class UserProfile(BaseModel):
    name: str = "default_strict_harem_pure_love"
    reader_pov: str = "mc_self_insert"
    allow_mc_harem_intimacy: bool = True
    likes: list[str] = Field(default_factory=list)
    strict_mode: bool = True
    exemptions: ExemptionFlags = Field(default_factory=ExemptionFlags)


class VerdictBadgeConfig(BaseModel):
    badge: str
    trigger: str


class RuleItem(BaseModel):
    id: str
    spoiler_free_tag: str
    description: str
    applies_to: list[str] = Field(default_factory=list)
    include_non_human_males: bool = False
    triggers: list[str] = Field(default_factory=list)


class SeverityBucket(BaseModel):
    level_name: str
    action: str
    rules: list[RuleItem] = Field(default_factory=list)


class SeverityRules(BaseModel):
    S_CRITICAL_KILL: SeverityBucket
    A_MICRO_TOXIN_WARN: SeverityBucket
    B_ISOLATED_NOTE: SeverityBucket


class TagTaxonomy(BaseModel):
    red_flags: list[str] = Field(default_factory=list)
    yellow_flags: list[str] = Field(default_factory=list)
    positive_signals: list[str] = Field(default_factory=list)


class SlangEntry(BaseModel):
    slang: list[str]
    meaning: str


class ProviderModels(BaseModel):
    text_audit: str
    web_synth: str | None = None
    web_search: str | None = None
    final_judge: str


class PipelineDefaults(BaseModel):
    chunk_min_chars: int = 22000
    chunk_max_chars: int = 32000
    chunk_overlap_chars: int = 500
    max_concurrency: int = 4
    llm_provider: Literal["deepseek", "gemini"] = "deepseek"
    web_search_backend: Literal["ddgs", "tavily", "bocha", "gemini"] = "ddgs"
    models: dict[str, ProviderModels] = Field(default_factory=dict)
    web_search_communities: list[str] = Field(default_factory=list)
    media_formats_to_verify: list[str] = Field(default_factory=list)


class RulesConfig(BaseModel):
    version: str = "1.1.0"
    user_profile: UserProfile
    verdict_badges: dict[str, VerdictBadgeConfig]
    severity_rules: SeverityRules
    tag_taxonomy: TagTaxonomy = Field(default_factory=TagTaxonomy)
    slang_glossary: list[SlangEntry] = Field(default_factory=list)
    pipeline_defaults: PipelineDefaults = Field(default_factory=PipelineDefaults)

    def all_rules_map(self) -> dict[str, tuple[Literal["S", "A", "B"], RuleItem]]:
        """返回 {rule_id: (severity_code, RuleItem)} 映射。"""
        mapping: dict[str, tuple[Literal["S", "A", "B"], RuleItem]] = {}
        for r in self.severity_rules.S_CRITICAL_KILL.rules:
            mapping[r.id] = ("S", r)
        for r in self.severity_rules.A_MICRO_TOXIN_WARN.rules:
            mapping[r.id] = ("A", r)
        for r in self.severity_rules.B_ISOLATED_NOTE.rules:
            mapping[r.id] = ("B", r)
        return mapping

    def format_slang_glossary_text(self) -> str:
        lines = []
        for entry in self.slang_glossary:
            terms = " / ".join(entry.slang)
            lines.append(f"- {terms} => {entry.meaning}")
        return "\n".join(lines)

    def format_rules_summary_for_prompt(self) -> str:
        sections: list[str] = []
        for code, bucket in [
            ("S 级（一票否决死刑）", self.severity_rules.S_CRITICAL_KILL),
            ("A 级（微毒/时代雷预警）", self.severity_rules.A_MICRO_TOXIN_WARN),
            ("B 级（隔离观察）", self.severity_rules.B_ISOLATED_NOTE),
        ]:
            lines = [f"### {code}"]
            for r in bucket.rules:
                lines.append(f"- `{r.id}` [{r.spoiler_free_tag}]: {r.description}")
            sections.append("\n".join(lines))
        return "\n\n".join(sections)


class AppSettings(BaseModel):
    project_root: Path
    bundle_root: Path
    rules_path: Path
    schema_path: Path
    db_path: Path
    reports_dir: Path
    rules: RulesConfig
    rules_version_hash: str

    llm_provider: Literal["deepseek", "openai_compatible", "gemini"] = "deepseek"
    deepseek_api_key: str | None = None
    deepseek_base_url: str = "https://api.deepseek.com"
    gemini_api_key: str | None = None

    model_text: str = "deepseek-chat"
    model_web: str = "deepseek-chat"
    model_judge: str = "deepseek-chat"

    web_search_backend: Literal["ddgs", "tavily", "bocha", "gemini"] = "ddgs"
    tavily_api_key: str | None = None
    bocha_api_key: str | None = None


def load_settings(
    rules_path: Path | None = None,
    db_path: Path | None = None,
    env_file: Path | None = None,
) -> AppSettings:
    """加载 .env、user_settings.json（软件内配置优先）与 rules.yaml，兼容源码与 .exe 打包运行。"""
    ensure_user_workspace_initialized()
    root = get_user_data_root()
    bundle = get_bundle_root()
    load_dotenv(env_file or (root / ".env"), override=False)
    user_cfg = load_user_app_config()

    r_path = (rules_path or (root / "config" / "rules.yaml")).resolve()
    if not r_path.exists():
        r_path = (bundle / "config" / "rules.yaml").resolve()
    raw_bytes = r_path.read_bytes()
    rules_hash = hashlib.sha256(raw_bytes).hexdigest()[:16]
    raw_yaml: dict[str, Any] = yaml.safe_load(raw_bytes.decode("utf-8"))
    rules = RulesConfig.model_validate(raw_yaml)

    # 优先级：软件内 user_settings.json > 环境变量/.env > rules.yaml 默认值
    provider_str = (
        (user_cfg.llm_provider if user_cfg else None)
        or os.getenv("LLM_PROVIDER")
        or rules.pipeline_defaults.llm_provider
        or "deepseek"
    ).strip().lower()
    if provider_str not in ("deepseek", "openai_compatible", "gemini"):
        provider_str = "deepseek"
    llm_provider: Literal["deepseek", "openai_compatible", "gemini"] = provider_str  # type: ignore[assignment]

    default_models = rules.pipeline_defaults.models.get(
        "gemini" if llm_provider == "gemini" else "deepseek"
    )
    fallback_model = "gemini-4-hydrogen" if llm_provider == "gemini" else "deepseek-chat"

    model_text = (
        (user_cfg.model_text if user_cfg and user_cfg.model_text else None)
        or os.getenv("MINESWEEPER_MODEL_TEXT")
        or (default_models.text_audit if default_models else fallback_model)
    )
    model_web = (
        (user_cfg.model_web if user_cfg and user_cfg.model_web else None)
        or os.getenv("MINESWEEPER_MODEL_WEB")
        or (
            (default_models.web_synth or default_models.web_search)
            if default_models
            else fallback_model
        )
    )
    model_judge = (
        (user_cfg.model_judge if user_cfg and user_cfg.model_judge else None)
        or os.getenv("MINESWEEPER_MODEL_JUDGE")
        or (default_models.final_judge if default_models else fallback_model)
    )

    search_backend_raw = (
        (user_cfg.web_search_backend if user_cfg else None)
        or os.getenv("WEB_SEARCH_BACKEND")
        or rules.pipeline_defaults.web_search_backend
        or "ddgs"
    ).strip().lower()
    if search_backend_raw not in ("ddgs", "tavily", "bocha", "gemini"):
        search_backend_raw = "ddgs"
    web_search_backend: Literal["ddgs", "tavily", "bocha", "gemini"] = search_backend_raw  # type: ignore[assignment]

    deepseek_key = (
        (user_cfg.api_key if user_cfg and user_cfg.api_key and llm_provider != "gemini" else None)
        or os.getenv("DEEPSEEK_API_KEY")
        or os.getenv("OPENAI_API_KEY")
        or None
    )
    deepseek_base = (
        (user_cfg.base_url if user_cfg and user_cfg.base_url else None)
        or os.getenv("DEEPSEEK_BASE_URL")
        or os.getenv("OPENAI_BASE_URL")
        or "https://api.deepseek.com"
    )
    gemini_key = (
        (user_cfg.api_key if user_cfg and user_cfg.api_key and llm_provider == "gemini" else None)
        or os.getenv("GEMINI_API_KEY")
        or None
    )
    tavily_key = (user_cfg.tavily_api_key if user_cfg and user_cfg.tavily_api_key else None) or os.getenv("TAVILY_API_KEY") or None
    bocha_key = (user_cfg.bocha_api_key if user_cfg and user_cfg.bocha_api_key else None) or os.getenv("BOCHA_API_KEY") or None

    env_db = os.getenv("MINESWEEPER_DB_PATH")
    resolved_db = db_path or (root / env_db if env_db else root / "data" / "minesweeper.db")
    if not resolved_db.is_absolute():
        resolved_db = (root / resolved_db).resolve()

    reports_dir = (root / "data" / "reports").resolve()
    reports_dir.mkdir(parents=True, exist_ok=True)
    resolved_db.parent.mkdir(parents=True, exist_ok=True)

    schema_path = (bundle / "db" / "schema.sql").resolve()
    if not schema_path.exists():
        schema_path = (root / "db" / "schema.sql").resolve()

    return AppSettings(
        project_root=root,
        bundle_root=bundle,
        rules_path=r_path,
        schema_path=schema_path,
        db_path=resolved_db,
        reports_dir=reports_dir,
        rules=rules,
        rules_version_hash=rules_hash,
        llm_provider=llm_provider,
        deepseek_api_key=deepseek_key,
        deepseek_base_url=deepseek_base,
        gemini_api_key=gemini_key,
        model_text=model_text,
        model_web=model_web,
        model_judge=model_judge,
        web_search_backend=web_search_backend,
        tavily_api_key=tavily_key,
        bocha_api_key=bocha_key,
    )
