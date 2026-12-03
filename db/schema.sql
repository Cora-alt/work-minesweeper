-- 作品排雷 Agent — 本地 SQLite 数据库结构
-- 预留本地黑名单库、作者前科库、扫描缓存与跨卷人物状态账本持久化（支持 Phase 1 缓存 + Phase 2 贴吧避雷帖一键导入）

PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

-- 1. 作品主表（统一归一化作品名、别名与作者，支持中文/日文原名/常见简称命中）
CREATE TABLE IF NOT EXISTS works (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_title TEXT NOT NULL,
    normalized_title TEXT NOT NULL,            -- 去空格/标点/繁简归一后的检索键
    aliases_json TEXT NOT NULL DEFAULT '[]',   -- JSON 数组：["备胎女友", "我当备胎女友也没关系", ...]
    author_name TEXT,
    media_type TEXT NOT NULL DEFAULT 'unknown' CHECK (media_type IN ('novel', 'manga', 'anime', 'mixed', 'unknown')),
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(normalized_title)
);

CREATE INDEX IF NOT EXISTS idx_works_normalized_title ON works(normalized_title);
CREATE INDEX IF NOT EXISTS idx_works_author_name ON works(author_name);

-- 2. Phase 2 贴吧避雷帖导入批次表（防重复导入、支持溯源与回滚）
CREATE TABLE IF NOT EXISTS import_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_name TEXT NOT NULL,                 -- 如 "贴吧-胃疼有雷点的动漫排雷贴-p10554325013"
    source_url TEXT,
    file_path TEXT,
    raw_file_sha256 TEXT UNIQUE,               -- 文件内容哈希，防重复导入
    total_parsed INTEGER NOT NULL DEFAULT 0,
    total_imported INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'completed', 'failed')),
    error_message TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 3. 作品黑名单 / 避雷种子条目表（查书前优先命中，秒出防剧透结果）
CREATE TABLE IF NOT EXISTS blacklist_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_id INTEGER NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    severity TEXT NOT NULL CHECK (severity IN ('S', 'A', 'B', 'SAFE')),
    media_scope TEXT NOT NULL DEFAULT 'all' CHECK (
        media_scope IN ('all', 'anime', 'manga', 'web_novel', 'light_novel', 'sidestory', 'out_of_band')
    ),
    hit_rule_ids_json TEXT NOT NULL DEFAULT '[]',       -- 如 ["S02_NON_MC_INTIMACY", "S08_OUT_OF_BAND_BACKSTAB"]
    spoiler_free_tags_json TEXT NOT NULL DEFAULT '[]',  -- 顶层雷达展示标签，不剧透
    spoiler_free_summary TEXT NOT NULL,                 -- 防剧透一句话定论
    detailed_evidence TEXT,                             -- 折叠区展示的具体雷点/章节/贴吧原文解码
    raw_slang_excerpt TEXT,                             -- 原始黑话摘录（保留溯源）
    verification_status TEXT NOT NULL DEFAULT 'verified' CHECK (
        verification_status IN ('verified', 'needs_review', 'unverified_rumor')
    ),
    source_type TEXT NOT NULL DEFAULT 'manual' CHECK (
        source_type IN ('tieba_import', 'manual', 'web_audit', 'text_audit')
    ),
    source_ref TEXT,                                    -- 帖子 URL / 楼层号 / 章节号
    import_batch_id INTEGER REFERENCES import_batches(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_blacklist_work_id ON blacklist_entries(work_id);
CREATE INDEX IF NOT EXISTS idx_blacklist_severity ON blacklist_entries(severity);

-- 4. 作者前科黑名单表（记录惯犯、后期发病或 X/Fanbox 场外背刺作者）
CREATE TABLE IF NOT EXISTS author_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    author_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL UNIQUE,
    aliases_json TEXT NOT NULL DEFAULT '[]',
    risk_level TEXT NOT NULL CHECK (risk_level IN ('S', 'A', 'B', 'CLEAN')),
    has_out_of_band_backstab INTEGER NOT NULL DEFAULT 0, -- 0/1：是否有 X/Fanbox/同人场外背刺前科
    platforms_json TEXT NOT NULL DEFAULT '[]',           -- 如 ["X", "Fanbox"]
    incident_summary TEXT NOT NULL,                      -- 防剧透风险摘要
    detailed_evidence TEXT,                              -- 折叠区实锤细节
    source_refs_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_author_normalized_name ON author_records(normalized_name);

-- 5. 双轨扫描报告缓存表（按作品 + 文件哈希 + 规则版本缓存，避免重复耗费 Token）
CREATE TABLE IF NOT EXISTS scan_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_id INTEGER REFERENCES works(id) ON DELETE SET NULL,
    work_title TEXT NOT NULL,
    author_name TEXT,
    content_sha256 TEXT,                       -- 纯书名联网查询时为 NULL；本地文件扫描时为文本 SHA-256
    rules_version_hash TEXT NOT NULL,          -- config/rules.yaml 的 SHA-256，规则变更自动失效缓存
    verdict TEXT NOT NULL CHECK (verdict IN ('GREEN', 'YELLOW', 'RED')),
    hit_s_count INTEGER NOT NULL DEFAULT 0,
    hit_a_count INTEGER NOT NULL DEFAULT 0,
    hit_b_count INTEGER NOT NULL DEFAULT 0,
    track1_executed INTEGER NOT NULL DEFAULT 0,
    track2_executed INTEGER NOT NULL DEFAULT 0,
    report_json TEXT NOT NULL,                 -- 完整结构化 AuditReport JSON
    report_markdown TEXT NOT NULL,             -- 渲染好的防剧透 Markdown 报告
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_scan_reports_lookup
    ON scan_reports(work_title, content_sha256, rules_version_hash);

-- 6. 跨卷人物状态账本快照表（支持超长小说断点续扫 + 跨卷人物升级回溯重判）
CREATE TABLE IF NOT EXISTS character_ledgers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_title TEXT NOT NULL,
    content_sha256 TEXT NOT NULL UNIQUE,
    last_chunk_index INTEGER NOT NULL DEFAULT -1,
    total_chunks INTEGER NOT NULL DEFAULT 0,
    ledger_json TEXT NOT NULL,                 -- 序列化后的 character_ledger.json
    atomic_facts_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
