"""轨道二多维度并发检索词构造器（按漫画/动漫/轻小说/Galgame 载体定制 + 作者防撞车 + 二轮补搜）。"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class SearchQuerySpec:
    dimension: str
    query: str


# 轻量零依赖 ACGN 常见繁简互转表（覆盖社團學姊↔社团学姐、戀愛↔恋爱、異世界↔异世界等高频译名差异）
_TRAD_CHARS = (
    "團學姊愛戀園無雙後宮與為這個們說話書畫動輕長會員師開關時間實體對國來進過還遠選擇結終轉變異龍劍聖戰記錄傳館夢櫻葉風雲電車門問題頭臉聲聽見覺親誰讓給將從裡裏號萬點總經歷歡樂極樣機構條權當發現義務處獨貓獸魚鳥鳴鳳麗藝節藍藥蘭蘇華補裝製複觀視覽計論評試語誤請讀課調談謝證識譯議護財責敗貨質買賣貴費貼資賞賢賭賴賺賽贈贊贏紅約級紀純納紙紛細紳紹組絕統絲綁綜綠維網緊緒線練緣編緩締縛縮縱織繞繪繼續纏惡態懸懼慘慣憤應懷懲懶戲掃揚換揮損搖搶報擬攔撿擊擔據擠擴擺擾攝斷殺雜標樓樹橋檢檔歲歸殘殼毀氣漢決沒沖況洩淺測準溫溝滅滿漁漲漸潔潛潤澀澤濃濟濫濱燒熱燈營爛爭爺爾牆牽犧狀猶獄獅獎獻環產瘋療盜盡監盤眾睜確碼禮禍離種稱穩窮竊競筆簡範築篩籠籤類糧糾紋紐絡羅罰罷習聯職脅脈脫腦腳膩臨臺興舉舊艦蒼蓋蓮藏虛蟲衛衝褲襲規觸討訓設許訴詞詩該詳誇認諸謀謠謹警負貧購貫貿賀趙趕趨躍軍軒軟較載輔輪輸轟辦辭辯農連運達違適遺邁邊邏郵鄉鄰醫醬釋針釣鈴鐵銀銅銘銷鎖錯錢錦鍵鍾鎮鏡閃閉閒悶鬧閣閱隊階陽陰陣陸陳險隱隨雞難霧靈靜韓響頁頂項順須預頑頓頒領頻額顏願顧顯飄飛飯飲飾養餘馬驅駐駕罵驗驚髮鬱魯鮮鯨鴨鶴鷹鹹麥麵麼黃黨齊齒龜"
)
_SIMP_CHARS = (
    "团学姐爱恋园无双后宫与为这个们说话书画动轻长会员师开关时间实体对国来进过还远选择结终转变异龙剑圣战记录传馆梦樱叶风云电车门问题头脸声听见觉亲谁让给将从里里号万点总经历欢乐极样机构条权当发现义务处独猫兽鱼鸟鸣凤丽艺节蓝药兰苏华补装制复观视览计论评试语误请读课调谈谢证识译议护财责败货质买卖贵费贴资赏贤赌赖赚赛赠赞赢红约级纪纯纳纸纷细绅绍组绝统丝绑综绿维网紧绪线练缘编缓缔缚缩纵织绕绘继续缠恶态悬惧惨惯愤应怀惩懒戏扫扬换挥损摇抢报拟拦捡击担据挤扩摆扰摄断杀杂标楼树桥检档岁归残壳毁气汉决没冲况泄浅测准温沟灭满渔涨渐洁潜润涩泽浓济滥滨烧热灯营烂争爷尔墙牵牺状犹狱狮奖献环产疯疗盗尽监盘众睁确码礼祸离种称稳穷窃竞笔简范筑筛笼签类粮纠纹纽络罗罚罢习联职胁脉脱脑脚腻临台兴举旧舰苍盖莲藏虚虫卫冲裤袭规触讨训设许诉词诗该详夸认诸谋谣谨警负贫购贯贸贺赵赶趋跃军轩软较载辅轮输轰办辞辩农连运达违适遗迈边逻邮乡邻医酱释针钓铃铁银铜铭销锁错钱锦键钟镇镜闪闭闲闷闹阁阅队阶阳阴阵陆陈险隐随鸡难雾灵静韩响页顶项顺须预顽顿颁领频额颜愿顾显飘飞饭饮饰养余马驱驻驾骂验惊发郁鲁鲜鲸鸭鹤鹰咸麦面么黄党齐齿龟"
)
_T2S_TABLE = str.maketrans(_TRAD_CHARS, _SIMP_CHARS)
_S2T_TABLE = str.maketrans(
    "".join(c for i, c in enumerate(_SIMP_CHARS) if c not in _SIMP_CHARS[:i]),
    "".join(_TRAD_CHARS[i] for i, c in enumerate(_SIMP_CHARS) if c not in _SIMP_CHARS[:i]),
)


def to_simplified_title(text: str) -> str:
    return (text or "").translate(_T2S_TABLE)


def to_traditional_title(text: str) -> str:
    return (text or "").translate(_S2T_TABLE)


def _parse_aliases(aliases: str) -> list[str]:
    if not aliases.strip():
        return []
    parts = re.split(r"[,，/／|｜\n]+", aliases)
    return [p.strip() for p in parts if len(p.strip()) >= 2][:2]


def _dedup_specs(specs: list[SearchQuerySpec]) -> list[SearchQuerySpec]:
    seen: set[str] = set()
    out: list[SearchQuerySpec] = []
    for spec in specs:
        key = " ".join(spec.query.lower().split())
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(spec)
    return out


def build_web_search_queries(
    work_title: str,
    author_name: str = "",
    media_type: str = "mixed",
    aliases: str = "",
    focus_hint: str = "",
    deep_mode: bool = True,
) -> list[SearchQuerySpec]:
    """构造按作品载体定制的 2~4 词高召回中文社区检索矩阵（适配 Bing / Baidu 默认全词 AND 匹配）。"""
    title = work_title.strip()
    simp_title = to_simplified_title(title)
    trad_title = to_traditional_title(title)
    primary_cn = simp_title or title
    author = author_name.strip()
    mt = (media_type or "mixed").strip().lower()
    alias_list = _parse_aliases(aliases)
    focus = focus_hint.strip()

    queries: list[SearchQuerySpec] = []

    if mt == "manga":
        queries.extend(
            [
                SearchQuerySpec("漫画排雷与避雷评价", f"{title} 漫画 避雷"),
                SearchQuerySpec("漫画雷点与毒点核验", f"{title} 漫画 雷点"),
                SearchQuerySpec("漫画 NTR / 绿帽 / 擦边争议", f"{title} 漫画 NTR"),
                SearchQuerySpec("贴吧排雷与防吞黑话讨论", f"{title} 漫画 贴吧 雷"),
                SearchQuerySpec("漫画后期结局 / 炎上 / 党争", f"{title} 漫画 结局"),
                SearchQuerySpec("全网口碑与胃疼预警", f"{title} 避雷"),
            ]
        )
        if deep_mode:
            queries.extend(
                [
                    SearchQuerySpec("漫画跨载体与动画差异", f"{title} 漫画 党争 评价"),
                    SearchQuerySpec("漫画家场外创作（推特/Fanbox/同人志）", f"{title} 作者 推特"),
                    SearchQuerySpec("剧情简介与主要角色档案", f"{primary_cn} 漫画 剧情 角色 简介"),
                    SearchQuerySpec("前期黑历史 / 非处 / 接盘 / 恶行深挖", f"{primary_cn} 接盘 非处 雷点"),
                    SearchQuerySpec("前期雷点与中后期风格转型核验", f"{primary_cn} 前期 剧情 评价"),
                ]
            )
    elif mt == "anime":
        queries.extend(
            [
                SearchQuerySpec("动漫排雷与避雷评价", f"{title} 动漫 避雷"),
                SearchQuerySpec("动画雷点与胃疼讨论", f"{title} 动画 雷点"),
                SearchQuerySpec("动画删减与原著跨载体差异", f"{title} 动画 原作 区别"),
                SearchQuerySpec("NTR / 党争 / 贴吧排雷", f"{title} NTR 贴吧"),
                SearchQuerySpec("Bangumi / 知乎 / 结局炎上核验", f"{title} 结局 评价"),
                SearchQuerySpec("原著漫画/小说后期排雷", f"{title} 原作 避雷"),
            ]
        )
        if deep_mode:
            queries.extend(
                [
                    SearchQuerySpec("Bangumi / NGA 番剧风评", f"{title} Bangumi 雷"),
                    SearchQuerySpec("原作者场外动态（推特/Fanbox）", f"{title} 作者 推特"),
                    SearchQuerySpec("剧情简介与主要角色档案", f"{primary_cn} 动漫 剧情 角色 简介"),
                ]
            )
    elif mt == "novel":
        queries.extend(
            [
                SearchQuerySpec("轻小说排雷与避雷评价", f"{title} 避雷"),
                SearchQuerySpec("轻小说雷点与毒点核验", f"{title} 雷点"),
                SearchQuerySpec("NTR 与擦边争议（贴吧/社区）", f"{title} NTR"),
                SearchQuerySpec("贴吧排雷与胃疼讨论", f"{title} 贴吧 雷"),
                SearchQuerySpec("结局归宿与后期口碑核验", f"{title} 结局 评价"),
                SearchQuerySpec("跨载体差异（Web/文库/漫画）", f"{title} 漫画 结局"),
            ]
        )
        if deep_mode:
            queries.extend(
                [
                    SearchQuerySpec("作者场外创作（推特/Fanbox）", f"{title} 作者 推特"),
                    SearchQuerySpec("剧情简介与主要角色档案", f"{primary_cn} 剧情 简介 角色"),
                    SearchQuerySpec("前期雷点 / 接盘 / 非处深挖", f"{primary_cn} 接盘 非处 雷点"),
                ]
            )
    elif mt == "game":
        queries.extend(
            [
                SearchQuerySpec("Galgame / 游戏避雷评价", f"{title} 避雷"),
                SearchQuerySpec("游戏雷点与 NTR 核验", f"{title} NTR"),
                SearchQuerySpec("贴吧 / Bangumi 排雷讨论", f"{title} 贴吧 雷"),
                SearchQuerySpec("线路结局与感情线评价", f"{title} 结局 线路"),
                SearchQuerySpec("毒点与剧情槽点核验", f"{title} 雷点"),
            ]
        )
        if deep_mode:
            queries.extend(
                [
                    SearchQuerySpec("剧作/画师场外口碑", f"{title} 作者 推特"),
                    SearchQuerySpec("剧情简介与主要角色档案", f"{primary_cn} 剧情 角色 简介"),
                ]
            )
    else:
        queries.extend(
            [
                SearchQuerySpec("排雷与避雷评价", f"{title} 避雷"),
                SearchQuerySpec("雷点与毒点核验", f"{title} 雷点"),
                SearchQuerySpec("NTR与擦边争议（贴吧/社区）", f"{title} NTR"),
                SearchQuerySpec("贴吧排雷与胃疼讨论", f"{title} 贴吧 雷"),
                SearchQuerySpec("跨载体与后期炎上/结局核验", f"{title} 漫画 结局"),
                SearchQuerySpec("作者场外创作（推特/Fanbox）", f"{title} 作者 推特"),
            ]
        )
        if deep_mode:
            queries.extend(
                [
                    SearchQuerySpec("剧情简介与主要角色档案", f"{primary_cn} 剧情 简介 角色"),
                    SearchQuerySpec("前期黑历史 / 接盘 / 非处深挖", f"{primary_cn} 接盘 非处 雷点"),
                ]
            )

    # 简繁双写自动补全：繁体名补大陆简体贴吧/NGA/知乎词，简体名补台港 PTT/巴哈姆特词
    if simp_title and simp_title != title:
        queries.extend(
            [
                SearchQuerySpec("简体社区排雷补全", f"{simp_title} 避雷 雷点"),
                SearchQuerySpec("简体贴吧/NGA 剧情讨论补全", f"{simp_title} 贴吧 NGA 剧情"),
                SearchQuerySpec("简体完结与人物风评补全", f"{simp_title} 结局 角色 评价"),
            ]
        )
    elif deep_mode and trad_title and trad_title != title:
        queries.append(SearchQuerySpec("繁体 PTT/巴哈社区口碑补全", f"{trad_title} PTT 評價"))

    # 作者名组合词：防止同名作品撞车 + 联动深挖作者前科/场外背刺
    if author:
        media_kw = {"manga": "漫画", "anime": "动画", "novel": "小说", "game": "游戏"}.get(mt, "")
        if media_kw:
            queries.append(
                SearchQuerySpec("作品+作者精准定位（防撞车）", f"{title} {author} {media_kw}")
            )
        queries.append(
            SearchQuerySpec("作品+作者口碑精准核验", f"{title} {author} 避雷")
        )
        queries.append(
            SearchQuerySpec("作者前科与场外背刺", f"{author} NTR")
        )
        queries.append(
            SearchQuerySpec("作者历史风评", f"{author} 避雷")
        )
        if deep_mode and mt in ("manga", "anime", "mixed"):
            queries.append(
                SearchQuerySpec("作者 X / Fanbox 场外动态", f"{author} 推特 Fanbox")
            )

    # 别名 / 原文名补充检索（适合冷门日漫/韩漫译名不统一场景）
    for alias in alias_list:
        queries.append(SearchQuerySpec(f"别名排雷检索（{alias}）", f"{alias} 避雷"))
        if deep_mode:
            queries.append(SearchQuerySpec(f"别名 NTR / 争议核验（{alias}）", f"{alias} NTR"))

    # 用户特别关注的线索词
    if focus:
        queries.append(SearchQuerySpec("自定义关注线索定向核验", f"{title} {focus}"))

    return _dedup_specs(queries)


def build_fallback_deep_queries(
    work_title: str,
    author_name: str = "",
    media_type: str = "mixed",
    aliases: str = "",
) -> list[SearchQuerySpec]:
    """当第一轮召回偏稀疏或缺乏高信噪比社区讨论时，自动触发第二轮宽口径补搜。"""
    title = work_title.strip()
    simp_title = to_simplified_title(title) or title
    trad_title = to_traditional_title(title) or title
    author = author_name.strip()
    mt = (media_type or "mixed").strip().lower()
    alias_list = _parse_aliases(aliases)

    specs: list[SearchQuerySpec] = [
        SearchQuerySpec("二轮补搜：全网口碑与吐槽", f"{title} 评价 吐槽"),
        SearchQuerySpec("二轮补搜：剧情争议与感情线", f"{title} 剧情 女主"),
        SearchQuerySpec("二轮补搜：贴吧/NGA/知乎讨论", f"{title} NGA 知乎"),
        SearchQuerySpec("二轮补搜：前期黑历史与风格转型", f"{simp_title} 前期 换编剧 纯爱 雷"),
        SearchQuerySpec("二轮补搜：人物介绍与分角色排雷", f"{simp_title} 人物介绍 女主 排雷"),
        SearchQuerySpec("二轮补搜：PTT/巴哈长评深挖", f"{trad_title} PTT 心得"),
    ]
    if mt == "manga":
        specs.append(SearchQuerySpec("二轮补搜：漫画剧情与完结风评", f"{title} 漫画 评价"))
    elif mt == "anime":
        specs.append(SearchQuerySpec("二轮补搜：动漫口碑与观后感", f"{title} 动漫 评价"))
    if author:
        specs.append(SearchQuerySpec("二轮补搜：作品+作者剧情口碑", f"{title} {author} 评价"))
    for alias in alias_list[:1]:
        specs.append(SearchQuerySpec(f"二轮补搜：别名口碑（{alias}）", f"{alias} 评价"))
    return _dedup_specs(specs)
