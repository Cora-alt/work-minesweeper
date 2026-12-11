"""本地小说读取器：支持 .txt（自动编码检测）与 .epub。"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from bs4 import BeautifulSoup
from charset_normalizer import from_bytes


def infer_title_and_author(file_path: Path) -> tuple[str, str]:
    """从文件名智能推测作品名与作者名，例如 '【完结】竹林管理员 作者：_172.txt'。"""
    stem = file_path.stem.strip()
    author = ""
    m = re.search(r"(?:作者|著|by)\s*[:：]\s*(.+)$", stem, re.IGNORECASE)
    if m:
        author = m.group(1).strip()
        stem = stem[: m.start()].strip()
    # 去掉常见状态前缀与尾标点
    stem = re.sub(r"^【\s*(?:完结|全本|精校|未删减|连载中?|番外)\s*】\s*", "", stem)
    stem = stem.strip(" 。._-《》【】")
    return stem or file_path.stem, author


def compute_file_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def _load_txt(file_path: Path) -> tuple[str, str]:
    raw = file_path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "big5", "utf-16"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    best = from_bytes(raw).best()
    if best is not None:
        return str(best), best.encoding or "unknown"
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def _load_epub(file_path: Path) -> tuple[str, str]:
    from ebooklib import ITEM_DOCUMENT, epub

    book = epub.read_epub(str(file_path))
    parts: list[str] = []
    # 按 spine 顺序读取正文
    spine_ids = [item_id for item_id, _ in book.spine]
    seen_ids: set[str] = set()

    def _extract_item(item: object) -> None:
        raw_html = item.get_content()  # type: ignore[attr-defined]
        soup = BeautifulSoup(raw_html, "html.parser")
        for tag in soup(["script", "style", "nav"]):
            tag.decompose()
        text = soup.get_text("\n")
        cleaned = "\n".join(line.strip() for line in text.splitlines() if line.strip())
        if cleaned:
            parts.append(cleaned)

    for sid in spine_ids:
        item = book.get_item_with_id(sid)
        if item is not None and item.get_type() == ITEM_DOCUMENT:
            seen_ids.add(sid)
            _extract_item(item)

    for item in book.get_items_of_type(ITEM_DOCUMENT):
        if item.get_id() not in seen_ids:
            _extract_item(item)

    return "\n\n".join(parts), "epub-utf-8"


def load_book_text(file_path: Path) -> tuple[str, str, str, str]:
    """读取本地 .txt / .epub，返回 (raw_text, encoding, inferred_title, inferred_author)。"""
    if not file_path.exists():
        raise FileNotFoundError(f"找不到小说文件: {file_path}")
    suffix = file_path.suffix.lower()
    if suffix == ".txt":
        text, enc = _load_txt(file_path)
    elif suffix == ".epub":
        text, enc = _load_epub(file_path)
    else:
        raise ValueError(f"暂不支持的文件格式: {suffix}（当前支持 .txt / .epub）")

    title, author = infer_title_and_author(file_path)
    return text, enc, title, author


# ---------------------------------------------------------------------------
# 多卷分册 EPUB / TXT 智能排序、书名推导与合订本合并
# ---------------------------------------------------------------------------

_CN_DIGIT_MAP: dict[str, int] = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}

_VOLUME_SUFFIX_RE = re.compile(
    r"(?:[\s_\-·—]*)"
    r"(?:"
    r"第\s*[0-9零〇一二两三四五六七八九十百]+\s*[卷册部集辑篇话章]"
    r"|(?:vol(?:ume)?|v)\.?\s*0*\d+(?:\.\d+)?"
    r"|[（(\[【]?(?:卷|册)\s*0*\d+[）)\]】]?"
    r"|[（(\[【]\s*(?:上|中|下|前篇|中篇|后篇|完结篇|番外\d*|外传\d*|短篇集\d*|\d+(?:\.\d+)?)\s*[）)\]】]"
    r"|[\s_\-·—]+(?:上|中|下|前篇|后篇|番外\d*|外传\d*|0*\d+(?:\.\d+)?)"
    r")\s*$",
    re.IGNORECASE,
)

_CN_VOL_NUM_RE = re.compile(r"第\s*([零〇一二两三四五六七八九十百]+)\s*[卷册部集辑篇]")
_ARABIC_VOL_NUM_RE = re.compile(
    r"(?:第\s*|vol(?:ume)?\.?\s*|v\.?\s*|卷\s*|册\s*|[\s_\-·—（(\[【])0*(\d+(?:\.\d+)?)(?=\s*(?:[卷册部集辑篇话章）)\]】\s_\-·—]|$))",
    re.IGNORECASE,
)


def _parse_cn_numeral(token: str) -> int | None:
    """将常见中文卷号（一、十、十一、二十三、一百零二）转为整数。"""
    s = token.strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    total = 0
    current = 0
    for ch in s:
        if ch in _CN_DIGIT_MAP:
            current = _CN_DIGIT_MAP[ch]
        elif ch == "十":
            total += (current or 1) * 10
            current = 0
        elif ch == "百":
            total += (current or 1) * 100
            current = 0
        else:
            return None
    return total + current


def natural_volume_sort_key(name: str) -> tuple[int, float, tuple[tuple[int, int | str], ...]]:
    """多卷文件自然阅读顺序排序键：支持 第1卷/第10卷、第一卷/第十二卷、Vol.2、01/02、上/中/下、番外置后。"""
    stem = Path(name).stem.strip()
    is_extra = 1 if any(k in stem for k in ("番外", "外传", "特典", "短篇集", "后日谈")) else 0

    # 优先识别显式卷号
    vol_num: float | None = None
    m_cn = _CN_VOL_NUM_RE.search(stem)
    if m_cn:
        parsed = _parse_cn_numeral(m_cn.group(1))
        if parsed is not None:
            vol_num = float(parsed)
    if vol_num is None:
        all_arabic = list(_ARABIC_VOL_NUM_RE.finditer(stem))
        if all_arabic:
            try:
                vol_num = float(all_arabic[-1].group(1))
            except ValueError:
                vol_num = None
    if vol_num is None:
        for order_idx, kw in enumerate(("前篇", "上", "中篇", "中", "后篇", "下"), start=1):
            if re.search(rf"(?:[\s_\-·—（(\[【]|^){kw}(?:[）)\]】\s]|$)", stem):
                vol_num = float(order_idx)
                break

    # 通用数字自然片段切分兜底
    parts: list[tuple[int, int | str]] = []
    for tok in re.split(r"(\d+)", stem.lower()):
        if not tok:
            continue
        if tok.isdigit():
            parts.append((0, int(tok)))
        else:
            parts.append((1, tok))

    return (is_extra, vol_num if vol_num is not None else 1e9, tuple(parts))


def sort_volume_paths(file_paths: list[Path]) -> list[Path]:
    """按自然卷序排列多卷文件列表。"""
    return sorted(file_paths, key=lambda p: natural_volume_sort_key(p.name))


def strip_volume_suffix(title: str) -> str:
    """剥离单卷文件名末尾的卷号/册号后缀，还原纯净系列书名。"""
    cleaned = title.strip()
    for _ in range(3):
        updated = _VOLUME_SUFFIX_RE.sub("", cleaned).strip(" 。._-·—《》【】()（）[]")
        if not updated or updated == cleaned:
            break
        cleaned = updated
    return cleaned or title.strip()


def infer_series_title_and_author(file_paths: list[Path]) -> tuple[str, str]:
    """从多卷分册文件名列表智能推导统一系列书名与作者名。"""
    if not file_paths:
        return "", ""
    ordered = sort_volume_paths(list(file_paths))
    first_title, first_author = infer_title_and_author(ordered[0])
    if len(ordered) == 1:
        return first_title, first_author

    author = first_author
    stripped_titles: list[str] = []
    for p in ordered:
        t, a = infer_title_and_author(p)
        if not author and a:
            author = a
        stripped_titles.append(strip_volume_suffix(t))

    # 优先取去卷号后所有文件一致的书名，否则取最长公共前缀（长度 >= 2）或首卷去卷号书名
    non_empty = [t for t in stripped_titles if t]
    if not non_empty:
        return first_title, author
    if len(set(non_empty)) == 1:
        return non_empty[0], author

    prefix = non_empty[0]
    for other in non_empty[1:]:
        idx = 0
        limit = min(len(prefix), len(other))
        while idx < limit and prefix[idx] == other[idx]:
            idx += 1
        prefix = prefix[:idx]
    prefix = strip_volume_suffix(prefix)
    if len(prefix) >= 2:
        return prefix, author
    return non_empty[0], author


def merge_volume_files_to_txt(
    file_paths: list[Path],
    output_path: Path,
    *,
    sort_volumes: bool = True,
) -> tuple[Path, str, str, list[str]]:
    """将多卷 .epub / .txt 按卷序合并为单份 UTF-8 合订本 .txt，保留清晰卷标分隔线。

    返回 (merged_txt_path, inferred_series_title, inferred_author, ordered_filenames)。
    """
    if not file_paths:
        raise ValueError("请至少提供一个小说文件。")
    ordered = sort_volume_paths(list(file_paths)) if sort_volumes else list(file_paths)
    series_title, series_author = infer_series_title_and_author(ordered)

    merged_sections: list[str] = []
    ordered_names: list[str] = []
    for idx, fpath in enumerate(ordered, start=1):
        raw_text, _enc, vol_title, vol_author = load_book_text(fpath)
        if not series_author and vol_author:
            series_author = vol_author
        ordered_names.append(fpath.name)
        body = raw_text.strip()
        if not body:
            continue
        # 使用可被 chunker.py 识别的「第N卷 ...」分隔标题，避免多卷各自从第1章开始混淆锚点
        vol_header = f"第{idx}卷 {vol_title or fpath.stem}"
        merged_sections.append(f"{vol_header}\n\n{body}")

    if not merged_sections:
        raise ValueError("所选分卷文件中未提取到有效正文文本，请检查文件是否损坏或为空。")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n\n".join(merged_sections), encoding="utf-8")
    return output_path, series_title, series_author, ordered_names
