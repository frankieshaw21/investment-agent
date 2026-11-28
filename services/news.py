"""News fetching, deduplication and classification, independent of Flask."""
import os
import re
import time
import threading
from datetime import datetime
import requests
from app_paths import DATA_DIR
from services.notifications import _send_notification
from infrastructure.cache import TTLCache

# 基金名称里对新闻匹配无意义的词（后缀、基金公司名等），提取行业关键词时剔除
_NEWS_STOP_WORDS = [
    "ETF", "指数", "基金", "联接", "LOF", "QDII", "分级",
    "南方", "天弘", "易方达", "华夏", "嘉实", "广发", "富国", "招商",
    "国泰", "博时", "汇添富", "中欧", "华宝", "鹏华", "工银", "银华",
]


# 全市场重磅关键词：命中的新闻即使不在持仓名单，也会送 AI 判级
_HOT_KEYWORDS = [
    "降息", "加息", "降准", "LPR", "MLF", "印花税",
    "立案", "调查", "处罚", "退市", "停牌", "复牌", "重组", "并购", "破产", "违约", "暴雷",
    "涨停", "跌停", "熔断", "增持", "减持", "回购",
    "业绩预增", "业绩预亏", "预增", "预亏", "扭亏",
    "关税", "制裁", "出口管制", "战争", "冲突",
    "注册制", "史上", "创纪录", "暴涨", "暴跌", "大涨", "大跌",
]

# 明显的非财经噪音词（政治/军事/娱乐等），命中且无财经特征时过滤
_NOISE_KEYWORDS = [
    "防长", "导弹", "真主党", "以军", "总统", "外长", "议会", "大选",
    "明星", "电影", "综艺", "球星", "球队", "世界杯", "演唱会", "娱乐圈",
    "枪击", "难民",
]
_FINANCE_HINTS = [
    "股", "市", "板块", "指数", "基金", "券", "银行", "经济", "亿元", "万元",
    "涨", "跌", "净利", "营收", "业绩", "央行", "美元", "人民币", "A股", "港股",
    "美股", "IPO", "公司", "产业", "投资", "融资", "利率", "债", "期货", "黄金",
    "楼市", "房价", "消费", "出口", "GDP", "CPI", "关税",
]

# 含行业词但并非该行业的常见干扰短语，匹配前先剔除，降低误命中
_MATCH_NOISE_PHRASES = [
    "世界银行", "亚洲开发银行", "开发银行", "投资银行", "银行委员会",
    "银行家", "美联储", "欧洲央行",
    # 境外央行/利率新闻对A股板块相关度低，剔除避免误标为持仓相关
    "韩国央行", "日本央行", "美联储", "欧洲央行", "英国央行", "韩元", "日元加息",
]


def _watchlist_keywords():
    """从持仓 + 自选提取用于新闻匹配的关键词。
    个股用全名精确匹配；ETF/指数借助 sector_config 用板块精选关键词，匹配更准。
    返回 {关键词: 展示名称}"""
    import json as json_mod
    items = []
    base = DATA_DIR
    for fname in ("portfolio.json", "watchlist.json"):
        fpath = os.path.join(base, fname)
        if os.path.exists(fpath):
            try:
                with open(fpath, "r", encoding="utf-8") as f:
                    items.extend(json_mod.load(f))
            except Exception:
                pass

    try:
        from sector_config import ETF_SECTOR_MAP, STOCK_SECTOR_HINTS, SECTOR_KEYWORDS
    except Exception:
        ETF_SECTOR_MAP, STOCK_SECTOR_HINTS, SECTOR_KEYWORDS = {}, {}, {}

    name_hints = {
        "银行": "银行", "医药": "医药", "半导体": "半导体", "芯片": "半导体",
        "新能源": "新能源", "锂电": "新能源", "光伏": "新能源", "证券": "证券",
        "券商": "证券", "军工": "军工", "消费": "消费", "白酒": "消费",
        "汽车": "汽车", "电力": "电力", "地产": "房地产", "中车": "机械", "高铁": "机械",
    }

    keywords = {}  # keyword -> 展示名称
    for it in items:
        name = (it.get("name") or "").strip()
        code = (it.get("code") or "").strip()
        if not name:
            continue
        is_fund = ("ETF" in name) or ("指数" in name) or ("基金" in name)
        # 个股：用全名精确匹配
        if not is_fund and len(name) >= 2:
            keywords[name] = name
        # 本地判定板块（不联网，避免拖慢请求）
        sector = ETF_SECTOR_MAP.get(code) or STOCK_SECTOR_HINTS.get(code) or ""
        if not sector:
            for kw, sec in name_hints.items():
                if kw in name:
                    sector = sec
                    break
        # 板块精选关键词：仅对 ETF/指数使用（个股用全名即可，避免板块泛词误命中）
        if is_fund:
            # 过于宽泛、境外新闻也高频出现的词，排除以降低误匹配
            too_broad = {"利率", "央行", "AI", "科技", "消费", "汽车", "电力"}
            for kw in SECTOR_KEYWORDS.get(sector, []):
                if len(kw) >= 2 and kw not in too_broad:
                    keywords.setdefault(kw, name)
            # 兜底：基金去后缀的核心词
            core = name
            for w in _NEWS_STOP_WORDS:
                core = core.replace(w, "")
            core = core.strip()
            if len(core) >= 2:
                keywords.setdefault(core, name)
    return keywords


def _is_finance_news(title, summary):
    """过滤明显与财经无关的噪音新闻"""
    text = title + summary
    if any(w in text for w in _NOISE_KEYWORDS) and not any(w in text for w in _FINANCE_HINTS):
        return False
    return True


def _relative_time(ts):
    """把时间戳转成相对时间：X分钟前 / X小时前 / 昨天 / MM-DD HH:MM"""
    if not ts:
        return ""
    import time as _t
    diff = max(0, int(_t.time()) - ts)
    if diff < 3600:
        return f"{max(1, diff // 60)}分钟前"
    if diff < 86400:
        return f"{diff // 3600}小时前"
    if diff < 172800:
        return "昨天"
    return datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")


_PUSHED_FILE = os.path.join(DATA_DIR, "data", "news_pushed.json")


def _push_strong_news(strong_items):
    """把新出现的重磅新闻推送到手机（Server酱/企业微信），当天去重避免重复推送"""
    if not strong_items:
        return
    import json as json_mod
    from datetime import date
    today = date.today().isoformat()

    pushed = {"date": today, "titles": []}
    try:
        if os.path.exists(_PUSHED_FILE):
            with open(_PUSHED_FILE, "r", encoding="utf-8") as f:
                data = json_mod.load(f)
            if data.get("date") == today:
                pushed = data
    except Exception:
        pass

    seen = set(pushed["titles"])
    new_items = [n for n in strong_items if n["title"] not in seen]
    if not new_items:
        return

    # 持仓相关的重磅优先展示
    new_items.sort(key=lambda n: (not n.get("related"), -(n.get("ts") or 0)))
    lines = []
    for n in new_items:
        tag = f"【持仓·{'/'.join(n['matched'])}】" if n.get("related") else "【市场】"
        reason = f"（{n['reason']}）" if n.get("reason") else ""
        lines.append(f"- {tag} **{n['sentiment']}** {n['title']}{reason}")
    content = "\n".join(lines)
    n_hold = sum(1 for n in new_items if n.get("related"))
    title = f"⚠ 重磅提醒 {len(new_items)} 条" + (f"（持仓相关 {n_hold}）" if n_hold else "")

    try:
        _send_notification(title, content)
    except Exception:
        pass

    # 无论推送渠道是否配置，都记录，避免下次重复尝试同一批
    pushed["titles"] = list(seen | {n["title"] for n in new_items})
    try:
        os.makedirs(os.path.dirname(_PUSHED_FILE), exist_ok=True)
        with open(_PUSHED_FILE, "w", encoding="utf-8") as f:
            json_mod.dump(pushed, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _classify_news(title, summary):
    """根据标题/摘要做简单分类"""
    text = title + summary
    rules = [
        ("美股", ["美股", "纳斯达克", "道琼斯", "标普", "美联储", "华尔街", "美元", "鲍威尔"]),
        ("港股", ["港股", "恒生", "香港"]),
        ("宏观", ["央行", "GDP", "CPI", "PPI", "通胀", "降息", "加息", "货币政策", "经济数据", "国务院", "发改委"]),
        ("公司", ["公告", "业绩", "净利润", "营收", "财报", "IPO", "增持", "减持", "股东", "预增", "预亏"]),
        ("A股", ["A股", "沪指", "深成", "创业板", "科创", "北向", "涨停", "跌停", "两市", "上证"]),
    ]
    for label, kws in rules:
        if any(k in text for k in kws):
            return label
    return "综合"


def _norm_img(v):
    """图片字段统一成字符串（新浪返回 str，东财返回 list）"""
    if isinstance(v, list):
        return v[0] if v and isinstance(v[0], str) else ""
    return v if isinstance(v, str) else ""


def _fetch_sina_news(session):
    """新浪财经滚动新闻"""
    out = []
    for page in range(1, 6):  # 扩大采集池，增加持仓相关命中概率
        try:
            resp = session.get(
                "https://feed.mix.sina.com.cn/api/roll/get",
                params={"pageid": "153", "lid": "2516", "num": "50", "page": str(page)},
                timeout=8,
            )
            if resp.status_code != 200:
                continue
            items = (resp.json().get("result") or {}).get("data") or []
            for item in items:
                title = (item.get("title") or "").strip()
                if not title:
                    continue
                ts = 0
                try:
                    ts = int(item.get("ctime", 0))
                except (ValueError, TypeError):
                    pass
                summary = (item.get("intro") or item.get("summary") or "").strip()
                out.append({
                    "title": title,
                    "summary": summary[:120],
                    "ts": ts,
                    "url": item.get("url", ""),
                    "source": item.get("media_name", "") or "新浪财经",
                    "img": _norm_img(item.get("img")),
                })
        except Exception:
            continue
    return out


def _fetch_eastmoney_news(session):
    """东方财富 7x24 快讯"""
    out = []
    try:
        resp = session.get(
            "https://np-weblist.eastmoney.com/comm/web/getFastNewsList",
            params={"client": "web", "biz": "web_724", "fastColumn": "102",
                    "sortEnd": "", "pageSize": "80", "req_trace": "1"},
            timeout=8,
            headers={"Referer": "https://kuaixun.eastmoney.com/"},
        )
        if resp.status_code == 200:
            items = (resp.json().get("data") or {}).get("fastNewsList") or []
            for item in items:
                title = (item.get("title") or "").strip()
                summary = (item.get("summary") or "").strip()
                if not title and not summary:
                    continue
                if not title:
                    title = summary[:40]
                ts = 0
                show_time = item.get("showTime", "")
                if show_time:
                    try:
                        ts = int(datetime.strptime(show_time, "%Y-%m-%d %H:%M:%S").timestamp())
                    except ValueError:
                        pass
                code = (item.get("code") or "").strip()
                url = f"https://finance.eastmoney.com/a/{code}.html" if code else "https://kuaixun.eastmoney.com/"
                out.append({
                    "title": title,
                    "summary": summary[:120],
                    "ts": ts,
                    "url": url,
                    "source": "东方财富",
                    "img": _norm_img(item.get("image")),
                    "stockList": item.get("stockList") or [],
                })
    except Exception:
        pass
    return out


def _dedup_news(news_list):
    """标题去重：完全相同/前16字相同/互为子串/高相似度，以及东财同关联个股且时间相近，均视为重复"""
    from difflib import SequenceMatcher
    kept = []  # [(norm, item)]
    result = []
    for n in news_list:
        norm = re.sub(r"[\s\W]+", "", n["title"])
        if not norm:
            continue
        sl = set(n.get("stockList") or [])
        ts = n.get("ts") or 0
        dup = False
        for m_norm, m in kept:
            if norm == m_norm:
                dup = True
                break
            if len(norm) >= 16 and len(m_norm) >= 16 and norm[:16] == m_norm[:16]:
                dup = True
                break
            # 一条是另一条的删减/扩写（纯转载）
            short, long = (norm, m_norm) if len(norm) <= len(m_norm) else (m_norm, norm)
            if len(short) >= 12 and short in long:
                dup = True
                break
            # 标题高相似度（跨源转载，阈值较高避免误删）
            if len(norm) >= 12 and len(m_norm) >= 12 and \
                    SequenceMatcher(None, norm, m_norm).ratio() >= 0.82:
                dup = True
                break
            # 东财：关联同一个股且时间相近（6小时内）视为同一事件
            msl = set(m.get("stockList") or [])
            if sl and msl and (sl & msl) and abs(ts - (m.get("ts") or 0)) <= 21600:
                dup = True
                break
        if not dup:
            kept.append((norm, n))
            result.append(n)
    return result


def _analyze_news_sentiment(news_items):
    """用 DeepSeek 批量判断新闻影响等级(五档)+理由，并对关键词粗筛出的“持仓相关”
    新闻做语义相关性精排（AI 判为无关则降级）。带缓存，失败静默跳过。"""
    if not news_items:
        return

    def _apply(n, r):
        n["sentiment"] = r.get("s")
        n["reason"] = r.get("r", "")
        # AI 精排：关键词命中但 AI 判定实质无关的，降级为普通新闻
        if n.get("matched") and r.get("rel") == 0:
            n["related"] = False
            n["matched"] = []
            n["ai_rejected"] = True

    import hashlib
    cache_key = hashlib.md5(repr([(n["title"], n.get("summary", ""), n.get("matched", [])) for n in news_items]).encode()).hexdigest()[:10]
    if not hasattr(_analyze_news_sentiment, "_cache"):
        _analyze_news_sentiment._cache = TTLCache(maxsize=128, ttl=1800)
    cached = _analyze_news_sentiment._cache.get(cache_key)
    if cached:
        for n, r in zip(news_items, cached):
            _apply(n, r)
        return

    try:
        import json as json_mod
        from langchain_openai import ChatOpenAI
        llm = ChatOpenAI(
            model="deepseek-chat",
            api_key=os.getenv("DEEPSEEK_API_KEY"),
            base_url="https://api.deepseek.com",
            temperature=0.1,
        )
        lines = []
        for i, n in enumerate(news_items):
            line = f"{i+1}. {n['title']}"
            if n.get("summary"):
                line += f"（{n['summary'][:50]}）"
            if n.get("matched"):
                line += f" [关联标的:{'/'.join(n['matched'])}]"
            lines.append(line)
        prompt = (
            "你是A股投资分析助手。对下列每条新闻给出三项：\n"
            "s：影响等级，只能从“非常利好”“利好”“中性”“利空”“非常利空”五档选一，"
            "只有影响重大、可能引发明显异动才用“非常”；\n"
            "r：不超过20字的理由；\n"
            "rel：仅当该条标注了“关联标的”时判断——新闻内容确实关系到该标的/板块基本面填1，"
            "只是文字上恰好出现该词、实质无关（如讲的是别的东西）填0；没有关联标的的填1。\n"
            '严格只输出JSON数组，格式：[{"i":1,"s":"利好","r":"降准利好银行息差","rel":1}]，'
            "不要多余文字。\n\n新闻：\n" + "\n".join(lines)
        )
        resp = llm.invoke(prompt)
        content = resp.content.strip()
        match = re.search(r"\[.*\]", content, re.DOTALL)
        if match:
            arr = json_mod.loads(match.group(0))
            result = [{} for _ in news_items]
            for obj in arr:
                idx = int(obj.get("i", 0)) - 1
                if 0 <= idx < len(news_items):
                    result[idx] = {"s": obj.get("s"), "r": obj.get("r", ""), "rel": obj.get("rel", 1)}
            for n, r in zip(news_items, result):
                _apply(n, r)
            _analyze_news_sentiment._cache[cache_key] = result
    except Exception:
        pass  # 余额不足或无 key，静默跳过


_NEWS_POOL_LOCK = threading.Lock()
_news_pool_expires = 0
_news_pool_rows = []
_news_pool_views = {}


def _news_pool(finance_only=False):
    global _news_pool_rows, _news_pool_expires
    with _NEWS_POOL_LOCK:
        if time.monotonic() >= _news_pool_expires:
            from concurrent.futures import ThreadPoolExecutor

            def fetch(source):
                with requests.Session() as session:
                    session.trust_env = False
                    return source(session)

            with ThreadPoolExecutor(max_workers=2) as executor:
                sina, eastmoney = executor.map(fetch, (_fetch_sina_news, _fetch_eastmoney_news))
            _news_pool_rows = sina + eastmoney
            _news_pool_views.clear()
            _news_pool_expires = time.monotonic() + (120 if sina and eastmoney else 15)
        if finance_only not in _news_pool_views:
            rows = _news_pool_rows
            if finance_only:
                rows = [n for n in rows if _is_finance_news(n["title"], n["summary"])]
            _news_pool_views[finance_only] = _dedup_news(rows)
        return [dict(row) for row in _news_pool_views[finance_only]]


